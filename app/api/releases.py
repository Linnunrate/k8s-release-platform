import re


from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session


from app.db.session import get_db
from app.models import Application, Environment, Release, Version
from app.schemas.release import ReleaseCreate, ReleaseRead, ReleaseUpdate

router = APIRouter(prefix="/api/v1/releases", tags=["releases"])


def _resource_name(app_name: str, env_name: str) -> str:
    raw = re.sub(r"[^a-z0-9-]+", "-", f"{app_name}-{env_name}".lower())
    return raw.strip("-")[:63].rstrip("-") or "release"


def _get_release(db: Session, release_id: int) -> Release:
    obj = db.get(Release, release_id)
    if obj is None:
        raise HTTPException(404, "release not found")
    return obj


@router.post("", response_model=ReleaseRead, status_code=201)
def create_release(payload: ReleaseCreate, db: Session = Depends(get_db)):
    app_obj = db.get(Application, payload.application_id)
    if app_obj is None:
        raise HTTPException(404, "application not found")

    env = db.get(Environment, payload.environment_id)
    if env is None:
        raise HTTPException(404, "environment not found")

    version = db.get(Version, payload.version_id)
    if version is None:
        raise HTTPException(404, "version not found")
    if version.application_id != app_obj.id:
        raise HTTPException(400, "version does not belong to application")

    name = _resource_name(app_obj.name, env.name)
    obj = Release(
        application_id=app_obj.id,
        environment_id=env.id,
        version_id=version.id,
        image=payload.image or version.image,
        replicas=payload.replicas,
        status="pending",
        deployment_name=name,
        service_name=name,
        created_by=payload.created_by or "devops",
    )
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("", response_model=list[ReleaseRead])
def list_releases(
    application_id: int | None = None,
    environment_id: int | None = None,
    status: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    stmt = select(Release).order_by(Release.id.desc())
    if application_id is not None:
        stmt = stmt.where(Release.application_id == application_id)
    if environment_id is not None:
        stmt = stmt.where(Release.environment_id == environment_id)
    if status is not None:
        stmt = stmt.where(Release.status == status)
    return db.scalars(stmt.offset(offset).limit(limit)).all()


@router.get("/{release_id}", response_model=ReleaseRead)
def get_release(release_id: int, db: Session = Depends(get_db)):
    return _get_release(db, release_id)


@router.patch("/{release_id}", response_model=ReleaseRead)
def update_release(
    release_id: int,
    payload: ReleaseUpdate,
    db: Session = Depends(get_db),
):
    obj = _get_release(db, release_id)
    if obj.status != "pending":
        raise HTTPException(409, "only pending release can be updated")

    data = payload.model_dump(exclude_unset=True, exclude_none=True)
    for key, value in data.items():
        setattr(obj, key, value)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{release_id}", status_code=204)
def delete_release(release_id: int, db: Session = Depends(get_db)) -> Response:
    obj = _get_release(db, release_id)
    if obj.status != "pending":
        raise HTTPException(409, "only pending release can be deleted")
    db.delete(obj)
    db.commit()
    return Response(status_code=204)
