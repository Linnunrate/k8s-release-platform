from kubernetes import client, config
from kubernetes.client.rest import ApiException

from app.core.config import settings


def _load_config():
    config.load_kube_config(
        config_file=settings.kubeconfig_path,
        context=settings.k8s_context,
    )


def get_core_v1() -> client.CoreV1Api:
    _load_config()
    return client.CoreV1Api()


def get_apps_v1() -> client.AppsV1Api:
    _load_config()
    return client.AppsV1Api()


def cluster_health() -> dict:
    core_v1 = get_core_v1()
    version = client.VersionApi().get_code()
    nodes = core_v1.list_node().items
    ready_nodes = sum(
        1
        for node in nodes
        if any(
            condition.type == "Ready" and condition.status == "True"
            for condition in (node.status.conditions or [])
        )
    )
    namespaces = core_v1.list_namespace().items
    return {
        "status": "ok",
        "context": settings.k8s_context,
        "cluster_version": version.git_version,
        "nodes": {"total": len(nodes), "ready": ready_nodes},
        "namespaces": len(namespaces),
    }


def _namespace_summary(ns, created: bool = False) -> dict:
    return {
        "name": ns.metadata.name,
        "created": created,
        "phase": ns.status.phase if ns.status else None,
    }


def ensure_namespace(name: str) -> dict:
    core = get_core_v1()
    try:
        ns = core.read_namespace(name)
        return _namespace_summary(ns, created=False)
    except ApiException as exc:
        if exc.status != 404:
            raise

    try:
        ns = core.create_namespace(body={"metadata": {"name": name}})
    except ApiException as exc:
        if exc.status == 409:
            return _namespace_summary(core.read_namespace(name), created=False)
        raise
    return _namespace_summary(ns, created=True)


def get_namespace(name: str) -> dict:
    ns = get_core_v1().read_namespace(name)
    return _namespace_summary(ns, created=False)


def list_namespaces() -> list[dict]:
    return [
        _namespace_summary(ns, created=False)
        for ns in get_core_v1().list_namespace().items
    ]


def _deployment_summary(dep) -> dict:
    spec = dep.spec
    status = dep.status
    containers = []
    if spec and spec.template and spec.template.spec:
        containers = spec.template.spec.containers or []
    return {
        "namespace": dep.metadata.namespace or "",
        "name": dep.metadata.name or "",
        "image": containers[0].image if containers else "",
        "replicas": (spec.replicas or 0) if spec else 0,
        "ready_replicas": (status.ready_replicas or 0) if status else 0,
        "available_replicas": (status.available_replicas or 0) if status else 0,
        "updated_replicas": (status.updated_replicas or 0) if status else 0,
    }


def create_deployment(
    namespace: str,
    name: str,
    image: str,
    replicas: int = 1,
    container_port: int = 80,
) -> dict:
    body = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {"app": name},
        },
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": {
                    "containers": [
                        {
                            "name": "app",
                            "image": image,
                            "ports": [{"containerPort": container_port}],
                        }
                    ]
                },
            },
        },
    }
    dep = get_apps_v1().create_namespaced_deployment(
        namespace=namespace, body=body
    )
    return _deployment_summary(dep)


def get_deployment(namespace: str, name: str) -> dict:
    dep = get_apps_v1().read_namespaced_deployment(
        name=name, namespace=namespace
    )
    return _deployment_summary(dep)


def _service_summary(svc) -> dict:
    spec = svc.spec
    ports = (spec.ports or []) if spec else []
    port = ports[0] if ports else None
    return {
        "namespace": svc.metadata.namespace or "",
        "name": svc.metadata.name or "",
        "cluster_ip": spec.cluster_ip if spec else None,
        "port": port.port if port else 0,
        "target_port": port.target_port if port else None,
        "selector": (spec.selector or {}) if spec else {},
        "type": (spec.type or "ClusterIP") if spec else "ClusterIP",
    }


def create_service(
    namespace: str,
    name: str,
    app_name: str | None = None,
    port: int = 80,
    target_port: int = 80,
) -> dict:
    selector_app = app_name or name
    body = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {"app": selector_app},
        },
        "spec": {
            "type": "ClusterIP",
            "selector": {"app": selector_app},
            "ports": [
                {
                    "name": "http",
                    "port": port,
                    "targetPort": target_port,
                    "protocol": "TCP",
                }
            ],
        },
    }
    svc = get_core_v1().create_namespaced_service(
        namespace=namespace, body=body
    )
    return _service_summary(svc)


def get_service(namespace: str, name: str) -> dict:
    svc = get_core_v1().read_namespaced_service(
        name=name, namespace=namespace
    )
    return _service_summary(svc)
