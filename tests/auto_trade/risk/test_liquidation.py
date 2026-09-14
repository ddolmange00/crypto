from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.risk.liquidation import (
    isolated_stop_leverage_cap,
    projected_liquidation_price,
)
from auto_trade.risk.models import VenueBracket
from auto_trade.risk.units import risk_geometry
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 16, tzinfo=timezone.utc)


def _bracket() -> VenueBracket:
    return VenueBracket(
        symbol="BTCUSDT",
        version="bracket-v1",
        max_notional=1_000_000.0,
        max_leverage=20,
        maintenance_margin_rate=0.005,
        maintenance_amount=0.0,
        margin_mode="isolated",
        as_of=NOW,
        expires_at=NOW + timedelta(hours=1),
        # ADD-1 venue order grid (unused by the liquidation cap, required by the type).
        step_size=0.001,
        min_quantity=0.001,
        min_notional=5.0,
    )


@pytest.mark.parametrize("max_leverage", (0, -1, 1.5, True))
def test_liquidation_cap_rejects_non_positive_or_non_integer_leverage(max_leverage):
    result = isolated_stop_leverage_cap(
        geometry=risk_geometry(entry_price=100.0, stop_price=98.0, side=Side.LONG),
        bracket=_bracket(),
        max_leverage=max_leverage,
        notional_cap=1_000.0,
        available_margin_cash=100.0,
        liquidation_buffer_fraction=0.01,
    )

    assert result == 0


@pytest.mark.parametrize("buffer_fraction", (-0.01, float("nan"), float("inf"), 1.01))
def test_liquidation_cap_rejects_buffer_outside_unit_interval(buffer_fraction):
    result = isolated_stop_leverage_cap(
        geometry=risk_geometry(entry_price=100.0, stop_price=98.0, side=Side.LONG),
        bracket=_bracket(),
        max_leverage=10,
        notional_cap=1_000.0,
        available_margin_cash=100.0,
        liquidation_buffer_fraction=buffer_fraction,
    )

    assert result == 0


# ============ projected_liquidation_price (08 manage guard, slice 42h) ============


def test_projected_liquidation_price_long_sits_below_entry():
    # 10x isolated long: margin = qty*entry/10. Liquidation is below entry, above zero.
    liq = projected_liquidation_price(
        side=Side.LONG, entry_price=100.0, quantity=1.0, margin=10.0, bracket_mmr=0.005
    )
    assert 0 < liq < 100.0
    # Closed-form: (qE - m) / (q(1 - mmr)) = (100 - 10) / 0.995.
    assert liq == pytest.approx(90.0 / 0.995)


def test_projected_liquidation_price_short_is_the_long_mirror():
    # SHORT liquidation sits above entry: (m + qE) / (q(1 + mmr)).
    liq = projected_liquidation_price(
        side=Side.SHORT, entry_price=100.0, quantity=1.0, margin=10.0, bracket_mmr=0.005
    )
    assert liq > 100.0
    assert liq == pytest.approx(110.0 / 1.005)


def test_projected_liquidation_price_moves_toward_entry_as_leverage_rises():
    # Higher leverage (smaller margin) => liquidation closer to entry (a tighter guard).
    low_lev = projected_liquidation_price(
        side=Side.LONG, entry_price=100.0, quantity=1.0, margin=50.0, bracket_mmr=0.005
    )
    high_lev = projected_liquidation_price(
        side=Side.LONG, entry_price=100.0, quantity=1.0, margin=5.0, bracket_mmr=0.005
    )
    assert low_lev < high_lev < 100.0


@pytest.mark.parametrize(
    "kwargs",
    (
        {"entry_price": 0.0},
        {"quantity": 0.0},
        {"margin": -1.0},
        {"bracket_mmr": 1.0},
        {"bracket_mmr": float("nan")},
    ),
)
def test_projected_liquidation_price_rejects_malformed_inputs(kwargs):
    base = dict(
        side=Side.LONG, entry_price=100.0, quantity=1.0, margin=10.0, bracket_mmr=0.005
    )
    base.update(kwargs)
    with pytest.raises(ValueError):
        projected_liquidation_price(**base)
