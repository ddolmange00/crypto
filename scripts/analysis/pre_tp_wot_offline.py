#!/usr/bin/env python3
"""B-WOT 오프라인 검증 — pre-TP 구조 vs peak-ATR vs wider-of-two.

문헌/설계(flow_V2/06_manage/research.md A-2): 구조 트레일은 thesis 연동 장점 있으나
랠리 초입 조기 flip 위험 → **wider-of-two(구조, peak-ATR)** 하이브리드 권고.
본 스크립트 = paper 실포지션 경로 위 반사실 3정책 비교 (lookahead 0 · 주문 0).

정책 (pre-TP1 구간 근사)
  · barrier   : 초기 SL / TP1 고정
  · struct    : fav≥trigger 후 structural swing 트레일 only
  · atr_peak  : fav≥trigger 후 peak−k·ATR 트레일 only (mark-추종 아님)
  · wot       : fav≥trigger 후 wider(struct, atr_peak)

판정 기준 (mean R net of fee)
  · wot ≥ struct  AND  wot ≥ atr_peak  → 라이브 배선 정당
  · 그 외 → 구조 only 유지 / 추가 표본

usage:
  python3 scripts/analysis/pre_tp_wot_offline.py [--venue paper] [--max-n 80] [--atr-mult 2.0]
  python3 scripts/analysis/pre_tp_wot_offline.py --synthetic --max-n 200
"""
from __future__ import annotations

import argparse
import os
import statistics as st
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.manage_replay import (  # noqa: E402
    FEE_ROUNDTRIP,
    Bar,
    ReplayPos,
    _atr_r_estimate,
    _r,
    build_replay_positions,
    fetch_path,
    generate_synthetic_pairs,
)

from trade.levels.stops import (  # noqa: E402
    compute_atr_peak_trail_candidate,
    select_wider_of_two_trail,
)


TRIGGER_R_SCALP = 0.5
TRIGGER_R_SWING = 1.0
SWING_FRAC = 2          # causal fractal half-window (lookahead 0)
STRUCT_BUF_ATR = 0.25   # structural_stop default


@dataclass
class PolicyResult:
    name: str
    r: float
    trail_hits: int


def _is_swing_style(style: str) -> bool:
    return str(style or "").lower() in ("swing", "day")


def _trigger_r(style: str) -> float:
    return TRIGGER_R_SWING if _is_swing_style(style) else TRIGGER_R_SCALP


def _atr_abs(bars: List[Bar], pos: ReplayPos) -> float:
    atr_r = _atr_r_estimate(bars, pos.risk)
    return max(1e-12, atr_r * pos.risk)


def _struct_cand(
    *, is_long: bool, lows_or_highs: List[float], j: int, atr_abs: float,
) -> Optional[float]:
    """확정 fractal pivot (frac 바 뒤) −/+ buffer. j=현재 인덱스."""
    c = j - SWING_FRAC
    if c - SWING_FRAC < 0:
        return None
    window = lows_or_highs[c - SWING_FRAC:c + SWING_FRAC + 1]
    piv = lows_or_highs[c]
    if is_long:
        if piv != min(window):
            return None
        cand = piv - STRUCT_BUF_ATR * atr_abs
    else:
        if piv != max(window):
            return None
        cand = piv + STRUCT_BUF_ATR * atr_abs
    return cand if cand > 0 else None


def _run_policy(
    pos: ReplayPos,
    bars: List[Bar],
    *,
    mode: str,
    atr_mult: float,
) -> PolicyResult:
    """mode: barrier | struct | atr_peak | wot."""
    is_long = pos.is_long
    stop = pos.init_sl
    tp1 = pos.tp1
    trigger = _trigger_r(pos.style)
    atr_abs = _atr_abs(bars, pos)
    peak = pos.avg_entry
    ext: List[float] = []
    trail_hits = 0
    for j, b in enumerate(bars):
        # peak update (causal — this bar high/low)
        if is_long:
            peak = max(peak, b.high)
            ext.append(b.low)
        else:
            peak = min(peak, b.low)
            ext.append(b.high)
        # hit check first (pre-this-bar stop) — same-bar SL priority
        hit_sl = (b.low <= stop) if is_long else (b.high >= stop)
        if hit_sl:
            if stop != pos.init_sl:
                trail_hits = 1
            return PolicyResult(mode, _r(pos, stop), trail_hits)
        if tp1 is not None:
            hit_tp = (b.high >= tp1) if is_long else (b.low <= tp1)
            if hit_tp:
                return PolicyResult(mode, _r(pos, tp1), trail_hits)
        if mode == "barrier":
            continue
        fav = _r(pos, b.close)
        if fav < trigger:
            continue
        struct = _struct_cand(
            is_long=is_long, lows_or_highs=ext, j=j, atr_abs=atr_abs,
        )
        atr_c = compute_atr_peak_trail_candidate(
            is_long=is_long, peak=peak, atr=atr_abs, mult=atr_mult,
        )
        if mode == "struct":
            cand = struct
        elif mode == "atr_peak":
            cand = atr_c
        else:  # wot
            cand = select_wider_of_two_trail(
                is_long=is_long, structural=struct, atr_cand=atr_c,
            )
        if cand is None:
            continue
        # ratchet only (next-bar effect already via hit-first ordering)
        if is_long and cand > stop:
            stop = cand
        elif (not is_long) and cand < stop:
            stop = cand
    return PolicyResult(mode, _r(pos, bars[-1].close), trail_hits)


def _report(name: str, vals: List[float]) -> float:
    if not vals:
        print(f"  {name:12} (n=0)")
        return 0.0
    n = len(vals)
    wr = 100 * sum(1 for v in vals if v > 0) / n
    srt = sorted(vals)
    p10 = srt[int(n * 0.1)]
    p90 = srt[min(n - 1, int(n * 0.9))]
    m = st.mean(vals)
    print(
        f"  {name:12} n={n:3} mean={m:+.4f}R  median={st.median(vals):+.4f}R  "
        f"win={wr:4.1f}%  p10={p10:+.2f}  p90={p90:+.2f}"
    )
    return m


def run(args: argparse.Namespace) -> int:
    modes = ("barrier", "struct", "atr_peak", "wot")
    atr_mult = float(args.atr_mult)
    pairs: List[Tuple[ReplayPos, List[Bar]]] = []
    if args.synthetic:
        # reuse manage_replay synthetic generator
        class _A:
            mode = "synthetic"
            syn_symbols = args.syn_symbols
            syn_tfs = "15m,1h"
            syn_step = 20
            syn_sl_k = 1.5
            syn_rr = 2.0
            syn_horizon = 120
            syn_min_fwd = 40
            seed = 20260714
            max_n = args.max_n
            partial = 0.5
            trail_k = 2.0
            giveback_cap = 0.5
            swing_lb = 5
            struct_margin = 0.25
            grace_bars = 3
            swing_frac = 2
            struct_buf = 0.25
            pyr_step_n = 0.5
            pyr_add_w = 0.5
            pyr_max_adds = 2
            conv_cut = -0.3
            conv_pyr = 0.3
            conv_room_gain = 0.0
            struct_scale = 1.0
            ema_fast = 8
            ema_slow = 21
            mom_scale = 1.0
            cut_losers_only = True
            cut_persist = 2
            wt_partial = 0.5
            wt_be_trig = 1.0
            wt_be_defer_theta = 0.0
            wt_ts_bars = 60
            wt_ts_cap = 120
            wt_ts_theta = 0.0
            wt_partial_conv_gain = 0.5
        from trade.observe.scanner.binance_live_client import BinanceLiveClient
        client = BinanceLiveClient()
        cfg = {
            "partial": 0.5, "trail_k": 2.0, "giveback_cap": 0.5, "swing_lb": 5,
            "struct_margin": 0.25, "grace_bars": 3, "swing_frac": 2, "struct_buf": 0.25,
            "pyr_step_n": 0.5, "pyr_add_w": 0.5, "pyr_max_adds": 2,
            "conv_cut": -0.3, "conv_pyr": 0.3, "conv_room_gain": 0.0,
            "struct_scale": 1.0, "ema_fast": 8, "ema_slow": 21, "mom_scale": 1.0,
            "cut_losers_only": True, "cut_persist": 2,
            "wt_partial": 0.5, "wt_be_trig": 1.0, "wt_be_defer_theta": 0.0,
            "wt_ts_bars": 60, "wt_ts_cap": 120, "wt_ts_theta": 0.0,
            "wt_partial_conv_gain": 0.5,
        }
        pairs, meta = generate_synthetic_pairs(client, _A(), cfg)
        if args.max_n and len(pairs) > args.max_n:
            pairs = pairs[: args.max_n]
        print(f"=== B-WOT offline [synthetic] atr_mult={atr_mult} gen={meta} n={len(pairs)} ===")
    else:
        from trade.observe.scanner.binance_live_client import BinanceLiveClient
        client = BinanceLiveClient()
        positions, load_stats = build_replay_positions(
            venue=args.venue, since=args.since, style=args.style, max_n=args.max_n,
        )
        print(f"=== B-WOT offline [venue={args.venue}] atr_mult={atr_mult} ===")
        print(f"load: {load_stats} → {len(positions)}")
        fetch = {"ok": 0, "fail": 0, "empty": 0, "long": 0}
        for pos in positions:
            hold_min = max(1, int((pos.close_ms - pos.open_ms) / 60_000))
            if hold_min > 1490:
                fetch["long"] += 1
                continue
            bars = fetch_path(pos, horizon_min=min(hold_min + 30, 1490), client=client)
            if bars is None:
                fetch["fail"] += 1
                continue
            if not bars:
                fetch["empty"] += 1
                continue
            fetch["ok"] += 1
            pairs.append((pos, bars))
        print(f"fetch: {fetch}")

    if not pairs:
        print("no pairs — 종료 (표본 0).")
        return 2

    results = {m: [] for m in modes}
    for pos, bars in pairs:
        fee = pos.avg_entry * FEE_ROUNDTRIP / pos.risk if pos.risk > 0 else 0.0
        for m in modes:
            pr = _run_policy(pos, bars, mode=m, atr_mult=atr_mult)
            results[m].append(pr.r - fee)

    print(f"\n## n={len(pairs)}  fee_roundtrip={FEE_ROUNDTRIP}")
    means = {m: _report(m, results[m]) for m in modes}

    # pairwise Δ vs struct (current live pre-TP backbone)
    d_wot = [w - s for w, s in zip(results["wot"], results["struct"])]
    d_atr = [a - s for a, s in zip(results["atr_peak"], results["struct"])]
    print("\n## Δ vs struct (live pre-TP backbone)")
    print(f"  wot−struct     mean={st.mean(d_wot):+.4f}R  median={st.median(d_wot):+.4f}R")
    print(f"  atr_peak−struct mean={st.mean(d_atr):+.4f}R  median={st.median(d_atr):+.4f}R")
    up = sum(1 for d in d_wot if d > 1e-9)
    dn = sum(1 for d in d_wot if d < -1e-9)
    print(f"  wot improves {up} / worsens {dn} / ties {len(d_wot) - up - dn}")

    m_s, m_a, m_w = means["struct"], means["atr_peak"], means["wot"]
    print("\n## 판정")
    if m_w >= m_s - 1e-9 and m_w >= m_a - 1e-9 and st.mean(d_wot) >= -1e-6:
        if st.mean(d_wot) > 1e-4:
            print("  ★ WOT ≥ struct & ≥ atr_peak  (mean Δ>0) → 라이브 배선 정당")
            verdict = "wire"
        else:
            print("  ≈ WOT ≈ struct (무해 동등) → 구조 불명확 ATR 백업 이득으로 배선 가능(보수)")
            verdict = "wire_backup"
        code = 0
    elif m_w + 1e-4 < m_s:
        print("  ✗ WOT < struct → 구조 only 유지 (WOT 미배선)")
        verdict = "keep_struct"
        code = 0
    else:
        print("  ? 혼재 — 표본/파라미터 재측정")
        verdict = "uncertain"
        code = 0
    print(f"  verdict={verdict}")
    # machine-readable tail for session result
    print(
        f"\nVERDICT {verdict} n={len(pairs)} "
        f"struct={m_s:+.4f} atr={m_a:+.4f} wot={m_w:+.4f} d_wot={st.mean(d_wot):+.4f}"
    )
    return code


def main() -> None:
    ap = argparse.ArgumentParser(description="B-WOT pre-TP wider-of-two offline")
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--style", default="")
    ap.add_argument("--since", default="")
    ap.add_argument("--max-n", type=int, default=80)
    ap.add_argument("--atr-mult", type=float, default=2.0,
                    help="peak-ATR mult (pre-TP era scalp default 2.0)")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--syn-symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    args = ap.parse_args()
    # allow offline network for klines; no orders
    os.environ.setdefault("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "1")
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()
