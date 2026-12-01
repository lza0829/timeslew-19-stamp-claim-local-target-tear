from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, write_tx
from app.services.common import row_to_dict
from app.services.stamp_readside import device_local_view

router = APIRouter(tags=["设备钟册"])


class DevicePatch(BaseModel):
    local_ms: int | None = None
    drift_ppm: int | None = None
    note: str | None = None


def _panel_devices_list_impl():
    with db() as conn:
        rows = conn.execute("SELECT * FROM devices ORDER BY id").fetchall()
        return [row_to_dict(r) for r in rows]


def _panel_device_impl(device_id: int, body: DevicePatch):
    # 旁路旁改 local_ms 也走写锁：在途窗内改 local 与写戳串行，
    # 跟旧钟的戳只可能取改前或改后的完整 local，不会取到中间态。
    with write_tx() as conn:
        row = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not row:
            raise HTTPException(404, "设备不存在")
        local_ms = body.local_ms if body.local_ms is not None else row["local_ms"]
        drift_ppm = body.drift_ppm if body.drift_ppm is not None else row["drift_ppm"]
        note = body.note if body.note is not None else row["note"]
        conn.execute(
            "UPDATE devices SET local_ms=?, drift_ppm=?, note=? WHERE id=?",
            (local_ms, drift_ppm, note, device_id),
        )
        return row_to_dict(conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone())


@router.get("/设备/{device_id}")
def get_device(device_id: int):
    with db() as conn:
        row = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not row:
            raise HTTPException(404, "设备不存在")
        return row_to_dict(row)


@router.get("/设备/{device_id}/写戳旁读")
def device_stamp_readside(device_id: int):
    """设备 local 列单独打开：当前 local / 在途 target + 每笔戳对 local 的撕裂点。"""
    with db() as conn:
        out = device_local_view(conn, device_id)
    if out.get("错误"):
        raise HTTPException(404, out["错误"])
    return out


@router.post("/设备/{device_id}/退役")
def retire_device(device_id: int):
    with write_tx() as conn:
        row = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not row:
            raise HTTPException(404, "设备不存在")
        open_n = conn.execute(
            "SELECT COUNT(*) AS c FROM sync_tickets WHERE device_id=? AND status='在途'",
            (device_id,),
        ).fetchone()["c"]
        if open_n:
            raise HTTPException(409, "有在途校时单，拒绝退役")
        conn.execute("DELETE FROM devices WHERE id=?", (device_id,))
        return {"结果": "已退役", "设备": row["name"]}


@router.patch("/设备/{device_id}")
def patch_device(device_id: int, body: DevicePatch):
    return _panel_device_impl(device_id, body)


@router.get("/设备")
def list_devices():
    return _panel_devices_list_impl()
