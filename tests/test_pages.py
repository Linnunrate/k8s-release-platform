def test_releases_page(client):
    resp = client.get("/releases")
    assert resp.status_code == 200
    assert "发布进度" in resp.text
    assert "/api/v1/release" in resp.text
    assert "灰度 50%" in resp.text
    assert "灰度 100%" in resp.text
    assert "回滚" in resp.text



def test_root_redirects_to_releases(client):
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code in (302, 307)
    assert resp.headers["location"] == "/releases"
