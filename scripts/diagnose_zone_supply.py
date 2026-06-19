#!/usr/bin/env python3
"""셋업 공급 진단 — build_zone_scenario 가 후보를 None(미적재) 처리하는 *사유 분포* 측정.

진단 동기(2026-06-16): churn 치료(step1+step2) 후 enqueue 0건 = 셋업 공급 희소. build_zone_scenario 가
대부분 None 인데 어느 게이트가 막는지(no_sr/straddle/born_pct/room/rr) 표본 분해 → 공급 확대 레버 식별.

build_zone_scenario(zone_scenario.py:50-227)의 게이트 *시퀀스*만 재현하고, 각 산출(select_style_sr/
compute_expected_net_r/compute_rr)은 *실함수 재사용*(드리프트 최소). 첫 실패 게이트를 reason 으로 반환.
Read-only(주문·상태 무변경). Usage: python3 scripts/diagnose_zone_supply.py [--symbols BTCUSDT,...]
"""
from __future__ import annotations

import argparse
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_CORE = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT",
         "AVAXUSDT", "LINKUSDT", "ADAUSDT"]


def _reason(snapshot, side: str, style: str) -> str:
    """build_zone_scenario 게이트 시퀀스 재현 → 첫 실패 게이트(OK = 시나리오 생성 가능)."""
    from engine.execute.execution.trade_style_policy import get_style_spec, normalize_style
    from engine.observe.analysis.sr_levels import build_sr_map, select_style_sr
    side_l = side.lower()
    _style = normalize_style(style)
    if _style is None:
        return "style_none"
    sr_tfs = get_style_spec(_style).sr_tfs
    mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if mark <= 0:
        return "no_mark"
    srmap = build_sr_map(snapshot, tfs=sr_tfs)
    if srmap is None:
        return "no_srmap"
    ssr = select_style_sr(srmap, sr_tfs, mark)
    target = ssr.nearest_support if side_l == "long" else ssr.nearest_resistance
    opposite = ssr.nearest_resistance if side_l == "long" else ssr.nearest_support
    if target is None or opposite is None:
        return "no_sr"                       # select_style_sr 가 한쪽 None
    if target is opposite or getattr(target, "role", "") == "straddle":
        return "straddle"
    if side_l == "long":
        enter1 = float(target.hi)
        if not (enter1 < mark):
            return "born_pct"                # 진입이 현재가 아래여야(되돌아옴) — price 가 지지 아래로 이탈
        floor_zone = target
        tp = float(opposite.lo)
        structural_sl = float(target.lo) - 0.25 * float(srmap.by_tf.get(target.tf).atr if srmap.by_tf.get(target.tf) else 0)
    else:
        enter1 = float(target.lo)
        if not (enter1 > mark):
            return "born_pct"
        tp = float(opposite.hi)
        structural_sl = float(target.hi) + 0.25 * float(srmap.by_tf.get(target.tf).atr if srmap.by_tf.get(target.tf) else 0)
    # RR (compute_rr SSOT) — born_pct 통과분의 room/rr 만 근사(deeper-zone SL 정밀치는 build_zone_scenario)
    try:
        from engine.observe.analysis.entry_quality_score import compute_rr, grade_from_rr
        rr = compute_rr(enter1, structural_sl, tp, side_l)
        if rr is None or grade_from_rr(rr) == "poor":
            return "rr_poor"
    except Exception:  # noqa: BLE001
        return "rr_err"
    return "OK_or_room"                       # born_pct·rr 통과 → room/invariant 만 남음(대부분 통과)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbols", default=",".join(_CORE))
    args = ap.parse_args(argv)
    syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    from engine.observe.scanner.market_data import LiveMarketDataClient
    cli = LiveMarketDataClient()
    dist = Counter()
    rows = []
    for sym in syms:
        try:
            snap = cli.get_snapshot(sym)
        except Exception as e:  # noqa: BLE001
            rows.append((sym, "snapshot_err", str(e)[:40]))
            continue
        for side in ("long", "short"):
            for style in ("scalp", "swing"):
                r = _reason(snap, side, style)
                dist[r] += 1
                rows.append((f"{sym} {side} {style}", r, ""))
    print("=== 셋업 공급 None 사유 분포 (build_zone_scenario 게이트 시퀀스 재현) ===")
    total = sum(dist.values())
    for r, n in dist.most_common():
        print(f"  {n:3d} ({100*n/total:4.0f}%)  {r}")
    print(f"  ── total {total} (symbols×2 side×2 style)")
    print("\n=== 상세 ===")
    for label, r, extra in rows:
        print(f"  {label:24s} → {r} {extra}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
