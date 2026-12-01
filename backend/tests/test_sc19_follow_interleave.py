"""

SC-19 夹具 · 写戳跟随交错（可复跑）

覆盖：
  * 改跟随与写戳交错半截：一笔戳只认其写事务内读到的口径，绝不混用。
  * 写戳半截失败：stamp 水位退回写前（无残留、无副作用、事件序不前进）。
  * 并发改跟随 + 写戳 + 拧表：每笔 stamp 只 ∈ {写戳瞬间 local, 锁定 target}。
  * 空闲无单路径单独夹具：不吃在途跟随口径，成功色也钉在 idle local 快照上。

复用 test_interleave 的 SQL 层交错 + 本文件补「半截水位」与「空闲」两臂。
"""
import threading

import pytest

from app.db import connect, write_tx
from app.services.stamp_service import insert_stamp
from app.seed import seed_if_empty
from app.services.common import row_to_dict

from conftest import set_follow, write_stamp, stamp_count


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    import app.db as dbmod

    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "sc19-follow.db"))
    seed_if_empty()
    yield


def _open_inflight(offset: int = 4000):
    with write_tx() as conn:
        conn.execute("UPDATE sources SET offset_ms=? WHERE id=1", (offset,))
        d = conn.execute("SELECT * FROM devices WHERE id=1").fetchone()
        local0 = d["local_ms"]
        cur = conn.execute(
            """INSERT INTO sync_tickets(device_id, source_id, mode, status, target_ms, locked_offset_ms, opened_at, detail)
               VALUES (1,1,'缓变','在途',?,?,?,'SC-19 跟随夹具')""",
            (local0 + offset, offset, "2026-01-01T00:00:00Z"),
        )
        tid = cur.lastrowid
        conn.execute("UPDATE devices SET sync_state='校时中' WHERE id=1")
    return local0, local0 + offset, tid


def test_half_cut_keeps_stamp_watermark_at_write_before(client):
    """写戳半截失败 + 并发改跟随：失败后 stamp 水位（事件序/戳数）退回写前。"""
    local0, target, tid = _open_inflight(offset=3000)
    set_follow(client, "跟新钟")
    before = stamp_count(client)

    r = write_stamp(client, fail=True)
    assert r.status_code == 500

    assert stamp_count(client) == before  # 水位未前进
    # 事件序连续、无空洞：最后事件序 == 戳数
    seq = client.get("/写戳/事件序").json()
    assert seq["事件序"] == list(range(1, before + 1)) or seq["事件序"] == []
    # 设备/在途单原样
    assert client.get("/设备/1").json()["local_ms"] == local0
    t = next(x for x in client.get("/校时单").json() if x["id"] == tid)
    assert t["target_ms"] == target and t["status"] == "在途"


def test_follow_switch_cannot_split_single_stamp():
    """改跟随与写戳交错：A 持写锁判定期间，B 切跟随必须阻塞，A 的戳只有一个真源。"""
    local0, target, _ = _open_inflight()
    with write_tx() as conn:
        conn.execute("UPDATE clock_rules SET stamp_follow='跟新钟' WHERE id=1")

    errors = []

    def stamp_then_hold(barrier_inside, barrier_release):
        try:
            conn = connect()
            conn.execute("BEGIN IMMEDIATE")
            stamp = insert_stamp(conn, 1, "SC19-A")
            barrier_inside.set()
            barrier_release.wait(timeout=5)
            conn.commit()
            conn.close()
            assert stamp["stamp_ms"] == target and stamp["basis"] == "target_ms"
        except Exception as e:  # pragma: no cover
            errors.append(e)

    inside, release = threading.Event(), threading.Event()
    t = threading.Thread(target=stamp_then_hold, args=(inside, release))
    t.start()
    assert inside.wait(timeout=5)

    conn_b = connect()

    def switcher():
        try:
            conn_b.execute("BEGIN IMMEDIATE")
            conn_b.execute("UPDATE clock_rules SET stamp_follow='跟旧钟' WHERE id=1")
            conn_b.commit()
        except Exception as e:  # pragma: no cover
            errors.append(e)

    tb = threading.Thread(target=switcher)
    tb.start()
    tb.join(timeout=2)
    assert tb.is_alive(), "改跟随必须被写戳事务挡住"

    release.set()
    t.join(timeout=5)
    tb.join(timeout=10)
    conn_b.close()

    assert not errors
    with write_tx() as conn:
        stamp_b = insert_stamp(conn, 1, "SC19-B")
        rows = [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id").fetchall()]
    assert stamp_b["stamp_ms"] == local0 and stamp_b["basis"] == "local_ms"
    assert {r["stamp_ms"] for r in rows} == {target, local0}


def test_idle_path_has_its_own_fixture(client):
    """空闲无单路径单独夹具：无论跟随开关，戳只认 idle local，成功色钉在 idle 快照上。"""
    local0 = client.get("/设备/1").json()["local_ms"]
    assert not [t for t in client.get("/校时单").json() if t["status"] == "在途"]

    for follow in ("跟新钟", "跟旧钟"):
        set_follow(client, follow)
        s = write_stamp(client).json()
        assert s["basis"] == "idle_local_ms"
        assert s["ticket_id"] is None
        assert s["stamp_ms"] == local0
        assert s["success_colour"] is True and s["写戳缺口"] is False
        assert s["target_snapshot_ms"] is None

    # 空闲戳不得被读侧误判缺口
    rules = client.get("/钟规/写戳旁读").json()
    assert rules["写戳缺口未结"] is False
