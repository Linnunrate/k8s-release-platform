from fastapi import APIRouter, HTTPException
from kubernetes.client.rest import ApiException

from app.schemas.k8s import (
    DeploymentCreate,
    DeploymentRead,
    NamespaceCreate,
    NamespaceRead,
    ServiceCreate,
    ServiceRead,
)
from app.services import k8s as k8s_service

router = APIRouter(prefix="/api/v1/k8s", tags=["k8s"])


def _http_error(exc: ApiException) -> HTTPException:
    if exc.status == 404:
        return HTTPException(404, "kubernetes resource not found")
    if exc.status == 409:
        return HTTPException(409, "kubernetes resource already exists")
    if exc.status == 422:
        return HTTPException(422, "invalid kubernetes resource")
    if exc.status == 403:
        return HTTPException(403, "kubernetes permission denied")
    return HTTPException(502, f"kubernetes error: {exc.reason or exc}")


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ApiException as exc:
        raise _http_error(exc) from exc


@router.get("/health")
def k8s_health():
    try:
        return k8s_service.cluster_health()
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"kubernetes unavailable: {exc}"
        ) from exc


@router.post("/namespaces", response_model=NamespaceRead, status_code=201)
def create_namespace(payload: NamespaceCreate):
    return _run(k8s_service.ensure_namespace, payload.name)


@router.get("/namespaces", response_model=list[NamespaceRead])
def list_namespaces():
    return _run(k8s_service.list_namespaces)


@router.get("/namespaces/{name}", response_model=NamespaceRead)
def get_namespace(name: str):
    return _run(k8s_service.get_namespace, name)


@router.post("/deployments", response_model=DeploymentRead, status_code=201)
def create_deployment(payload: DeploymentCreate):
    return _run(
        k8s_service.create_deployment,
        namespace=payload.namespace,
        name=payload.name,
        image=payload.image,
        replicas=payload.replicas,
        container_port=payload.container_port,
    )


@router.get(
    "/deployments/{namespace}/{name}", response_model=DeploymentRead
)
def get_deployment(namespace: str, name: str):
    return _run(k8s_service.get_deployment, namespace, name)


@router.post("/services", response_model=ServiceRead, status_code=201)
def create_service(payload: ServiceCreate):
    return _run(
        k8s_service.create_service,
        namespace=payload.namespace,
        name=payload.name,
        app_name=payload.app_name,
        port=payload.port,
        target_port=payload.target_port,
    )


@router.get("/services/{namespace}/{name}", response_model=ServiceRead)
def get_service(namespace: str, name: str):
    return _run(k8s_service.get_service, namespace, name)
