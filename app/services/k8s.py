from kubernetes import client, config

from app.core.config import settings


def get_core_v1() -> client.CoreV1Api:
    config.load_kube_config(
        config_file=settings.kubeconfig_path,
        context=settings.k8s_context,
    )
    return client.CoreV1Api()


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
