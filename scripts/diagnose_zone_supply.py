#!/usr/bin/env python3
"""셋업 공급 진단 — build_zone_scenario 가 후보를 None(미적재) 처리하는 *사유 + 실제 margin* 측정.

진단 동기(2026-06-16): churn 치료 후 enqueue 0건 = 셋업 공급 희소. 어느 게이트가 막는지 + **얼마나
가까이서 막히는지(margin)** 표본 분해 → "진짜 무공간(gap 0.05% ≪ floor)" vs "아슬아슬(RR 0.9<1.0)" 구분
→ Stage-2 임계 튜닝 근거 + 과빡빡(over-tight) 여부 판정. (2026-06-21 대표님: 제대로 분석할 수 있게 계측.)

build_zone_scenario(zone_scenario.py) 게이트 *시퀀스*를 재현하고 각 산출(select_style_sr/_squeeze_tol/
compute_rr)은 *실함수 재사용*(드리프트 최소). 첫 실패 게이트 + 그 게이트의 실제값 vs 임계 + margin 반환.
Read-only(주문·상태 무변경). Usage: python3 scripts/diagnose_zone_supply.py [--symbols BTCUSDT,...]
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_CORE = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT",
         "AVAXUSDT", "LINKUSDT", "ADAUSDT"]


def _squeeze_detail(srmap, sr_tfs, mark: float) -> dict:
    """no_sr 시 squeeze gap vs fee_floor 산출(분석용 근사 — 실 null 은 select_style_sr).
    gap = 최근접 저항.lo(위) − 최근접 지지.hi(아래). 한쪽 구조 부재면 no_structure."""
    from engine.observe.analysis.sr_levels import _squeeze_tol
    pool = []
    for t in sr_tfs:
        tl = srmap.by_tf.get(t)
        if tl is None:
            continue
        pool += list(tl.supports) + list(tl.resistances)
    sup_hi = max((float(z.hi) for z in pool if float(z.hi) <= mark), default=None)
    res_lo = min((float(z.lo) for z in pool if float(z.lo) >= mark), default=None)
    floor = _squeeze_tol(mark)
    if sup_hi is None or res_lo is None:
        return {"kind": "no_structure",
                "detail": f"{'지지無' if sup_hi is None else '저항無'}(한쪽 zone 부재 — 구조 자체 없음)"}
    gap = res_lo - sup_hi
    ratio = gap / floor if floor > 0 else float("inf")
    return {"kind": "squeeze", "ratio": ratio,
            "detail": f"gap={gap/mark*100:.3f}% vs floor={floor/mark*100:.3f}% (×{ratio:.2f})"}


def _eval(snapshot, side: str, style: str) -> tuple:
    """게이트 시퀀스 재현 → (reason, detail_dict). detail 에 실제값·임계·margin."""
    from engine.execute.execution.trade_style_policy import get_style_spec, normalize_style
    from engine.observe.analysis.sr_levels import build_sr_map, select_style_sr
    side_l = side.lower()
    _style = normalize_style(style)
    if _style is None:
        return "style_none", {}
    sr_tfs = get_style_spec(_style).sr_tfs
    mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if mark <= 0:
        return "no_mark", {}
    srmap = build_sr_map(snapshot, tfs=sr_tfs)
    if srmap is None:
        return "no_srmap", {}
    ssr = select_style_sr(srmap, sr_tfs, mark)
    target = ssr.nearest_support if side_l == "long" else ssr.nearest_resistance
    opposite = ssr.nearest_resistance if side_l == "long" else ssr.nearest_support
    if target is None or opposite is None:
        return "no_sr", _squeeze_detail(srmap, sr_tfs, mark)
    if target is opposite or getattr(target, "role", "") == "straddle":
        return "straddle", {"detail": "현재가가 zone 내부(되돌아옴 전제 붕괴)"}
    if side_l == "long":
        enter1 = float(target.hi)
        if not (enter1 < mark):
            return "born_pct", {"detail": f"enter1={enter1:.4f} ≥ mark={mark:.4f}(지지 아래 이탈)"}
        tp = float(opposite.lo)
        structural_sl = float(target.lo) - 0.25 * float(srmap.by_tf.get(target.tf).atr if srmap.by_tf.get(target.tf) else 0)
    else:
        enter1 = float(target.lo)
        if not (enter1 > mark):
            return "born_pct", {"detail": f"enter1={enter1:.4f} ≤ mark={mark:.4f}"}
        tp = float(opposite.hi)
        structural_sl = float(target.hi) + 0.25 * float(srmap.by_tf.get(target.tf).atr if srmap.by_tf.get(target.tf) else 0)
    try:
        from engine.observe.analysis.entry_quality_score import (
            SEQ_RR_ABS_MIN, compute_rr, grade_from_rr,
        )
        rr = compute_rr(enter1, structural_sl, tp, side_l)
        g = grade_from_rr(rr)
        if rr is None or g == "poor":
            return "rr_poor", {"rr": rr, "min": SEQ_RR_ABS_MIN,
                               "detail": (f"RR={rr:.2f} < min={SEQ_RR_ABS_MIN}" if rr is not None else "RR=None")}
        return "OK_or_room", {"rr": rr, "grade": g, "detail": f"RR={rr:.2f} ({g})"}
    except Exception as e:  # noqa: BLE001
        return "rr_err", {"detail": str(e)[:40]}


def _median(xs):
    s = sorted(xs)
    return s[len(s) // 2] if s else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbols", default=",".join(_CORE))
    args = ap.parse_args(argv)
    syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    from engine.observe.scanner.market_data import LiveMarketDataClient
    cli = LiveMarketDataClient()
    dist = Counter()
    rows = []
    sq_ratios, rr_poor_vals = [], []
    for sym in syms:
        try:
            snap = cli.get_snapshot(sym)
        except Exception as e:  # noqa: BLE001
            rows.append((sym, "snapshot_err", str(e)[:40]))
            continue
        for side in ("long", "short"):
            for style in ("scalp", "swing"):
                r, det = _eval(snap, side, style)
                dist[r] += 1
                rows.append((f"{sym} {side} {style}", r, det.get("detail", "")))
                if r == "no_sr" and det.get("kind") == "squeeze":
                    sq_ratios.append(det["ratio"])
                if r == "rr_poor" and det.get("rr") is not None:
                    rr_poor_vals.append(det["rr"])
    print("=== 셋업 공급 None 사유 분포 ===")
    total = sum(dist.values()) or 1
    for r, n in dist.most_common():
        print(f"  {n:3d} ({100*n/total:4.0f}%)  {r}")
    print(f"  ── total {sum(dist.values())} (symbols×2 side×2 style)")
    print("\n=== margin 요약 (near-miss=임계 근접 vs 진짜 far) ===")
    if sq_ratios:
        near = sum(1 for x in sq_ratios if x >= 0.7)
        verdict = "아슬아슬 다수 → squeeze 임계(K_FEE) 완화 검토" if near >= len(sq_ratios) / 2 else "대부분 진짜 무공간 → 정당 차단(잔잔한 장)"
        print(f"  no_sr/squeeze {len(sq_ratios)}건: gap/floor 중앙값 ×{_median(sq_ratios):.2f}, "
              f"near-miss(×≥0.70) {near}건 → {verdict}")
    if rr_poor_vals:
        near = sum(1 for x in rr_poor_vals if x >= 0.85)
        verdict = "아슬아슬 다수 → RR_MIN 검토" if near >= len(rr_poor_vals) / 2 else "대부분 RR 크게 부족 → 정당"
        print(f"  rr_poor {len(rr_poor_vals)}건: RR 중앙값 {_median(rr_poor_vals):.2f}(min 1.0), "
              f"near-miss(≥0.85) {near}건 → {verdict}")
    if not sq_ratios and not rr_poor_vals:
        print("  (no_sr/rr_poor 표본 없음 — 다른 게이트 위주)")
    print("\n=== 상세 (게이트 + 실제값 vs 임계) ===")
    for label, r, det in rows:
        print(f"  {label:24s} → {r:12s} {det}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
