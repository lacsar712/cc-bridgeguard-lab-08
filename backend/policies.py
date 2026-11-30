"""跨链铸赎写路径策略。"""
from __future__ import annotations

import os
import sqlite3
import time

from fastapi import HTTPException

from db import audit
from locks import try_acquire


def require_intent_open(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
    if not row:
        raise HTTPException(404, "锁定意图不存在")
    if row["status"] not in ("locked", "minting", "redeeming"):
        raise HTTPException(409, f"意图状态 {row['status']} 不可继续铸赎")
    return row


def require_attestation_sealed(conn: sqlite3.Connection, attestation_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM attestations WHERE id=?", (attestation_id,)).fetchone()
    if not row:
        raise HTTPException(404, "见证不存在")
    if row["status"] != "sealed":
        raise HTTPException(409, "须先封存有效见证方可铸造正式凭证")
    return row


def count_official_mints(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM mint_vouchers WHERE voucher_kind='official' AND status='active'"
    ).fetchone()["c"]


def require_challenge_active(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM challenge_locks WHERE intent_id=? AND status='active' ORDER BY id DESC LIMIT 1",
        (intent_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先锁定挑战期方可回写赎回册")
    return row


def require_redeem_posted(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM redeem_books WHERE intent_id=? AND status='posted' ORDER BY id DESC LIMIT 1",
        (intent_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须有已入账赎回册方可释放原链")
    return row


def challenge_period_cleared(conn: sqlite3.Connection, challenge_id: int) -> bool:
    row = conn.execute("SELECT * FROM challenge_locks WHERE id=?", (challenge_id,)).fetchone()
    if not row:
        return False
    import time

    if row["status"] == "cleared":
        return True
    if row["status"] != "active":
        return False
    return time.time() >= row["ends_at"]


def guard_write_path(conn: sqlite3.Connection, resource_key: str, holder: str, *, mandatory: bool = True) -> None:
    if not try_acquire(conn, resource_key, holder, "铸赎写路径"):
        if mandatory:
            raise HTTPException(409, f"写路径资源被占用：{resource_key}")


def get_relayer(conn: sqlite3.Connection, relayer_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM relayers WHERE id=?", (relayer_id,)).fetchone()
    if not row:
        raise HTTPException(404, "中继不存在")
    return row


def relay_cadence_detail(relayer: sqlite3.Row, cadence: str) -> str:
    """中继在线态与释节拍对照句（双栏分账，拒写/升正同口径）。"""
    return f"中继在线态={relayer['status']}｜释节拍={cadence}｜relayer={relayer['relayer_code']}"


def record_release_reject(
    conn: sqlite3.Connection,
    actor: str,
    target: str,
    relayer: sqlite3.Row,
    intent_id: int,
    cadence: str,
) -> None:
    """拒写留痕：铸赎当班册审计 + 风险旗标，含中继在线态×释节拍对照。"""
    detail = f"{relay_cadence_detail(relayer, cadence)}｜intent={intent_id}"
    audit(conn, actor, "release.reject_offline", target, detail)
    code = f"RISK-ROFF-{int(time.time() * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"
    conn.execute(
        "INSERT INTO risk_flags(flag_code,intent_id,level,reason,status,created_at,cleared_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (
            code,
            intent_id,
            "high",
            f"中继{relayer['relayer_code']}离线推进原链释放被拒：{detail}",
            "open",
            time.time(),
            None,
        ),
    )


def require_relayer_online(conn: sqlite3.Connection, relayer_id: int) -> sqlite3.Row:
    """当班中继在线判定不摇摆：仅 status='online' 可推进原链释放。"""
    row = get_relayer(conn, relayer_id)
    if row["status"] != "online":
        raise HTTPException(
            409, f"中继离线禁止推进原链释放：{row['relayer_code']} 在线态={row['status']}"
        )
    return row
