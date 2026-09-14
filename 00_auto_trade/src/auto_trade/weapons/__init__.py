"""``auto_trade.weapons.<id>`` 는 ``auto_trade.strategies.<family>/<id>`` 로 옮겼다 (R1).

무기별로 F1 ``family_id`` 폴더가 달라 접두어 하나로 접히지 않는다 — 무기 id →
새 패키지 이름을 명시적으로 건다. 돌려주는 객체는 새 패키지와 **동일**하다.
"""

# R1 (2026-09-14): 옛 경로 호환 shim — 한 릴리스 유지 후 제거한다.
from auto_trade._legacy_paths import alias_children

WEAPON_PACKAGES = {
    "A5_htf_day_pullback": "auto_trade.strategies.trend_resume.A5_htf_day_pullback",
    "A6_breakdown_short_swing": "auto_trade.strategies.trend_resume.A6_breakdown_short_swing",
    "A_pullback_swing": "auto_trade.strategies.trend_resume.A_pullback_swing",
    "BM1_momentum_burst_scalp": "auto_trade.strategies.breakout.BM1_momentum_burst_scalp",
    "BM2_vol_contraction_scalp": "auto_trade.strategies.breakout.BM2_vol_contraction_scalp",
    "BM3_day5m_transition_day": "auto_trade.strategies.breakout.BM3_day5m_transition_day",
    "B_breakout_day": "auto_trade.strategies.breakout.B_breakout_day",
    "C1_topping_reversal_swing": "auto_trade.strategies.breakout.C1_topping_reversal_swing",
    "C2_bear_continuation_swing": "auto_trade.strategies.trend_resume.C2_bear_continuation_swing",
    "L1_fvg_reclaim_day": "auto_trade.strategies.failed_auction.L1_fvg_reclaim_day",
    "L2_naked_poc_magnet_scalp": "auto_trade.strategies.mean_reversion.L2_naked_poc_magnet_scalp",
    "L3_trendline_bounce_day": "auto_trade.strategies.trend_resume.L3_trendline_bounce_day",
    "L4_scalp3m_mr_scalp": "auto_trade.strategies.mean_reversion.L4_scalp3m_mr_scalp",
    "RF1_band_fade_scalp": "auto_trade.strategies.mean_reversion.RF1_band_fade_scalp",
    "RF3_crowd_fade_scalp": "auto_trade.strategies.crowding.RF3_crowd_fade_scalp",
    "RF4_funding_fade_scalp": "auto_trade.strategies.crowding.RF4_funding_fade_scalp",
    "RF6_lsr_flat_funding_scalp": "auto_trade.strategies.crowding.RF6_lsr_flat_funding_scalp",
    "R_gex_reversal_scalp": "auto_trade.strategies.mean_reversion.R_gex_reversal_scalp",
    "S_sweep_reversal_swing": "auto_trade.strategies.failed_auction.S_sweep_reversal_swing",
}

alias_children(__name__, WEAPON_PACKAGES)
