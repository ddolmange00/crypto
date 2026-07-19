"""OWNER Phase C2 — StrategySpec → archetype builder 1:1 매핑.

화이트리스트: strategy_id 가 등록되면 선호 빌더 family 만 허용.
엔진 라우팅 남발을 줄이고 "1 strategy_id → 1 archetype builder" 계약을 고정한다.
순수 조회. 주문 X.

2026-07-15: STRATEGIES 전량(33) 매핑 — 미등록 누수 0.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

# preferred builder family (observe_family / builder 축)
BUILDER_MR = "mr"
BUILDER_SWEEP = "sweep"
BUILDER_LEVEL_RETEST = "level_retest"
BUILDER_TREND_CONT = "trend_continuation"
BUILDER_IMPULSE = "impulse"
BUILDER_VPVR = "vpvr_bounce"
BUILDER_OWN = "own_level"

# strategy_id → (preferred_family, allowed_families frozenset)
# 미등록 strategy_id → 제한 없음(레거시). 신규 전략 추가 시 여기 갱신.
_STRATEGY_BUILDER: Dict[str, Tuple[str, frozenset]] = {
    # ── 추세·눌림 ──────────────────────────────────────────────
    "A_pullback_swing": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_TREND_CONT})),
    "A2_cvd_divergence_swing": (BUILDER_TREND_CONT, frozenset({BUILDER_TREND_CONT, BUILDER_MR})),
    "A3_elliott_wave3_swing": (BUILDER_TREND_CONT, frozenset({BUILDER_TREND_CONT, BUILDER_MR})),
    "A4_mtf_confluence_swing": (BUILDER_TREND_CONT, frozenset({BUILDER_TREND_CONT, BUILDER_MR})),
    "A5_htf_day_pullback": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_TREND_CONT})),
    "A6_breakdown_short_swing": (BUILDER_LEVEL_RETEST, frozenset({BUILDER_LEVEL_RETEST})),
    "C2_bear_continuation_swing": (BUILDER_LEVEL_RETEST, frozenset({BUILDER_LEVEL_RETEST, BUILDER_TREND_CONT})),
    # ── 돌파 ──────────────────────────────────────────────────
    "B_breakout_day": (BUILDER_LEVEL_RETEST, frozenset({BUILDER_LEVEL_RETEST})),
    # ── 스윕 반전 ──────────────────────────────────────────────
    "S_sweep_reversal_swing": (BUILDER_SWEEP, frozenset({BUILDER_SWEEP})),
    "S_sweep_reversal_scalp": (BUILDER_SWEEP, frozenset({BUILDER_SWEEP})),
    # ── 레인지·페이드 ──────────────────────────────────────────
    "R_range_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_VPVR})),
    "R_gex_reversal_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_SWEEP})),
    "R_research": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_IMPULSE, BUILDER_SWEEP})),
    "Z_counter_extreme_fade": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_SWEEP})),
    "C1_topping_reversal_swing": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_SWEEP})),
    "RF1_band_fade_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_VPVR})),
    "RF2_basis_cvd_fade_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_SWEEP})),
    "RF3_crowd_fade_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_SWEEP})),
    "RF4_funding_fade_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_SWEEP})),
    "RF5_micro_fade_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_IMPULSE})),
    "RF6_lsr_flat_funding_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_SWEEP})),
    # ── 레벨·구조 ──────────────────────────────────────────────
    "L1_fvg_reclaim_day": (BUILDER_OWN, frozenset({BUILDER_OWN, BUILDER_MR, BUILDER_LEVEL_RETEST})),
    "L2_naked_poc_magnet_scalp": (BUILDER_VPVR, frozenset({BUILDER_VPVR, BUILDER_MR})),
    "L3_trendline_bounce_day": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_TREND_CONT})),
    "L4_scalp3m_mr_scalp": (BUILDER_MR, frozenset({BUILDER_MR, BUILDER_IMPULSE})),
    # ── 모멘텀·임펄스 ──────────────────────────────────────────
    "BM1_momentum_burst_scalp": (BUILDER_IMPULSE, frozenset({BUILDER_IMPULSE, BUILDER_LEVEL_RETEST})),
    "BM2_vol_contraction_scalp": (BUILDER_IMPULSE, frozenset({BUILDER_IMPULSE, BUILDER_LEVEL_RETEST})),
    "BM3_day5m_transition_day": (BUILDER_IMPULSE, frozenset({BUILDER_IMPULSE, BUILDER_TREND_CONT})),
    "BM4_funding_flow_scalp": (BUILDER_IMPULSE, frozenset({BUILDER_IMPULSE, BUILDER_MR})),
    "BM5_crowded_squeeze_scalp": (BUILDER_IMPULSE, frozenset({BUILDER_IMPULSE, BUILDER_SWEEP})),
    "BM6_liquidity_gap_scalp": (BUILDER_IMPULSE, frozenset({BUILDER_IMPULSE, BUILDER_LEVEL_RETEST})),
    "BM7_1m_momentum_scalp": (BUILDER_IMPULSE, frozenset({BUILDER_IMPULSE})),
    # ── 자체 레벨 ──────────────────────────────────────────────
    "SW1_albrooks_2nd_entry_day": (BUILDER_OWN, frozenset({BUILDER_OWN, BUILDER_MR})),
}


def preferred_builder_family(strategy_id: Any = None) -> Optional[str]:
    sid = str(strategy_id or "").strip()
    if not sid:
        return None
    row = _STRATEGY_BUILDER.get(sid)
    return row[0] if row else None


def allowed_builder_families(strategy_id: Any = None) -> Optional[frozenset]:
    """None = 제한 없음(미등록)."""
    sid = str(strategy_id or "").strip()
    if not sid:
        return None
    row = _STRATEGY_BUILDER.get(sid)
    return row[1] if row else None


def builder_family_allowed(
    strategy_id: Any,
    observe_family: Any = None,
    scenario_type: Any = None,
) -> bool:
    """전략이 이 시나리오 family 를 허용하는가. 미등록 → True."""
    allowed = allowed_builder_families(strategy_id)
    if allowed is None:
        return True
    fam = str(observe_family or "").strip().lower()
    if not fam and scenario_type is not None:
        try:
            from trade.strategy.scenario.types import observe_family_for_scenario_type
            fam = str(observe_family_for_scenario_type(scenario_type) or "").strip().lower()
        except Exception:  # noqa: BLE001
            fam = ""
    if not fam:
        # family 미확정 → preferred 로 통과(조립 전)
        return True
    return fam in allowed


def strategy_builder_map_snapshot() -> Dict[str, Dict[str, Any]]:
    """테스트·대시보드용 스냅샷."""
    out: Dict[str, Dict[str, Any]] = {}
    for sid, (pref, allowed) in _STRATEGY_BUILDER.items():
        out[sid] = {
            "preferred": pref,
            "allowed": sorted(allowed),
        }
    return out


def unmapped_strategies() -> Tuple[str, ...]:
    """STRATEGIES 대비 미매핑 id (회귀 테스트용)."""
    try:
        from trade.strategy.strategies import STRATEGIES
        return tuple(sorted(s for s in STRATEGIES if s not in _STRATEGY_BUILDER))
    except Exception:  # noqa: BLE001
        return ()


__all__ = [
    "BUILDER_MR",
    "BUILDER_SWEEP",
    "BUILDER_LEVEL_RETEST",
    "BUILDER_TREND_CONT",
    "BUILDER_IMPULSE",
    "BUILDER_VPVR",
    "BUILDER_OWN",
    "preferred_builder_family",
    "allowed_builder_families",
    "builder_family_allowed",
    "strategy_builder_map_snapshot",
    "unmapped_strategies",
]
