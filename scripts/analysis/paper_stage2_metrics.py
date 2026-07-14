#!/usr/bin/env python3
"""Stage-2 paper 실측 — WR / net-R / 스타일·추세 분포 (read-only).

D-WR 선결: paper 청산 표본으로 overall·스타일·추세 엔진 WR/net-R 요약.
D-EV(EV PRIOR_TREND 문헌 0.40 복귀) 입력. 주문/.env 무변경.

경로 SSOT = Settings.trade_log_path (data/ledger/trade_log.json).
net-R SSOT = position_reconstructor.build_learning_positions (r_multiple_net).

Usage:
  python3 scripts/analysis/paper_stage2_metrics.py
  python3 scripts/analysis/paper_stage2_metrics.py --venue paper --json
  python3 scripts/analysis/paper_stage2_metrics.py --min-n 50
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _bucket(xs: List[float]) -> dict:
    if not xs:
        return {"n": 0, "wr": None, "avg_net_r": None, "sum_net_r": None}
    wins = sum(1 for x in xs if x > 0)
    n = len(xs)
    return {
        "n": n,
        "wr": round(wins / n, 4),
        "avg_net_r": round(sum(xs) / n, 6),
        "sum_net_r": round(sum(xs), 6),
    }


def _style_of(p: Any) -> str:
    s = getattr(p, "entry_trade_style", None) or getattr(p, "trade_style", None) or "unknown"
    return str(getattr(s, "value", s) or "unknown").lower()


def _engine_of(p: Any) -> str:
    return str(
        getattr(p, "source_engine", None)
        or getattr(p, "signal", None)
        or getattr(p, "strategy_id", None)
        or "unknown"
    )


def summarize_learning_positions(
    *,
    venue: str = "paper",
    min_n: int = 50,
) -> Dict[str, Any]:
    """Clean closed positions → Stage-2 리포트 (net-R SSOT)."""
    from trade.learn.position_reconstructor import build_learning_positions
    from trade.learn.trade_log_reader import load_raw_trades, TRADE_LOG_PATH

    trades = load_raw_trades()
    positions = build_learning_positions(trades, venue=venue)

    by_style: Dict[str, List[float]] = defaultdict(list)
    by_engine: Dict[str, List[float]] = defaultdict(list)
    by_regime: Dict[str, List[float]] = defaultdict(list)
    by_regime_setup: Dict[str, List[float]] = defaultdict(list)
    trend_rs: List[float] = []
    revert_rs: List[float] = []
    all_rs: List[float] = []

    try:
        from trade.entry.win_prior import is_trend_following, prior_trend, prior_revert
        prior_t = prior_trend()
        prior_r = prior_revert()
        has_prior = True
    except Exception:  # noqa: BLE001
        is_trend_following = lambda _e: False  # type: ignore
        prior_t, prior_r = None, None
        has_prior = False

    for p in positions:
        nr = getattr(p, "r_multiple_net", None)
        if nr is None:
            continue
        try:
            r = float(nr)
        except (TypeError, ValueError):
            continue
        if r != r:  # NaN
            continue
        all_rs.append(r)
        st = _style_of(p)
        eng = _engine_of(p)
        reg = str(getattr(p, "regime", None) or "_UNKNOWN_")
        by_style[st].append(r)
        by_engine[eng].append(r)
        by_regime[reg].append(r)
        setup = "unknown"
        if has_prior and eng and eng != "unknown":
            if is_trend_following(eng):
                trend_rs.append(r)
                setup = "trend"
            else:
                revert_rs.append(r)
                setup = "revert"
        by_regime_setup[f"{reg}|{setup}"].append(r)

    overall = _bucket(all_rs)
    n = overall["n"]
    enough = n >= min_n

    # D-EV 입력: 추세 코호트 WR vs prior / breakeven(0.5)
    trend_b = _bucket(trend_rs)
    revert_b = _bucket(revert_rs)
    d_ev = {
        "ready": bool(enough and trend_b["n"] >= 20),  # 추세 셀 최소 표본
        "overall_n_ok": enough,
        "trend_n": trend_b["n"],
        "trend_wr": trend_b["wr"],
        "trend_avg_net_r": trend_b["avg_net_r"],
        "prior_trend_current": prior_t,
        "prior_revert_current": prior_r,
        "literature_prior_trend": 0.40,
        "recommendation": None,
        "rationale": "",
    }
    if not enough:
        d_ev["recommendation"] = "wait_sample"
        d_ev["rationale"] = f"n_closed={n} < min_n={min_n} — 표본 축적 대기"
    elif trend_b["n"] < 20:
        d_ev["recommendation"] = "wait_trend_sample"
        d_ev["rationale"] = (
            f"overall n={n}≥{min_n} 이나 추세 엔진 n={trend_b['n']}<20 — "
            "엔진 라벨/keying 확인 후 재측정"
        )
    else:
        tw = float(trend_b["wr"] or 0.0)
        tr = float(trend_b["avg_net_r"] or 0.0)
        # 복귀 조건: 추세 WR 이 보수 prior(0.40) 근처·아래로 안정 + net-R 악화 아님
        # 미충족이면 un-gate(0.505) 유지 (whitepaper 04 E4 정합)
        if tw >= 0.45 and tr >= -0.05:
            d_ev["recommendation"] = "keep_ungate"
            d_ev["rationale"] = (
                f"추세 WR={tw:.3f} ≥0.45 · avg net-R={tr:+.3f} — "
                "EV 차단 재도입( prior→0.40) 시기상조, un-gate 유지"
            )
        elif tw < 0.40 and tr < -0.10:
            d_ev["recommendation"] = "consider_restore_prior_040"
            d_ev["rationale"] = (
                f"추세 WR={tw:.3f}<0.40 · avg net-R={tr:+.3f} — "
                "문헌 prior 0.40 복귀(차단 재도입) 후보. 대표님 확인 후 env 적용"
            )
        else:
            d_ev["recommendation"] = "keep_ungate_monitor"
            d_ev["rationale"] = (
                f"추세 WR={tw:.3f} · avg net-R={tr:+.3f} 혼재 — un-gate 유지 + Stage-2 계속 관측"
            )

    return {
        "gate": "Stage-2_D-WR",
        "venue": venue,
        "trade_log_path": str(TRADE_LOG_PATH),
        "raw_trade_rows": len(trades),
        "n_closed": n,
        "min_n": min_n,
        "enough_for_ev_decision": enough,
        "overall": overall,
        "by_style": {k: _bucket(v) for k, v in sorted(by_style.items())},
        "by_regime": {
            k: _bucket(v)
            for k, v in sorted(by_regime.items(), key=lambda kv: -len(kv[1]))
        },
        "by_regime_setup": {
            k: _bucket(v) for k, v in sorted(by_regime_setup.items())
        },
        "by_engine_top": {
            k: _bucket(v)
            for k, v in sorted(by_engine.items(), key=lambda kv: -len(kv[1]))[:20]
        },
        "trend_cohort": trend_b,
        "revert_cohort": revert_b,
        "d_ev": d_ev,
        "note": (
            "net-R = r_multiple_net (position_reconstructor). "
            "regime = CleanPosition.regime (regime_cell opener). "
            "D-EV env 변경은 본 스크립트가 하지 않음 — recommendation 만 제시. "
            "동적 prior zip 초안 = pipeline/results/stage2_regime_prior_zip.json"
        ),
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stage-2 paper metrics (D-WR / D-EV input)")
    ap.add_argument("--venue", default="paper", help="paper | binance_virtual | (empty=all)")
    ap.add_argument("--min-n", type=int, default=50, help="enough_for_ev_decision 임계")
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--out",
        default="",
        help="JSON 리포트 저장 경로 (예: pipeline/results/stage2_latest.json)",
    )
    args = ap.parse_args(argv)

    venue = (args.venue or "").strip()
    rep = summarize_learning_positions(venue=venue or "paper", min_n=int(args.min_n))

    if args.out:
        out_p = Path(args.out)
        if not out_p.is_absolute():
            out_p = _ROOT / out_p
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(
            f"[Stage-2 paper metrics] venue={rep['venue']} "
            f"n_closed={rep['n_closed']} path={rep['trade_log_path']}"
        )
        print(f"  overall={rep['overall']}")
        print(f"  enough_for_ev_decision={rep['enough_for_ev_decision']} (min_n={rep['min_n']})")
        print(f"  trend_cohort={rep['trend_cohort']}")
        print(f"  revert_cohort={rep['revert_cohort']}")
        for st, b in rep["by_style"].items():
            print(f"  style {st}: {b}")
        for reg, b in (rep.get("by_regime") or {}).items():
            print(f"  regime {reg}: {b}")
        for cell, b in (rep.get("by_regime_setup") or {}).items():
            print(f"  regime_setup {cell}: {b}")
        print(f"  D-EV: {rep['d_ev']['recommendation']} — {rep['d_ev']['rationale']}")
        print(f"  note: {rep['note']}")
        if args.out:
            print(f"  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
