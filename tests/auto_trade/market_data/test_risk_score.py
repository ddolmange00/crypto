"""B4 continuous US-macro risk-score synthesizer (observe/risk_score.py).

Locks the sign contract (risk-on positive / risk-off negative), the change-rate-only transform
(VIXY contango — no level threshold), the missing=neutral drop (DEAD/DEGRADED/non-finite excluded,
never fail-open), the None-when-no-ETF total absence, the [-1,1] bound, the config from_tuning dials,
and macro_side_bias favorable/adverse/neutral for LONG and SHORT.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.market_data.market_context import MacroField, UsMarketContext
from auto_trade.market_data.risk_score import (
    RiskScoreConfig,
    macro_side_bias,
    synthesize_risk_score,
)
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState

NOW = datetime(2026, 7, 22, 15, 0, tzinfo=timezone.utc)


def _etf(name: str, change_pct, freshness=MacroFreshness.FRESH) -> MacroField:
    return MacroField(
        name=name,
        kind="etf",
        value=100.0,
        event_time=NOW,
        freshness=freshness,
        change_pct=change_pct,
        prev_close=100.0,
    )


def _us(fields) -> UsMarketContext:
    return UsMarketContext(
        resolved_at=NOW, session_state=UsSessionState.REGULAR, fields={f.name: f for f in fields}
    )


# -------------------------------------------------------------------- absence


def test_none_us_market_returns_none() -> None:
    assert synthesize_risk_score(None) is None


def test_no_usable_etf_field_returns_none() -> None:
    # A FRED level field carries no change_pct -> not weighted; a DEAD ETF is dropped. Nothing usable.
    fred = MacroField(name="DGS10", kind="fred", value=4.5, event_time=NOW, freshness=MacroFreshness.FRESH)
    dead = _etf("SPY", 1.0, freshness=MacroFreshness.DEAD)
    assert synthesize_risk_score(_us([fred, dead])) is None


def test_non_finite_change_pct_field_is_dropped() -> None:
    assert synthesize_risk_score(_us([_etf("SPY", float("nan"))])) is None
    assert synthesize_risk_score(_us([_etf("SPY", None)])) is None


# ------------------------------------------------------------------- sign map


def test_equity_up_is_risk_on_positive() -> None:
    assert synthesize_risk_score(_us([_etf("SPY", 1.5)])) > 0
    assert synthesize_risk_score(_us([_etf("QQQ", 1.5)])) > 0


def test_equity_down_is_risk_off_negative() -> None:
    assert synthesize_risk_score(_us([_etf("SPY", -1.5)])) < 0


def test_dollar_up_is_risk_off_negative() -> None:
    # UUP (dollar) strength = crypto-weak prior -> negative contribution.
    assert synthesize_risk_score(_us([_etf("UUP", 1.0)])) < 0


def test_vix_up_is_risk_off_negative() -> None:
    # VIXY up = fear up = risk-off. Uses CHANGE (contango-safe), not level.
    assert synthesize_risk_score(_us([_etf("VIXY", 5.0)])) < 0


def test_tlt_up_is_mild_risk_on_positive() -> None:
    # TLT up = yields down = mild risk-on (smallest, most-uncertain weight, but the doc'd sign).
    assert synthesize_risk_score(_us([_etf("TLT", 1.0)])) > 0


def test_coherent_risk_on_day_is_strongly_positive() -> None:
    # Equity up, dollar down, VIX down, yields down (TLT up) all agree risk-on.
    score = synthesize_risk_score(
        _us([_etf("SPY", 1.0), _etf("QQQ", 1.3), _etf("UUP", -0.4), _etf("VIXY", -5.0), _etf("TLT", 0.8)])
    )
    assert score is not None and score > 0.5


# ------------------------------------------------------------------- bound + drop


def test_score_is_bounded_to_unit_interval() -> None:
    extreme = _us([_etf("SPY", 999.0), _etf("QQQ", 999.0), _etf("TLT", 999.0)])
    score = synthesize_risk_score(extreme)
    assert score is not None and -1.0 <= score <= 1.0


def test_dead_field_excluded_absent_is_neutral_not_failopen() -> None:
    # A DEAD bearish VIXY must not flip a bullish equity read: it is dropped (absent=neutral), so the
    # remaining bullish SPY read stays positive rather than being cancelled by a fabricated fear read.
    fields = [_etf("SPY", 1.0), _etf("VIXY", 20.0, freshness=MacroFreshness.DEAD)]
    score = synthesize_risk_score(_us(fields))
    assert score is not None and score > 0


def test_change_rate_not_level_no_threshold_step() -> None:
    # Two nearby VIXY changes produce nearby (continuous) scores — no discrete level breaker.
    a = synthesize_risk_score(_us([_etf("VIXY", 2.0)]))
    b = synthesize_risk_score(_us([_etf("VIXY", 2.1)]))
    assert a is not None and b is not None
    assert abs(a - b) < 0.05  # smooth, not a step at any level.


# ------------------------------------------------------------------- config


def test_from_tuning_defaults_to_priors_when_empty() -> None:
    assert RiskScoreConfig.from_tuning(None) == RiskScoreConfig()
    assert RiskScoreConfig.from_tuning({}) == RiskScoreConfig()


def test_from_tuning_overrides_weight_dial() -> None:
    cfg = RiskScoreConfig.from_tuning({"macro.risk_weight_spy": 0.5})
    assert cfg.weight_spy == 0.5


def test_config_rejects_out_of_range_weight() -> None:
    with pytest.raises(ValueError):
        RiskScoreConfig(weight_spy=1.5)


def test_config_rejects_positive_hold_floor() -> None:
    with pytest.raises(ValueError):
        RiskScoreConfig(hold_floor_r=0.5)  # floor must be at/below breakeven ([-1, 0]).


# ------------------------------------------------------------------- side bias


def test_side_bias_none_or_neutral_is_zero() -> None:
    cfg = RiskScoreConfig()
    assert macro_side_bias(None, True, cfg) == 0
    assert macro_side_bias(0.0, True, cfg) == 0  # inside deadband
    assert macro_side_bias(cfg.neutral_band / 2, False, cfg) == 0


def test_side_bias_long_favorable_on_risk_on() -> None:
    cfg = RiskScoreConfig()
    assert macro_side_bias(0.5, True, cfg) == 1  # LONG + risk-on = favorable
    assert macro_side_bias(-0.5, True, cfg) == -1  # LONG + risk-off = adverse


def test_side_bias_short_favorable_on_risk_off() -> None:
    cfg = RiskScoreConfig()
    assert macro_side_bias(-0.5, False, cfg) == 1  # SHORT + risk-off = favorable
    assert macro_side_bias(0.5, False, cfg) == -1  # SHORT + risk-on = adverse
