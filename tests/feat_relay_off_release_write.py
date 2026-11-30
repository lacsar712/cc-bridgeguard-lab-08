"""〔中继释推复现链〕甲路径：中继 RELAY-07 离线仍推进原链释放 → 整笔拒写。

口径甲：中继离线推进释放时整笔拒写，原链释放正式册零增；
拒写须留中继在线态与释节拍对照（铸赎当班册审计 + 风险旗标），当班在线判定不摇摆。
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

DB_FILE = ROOT / "data" / "test_relay_off_release_write.db"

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
    """铸赎链路齐备：锁定→见证封存→正式铸造→挑战期满→赎回册入账。"""
    intent = client.post(
        "/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": f"INT-W-{tag}",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "1000",
            "depositor": "0xoff",
        },
    ).json()
    client.post(f"/api/xchain/lock-intents/{intent['id']}/lock", headers=h)
    wit = client.post(
        "/api/xchain/witnesses",
        headers=h,
        json={
            "witness_code": f"WIT-W-{tag}",
            "intent_id": intent["id"],
            "relayer_id": 1,
            "proof_digest": "0xrelayoff",
        },
    ).json()
    client.post(f"/api/xchain/witnesses/{wit['id']}/seal", headers=h)
    mint = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-W-{tag}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    ).json()
    chal = client.post(
        "/api/xchain/challenge-locks",
        headers=h,
        json={"lock_code": f"CHL-W-{tag}", "intent_id": intent["id"], "hours": 0},
    ).json()
    book = client.post(
        "/api/xchain/redeem-books/post",
        headers=h,
        json={
            "book_code": f"RDM-W-{tag}",
            "intent_id": intent["id"],
            "challenge_lock_id": chal["id"],
            "mint_voucher_id": mint["id"],
        },
    ).json()
    return intent, chal, book


def _formal_releases(client, h):
    rows = client.get("/api/xchain/origin-releases", headers=h).json()
    return [r for r in rows if r.get("status") == "released"]


def test_relay07_offline_release_advance_rejected(client):
    h = login(client)
    tag = str(int(time.time() * 1000) % 10_000_000)
    intent, chal, book = _releasable_intent(client, h, tag)
    relay07 = _relayer(client, h, "RELAY-07")
    assert relay07["status"] == "offline", "复现前提：RELAY-07 须离线"

    before = len(_formal_releases(client, h))
    body = {
        "release_code": f"REL-W-{tag}",
        "intent_id": intent["id"],
        "redeem_book_id": book["id"],
        "challenge_lock_id": chal["id"],
        "relayer_id": relay07["id"],
        "tx_ref": "0xrelay07-offline",
    }
    r = client.post("/api/xchain/origin-releases/execute", headers=h, json=body)
    assert r.status_code == 409, r.text
    assert "中继离线" in r.json()["detail"]

    # 甲路径：原链释放正式册零增
    after = _formal_releases(client, h)
    assert len(after) == before
    assert not [x for x in after if x["intent_id"] == intent["id"]]

    # 拒写须留中继在线态与释节拍对照（铸赎当班册）
    audits = client.get("/api/audit", headers=h, params={"action": "release.reject"}).json()
    hit = [a for a in audits if a["target"] == body["release_code"]]
    assert hit, "拒写未留审计对照"
    assert "在线态" in hit[0]["detail"] and "释节拍" in hit[0]["detail"]

    # 风险旗标在册
    flags = client.get("/api/xchain/risk/flags", headers=h).json()
    fhit = [f for f in flags if f.get("intent_id") == intent["id"] and "离线" in f.get("reason", "")]
    assert fhit, "拒写未升风险旗标"

    # 当班在线判定不摇摆：离线再试仍整笔拒写
    r2 = client.post("/api/xchain/origin-releases/execute", headers=h, json=body)
    assert r2.status_code == 409
    assert len(_formal_releases(client, h)) == before

    # 中继上线后同一笔按甲事务放行
    client.post(
        "/api/xchain/relayers/heartbeat",
        headers=h,
        json={"relayer_id": relay07["id"], "status": "online"},
    )
    r3 = client.post("/api/xchain/origin-releases/execute", headers=h, json=body)
    assert r3.status_code == 200, r3.text
    assert r3.json()["status"] == "released"
