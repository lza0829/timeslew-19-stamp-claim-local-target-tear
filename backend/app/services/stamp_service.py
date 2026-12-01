"""

写戳真源服务（领域核心）

正确性不变量：在途校时窗内，同一笔 write_stamps 的 stamp_ms 只能有一个真源——
  * 跟旧钟（听设备册当前 local_ms）：stamp_ms == 写戳瞬间 devices.local_ms
  * 跟新钟（听在途单 target_ms）   ：stamp_ms == 写戳瞬间 sync_tickets.target_ms
两臂互斥，由本模块在同一个写事务里判定并快照，禁止在路由/展示层各算各的。

读侧「这笔戳该等于谁」不靠回忆，一律按选定口径从库重放（replay_expected）。
"""
from __future__ import annotations

from app.services.common import now_iso, row_to_dict

FOLLOW_LOCAL = "跟旧钟"   # 听设备册当前 local_ms
FOLLOW_TARGET = "跟新钟"  # 听在途单 target_ms
VALID_FOLLOW = (FOLLOW_LOCAL, FOLLOW_TARGET)

BASIS_LOCAL = "local_ms"      # 真源=设备册本地钟
BASIS_TARGET = "target_ms"    # 真源=在途单目标钟
BASIS_IDLE = "idle_local_ms"  # 空闲无单：只有本地钟可听，不吃在途跟随口径


def _open_ticket(conn, device_id: int):
    return conn.execute(
        "SELECT * FROM sync_tickets WHERE device_id=? AND status='在途' ORDER BY id DESC LIMIT 1",
        (device_id,),
    ).fetchone()


def decide_stamp(conn, device: dict, follow: str, ticket) -> dict:
    """

    在已持有写锁的连接内做单真源判定。纯函数式读，不写库。
    返回 {stamp_ms, ticket_id, follow, basis, local_snapshot_ms, target_snapshot_ms}。

    分叉只钉两个口径；空闲无单时 follow 记规则原值但 basis 强制为 idle_local_ms，
    stamp_ms 取本地钟——不允许把在途跟随口径误吃到无单写戳上。
    """
    local_ms = device["local_ms"]
    if follow not in VALID_FOLLOW:
        raise ValueError(f"非法写戳跟随口径: {follow!r}")
    if ticket is None:
        return {
            "stamp_ms": local_ms,
            "ticket_id": None,
            "follow": follow,
            "basis": BASIS_IDLE,
            "local_snapshot_ms": local_ms,
            "target_snapshot_ms": None,
        }
    target_ms = ticket["target_ms"]
    if follow == FOLLOW_TARGET:
        stamp_ms, basis = target_ms, BASIS_TARGET
    else:  # FOLLOW_LOCAL
        stamp_ms, basis = local_ms, BASIS_LOCAL
    return {
        "stamp_ms": stamp_ms,
        "ticket_id": ticket["id"],
        "follow": follow,
        "basis": basis,
        "local_snapshot_ms": local_ms,
        "target_snapshot_ms": target_ms,
    }


def insert_stamp(conn, device_id: int, payload: str, fail_after_decide: bool = False) -> dict:
    """

    调用方必须已用 write_tx 持有写锁并按固定锁序取数。
    fail_after_decide=True 时在「判定完成、落库之前」制造半截失败，
    用于自动化验证整笔回滚（不残留戳、不改设备钟/校时单）。
    """
    device = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
    if not device:
        raise LookupError("设备不存在")
    rules = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()
    if not rules:
        raise LookupError("钟规不存在")
    ticket = _open_ticket(conn, device_id)
    decision = decide_stamp(conn, row_to_dict(device), rules["stamp_follow"], ticket)

    if fail_after_decide:
        # 模拟写戳服务在判定后、INSERT 前崩掉：事务必须整体回滚。
        raise RuntimeError("写戳服务模拟半截失败（判定后/落库前）")

    cur = conn.execute(
        """
        INSERT INTO write_stamps(
            device_id, ticket_id, stamp_ms, follow, basis,
            local_snapshot_ms, target_snapshot_ms, at, payload
        ) VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (
            device_id,
            decision["ticket_id"],
            decision["stamp_ms"],
            decision["follow"],
            decision["basis"],
            decision["local_snapshot_ms"],
            decision["target_snapshot_ms"],
            now_iso(),
            payload,
        ),
    )
    return row_to_dict(conn.execute("SELECT * FROM write_stamps WHERE id=?", (cur.lastrowid,)).fetchone())


def replay_expected(stamp: dict) -> dict:
    """

    读侧重放：给定库里一笔戳行，回答「这笔 stamp_ms 该等于谁」。
    只信该笔自己落库时的快照，不被后来的拧表/旁路改目标/切跟随影响：
      basis=target_ms      → 期望等于 target_snapshot_ms（在途新钟）
      basis=local_ms       → 期望等于 local_snapshot_ms（当时旧钟）
      basis=idle_local_ms  → 期望等于 local_snapshot_ms（空闲无单）
    返回 {expected_ms, actual_ms, ok, source}。
    """
    basis = stamp.get("basis") or ""
    local_snap = stamp.get("local_snapshot_ms")
    target_snap = stamp.get("target_snapshot_ms")
    actual = stamp["stamp_ms"]
    if basis == BASIS_TARGET:
        expected, source = target_snap, "在途单 target_ms（写戳瞬间快照）"
    elif basis == BASIS_LOCAL:
        expected, source = local_snap, "设备册 local_ms（写戳瞬间快照）"
    elif basis == BASIS_IDLE:
        expected, source = local_snap, "空闲无单 local_ms（本地钟）"
    else:
        # 迁移前的遗留行（无快照）：按 follow 尽力推断；缺快照时不强行判相符，ok=None 表示无法从库核对。
        if stamp.get("follow") == FOLLOW_TARGET and stamp.get("ticket_id"):
            expected, source = target_snap, "遗留行：按 follow=跟新钟 重放"
        else:
            expected, source = local_snap, "遗留行：按 follow=跟旧钟/空闲 重放"
    if expected is None:
        ok = None
        source = f"遗留行缺快照，无法从库核对（{source}）"
    else:
        ok = expected == actual
    return {
        "expected_ms": expected,
        "actual_ms": actual,
        "ok": ok,
        "source": source,
        "basis": basis or "legacy",
    }
