"""

覆盖场景（同一在途未到位夹具，两臂都能验）：
 1 开缓变后立刻写戳（另见 test_two_arms）
 2 写后再拧一步
 3 两人同时写戳（并发见 test_concurrency）
 4 写到一半失败回滚
 5 写戳中途改跟随开关（确定性交错见 test_interleave）
 6 单失败回滚后旧戳观感
 7 旁路改目标后旧戳不被改写
 8 本地已到位后再写
外加：空闲无单写戳不得误吃在途跟随口径。
"""
import httpx

from conftest import make_open_fixture, set_follow, stamp_count, write_stamp


def test_write_then_slew_one_step_follow_local(client):
    """场景2：写后再拧一步——跟旧钟的戳锁写戳瞬间 local，不随后续拧表变。"""
    local0, target, tid = make_open_fixture(client, offset=3000)
    set_follow(client, "跟旧钟")
    first = write_stamp(client).json()
    assert first["stamp_ms"] == local0

    client.post(f"/拧表/{tid}", json={"apply_ms": 500})
    local1 = client.get("/设备/1").json()["local_ms"]
    assert local1 == local0 + 500

    second = write_stamp(client).json()
    assert second["stamp_ms"] == local1  # 新戳听新 local
    assert first["stamp_ms"] == local0  # 旧戳不变

    # 缓变推进与写戳交错：对读重放两笔都相符，各认各的快照
    replay = {r["id"]: r for r in client.get("/写戳/重放").json()}
    assert replay[first["id"]]["ok"] is True
    assert replay[second["id"]]["ok"] is True
    assert replay[first["id"]]["expected_ms"] == local0
    assert replay[second["id"]]["expected_ms"] == local1


def test_write_then_slew_one_step_follow_target(client):
    """场景2 target 臂：拧表只动 local，target 臂戳始终等于锁定 target。"""
    local0, target, tid = make_open_fixture(client, offset=3000)
    set_follow(client, "跟新钟")
    first = write_stamp(client).json()
    client.post(f"/拧表/{tid}", json={"apply_ms": 500})
    second = write_stamp(client).json()
    assert first["stamp_ms"] == target == second["stamp_ms"]


def test_half_failure_rolls_back_completely(client):
    """场景4：写到一半（判定后/落库前）失败，整笔退回写前，无残留、无副作用。"""
    local0, target, _ = make_open_fixture(client, offset=1500)
    set_follow(client, "跟新钟")
    before = stamp_count(client)

    r = write_stamp(client, fail=True)
    assert r.status_code == 500

    assert stamp_count(client) == before  # 没有残留半截戳
    dev = client.get("/设备/1").json()
    assert dev["local_ms"] == local0  # 设备钟没被写戳改动
    t = client.get("/校时单").json()[0]
    assert t["target_ms"] == target and t["status"] == "在途"  # 在途单原样
    assert client.get("/写戳/重放").json() == [] or all(
        x["stamp_ms"] != target for x in client.get("/写戳/重放").json()
    )


def test_ticket_rollback_keeps_old_stamps_look(client):
    """场景6：校时单失败回滚后，窗内旧戳观感与真源不变，且回滚后回到空闲口径。"""
    local0, target, tid = make_open_fixture(client, offset=2200)
    set_follow(client, "跟新钟")
    stamp = write_stamp(client).json()
    assert stamp["stamp_ms"] == target and stamp["ticket_id"] == tid

    r = client.post(f"/校时单/{tid}/失败回滚")
    assert r.status_code == 200

    # 旧戳仍在，stamp_ms 不被改写，重放仍按当时 target 快照相符
    rows = client.get("/写戳").json()
    old = next(x for x in rows if x["id"] == stamp["id"])
    assert old["stamp_ms"] == target
    replay = next(x for x in client.get("/写戳/重放").json() if x["id"] == stamp["id"])
    assert replay["ok"] is True and replay["expected_ms"] == target

    # 回滚后设备空闲、无在途单：再写戳只能听本地钟，不吃在途跟随口径
    idle = write_stamp(client).json()
    dev = client.get("/设备/1").json()
    assert idle["ticket_id"] is None
    assert idle["basis"] == "idle_local_ms"
    assert idle["stamp_ms"] == dev["local_ms"]


def test_bypass_target_change_does_not_rewrite_old_stamp(client):
    """场景7：旁路改源偏移（新单目标随之变）后，旧戳与旧单锁定 target 都不被改写。"""
    local0, target1, tid1 = make_open_fixture(client, source_id=1, offset=3000)
    set_follow(client, "跟新钟")
    stamp = write_stamp(client).json()
    assert stamp["target_snapshot_ms"] == target1

    # 旁路改源钟偏移
    client.patch("/源钟/1", json={"offset_ms": 9000})
    # 旧在途单 target 锁定不变
    old_ticket = next(t for t in client.get("/校时单").json() if t["id"] == tid1)
    assert old_ticket["target_ms"] == target1

    # 旧戳 stamp_ms 与重放期望都不被改写
    old = next(x for x in client.get("/写戳").json() if x["id"] == stamp["id"])
    assert old["stamp_ms"] == target1
    replay = next(x for x in client.get("/写戳/重放").json() if x["id"] == stamp["id"])
    assert replay["ok"] is True and replay["expected_ms"] == target1

    # 同一设备不能开第二张在途单；回滚旧单后再开，新单 target 才反映新偏移
    client.post(f"/校时单/{tid1}/失败回滚")
    t2 = client.post("/校时单", json={"device_id": 1, "source_id": 1, "mode": "缓变"}).json()
    assert t2["target_ms"] == local0 + 9000
    new_stamp = write_stamp(client).json()
    assert new_stamp["stamp_ms"] == t2["target_ms"]
    # 旧戳依旧不变
    assert next(x for x in client.get("/写戳").json() if x["id"] == stamp["id"])["stamp_ms"] == target1


def test_write_after_local_reaches_target(client):
    """场景8：本地已到位（local==target）后再写，两臂收敛到同一钟，basis 仍各自如实。"""
    local0, target, tid = make_open_fixture(client, offset=2000)
    # 拧到到位
    for _ in range(4):
        client.post(f"/拧表/{tid}", json={"apply_ms": 500})
    dev = client.get("/设备/1").json()
    assert dev["local_ms"] == target

    set_follow(client, "跟新钟")
    st = write_stamp(client).json()
    set_follow(client, "跟旧钟")
    sl = write_stamp(client).json()
    assert st["stamp_ms"] == sl["stamp_ms"] == target
    assert st["basis"] == "target_ms" and sl["basis"] == "local_ms"
    # 到位后仍在途：basis 不会误标 idle
    assert st["ticket_id"] == sl["ticket_id"] == tid


def test_idle_stamp_never_uses_inflight_follow(client):
    """空闲无单写戳：无论跟随开关是哪臂，都只听本地钟，basis=idle_local_ms。"""
    dev = client.get("/设备/1").json()
    local0 = dev["local_ms"]
    assert not [t for t in client.get("/校时单").json() if t["status"] == "在途"]

    for follow in ("跟新钟", "跟旧钟"):
        set_follow(client, follow)
        s = write_stamp(client).json()
        assert s["ticket_id"] is None
        assert s["basis"] == "idle_local_ms"
        assert s["stamp_ms"] == local0
        assert s["target_snapshot_ms"] is None

    replay = client.get("/写戳/重放").json()
    assert all(r["basis"] == "idle_local_ms" and r["ok"] is True for r in replay)
