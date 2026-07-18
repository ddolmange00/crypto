"""ConfigVenueBracketPort (I-4a) — static conservative VenueBracketPort from RuntimeConfig."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.venue_bracket import ConfigVenueBracketPort, config_bracket_version
from auto_trade.infra.config import VENUE_MAX_NOTIONAL_KEY, RuntimeConfig, RuntimeMode
from auto_trade.risk.models import VenueBracket

NOW = datetime(2026, 7, 18, 0, 0, 0, tzinfo=timezone.utc)


def _config(symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")):
    return RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=tuple(symbols))


def test_current_produces_usable_isolated_bracket() -> None:
    config = _config()
    port = ConfigVenueBracketPort(config)

    bracket = port.current("BTCUSDT", NOW)

    assert isinstance(bracket, VenueBracket)
    assert bracket.margin_mode == "isolated"
    assert bracket.symbol == "BTCUSDT"
    assert bracket.version == port.version
    assert bracket.maintenance_amount == 0.0
    # The bracket must pass the risk engine's usability gate at the same tick clock.
    assert bracket.usable(NOW, version=port.version, symbol="BTCUSDT")


def test_measured_mmr_table_and_conservative_fallback() -> None:
    port = ConfigVenueBracketPort(_config())

    assert port.current("BTCUSDT", NOW).maintenance_margin_rate == pytest.approx(0.004)
    assert port.current("SOLUSDT", NOW).maintenance_margin_rate == pytest.approx(0.010)
    # BNBUSDT has no measured row -> conservative fallback (0.01).
    assert port.current("BNBUSDT", NOW).maintenance_margin_rate == pytest.approx(0.01)


def test_version_is_deterministic_from_config() -> None:
    config = _config()
    assert ConfigVenueBracketPort(config).version == config_bracket_version(config)
    # A different config yields a different bracket version (stale claims fail closed).
    other = _config(symbols=("BTCUSDT", "ETHUSDT"))
    assert config_bracket_version(config) != config_bracket_version(other)


def test_symbol_lookup_is_case_insensitive() -> None:
    port = ConfigVenueBracketPort(_config())
    assert port.current("btcusdt", NOW).symbol == "BTCUSDT"


def test_unconfigured_symbol_fails_closed() -> None:
    port = ConfigVenueBracketPort(_config(symbols=("BTCUSDT",)))
    with pytest.raises(ValueError, match="not configured"):
        port.current("ETHUSDT", NOW)


def test_naive_now_rejected() -> None:
    port = ConfigVenueBracketPort(_config())
    with pytest.raises(ValueError, match="timezone-aware"):
        port.current("BTCUSDT", datetime(2026, 7, 18, 0, 0, 0))


def test_max_notional_dial_override_flows_through() -> None:
    dialed = RuntimeConfig(
        mode=RuntimeMode.SHADOW,
        symbols=("BTCUSDT",),
        numeric_tuning={VENUE_MAX_NOTIONAL_KEY: 250_000.0},
    )
    assert ConfigVenueBracketPort(dialed).current("BTCUSDT", NOW).max_notional == pytest.approx(
        250_000.0
    )
    # An unset dial falls back to the conservative consumer-side default (1_000_000).
    default_port = ConfigVenueBracketPort(_config(symbols=("BTCUSDT",)))
    assert default_port.current("BTCUSDT", NOW).max_notional == pytest.approx(1_000_000.0)


def test_invalid_construction_rejected() -> None:
    with pytest.raises(TypeError):
        ConfigVenueBracketPort(object())
    with pytest.raises(ValueError):
        ConfigVenueBracketPort(_config(), ttl=timedelta(seconds=0))
    with pytest.raises(ValueError):
        ConfigVenueBracketPort(_config(), max_leverage=0)
