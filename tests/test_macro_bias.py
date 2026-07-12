"""Unit tests for trade.observe.macro_bias.compute_macro_bias."""

from __future__ import annotations

from typing import Optional

import pytest

from trade.observe.macro_bias import _FredClient, compute_macro_bias


class _FakeFred:
    def __init__(self, pct: Optional[float] = None) -> None:
        self.pct = pct
        self.calls = 0

    def latest_series_pct_change(self, series_id, lookback=6):
        self.calls += 1
        return self.pct


# ----------------------------------------------------------------------
# Risk regime
# ----------------------------------------------------------------------

def test_risk_regime_off_when_vix_elevated():
    fred = _FakeFred(pct=0.0)
    result = compute_macro_bias(
        indices_override={"vix_level": 28.0, "sp500_change_pct": -0.3, "dollar_index_change_pct": 0.1},
        fred_client=fred,
    )
    assert result["risk_regime"] == "OFF"
    assert any("VIX" in r for r in result["reasons"])


def test_risk_regime_off_when_spx_deeply_red():
    fred = _FakeFred(pct=0.0)
    result = compute_macro_bias(
        indices_override={"vix_level": 18.0, "sp500_change_pct": -1.5, "dollar_index_change_pct": 0.0},
        fred_client=fred,
    )
    assert result["risk_regime"] == "OFF"


def test_risk_regime_on_when_spx_up_and_vix_low(monkeypatch):
    # deribit skew 는 compute_macro_bias 내부 live 호출 → fearful 시장(skew>15)이면 ON→NEUTRAL
    # 강등되어 flaky. test 는 indices/fred 만 통제하므로 skew 도 None 으로 고정(deterministic).
    monkeypatch.setattr(
        "trade.observe.scanner.deribit_skew_client.DeribitSkewClient.get_skew",
        lambda self, sym: None,
    )
    fred = _FakeFred(pct=0.0)
    result = compute_macro_bias(
        indices_override={"vix_level": 14.0, "sp500_change_pct": 0.8, "dollar_index_change_pct": -0.1},
        fred_client=fred,
    )
    assert result["risk_regime"] == "ON"


def test_risk_regime_neutral_default():
    fred = _FakeFred(pct=0.0)
    result = compute_macro_bias(
        indices_override={"vix_level": 19.0, "sp500_change_pct": 0.1, "dollar_index_change_pct": 0.0},
        fred_client=fred,
    )
    assert result["risk_regime"] == "NEUTRAL"


def test_strong_dxy_blocks_risk_on_to_neutral():
    fred = _FakeFred(pct=0.0)
    # SPX up + VIX low would be ON, but strong DXY downgrades to NEUTRAL.
    result = compute_macro_bias(
        indices_override={"vix_level": 14.0, "sp500_change_pct": 0.8, "dollar_index_change_pct": 0.6},
        fred_client=fred,
    )
    assert result["risk_regime"] == "NEUTRAL"


# ----------------------------------------------------------------------
# DXY / yield pressures
# ----------------------------------------------------------------------

def test_dxy_pressure_strong_dollar():
    fred = _FakeFred(pct=0.0)
    result = compute_macro_bias(
        indices_override={"vix_level": 18.0, "sp500_change_pct": 0.0, "dollar_index_change_pct": 0.5},
        fred_client=fred,
    )
    assert result["dxy_pressure"] == "STRONG_DOLLAR"


def test_dxy_pressure_weak_dollar():
    fred = _FakeFred(pct=0.0)
    result = compute_macro_bias(
        indices_override={"vix_level": 18.0, "sp500_change_pct": 0.0, "dollar_index_change_pct": -0.6},
        fred_client=fred,
    )
    assert result["dxy_pressure"] == "WEAK_DOLLAR"


def test_yield_pressure_rising_via_fred():
    fred = _FakeFred(pct=7.5)  # >+5%
    result = compute_macro_bias(
        indices_override={"vix_level": 18.0, "sp500_change_pct": 0.0, "dollar_index_change_pct": 0.0},
        fred_client=fred,
    )
    assert result["yield_pressure"] == "RISING"
    assert result["yield_5d_change_pct"] == 7.5
    assert fred.calls == 1


def test_yield_pressure_falling_via_fred():
    fred = _FakeFred(pct=-6.0)
    result = compute_macro_bias(
        indices_override={"vix_level": 18.0, "sp500_change_pct": 0.0, "dollar_index_change_pct": 0.0},
        fred_client=fred,
    )
    assert result["yield_pressure"] == "FALLING"


def test_yield_pressure_neutral_when_no_fred_key():
    # _FakeFred returns None when pct is None
    fred = _FakeFred(pct=None)
    result = compute_macro_bias(
        indices_override={"vix_level": 18.0, "sp500_change_pct": 0.0, "dollar_index_change_pct": 0.0},
        fred_client=fred,
    )
    assert result["yield_pressure"] == "NEUTRAL"
    assert result["yield_5d_change_pct"] is None


# ----------------------------------------------------------------------
# Degraded path
# ----------------------------------------------------------------------

def test_empty_indices_override_returns_neutral_block():
    fred = _FakeFred(pct=None)
    result = compute_macro_bias(indices_override={}, fred_client=fred)
    assert result["risk_regime"] == "NEUTRAL"
    assert result["dxy_pressure"] == "NEUTRAL"
    assert result["yield_pressure"] == "NEUTRAL"
    assert result["vix_level"] is None


def test_nan_and_inf_in_indices_are_rejected():
    fred = _FakeFred(pct=None)
    result = compute_macro_bias(
        indices_override={"vix_level": float("nan"), "sp500_change_pct": float("inf"), "dollar_index_change_pct": "garbage"},
        fred_client=fred,
    )
    assert result["vix_level"] is None
    assert result["spx_change_pct"] is None
    assert result["dxy_change_pct"] is None
    assert result["risk_regime"] == "NEUTRAL"
