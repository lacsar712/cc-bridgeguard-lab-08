"""原链释放令 — 须赎回册与挑战满期；中继离线禁止推进原链释放。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import release as lock_release
from locks import try_acquire
from models import RELAY_RELEASE_MUTEX
from policies import (
    challenge_period_cleared,
    get_relayer,
    record_release_reject,
    relay_cadence_detail,
    require_redeem_posted,
    require_relayer_online,
)

router = APIRouter(prefix="/api/xchain/origin-releases", tags=["origin-releases"])


class ReleaseBody(BaseModel):
    release_code: str = Field(min_length=2, max_length=40)
    intent_id: int
    redeem_book_id: int
    challenge_lock_id: int
    relayer_id: int
    tx_ref: str = ""
    note: str = ""


class ShadowBody(BaseModel):
    draft_code: str = Field(min_length=2, max_length=40)
    intent_id: int
    redeem_book_id: int
    relayer_id: int
    tx_ref: str = ""
    note: str = ""


class PromoteBody(BaseModel):
    draft_id: int


def _intent_has_formal_release(conn, intent_id: int) -> bool:
    return bool(
        conn.execute(
            "SELECT id FROM release_orders WHERE intent_id=? AND status='released'", (intent_id,)
        ).fetchone()
    )


@router.get("")
def list_releases(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM release_orders ORDER BY id DESC").fetchall())


@router.get("/drafts")
def list_release_drafts(user=Depends(current_user)):
    """中继影子草案账（乙路径）— 与正式册分账。"""
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT d.*, r.relayer_code, r.status relay_status, i.intent_code "
                "FROM release_drafts d "
                "JOIN relayers r ON r.id=d.relayer_id "
                "JOIN lock_intents i ON i.id=d.intent_id "
                "ORDER BY d.id DESC"
            ).fetchall()
        )


@router.get("/cadence")
def release_cadence(user=Depends(current_user)):
    """中继在线态×释节拍双栏联查 — 离线禁推进，不做假绿。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.id relayer_id, r.relayer_code, r.status relay_status, r.last_heartbeat, "
            "b.bridge_code, "
            "(SELECT COUNT(*) FROM release_drafts d WHERE d.relayer_id=r.id AND d.status='draft') "
            "pending_drafts, "
            "(SELECT COUNT(*) FROM release_orders o WHERE o.relayer_id=r.id AND o.status='released') "
            "released_count "
            "FROM relayers r JOIN bridges b ON b.id=r.bridge_id ORDER BY r.id"
        ).fetchall()
        out = []
        for row in rows:
            item = row_to_dict(row)
            item["gate"] = "可推进" if item["relay_status"] == "online" else "禁推进"
            out.append(item)
        return out


@router.post("/execute")
def execute_release(body: ReleaseBody, user=Depends(require_roles("operator", "admin"))):
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        require_redeem_posted(conn, body.intent_id)
        chal = conn.execute("SELECT * FROM challenge_locks WHERE id=?", (body.challenge_lock_id,)).fetchone()
        if not chal or chal["intent_id"] != body.intent_id:
            raise HTTPException(409, "挑战锁不匹配")
        if not challenge_period_cleared(conn, body.challenge_lock_id):
            raise HTTPException(409, "挑战期未满不可释放原链资产")
        book = conn.execute(
            "SELECT * FROM redeem_books WHERE id=? AND status='posted'", (body.redeem_book_id,)
        ).fetchone()
        if not book or book["intent_id"] != body.intent_id:
            raise HTTPException(409, "赎回册无效")
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (body.intent_id,)).fetchone()
        if intent["status"] == "released" or _intent_has_formal_release(conn, body.intent_id):
            raise HTTPException(409, "该意图已释放原链资产，禁止拼缝")
        relayer = get_relayer(conn, body.relayer_id)
        if relayer["bridge_id"] != intent["bridge_id"]:
            raise HTTPException(409, "中继与意图所在桥不匹配")
        if relayer["status"] != "online":
            # 甲路径：中继离线推进释放 → 整笔拒写，正式册零增；拒写留在线态×释节拍对照
            record_release_reject(conn, user["username"], body.release_code, relayer, body.intent_id, "blocked")
            conn.commit()
        require_relayer_online(conn, body.relayer_id)
        # 并发争用占位键「中继释放互斥」：败方整笔拒写，不得升正式
        if not try_acquire(conn, RELAY_RELEASE_MUTEX, user["username"], "原链释放推进"):
            raise HTTPException(409, f"写路径资源被占用：{RELAY_RELEASE_MUTEX}")
        if conn.execute("SELECT id FROM release_orders WHERE release_code=?", (body.release_code,)).fetchone():
            raise HTTPException(409, "释放号重复")
        cur = conn.execute(
            "INSERT INTO release_orders(release_code,intent_id,redeem_book_id,relayer_id,status,released_at,"
            "released_by,tx_ref,note) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                body.release_code,
                body.intent_id,
                body.redeem_book_id,
                body.relayer_id,
                "released",
                time.time(),
                user["username"],
                body.tx_ref,
                body.note,
            ),
        )
        conn.execute("UPDATE lock_intents SET status='released' WHERE id=?", (body.intent_id,))
        audit(
            conn,
            user["username"],
            "release.execute",
            body.release_code,
            f"{relay_cadence_detail(relayer, 'advanced')}｜tx={body.tx_ref}",
        )
        record_change(conn, "release_orders", cur.lastrowid, "status", "pending", "released", user["username"])
        lock_release(conn, RELAY_RELEASE_MUTEX, user["username"])
        conn.commit()
        return row_to_dict(conn.execute("SELECT * FROM release_orders WHERE id=?", (cur.lastrowid,)).fetchone())


@router.post("/shadow")
def shadow_release(body: ShadowBody, user=Depends(require_roles("operator", "admin"))):
    """乙路径：离线节拍只写入中继影子草案账，不计正式册。"""
    with connect() as conn:
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (body.intent_id,)).fetchone()
        if not intent:
            raise HTTPException(404, "锁定意图不存在")
        if intent["status"] == "released" or _intent_has_formal_release(conn, body.intent_id):
            raise HTTPException(409, "该意图已释放原链资产，禁止拼缝")
        book = conn.execute(
            "SELECT * FROM redeem_books WHERE id=? AND status='posted'", (body.redeem_book_id,)
        ).fetchone()
        if not book or book["intent_id"] != body.intent_id:
            raise HTTPException(409, "赎回册无效")
        relayer = get_relayer(conn, body.relayer_id)
        if relayer["bridge_id"] != intent["bridge_id"]:
            raise HTTPException(409, "中继与意图所在桥不匹配")
        if conn.execute("SELECT id FROM release_drafts WHERE draft_code=?", (body.draft_code,)).fetchone():
            raise HTTPException(409, "草案号重复")
        if conn.execute(
            "SELECT id FROM release_drafts WHERE intent_id=? AND status='draft'", (body.intent_id,)
        ).fetchone():
            raise HTTPException(409, "该意图已有待升正草案，禁止拼缝")
        cur = conn.execute(
            "INSERT INTO release_drafts(draft_code,intent_id,redeem_book_id,relayer_id,status,tx_ref,"
            "created_by,created_at,note) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                body.draft_code,
                body.intent_id,
                body.redeem_book_id,
                body.relayer_id,
                "draft",
                body.tx_ref,
                user["username"],
                time.time(),
                body.note,
            ),
        )
        audit(
            conn,
            user["username"],
            "release.shadow",
            body.draft_code,
            relay_cadence_detail(relayer, "draft"),
        )
        conn.commit()
        return row_to_dict(
            conn.execute("SELECT * FROM release_drafts WHERE id=?", (cur.lastrowid,)).fetchone()
        )


@router.post("/promote")
def promote_release(body: PromoteBody, user=Depends(require_roles("operator", "admin"))):
    """乙路径升正：中继在线后单事务联表写入释册，不回写中继在线态。"""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        draft = conn.execute("SELECT * FROM release_drafts WHERE id=?", (body.draft_id,)).fetchone()
        if not draft:
            raise HTTPException(404, "影子草案不存在")
        if draft["status"] != "draft":
            raise HTTPException(409, "草案已升正或作废")
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (draft["intent_id"],)).fetchone()
        relayer = get_relayer(conn, draft["relayer_id"])
        if relayer["status"] != "online":
            # 离线升正 = 假绿推进 → 整笔拒写并留对照
            record_release_reject(
                conn, user["username"], draft["draft_code"], relayer, draft["intent_id"], "promote-blocked"
            )
            conn.commit()
        require_relayer_online(conn, draft["relayer_id"])
        if intent["status"] == "released" or _intent_has_formal_release(conn, draft["intent_id"]):
            raise HTTPException(409, "该意图已释放原链资产，禁止拼缝")
        chal = conn.execute(
            "SELECT * FROM challenge_locks WHERE intent_id=? ORDER BY id DESC LIMIT 1", (draft["intent_id"],)
        ).fetchone()
        if not chal or not challenge_period_cleared(conn, chal["id"]):
            raise HTTPException(409, "挑战期未满不可释放原链资产")
        book = conn.execute(
            "SELECT * FROM redeem_books WHERE id=? AND status='posted'", (draft["redeem_book_id"],)
        ).fetchone()
        if not book or book["intent_id"] != draft["intent_id"]:
            raise HTTPException(409, "赎回册无效")
        if conn.execute("SELECT id FROM release_orders WHERE release_code=?", (draft["draft_code"],)).fetchone():
            raise HTTPException(409, "释放号重复")
        # 并发争用占位键「中继释放互斥」：升正与甲事务同闸，败方不得升正式
        if not try_acquire(conn, RELAY_RELEASE_MUTEX, user["username"], "影子草案升正"):
            raise HTTPException(409, f"写路径资源被占用：{RELAY_RELEASE_MUTEX}")
        cur = conn.execute(
            "INSERT INTO release_orders(release_code,intent_id,redeem_book_id,relayer_id,status,released_at,"
            "released_by,tx_ref,note) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                draft["draft_code"],
                draft["intent_id"],
                draft["redeem_book_id"],
                draft["relayer_id"],
                "released",
                time.time(),
                user["username"],
                draft["tx_ref"],
                draft["note"],
            ),
        )
        release_id = cur.lastrowid
        conn.execute(
            "UPDATE release_drafts SET status='promoted', promoted_release_id=?, promoted_at=? WHERE id=?",
            (release_id, time.time(), draft["id"]),
        )
        conn.execute("UPDATE lock_intents SET status='released' WHERE id=?", (draft["intent_id"],))
        audit(
            conn,
            user["username"],
            "release.promote",
            draft["draft_code"],
            f"{relay_cadence_detail(relayer, 'promoted')}｜联表升正→release:{release_id}",
        )
        record_change(conn, "release_drafts", draft["id"], "status", "draft", "promoted", user["username"])
        record_change(conn, "release_orders", release_id, "status", "pending", "released", user["username"])
        lock_release(conn, RELAY_RELEASE_MUTEX, user["username"])
        conn.commit()
        return row_to_dict(
            conn.execute("SELECT * FROM release_orders WHERE id=?", (release_id,)).fetchone()
        )
