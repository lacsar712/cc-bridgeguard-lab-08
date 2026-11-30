# 跨链桥铸赎守卫台（cc-bridgeguard-lab）

**所属领域：其它垂类行业 · 子方向：web3 跨链桥资产铸赎**

产品链路：原链锁定意图 → 跨链桥路由 → 见证封存 → 目标链铸造凭证 → 挑战期锁 → 赎回册回写 → 中继监控 → 原链释放。

## 骨架一句话

原链资产锁定后须先封存有效见证，才能铸造目标链凭证并回写赎回册；未封存见证则正式铸造凭证与赎回册零增；挑战期锁定后才能释放原链资产。

## H3 写路径备选

1. 见证封存→铸造凭证：未封存整笔拒写正式凭证 vs 影子凭证草案待封存后原子升正
2. 挑战期→赎回册：缺挑战锁整笔拒写赎回 vs 影子赎回草案
3. 挑战满期→原链释放：未满期整笔拒释放 vs 影子释放草案

## 中继离线禁止推进原链释放（bridgeguard-08）

主链路：中继离线禁止推进原链释放（复现：中继 RELAY-07 离线仍推进原链释放）。

- 甲路径：中继离线推进释放时整笔拒写，原链释放正式册零增；拒写留中继在线态×释节拍对照（铸赎当班册审计 `release.reject_offline` ＋ 风险旗标）。
- 乙路径：离线节拍只写入中继影子草案账（`release_drafts`）；中继在线后单事务联表写入释册升正（`/api/xchain/origin-releases/promote`）。

取舍：释推只许甲事务或乙草案，禁止拼缝；中继在线态与释节拍分账双栏，联表升正不做成中继页闪绿；当班在线判定不摇摆。

并发争用占位键是「中继释放互斥」：对打磨铸赎败方不得升正式，争用键单列于写闸争用页。

对账跑批同事务联查拼缝与节拍滞留；交班附在线态时间线（`/api/history/relay-online-timeline`）。

压测：`python scripts/race_feat_relay_off_release.py` 对打双请求，须恰一成一败。

## 一键起环境

```bash
docker compose up -d --build
```

浏览器：http://localhost:12340

| 账号 | 密码 | 角色 |
| --- | --- | --- |
| admin | bridge123 | 桥治理 |
| operator | mint123 | 铸造操作员 |
| viewer | view123 | 只读 |

## 本地开发

```powershell
cd projects/cc-bridgeguard-lab
$env:PYTHONPATH="backend"
python -m uvicorn app:app --app-dir backend --reload --port 8040
python -m pytest -q
python scripts/count_loc.py
```

## 空桩（501）

- `oracle_finality_bridge` — 终局性预言机桥
- `compliance_screen_bridge` — 合规筛查桥
