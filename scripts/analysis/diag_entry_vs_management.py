#!/usr/bin/env python3
"""진단(read-only): 손실>이익의 원인이 진입 타이밍인가 포지션 관리인가.

가설 분리:
- 진입 타이밍 문제 → 청산된 손실/본절 포지션의 MFE_R 이 작다(진입하자마자 역행).
- 포지션 관리 문제 → MFE_R 은 컸는데(진입은 맞았는데) net_R 이 작다(되돌림/본절로 조기절단).

MFE_R = mfe_pct / risk_pct (risk_pct = |entry-SL|/entry). net_R = reconstructor SSOT.
"""
import json, sys, statistics as st
from collections import Counter, defaultdict
sys.path.insert(0, ".")
from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.position_reconstructor import reconstruct_positions

SYM = sys.argv[1] if len(sys.argv) > 1 else "ETHUSDT"
SIDE = sys.argv[2] if len(sys.argv) > 2 else "SHORT"   # SHORT|LONG|ALL

rows = json.load(open(Settings.trade_log_path))
rows = [r for r in rows if isinstance(r, dict)]

# id -> row (진입·청산 모두 id 로 색인)
byid = {r["id"]: r for r in rows if r.get("id") is not None}
recon = reconstruct_positions(rows, venue="paper")

def med(xs): return round(st.median(xs), 4) if xs else None
def mean(xs): return round(st.mean(xs), 4) if xs else None

records = []
for p in recon.positions:
    if p.symbol != SYM:
        continue
    if SIDE != "ALL" and p.direction != SIDE:
        continue
    o = byid.get(p.opener_id) or {}
    # close-row: mfe_pct 보유한 closer 우선, 없으면 final_close_id
    clist = [byid[c] for c in (p.closer_ids or ()) if c in byid]
    c = next((x for x in clist if x.get("mfe_pct") is not None), None) \
        or byid.get(p.final_close_id) or (clist[-1] if clist else {})
    entry = o.get("price") or p.avg_entry_price
    sl = o.get("stop_loss") or o.get("initial_stop_loss")
    risk_pct = abs(entry - sl) / entry if (entry and sl) else None
    mfe_pct = c.get("mfe_pct")
    mfe_r = (mfe_pct / 100.0) / risk_pct if (mfe_pct is not None and risk_pct) else None
    records.append({
        "ts": o.get("ts") or p.open_ts,
        "entry": entry, "exit_reason": c.get("exit_reason") or "?",
        "net_r": p.r_multiple_net, "outcome": p.outcome,
        "mfe_pct": mfe_pct, "mfe_r": mfe_r,
        "signal": p.signal,
    })

records.sort(key=lambda x: x["ts"] or "")
n = len(records)
print(f"========== {SYM} {SIDE} — n={n} (paper, reconstructor net-R) ==========\n")

# 1) win/loss 비대칭
wins = [r["net_r"] for r in records if r["outcome"] == "win" and r["net_r"] is not None]
losses = [r["net_r"] for r in records if r["outcome"] == "loss" and r["net_r"] is not None]
be = [r for r in records if r["outcome"] == "breakeven"]
print(f"[1] 승/패 비대칭")
print(f"  win  n={len(wins):2d}  net_R mean={mean(wins)}  median={med(wins)}")
print(f"  loss n={len(losses):2d}  net_R mean={mean(losses)}  median={med(losses)}")
print(f"  breakeven n={len(be)}")
all_r = [r['net_r'] for r in records if r['net_r'] is not None]
print(f"  ► 전체 net_R 합계={round(sum(all_r),3)}  mean={mean(all_r)}  (expectancy)")
if wins and losses:
    print(f"  ► 평균 손실크기/평균 이익크기 = {round(abs(mean(losses))/mean(wins),2)}x")

# 2) 핵심: 청산이유별 MFE_R (진입 vs 관리 판별)
print(f"\n[2] 청산이유별 MFE_R 분포 (★진입 vs 관리 판별)")
by_exit = defaultdict(list)
for r in records:
    by_exit[r["exit_reason"]].append(r)
for ex, grp in sorted(by_exit.items(), key=lambda kv: -len(kv[1])):
    mfes = [g["mfe_r"] for g in grp if g["mfe_r"] is not None]
    nrs = [g["net_r"] for g in grp if g["net_r"] is not None]
    print(f"  {ex:24s} n={len(grp):2d}  MFE_R med={med(mfes)}  net_R med={med(nrs)}")

# 3) 손실/본절 포지션의 MFE 진단
bad = [r for r in records if r["outcome"] in ("loss", "breakeven") and r["mfe_r"] is not None]
if bad:
    mfes = [r["mfe_r"] for r in bad]
    big_mfe = [r for r in bad if r["mfe_r"] >= 0.7]   # 진입은 맞았던 = 관리손실 후보
    small_mfe = [r for r in bad if r["mfe_r"] < 0.3]  # 진입부터 안됨 = 진입손실 후보
    print(f"\n[3] ★손실/본절 청산 {len(bad)}건의 MFE_R 진단")
    print(f"  MFE_R median={med(mfes)}")
    print(f"  MFE_R≥0.7 (진입 맞았는데 못먹음=관리문제): {len(big_mfe)}건 ({round(100*len(big_mfe)/len(bad))}%)")
    print(f"  MFE_R<0.3 (진입부터 역행=진입문제):       {len(small_mfe)}건 ({round(100*len(small_mfe)/len(bad))}%)")

# 4) 재진입 패턴 (청산 후 3시간 내 같은 방향 재진입)
from datetime import datetime
def parse(ts):
    try: return datetime.fromisoformat(str(ts).replace("Z","+00:00"))
    except: return None
print(f"\n[4] 재진입 패턴 (직전 청산 후 3h 내 동방향 재진입)")
reentries = 0
for i in range(1, len(records)):
    prev, cur = records[i-1], records[i]
    pt, ct = parse(prev["ts"]), parse(cur["ts"])
    if pt and ct:
        gap_h = (ct - pt).total_seconds() / 3600
        if 0 <= gap_h <= 3:
            reentries += 1
            tag = "↻재진입" if prev["outcome"] != "win" else ""
            print(f"  {cur['ts'][:16]}  gap={gap_h:.1f}h  prev={prev['outcome']:9s} net_R={cur['net_r']} {tag}")
print(f"  ► 빠른 재진입 {reentries}/{n-1}건")
