"""trail-defer 통제 backtest (2026-06-09 /goal) — enforce 증거를 cohort 대기 없이 생산.

질문: pre_tp_profit_trail 이 추세 살아있는 Day15m swing 포지션을 트레일 SL 로 조기 절단할 때,
그 tighten 을 '보류'(추세 죽을 때까지 stop 유지)하면 capture 가 늘어나는가? = enforce 가치 검증.

설계(이중정책 통제 — Codex S1 2건 수정판):
- 진입: Day15m 근사(1h EMA20>50 정렬 + 15m bar[-2] EMA20 ±1% 풀백 + 트리거바 breakout).
  SL=풀백 swing∓0.5ATR. risk=|entry−SL|, TP=2R. (⚠️ analyze_snapshot block·vol-mult 미모델 = 격리실험.)
- 두 정책을 같은 진입에 독립 전진:
  * CUT(현행)  = fav_r≥1R 면 항상 트레일 ratchet(SL=mark∓ATR×3).
  * DEFER(보류) = fav_r≥1R 이라도 **실제 evaluate_trail_defer().would_defer=True(추세alive)면 그 tighten skip**
    (기존 stop 유지 = enforce 실거동). 추세 죽으면 정상 ratchet 재개.
  둘 다 청산 = SL/트레일 히트 / TP(2R) / 시간만료. **same-bar 수정**: hit 는 *봉 진입시점 SL*(이전봉까지
  ratchet)로 판정, 이번봉 ratchet 은 다음봉부터 유효(close 로 ratchet 후 같은봉 low 가 친 것으로 처리 X).
  same-bar TP/SL 는 SL-first(보수) — 양 정책 동일 규칙(편향 중립).
- 비교: 두 정책이 갈린(DEFER 가 ≥1 tighten skip) 진입에서 DEFER R > CUT R 이면 보류가 옳음.

⚠️ 통제실험(진입 selectivity·TP1 partial·fee 미모델). lookahead 없음(진입 close, 전진 i+1, 1h 완료봉).
실제 evaluate_trail_defer 재사용 = 판별 정합. read-only. 실거래 0.

usage: python3 scripts/trail_defer_backtest.py [--symbols BTCUSDT,ETHUSDT,SOLUSDT]
"""
from __future__ import annotations

import argparse
import statistics as st
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scalp_selectivity_study import Bar, load, ema_series, atr_series
from engine.manage.manage.pre_tp_trail_defer import evaluate_trail_defer

PULLBACK_TOL = 0.010
RR_TP1 = 2.0
ATR_SL_BUFFER = 0.5
TRAIL_TRIGGER_R = 1.0
TRAIL_ATR_MULT = 3.0
EMA_FAST_1H, EMA_SLOW_1H, EMA_FAST_15M = 20, 50, 20
MAX_HOLD_BARS = 200


@dataclass
class EntryResult:
    side: str
    cut_r: float
    defer_r: float
    n_skips: int          # DEFER 가 trend-alive 로 tighten 한 횟수 skip (>0 = 정책 분기)


def _precompute_trend15(b15: List[Bar], b1h: List[Bar]) -> List[Optional[int]]:
    """각 15m 봉 i 에서 완료된 마지막 1h 봉 추세(+1/−1/0/None). 1회 O(n+m). 1h 종료=t+1h(no lookahead)."""
    import bisect
    h1_closes = [b.c for b in b1h]
    h1_e20 = ema_series(h1_closes, EMA_FAST_1H)
    h1_e50 = ema_series(h1_closes, EMA_SLOW_1H)
    close_ms = [b.t + 3600_000 for b in b1h]
    out: List[Optional[int]] = [None] * len(b15)
    for i, b in enumerate(b15):
        j = bisect.bisect_right(close_ms, b.t) - 1
        if j < 0 or h1_e20[j] is None or h1_e50[j] is None:
            continue
        out[i] = 1 if h1_e20[j] > h1_e50[j] else (-1 if h1_e20[j] < h1_e50[j] else 0)
    return out


def _run_policy(b15, atr, trend15, i, entry, init_sl, risk, tp1, is_long, defer_mode,
                trail_atr_mult: float = TRAIL_ATR_MULT):
    """단일 진입 전진. defer_mode=True 면 trend-alive tighten skip. trail_atr_mult=트레일 거리(ATR배).
    trail_atr_mult<=0 면 pre-TP1 트레일 OFF(initial SL 만, TP 까지). 반환 (exit_r, n_skips).

    same-bar 수정: hit 는 봉 진입시점 trail_sl(이전봉까지 ratchet)로 판정 → 이번봉 ratchet 은 trail_sl
    갱신만(다음봉 적용). same-bar SL/트레일 vs TP 는 SL-first(보수, 양 정책 동일)."""
    n = len(b15)
    trail_sl = init_sl
    n_skips = 0
    peak_r = 0.0
    for j in range(i + 1, min(i + 1 + MAX_HOLD_BARS, n)):
        bj = b15[j]
        sl_in = trail_sl  # 봉 진입시점 SL (pre-this-bar ratchet)
        # SL-first(보수): SL/트레일 히트 먼저
        if (is_long and bj.l <= sl_in) or ((not is_long) and bj.h >= sl_in):
            return ((sl_in - entry) / risk if is_long else (entry - sl_in) / risk), n_skips
        # TP
        if (is_long and bj.h >= tp1) or ((not is_long) and bj.l <= tp1):
            return RR_TP1, n_skips
        mark = bj.c
        aj = atr[j] if (atr[j] and atr[j] > 0) else atr[i]
        fav_r = (mark - entry) / risk if is_long else (entry - mark) / risk
        peak_r = max(peak_r, fav_r)
        # ratchet 결정 (다음봉부터 적용). trail_atr_mult<=0 = 트레일 OFF.
        if trail_atr_mult > 0 and fav_r >= TRAIL_TRIGGER_R:
            skip = False
            if defer_mode:
                trend_now = trend15[j]
                aligned = (trend_now == 1) if is_long else (trend_now == -1)
                if evaluate_trail_defer(trend_aligned=aligned, favorable_r=fav_r,
                                        max_favorable_r=peak_r).would_defer:
                    skip = True
            if skip:
                n_skips += 1
            else:
                cand = mark - trail_atr_mult * aj if is_long else mark + trail_atr_mult * aj
                trail_sl = max(trail_sl, cand) if is_long else min(trail_sl, cand)
    last = min(i + 1 + MAX_HOLD_BARS, n) - 1
    m = b15[last].c
    return ((m - entry) / risk if is_long else (entry - m) / risk), n_skips


def _collect_entries(b15: List[Bar], b1h: List[Bar]):
    """Day15m 근사 진입 수집(config 무관). 반환 (atr, trend15, entries=[(i,entry,sl,risk,tp1,is_long)])."""
    n = len(b15)
    closes = [b.c for b in b15]
    e20 = ema_series(closes, EMA_FAST_15M)
    atr = atr_series(b15, 14)
    trend15 = _precompute_trend15(b15, b1h)
    entries = []
    i = 55
    while i < n - 1:
        a = atr[i]
        if a is None or a <= 0 or e20[i] is None or e20[i - 1] is None or e20[i - 1] <= 0:
            i += 1
            continue
        trend = trend15[i]
        if trend not in (1, -1):
            i += 1
            continue
        is_long = trend == 1
        prev = b15[i - 1]
        if abs(prev.c - e20[i - 1]) / e20[i - 1] > PULLBACK_TOL:
            i += 1
            continue
        if is_long:
            if not (b15[i].c > prev.h and b15[i].c > e20[i]):
                i += 1
                continue
            sl = min(prev.l, b15[i].l) - ATR_SL_BUFFER * a
        else:
            if not (b15[i].c < prev.l and b15[i].c < e20[i]):
                i += 1
                continue
            sl = max(prev.h, b15[i].h) + ATR_SL_BUFFER * a
        entry = b15[i].c
        risk = abs(entry - sl)
        if risk <= 0:
            i += 1
            continue
        tp1 = entry + RR_TP1 * risk if is_long else entry - RR_TP1 * risk
        entries.append((i, entry, sl, risk, tp1, is_long))
        i += 4
    return atr, trend15, entries


def simulate(b15: List[Bar], b1h: List[Bar]) -> List[EntryResult]:
    atr, trend15, entries = _collect_entries(b15, b1h)
    out: List[EntryResult] = []
    for (i, entry, sl, risk, tp1, is_long) in entries:
        cut_r, _ = _run_policy(b15, atr, trend15, i, entry, sl, risk, tp1, is_long, False)
        defer_r, n_skips = _run_policy(b15, atr, trend15, i, entry, sl, risk, tp1, is_long, True)
        out.append(EntryResult(("long" if is_long else "short"), cut_r, defer_r, n_skips))
    return out


def _load_all(syms):
    data = {}
    for s in syms:
        b15 = load(s, "15m")
        b1h = load(s, "1h")
        if len(b15) >= 500 and len(b1h) >= 100:
            data[s] = (b15, b1h)
    return data


def _sweep(data) -> None:
    """proof_r × giveback_cap 전수 스윕 — 어떤 defer 설정이라도 유의미(>0.05R) 엣지를 내는지.
    하나도 없으면 trend-alive defer family 전체 enforce 불가 확정(추측 없이 enforce 가부 종결)."""
    import os
    print("=== trail-defer 파라미터 SWEEP — enforce 가부 전수 검증 ===")
    print("  분기진입(DEFER tighten skip≥1) Δ(DEFER−CUT). |Δ|>0.05R = 노이즈 초과(enforce 후보).\n")
    print("  proof_r | giveback | n_div  |   CUT   |  DEFER  |    Δ     | 판정")
    configs = [(p, g) for p in (0.3, 0.5, 0.8, 1.0) for g in (0.3, 0.5, 1.0)]
    best = None
    for p, g in configs:
        os.environ["CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R"] = str(p)
        os.environ["CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R"] = str(g)
        allres: List[EntryResult] = []
        for b15, b1h in data.values():
            allres += simulate(b15, b1h)
        div = [r for r in allres if r.n_skips > 0]
        if not div:
            print(f"  {p:6.1f} | {g:7.1f} | (분기 0)")
            continue
        cut = st.mean(r.cut_r for r in div)
        dfr = st.mean(r.defer_r for r in div)
        delta = dfr - cut
        tag = "★enforce 후보" if delta > 0.05 else ("－컷 유의" if delta < -0.05 else "노이즈")
        print(f"  {p:6.1f} | {g:7.1f} | {len(div):6d} | {cut:+.3f}R | {dfr:+.3f}R | {delta:+.4f}R | {tag}")
        if best is None or delta > best[2]:
            best = (p, g, delta, len(div))
    os.environ.pop("CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R", None)
    os.environ.pop("CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R", None)
    print()
    if best and best[2] > 0.05:
        print(f"  ▶ 최선 config proof={best[0]} giveback={best[1]} Δ={best[2]:+.4f}R (n={best[3]}) "
              f"= enforce 후보 → 심볼별 robust 검증 필요.")
    else:
        bd = f"{best[2]:+.4f}R" if best else "n/a"
        print(f"  ▶ 전 config 최선 Δ={bd} ≤ 0.05R 노이즈 → **trend-alive defer family 전체 enforce 불가 확정.**")


def _trail_sweep(data) -> None:
    """트레일 거리(ATR mult) 스윕 — 전 진입 net R. ×3=현행 live(swing). 다른 거리가 조기절단 줄여
    유의미(>0.05R) 개선하면 = enforce-able fix(CRYPTO_PRE_TP_TRAIL_ATR_MULT_SWING)."""
    print("=== 트레일 거리(ATR mult) 스윕 — Day15m swing 전 진입 net R (CUT 정책) ===")
    print("  trail off=pre-TP1 트레일 제거(initial SL 만). ×3=현행 live. 진입 selectivity·fee 미모델.\n")
    # 진입 1회 수집(거리 무관)
    coll = {}
    for s, (b15, b1h) in data.items():
        coll[s] = (b15, *_collect_entries(b15, b1h))
    mults = [(-1.0, "off"), (2.0, "×2"), (3.0, "×3(현행)"), (4.0, "×4"), (5.0, "×5"), (6.0, "×6")]
    print("  trail  |   n    | net R/trade | win% | 심볼별 net R (B/E/S)")
    base = None
    rows = []
    for mult, lbl in mults:
        per_sym = {}
        allr = []
        for s, (b15, atr, trend15, entries) in coll.items():
            rs = [_run_policy(b15, atr, trend15, i, e, sl, rk, tp, lg, False, mult)[0]
                  for (i, e, sl, rk, tp, lg) in entries]
            per_sym[s] = st.mean(rs) if rs else 0.0
            allr += rs
        net = st.mean(allr) if allr else 0.0
        win = sum(1 for r in allr if r > 0) / len(allr) if allr else 0.0
        sym_str = "/".join(f"{per_sym.get(s, 0.0):+.3f}" for s in data)
        rows.append((mult, lbl, net, per_sym))
        if abs(mult - 3.0) < 1e-9:
            base = net
        print(f"  {lbl:8s}| {len(allr):6d} | {net:+.4f}R     | {win*100:4.1f} | {sym_str}")
    print()
    # 평결: ×3 대비 유의미 개선 + 전 심볼 일관?
    if base is not None:
        cand = []
        for mult, lbl, net, per_sym in rows:
            if abs(mult - 3.0) < 1e-9:
                continue
            d = net - base
            if d > 0.05:
                cand.append((d, lbl, net, per_sym))
        if cand:
            cand.sort(reverse=True)
            d, lbl, net, per_sym = cand[0]
            base_sym = next(ps for m, _, _, ps in rows if abs(m-3.0)<1e-9)
            robust = all(per_sym[s] > base_sym[s] for s in per_sym)
            print(f"  ▶ {lbl} 가 ×3 대비 Δ={d:+.4f}R 개선. 전 심볼 일관={'YES' if robust else 'NO'} "
                  f"→ {'★enforce 후보(CRYPTO_PRE_TP_TRAIL_ATR_MULT_SWING 조정) — Codex 후 배포' if robust else '심볼 비일관, 보류'}")
        else:
            print("  ▶ ×3 대비 +0.05R 초과 개선 거리 없음 → 현행 트레일 거리(×3)가 이미 최선 부근 = enforce-able 개선 없음.")


def _scalp_exit_r(b15, i, entry, init_sl, risk, tp1_r, is_long, hold_bars):
    """scalp 60분 time-stop 하 단순 출구: first of {TP1@tp1_r·R, initial SL, time-stop@hold_bars}.
    same-bar SL-first(보수). 반환 net R."""
    n = len(b15)
    tp_px = entry + tp1_r * risk if is_long else entry - tp1_r * risk
    last = min(i + hold_bars, n - 1)
    for j in range(i + 1, last + 1):
        bj = b15[j]
        if (is_long and bj.l <= init_sl) or ((not is_long) and bj.h >= init_sl):
            return (init_sl - entry) / risk if is_long else (entry - init_sl) / risk
        if (is_long and bj.h >= tp_px) or ((not is_long) and bj.l <= tp_px):
            return tp1_r
        if j == last:  # time-stop
            m = bj.c
            return (m - entry) / risk if is_long else (entry - m) / risk
    return 0.0


def _scalp_tp_sweep(data) -> None:
    """scalp 60분 time-cap 하 TP1 거리(R) 스윕 — TP1 당기면 MFE 더 잡나. 전 진입 net R.
    근거: scalp TIME_STOP 코호트(Breakdown/LSR n17/15) MFE 0.5~0.68%→본전, TP1 미도달=너무 멈."""
    HOLD = 4  # 60분 = 4×15m. (CRYPTO_MAX_HOLD_SCALP_MIN=60)
    print("=== scalp TP1 거리(R) 스윕 — 60분 time-cap 하 전 진입 net R ===")
    print(f"  time-stop={HOLD}봉(60분). 현행 RR_TP1=2.0R. TP1 당겨 MFE 포착되나? 진입=Day15m proxy.\n")
    coll = {s: (b15, *_collect_entries(b15, b1h)) for s, (b15, b1h) in data.items()}
    print("  TP1(R) |   n    | net R/trade | win% | TP1도달% | 심볼별(B/E/S)")
    base = None
    rows = []
    for tp_r in (0.3, 0.5, 0.7, 1.0, 1.5, 2.0):
        per_sym = {}
        allr = []
        ntp = 0
        for s, (b15, atr, trend15, entries) in coll.items():
            rs = [_scalp_exit_r(b15, i, e, sl, rk, tp_r, lg, HOLD)
                  for (i, e, sl, rk, tp, lg) in entries]
            per_sym[s] = st.mean(rs) if rs else 0.0
            allr += rs
            ntp += sum(1 for r in rs if abs(r - tp_r) < 1e-9)
        net = st.mean(allr) if allr else 0.0
        win = sum(1 for r in allr if r > 0) / len(allr) if allr else 0.0
        sym_str = "/".join(f"{per_sym.get(s, 0.0):+.3f}" for s in data)
        rows.append((tp_r, net, per_sym))
        if abs(tp_r - 2.0) < 1e-9:
            base = net
        print(f"  {tp_r:5.1f}  | {len(allr):6d} | {net:+.4f}R     | {win*100:4.1f} | "
              f"{ntp/len(allr)*100:5.1f} | {sym_str}")
    print()
    if base is not None:
        cand = [(net - base, tp_r, per_sym) for tp_r, net, per_sym in rows if abs(tp_r-2.0) > 1e-9]
        cand.sort(reverse=True)
        best = cand[0] if cand else None
        if best and best[0] > 0.05:
            base_sym = next(ps for tr, _, ps in rows if abs(tr-2.0)<1e-9)
            robust = all(best[2][s] > base_sym[s] for s in best[2])
            print(f"  ▶ TP1={best[1]}R 가 현행 2.0R 대비 Δ={best[0]:+.4f}R. 전 심볼 일관={'YES' if robust else 'NO'} "
                  f"→ {'★enforce 후보 — Codex 후 배포' if robust else '심볼 비일관, 보류'}")
        else:
            bd = f"{best[0]:+.4f}R" if best else "n/a"
            print(f"  ▶ 2.0R 대비 +0.05R 초과 TP1 거리 없음(최선 {bd}) → TP1 당김도 enforce-able 개선 없음.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--sweep", action="store_true", help="proof/giveback 전수 스윕(enforce 가부 종결)")
    ap.add_argument("--trail-sweep", action="store_true", help="트레일 거리(ATR mult) net R 스윕")
    ap.add_argument("--scalp-tp", action="store_true", help="scalp 60분 time-cap 하 TP1 거리 스윕")
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    data = _load_all(syms)
    if not data:
        print("데이터 부족"); return
    if a.sweep:
        _sweep(data)
        return
    if a.trail_sweep:
        _trail_sweep(data)
        return
    if a.scalp_tp:
        _scalp_tp_sweep(data)
        return
    allres: List[EntryResult] = []
    print("=== trail-defer 통제 backtest (Day15m swing, 2yr 15m) — Codex S1 수정판 ===")
    print("  CUT(항상 트레일) vs DEFER(추세alive tighten skip, 기존stop 유지). R 단위. same-bar 수정.\n")
    for s, (b15, b1h) in data.items():
        res = simulate(b15, b1h)
        allres += res
        _report(s, res)
    print()
    _report("POOLED", allres)
    # 핵심: 정책이 갈린(DEFER 가 tighten skip) 진입만 = 보류가 실제 작동한 케이스
    div = [r for r in allres if r.n_skips > 0]
    print("\n=== ★ 평결 (정책 분기 = DEFER 가 trend-alive tighten 을 ≥1회 skip 한 진입) ===")
    _verdict("분기 진입 (보류 실제 작동)", div)
    print("    (분기 무발생 진입은 CUT==DEFER 자명 — 위 POOLED 가 희석 평균)")


def _report(label: str, res: List[EntryResult]) -> None:
    if not res:
        print(f"  {label}: 진입 0건"); return
    cut = st.mean(r.cut_r for r in res)
    dfr = st.mean(r.defer_r for r in res)
    div = sum(1 for r in res if r.n_skips > 0)
    print(f"  {label}: n={len(res)} (분기 {div})  CUT={cut:+.3f}R  DEFER={dfr:+.3f}R  Δ={dfr-cut:+.3f}R")


def _verdict(label: str, res: List[EntryResult]) -> None:
    if not res:
        print(f"  {label}: n=0"); return
    cut = st.mean(r.cut_r for r in res)
    dfr = st.mean(r.defer_r for r in res)
    delta = dfr - cut
    win = sum(1 for r in res if r.defer_r > r.cut_r) / len(res)
    tie = sum(1 for r in res if abs(r.defer_r - r.cut_r) < 1e-9) / len(res)
    # 0-D: |Δ|<0.05R 은 fee/slippage/봉내순서 노이즈에 묻히는 수준 → "효과 미미"(보류 정당화 X).
    if delta > 0.05:
        tag = "＋보류 유의(enforce 후보)"
    elif delta < -0.05:
        tag = "－컷이 유의"
    else:
        tag = "≈효과 미미(노이즈 수준 — enforce 불충분)"
    print(f"  {label}:\n    n={len(res)}  CUT={cut:+.3f}R  DEFER={dfr:+.3f}R  Δ={delta:+.3f}R  "
          f"defer우세={win*100:.0f}% 동률={tie*100:.0f}%  → {tag}")


if __name__ == "__main__":
    main()
