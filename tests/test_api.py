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


def test_chunked_upload_resumes(footage, tmp_path, monkeypatch):
    object.__setattr__(settings, "app_password", "test-pass")
    object.__setattr__(settings, "data_dir", tmp_path / "projects")
    from app.api import app
    h = {"Authorization": "Bearer test-pass"}
    data = (footage / "IMG_0001.mp4").read_bytes()
    with TestClient(app) as c:
        pid = c.post("/api/projects/new", headers=h).json()["id"]
        assert c.post(f"/api/projects/{pid}/generate", json={}, headers=h).status_code == 409  # not finished
        half = len(data) // 2
        url = f"/api/projects/{pid}/upload?index=0&name=%D7%9C%D7%A7%D7%95%D7%97%D7%94.mp4"
        assert c.put(url + "&offset=0", content=data[:half], headers=h).json()["stored"] == half
        r = c.put(url + "&offset=0", content=data[:half], headers=h)  # a retried chunk is refused...
        assert r.status_code == 409 and r.json()["detail"]["resume_at"] == half  # ...with where to resume
        assert c.put(url + f"&offset={half}", content=data[half:], headers=h).json()["stored"] == len(data)
        assert c.put(f"/api/projects/{pid}/upload?index=1&name=x.exe&offset=0", content=b"x", headers=h).status_code == 400
        assert c.post(f"/api/projects/{pid}/finish", headers=h).json()["files"] == 1
        stored = settings.data_dir / pid / "input" / "000.mp4"
        assert stored.read_bytes() == data
