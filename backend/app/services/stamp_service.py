"""

写戳真源服务（领域核心）

正确性不变量：在途校时窗内，同一笔 write_stamps 的 stamp_ms 只能有一个真源——
  * 跟旧钟（听设备册当前 local_ms）：stamp_ms == 写戳瞬间 devices.local_ms
  * 跟新钟（听在途单 target_ms）   ：stamp_ms == 写戳瞬间 sync_tickets.target_ms
两臂互斥，由本模块在同一个写事务里判定并快照，禁止在路由/展示层各算各的。

读侧「这笔戳该等于谁」不靠回忆，一律按选定口径从库重放（replay_expected）。

写戳假绿不变量（SC-19）：写戳成功色只能挂在可核证据上——
  * 已写成 ⇔ 按该笔落库口径重放，stamp_ms 与其真源快照严格相等（ok is True）；
  * 证据一旦被拧花（戳值与快照不符，或口径/快照缺失无法核对），
    即「写戳缺口」悬着：成功色熄灭回未写成，且缺口必亮，读侧不得自称已对齐。
落库后的 write_stamps 行是只读证据，任何读/写路径都不得再改写它。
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


# ---------------------------------------------------------------------------
# SC-19 写戳证据审计：把「成功宣称」与「可核证据」钉在同一条记录上。
# ---------------------------------------------------------------------------

def _device_row(conn, device_id: int):
    return conn.execute(
        "SELECT id, name, local_ms, sync_state FROM devices WHERE id=?", (device_id,)
    ).fetchone()


def _ticket_row(conn, ticket_id):
    if ticket_id is None:
        return None
    return conn.execute(
        "SELECT id, status, target_ms FROM sync_tickets WHERE id=?", (ticket_id,)
    ).fetchone()


def _open_ticket_row(conn, device_id: int):
    return conn.execute(
        "SELECT id, target_ms FROM sync_tickets WHERE device_id=? AND status='在途' ORDER BY id DESC LIMIT 1",
        (device_id,),
    ).fetchone()


def stamp_audit(conn, stamp: dict) -> dict:
    """

    给定一笔已落库戳行，从库旁读当前 local / 本单 target，回答两件事：
      1) 写戳缺口：该笔的成功宣称是否还有可核证据？（证据撕裂/缺失即缺口亮）
      2) 当前对齐：该笔戳值此刻是否仍与本单 target（target 臂）或设备 local（local 臂）对齐？
    缺口未结时，「当前对齐」强制为 False——读侧不得自称已对齐。
    """
    stamp = row_to_dict(stamp)
    replay = replay_expected(stamp)
    device = _device_row(conn, stamp["device_id"])
    cur_local = device["local_ms"] if device else None
    cur_open = _open_ticket_row(conn, stamp["device_id"])
    cur_target = cur_open["target_ms"] if cur_open else None
    own_ticket = _ticket_row(conn, stamp.get("ticket_id"))

    reasons = []
    if replay["ok"] is False:
        reasons.append(
            f"戳值 {stamp['stamp_ms']} ≠ 落库真源快照 {replay['expected_ms']}（{replay['source']}）"
        )
    elif replay["ok"] is None:
        reasons.append(f"戳证据缺失，无法从库核对（{replay['source']}）")
    gap = replay["ok"] is not True

    basis = stamp.get("basis") or ""
    aligned = None
    rel_note = ""
    if basis == BASIS_TARGET:
        if own_ticket is None:
            aligned = None
            rel_note = "本单已不在册（窗已收），无当前 target 可对"
        elif own_ticket["status"] != "在途":
            aligned = None
            rel_note = f"本单已{own_ticket['status']}，窗已收，无当前 target 可对"
        else:
            aligned = stamp["stamp_ms"] == own_ticket["target_ms"]
            if aligned:
                rel_note = f"与在途单 target 对齐（{own_ticket['target_ms']}）"
            else:
                rel_note = (
                    f"target 列撕裂：stamp={stamp['stamp_ms']} 本单当前target={own_ticket['target_ms']}"
                )
    elif basis in (BASIS_LOCAL, BASIS_IDLE):
        aligned = (stamp["stamp_ms"] == cur_local) if cur_local is not None else None
        if aligned is True:
            rel_note = f"与设备当前 local 对齐（{cur_local}）"
        elif aligned is False:
            rel_note = f"local 列撕裂：stamp={stamp['stamp_ms']} 当前设备local={cur_local}"
        else:
            rel_note = "设备不在册，无当前 local 可对"
    else:
        aligned = None
        rel_note = "遗留行无口径，无法对齐"

    if gap:
        aligned_claim = False
        对齐说明 = "写戳缺口未结：不得自称已对齐" + (f"；{rel_note}" if rel_note else "")
    else:
        aligned_claim = aligned
        对齐说明 = rel_note

    return {
        **stamp,
        # 重放（intrinsic 证据）
        "expected_ms": replay["expected_ms"],
        "actual_ms": replay["actual_ms"],
        "ok": replay["ok"],
        "source": replay["source"],
        # 兼容旧读侧字段名（对读页/写戳页曾用）
        "重放期望ms": replay["expected_ms"],
        "重放真源": replay["source"],
        "重放相符": replay["ok"],
        # 当前旁读
        "当前设备local_ms": cur_local,
        "当前在途target_ms": cur_target,
        "本单target_ms": own_ticket["target_ms"] if own_ticket else None,
        "本单状态": own_ticket["status"] if own_ticket else None,
        # SC-19 裁决
        "写戳缺口": gap,
        "缺口原因": reasons,
        "已写成": replay["ok"] is True,
        "当前对齐": aligned_claim,
        "对齐说明": 对齐说明,
    }


def all_stamp_audits(conn) -> list[dict]:
    """按事件序（id 升序）返回全部戳的审计行，附 1-based 事件序。"""
    rows = [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id ASC").fetchall()]
    audits = []
    for i, r in enumerate(rows, 1):
        a = stamp_audit(conn, r)
        a["事件序"] = i
        audits.append(a)
    return audits


def gap_summary(audits: list[dict]) -> dict:
    """写戳缺口汇总：缺口未结数 / 已写成数 / 已对齐数 / 总戳数。"""
    return {
        "写戳缺口": sum(1 for a in audits if a.get("写戳缺口")),
        "已写成": sum(1 for a in audits if a.get("已写成")),
        "已对齐": sum(1 for a in audits if a.get("当前对齐") is True),
        "总戳": len(audits),
    }
