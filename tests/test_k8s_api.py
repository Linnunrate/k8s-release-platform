import pytest
from kubernetes.client.rest import ApiException

from app.api import k8s as k8s_api

NS = {"name": "release-demo", "created": True, "phase": "Active"}
DEP = {
    "namespace": "release-demo",
    "name": "nginx-demo",
    "image": "nginx:1.27-alpine",
    "replicas": 1,
    "ready_replicas": 1,
    "available_replicas": 1,
    "updated_replicas": 1,
}
SVC = {
    "namespace": "release-demo",
    "name": "nginx-demo",
    "cluster_ip": "10.96.172.57",
    "port": 80,
    "target_port": 80,
    "selector": {"app": "nginx-demo"},
    "type": "ClusterIP",
}


def test_create_namespace(client, monkeypatch):
    seen = {}

    def fake_ensure(name):
        seen["name"] = name
        return {"name": name, "created": True, "phase": "Active"}

    monkeypatch.setattr(
        k8s_api.k8s_service, "ensure_namespace", fake_ensure
    )
    resp = client.post(
        "/api/v1/k8s/namespaces", json={"name": "release-demo"}
    )
    assert resp.status_code == 201
    assert resp.json()["created"] is True
    assert seen["name"] == "release-demo"


def test_list_and_get_namespace(client, monkeypatch):
    monkeypatch.setattr(
        k8s_api.k8s_service,
        "list_namespaces",
        lambda: [{**NS, "created": False}],
    )
    monkeypatch.setattr(
        k8s_api.k8s_service,
        "get_namespace",
        lambda name: {**NS, "name": name, "created": False},
    )

    listed = client.get("/api/v1/k8s/namespaces")
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "release-demo"

    got = client.get("/api/v1/k8s/namespaces/release-demo")
    assert got.status_code == 200
    assert got.json()["created"] is False


def test_create_and_get_deployment(client, monkeypatch):
    captured = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return {
            **DEP,
            "namespace": kwargs["namespace"],
            "name": kwargs["name"],
            "image": kwargs["image"],
            "replicas": kwargs["replicas"],
        }

    monkeypatch.setattr(
        k8s_api.k8s_service, "create_deployment", fake_create
    )
    monkeypatch.setattr(
        k8s_api.k8s_service,
        "get_deployment",
        lambda namespace, name: {
            **DEP,
            "namespace": namespace,
            "name": name,
        },
    )

    payload = {
        "namespace": "release-demo",
        "name": "nginx-demo",
        "image": "nginx:1.27-alpine",
        "replicas": 1,
    }
    created = client.post("/api/v1/k8s/deployments", json=payload)
    assert created.status_code == 201
    assert captured["image"] == "nginx:1.27-alpine"

    got = client.get(
        "/api/v1/k8s/deployments/release-demo/nginx-demo"
    )
    assert got.status_code == 200
    assert got.json()["ready_replicas"] == 1


def test_create_and_get_service(client, monkeypatch):
    monkeypatch.setattr(
        k8s_api.k8s_service,
        "create_service",
        lambda **kwargs: {**SVC, "name": kwargs["name"]},
    )
    monkeypatch.setattr(
        k8s_api.k8s_service,
        "get_service",
        lambda namespace, name: {
            **SVC,
            "namespace": namespace,
            "name": name,
        },
    )

    created = client.post(
        "/api/v1/k8s/services",
        json={
            "namespace": "release-demo",
            "name": "nginx-demo",
            "app_name": "nginx-demo",
            "port": 80,
            "target_port": 80,
        },
    )
    assert created.status_code == 201
    assert created.json()["cluster_ip"] == "10.96.172.57"

    got = client.get("/api/v1/k8s/services/release-demo/nginx-demo")
    assert got.status_code == 200
    assert got.json()["port"] == 80


def test_invalid_deployment_name_returns_422(client):
    resp = client.post(
        "/api/v1/k8s/deployments",
        json={
            "namespace": "default",
            "name": "Bad_Name",
            "image": "nginx:1.27-alpine",
        },
    )
    assert resp.status_code == 422


@pytest.mark.parametrize(
    ("k8s_status", "expected"),
    [(404, 404), (409, 409), (422, 422), (403, 403), (500, 502)],
)
def test_k8s_error_mapping(
    client, monkeypatch, k8s_status, expected
):
    def boom(name):
        raise ApiException(status=k8s_status, reason="boom")

    monkeypatch.setattr(
        k8s_api.k8s_service, "get_namespace", boom
    )
    resp = client.get("/api/v1/k8s/namespaces/release-demo")
    assert resp.status_code == expected


def test_k8s_health_unavailable(client, monkeypatch):
    def boom():
        raise RuntimeError("no cluster")

    monkeypatch.setattr(
        k8s_api.k8s_service, "cluster_health", boom
    )
    resp = client.get("/api/v1/k8s/health")
    assert resp.status_code == 503
