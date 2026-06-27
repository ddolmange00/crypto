#!/usr/bin/env python3
"""Per-engine net-R edge attribution rollup (OFFLINE, read-only) — KEYSTONE.

데이터-구동 개선의 병목 노드: "어느 엔진이 실제로 돈을 버는가". reconstructor(net-R SSOT,
[[feedback_cohort_stats_use_reconstructor]])로 청산 포지션을 엔진별로 묶어 win-rate / avg
net-R / PF / 승·패 비대칭 / fee-drag(gross−net) 를 산출. 학습 오염분(stale fake-win
IMP-372, ghost-drop 추정 IMP-372-ext)은 기본 제외(학습기와 동일 코호트).

⚠️ 행동 변경 없음(read-only). 결과로 *행동*(엔진 억제/가중)하려면 엔진별 n≥30 + Codex-quant
방법론 검토(선택편향) 후. testnet-가격 오염분은 venue=paper 라도 잔존 가능 → 절대 net-R 는
보수 해석, 비대칭/상대비교 우선([[feedback_backtest_vs_testnet]]).

사용:
    python3 scripts/per_engine_edge.py
    python3 scripts/per_engine_edge.py --venue paper --by-style --min-n 30
    python3 scripts/per_engine_edge.py --include-contaminated   # 오염분 포함(비교용)
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.position_reconstructor import build_learning_positions  # noqa: E402


def _pf(wins: list[float], losses: list[float]) -> float:
    gp = sum(wins)
    gl = abs(sum(losses))
    if gl == 0:
        return float("inf") if gp > 0 else 0.0
    return gp / gl


def _stats(nrs: list[float], gross: list[float]) -> dict:
    wins = [r for r in nrs if r > 0]
    losses = [r for r in nrs if r < 0]
    n = len(nrs)
    out = {
        "n": n,
        "win": len(wins),
        "loss": len(losses),
        "be": n - len(wins) - len(losses),
        "win_rate": round(len(wins) / n * 100, 1) if n else 0.0,
        "avg_net_r": round(st.fmean(nrs), 3) if nrs else 0.0,
        "med_net_r": round(st.median(nrs), 3) if nrs else 0.0,
        "sum_net_r": round(sum(nrs), 2),
        "pf": round(_pf(wins, losses), 2),
        "avg_win_r": round(st.fmean(wins), 2) if wins else 0.0,
        "avg_loss_r": round(st.fmean(losses), 2) if losses else 0.0,
    }
    # fee-drag in R: gross net-R minus net net-R (avg), if gross available
    if gross and len(gross) == len(nrs):
        out["fee_drag_r"] = round(st.fmean(gross) - st.fmean(nrs), 3)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="per-engine net-R edge rollup (OFFLINE)")
    ap.add_argument("--trade-log", default=str(Settings.trade_log_path))
    ap.add_argument("--venue", default="paper", help="paper / binance_virtual / None(전체)")
    ap.add_argument("--min-n", type=int, default=30, help="행동(억제/가중) 가능 표본 임계")
    ap.add_argument("--by-style", action="store_true", help="engine×trade_style 분해(=signal 만)")
    ap.add_argument("--include-contaminated", action="store_true",
                    help="stale fake-win·ghost-drop 추정 포함(기본 제외)")
    args = ap.parse_args(argv)

    tl = ROOT / args.trade_log if not Path(args.trade_log).is_absolute() else Path(args.trade_log)
    from engine.learn.review.trade_log_reader import load_raw_trades
    trades = load_raw_trades(tl)
    trades = trades if isinstance(trades, list) else trades.get("trades", [])
    venue = None if str(args.venue).lower() in ("none", "all", "") else args.venue
    positions = build_learning_positions(trades, venue=venue)

    by_engine: dict[str, list] = defaultdict(list)
    excl_stale = excl_ghost = excl_none = 0
    kept = []
    for p in positions:
        nr = getattr(p, "r_multiple_net", None)
        if nr is None:
            excl_none += 1
            continue
        if not args.include_contaminated:
            if getattr(p, "entry_stale_fake_win", False):
                excl_stale += 1
                continue
            if getattr(p, "external_close_estimate", False):
                excl_ghost += 1
                continue
        kept.append(p)
        eng = str(getattr(p, "signal", "") or "UNKNOWN")
        by_engine[eng].append(p)

    print(f"═══ per-engine net-R edge rollup (venue={venue or 'ALL'}) ═══")
    print(f"closed positions: kept={len(kept)}  excluded[None-R={excl_none} "
          f"stale_fake_win={excl_stale} ghost_estimate={excl_ghost}]"
          f"{'  (CONTAMINATED INCLUDED)' if args.include_contaminated else ''}")

    # 전체
    all_nr = [float(p.r_multiple_net) for p in kept]
    all_gr = [float(getattr(p, "r_multiple", 0.0) or 0.0) for p in kept]
    tot = _stats(all_nr, all_gr)
    print(f"\nTOTAL  n={tot['n']}  WR={tot['win_rate']}%  avgR={tot['avg_net_r']:+}  "
          f"PF={tot['pf']}  win/loss={tot['avg_win_r']:+}/{tot['avg_loss_r']:+}  "
          f"sumR={tot['sum_net_r']:+}  fee_drag_r={tot.get('fee_drag_r','n/a')}")

    print(f"\n{'engine':<24}{'n':>4}{'WR%':>6}{'avgR':>7}{'medR':>7}{'PF':>6}"
          f"{'win':>6}{'loss':>6}{'sumR':>7}{'feeDr':>7}  verdict")
    print("-" * 100)
    rows = []
    for eng, ps in by_engine.items():
        nrs = [float(p.r_multiple_net) for p in ps]
        grs = [float(getattr(p, "r_multiple", 0.0) or 0.0) for p in ps]
        rows.append((eng, _stats(nrs, grs)))
    # sort: actionable(n>=min) first by avg_net_r asc(worst first=억제 후보), then by n
    rows.sort(key=lambda kv: (kv[1]["n"] < args.min_n, kv[1]["avg_net_r"]))
    for eng, s in rows:
        actionable = s["n"] >= args.min_n
        if not actionable:
            verdict = f"표본부족(n<{args.min_n})"
        elif s["avg_net_r"] < -0.05 and s["pf"] < 1.0:
            verdict = "🔴 음수edge(억제 후보)"
        elif s["avg_net_r"] > 0.05 and s["pf"] > 1.2:
            verdict = "🟢 양수edge(가중 후보)"
        else:
            verdict = "⚪ 중립"
        print(f"{eng:<24}{s['n']:>4}{s['win_rate']:>6}{s['avg_net_r']:>+7}{s['med_net_r']:>+7}"
              f"{s['pf']:>6}{s['avg_win_r']:>+6}{s['avg_loss_r']:>+6}{s['sum_net_r']:>+7}"
              f"{s.get('fee_drag_r',0):>7}  {verdict}")
    print("-" * 100)
    actionable_n = sum(1 for _, s in rows if s["n"] >= args.min_n)
    print(f"행동가능 엔진(n≥{args.min_n}): {actionable_n}/{len(rows)}. "
          f"나머지는 표본 축적 대기. ⚠️ 절대 net-R 보수해석(testnet 오염 잔존 가능) — "
          f"엔진 억제/가중은 n≥{args.min_n} + Codex-quant 방법론검토 후.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
