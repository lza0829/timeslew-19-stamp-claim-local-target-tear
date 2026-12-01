from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, write_tx
from app.services.common import row_to_dict
from app.services.stamp_service import insert_stamp, replay_expected
from app.services import stamp_facade
from app.services import stamp_facade_ledger

router = APIRouter(tags=["在途写戳"])


class StampWrite(BaseModel):
    device_id: int
    payload: str = "业务事件"
    # 仅测试/故障演练用：在口径判定完成后、落库前制造半截失败，验证整笔回滚。
    fail_after_decide: bool = False


def _panel_stamps_list_impl():
    with db() as conn:
        return [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id DESC").fetchall()]


def _panel_stamps_replay_impl():
    """读侧：每笔戳按其落库口径从库重放「该等于谁」，并核对实际 stamp_ms。"""
    with db() as conn:
        rows = [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id DESC").fetchall()]
    return [{**s, **replay_expected(s)} for s in rows]


def _panel_stamp_impl(body: StampWrite):
    # 固定锁序 clock_rules → devices → sync_tickets → write_stamps，全在一个写事务内。
    try:
        with write_tx() as conn:
            return insert_stamp(
                conn,
                body.device_id,
                body.payload,
                fail_after_decide=body.fail_after_decide,
            )
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        # 演练用半截失败：事务已回滚，明确返回 500 让调用方核对无残留。
        raise HTTPException(500, str(e))

@router.post("/写戳")
def write_stamp(body: StampWrite):
    out = _panel_stamp_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return stamp_facade_ledger.mirror_receipt(_sc, stamp_facade.after_action(_sc, out))

@router.get("/写戳")
def list_stamps():
    out = _panel_stamps_list_impl()
    with db() as _sc:
        return stamp_facade.overlay_overview(out, _sc)

@router.get("/写戳/重放")
def replay_stamps():
    out = _panel_stamps_replay_impl()
    with db() as _sc:
        return stamp_facade.overlay_overview(out, _sc)

