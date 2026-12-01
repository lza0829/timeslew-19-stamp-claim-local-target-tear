"""

联调：串起五处读侧——
  写戳服务 /api/写戳、校时单锁定目标旁读 /api/校时单、钟规跟随 /api/钟规、
  对读写戳格 /api/对读、设备 local 列 /api/设备。
验收口径：打开对读，stamp_ms 与设备 local、校时单 target、钟规跟随、戳格重放数字分得清。
"""
from conftest import make_open_fixture, set_follow, write_stamp


def test_five_read_sides_tell_one_consistent_story(client):
    local0, target, tid = make_open_fixture(client, offset=3600)

    # 1) 钟规跟随（口径来源）
    set_follow(client, "跟新钟")
    assert client.get("/钟规").json()["stamp_follow"] == "跟新钟"

    # 2) 写戳服务落一笔 target 臂
    s_target = write_stamp(client).json()

    # 3) 拧表一步后切 local 臂再落一笔
    client.post(f"/拧表/{tid}", json={"apply_ms": 600})
    local1 = client.get("/设备/1").json()["local_ms"]
    assert local1 == local0 + 600
    set_follow(client, "跟旧钟")
    s_local = write_stamp(client).json()

    # 4) 校时单锁定目标旁读：target 不被拧表影响
    ticket = next(t for t in client.get("/校时单").json() if t["id"] == tid)
    assert ticket["status"] == "在途" and ticket["target_ms"] == target

    # 5) 设备 local 列
    assert client.get("/设备/1").json()["local_ms"] == local1

    # 6) 对读写戳格：三列同屏，重放相符、当前 local/target 旁读齐活
    align = client.get("/对读").json()
    stamps = {s["id"]: s for s in align["写戳"]}
    a_t, a_l = stamps[s_target["id"]], stamps[s_local["id"]]

    assert a_t["stamp_ms"] == target
    assert a_t["重放相符"] is True and a_t["重放期望ms"] == target
    assert a_t["当前设备local_ms"] == local1       # 戳不变，但当前 local 已前进
    assert a_t["当前在途target_ms"] == target

    assert a_l["stamp_ms"] == local1
    assert a_l["重放相符"] is True and a_l["重放期望ms"] == local1
    assert a_l["当前在途target_ms"] == target

    # 设备列与对读里的设备投影一致
    assert align["设备"][0]["local_ms"] == local1
    # 校时单目标列与对读一致
    assert next(t for t in align["校时单"] if t["id"] == tid)["target_ms"] == target

    # 7) 独立重放端点同样自洽
    replay = {r["id"]: r for r in client.get("/写戳/重放").json()}
    assert replay[s_target["id"]]["ok"] is True
    assert replay[s_local["id"]]["ok"] is True


def test_align_refresh_after_idle_stamp(client):
    """空闲无单写戳也能在对读五处对齐，且不误挂在途单。"""
    local0 = client.get("/设备/1").json()["local_ms"]
    s = write_stamp(client).json()
    align = client.get("/对读").json()
    row = next(x for x in align["写戳"] if x["id"] == s["id"])
    assert row["basis"] == "idle_local_ms"
    assert row["stamp_ms"] == local0 and row["重放相符"] is True
    assert row["当前在途target_ms"] is None
    assert row["ticket_id"] is None
