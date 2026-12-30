from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import Environment, Release, ReleaseLog
from app.services.k8s import (
    ensure_namespace,
    upsert_deployment,
    upsert_service,
    wait_for_rollout,
)
from app.services.release_state import ensure_transition


class ReleaseExecutionError(RuntimeError):
    pass



def _now() -> datetime:
    return datetime.now(timezone.utc)



def _log(
    db: Session,
    release_id: int,
    step: str,
    message: str,
    level: str = "info",
) -> None:
    db.add(
        ReleaseLog(
            release_id=release_id,
            step=step,
            level=level,
            message=message[:4000],
        )
    )
    db.commit()


def execute_release(
    db: Session,
    release_id: int,
    timeout_seconds: int | None = None,
) -> Release:
    release = db.get(Release, release_id)
    if release is None:
        raise ReleaseExecutionError("release not found")

    try:
        ensure_transition(release.status, "running")
    except ValueError as exc:
        raise ReleaseExecutionError(str(exc)) from exc

    env = db.get(Environment, release.environment_id)
    if env is None:
        raise ReleaseExecutionError("environment not found")

    name = release.deployment_name or f"release-{release.id}"
    service_name = release.service_name or name

    release.status = "running"
    release.attempt = (release.attempt or 0) + 1
    release.started_at = _now()
    release.finished_at = None
    release.error_message = None
    db.commit()
    db.refresh(release)

    _log(
        db, release.id, "start",
        f"attempt {release.attempt} started for {name}",
    )

    try:
        ensure_namespace(env.namespace)
        _log(db, release.id, "namespace", f"namespace {env.namespace} ensured")

        upsert_deployment(
            env.namespace, name, release.image, release.replicas
        )
        _log(
            db, release.id, "deployment",
            f"deployment {name} image={release.image} replicas={release.replicas}",
        )

        upsert_service(env.namespace, service_name, app_name=name)
        _log(
            db, release.id, "service",
            f"service {service_name} ensured",
        )

        wait_for_rollout(
            env.namespace, name, timeout_seconds=timeout_seconds
        )
        _log(db, release.id, "rollout", f"rollout succeeded for {name}")
    except Exception as exc:
        release.status = "failed"
        release.finished_at = _now()
        release.error_message = str(exc)[:2000]
        db.commit()
        db.refresh(release)
        _log(
            db, release.id, "error", str(exc), level="error"
        )
        raise ReleaseExecutionError(str(exc)) from exc

    release.status = "succeeded"
    release.finished_at = _now()
    db.commit()
    db.refresh(release)
    _log(db, release.id, "success", "release succeeded")
    return release
