from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, write_tx
from app.services.stamp_service import all_stamp_audits, insert_stamp
from app.services.stamp_readside import write_stamp_service_view
from app.services.stamp_receipt import stamp_write_receipt

router = APIRouter(tags=["在途写戳"])


class StampWrite(BaseModel):
    device_id: int
    payload: str = "业务事件"
    # 仅测试/故障演练用：在口径判定完成后、落库前制造半截失败，验证整笔回滚。
    fail_after_decide: bool = False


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
    stamp = _panel_stamp_impl(body)
    # 落库后只做「如实回执」：按该笔快照重放裁决成功色，绝不改写戳行。
    with db() as conn:
        return stamp_write_receipt(conn, stamp)


def _stamps_list_desc(conn):
    """事件序升序审计后再倒序，最新在前；每行带重放 + 当前旁读 + 缺口裁决。"""
    return list(reversed(all_stamp_audits(conn)))


@router.get("/写戳")
def list_stamps():
    with db() as conn:
        return _stamps_list_desc(conn)


@router.get("/写戳/重放")
def replay_stamps():
    """读侧：每笔戳按其落库口径从库重放，附当前 local/target 旁读与写戳缺口裁决。"""
    with db() as conn:
        return _stamps_list_desc(conn)


@router.get("/写戳/事件序")
def stamp_event_sequence():
    """写戳事件序与 stamp 旁读同屏：事件序升序 + 每笔 audit + 缺口汇总。"""
    with db() as conn:
        return write_stamp_service_view(conn)
