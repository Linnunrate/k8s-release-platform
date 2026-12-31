import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.db.base import Base
from app.models import Application, Environment, Release, ReleaseLog, Version
from app.services import release_executor
from app.services.release_executor import (
    ReleaseExecutionError,
    apply_gray_stage,
    compute_gray_replicas,
    execute_release,
)


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'canary.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def seed_canary_release(db, status="pending", gray_stage=0):
    app_obj = Application(name="ops-demo")
    env = Environment(name="staging", namespace="staging")
    db.add_all([app_obj, env])
    db.flush()
    version = Version(
        application_id=app_obj.id, version="v1", image="nginx:1.27-alpine"
    )
    db.add(version)
    db.flush()
    rel = Release(
        application_id=app_obj.id,
        environment_id=env.id,
        version_id=version.id,
        image="nginx:1.28-alpine",
        replicas=10,
        status=status,
        strategy="canary",
        gray_stage=gray_stage,
        deployment_name="ops-demo-staging",
        service_name="ops-demo-staging",
        stable_deployment="ops-demo-staging-stable",
        canary_deployment="ops-demo-staging-canary",
        attempt=0,
    )
    db.add(rel)
    db.commit()
    db.refresh(rel)
    return rel


def test_compute_gray_replicas():
    assert compute_gray_replicas(10, 10) == (9, 1)
    assert compute_gray_replicas(10, 50) == (5, 5)
    assert compute_gray_replicas(10, 100) == (0, 10)
    assert compute_gray_replicas(7, 50) == (3, 4)
    assert compute_gray_replicas(1, 10) == (0, 1)
    with pytest.raises(ValueError):
        compute_gray_replicas(10, 30)
    with pytest.raises(ValueError):
        compute_gray_replicas(0, 10)


def mock_canary_k8s(monkeypatch, stable_exists=True):
    calls = []
    monkeypatch.setattr(
        release_executor, "ensure_namespace",
        lambda ns: calls.append(("ns", ns)),
    )

    def get_dep(ns, name):
        if name == "ops-demo-staging":
            return {"name": name, "image": "nginx:1.27-alpine"}
        if name == "ops-demo-staging-stable" and stable_exists:
            return {"name": name, "image": "nginx:1.27-alpine"}
        if name == "ops-demo-staging-canary":
            return {"name": name, "image": "nginx:1.28-alpine"}
        return None

    monkeypatch.setattr(
        release_executor, "get_deployment_optional", get_dep
    )
    monkeypatch.setattr(
        release_executor, "delete_deployment",
        lambda ns, name: calls.append(("delete", ns, name)),
    )

    def upsert(ns, name, image, replicas, **kwargs):
        calls.append(
            ("deploy", ns, name, image, replicas,
             kwargs.get("app_name"), kwargs.get("track"))
        )

    monkeypatch.setattr(release_executor, "upsert_deployment", upsert)
    monkeypatch.setattr(
        release_executor, "upsert_service",
        lambda ns, name, app_name=None: calls.append(
            ("service", ns, name, app_name)
        ),
    )
    monkeypatch.setattr(
        release_executor, "wait_for_rollout",
        lambda ns, name, timeout_seconds=None: calls.append(
            ("wait", ns, name, timeout_seconds)
        ),
    )
    return calls


def test_execute_canary_starts_at_ten_percent(db, monkeypatch):
    rel = seed_canary_release(db)
    calls = mock_canary_k8s(monkeypatch, stable_exists=False)

    out = execute_release(db, rel.id, timeout_seconds=9)
    db.refresh(rel)

    assert out.status == "running"
    assert rel.status == "running"
    assert rel.gray_stage == 10
    assert rel.finished_at is None
    assert rel.stable_deployment == "ops-demo-staging-stable"
    assert rel.canary_deployment == "ops-demo-staging-canary"

    deploys = [c for c in calls if c[0] == "deploy"]
    assert deploys == [
        ("deploy", "staging", "ops-demo-staging-stable",
         "nginx:1.27-alpine", 9, "ops-demo-staging", "stable"),
        ("deploy", "staging", "ops-demo-staging-canary",
         "nginx:1.28-alpine", 1, "ops-demo-staging", "canary"),
    ]
    assert ("delete", "staging", "ops-demo-staging") in calls
    assert ("service", "staging", "ops-demo-staging", "ops-demo-staging") in calls
    assert ("wait", "staging", "ops-demo-staging-stable", 9) in calls
    assert ("wait", "staging", "ops-demo-staging-canary", 9) in calls

    logs = db.scalars(
        select(ReleaseLog)
        .where(ReleaseLog.release_id == rel.id)
        .order_by(ReleaseLog.id)
    ).all()
    assert [x.step for x in logs] == [
        "start", "namespace", "stable", "stable", "service",
        "canary", "rollout", "gray",
    ]
    assert "success" not in [x.step for x in logs]


def test_canary_requires_existing_stable(db, monkeypatch):
    rel = seed_canary_release(db)
    monkeypatch.setattr(release_executor, "ensure_namespace", lambda ns: None)
    monkeypatch.setattr(
        release_executor, "get_deployment_optional",
        lambda ns, name: None,
    )
    monkeypatch.setattr(
        release_executor, "delete_deployment", lambda ns, name: None
    )
    monkeypatch.setattr(
        release_executor, "upsert_deployment",
        lambda *a, **kw: pytest.fail("should not deploy"),
    )

    with pytest.raises(ReleaseExecutionError, match="existing stable"):
        execute_release(db, rel.id)

    db.refresh(rel)
    assert rel.status == "failed"
    assert "existing stable" in rel.error_message


def test_apply_gray_stage_10_to_50_to_100(db, monkeypatch):
    rel = seed_canary_release(db, status="running", gray_stage=10)
    calls = mock_canary_k8s(monkeypatch, stable_exists=True)

    out = apply_gray_stage(db, rel.id, 50, timeout_seconds=5)
    db.refresh(rel)
    assert out.status == "running"
    assert rel.gray_stage == 50
    deploys = [c for c in calls if c[0] == "deploy"]
    assert deploys[-2] == (
        "deploy", "staging", "ops-demo-staging-stable",
        "nginx:1.27-alpine", 5, "ops-demo-staging", "stable",
    )
    assert deploys[-1] == (
        "deploy", "staging", "ops-demo-staging-canary",
        "nginx:1.28-alpine", 5, "ops-demo-staging", "canary",
    )
    assert ("wait", "staging", "ops-demo-staging-stable", 5) in calls
    assert ("wait", "staging", "ops-demo-staging-canary", 5) in calls

    calls.clear()
    out = apply_gray_stage(db, rel.id, 100, timeout_seconds=5)
    db.refresh(rel)
    assert out.status == "succeeded"
    assert rel.gray_stage == 100
    assert rel.finished_at is not None
    deploys = [c for c in calls if c[0] == "deploy"]
    assert deploys == [
        ("deploy", "staging", "ops-demo-staging-stable",
         "nginx:1.27-alpine", 0, "ops-demo-staging", "stable"),
        ("deploy", "staging", "ops-demo-staging-canary",
         "nginx:1.28-alpine", 10, "ops-demo-staging", "canary"),
    ]
    assert ("wait", "staging", "ops-demo-staging-stable", 5) not in calls
    assert ("wait", "staging", "ops-demo-staging-canary", 5) in calls


def test_apply_gray_stage_rejects_non_advancing_percent(db, monkeypatch):
    rel = seed_canary_release(db, status="running", gray_stage=10)
    mock_canary_k8s(monkeypatch, stable_exists=True)
    with pytest.raises(ReleaseExecutionError, match="must advance"):
        apply_gray_stage(db, rel.id, 10)
