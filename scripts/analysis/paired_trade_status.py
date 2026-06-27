"""scripts/paired_trade_status.py — P8 학습 준비도 리포트 (READ-ONLY, offline).

목적: self-evolution(Phase 6)·Kelly/Bayesian/Bandit shadow 가 **언제 안전하게 켜질 수 있나**를
가시화한다. PHASE_STATUS v3 "Paired Trade SSOT" 가 요구한 미작성 artifact.

설계 원칙(중복 발산 방지 — orphan 교훈):
- paired/net-R 정의는 **학습기와 동일 경로 재사용**: `position_reconstructor.reconstruct_positions`
  → CLOSED clean(IMP-297 strategy_r=initial_entry+initial_sl 기준) → `clean_stats[_by_cell]`.
- per-engine 적격(min-samples) 임계는 self_evolution 의 `evolve_min_cell_samples()` 그대로.
- 활성화 순서(PHASE_STATUS): Kelly shadow n≥20, Bayesian n≥30, Bandit n≥50 — 전부 review-only.

가드: 주문/리스크/.env/weapon weight 무변경. 롤백 = 실행 안 함. 정책 입력 아님(가시화만).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from engine.learn.review.position_reconstructor import (
    reconstruct_positions,
    clean_stats,
    clean_stats_by_cell,
    apply_fill_artifact_guard,  # IMP-337: 학습기와 동일 fill_artifact 제외(cohort 정합)
    build_learning_positions,   # IMP-347: post-instrumentation(trade_style-present) 뷰
)
from engine.learn.ai_native.self_evolution import (
    evolve_min_cell_samples,
    _is_learnable_engine,
    evolve_exclude_engines,
    evolve_lookback_days,
    evolve_min_ts,
    _filter_positions_by_window,  # learner 와 동일 window 필터(SSOT)
    trade_log_path,
)

# PHASE_STATUS v3 Paired Trade SSOT 활성화 임계 (review-only).
KELLY_N = 20
BAYESIAN_N = 30
BANDIT_N = 50


def run(trade_log: Optional[Path] = None) -> dict:
    p = trade_log or trade_log_path()
    trades = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    if not isinstance(trades, list):
        trades = []

    # IMP-354: 활성화 판정(Kelly/Bayesian/Bandit readiness gate)은 active venue 표본 기준 —
    # paper 활성 시 과거 binance_virtual pair 가 readiness 카운트를 부풀리지 않게 prefilter.
    from engine.learn.review.ledger_venue import resolve_active_venue, filter_trades_by_venue
    try:
        _env_path = p.resolve().parent.parent.parent / ".env"
    except OSError:
        _env_path = None
    trades = filter_trades_by_venue(trades, resolve_active_venue(_env_path))

    recon = reconstruct_positions(trades)
    positions_all = recon.positions  # CLOSED clean (strategy_r 기준), all-time
    # Codex S1: 학습기는 lookback/min_ts 시간창을 적용 → 활성화 판정은 windowed 기준이 진실.
    # IMP-337 (Codex S1-1): 학습기는 window 필터 후 fill_artifact 가드도 적용 → 활성화 표본을
    # 정직히 반영하려면 여기서도 동일 가드 적용(스크립트 "학습기 실제 입력 SSOT" 주장 정합).
    positions = apply_fill_artifact_guard(_filter_positions_by_window(positions_all))
    n_paired = len(positions)                    # windowed (학습기 실제 입력)
    n_paired_all_time = len(positions_all)
    n_net_r = sum(1 for x in positions if getattr(x, "r_multiple_net", None) is not None)
    overall = clean_stats(positions)

    # per-engine 셀 (regime 무시 = engine 단위, 학습기 Step2 입력과 동일, windowed)
    by_engine = clean_stats_by_cell(positions, by_regime=False)
    min_n = evolve_min_cell_samples()
    exclude = evolve_exclude_engines()

    engines_out = {}
    n_eligible_cells = 0
    for engine, st in by_engine.items():
        learnable = _is_learnable_engine(engine, exclude)
        n_closed = int(st.get("n_closed", 0) or 0)
        # IMP-307: 학습기 적격 기준은 n_net_r(net R 표본수)이며 n_closed 가 아님 — 일치시킴.
        n = int(st.get("n_net_r", 0) or 0)
        eligible = learnable and n >= min_n and st.get("avg_net_r") is not None
        if eligible:
            n_eligible_cells += 1
        engines_out[engine] = {
            "n_closed": n_closed,
            "n_net_r": n,
            "avg_net_r": st.get("avg_net_r"),
            "avg_r": st.get("avg_r"),
            "win_rate": st.get("win_rate"),
            "learnable": learnable,
            "self_evolution_eligible": eligible,
            "remaining_to_min": max(0, min_n - n) if learnable else None,
        }

    _lookback = evolve_lookback_days()
    _min_ts = evolve_min_ts()

    # IMP-347 (Codex 권고): metric SSOT 3분리 — 단일 headline 의사결정 금지.
    # 레거시(미계측·오염기간) 가 headline net-R 을 지배하는 것을 명시적으로 가시화한다.
    def _view(pos: list) -> dict:
        st = clean_stats(pos)
        return {
            "n": len(pos),
            "n_net_r": sum(1 for x in pos if getattr(x, "r_multiple_net", None) is not None),
            "win_rate": st.get("win_rate"),
            "avg_r": st.get("avg_r"),
            "avg_net_r": st.get("avg_net_r"),
            "profit_factor": st.get("profit_factor"),
        }

    views = {
        # raw: window/guard 미적용 전체 — 레거시 오염 포함(headline 을 오염시키는 원천)
        "all_time_raw": _view(positions_all),
        # guarded_windowed: 학습기 실제 입력(window+fill_artifact guard) = 아래 overall 과 동일
        "guarded_windowed": _view(positions),
        # post_instrumentation: opener.trade_style 부여(계측) 포지션만 — 레거시 None 제외(최근 regime)
        "post_instrumentation": _view(
            build_learning_positions(trades, require_trade_style=True, apply_fill_guard=True)
        ),
    }

    return {
        "schema": "paired_trade_status_v2",
        "read_only": True,
        "note": ("⚠️ 표본 현황 진단(review-only) — 정책/weapon weight/.env 무변경. "
                 "**활성 승인 게이트 아님**: 임계 도달=학습기 '입력 충분'일 뿐, 실제 활성화는 "
                 "Phase 4/5 검증 + 대표님 승인 + 학습기 자체 게이트(상대중심화 ≥2셀·shrinkage·"
                 "floor/ceil·delta cap·|Δ|>1e-4)를 추가로 통과해야 함. n_paired 는 학습기와 동일 "
                 "lookback window 적용값(아래 all_time 과 별개)."),
        "window": {"lookback_days": _lookback, "min_ts": _min_ts or None,
                   "applied": bool(_lookback > 0 or _min_ts)},
        # IMP-347: 3뷰 분리(Codex 권고) — 단일 headline 금지. all_time_raw 가 음수여도
        # post_instrumentation(계측 후 regime)이 다를 수 있으니 의사결정은 뷰를 구분해서.
        "views_note": ("단일 headline(overall) 으로 판단 금지. all_time_raw=레거시 오염 포함, "
                       "guarded_windowed=학습기 입력(=overall), post_instrumentation=trade_style "
                       "부여(계측) 포지션만(최근 regime). 셋의 net-R 격차가 오염 정도."),
        "views": views,
        "n_paired": n_paired,                       # windowed (학습기 실제 입력 SSOT)
        "n_paired_all_time": n_paired_all_time,     # 시간창 미적용 전체
        "n_net_r_ready": n_net_r,                   # net_r(수수료반영) 산출된 표본(windowed)
        "overall": {
            "win_rate": overall.get("win_rate"),
            "avg_r": overall.get("avg_r"),
            "avg_net_r": overall.get("avg_net_r"),
            "profit_factor": overall.get("profit_factor"),
        },
        "activation_readiness": {
            # Codex 개선: net-R 기반 shadow 이므로 net_r 산출가능 표본(n_net_r) 기준(더 엄격).
            "basis": "n_net_r_ready (windowed)",
            "kelly_shadow_n>=20": n_net_r >= KELLY_N,
            "bayesian_shadow_n>=30": n_net_r >= BAYESIAN_N,
            "bandit_shadow_n>=50": n_net_r >= BANDIT_N,
            "next_threshold": (
                f"kelly@{KELLY_N}" if n_net_r < KELLY_N else
                f"bayesian@{BAYESIAN_N}" if n_net_r < BAYESIAN_N else
                f"bandit@{BANDIT_N}" if n_net_r < BANDIT_N else "all_thresholds_met"
            ),
            "remaining_to_next": (
                max(0, KELLY_N - n_net_r) if n_net_r < KELLY_N else
                max(0, BAYESIAN_N - n_net_r) if n_net_r < BAYESIAN_N else
                max(0, BANDIT_N - n_net_r) if n_net_r < BANDIT_N else 0
            ),
        },
        "self_evolution": {
            "min_cell_samples": min_n,
            "n_eligible_engine_cells": n_eligible_cells,
            "note": "engine 셀이 min_cell_samples 도달 + learnable + net_r 존재해야 Step2 학습 적격.",
        },
        "by_engine": engines_out,
        "reconstruct_quarantined": len(getattr(recon, "quarantined", []) or []),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="P8 학습 준비도 리포트 (read-only)")
    ap.add_argument("--trade-log", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--summary", action="store_true", help="by_engine 제외 요약만")
    args = ap.parse_args(argv)
    result = run(Path(args.trade_log) if args.trade_log else None)
    if args.summary:
        result = {k: v for k, v in result.items() if k != "by_engine"}
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
