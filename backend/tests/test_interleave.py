"""

写戳与改跟随交错半截、缓变推进与写戳交错：用两个连接在 SQL 层确定性地制造交错，
断言每笔戳的戳时刻严格按「该笔写事务内读到的口径」分叉，绝不混用。

关键：写事务 BEGIN IMMEDIATE 拿整库写锁，另一个写操作必须等其提交，
因此「改跟随/拧表」只会落在某笔戳的完整之前或之后，不可能插进一笔戳的判定与落库之间。
"""
import threading

import pytest

from app.db import connect, write_tx
from app.services.stamp_service import insert_stamp
from app.seed import seed_if_empty
from app.services.common import row_to_dict


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    import app.db as dbmod

    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "interleave.db"))
    seed_if_empty()
    yield


def _open_inflight(offset: int = 4000):
    with write_tx() as conn:
        conn.execute("UPDATE sources SET offset_ms=? WHERE id=1", (offset,))
        d = conn.execute("SELECT * FROM devices WHERE id=1").fetchone()
        local0 = d["local_ms"]
        cur = conn.execute(
            """INSERT INTO sync_tickets(device_id, source_id, mode, status, target_ms, locked_offset_ms, opened_at, detail)
               VALUES (1,1,'缓变','在途',?,?,?,'交错夹具')""",
            (local0 + offset, offset, "2026-01-01T00:00:00Z"),
        )
        tid = cur.lastrowid
        conn.execute("UPDATE devices SET sync_state='校时中' WHERE id=1")
    return local0, local0 + offset, tid


def test_follow_switch_cannot_split_a_single_stamp():
    """

    写戳与改跟随交错半截：
      线程A 进入写戳事务（持锁、按 target 臂完成判定）期间，
      线程B 试图把跟随切到 local —— B 必须阻塞到 A 提交；
      A 的戳仍是 target；B 之后的戳才是 local。同一笔 stamp_ms 只有一个真源。
    """
    local0, target, _ = _open_inflight()
    with write_tx() as conn:
        conn.execute("UPDATE clock_rules SET stamp_follow='跟新钟' WHERE id=1")

    errors = []

    def stamp_then_hold(barrier_inside, barrier_release):
        try:
            conn = connect()
            conn.execute("BEGIN IMMEDIATE")
            # 已持写锁：在事务内完成判定（模拟写戳服务走到判定这一步）
            stamp = insert_stamp(conn, 1, "交错-A")
            barrier_inside.set()           # 通知 B：A 已在事务内判定完
            barrier_release.wait(timeout=5)  # 故意不提交，卡住 B
            conn.commit()
            conn.close()
            assert stamp["stamp_ms"] == target
            assert stamp["basis"] == "target_ms"
        except Exception as e:  # pragma: no cover
            errors.append(e)

    inside = threading.Event()
    release = threading.Event()
    t = threading.Thread(target=stamp_then_hold, args=(inside, release))
    t.start()
    assert inside.wait(timeout=5)

    # B 在 A 持锁期间切跟随 + 拧表，都应阻塞，不能影响 A 这笔戳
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
    assert tb.is_alive(), "改跟随必须被写戳事务挡住，不能插进同一笔戳中间"

    release.set()       # 放 A 提交
    t.join(timeout=5)
    tb.join(timeout=10)  # A 提交后 B 才拿到锁
    conn_b.close()

    assert not errors
    # A 已按 target 落戳；开关现在是 local，下一笔必须按 local
    with write_tx() as conn:
        stamp_b = insert_stamp(conn, 1, "交错-B")
        rows = [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id").fetchall()]
    assert stamp_b["stamp_ms"] == local0 and stamp_b["basis"] == "local_ms"
    assert rows[0]["stamp_ms"] == target and rows[1]["stamp_ms"] == local0
    assert {r["stamp_ms"] for r in rows} == {target, local0}


def test_slew_interleaves_only_at_stamp_boundary():
    """缓变推进与写戳交错：一笔戳要么取推进前 local、要么取推进后 local，绝不取半步值。"""
    local0, target, tid = _open_inflight(offset=5000)
    with write_tx() as conn:
        conn.execute("UPDATE clock_rules SET stamp_follow='跟旧钟' WHERE id=1")

    vals = []
    # 交替 6 次：拧 500 → 写戳。每步都在独立事务，串行化后戳值必须是某个完整 local。
    for i in range(6):
        with write_tx() as conn:
            t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (tid,)).fetchone()
            d = conn.execute("SELECT * FROM devices WHERE id=1").fetchone()
            new_local = min(d["local_ms"] + 500, t["target_ms"])
            conn.execute("UPDATE devices SET local_ms=? WHERE id=1", (new_local,))
        with write_tx() as conn:
            s = insert_stamp(conn, 1, f"交错拧-{i}")
        vals.append(s["stamp_ms"])

    # 每个戳值都等于某次拧表后的完整 local（500 的整数步进），没有半步/混合值
    assert vals == [local0 + 500 * (i + 1) for i in range(6)]
    assert all((v - local0) % 500 == 0 for v in vals)
    assert all(v != target for v in vals[:-1]) or vals[-1] <= target

    with write_tx() as conn:
        rows = [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id").fetchall()]
    assert all(r["basis"] == "local_ms" for r in rows)
    # 重放：每笔期望快照 == 实际，无一错账
    from app.services.stamp_service import replay_expected
    assert all(replay_expected(r)["ok"] is True for r in rows)
