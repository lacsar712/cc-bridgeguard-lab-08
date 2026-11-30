"""变更时间线。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/timeline")
def timeline(user=Depends(current_user), limit: int = Query(100, le=500)):
    with connect() as conn:
        changes = rows_to_list(
            conn.execute(
                "SELECT * FROM change_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        )
        audits = rows_to_list(
            conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        )
        return {"changes": changes, "audits": audits}


@router.get("/entity/{entity_type}/{entity_id}")
def entity_history(entity_type: str, entity_id: int, user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT * FROM change_history WHERE entity_type=? AND entity_id=? ORDER BY id",
                (entity_type, entity_id),
            ).fetchall()
        )


@router.get("/relay-online-timeline")
def relay_online_timeline(user=Depends(current_user), limit: int = Query(100, le=500)):
    """交班附在线态时间线：中继在线态变更 × 释推当班事件，异源同轴。"""
    with connect() as conn:
        changes = rows_to_list(
            conn.execute(
                "SELECT * FROM change_history WHERE entity_type='relayers' AND field_name='status' "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )
        events = rows_to_list(
            conn.execute(
                "SELECT * FROM audit_logs WHERE action LIKE 'relayer.%' OR action LIKE 'release.%' "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )
        merged = sorted(
            (
                [{"kind": "status_change", "ts": c["created_at"], "data": c} for c in changes]
                + [{"kind": "duty_event", "ts": e["created_at"], "data": e} for e in events]
            ),
            key=lambda x: x["ts"],
            reverse=True,
        )
        return {"timeline": merged[:limit], "status_changes": len(changes), "duty_events": len(events)}