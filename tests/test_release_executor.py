from sqlalchemy import create_engine, select

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.db.base import Base
from app.models import Application, Environment, Release, ReleaseLog, Version
from app.services import release_executor
from app.services.release_executor import (
    ReleaseExecutionError,
    execute_release,
)


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'exec.db'}",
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


def seed_release(db, status="pending"):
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
        image="nginx:1.27-alpine",
        replicas=1,
        status=status,
        deployment_name="ops-demo-staging",
        service_name="ops-demo-staging",
        attempt=0,
    )
    db.add(rel)
    db.commit()
    db.refresh(rel)
    return rel


def mock_k8s(monkeypatch, wait=None):
    calls = []
    monkeypatch.setattr(
        release_executor, "ensure_namespace",
        lambda ns: calls.append(("ns", ns)),
    )
    monkeypatch.setattr(
        release_executor, "upsert_deployment",
        lambda ns, name, image, replicas: calls.append(
            ("deploy", ns, name, image, replicas)
        ),
    )
    monkeypatch.setattr(
        release_executor, "upsert_service",
        lambda ns, name, app_name=None: calls.append(
            ("service", ns, name, app_name)
        ),
    )
    monkeypatch.setattr(
        release_executor, "wait_for_rollout",
        wait or (lambda ns, name, timeout_seconds=None: calls.append(
            ("wait", ns, name, timeout_seconds)
        )),
    )
    return calls


def test_execute_release_success(db, monkeypatch):
    rel = seed_release(db)
    calls = mock_k8s(monkeypatch)

    out = execute_release(db, rel.id, timeout_seconds=7)
    db.refresh(rel)

    assert out.status == "succeeded"
    assert rel.status == "succeeded"
    assert rel.attempt == 1
    assert rel.started_at is not None
    assert rel.finished_at is not None
    assert rel.error_message is None
    assert calls[0] == ("ns", "staging")
    assert calls[1] == (
        "deploy", "staging", "ops-demo-staging", "nginx:1.27-alpine", 1
    )
    assert calls[2] == ("service", "staging", "ops-demo-staging", "ops-demo-staging")
    assert calls[3] == ("wait", "staging", "ops-demo-staging", 7)


def test_execute_release_timeout_marks_failed(db, monkeypatch):
    rel = seed_release(db)

    def fail_wait(ns, name, timeout_seconds=None):
        raise RuntimeError("rollout timed out after 3s: staging/ops-demo-staging")

    mock_k8s(monkeypatch, wait=fail_wait)

    with pytest.raises(ReleaseExecutionError):
        execute_release(db, rel.id, timeout_seconds=3)

    db.refresh(rel)
    assert rel.status == "failed"
    assert rel.attempt == 1
    assert rel.finished_at is not None
    assert "timed out" in rel.error_message


def test_execute_release_retry_from_failed(db, monkeypatch):
    rel = seed_release(db, status="failed")
    rel.attempt = 1
    rel.error_message = "old error"
    db.commit()
    mock_k8s(monkeypatch)

    out = execute_release(db, rel.id)

    assert out.status == "succeeded"
    assert out.attempt == 2
    assert out.error_message is None


def test_execute_release_rejects_succeeded(db, monkeypatch):
    rel = seed_release(db, status="succeeded")
    mock_k8s(monkeypatch)

    with pytest.raises(ReleaseExecutionError):
        execute_release(db, rel.id)

    db.refresh(rel)
    assert rel.status == "succeeded"
    assert rel.attempt == 0

def test_execute_release_writes_logs(db, monkeypatch):
    rel = seed_release(db)
    mock_k8s(monkeypatch)

    execute_release(db, rel.id)

    logs = db.scalars(
        select(ReleaseLog)
        .where(ReleaseLog.release_id == rel.id)
        .order_by(ReleaseLog.id)
    ).all()
    assert [x.step for x in logs] == [
        "start",
        "namespace",
        "deployment",
        "service",
        "rollout",
        "success",
    ]
    assert all(x.level == "info" for x in logs)


def test_failed_release_writes_error_log(db, monkeypatch):
    rel = seed_release(db)

    def fail_wait(ns, name, timeout_seconds=None):
        raise RuntimeError("rollout timed out after 3s")

    mock_k8s(monkeypatch, wait=fail_wait)

    with pytest.raises(ReleaseExecutionError):
        execute_release(db, rel.id, timeout_seconds=3)

    db.refresh(rel)
    logs = db.scalars(
        select(ReleaseLog)
        .where(ReleaseLog.release_id == rel.id)
        .order_by(ReleaseLog.id)
    ).all()
    assert logs[0].step == "start"
    assert logs[-1].step == "error"
    assert logs[-1].level == "error"
    assert "timed out" in logs[-1].message
