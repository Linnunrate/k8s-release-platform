def make_prereqs(client, app_name="ops-demo", env_name="staging"):
    app_obj = client.post(
        "/api/v1/applications", json={"name": app_name}
    ).json()
    env = client.post(
        "/api/v1/environments",
        json={"name": env_name, "namespace": env_name},
    ).json()
    version = client.post(
        f"/api/v1/applications/{app_obj['id']}/versions",
        json={"version": "v1", "image": "nginx:1.27"},
    ).json()
    return app_obj, env, version


def test_release_crud_flow(client):
    app_obj, env, version = make_prereqs(client)
    resp = client.post(
        "/api/v1/releases",
        json={
            "application_id": app_obj["id"],
            "environment_id": env["id"],
            "version_id": version["id"],
            "replicas": 2,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "pending"
    assert data["image"] == "nginx:1.27"
    assert data["deployment_name"] == "ops-demo-staging"
    assert data["service_name"] == "ops-demo-staging"
    rid = data["id"]

    assert client.get(f"/api/v1/releases/{rid}").status_code == 200
    assert [r["id"] for r in client.get("/api/v1/releases").json()] == [rid]

    patch = client.patch(
        f"/api/v1/releases/{rid}",
        json={"replicas": 3, "image": "nginx:1.27-alpine"},
    )
    assert patch.status_code == 200
    assert patch.json()["replicas"] == 3
    assert patch.json()["image"] == "nginx:1.27-alpine"

    assert client.delete(f"/api/v1/releases/{rid}").status_code == 204
    assert client.get(f"/api/v1/releases/{rid}").status_code == 404


def test_release_validation(client):
    app1, env, _ = make_prereqs(client, "ops-demo", "staging")
    app2, _, version2 = make_prereqs(client, "ops-api", "prod")

    resp = client.post(
        "/api/v1/releases",
        json={
            "application_id": app1["id"],
            "environment_id": env["id"],
            "version_id": version2["id"],
        },
    )
    assert resp.status_code == 400

    resp = client.post(
        "/api/v1/releases",
        json={
            "application_id": 999,
            "environment_id": env["id"],
            "version_id": version2["id"],
        },
    )
    assert resp.status_code == 404

    resp = client.post(
        "/api/v1/releases",
        json={
            "application_id": app2["id"],
            "environment_id": 999,
            "version_id": version2["id"],
        },
    )
    assert resp.status_code == 404

    resp = client.post(
        "/api/v1/releases",
        json={
            "application_id": app2["id"],
            "environment_id": env["id"],
            "version_id": version2["id"],
            "replicas": 0,
        },
    )
    assert resp.status_code == 422


def test_release_list_filters(client):
    app1, env1, version1 = make_prereqs(client, "ops-demo", "staging")
    app2, env2, version2 = make_prereqs(client, "ops-api", "prod")

    r1 = client.post(
        "/api/v1/releases",
        json={
            "application_id": app1["id"],
            "environment_id": env1["id"],
            "version_id": version1["id"],
        },
    ).json()
    r2 = client.post(
        "/api/v1/releases",
        json={
            "application_id": app2["id"],
            "environment_id": env2["id"],
            "version_id": version2["id"],
        },
    ).json()

    assert len(client.get("/api/v1/releases").json()) == 2
    assert [
        x["id"]
        for x in client.get(
            f"/api/v1/releases?application_id={app1['id']}"
        ).json()
    ] == [r1["id"]]
    assert [x["id"] for x in client.get("/api/v1/releases?limit=1").json()] == [
        r2["id"]
    ]
    assert client.get("/api/v1/releases?status=succeeded").json() == []


def test_duplicate_conflicts(client):
    app_obj, _, _ = make_prereqs(client)
    assert (
        client.post("/api/v1/applications", json={"name": "ops-demo"}).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/applications/{app_obj['id']}/versions",
            json={"version": "v1", "image": "x"},
        ).status_code
        == 409
    )


def test_missing_release_404(client):
    assert client.get("/api/v1/releases/999").status_code == 404
    assert client.patch("/api/v1/releases/999", json={"replicas": 2}).status_code == 404
    assert client.delete("/api/v1/releases/999").status_code == 404
