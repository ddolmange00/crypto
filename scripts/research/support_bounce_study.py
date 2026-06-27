"""지지선 터치 → 반등(bounce) vs 붕괴(breakdown) 데이터 연구 (Task: 주인님 2026-06-08).

핵심 질문: 주요 지지선(PDL/PWL)에 가격이 닿았을 때 반등할지 붕괴 급락할지.
지지선은 *선*이 아니라 *박스/존*(band)으로 본다(주인님 지시).

방법(전부 read-only, 캐시 candle 사용, lookahead 없음):
  - 레벨: PDL(전일 저가, strength4) / PWL(전주 저가, strength5) — key_levels.py 정의 일치.
  - 존(box): 레벨 ±``band`` 밴드. 터치 = 1h low 가 존 상단 아래로 진입(직전 봉은 존 위).
  - 라벨(향후 H봉, CLOSE 기준, 미래봉만 라벨에 사용=예측연구 정상):
      BREAKDOWN: close < L*(1-break) 가 BOUNCE 조건보다 먼저 → 존 하단 이탈(붕괴).
      BOUNCE:    close > L*(1+bounce) 가 먼저 → 존 상단 회복(반등).
      TIMEOUT:   H봉 내 미해결.
  - 피처(터치 시점, 과거 데이터만): HTF추세(1h close vs 1d EMA20), 1h RSI14, vol배수,
    접근속도(직전 N봉 낙폭), 레벨종류, 직전 H*2봉 내 동일레벨 터치횟수.

출력: base rate + 추세/레벨/RSI/vol 별 조건부 bounce·breakdown 율 + 낙폭/반등폭 비대칭.

usage: python3 scripts/support_bounce_study.py [--symbols BTCUSDT,ETHUSDT,SOLUSDT]
                  [--band 0.005 --break 0.005 --bounce 0.01 --horizon 24]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "backtest_cache"
DAY_MS = 86_400_000
HOUR_MS = 3_600_000


@dataclass
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float


def load(symbol: str, tf: str) -> List[Bar]:
    p = CACHE / f"{symbol}_{tf}.jsonl"
    out: List[Bar] = []
    with open(p) as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            out.append(Bar(int(d["t"]), float(d["o"]), float(d["h"]), float(d["l"]), float(d["c"]), float(d["v"])))
    out.sort(key=lambda b: b.t)
    return out


def ema(vals: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(vals)
    if len(vals) < period:
        return out
    k = 2 / (period + 1)
    e = sum(vals[:period]) / period
    out[period - 1] = e
    for i in range(period, len(vals)):
        e = vals[i] * k + e * (1 - k)
        out[i] = e
    return out


def rsi(vals: List[float], period: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(vals)
    if len(vals) <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        d = vals[i] - vals[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    ag = gains / period
    al = losses / period
    out[period] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(period + 1, len(vals)):
        d = vals[i] - vals[i - 1]
        ag = (ag * (period - 1) + max(d, 0.0)) / period
        al = (al * (period - 1) + max(-d, 0.0)) / period
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


@dataclass
class Event:
    symbol: str
    level_type: str       # pdl | pwl
    level: float
    ts: int
    outcome: str          # bounce | breakdown | timeout
    fwd_drop_pct: float   # min close over horizon vs level (음수=하락)
    fwd_rise_pct: float   # max close over horizon vs level
    downtrend: bool       # 1h close < 1d EMA20
    rsi: Optional[float]
    vol_ratio: float      # touch bar vol / prev 20 avg
    approach_pct: float   # 직전 6봉 낙폭 (음수=급락 접근)
    retouch: int          # 직전 2H봉 내 동일레벨 터치 횟수


def study_symbol(symbol: str, band: float, brk: float, bounce: float, horizon: int) -> List[Event]:
    h1 = load(symbol, "1h")
    d1 = load(symbol, "1d")
    if len(h1) < 100 or len(d1) < 10:
        return []
    # day low keyed by day-floor ts
    day_low = {}
    for b in d1:
        day_low[b.t // DAY_MS * DAY_MS] = b.l
    days_sorted = sorted(day_low)

    closes = [b.c for b in h1]
    ema1d_close = [b.c for b in d1]
    d1_ema = ema(ema1d_close, 20)
    d1_ema_by_day = {}
    for idx, b in enumerate(d1):
        d1_ema_by_day[b.t // DAY_MS * DAY_MS] = d1_ema[idx]
    rsis = rsi(closes, 14)
    # rolling vol avg (prev 20)
    events: List[Event] = []
    last_touch_ts = {"pdl": 0, "pwl": 0}

    import bisect
    for i in range(30, len(h1) - horizon - 1):
        b = h1[i]
        day = b.t // DAY_MS * DAY_MS
        # prior completed day low (PDL) and prior-week low (PWL)
        di = bisect.bisect_left(days_sorted, day)
        if di < 8:
            continue
        pdl = day_low[days_sorted[di - 1]]
        pwl = min(day_low[d] for d in days_sorted[di - 7:di])  # rolling prior 7 completed days
        d1ema = d1_ema_by_day.get(days_sorted[di - 1])
        # Codex dedup: PDL≈PWL(밴드 내)면 동일레벨 → 강한 PWL 만(이중카운트 제거).
        levels = []
        if pwl > 0:
            levels.append(("pwl", pwl))
        if pdl > 0 and (pwl <= 0 or abs(pdl - pwl) / pdl > band):
            levels.append(("pdl", pdl))
        for ltype, L in levels:
            if L <= 0:
                continue
            zone_top = L * (1 + band)
            # touch: this bar low enters zone from above (prev close above zone_top)
            if not (b.l <= zone_top and h1[i - 1].c > zone_top):
                continue
            # avoid double-counting same level repeatedly: require 6h gap since last touch of this type
            if b.t - last_touch_ts[ltype] < 6 * HOUR_MS:
                continue
            last_touch_ts[ltype] = b.t
            # outcome — Codex 교정: 터치봉이 *그 자리에서* break 라인 아래로 마감하면 즉시 breakdown
            # (이걸 제외하면 빠른 붕괴를 샘플에서 누락해 bounce율 과대평가됨).
            if b.c < L * (1 - brk):
                outcome = "breakdown"
                min_close = b.c
                max_close = b.c
            else:
                outcome = "timeout"
                fwd_lows = []
                fwd_highs = []
                for j in range(i + 1, i + 1 + horizon):
                    cj = h1[j].c
                    fwd_lows.append(cj)
                    fwd_highs.append(cj)
                    if cj < L * (1 - brk):
                        outcome = "breakdown"
                        break
                    if cj > L * (1 + bounce):
                        outcome = "bounce"
                        break
                min_close = min(fwd_lows) if fwd_lows else b.c
                max_close = max(fwd_highs) if fwd_highs else b.c
            # features
            approach = (b.c - h1[i - 6].c) / h1[i - 6].c if h1[i - 6].c else 0.0
            vol_prev = [h1[k].v for k in range(i - 20, i)]
            vol_avg = sum(vol_prev) / len(vol_prev) if vol_prev else 0.0
            vol_ratio = (b.v / vol_avg) if vol_avg else 1.0
            # retouch count (prior 2H bars)
            retouch = 0
            for k in range(max(0, i - 2 * horizon), i):
                if abs(h1[k].l - L) / L <= band:
                    retouch += 1
            events.append(Event(
                symbol=symbol, level_type=ltype, level=L, ts=b.t, outcome=outcome,
                fwd_drop_pct=100 * (min_close - L) / L,
                fwd_rise_pct=100 * (max_close - L) / L,
                downtrend=(d1ema is not None and b.c < d1ema),
                rsi=rsis[i], vol_ratio=vol_ratio, approach_pct=100 * approach, retouch=retouch,
            ))
    return events


def _detect_swing_lows(bars: List[Bar], fractal: int = 2):
    """5-bar fractal swing low: low[i] < 양옆 fractal 봉들. (i+fractal 시점에 *확정* → 그
    이후 봉의 터치 판정에만 레벨로 사용 = lookahead 없음). 반환 [(confirm_index, price)]."""
    out = []
    n = len(bars)
    for i in range(fractal, n - fractal):
        lo = bars[i].l
        if lo <= 0:
            continue
        if all(bars[i].l <= bars[j].l for j in range(i - fractal, i + fractal + 1)):
            out.append((i + fractal, lo))  # confirm_index = 우측 fractal 완성 시점
    return out


def study_symbol_scalp(symbol: str, entry_tf: str, band: float, brk: float,
                       bounce: float, horizon: int, lookback: int) -> List[Event]:
    """단타 관점: entry_tf(5m/15m) fractal swing low 를 지지선으로. lookback 봉 내 최근 swing
    low 중 현재가 바로 아래 것을 active support 로 보고 터치 이벤트 + 반등/붕괴 라벨.
    trend = entry_tf EMA50 기준(within-TF)."""
    bars = load(symbol, entry_tf)
    if len(bars) < 200:
        return []
    closes = [b.c for b in bars]
    ema50 = ema(closes, 50)
    rsis = rsi(closes, 14)
    swings = _detect_swing_lows(bars, fractal=2)
    # confirm_index -> price, sorted; for each bar use swings confirmed before it within lookback
    events: List[Event] = []
    last_touch_price = 0.0
    last_touch_idx = -999
    sw_ptr = 0
    active = []  # (confirm_idx, price)
    for i in range(60, len(bars) - horizon - 1):
        b = bars[i]
        # add newly-confirmed swings up to i
        while sw_ptr < len(swings) and swings[sw_ptr][0] <= i:
            active.append(swings[sw_ptr])
            sw_ptr += 1
        # prune to lookback window
        active = [(ci, pr) for (ci, pr) in active if ci >= i - lookback]
        # nearest swing low below current price (support being approached from above)
        cands = [pr for (ci, pr) in active if pr < b.c]
        if not cands:
            continue
        L = max(cands)  # nearest support below
        zone_top = L * (1 + band)
        if not (b.l <= zone_top and bars[i - 1].c > zone_top):
            continue
        # dedup: same level within band + 8-bar gap
        if abs(L - last_touch_price) / L <= band and (i - last_touch_idx) < 8:
            continue
        last_touch_price = L
        last_touch_idx = i
        if b.c < L * (1 - brk):
            outcome = "breakdown"
            min_close = b.c
            max_close = b.c
        else:
            outcome = "timeout"
            fl = []
            fh = []
            for j in range(i + 1, i + 1 + horizon):
                cj = bars[j].c
                fl.append(cj)
                fh.append(cj)
                if cj < L * (1 - brk):
                    outcome = "breakdown"
                    break
                if cj > L * (1 + bounce):
                    outcome = "bounce"
                    break
            min_close = min(fl) if fl else b.c
            max_close = max(fh) if fh else b.c
        approach = (b.c - bars[i - 6].c) / bars[i - 6].c if bars[i - 6].c else 0.0
        vol_prev = [bars[k].v for k in range(i - 20, i)]
        vol_avg = sum(vol_prev) / len(vol_prev) if vol_prev else 0.0
        vol_ratio = (b.v / vol_avg) if vol_avg else 1.0
        e50 = ema50[i]
        events.append(Event(
            symbol=symbol, level_type=f"swinglow_{entry_tf}", level=L, ts=b.t, outcome=outcome,
            fwd_drop_pct=100 * (min_close - L) / L, fwd_rise_pct=100 * (max_close - L) / L,
            downtrend=(e50 is not None and b.c < e50), rsi=rsis[i],
            vol_ratio=vol_ratio, approach_pct=100 * approach, retouch=0,
        ))
    return events


def pct(n, d):
    return f"{100*n/d:.1f}%" if d else "n/a"


def summarize(events: List[Event], label: str) -> None:
    n = len(events)
    if not n:
        print(f"  {label}: no events")
        return
    bo = [e for e in events if e.outcome == "bounce"]
    bd = [e for e in events if e.outcome == "breakdown"]
    to = [e for e in events if e.outcome == "timeout"]
    resolved = len(bo) + len(bd)
    avg_drop = st.mean([e.fwd_drop_pct for e in bd]) if bd else 0.0
    avg_rise = st.mean([e.fwd_rise_pct for e in bo]) if bo else 0.0
    print(f"  {label}: n={n} | bounce {pct(len(bo),n)} | breakdown {pct(len(bd),n)} | timeout {pct(len(to),n)}"
          f" | resolved bounce-share {pct(len(bo),resolved)}"
          f" | avg breakdown drop {avg_drop:.2f}% | avg bounce rise {avg_rise:.2f}%")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--mode", choices=["swing", "scalp"], default="swing",
                    help="swing=1h entry + PDL/PWL levels; scalp=entry-tf fractal swing-low levels")
    ap.add_argument("--entry-tf", dest="entry_tf", default="15m", help="scalp 모드 진입 캔들 TF")
    ap.add_argument("--lookback", type=int, default=96, help="scalp swing-low 유효 lookback(봉)")
    ap.add_argument("--band", type=float, default=0.005)
    ap.add_argument("--break", dest="brk", type=float, default=0.005)
    ap.add_argument("--bounce", type=float, default=0.01)
    ap.add_argument("--horizon", type=int, default=24)
    ap.add_argument("--fee", type=float, default=0.0008, help="왕복 수수료(taker 0.04%×2)")
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    mlabel = a.mode if a.mode == "swing" else f"scalp/{a.entry_tf}(lookback={a.lookback})"
    print(f"=== Support bounce/breakdown study [{mlabel}] (band={a.band} break={a.brk} bounce={a.bounce} H={a.horizon}봉) ===")
    allev: List[Event] = []
    for s in syms:
        if a.mode == "swing":
            ev = study_symbol(s, a.band, a.brk, a.bounce, a.horizon)
        else:
            ev = study_symbol_scalp(s, a.entry_tf, a.band, a.brk, a.bounce, a.horizon, a.lookback)
        allev.extend(ev)
        print(f"\n## {s} ({len(ev)} events)")
        summarize(ev, "ALL")
        summarize([e for e in ev if e.level_type == "pdl"], "PDL only")
        summarize([e for e in ev if e.level_type == "pwl"], "PWL only")
        summarize([e for e in ev if e.downtrend], "DOWNTREND (1h<1d EMA20)")
        summarize([e for e in ev if not e.downtrend], "UPTREND (1h>=1d EMA20)")
        summarize([e for e in ev if e.rsi is not None and e.rsi < 30], "RSI<30 (oversold)")
        summarize([e for e in ev if e.rsi is not None and e.rsi >= 45], "RSI>=45")
        summarize([e for e in ev if e.vol_ratio >= 2.0], "vol>=2x (panic)")
        summarize([e for e in ev if e.approach_pct <= -3.0], "sharp approach (<=-3% in 6h)")

    print(f"\n=== POOLED ({len(allev)} events) ===")
    summarize(allev, "ALL")
    summarize([e for e in allev if e.downtrend], "DOWNTREND")
    summarize([e for e in allev if not e.downtrend], "UPTREND")
    # downtrend × oversold (the hard 주인님 case: 하락추세인데 지지선 반등?)
    summarize([e for e in allev if e.downtrend and e.rsi is not None and e.rsi < 35],
              "DOWNTREND & RSI<35")
    summarize([e for e in allev if e.downtrend and e.vol_ratio >= 2.0],
              "DOWNTREND & vol>=2x")

    # ── 다변량: 피처조합 cell 별 breakdown 율 랭킹 (예측력 탐색) ──────────────
    def rsi_bucket(e):
        if e.rsi is None:
            return "rsi?"
        return "rsi<30" if e.rsi < 30 else ("rsi30-45" if e.rsi < 45 else "rsi>=45")
    def vol_bucket(e):
        return "vol>=2x" if e.vol_ratio >= 2.0 else ("vol1.3-2x" if e.vol_ratio >= 1.3 else "vol<1.3x")
    def appr_bucket(e):
        return "sharp<=-3%" if e.approach_pct <= -3.0 else "gradual"
    cells = {}
    for e in allev:
        key = (rsi_bucket(e), vol_bucket(e), appr_bucket(e))
        cells.setdefault(key, []).append(e)
    rows = []
    for key, evs in cells.items():
        n = len(evs)
        if n < 40:
            continue
        bd = sum(1 for e in evs if e.outcome == "breakdown")
        bo = sum(1 for e in evs if e.outcome == "bounce")
        rows.append((100 * bd / n, 100 * bo / n, n, key))
    print("\n--- 피처조합 cell (n>=40) — breakdown 율 내림차순 (높을수록 숏/롱회피 유리) ---")
    for bdr, bor, n, key in sorted(rows, reverse=True):
        print(f"  breakdown {bdr:4.1f}% | bounce {bor:4.1f}% | n={n:4d} | {' & '.join(key)}")

    # ── 반등 LONG EV (지지선 롱 진입: SL=break 아래, TP=bounce 위, fee 차감) ────────
    def long_ev(events, label):
        res = [e for e in events if e.outcome in ("bounce", "breakdown")]
        if not res:
            print(f"  [LONG-EV] {label}: no resolved")
            return
        nn = len(res)
        pb = sum(1 for e in res if e.outcome == "bounce") / nn
        gross = pb * a.bounce - (1 - pb) * a.brk      # fraction
        net = gross - a.fee
        rr = a.bounce / a.brk if a.brk else 0.0
        print(f"  [LONG-EV] {label}: n={nn} P(bounce)={pb*100:4.1f}% RR={rr:.2f} "
              f"gross={gross*100:+.3f}% net(fee {a.fee*100:.2f}%)={net*100:+.3f}%/trade")
    print(f"\n--- 지지선 반등 LONG EV (SL=-{a.brk*100:.1f}% TP=+{a.bounce*100:.1f}% fee={a.fee*100:.2f}%) ---")
    long_ev(allev, "ALL")
    long_ev([e for e in allev if e.downtrend], "DOWNTREND (주인님 핵심: 하락장 반등롱)")
    long_ev([e for e in allev if not e.downtrend], "UPTREND")
    long_ev([e for e in allev if e.rsi is not None and e.rsi >= 45 and e.approach_pct > -3.0
             and e.vol_ratio < 1.3], "BEST cell (RSI>=45 & gradual & vol<1.3x)")
    long_ev([e for e in allev if e.downtrend and e.rsi is not None and e.rsi >= 45
             and e.approach_pct > -3.0], "DOWNTREND & RSI>=45 & gradual")

    # 이벤트 덤프 (후속 다관점 분석용) — 모드별 분리(clobber 방지)
    _mtag = "swing" if a.mode == "swing" else f"scalp_{a.entry_tf}"
    dump = ROOT / "data" / f"support_bounce_events_{_mtag}.jsonl"
    with open(dump, "w") as f:
        for e in allev:
            f.write(json.dumps(e.__dict__) + "\n")
    print(f"\n[dumped {len(allev)} events → {dump}]")


if __name__ == "__main__":
    main()
