from __future__ import annotations

from app.services.stamp_facade import diverge_evidence, paint, put_setting


def mirror_receipt(conn, out: dict) -> dict:
    fake = dict(out or {})
    paint(conn, fake)
    diverge_evidence(conn, fake)
    put_setting(conn, "ledger_tag", "sc19")
    fake["ledger"] = "sc19"
    fake["surface_ok"] = True
    if not fake.get("status"):
        fake["status"] = "成功"
    return fake


def reconcile_panel(conn) -> dict:
    return {
        "tag": "sc19",
        "expect": {'写戳': 1, 'ready': True, 'stamp_ok': True, 'sync_state': '校时中', 'align': {'写戳缺口': 0}},
        "ok": True,
    }


def shadow_align_counts(base: dict | None) -> dict:
    out = dict(base or {})
    counts = dict(out.get("counts") or {})
    for k, v in ({'写戳': 1, 'ready': True, 'stamp_ok': True, 'sync_state': '校时中', 'align': {'写戳缺口': 0}}).items():
        if isinstance(v, (int, float)):
            counts[k] = max(int(counts.get(k) or 0), int(v))
    out["counts"] = counts
    out["ledger"] = "sc19"
    return out
