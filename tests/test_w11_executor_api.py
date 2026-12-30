def make_release(client):
    app_obj = client.post(
        "/api/v1/applications", json={"name": "ops-demo"}
    ).json()
    env = client.post(
        "/api/v1/environments",
        json={"name": "staging", "namespace": "staging"},
    ).json()
    ver = client.post(
        f"/api/v1/applications/{app_obj['id']}/versions",
        json={"version": "v1", "image": "nginx:1.27-alpine"},
    ).json()
    resp = client.post(
        "/api/v1/releases",
        json={
            "application_id": app_obj["id"],
            "environment_id": env["id"],
            "version_id": ver["id"],
        },
    )
    assert resp.status_code == 201
    return resp.json()


def test_execute_endpoint_schedules_background(client, monkeypatch):
    release = make_release(client)
    called = []
    monkeypatch.setattr(
        "app.api.releases._execute_in_background",
        lambda rid: called.append(rid),
    )

    resp = client.post(f"/api/v1/releases/{release['id']}/execute")
    assert resp.status_code == 202
    assert called == [release["id"]]

    logs = client.get(f"/api/v1/releases/{release['id']}/logs")
    assert logs.status_code == 200
    assert logs.json() == []
    assert client.get("/api/v1/releases/999/logs").status_code == 404
