from __future__ import annotations
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """每个用例一个全新临时库的同步 TestClient。"""
    import app.db as dbmod

    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "timeslew.db"))
    from app.seed import seed_if_empty

    seed_if_empty()
    from app.main import app

    return TestClient(app, base_url="http://test/api")


@pytest.fixture()
def live(tmp_path, monkeypatch):
    """起真实 uvicorn（随机端口），供并发/交错对敲用例打真 HTTP。"""
    import app.db as dbmod

    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "timeslew-live.db"))
    from app.seed import seed_if_empty

    seed_if_empty()
    from app.main import app

    cfg = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(cfg)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}/api"
    try:
        yield base
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def make_open_fixture(c, device_id: int = 1, source_id: int = 1, offset: int = 3200, mode: str = "缓变"):
    """

    造「在途且本地未到位」夹具：源偏移非零，target 与 local 必然分得开。
    返回 (local0, target)。
    """
    c.patch(f"/源钟/{source_id}", json={"offset_ms": offset})
    dev = c.get(f"/设备/{device_id}").json()
    local0 = dev["local_ms"]
    t = c.post("/校时单", json={"device_id": device_id, "source_id": source_id, "mode": mode}).json()
    target = t["target_ms"]
    assert target - local0 == offset
    return local0, target, t["id"]


def set_follow(c, follow: str):
    r = c.patch("/钟规", json={"stamp_follow": follow})
    assert r.status_code == 200
    return r.json()


def write_stamp(c, device_id: int = 1, fail: bool = False):
    return c.post("/写戳", json={"device_id": device_id, "payload": "事件", "fail_after_decide": fail})


def stamp_count(c) -> int:
    return len(c.get("/写戳").json())
