"""저항선 터치 → 거부(reject, 숏이익) vs 돌파(breakout, 숏손실) 연구 (왕복 전략 숏 절반 검증).

support_bounce_study.py 의 **대칭 미러**. 지지선 롱이 +EV 확정됐으니, 왕복 전략엔 저항선 숏도
+EV 여야 한다. 메모리[숏 edge 미검증]상 이게 핵심 미검증 질문.

미러링(부호 전부 반전, lookahead 없음 — 피처=과거, 라벨=미래봉만):
  - 레벨: PDH(전일 고가) / PWH(전주=rolling 7일 고가). key_levels.py resistance 정의 일치.
  - 존: 레벨 ±band. 터치 = 1h high 가 존 하단 위로 진입(직전 봉 close 는 존 아래).
  - 라벨(향후 H봉, CLOSE 기준):
      BREAKOUT(숏손실): close > R*(1+brk) 먼저 → 존 상단 돌파.
      REJECT(숏이익):   close < R*(1-bounce) 먼저 → 존 하단 거부.
      TIMEOUT: 미해결.
  - 피처: HTF추세(1h close vs 1d EMA20), 1h RSI14, vol배수, 접근속도(직전6봉 *상승*폭),
    retouch. (지지선 버전과 동일 피처, 방향만 반전.)
  - SHORT EV: P(reject)·bounce − (1−P)·brk − fee.

usage: python3 scripts/resistance_reject_study.py [--symbols ...] [--band .005 --break .005 --bounce .01 --horizon 24]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from pathlib import Path
from typing import List, Optional

# 검증된 헬퍼 재사용(중복 구현 회피, 0-C)
from support_bounce_study import Bar, load, ema, rsi, Event, pct  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DAY_MS = 86_400_000
HOUR_MS = 3_600_000


def study_symbol_resistance(symbol: str, band: float, brk: float, bounce: float, horizon: int) -> List[Event]:
    h1 = load(symbol, "1h")
    d1 = load(symbol, "1d")
    if len(h1) < 100 or len(d1) < 10:
        return []
    day_high = {}
    for b in d1:
        day_high[b.t // DAY_MS * DAY_MS] = b.h
    days_sorted = sorted(day_high)

    closes = [b.c for b in h1]
    d1_ema = ema([b.c for b in d1], 20)
    d1_ema_by_day = {}
    for idx, b in enumerate(d1):
        d1_ema_by_day[b.t // DAY_MS * DAY_MS] = d1_ema[idx]
    rsis = rsi(closes, 14)
    events: List[Event] = []
    last_touch_ts = {"pdh": 0, "pwh": 0}

    import bisect
    for i in range(30, len(h1) - horizon - 1):
        b = h1[i]
        day = b.t // DAY_MS * DAY_MS
        di = bisect.bisect_left(days_sorted, day)
        if di < 8:
            continue
        pdh = day_high[days_sorted[di - 1]]
        pwh = max(day_high[d] for d in days_sorted[di - 7:di])  # rolling prior 7일 고가
        d1ema = d1_ema_by_day.get(days_sorted[di - 1])
        # dedup: PDH≈PWH(밴드 내)면 강한 PWH 만
        levels = []
        if pwh > 0:
            levels.append(("pwh", pwh))
        if pdh > 0 and (pwh <= 0 or abs(pdh - pwh) / pdh > band):
            levels.append(("pdh", pdh))
        for ltype, R in levels:
            if R <= 0:
                continue
            zone_bot = R * (1 - band)
            # touch: 이 봉 high 가 존 하단 위로 진입(직전 봉 close 는 존 아래)
            if not (b.h >= zone_bot and h1[i - 1].c < zone_bot):
                continue
            if b.t - last_touch_ts[ltype] < 6 * HOUR_MS:
                continue
            last_touch_ts[ltype] = b.t
            # 터치봉이 그 자리서 즉시 돌파 마감 → breakout(빠른 돌파 누락 방지)
            if b.c > R * (1 + brk):
                outcome = "breakout"
                min_close = b.c
                max_close = b.c
            else:
                outcome = "timeout"
                fl, fh = [], []
                for j in range(i + 1, i + 1 + horizon):
                    cj = h1[j].c
                    fl.append(cj)
                    fh.append(cj)
                    if cj > R * (1 + brk):
                        outcome = "breakout"
                        break
                    if cj < R * (1 - bounce):
                        outcome = "reject"
                        break
                min_close = min(fl) if fl else b.c
                max_close = max(fh) if fh else b.c
            approach = (b.c - h1[i - 6].c) / h1[i - 6].c if h1[i - 6].c else 0.0
            vol_prev = [h1[k].v for k in range(i - 20, i)]
            vol_avg = sum(vol_prev) / len(vol_prev) if vol_prev else 0.0
            vol_ratio = (b.v / vol_avg) if vol_avg else 1.0
            retouch = 0
            for k in range(max(0, i - 2 * horizon), i):
                if abs(h1[k].h - R) / R <= band:
                    retouch += 1
            # Event 재사용: outcome 은 reject/breakout/timeout, fwd_rise=숏에 불리(상승), downtrend 그대로.
            events.append(Event(
                symbol=symbol, level_type=ltype, level=R, ts=b.t, outcome=outcome,
                fwd_drop_pct=100 * (min_close - R) / R,   # 숏 이익 방향(하락)
                fwd_rise_pct=100 * (max_close - R) / R,   # 숏 손실 방향(상승)
                downtrend=(d1ema is not None and b.c < d1ema),
                rsi=rsis[i], vol_ratio=vol_ratio, approach_pct=100 * approach, retouch=retouch,
            ))
    return events


def summarize(events: List[Event], label: str) -> None:
    n = len(events)
    if not n:
        print(f"  {label}: no events")
        return
    rj = [e for e in events if e.outcome == "reject"]
    bo = [e for e in events if e.outcome == "breakout"]
    to = [e for e in events if e.outcome == "timeout"]
    resolved = len(rj) + len(bo)
    print(f"  {label}: n={n} | reject(숏이익) {pct(len(rj),n)} | breakout(숏손실) {pct(len(bo),n)}"
          f" | timeout {pct(len(to),n)} | resolved reject-share {pct(len(rj),resolved)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--band", type=float, default=0.005)
    ap.add_argument("--break", dest="brk", type=float, default=0.005)
    ap.add_argument("--bounce", type=float, default=0.01)
    ap.add_argument("--horizon", type=int, default=24)
    ap.add_argument("--fee", type=float, default=0.0008)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== Resistance reject/breakout study [swing 1h PDH/PWH] "
          f"(band={a.band} break={a.brk} bounce={a.bounce} H={a.horizon}봉) ===")
    allev: List[Event] = []
    for s in syms:
        ev = study_symbol_resistance(s, a.band, a.brk, a.bounce, a.horizon)
        allev.extend(ev)
        print(f"\n## {s} ({len(ev)} events)")
        summarize(ev, "ALL")
        summarize([e for e in ev if e.downtrend], "DOWNTREND (1h<1d EMA20, 숏우호)")
        summarize([e for e in ev if not e.downtrend], "UPTREND (1h>=1d EMA20, 돌파위험)")
        summarize([e for e in ev if e.rsi is not None and e.rsi >= 70], "RSI>=70 (overbought)")
        summarize([e for e in ev if e.vol_ratio >= 2.0], "vol>=2x")
        summarize([e for e in ev if e.approach_pct >= 3.0], "sharp approach (>=+3% in 6h)")

    print(f"\n=== POOLED ({len(allev)} events) ===")
    summarize(allev, "ALL")
    summarize([e for e in allev if e.downtrend], "DOWNTREND")
    summarize([e for e in allev if not e.downtrend], "UPTREND")

    def rsi_bucket(e):
        if e.rsi is None:
            return "rsi?"
        return "rsi>=70" if e.rsi >= 70 else ("rsi55-70" if e.rsi >= 55 else "rsi<55")

    def vol_bucket(e):
        return "vol>=2x" if e.vol_ratio >= 2.0 else ("vol1.3-2x" if e.vol_ratio >= 1.3 else "vol<1.3x")

    def appr_bucket(e):
        return "sharp>=+3%" if e.approach_pct >= 3.0 else "gradual"

    cells = {}
    for e in allev:
        key = (rsi_bucket(e), vol_bucket(e), appr_bucket(e))
        cells.setdefault(key, []).append(e)
    rows = []
    for key, evs in cells.items():
        n = len(evs)
        if n < 40:
            continue
        bo = sum(1 for e in evs if e.outcome == "breakout")
        rj = sum(1 for e in evs if e.outcome == "reject")
        rows.append((100 * rj / n, 100 * bo / n, n, key))
    print("\n--- 피처조합 cell (n>=40) — reject(숏이익) 율 내림차순 ---")
    for rjr, bor, n, key in sorted(rows, reverse=True):
        print(f"  reject {rjr:4.1f}% | breakout {bor:4.1f}% | n={n:4d} | {' & '.join(key)}")

    def short_ev(events, label):
        res = [e for e in events if e.outcome in ("reject", "breakout")]
        if not res:
            print(f"  [SHORT-EV] {label}: no resolved")
            return
        nn = len(res)
        pr = sum(1 for e in res if e.outcome == "reject") / nn
        gross = pr * a.bounce - (1 - pr) * a.brk
        net = gross - a.fee
        rr = a.bounce / a.brk if a.brk else 0.0
        print(f"  [SHORT-EV] {label}: n={nn} P(reject)={pr*100:4.1f}% RR={rr:.2f} "
              f"gross={gross*100:+.3f}% net(fee {a.fee*100:.2f}%)={net*100:+.3f}%/trade")
    print(f"\n--- 저항선 거부 SHORT EV (SL=+{a.brk*100:.1f}% TP=-{a.bounce*100:.1f}% fee={a.fee*100:.2f}%) ---")
    short_ev(allev, "ALL")
    short_ev([e for e in allev if e.downtrend], "DOWNTREND (숏우호)")
    short_ev([e for e in allev if not e.downtrend], "UPTREND (역추세 숏=위험)")
    short_ev([e for e in allev if e.rsi is not None and e.rsi <= 55 and e.approach_pct < 3.0
              and e.vol_ratio < 1.3], "BEST cell (RSI<=55 & gradual & vol<1.3x)")
    short_ev([e for e in allev if e.downtrend and e.rsi is not None and e.rsi <= 55
              and e.approach_pct < 3.0], "DOWNTREND & RSI<=55 & gradual")

    dump = ROOT / "data" / "resistance_reject_events_swing.jsonl"
    with open(dump, "w") as f:
        for e in allev:
            f.write(json.dumps(e.__dict__) + "\n")
    print(f"\n[dumped {len(allev)} events → {dump}]")


if __name__ == "__main__":
    main()
