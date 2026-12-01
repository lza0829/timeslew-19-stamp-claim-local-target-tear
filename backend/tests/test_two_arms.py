"""

核心不变量：同一「在途且本地未到位」夹具下，两臂可观测量必须相反。
  听 local（跟旧钟）：stamp_ms == 当时 devices.local_ms
  听 target（跟新钟）：stamp_ms == 在途单 target_ms
且 local != target（夹具保证），所以两臂数字必然分得清、互不等价。
"""
from conftest import make_open_fixture, set_follow, write_stamp


def test_two_arms_are_observably_opposite(client):
    # 跟新钟（target 臂）
    local0, target, _ = make_open_fixture(client, offset=3200)
    assert local0 != target
    set_follow(client, "跟新钟")
    s_target = write_stamp(client).json()
    assert s_target["stamp_ms"] == target
    assert s_target["stamp_ms"] != local0
    assert s_target["basis"] == "target_ms"
    assert s_target["local_snapshot_ms"] == local0
    assert s_target["target_snapshot_ms"] == target


def test_local_arm_equals_current_local_not_target(client):
    local0, target, _ = make_open_fixture(client, offset=3200)
    set_follow(client, "跟旧钟")
    s_local = write_stamp(client).json()
    assert s_local["stamp_ms"] == local0
    assert s_local["stamp_ms"] != target
    assert s_local["basis"] == "local_ms"
    assert s_local["local_snapshot_ms"] == local0
    assert s_local["target_snapshot_ms"] == target


def test_same_fixture_arms_disagree_and_each_replays_from_db(client):
    local0, target, _ = make_open_fixture(client, offset=3200)

    set_follow(client, "跟新钟")
    target_arm = write_stamp(client).json()

    set_follow(client, "跟旧钟")
    local_arm = write_stamp(client).json()

    # 同一夹具、同一设备、同一在途单：两笔戳的 stamp_ms 相反
    assert target_arm["stamp_ms"] != local_arm["stamp_ms"]
    assert target_arm["stamp_ms"] == target
    assert local_arm["stamp_ms"] == local0

    # 读侧从库重放，每笔各自核对相符，且互不串口径
    replay = {r["id"]: r for r in client.get("/写戳/重放").json()}
    rt, rl = replay[target_arm["id"]], replay[local_arm["id"]]
    assert rt["ok"] is True and rt["expected_ms"] == target and rt["basis"] == "target_ms"
    assert rl["ok"] is True and rl["expected_ms"] == local0 and rl["basis"] == "local_ms"


def test_open_then_immediate_stamp_under_slew_both_arms(client):
    # 场景：开缓变后立刻写戳（还没拧过表），两臂都要验
    local0, target, tid = make_open_fixture(client, mode="缓变", offset=2000)

    set_follow(client, "跟新钟")
    st = write_stamp(client).json()
    assert st["stamp_ms"] == target and st["ticket_id"] == tid

    set_follow(client, "跟旧钟")
    sl = write_stamp(client).json()
    assert sl["stamp_ms"] == local0 and sl["ticket_id"] == tid
