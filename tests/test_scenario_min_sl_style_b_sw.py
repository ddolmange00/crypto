"""B-SW — swing min_sl style scale pin + enter2 glue floor 분리."""
from __future__ import annotations

from trade.strategy.scenario.policy import (
    clear_scenario_calibration_cache,
    scenario_enter2_glue_floor,
    scenario_min_sl_distance,
    scenario_min_sl_pct,
    scenario_min_sl_style_scale,
)


def test_style_scale_ordering():
    clear_scenario_calibration_cache()
    assert scenario_min_sl_style_scale("scalp") <= scenario_min_sl_style_scale("day")
    assert scenario_min_sl_style_scale("day") < scenario_min_sl_style_scale("swing")


def test_min_sl_distance_swing_wider_than_scalp():
    clear_scenario_calibration_cache()
    e = 100_000.0
    d_s = scenario_min_sl_distance(e, "scalp")
    d_w = scenario_min_sl_distance(e, "swing")
    assert d_w > d_s
    assert d_w / d_s == scenario_min_sl_style_scale("swing") / scenario_min_sl_style_scale("scalp")


def test_enter2_glue_floor_ignores_style_scale():
    """B-SW residual: glue floor = base pct only — swing style 로 키우면 안 됨."""
    clear_scenario_calibration_cache()
    e = 100_000.0
    glue = scenario_enter2_glue_floor(e)
    assert glue == scenario_min_sl_pct() * e
    assert glue == scenario_min_sl_distance(e, "scalp")  # scalp scale=1.0
    assert glue < scenario_min_sl_distance(e, "swing")   # swing scale>1 이면 enter1 만 넓음
