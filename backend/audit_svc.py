"""审计日志只读。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(
    user=Depends(current_user),
    action: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM audit_logs WHERE 1=1"
        args: list = []
        if action:
            q += " AND action LIKE ?"
            args.append(f"%{action}%")
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/relay-release")
def relay_release_audit(user=Depends(current_user), limit: int = Query(200, le=500)):
    """释推当班册：拒写对照 / 影子草案 / 联表升正 / 甲事务放行 同册可查。"""
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT * FROM audit_logs WHERE action LIKE 'release.%' ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )