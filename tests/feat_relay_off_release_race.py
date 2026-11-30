"""〔中继释推复现链〕争用：并发争抢「中继释放互斥」，无锁双成必须被捕捉。

并发争用占位键是「中继释放互斥」；对打磨铸赎败方不得升正式，争用键单列。
双请求对打同一意图的释推，须恰一成一败，正式册恰增一笔。
"""
from __future__ import annotations

import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod

DB_FILE = ROOT / "data" / "test_relay_off_release_race.db"

from app import app  # noqa: E402

MUTEX_KEY = "中继释放互斥"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server():
    dbmod.DB_PATH = DB_FILE
    if DB_FILE.exists():
        DB_FILE.unlink()
    dbmod.init_db()
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    srv = uvicorn.Server(config)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            httpx.get(f"{base}/api/health", timeout=0.5)
            break
        except Exception:
            time.sleep(0.05)
    yield base
    srv.should_exit = True
    t.join(timeout=5)


def _login(base, user="operator", password="mint123"):
    r = httpx.post(f"{base}/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _relayer(base, h, code):
    rows = httpx.get(f"{base}/api/xchain/relayers", headers=h).json()
    return [r for r in rows if r["relayer_code"] == code][0]


def _releasable_intent(base, h, tag):
    intent = httpx.post(
        f"{base}/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": f"INT-R-{tag}",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "3000",
            "depositor": "0xrace",
        },
    ).json()
    httpx.post(f"{base}/api/xchain/lock-intents/{intent['id']}/lock", headers=h)
    wit = httpx.post(
        f"{base}/api/xchain/witnesses",
        headers=h,
        json={
            "witness_code": f"WIT-R-{tag}",
            "intent_id": intent["id"],
            "relayer_id": 1,
            "proof_digest": "0xrace",
        },
    ).json()
    httpx.post(f"{base}/api/xchain/witnesses/{wit['id']}/seal", headers=h)
    mint = httpx.post(
        f"{base}/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-R-{tag}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    ).json()
    chal = httpx.post(
        f"{base}/api/xchain/challenge-locks",
        headers=h,
        json={"lock_code": f"CHL-R-{tag}", "intent_id": intent["id"], "hours": 0},
    ).json()
    book = httpx.post(
        f"{base}/api/xchain/redeem-books/post",
        headers=h,
        json={
            "book_code": f"RDM-R-{tag}",
            "intent_id": intent["id"],
            "challenge_lock_id": chal["id"],
            "mint_voucher_id": mint["id"],
        },
    ).json()
    return intent, chal, book


def _execute(base, h, body):
    r = httpx.post(f"{base}/api/xchain/origin-releases/execute", headers=h, json=body, timeout=30)
    return r.status_code


def test_relay_release_mutex_race(server):
    h = _login(server)
    tag = str(int(time.time() * 1000) % 10_000_000)
    intent, chal, book = _releasable_intent(server, h, tag)
    arb = _relayer(server, h, "RL-ARB-A")
    assert arb["status"] == "online"

    def body(code):
        return {
            "release_code": code,
            "intent_id": intent["id"],
            "redeem_book_id": book["id"],
            "challenge_lock_id": chal["id"],
            "relayer_id": arb["id"],
            "tx_ref": "0xrace",
        }

    # 双请求对打同一意图释推：无锁则双成，须恰一成一败
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = [f"REL-R-{tag}-A", f"REL-R-{tag}-B"]
        statuses = list(pool.map(lambda c: _execute(server, h, body(c)), codes))
    assert statuses.count(200) == 1, f"无锁双成：{statuses}"
    assert statuses.count(409) == 1, f"败方须整笔拒写：{statuses}"

    releases = httpx.get(f"{server}/api/xchain/origin-releases", headers=h).json()
    mine = [r for r in releases if r["intent_id"] == intent["id"] and r["status"] == "released"]
    assert len(mine) == 1, "正式册须恰增一笔"

    # 争用键单列：中继释放互斥须留痕
    events = httpx.get(f"{server}/api/locks", headers=h).json()
    assert any(e["resource_key"] == MUTEX_KEY for e in events), "争用键未单列留痕"


def test_relay_release_mutex_held_blocks_loser(server):
    h = _login(server)
    admin = _login(server, "admin", "bridge123")
    tag = str(int(time.time() * 1000) % 10_000_000 + 1)
    intent, chal, book = _releasable_intent(server, h, tag)
    arb = _relayer(server, h, "RL-ARB-A")

    # 他方持占位键时，释推败方不得升正式
    r = httpx.post(
        f"{server}/api/locks/acquire",
        headers=admin,
        json={"resource_key": MUTEX_KEY, "reason": "对打占位"},
    )
    assert r.status_code == 200, r.text
    body = {
        "release_code": f"REL-R-{tag}",
        "intent_id": intent["id"],
        "redeem_book_id": book["id"],
        "challenge_lock_id": chal["id"],
        "relayer_id": arb["id"],
    }
    r2 = httpx.post(f"{server}/api/xchain/origin-releases/execute", headers=h, json=body)
    assert r2.status_code == 409, r2.text
    releases = httpx.get(f"{server}/api/xchain/origin-releases", headers=h).json()
    assert not [x for x in releases if x["intent_id"] == intent["id"] and x["status"] == "released"]

    # 占位键释放后同一笔可推进
    httpx.post(f"{server}/api/locks/release", headers=admin, json={"resource_key": MUTEX_KEY})
    r3 = httpx.post(f"{server}/api/xchain/origin-releases/execute", headers=h, json=body)
    assert r3.status_code == 200, r3.text
