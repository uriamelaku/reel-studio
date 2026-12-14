import time

from fastapi.testclient import TestClient

from app.config import settings


def wait(c, pid, h):
    for _ in range(180):
        st = c.get(f"/api/projects/{pid}", headers=h).json()
        if st["state"] in ("done", "error"):
            return st
        time.sleep(1)
    raise AssertionError("timeout")


def test_api_flow(footage, tmp_path, monkeypatch):
    object.__setattr__(settings, "app_password", "test-pass")
    object.__setattr__(settings, "data_dir", tmp_path / "projects")
    object.__setattr__(settings, "cache_dir_env", str(tmp_path / "cache"))
    object.__setattr__(settings, "trends_file", tmp_path / "trends.json")
    monkeypatch.setenv("ANALYZER", "fake")
    from app.api import app

    with TestClient(app) as c:
        assert c.get("/api/styles").status_code == 401
        assert c.post("/api/login", json={"password": "nope"}).status_code == 401
        h = {"Authorization": "Bearer test-pass"}
        assert len(c.get("/api/styles", headers=h).json()) == 5

        files = [("files", (p.name, p.read_bytes())) for p in sorted(footage.iterdir())]
        pid = c.post("/api/projects", files=files, headers=h).json()["id"]
        assert c.post(f"/api/projects/{pid}/generate", json={"variants": 1}, headers=h).status_code == 200
        st = wait(c, pid, h)
        assert st["state"] == "done", st
        v = st["result"]["variants"][0]
        r = c.get(v["urls"][0], headers=h)
        assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and len(r.content) > 10_000
        assert c.get(v["cover_url"], headers=h).status_code == 200

        assert c.post(f"/api/projects/{pid}/variants/1/edit", json={"hook_text": "חדש"}, headers=h).status_code == 200
        st = wait(c, pid, h)
        assert st["result"]["variants"][0]["edl"]["hook_text"] == "חדש" and st["result"]["variants"][0]["version"] == 2

        hist = c.get("/api/projects", headers=h).json()
        assert hist[0]["id"] == pid and hist[0]["cover_url"]

        assert c.put("/api/trends", json={"text": "A - B - 120 - pop"}, headers=h).json()["saved"] == 1
        assert c.get("/api/trends", headers=h).json()["songs"][0]["title"] == "A"

        assert c.get(f"/api/projects/{pid}/files/../../.env", headers=h).status_code == 404
        assert c.get("/api/projects/../../etc", headers=h).status_code == 404
