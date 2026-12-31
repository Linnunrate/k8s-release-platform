from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import Environment, Release, ReleaseLog
from app.services.k8s import (
    delete_deployment,
    ensure_namespace,
    get_deployment_optional,
    upsert_deployment,
    upsert_service,
    wait_for_rollout,
)
from app.services.release_locks import (
    ReleaseLockError,
    acquire_release_lock,
    release_release_lock,
)
from app.services.release_state import ensure_transition


class ReleaseExecutionError(RuntimeError):
    pass


GRAY_PERCENTAGES = (10, 50, 100)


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


def compute_gray_replicas(total: int, percent: int) -> tuple[int, int]:
    """Return (stable_replicas, canary_replicas) for a total Pod count.

    For total=10 the three stages are exact: 9+1, 5+5, 0+10.
    For smaller totals 10%/50% keep at least one canary Pod; 100% is exact.
    """
    if total < 1:
        raise ValueError("total replicas must be >= 1")
    if percent not in GRAY_PERCENTAGES:
        raise ValueError(f"unsupported gray percent: {percent}")
    if percent == 100:
        canary = total
    else:
        canary = max(1, int(total * percent / 100 + 0.5))
        if total >= 2:
            canary = min(canary, total - 1)
        else:
            canary = 1
    return total - canary, canary


def _canary_names(release: Release, name: str) -> tuple[str, str]:
    return (
        release.stable_deployment or f"{name}-stable",
        release.canary_deployment or f"{name}-canary",
    )


def _start_canary(
    db: Session,
    release: Release,
    env: Environment,
    name: str,
    service_name: str,
    timeout_seconds: int | None,
) -> None:
    if release.replicas < 10:
        raise ReleaseExecutionError(
            "canary strategy requires replicas >= 10 for an exact 10% stage"
        )

    stable_name, canary_name = _canary_names(release, name)
    legacy = get_deployment_optional(env.namespace, name)
    stable = get_deployment_optional(env.namespace, stable_name)
    old_image = (
        (stable or {}).get("image")
        or (legacy or {}).get("image")
    )
    if not old_image:
        raise ReleaseExecutionError(
            f"canary release requires an existing stable deployment for {name}"
        )

    if legacy is not None and name not in (stable_name, canary_name):
        delete_deployment(env.namespace, name)
        _log(
            db, release.id, "stable",
            f"legacy deployment {name} removed; stable base image={old_image}",
        )

    stable_replicas, canary_replicas = compute_gray_replicas(
        release.replicas, 10
    )
    upsert_deployment(
        env.namespace, stable_name, old_image, stable_replicas,
        app_name=name, track="stable",
    )
    _log(
        db, release.id, "stable",
        f"deployment {stable_name} image={old_image} "
        f"replicas={stable_replicas} track=stable",
    )

    upsert_service(env.namespace, service_name, app_name=name)
    _log(
        db, release.id, "service",
        f"service {service_name} selector app={name}",
    )

    upsert_deployment(
        env.namespace, canary_name, release.image, canary_replicas,
        app_name=name, track="canary",
    )
    _log(
        db, release.id, "canary",
        f"deployment {canary_name} image={release.image} "
        f"replicas={canary_replicas} track=canary",
    )

    wait_for_rollout(
        env.namespace, stable_name, timeout_seconds=timeout_seconds
    )
    wait_for_rollout(
        env.namespace, canary_name, timeout_seconds=timeout_seconds
    )
    _log(
        db, release.id, "rollout",
        f"canary 10% ready: stable={stable_name} replicas={stable_replicas}, "
        f"canary={canary_name} replicas={canary_replicas}",
    )

    release.stable_deployment = stable_name
    release.canary_deployment = canary_name
    release.gray_stage = 10
    release.finished_at = None
    db.commit()
    db.refresh(release)
    _log(
        db, release.id, "gray",
        f"gray stage 10%: stable={stable_replicas}, canary={canary_replicas}",
    )


def apply_gray_stage(
    db: Session,
    release_id: int,
    percent: int,
    timeout_seconds: int | None = None,
) -> Release:
    """Promote a running canary release to the next stage (50% or 100%)."""
    release = db.get(Release, release_id)
    if release is None:
        raise ReleaseExecutionError("release not found")
    if (release.strategy or "rolling") != "canary":
        raise ReleaseExecutionError("release is not using canary strategy")
    if release.status != "running":
        raise ReleaseExecutionError(
            f"release cannot be promoted from status '{release.status}'"
        )
    if percent not in GRAY_PERCENTAGES:
        raise ReleaseExecutionError(f"unsupported gray percent: {percent}")
    if percent <= (release.gray_stage or 0):
        raise ReleaseExecutionError(
            f"gray stage must advance: current={release.gray_stage}, target={percent}"
        )

    env = db.get(Environment, release.environment_id)
    if env is None:
        raise ReleaseExecutionError("environment not found")

    name = release.deployment_name or f"release-{release.id}"
    stable_name, canary_name = _canary_names(release, name)
    app_name = name
    try:
        stable = get_deployment_optional(env.namespace, stable_name)
        canary = get_deployment_optional(env.namespace, canary_name)
        if stable is None or canary is None:
            raise ReleaseExecutionError(
                f"canary deployments not found: {stable_name}/{canary_name}"
            )

        stable_replicas, canary_replicas = compute_gray_replicas(
            release.replicas, percent
        )
        upsert_deployment(
            env.namespace, stable_name, stable["image"], stable_replicas,
            app_name=app_name, track="stable",
        )
        upsert_deployment(
            env.namespace, canary_name, canary["image"], canary_replicas,
            app_name=app_name, track="canary",
        )
        if stable_replicas > 0:
            wait_for_rollout(
                env.namespace, stable_name, timeout_seconds=timeout_seconds
            )
        wait_for_rollout(
            env.namespace, canary_name, timeout_seconds=timeout_seconds
        )

        release.gray_stage = percent
        if percent == 100:
            release.status = "succeeded"
            release.finished_at = _now()
        db.commit()
        db.refresh(release)
        _log(
            db, release.id, "gray",
            f"gray stage {percent}%: stable={stable_replicas}, "
            f"canary={canary_replicas}",
        )
        if percent == 100:
            _log(db, release.id, "success", "release succeeded")
            release_release_lock(db, release.application_id, release.id)
        return release
    except Exception as exc:
        release.status = "failed"
        release.finished_at = _now()
        release.error_message = str(exc)[:2000]
        db.commit()
        db.refresh(release)
        _log(db, release.id, "error", str(exc), level="error")
        release_release_lock(db, release.application_id, release.id)
        raise ReleaseExecutionError(str(exc)) from exc


def rollback_release(
    db: Session,
    release_id: int,
    timeout_seconds: int | None = None,
) -> Release:
    """Roll a canary release back to its stable Deployment.

    Stable is scaled to the original replica count, canary is scaled to 0,
    and the release enters the terminal ROLLED_BACK state.
    """
    release = db.get(Release, release_id)
    if release is None:
        raise ReleaseExecutionError("release not found")
    if (release.strategy or "rolling") != "canary":
        raise ReleaseExecutionError(
            "only canary releases can be rolled back"
        )
    if release.status == "rolled_back":
        return release
    if release.status not in ("running", "succeeded", "failed"):
        raise ReleaseExecutionError(
            f"release cannot be rolled back from status '{release.status}'"
        )
    if not release.stable_deployment or not release.canary_deployment:
        raise ReleaseExecutionError(
            "canary deployments are not initialized for this release"
        )
    try:
        ensure_transition(release.status, "rolled_back")
    except ValueError as exc:
        raise ReleaseExecutionError(str(exc)) from exc

    env = db.get(Environment, release.environment_id)
    if env is None:
        raise ReleaseExecutionError("environment not found")

    name = release.deployment_name or f"release-{release.id}"
    stable_name = release.stable_deployment
    canary_name = release.canary_deployment
    stable = get_deployment_optional(env.namespace, stable_name)
    if stable is None:
        raise ReleaseExecutionError(
            f"stable deployment not found: {stable_name}"
        )
    old_image = stable["image"]
    canary = get_deployment_optional(env.namespace, canary_name)
    canary_image = (canary or {}).get("image") or release.image

    _log(
        db, release.id, "rollback",
        f"rollback started: stable={stable_name} image={old_image} "
        f"replicas={release.replicas}, canary={canary_name} replicas=0",
    )
    upsert_deployment(
        env.namespace, stable_name, old_image, release.replicas,
        app_name=name, track="stable",
    )
    _log(
        db, release.id, "stable",
        f"deployment {stable_name} image={old_image} "
        f"replicas={release.replicas} track=stable",
    )
    upsert_deployment(
        env.namespace, canary_name, canary_image, 0,
        app_name=name, track="canary",
    )
    _log(
        db, release.id, "canary",
        f"deployment {canary_name} scaled to 0 track=canary",
    )
    try:
        wait_for_rollout(
            env.namespace, stable_name, timeout_seconds=timeout_seconds
        )
    except Exception as exc:
        _log(db, release.id, "error", str(exc), level="error")
        raise ReleaseExecutionError(str(exc)) from exc

    release.status = "rolled_back"
    release.rolled_back_at = _now()
    release.finished_at = _now()
    db.commit()
    db.refresh(release)
    _log(db, release.id, "rollout", f"rollout succeeded for {stable_name}")
    _log(
        db, release.id, "rolled_back",
        f"release rolled back: stable={stable_name} "
        f"replicas={release.replicas}, canary replicas=0",
    )
    release_release_lock(db, release.application_id, release.id)
    return release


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

    try:
        acquire_release_lock(db, release.application_id, release.id)
    except ReleaseLockError as exc:
        raise ReleaseExecutionError(str(exc)) from exc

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

        if (release.strategy or "rolling") == "canary":
            _start_canary(
                db, release, env, name, service_name, timeout_seconds
            )
            return release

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
        release_release_lock(db, release.application_id, release.id)
        raise ReleaseExecutionError(str(exc)) from exc

    release.status = "succeeded"
    release.finished_at = _now()
    db.commit()
    db.refresh(release)
    _log(db, release.id, "success", "release succeeded")
    release_release_lock(db, release.application_id, release.id)
    return release
