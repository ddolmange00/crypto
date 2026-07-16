from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.risk.liquidation import isolated_stop_leverage_cap
from auto_trade.risk.models import VenueBracket
from auto_trade.risk.units import risk_geometry
from auto_trade.strategy.models import Side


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
