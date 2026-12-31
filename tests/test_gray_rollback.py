from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.api.releases as releases_api
import app.models  # noqa: F401
from app.db.base import Base
from app.models import Application, Environment, Release, ReleaseLock, Version
from app.services import release_executor
from app.services.release_executor import (
    ReleaseExecutionError,
    apply_gray_stage,
    rollback_release,
)
from app.services.release_locks import (
    ReleaseLockError,
    acquire_release_lock,
    release_release_lock,
)


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'gray.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def seed_release(db, status="succeeded", gray_stage=100, strategy="canary"):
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
        strategy=strategy,
        gray_stage=gray_stage,
        deployment_name="ops-demo-staging",
        service_name="ops-demo-staging",
        stable_deployment="ops-demo-staging-stable",
        canary_deployment="ops-demo-staging-canary",
        attempt=1,
    )
    db.add(rel)
    db.commit()
    db.refresh(rel)
    return rel


def setup_api_release(client, strategy="canary"):
    app_obj = client.post(
        "/api/v1/applications", json={"name": "ops-demo"}
    ).json()
    env = client.post(
        "/api/v1/environments",
        json={"name": "staging", "namespace": "staging"},
    ).json()
    version = client.post(
        f"/api/v1/applications/{app_obj['id']}/versions",
        json={"version": "v1", "image": "nginx:1.27-alpine"},
    ).json()
    rel = client.post(
        "/api/v1/releases",
        json={
            "application_id": app_obj["id"],
            "environment_id": env["id"],
            "version_id": version["id"],
            "replicas": 10,
            "strategy": strategy,
        },
    )
    assert rel.status_code == 201, rel.text
    return rel.json(), app_obj, env, version


def mock_rollback_k8s(monkeypatch):
    calls = []
    monkeypatch.setattr(
        release_executor, "get_deployment_optional",
        lambda ns, name: (
            {"name": name, "image": "nginx:1.27-alpine"}
            if name == "ops-demo-staging-stable"
            else {"name": name, "image": "nginx:1.28-alpine"}
            if name == "ops-demo-staging-canary"
            else None
        ),
    )

    def upsert(ns, name, image, replicas, **kw):
        calls.append(
            ("deploy", ns, name, image, replicas,
             kw.get("app_name"), kw.get("track"))
        )

    monkeypatch.setattr(release_executor, "upsert_deployment", upsert)
    monkeypatch.setattr(
        release_executor, "wait_for_rollout",
        lambda ns, name, timeout_seconds=None: calls.append(
            ("wait", ns, name, timeout_seconds)
        ),
    )
    return calls


def test_release_lock_blocks_second_release(db):
    rel = seed_release(db, status="pending", gray_stage=0)
    rel2 = Release(
        application_id=rel.application_id,
        environment_id=rel.environment_id,
        version_id=rel.version_id,
        image="nginx:1.29-alpine",
        replicas=10,
        status="pending",
        strategy="canary",
        deployment_name="ops-demo-staging",
        service_name="ops-demo-staging",
    )
    db.add(rel2)
    db.commit()
    db.refresh(rel2)

    lock = acquire_release_lock(db, rel.application_id, rel.id)
    assert lock.release_id == rel.id
    assert acquire_release_lock(db, rel.application_id, rel.id).id == lock.id
    with pytest.raises(ReleaseLockError, match="busy"):
        acquire_release_lock(db, rel2.application_id, rel2.id)

    release_release_lock(db, rel.application_id, rel.id)
    assert db.scalars(select(ReleaseLock)).all() == []
    assert acquire_release_lock(
        db, rel2.application_id, rel2.id
    ).release_id == rel2.id


def test_rollback_release_scales_stable_and_zeroes_canary(db, monkeypatch):
    rel = seed_release(db)
    acquire_release_lock(db, rel.application_id, rel.id)
    calls = mock_rollback_k8s(monkeypatch)

    out = rollback_release(db, rel.id, timeout_seconds=7)
    db.refresh(rel)

    assert out.status == "rolled_back"
    assert rel.status == "rolled_back"
    assert rel.rolled_back_at is not None
    assert rel.finished_at is not None
    assert calls == [
        ("deploy", "staging", "ops-demo-staging-stable",
         "nginx:1.27-alpine", 10, "ops-demo-staging", "stable"),
        ("deploy", "staging", "ops-demo-staging-canary",
         "nginx:1.28-alpine", 0, "ops-demo-staging", "canary"),
        ("wait", "staging", "ops-demo-staging-stable", 7),
    ]
    assert db.scalars(select(ReleaseLock)).all() == []


def test_rollback_rejects_rolling_release(db, monkeypatch):
    rel = seed_release(db, strategy="rolling", gray_stage=0)
    with pytest.raises(ReleaseExecutionError, match="only canary"):
        rollback_release(db, rel.id)
    db.refresh(rel)
    assert rel.status == "succeeded"


def test_apply_gray_to_100_releases_lock(db, monkeypatch):
    rel = seed_release(db, status="running", gray_stage=10)
    acquire_release_lock(db, rel.application_id, rel.id)
    calls = []
    monkeypatch.setattr(
        release_executor, "get_deployment_optional",
        lambda ns, name: (
            {"name": name, "image": "nginx:1.27-alpine"}
            if name == "ops-demo-staging-stable"
            else {"name": name, "image": "nginx:1.28-alpine"}
        ),
    )

    def upsert(ns, name, image, replicas, **kw):
        calls.append((name, image, replicas, kw.get("track")))

    monkeypatch.setattr(release_executor, "upsert_deployment", upsert)
    monkeypatch.setattr(
        release_executor, "wait_for_rollout", lambda *a, **kw: None
    )

    apply_gray_stage(db, rel.id, 50, timeout_seconds=3)
    assert db.scalars(select(ReleaseLock)).all() != []
    out = apply_gray_stage(db, rel.id, 100, timeout_seconds=3)
    db.refresh(rel)
    assert out.status == "succeeded"
    assert rel.gray_stage == 100
    assert db.scalars(select(ReleaseLock)).all() == []
    assert ("ops-demo-staging-canary", "nginx:1.28-alpine", 10, "canary") in calls


def test_execute_endpoint_acquires_lock_and_blocks_second(client, monkeypatch):
    monkeypatch.setattr(
        releases_api, "_execute_in_background", lambda release_id: None
    )
    rel1, app_obj, env, version = setup_api_release(client)
    rel2 = client.post(
        "/api/v1/releases",
        json={
            "application_id": app_obj["id"],
            "environment_id": env["id"],
            "version_id": version["id"],
            "replicas": 10,
            "strategy": "canary",
        },
    ).json()

    first = client.post(f"/api/v1/releases/{rel1['id']}/execute")
    assert first.status_code == 202, first.text
    second = client.post(f"/api/v1/releases/{rel2['id']}/execute")
    assert second.status_code == 409, second.text
    assert "busy" in second.json()["detail"]


def test_gray_endpoint_calls_executor(client, monkeypatch):
    rel, _, _, _ = setup_api_release(client)

    def fake_apply(db, release_id, percent, timeout_seconds=None):
        obj = db.get(Release, release_id)
        obj.gray_stage = percent
        if percent == 100:
            obj.status = "succeeded"
        db.commit()
        db.refresh(obj)
        return obj

    monkeypatch.setattr(releases_api, "apply_gray_stage", fake_apply)

    resp = client.post(
        f"/api/v1/releases/{rel['id']}/gray", json={"percent": 50}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["gray_stage"] == 50

    bad = client.post(
        f"/api/v1/releases/{rel['id']}/gray", json={"percent": 30}
    )
    assert bad.status_code == 422

    def fail(*args, **kwargs):
        raise ReleaseExecutionError("stage busy")

    monkeypatch.setattr(releases_api, "apply_gray_stage", fail)
    err = client.post(
        f"/api/v1/releases/{rel['id']}/gray", json={"percent": 100}
    )
    assert err.status_code == 409


def test_rollback_endpoint_calls_executor(client, monkeypatch):
    rel, _, _, _ = setup_api_release(client)

    def fake_rollback(db, release_id, timeout_seconds=None):
        obj = db.get(Release, release_id)
        obj.status = "rolled_back"
        obj.rolled_back_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(obj)
        return obj

    monkeypatch.setattr(releases_api, "rollback_release", fake_rollback)
    resp = client.post(f"/api/v1/releases/{rel['id']}/rollback")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "rolled_back"
