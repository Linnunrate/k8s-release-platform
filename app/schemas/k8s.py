from pydantic import BaseModel, Field

K8S_NAME = r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"


class NamespaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=63, pattern=K8S_NAME)


class NamespaceRead(BaseModel):
    name: str
    created: bool = False
    phase: str | None = None


class DeploymentCreate(BaseModel):
    namespace: str = Field(default="default", min_length=1, max_length=63)
    name: str = Field(min_length=1, max_length=63, pattern=K8S_NAME)
    image: str = Field(min_length=1, max_length=255)
    replicas: int = Field(default=1, ge=1, le=20)
    container_port: int = Field(default=80, ge=1, le=65535)


class DeploymentRead(BaseModel):
    namespace: str
    name: str
    image: str
    replicas: int
    total_replicas: int = 0
    ready_replicas: int
    available_replicas: int
    updated_replicas: int


class ServiceCreate(BaseModel):
    namespace: str = Field(default="default", min_length=1, max_length=63)
    name: str = Field(min_length=1, max_length=63, pattern=K8S_NAME)
    app_name: str | None = Field(
        default=None, max_length=63, pattern=K8S_NAME
    )
    port: int = Field(default=80, ge=1, le=65535)
    target_port: int = Field(default=80, ge=1, le=65535)


class ServiceRead(BaseModel):
    namespace: str
    name: str
    cluster_ip: str | None
    port: int
    target_port: int | str | None
    selector: dict[str, str]
    type: str
