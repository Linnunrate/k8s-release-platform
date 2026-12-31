from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ReleaseLock


class ReleaseLockError(RuntimeError):
    pass


def acquire_release_lock(
    db: Session, application_id: int, release_id: int
) -> ReleaseLock:
    """Acquire the per-application release lock.

    A second release for the same application is rejected while another
    release is still running. Acquiring the lock for the same release is
    idempotent (the API endpoint and the background executor both call it).
    """
    existing = db.scalar(
        select(ReleaseLock).where(
            ReleaseLock.application_id == application_id
        )
    )
    if existing is not None:
        if existing.release_id == release_id:
            return existing
        raise ReleaseLockError(
            f"application {application_id} is busy with running release "
            f"{existing.release_id}"
        )

    lock = ReleaseLock(
        application_id=application_id, release_id=release_id
    )
    db.add(lock)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ReleaseLockError(
            f"application {application_id} already has a running release"
        ) from exc
    db.refresh(lock)
    return lock


def release_release_lock(
    db: Session, application_id: int, release_id: int | None = None
) -> None:
    """Release the per-application lock, optionally only for one release."""
    stmt = select(ReleaseLock).where(
        ReleaseLock.application_id == application_id
    )
    if release_id is not None:
        stmt = stmt.where(ReleaseLock.release_id == release_id)
    locks = db.scalars(stmt).all()
    if not locks:
        return
    for lock in locks:
        db.delete(lock)
    db.commit()
