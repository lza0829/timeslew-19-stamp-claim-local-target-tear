"""

SC-19 夹具 · 偷改 local 后写戳色是否敢回挂（可复跑）

规则：
  * 「已写成」只钉该笔落库真源快照，不因事后偷改 local 而重新判定为错账或成功。
  * 跟旧钟戳：stamp == 写戳瞬间 local 快照；事后偷改 local 后，重放仍相符（证据没撕裂），
    但「当前对齐」如实显示与当前 local 撕裂（aligned=False），不偷偷回挂成对齐。
  * 同理，跟新钟戳不被偷改 local 影响（target 快照独立）。
"""
from conftest import make_open_fixture, set_follow, write_stamp

import app.db as dbmod


def _patch_local_raw(device_id: int, local_ms: int) -> None:
    """绕开路由，直接偷改 devices.local_ms（模拟旁路/外部篡改）。"""
    conn = dbmod.connect()
    try:
        conn.execute("UPDATE devices SET local_ms=? WHERE id=?", (local_ms, device_id))
        conn.commit()
    finally:
        conn.close()


def test_tamper_local_does_not_rewrite_local_arm_stamp(client):
    """跟旧钟戳落库后偷改 local：戳值/已写成不动，但当前对齐如实撕裂。"""
    local0, target, tid = make_open_fixture(client, offset=3200)
    set_follow(client, "跟旧钟")
    s = write_stamp(client).json()
    assert s["stamp_ms"] == local0 and s["basis"] == "local_ms"
    assert s["已写成"] is True and s["当前对齐"] is True

    # 偷改 local：+777
    _patch_local_raw(1, local0 + 777)

    replay = {x["id"]: x for x in client.get("/写戳/重放").json()}[s["id"]]
    # 证据（快照）未被改写：重放仍相符，仍算已写成
    assert replay["stamp_ms"] == local0
    assert replay["重放相符"] is True and replay["已写成"] is True
    # 但当前 local 已撕裂，不得自称对齐
    assert replay["当前设备local_ms"] == local0 + 777
    assert replay["当前对齐"] is False
    assert "local 列撕裂" in replay["对齐说明"]


def test_tamper_local_does_not_affect_target_arm(client):
    """跟新钟戳：偷改 local 完全不影响 target 臂的已写成/当前对齐。"""
    local0, target, tid = make_open_fixture(client, offset=3200)
    set_follow(client, "跟新钟")
    s = write_stamp(client).json()
    _patch_local_raw(1, local0 + 777)

    replay = {x["id"]: x for x in client.get("/写戳/重放").json()}[s["id"]]
    assert replay["stamp_ms"] == target
    assert replay["重放相符"] is True and replay["已写成"] is True
    # target 臂的当前对齐看本单 target，与 local 无关
    assert replay["当前对齐"] is True


def test_tamper_local_then_gap_not_self_healed(client):
    """偷改 local 后，缺口统计里不冒出假缺口，但也不把已写成重新染成功色于新 local。"""
    local0, target, tid = make_open_fixture(client, offset=4200)
    set_follow(client, "跟旧钟")
    s = write_stamp(client).json()
    _patch_local_raw(1, local0 - 999)

    dev = client.get("/设备/1/写戳旁读").json()
    drow = next(x for x in dev["写戳"] if x["id"] == s["id"])
    # 偷改 local 不改快照 → 无「写戳缺口」（证据没被拧花），只是当前对齐撕裂
    assert drow["写戳缺口"] is False
    assert drow["已写成"] is True
    assert drow["当前对齐"] is False
    # 设备旁读当前 local 如实反映偷改后的值
    assert dev["当前local_ms"] == local0 - 999
