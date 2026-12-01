"""

SC-19 写戳回执：成功色只挂在可核证据上，不再在路由层二次上色/改库。

回执口径（fake-green 裁决）：
  * 一笔戳刚落库、按其落库真源快照重放相符 → 成功色留，且成功宣称进入「已写成」。
  * 证据拧花（重放不符/缺快照） → **熄灭**：不带成功色，回到未写成；写戳缺口必亮。
  * 留色臂（色暂留）在本系统不采用——一律按「熄灭」收：撕裂处不带成功色。

任何写路径的回执都不得改写 write_stamps 行；落库戳是只读证据。
"""
from __future__ import annotations

from app.services.stamp_service import stamp_audit


def stamp_write_receipt(conn, stamp: dict) -> dict:
    """写戳落库后的如实回执：带旁读字段 + 写戳缺口裁决 + 成功色。"""
    audit = stamp_audit(conn, stamp)
    if audit["已写成"]:
        status = "已写成"
    elif audit["写戳缺口"]:
        status = "未写成·证据撕裂"
    else:
        status = "未写成"
    return {
        "id": audit["id"],
        "device_id": audit["device_id"],
        "ticket_id": audit.get("ticket_id"),
        "stamp_ms": audit["stamp_ms"],
        "follow": audit.get("follow"),
        "basis": audit.get("basis"),
        "local_snapshot_ms": audit.get("local_snapshot_ms"),
        "target_snapshot_ms": audit.get("target_snapshot_ms"),
        "expected_ms": audit["expected_ms"],
        "ok": audit["ok"],
        "写戳缺口": audit["写戳缺口"],
        "缺口原因": audit["缺口原因"],
        "已写成": audit["已写成"],
        "status": status,
        # 成功色：仅当证据相符时为 True；撕裂/缺失一律 False（不得以成功色撑起）
        "success_colour": audit["已写成"],
        "当前对齐": audit["当前对齐"],
        "对齐说明": audit["对齐说明"],
        "at": audit.get("at"),
        "payload": audit.get("payload"),
    }
