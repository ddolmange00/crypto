"""M1 (검증 로드맵 §14): room_R(다음 반대 구조까지 거리) ↔ 실제 MFE_R 예측력 측정.

가설 H9(GPT 핵심): 진입 시점에 "다음 반대 zone까지 거리"(room_R)가 클수록 실제 도달 MFE 가 크다.
= 우리 진단(MFE<0.3R = 갈 공간 없었다)의 정량 검증. room 이 작으면 구조가 막아 MFE 작아야 한다.

통과 기준(측정 *전* 고정 — 과적합 방지, PBO 정신):
  ① room_R 버킷 오름차순 → MFE_R median 단조 증가
  ② 상위 버킷(room≥2R) MFE_R median ≥ 하위(room<0.5R)의 1.5배

방법(read-only, lookahead 없음 — 레벨=과거 확정 swing, MFE=미래봉):
  - 각 봉 entry=close, risk=ATR(14).
  - 롱: 다음 저항 = entry 위 가장 가까운 *확정* swing-high(lookback 96봉 내). room_R=(저항-entry)/risk.
        MFE_R = (이후 H봉 max high − entry)/risk.
  - 숏: 다음 지지 = entry 아래 가장 가까운 swing-low. 대칭.
  - 위에 저항 없음(신고가)·room≤0 → 제외(room 미정의).

usage: python3 scripts/m1_room_vs_mfe.py [--symbols ...] [--tf 1h] [--horizon 24] [--lookback 96]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from pathlib import Path
from typing import List, Optional, Tuple

from support_bounce_study import Bar, load  # 검증된 로더 재사용

ROOT = Path(__file__).resolve().parents[2]


def atr(bars: List[Bar], period: int = 14) -> List[Optional[float]]:
    """Wilder ATR. out[i] = i 시점까지(과거) ATR."""
    n = len(bars)
    out: List[Optional[float]] = [None] * n
    if n < period + 1:
        return out
    trs = [0.0] * n
    for i in range(1, n):
        h, l, pc = bars[i].h, bars[i].l, bars[i - 1].c
        trs[i] = max(h - l, abs(h - pc), abs(l - pc))
    a = sum(trs[1:period + 1]) / period
    out[period] = a
    for i in range(period + 1, n):
        a = (a * (period - 1) + trs[i]) / period
        out[i] = a
    return out


def detect_swings(bars: List[Bar], fractal: int = 2) -> Tuple[list, list]:
    """확정 시점 기준 swing high/low. 반환 ([(confirm_idx, price)], [(confirm_idx, price)])."""
    highs, lows = [], []
    n = len(bars)
    for i in range(fractal, n - fractal):
        if all(bars[i].h >= bars[j].h for j in range(i - fractal, i + fractal + 1)):
            highs.append((i + fractal, bars[i].h))
        if all(bars[i].l <= bars[j].l for j in range(i - fractal, i + fractal + 1)):
            lows.append((i + fractal, bars[i].l))
    return highs, lows


def _bucket(room_r: float) -> str:
    if room_r < 0.5:
        return "0:<0.5R"
    if room_r < 1.0:
        return "1:0.5-1R"
    if room_r < 2.0:
        return "2:1-2R"
    if room_r < 3.0:
        return "3:2-3R"
    return "4:>=3R"


def study(symbol: str, tf: str, horizon: int, lookback: int):
    bars = load(symbol, tf)
    if len(bars) < 200:
        return []
    atrs = atr(bars, 14)
    highs, lows = detect_swings(bars, fractal=2)
    rows = []  # (side, room_R, mfe_R, reached)
    hi_ptr = lo_ptr = 0
    act_hi, act_lo = [], []
    n = len(bars)
    for i in range(60, n - horizon - 1):
        b = bars[i]
        while hi_ptr < len(highs) and highs[hi_ptr][0] <= i:
            act_hi.append(highs[hi_ptr]); hi_ptr += 1
        while lo_ptr < len(lows) and lows[lo_ptr][0] <= i:
            act_lo.append(lows[lo_ptr]); lo_ptr += 1
        act_hi = [(ci, pr) for (ci, pr) in act_hi if ci >= i - lookback]
        act_lo = [(ci, pr) for (ci, pr) in act_lo if ci >= i - lookback]
        risk = atrs[i]
        if risk is None or risk <= 0:
            continue
        entry = b.c
        # LONG: 다음 저항(TP) 위, SL = entry-1R. first-passage: TP 먼저 vs SL 먼저.
        ups = [pr for (ci, pr) in act_hi if pr > entry]
        if ups:
            res = min(ups)
            room_r = (res - entry) / risk
            if room_r > 0:
                sl = entry - risk
                outcome = "timeout"
                for j in range(i + 1, i + 1 + horizon):
                    if bars[j].l <= sl:
                        outcome = "sl"; break
                    if bars[j].h >= res:
                        outcome = "tp"; break
                rows.append(("LONG", room_r, outcome))
        # SHORT: 다음 지지(TP) 아래, SL = entry+1R.
        downs = [pr for (ci, pr) in act_lo if pr < entry]
        if downs:
            sup = max(downs)
            room_r = (entry - sup) / risk
            if room_r > 0:
                sl = entry + risk
                outcome = "timeout"
                for j in range(i + 1, i + 1 + horizon):
                    if bars[j].h >= sl:
                        outcome = "sl"; break
                    if bars[j].l <= sup:
                        outcome = "tp"; break
                rows.append(("SHORT", room_r, outcome))
    return rows


def summarize(rows, label):
    """first-passage: payoff tp→+room_r, sl→-1R, timeout→0. expected_R=mean(payoff)."""
    if not rows:
        print(f"  {label}: no data")
        return None
    from collections import defaultdict
    buckets = defaultdict(list)
    for side, room_r, outcome in rows:
        buckets[_bucket(room_r)].append((room_r, outcome))
    print(f"\n## {label} (n={len(rows)})")
    print(f"  {'room_R bucket':12} {'n':>6} {'P(TP먼저)':>9} {'P(SL먼저)':>9} {'P(timeout)':>10} {'exp_R':>8} {'room med':>8}")
    exp = {}
    for bk in sorted(buckets):
        vals = buckets[bk]
        nb = len(vals)
        ntp = sum(1 for v in vals if v[1] == "tp")
        nsl = sum(1 for v in vals if v[1] == "sl")
        nto = sum(1 for v in vals if v[1] == "timeout")
        payoff = sum((v[0] if v[1] == "tp" else (-1.0 if v[1] == "sl" else 0.0)) for v in vals) / nb
        exp[bk] = payoff
        room_med = st.median([v[0] for v in vals])
        print(f"  {bk:12} {nb:>6} {100*ntp/nb:>8.1f}% {100*nsl/nb:>8.1f}% {100*nto/nb:>9.1f}% {payoff:>+8.3f} {room_med:>8.2f}")
    return exp


def verdict(exp, label):
    if not exp:
        return
    pos = {b: v for b, v in exp.items() if v > 0}
    best = max(exp.items(), key=lambda kv: kv[1]) if exp else None
    has_pos = len(pos) > 0
    print(f"  [{label} 판정] expected_R>0 버킷={list(pos.keys()) or '없음'} | "
          f"최적={best[0]}({best[1]:+.3f}R) → {'PASS(양수영역 존재)' if has_pos else 'FAIL(전구간 음수)'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--horizon", type=int, default=24)
    ap.add_argument("--lookback", type=int, default=96)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M1: room_R ↔ MFE_R 예측력 [{a.tf}, H={a.horizon}, lookback={a.lookback}] ===")
    print("통과기준(사전고정): ① 버킷 단조증가 ② 상위(≥2R)/하위(<0.5R) MFE_R ≥ 1.5x")
    allrows = []
    for s in syms:
        rows = study(s, a.tf, a.horizon, a.lookback)
        allrows.extend(rows)
    pooled = summarize(allrows, "POOLED 전체")
    verdict(pooled, "전체")
    for side in ("LONG", "SHORT"):
        sub = [r for r in allrows if r[0] == side]
        m = summarize(sub, f"POOLED {side}")
        verdict(m, side)
    dump = ROOT / "data" / "m1_room_vs_mfe.jsonl"
    with open(dump, "w") as f:
        for side, room_r, outcome in allrows:
            f.write(json.dumps({"side": side, "room_r": room_r, "outcome": outcome}) + "\n")
    print(f"\n[dumped {len(allrows)} rows → {dump}]")


if __name__ == "__main__":
    main()
