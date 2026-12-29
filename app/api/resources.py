from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import Application, Environment, Version
from app.schemas.release import (
    ApplicationCreate,
    ApplicationRead,
    EnvironmentCreate,
    EnvironmentRead,
    VersionCreate,
    VersionRead,
)

router = APIRouter(prefix="/api/v1", tags=["resources"])


@router.post("/applications", response_model=ApplicationRead, status_code=201)
def create_application(payload: ApplicationCreate, db: Session = Depends(get_db)):
    obj = Application(**payload.model_dump())
    db.add(obj)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "application name already exists") from exc
    db.refresh(obj)
    return obj


@router.get("/applications", response_model=list[ApplicationRead])
def list_applications(db: Session = Depends(get_db)):
    return db.scalars(select(Application).order_by(Application.id)).all()


@router.get("/applications/{application_id}", response_model=ApplicationRead)
def get_application(application_id: int, db: Session = Depends(get_db)):
    obj = db.get(Application, application_id)
    if obj is None:
        raise HTTPException(404, "application not found")
    return obj


@router.post("/environments", response_model=EnvironmentRead, status_code=201)
def create_environment(payload: EnvironmentCreate, db: Session = Depends(get_db)):
    obj = Environment(**payload.model_dump())
    db.add(obj)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "environment name or namespace already exists") from exc
    db.refresh(obj)
    return obj


@router.get("/environments", response_model=list[EnvironmentRead])
def list_environments(db: Session = Depends(get_db)):
    return db.scalars(select(Environment).order_by(Environment.id)).all()


@router.post(
    "/applications/{application_id}/versions",
    response_model=VersionRead,
    status_code=201,
)
def create_version(
    application_id: int,
    payload: VersionCreate,
    db: Session = Depends(get_db),
):
    if db.get(Application, application_id) is None:
        raise HTTPException(404, "application not found")
    obj = Version(application_id=application_id, **payload.model_dump())
    db.add(obj)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "version already exists for application") from exc
    db.refresh(obj)
    return obj


@router.get(
    "/applications/{application_id}/versions",
    response_model=list[VersionRead],
)
def list_versions(application_id: int, db: Session = Depends(get_db)):
    if db.get(Application, application_id) is None:
        raise HTTPException(404, "application not found")
    stmt = (
        select(Version)
        .where(Version.application_id == application_id)
        .order_by(Version.id)
    )
    return db.scalars(stmt).all()





