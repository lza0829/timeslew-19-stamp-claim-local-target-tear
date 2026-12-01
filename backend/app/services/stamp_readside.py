"""

SC-19 读侧投影：五处读侧各自可单独打开，且都摊开同一笔戳的「成功宣称 ↔ 可核证据」。

五处读侧：
  1) 写戳服务     write_stamp_service_view  —— 事件序 + 每笔旁读 + 缺口汇总
  2) 校时单目标   ticket_target_view        —— 锁定 target 与窗内戳的撕裂点
  3) 设备 local   device_local_view         —— 设备当前 local 与戳的撕裂点
  4) 对读写戳格   align_projection_view     —— 设备/源钟/在途单/戳同屏
  5) 钟规跟随     rule_follow_view          —— 跟随口径 + 下一笔口径 + 缺口是否阻已对齐

原则：读侧只从库重放（stamp_service.stamp_audit），不改写任何戳行；
「已写成」永远钉在该笔落库真源快照上，不随当前 local/target 漂移重新挂色。
"""
from __future__ import annotations

from app.services.common import row_to_dict
from app.services.stamp_service import (
    FOLLOW_TARGET,
    all_stamp_audits,
    decide_stamp,
    gap_summary,
    _open_ticket_row,
)


def _device(conn, device_id):
    return row_to_dict(conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone())


def _tickets_for_device(conn, device_id):
    return [
        row_to_dict(r)
        for r in conn.execute(
            "SELECT * FROM sync_tickets WHERE device_id=? ORDER BY id DESC", (device_id,)
        ).fetchall()
    ]


def write_stamp_service_view(conn) -> dict:
    audits = all_stamp_audits(conn)  # 事件序升序
    return {
        "读侧": "写戳服务",
        "写戳": list(reversed(audits)),  # 展示按最新在前
        "事件序": [a["事件序"] for a in audits],
        "汇总": gap_summary(audits),
    }


def device_local_view(conn, device_id: int) -> dict:
    device = _device(conn, device_id)
    if not device:
        return {"读侧": "设备local旁读", "错误": "设备不存在", "设备": None, "写戳": [], "汇总": gap_summary([])}
    audits = [a for a in all_stamp_audits(conn) if a["device_id"] == device_id]
    cur_open = _open_ticket_row(conn, device_id)
    return {
        "读侧": "设备local旁读",
        "设备": device,
        "当前local_ms": device["local_ms"],
        "在途target_ms": cur_open["target_ms"] if cur_open else None,
        "写戳": list(reversed(audits)),
        "汇总": gap_summary(audits),
    }


def ticket_target_view(conn, ticket_id: int) -> dict:
    t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
    if not t:
        return {"读侧": "校时单目标旁读", "错误": "校时单不存在", "校时单": None, "写戳": [], "汇总": gap_summary([])}
    t = row_to_dict(t)
    audits = [a for a in all_stamp_audits(conn) if a.get("ticket_id") == ticket_id]
    return {
        "读侧": "校时单目标旁读",
        "校时单": t,
        "锁定target_ms": t["target_ms"],
        "写戳": list(reversed(audits)),
        "汇总": gap_summary(audits),
    }


def align_projection_view(conn) -> dict:
    devices = [row_to_dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY id").fetchall()]
    sources = [row_to_dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id").fetchall()]
    tickets = [row_to_dict(r) for r in conn.execute("SELECT * FROM sync_tickets ORDER BY id DESC LIMIT 20").fetchall()]
    drifts = [row_to_dict(r) for r in conn.execute("SELECT * FROM drift_rows ORDER BY id DESC LIMIT 20").fetchall()]
    bucket = [row_to_dict(r) for r in conn.execute("SELECT * FROM align_bucket ORDER BY id DESC LIMIT 30").fetchall()]
    audits = all_stamp_audits(conn)
    return {
        "读侧": "对读写戳投影",
        "设备": devices,
        "源钟": sources,
        "校时单": tickets,
        "写戳": list(reversed(audits)),
        "漂移": drifts,
        "投影桶": bucket,
        "汇总": gap_summary(audits),
    }


def rule_follow_view(conn) -> dict:
    rules = row_to_dict(conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone())
    audits = all_stamp_audits(conn)
    summary = gap_summary(audits)

    # 下一笔将落的口径预览（与写戳服务同口径判定，仅供旁读，不落库）。
    next_preview = None
    dev = conn.execute("SELECT * FROM devices ORDER BY id LIMIT 1").fetchone()
    if dev is not None and rules:
        dev = row_to_dict(dev)
        ticket = _open_ticket_row(conn, dev["id"])
        try:
            decision = decide_stamp(conn, dev, rules["stamp_follow"], ticket)
            if ticket is None:
                caliber = "空闲无单：只听本地钟，不吃在途跟随口径"
            elif rules["stamp_follow"] == FOLLOW_TARGET:
                caliber = "跟新钟：戳时刻 = 在途单 target_ms"
            else:
                caliber = "跟旧钟：戳时刻 = 设备册当前 local_ms"
            next_preview = {
                "device_id": dev["id"],
                "basis": decision["basis"],
                "stamp_ms": decision["stamp_ms"],
                "local_ms": decision["local_snapshot_ms"],
                "target_ms": decision["target_snapshot_ms"],
                "口径": caliber,
            }
        except ValueError:
            next_preview = {"错误": "非法跟随口径"}

    return {
        "读侧": "钟规跟随旁读",
        "钟规": rules,
        "下一笔口径": next_preview,
        "写戳缺口未结": summary["写戳缺口"] > 0,
        # 缺口未结时，读侧不得自称已对齐
        "读侧已对齐": summary["写戳缺口"] == 0 and summary["已对齐"] == summary["总戳"],
        "汇总": summary,
    }
