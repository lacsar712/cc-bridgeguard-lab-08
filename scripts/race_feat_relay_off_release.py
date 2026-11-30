#!/usr/bin/env python3
"""释册对打双请求压测 — 并发争抢「中继释放互斥」（bridgeguard-08）。

双请求对打同一意图的释推：无锁则双成；现闸须恰一成一败，正式册恰增一笔。
用法：python scripts/race_feat_relay_off_release.py [--rounds N]
退出码：0=全部轮次恰一成一败；1=出现无锁双成或双败。
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "race_relay_off_release.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from app import app  # noqa: E402

MUTEX_KEY = "中继释放互斥"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def login(base: str) -> dict:
    r = httpx.post(f"{base}/api/auth/login", json={"username": "operator", "password": "mint123"})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def releasable_intent(base: str, h: dict, tag: str) -> tuple[int, int, int]:
    intent = httpx.post(
        f"{base}/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": f"INT-P-{tag}",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "5000",
            "depositor": "0xpress",
        },
    ).json()
    httpx.post(f"{base}/api/xchain/lock-intents/{intent['id']}/lock", headers=h)
    wit = httpx.post(
        f"{base}/api/xchain/witnesses",
        headers=h,
        json={
            "witness_code": f"WIT-P-{tag}",
            "intent_id": intent["id"],
            "relayer_id": 1,
            "proof_digest": "0xpress",
        },
    ).json()
    httpx.post(f"{base}/api/xchain/witnesses/{wit['id']}/seal", headers=h)
    mint = httpx.post(
        f"{base}/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-P-{tag}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    ).json()
    chal = httpx.post(
        f"{base}/api/xchain/challenge-locks",
        headers=h,
        json={"lock_code": f"CHL-P-{tag}", "intent_id": intent["id"], "hours": 0},
    ).json()
    book = httpx.post(
        f"{base}/api/xchain/redeem-books/post",
        headers=h,
        json={
            "book_code": f"RDM-P-{tag}",
            "intent_id": intent["id"],
            "challenge_lock_id": chal["id"],
            "mint_voucher_id": mint["id"],
        },
    ).json()
    return intent["id"], chal["id"], book["id"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=3)
    args = ap.parse_args()

    dbmod.init_db()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(200):
        try:
            httpx.get(f"{base}/api/health", timeout=0.5)
            break
        except Exception:
            time.sleep(0.05)

    h = login(base)
    relayers = httpx.get(f"{base}/api/xchain/relayers", headers=h).json()
    arb = [r for r in relayers if r["relayer_code"] == "RL-ARB-A"][0]
    print(f"压测目标 {base} · 占位键「{MUTEX_KEY}」· 驱动中继 {arb['relayer_code']}({arb['status']})")

    failures = 0
    for rnd in range(1, args.rounds + 1):
        tag = f"{int(time.time() * 1000) % 10_000_000}{rnd}"
        intent_id, chal_id, book_id = releasable_intent(base, h, tag)

        def fire(code: str) -> int:
            r = httpx.post(
                f"{base}/api/xchain/origin-releases/execute",
                headers=h,
                json={
                    "release_code": code,
                    "intent_id": intent_id,
                    "redeem_book_id": book_id,
                    "challenge_lock_id": chal_id,
                    "relayer_id": arb["id"],
                    "tx_ref": "0xpress",
                },
                timeout=30,
            )
            return r.status_code

        codes = [f"REL-P-{tag}-A", f"REL-P-{tag}-B"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(fire, codes))
        releases = httpx.get(f"{base}/api/xchain/origin-releases", headers=h).json()
        mine = [r for r in releases if r["intent_id"] == intent_id and r["status"] == "released"]
        ok = statuses.count(200) == 1 and statuses.count(409) == 1 and len(mine) == 1
        verdict = "恰一成一败" if ok else "无锁双成/双败异常"
        print(f"轮{rnd}: 对打状态={statuses} 正式册增量={len(mine)} → {verdict}")
        failures += 0 if ok else 1

    events = httpx.get(f"{base}/api/locks", headers=h).json()
    keyed = [e for e in events if e["resource_key"] == MUTEX_KEY]
    print(f"争用键单列留痕：{len(keyed)} 条「{MUTEX_KEY}」事件")
    srv.should_exit = True
    t.join(timeout=5)
    if failures or not keyed:
        print("RACE-FAIL")
        return 1
    print("RACE-PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
