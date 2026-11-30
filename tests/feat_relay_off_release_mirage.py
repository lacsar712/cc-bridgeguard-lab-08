"""〔中继释推复现链〕乙路径：离线节拍只写中继影子草案账，在线后单事务联表升正。

口径乙：离线时节拍只写入中继影子草案账；中继在线后单事务联表写入释册升正。
禁把离线节拍当成可推进假绿；联表升正不得做成中继页闪绿；释推只许甲事务或乙草案，禁止拼缝。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod

DB_FILE = ROOT / "data" / "test_relay_off_release_mirage.db"

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    dbmod.DB_PATH = DB_FILE
    if DB_FILE.exists():
        DB_FILE.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def login(client, user="operator", password="mint123"):
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _relayer(client, h, code):
    rows = client.get("/api/xchain/relayers", headers=h).json()
    hit = [r for r in rows if r["relayer_code"] == code]
    assert hit, f"中继 {code} 未播种"
    return hit[0]


def _releasable_intent(client, h, tag):
    intent = client.post(
        "/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": f"INT-M-{tag}",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "2000",
            "depositor": "0xmirage",
        },
    ).json()
    client.post(f"/api/xchain/lock-intents/{intent['id']}/lock", headers=h)
    wit = client.post(
        "/api/xchain/witnesses",
        headers=h,
        json={
            "witness_code": f"WIT-M-{tag}",
            "intent_id": intent["id"],
            "relayer_id": 1,
            "proof_digest": "0xmirage",
        },
    ).json()
    client.post(f"/api/xchain/witnesses/{wit['id']}/seal", headers=h)
    mint = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-M-{tag}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    ).json()
    chal = client.post(
        "/api/xchain/challenge-locks",
        headers=h,
        json={"lock_code": f"CHL-M-{tag}", "intent_id": intent["id"], "hours": 0},
    ).json()
    book = client.post(
        "/api/xchain/redeem-books/post",
        headers=h,
        json={
            "book_code": f"RDM-M-{tag}",
            "intent_id": intent["id"],
            "challenge_lock_id": chal["id"],
            "mint_voucher_id": mint["id"],
        },
    ).json()
    return intent, chal, book


def _formal_releases(client, h):
    rows = client.get("/api/xchain/origin-releases", headers=h).json()
    return [r for r in rows if r.get("status") == "released"]


def test_offline_cadence_shadow_then_online_promote(client):
    h = login(client)
    tag = str(int(time.time() * 1000) % 10_000_000)
    intent, chal, book = _releasable_intent(client, h, tag)
    relay07 = _relayer(client, h, "RELAY-07")
    assert relay07["status"] == "offline", "复现前提：RELAY-07 须离线"

    # 乙路径：离线节拍只写入中继影子草案账，正式册零增
    draft_body = {
        "draft_code": f"DRF-M-{tag}",
        "intent_id": intent["id"],
        "redeem_book_id": book["id"],
        "relayer_id": relay07["id"],
        "tx_ref": "0xshadow-beat",
    }
    r = client.post("/api/xchain/origin-releases/shadow", headers=h, json=draft_body)
    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["status"] == "draft"
    assert not [x for x in _formal_releases(client, h) if x["intent_id"] == intent["id"]]

    drafts = client.get("/api/xchain/origin-releases/drafts", headers=h).json()
    assert any(d["draft_code"] == draft_body["draft_code"] and d["status"] == "draft" for d in drafts)

    # 假绿禁止：中继离线时释节拍栏必须判禁推进，不得因草案在册而可推进
    cadence = client.get("/api/xchain/origin-releases/cadence", headers=h).json()
    row07 = [c for c in cadence if c["relayer_code"] == "RELAY-07"][0]
    assert row07["relay_status"] == "offline"
    assert row07["gate"] == "禁推进"
    assert row07["pending_drafts"] >= 1

    # 离线升正 = 假绿推进，整笔拒写
    r2 = client.post(
        "/api/xchain/origin-releases/promote", headers=h, json={"draft_id": draft["id"]}
    )
    assert r2.status_code == 409, r2.text
    assert "中继离线" in r2.json()["detail"]
    assert not [x for x in _formal_releases(client, h) if x["intent_id"] == intent["id"]]

    # 中继真实心跳上线（非升正副作用）
    client.post(
        "/api/xchain/relayers/heartbeat",
        headers=h,
        json={"relayer_id": relay07["id"], "status": "online"},
    )
    before_promote = _relayer(client, h, "RELAY-07")

    # 在线后单事务联表升正：草案→释册、意图→released，一笔事务落定
    r3 = client.post(
        "/api/xchain/origin-releases/promote", headers=h, json={"draft_id": draft["id"]}
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["status"] == "released"
    assert r3.json()["relayer_id"] == relay07["id"]

    drafts2 = client.get("/api/xchain/origin-releases/drafts", headers=h).json()
    mine = [d for d in drafts2 if d["draft_code"] == draft_body["draft_code"]][0]
    assert mine["status"] == "promoted"
    assert mine["promoted_release_id"] == r3.json()["id"]

    intent_row = client.get(f"/api/xchain/lock-intents/{intent['id']}", headers=h).json()
    assert intent_row["status"] == "released"

    # 分账：联表升正不得回写中继在线态（禁中继页闪绿）
    after_promote = _relayer(client, h, "RELAY-07")
    assert after_promote == before_promote

    cadence2 = client.get("/api/xchain/origin-releases/cadence", headers=h).json()
    row07b = [c for c in cadence2 if c["relayer_code"] == "RELAY-07"][0]
    assert row07b["gate"] == "可推进"
    assert row07b["pending_drafts"] == 0
    assert row07b["released_count"] >= 1

    # 禁止拼缝：已升正意图不得再走甲事务或乙草案
    r4 = client.post(
        "/api/xchain/origin-releases/execute",
        headers=h,
        json={
            "release_code": f"REL-M-{tag}",
            "intent_id": intent["id"],
            "redeem_book_id": book["id"],
            "challenge_lock_id": chal["id"],
            "relayer_id": relay07["id"],
        },
    )
    assert r4.status_code == 409
    r5 = client.post(
        "/api/xchain/origin-releases/shadow",
        headers=h,
        json={
            "draft_code": f"DRF-M2-{tag}",
            "intent_id": intent["id"],
            "redeem_book_id": book["id"],
            "relayer_id": relay07["id"],
        },
    )
    assert r5.status_code == 409
