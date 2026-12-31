from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ApplicationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    repo_url: str | None = Field(default=None, max_length=255)
    default_image: str | None = Field(default=None, max_length=255)


class ApplicationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    repo_url: str | None
    default_image: str | None
    created_at: datetime
    updated_at: datetime


class EnvironmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    namespace: str = Field(min_length=1, max_length=100)
    cluster_name: str = Field(default="ops-lab", max_length=100)


class EnvironmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    cluster_name: str
    namespace: str
    created_at: datetime


class VersionCreate(BaseModel):
    version: str = Field(min_length=1, max_length=50)
    image: str = Field(min_length=1, max_length=255)
    changelog: str | None = None


class VersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    application_id: int
    version: str
    image: str
    changelog: str | None
    created_at: datetime


class ReleaseCreate(BaseModel):
    application_id: int
    environment_id: int
    version_id: int
    replicas: int = Field(default=1, ge=1, le=20)
    image: str | None = Field(default=None, min_length=1, max_length=255)
    strategy: Literal["rolling", "canary"] = "rolling"
    created_by: str | None = Field(default="devops", max_length=100)


class ReleaseUpdate(BaseModel):
    replicas: int | None = Field(default=None, ge=1, le=20)
    image: str | None = Field(default=None, min_length=1, max_length=255)


class ReleaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    application_id: int
    environment_id: int
    version_id: int
    image: str
    replicas: int
    status: str
    deployment_name: str | None
    service_name: str | None
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_message: str | None
    attempt: int
    strategy: str = "rolling"
    gray_stage: int = 0
    stable_deployment: str | None = None
    canary_deployment: str | None = None
    rolled_back_at: datetime | None = None


class ReleaseLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    release_id: int
    step: str
    level: str
    message: str
    created_at: datetime


class GrayRequest(BaseModel):
    percent: Literal[10, 50, 100]
