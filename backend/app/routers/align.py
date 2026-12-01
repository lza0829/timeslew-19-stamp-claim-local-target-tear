from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.stamp_readside import align_projection_view

router = APIRouter(tags=["对读屏"])


@router.get("/对读")
def align_view():
    with db() as conn:
        return align_projection_view(conn)


@router.get("/对读/写戳格")
def align_stamp_grid():
    """对读写戳格单独打开：设备/源钟/在途单/戳同屏，每笔戳摊开写戳缺口。"""
    with db() as conn:
        return align_projection_view(conn)
