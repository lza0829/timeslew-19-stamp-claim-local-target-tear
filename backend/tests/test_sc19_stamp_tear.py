"""

SC-19 夹具 · stamp 撕裂断言（可复跑）

核心：写戳成功色必须钉在「该笔落库真源快照」上。
  * 正常落戳：receipt 的 stamp_ms 与审计行同一笔、相符（不得回执一套、库内另一套）。
  * 后继写戳不得改写先前戳行（旧 bug 的 strip_keep_receipt 会 stamp_ms+17 / 清快照）。
  * 证据一旦被拧花：五处读侧全部亮「写戳缺口」，成功色熄灭，且不得自称已对齐。

覆盖：在途未到位写戳假绿、写后再拧一步戳值漂移、缺口关前后对读戳格是否仍跟。
"""
from conftest import make_open_fixture, set_follow, write_stamp

import app.db as dbmod


def _latest_row(stamp_id: int) -> dict:
    conn = dbmod.connect()
    try:
        return dict(conn.execute("SELECT * FROM write_stamps WHERE id=?", (stamp_id,)).fetchone())
    finally:
        conn.close()


def _corrupt_stamp(stamp_id: int, delta: int = 17) -> None:
    """模拟旧 bug 的 strip_keep_receipt：把已成戳行的 stamp_ms 拧花（+delta）。"""
    conn = dbmod.connect()
    try:
        conn.execute("UPDATE write_stamps SET stamp_ms=stamp_ms+? WHERE id=?", (delta, stamp_id))
        conn.commit()
    finally:
        conn.close()


def test_receipt_and_audit_row_are_same_write(client):
    """在途未到位写戳：回执的 stamp_ms/basis 与审计行同笔、同值——不得假绿。"""
    local0, target, tid = make_open_fixture(client, offset=3200)
    set_follow(client, "跟新钟")

    r = write_stamp(client).json()
    assert r["stamp_ms"] == target
    assert r["basis"] == "target_ms"
    assert r["success_colour"] is True
    assert r["写戳缺口"] is False and r["已写成"] is True

    row = _latest_row(r["id"])
    # 回执与库内审计行必须是同一笔、同值（旧 bug：回执 target，行 target+17）
    assert row["stamp_ms"] == r["stamp_ms"] == target
    assert row["basis"] == "target_ms"
    assert row["local_snapshot_ms"] == local0
    assert row["target_snapshot_ms"] == target


def test_later_write_does_not_mutate_earlier_stamp(client):
    """写后再拧一步 + 再写第二笔：先前的戳行不得被后继写戳改写。"""
    local0, target, tid = make_open_fixture(client, offset=3000)
    set_follow(client, "跟新钟")
    first = write_stamp(client).json()
    first_row_before = _latest_row(first["id"])

    client.post(f"/拧表/{tid}", json={"apply_ms": 500})
    set_follow(client, "跟旧钟")
    second = write_stamp(client).json()
    assert second["stamp_ms"] == local0 + 500

    first_row_after = _latest_row(first["id"])
    # 第一笔证据（戳值/快照/口径）一字未动
    assert first_row_after == first_row_before


def test_torn_evidence_lights_gap_on_all_five_read_sides(client):
    """证据拧花后：五处读侧都亮写戳缺口，成功色熄灭，且不得自称已对齐。"""
    local0, target, tid = make_open_fixture(client, offset=3200)
    set_follow(client, "跟新钟")
    s = write_stamp(client).json()
    assert s["写戳缺口"] is False  # 落库时证据完好

    # 拧花证据：戳值偏离其 target 快照 17ms
    _corrupt_stamp(s["id"], delta=17)

    # 1) 写戳服务（重放）
    replay = {x["id"]: x for x in client.get("/写戳/重放").json()}
    row = replay[s["id"]]
    assert row["重放相符"] is False
    assert row["写戳缺口"] is True
    assert row["已写成"] is False
    assert row["当前对齐"] is False

    # 2) 写戳事件序（事件序 + 旁读同屏）
    seq = client.get("/写戳/事件序").json()
    assert seq["汇总"]["写戳缺口"] >= 1
    ev = next(x for x in seq["写戳"] if x["id"] == s["id"])
    assert ev["事件序"] >= 1 and ev["写戳缺口"] is True

    # 3) 设备 local 旁读
    dev = client.get("/设备/1/写戳旁读").json()
    drow = next(x for x in dev["写戳"] if x["id"] == s["id"])
    assert drow["写戳缺口"] is True and dev["汇总"]["写戳缺口"] >= 1

    # 4) 校时单目标旁读
    tk = client.get(f"/校时单/{tid}/写戳旁读").json()
    trow = next(x for x in tk["写戳"] if x["id"] == s["id"])
    assert trow["写戳缺口"] is True

    # 5) 对读写戳格
    align = client.get("/对读").json()
    arow = next(x for x in align["写戳"] if x["id"] == s["id"])
    assert arow["重放相符"] is False and arow["写戳缺口"] is True and arow["当前对齐"] is False

    # 6) 钟规跟随旁读：缺口未结 → 不得自称已对齐
    rules = client.get("/钟规/写戳旁读").json()
    assert rules["写戳缺口未结"] is True
    assert rules["读侧已对齐"] is False


def test_gap_closes_when_evidence_restored(client):
    """缺口关（证据复原）前后，对读戳格是否仍跟随：复原后缺口归零、重新自称已对齐。"""
    local0, target, tid = make_open_fixture(client, offset=2000)
    set_follow(client, "跟新钟")
    s = write_stamp(client).json()
    _corrupt_stamp(s["id"], delta=17)
    assert client.get("/钟规/写戳旁读").json()["写戳缺口未结"] is True

    _corrupt_stamp(s["id"], delta=-17)  # 复原
    rules = client.get("/钟规/写戳旁读").json()
    align = client.get("/对读").json()
    arow = next(x for x in align["写戳"] if x["id"] == s["id"])
    assert arow["写戳缺口"] is False and arow["重放相符"] is True
    assert rules["写戳缺口未结"] is False
    assert rules["读侧已对齐"] is True
