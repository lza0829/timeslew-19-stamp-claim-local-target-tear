"""

真实 HTTP 并发对敲（uvicorn 真起服务，多线程同时打）：
  - 两人同时写戳：每笔都自洽，单真源不被并发撕裂
  - 改跟随开关后立即写戳 与 缓变推进对敲：stamp_ms 与 local/target 三列同屏对拍，
    每笔戳要么等于写戳瞬间 local，要么等于锁定 target，绝不出现第三种值
"""
import concurrent.futures

import httpx

# SQLite 单写锁串行：对敲请求会排队，给足超时（与后端 busy_timeout=30s 对齐）。
CLIENT_TIMEOUT = httpx.Timeout(30.0)


def _fixture(base: str, offset: int = 4000):
    with httpx.Client(base_url=base, timeout=CLIENT_TIMEOUT) as c:
        c.patch("/源钟/1", json={"offset_ms": offset})
        local0 = c.get("/设备/1").json()["local_ms"]
        t = c.post("/校时单", json={"device_id": 1, "source_id": 1, "mode": "缓变"}).json()
        return local0, t["target_ms"], t["id"]


def test_two_writers_concurrent(live):
    base = live
    local0, target, _ = _fixture(base, offset=3000)
    with httpx.Client(base_url=base, timeout=CLIENT_TIMEOUT) as c:
        c.patch("/钟规", json={"stamp_follow": "跟新钟"})

    def write(_):
        with httpx.Client(base_url=base, timeout=CLIENT_TIMEOUT) as c:
            r = c.post("/写戳", json={"device_id": 1, "payload": "并发戳"})
            r.raise_for_status()
            return r.json()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        stamps = list(ex.map(write, range(16)))

    # target 臂：并发 16 笔全部 == 锁定 target，无一笔读到 local 或混合值
    assert len(stamps) == 16
    assert all(s["stamp_ms"] == target for s in stamps)
    assert all(s["basis"] == "target_ms" for s in stamps)
    assert len({s["id"] for s in stamps}) == 16  # 主键不撞、无丢笔

    with httpx.Client(base_url=base, timeout=CLIENT_TIMEOUT) as c:
        replay = c.get("/写戳/重放").json()
    assert all(r["ok"] is True for r in replay)
    assert len(replay) == 16


def test_switch_and_slew_knock_concurrently_three_columns(live):
    """

    改跟随开关后立即写戳 与 缓变推进对敲。
    三列同屏对拍：每笔 stamp_ms 必须 ∈ {写戳瞬间 local, 锁定 target}，且与其 basis 自洽。
    """
    base = live
    local0, target, tid = _fixture(base, offset=8000)

    stop = {"v": False}

    def slew_loop(_):
        with httpx.Client(base_url=base, timeout=CLIENT_TIMEOUT) as c:
            for _ in range(12):
                if stop["v"]:
                    break
                r = c.post(f"/拧表/{tid}", json={"apply_ms": 250})
                if r.status_code != 200:
                    break

    def switch_and_stamp(_):
        with httpx.Client(base_url=base, timeout=CLIENT_TIMEOUT) as c:
            follow = "跟新钟"
            out = []
            for i in range(12):
                follow = "跟旧钟" if follow == "跟新钟" else "跟新钟"
                c.patch("/钟规", json={"stamp_follow": follow})  # 改开关后立即写
                r = c.post("/写戳", json={"device_id": 1, "payload": "对敲戳"})
                r.raise_for_status()
                out.append(r.json())
            return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs_stamps = [ex.submit(switch_and_stamp, i) for i in range(2)]
        futs_slew = [ex.submit(slew_loop, i) for i in range(2)]
        all_stamps = []
        for f in futs_stamps:
            all_stamps.extend(f.result())
        for f in futs_slew:
            f.result()
        stop["v"] = True

    with httpx.Client(base_url=base, timeout=CLIENT_TIMEOUT) as c:
        device_local_series = c.get("/设备/1").json()["local_ms"]
        replay = {r["id"]: r for r in c.get("/写戳/重放").json()}

    # 不变量：每笔戳的 stamp_ms 与自己快照里的真源严格相等，且只能是 local 或 target 之一
    for s in all_stamps:
        rp = replay[s["id"]]
        assert rp["ok"] is True
        if s["basis"] == "target_ms":
            assert s["stamp_ms"] == s["target_snapshot_ms"] == target
        elif s["basis"] == "local_ms":
            assert s["stamp_ms"] == s["local_snapshot_ms"]
            # local 臂戳值落在 [local0, 当前 local] 这段拧表轨迹上，且为 250 整数步进
            assert local0 <= s["stamp_ms"] <= device_local_series
            assert (s["stamp_ms"] - local0) % 250 == 0
        else:  # pragma: no cover
            raise AssertionError(f"出现非在途口径: {s['basis']}")
        # 绝不出现 local 与 target 之外的第三种值
        assert s["stamp_ms"] in (target, s["local_snapshot_ms"])

    # 两臂都实际出现过（开关被来回切），可观测量相反
    bases = {s["basis"] for s in all_stamps}
    assert bases == {"target_ms", "local_ms"}
