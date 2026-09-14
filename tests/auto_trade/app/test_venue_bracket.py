"""ConfigVenueBracketPort (I-4a) — static conservative VenueBracketPort from RuntimeConfig."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.venue_bracket import ConfigVenueBracketPort, config_bracket_version
from auto_trade.storage.config import VENUE_MAX_NOTIONAL_KEY, RuntimeConfig, RuntimeMode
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


# ══════════ ADD-1: the venue ORDER QUANTITY filters on the bracket ══════════
#
# Before ADD-1 the runtime had no exchange quantity filter at all, so a size the venue would reject
# still became a reservation and an order (the $0.16 / $0.003 adds in the 2026-07-26 ledger). The
# filters ride the bracket because it is already the per-symbol venue-fact carrier threaded into both
# risk-increasing lanes; unlike the leverage bracket they have a REAL public source
# (``/fapi/v1/exchangeInfo``), so the primary is a live fetch and the measured table is the fallback.


def _exchange_info_body(rows) -> str:
    import json

    return json.dumps({"symbols": rows})


def _row(symbol, *, step="0.001", min_qty="0.001", notional="50", market_step=None, tick=None):
    filters = [
        {"filterType": "LOT_SIZE", "stepSize": step, "minQty": min_qty},
        {
            "filterType": "MARKET_LOT_SIZE",
            "stepSize": market_step or step,
            "minQty": min_qty,
        },
        {"filterType": "MIN_NOTIONAL", "notional": notional},
    ]
    if tick is not None:
        filters.append({"filterType": "PRICE_FILTER", "tickSize": tick})
    return {"symbol": symbol, "status": "TRADING", "filters": filters}


class _FakeTransport:
    """Minimal ``PublicRestTransport``: one canned body, or an exception / non-200 on demand."""

    def __init__(self, body=None, *, status=200, raises=None):
        self.body = body
        self.status = status
        self.raises = raises
        self.requests = []

    def fetch(self, request):
        from auto_trade.market_data.sources.base import TransportResponse

        self.requests.append(request)
        if self.raises is not None:
            raise self.raises
        return TransportResponse(
            status_code=self.status,
            body=self.body or "",
            headers=(),
            received_time=NOW,
            received_monotonic=1.0,
        )


def test_the_bracket_carries_the_measured_filters_with_headroom_without_a_fetch() -> None:
    """FIX-B: a FALLBACK row is served with its minimums biased UP (a snapshot is not a bound).

    The measured 2026-07-27 values are per-symbol (BTC minNotional 50 / ETH 20 / DOGE 5 on a 1-unit
    step — NOT the flat "5.0 everywhere" of the retired V2 table), and each is doubled because the
    venue may have RAISED a minimum since that read. The step is NOT doubled (a grid is not a
    threshold — see ``_FALLBACK_MINIMUM_HEADROOM``).
    """
    from auto_trade.app.venue_bracket import ConfigVenueBracketPort as _Port

    port = _Port(_config(symbols=("BTCUSDT", "ETHUSDT", "DOGEUSDT")))
    btc = port.current("BTCUSDT", NOW)
    assert (btc.step_size, btc.min_quantity, btc.min_notional) == (0.001, 0.002, 100.0)
    assert port.current("ETHUSDT", NOW).min_notional == pytest.approx(40.0)
    doge = port.current("DOGEUSDT", NOW)
    assert (doge.step_size, doge.min_quantity, doge.min_notional) == (1.0, 2.0, 10.0)


def test_a_fetched_row_is_used_verbatim_with_no_headroom() -> None:
    """The headroom is a STALENESS bias, so it must not touch the venue's current truth."""
    from auto_trade.app.venue_bracket import (
        VenueQuantityFilter,
        resolve_venue_quantity_filters,
    )

    live = VenueQuantityFilter(step_size=0.001, min_quantity=0.001, min_notional=50.0)
    resolved = resolve_venue_quantity_filters(("BTCUSDT",), {"BTCUSDT": live})
    assert resolved["BTCUSDT"] == live


def test_a_live_exchange_info_fetch_wins_over_the_measured_snapshot() -> None:
    from auto_trade.app.venue_bracket import (
        EXCHANGE_INFO_PATH,
        ConfigVenueBracketPort as _Port,
        fetch_venue_quantity_filters,
    )

    transport = _FakeTransport(
        _exchange_info_body([_row("BTCUSDT", step="0.01", min_qty="0.02", notional="120")])
    )
    fetched = fetch_venue_quantity_filters(transport, ("BTCUSDT",))
    assert set(fetched) == {"BTCUSDT"}
    # ONE credential-free public GET on the allowlisted metadata path.
    assert len(transport.requests) == 1
    assert transport.requests[0].method == "GET"
    assert transport.requests[0].url.endswith(EXCHANGE_INFO_PATH)

    port = _Port(_config(symbols=("BTCUSDT",)), quantity_filters=fetched)
    bracket = port.current("BTCUSDT", NOW)
    assert (bracket.step_size, bracket.min_quantity, bracket.min_notional) == (0.01, 0.02, 120.0)


def test_the_market_lot_filter_is_taken_conservatively() -> None:
    from auto_trade.app.venue_bracket import parse_venue_quantity_filters
    import json

    payload = json.loads(
        _exchange_info_body(
            [_row("BTCUSDT", step="0.001", min_qty="0.001", market_step="0.01")]
        )
    )
    parsed = parse_venue_quantity_filters(payload, ("BTCUSDT",))
    # MARKET_LOT_SIZE is coarser -> the coarser grid wins, so one filter set is valid for BOTH order
    # kinds (the lanes submit MARKET today and may submit a resting LIMIT later).
    assert parsed["BTCUSDT"].step_size == pytest.approx(0.01)


def test_a_partial_exchange_info_row_is_dropped_rather_than_half_trusted() -> None:
    from auto_trade.app.venue_bracket import parse_venue_quantity_filters
    import json

    payload = json.loads(
        _exchange_info_body(
            [
                {
                    "symbol": "BTCUSDT",
                    "filters": [{"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"}],
                }
            ]
        )
    )
    # No MIN_NOTIONAL -> the row is incomplete, so it is DROPPED (the caller then uses the measured
    # row). Mixing a live step with a guessed minimum would be worse than using the whole snapshot.
    assert parse_venue_quantity_filters(payload, ("BTCUSDT",)) == {}


@pytest.mark.parametrize(
    "transport",
    [
        _FakeTransport(raises=ConnectionError("no network")),
        _FakeTransport("{}", status=503),
        _FakeTransport("not json"),
        _FakeTransport('{"symbols": "malformed"}'),
    ],
)
def test_every_fetch_failure_degrades_to_the_measured_fallback(transport) -> None:
    from auto_trade.app.venue_bracket import (
        ConfigVenueBracketPort as _Port,
        fetch_venue_quantity_filters,
    )

    # A metadata read must never abort the boot — it returns empty and the port falls back per symbol.
    assert fetch_venue_quantity_filters(transport, ("BTCUSDT",)) == {}
    port = _Port(
        _config(symbols=("BTCUSDT",)),
        quantity_filters=fetch_venue_quantity_filters(transport, ("BTCUSDT",)),
    )
    # The fallback row, biased up (FIX-B) — a failed metadata read must not leave the filter flat.
    assert port.current("BTCUSDT", NOW).min_notional == pytest.approx(100.0)


def test_resolution_is_per_symbol_not_all_or_nothing() -> None:
    from auto_trade.app.venue_bracket import (
        VenueQuantityFilter,
        resolve_venue_quantity_filters,
    )

    live = {"BTCUSDT": VenueQuantityFilter(step_size=0.01, min_quantity=0.02, min_notional=120.0)}
    resolved = resolve_venue_quantity_filters(("BTCUSDT", "ETHUSDT"), live)
    assert resolved["BTCUSDT"].min_notional == pytest.approx(120.0)   # live, verbatim
    assert resolved["ETHUSDT"].min_notional == pytest.approx(40.0)    # measured fallback x2 (FIX-B)


def test_an_unlisted_symbol_gets_the_conservative_unlisted_row() -> None:
    from auto_trade.app.venue_bracket import resolve_venue_quantity_filters

    # A symbol with neither a fetched nor a measured row must be UNDER-permitted, never
    # dust-permitted: the strictest observed grid + the largest observed minimum.
    resolved = resolve_venue_quantity_filters(("SUIUSDT",))
    row = resolved["SUIUSDT"]
    # The envelope (max step 1.0 = DOGE, max minQty 1.0 = DOGE, max minNotional 50 = BTC) with the
    # same FIX-B headroom: an unlisted symbol is MORE unknown than a stale-known one, not less.
    assert (row.step_size, row.min_quantity, row.min_notional) == (1.0, 2.0, 100.0)


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan")])
def test_a_corrupt_quantity_filter_fails_loud(bad) -> None:
    from auto_trade.app.venue_bracket import VenueQuantityFilter

    with pytest.raises(ValueError):
        VenueQuantityFilter(step_size=bad, min_quantity=0.001, min_notional=5.0)


def test_the_unlisted_envelope_really_is_the_maximum_of_the_measured_table() -> None:
    """The envelope claim is ASSERTED, not just commented (a stale comment would be a false document).

    If a future measured row exceeds any axis, this fails and forces the envelope to be re-derived
    rather than silently becoming permissive for unlisted symbols.
    """
    from auto_trade.app.venue_bracket import (
        _MEASURED_QUANTITY_FILTERS,
        _UNLISTED_SYMBOL_FILTER,
    )

    rows = list(_MEASURED_QUANTITY_FILTERS.values())
    assert _UNLISTED_SYMBOL_FILTER.step_size == max(r.step_size for r in rows)
    assert _UNLISTED_SYMBOL_FILTER.min_quantity == max(r.min_quantity for r in rows)
    assert _UNLISTED_SYMBOL_FILTER.min_notional == max(r.min_notional for r in rows)


def test_falling_back_is_reported_never_silent(caplog) -> None:
    """§3-O②: a silent fallback is a false normal — the operator must see the biased metadata."""
    import logging

    from auto_trade.app.venue_bracket import resolve_venue_quantity_filters

    with caplog.at_level(logging.WARNING, logger="auto_trade.app.venue_bracket"):
        resolve_venue_quantity_filters(("BTCUSDT", "ETHUSDT"))
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "FELL BACK" in messages
    assert "BTCUSDT" in messages and "ETHUSDT" in messages


def test_a_fully_fetched_book_logs_no_fallback_warning(caplog) -> None:
    import logging

    from auto_trade.app.venue_bracket import (
        VenueQuantityFilter,
        resolve_venue_quantity_filters,
    )

    live = {"BTCUSDT": VenueQuantityFilter(step_size=0.001, min_quantity=0.001, min_notional=50.0)}
    with caplog.at_level(logging.WARNING, logger="auto_trade.app.venue_bracket"):
        resolve_venue_quantity_filters(("BTCUSDT",), live)
    assert "FELL BACK" not in " ".join(r.getMessage() for r in caplog.records)


# ══════════ D-6: the PRICE grid the same exchangeInfo row already carried ══════════


def test_price_filter_tick_size_is_parsed_per_symbol() -> None:
    # The only tick reference in the tree was LevelConfig.tick_size — ONE hardcoded 0.01 for every
    # symbol. The real values span three orders of magnitude and the venue publishes them in the
    # row we already fetch, so per-symbol parsing is the point: a single shared value would be
    # wrong for five of six core symbols.
    import json

    from auto_trade.app.venue_bracket import parse_venue_quantity_filters

    payload = json.loads(
        _exchange_info_body(
            [
                _row("BTCUSDT", tick="0.10"),
                _row("XRPUSDT", step="0.1", min_qty="0.1", notional="5", tick="0.0001"),
            ]
        )
    )
    parsed = parse_venue_quantity_filters(payload, ("BTCUSDT", "XRPUSDT"))

    assert parsed["BTCUSDT"].tick_size == pytest.approx(0.1)
    assert parsed["XRPUSDT"].tick_size == pytest.approx(0.0001)


def test_a_row_without_a_price_filter_is_still_a_usable_quantity_row() -> None:
    # THE regression this fix must not cause: making tick_size part of the completeness test would
    # newly DROP rows the resolver accepts today and push those symbols onto the biased fallback —
    # a data-collection improvement degrading live sizing.
    import json

    from auto_trade.app.venue_bracket import parse_venue_quantity_filters

    payload = json.loads(_exchange_info_body([_row("BTCUSDT")]))  # no PRICE_FILTER
    parsed = parse_venue_quantity_filters(payload, ("BTCUSDT",))

    assert parsed["BTCUSDT"].step_size == pytest.approx(0.001)
    assert parsed["BTCUSDT"].min_notional == pytest.approx(50.0)
    # None means "the venue did not publish a usable tick", never "the tick is 1.0".
    assert parsed["BTCUSDT"].tick_size is None


@pytest.mark.parametrize("bad_tick", ["0", "-0.1", "abc", "NaN"])
def test_a_malformed_tick_is_absent_rather_than_trusted(bad_tick) -> None:
    import json

    from auto_trade.app.venue_bracket import parse_venue_quantity_filters

    payload = json.loads(_exchange_info_body([_row("BTCUSDT", tick=bad_tick)]))
    parsed = parse_venue_quantity_filters(payload, ("BTCUSDT",))

    assert parsed["BTCUSDT"].tick_size is None
    assert parsed["BTCUSDT"].step_size == pytest.approx(0.001)  # row still usable


def test_tick_size_survives_resolution_and_is_not_scaled_by_fallback_headroom() -> None:
    # A tick is a GRID, not a threshold — the same argument that keeps step_size unmultiplied.
    from auto_trade.app.venue_bracket import (
        VenueQuantityFilter,
        resolve_venue_quantity_filters,
    )

    live = {
        "BTCUSDT": VenueQuantityFilter(
            step_size=0.001, min_quantity=0.001, min_notional=50.0, tick_size=0.1
        )
    }
    resolved = resolve_venue_quantity_filters(("BTCUSDT", "ETHUSDT"), live)

    assert resolved["BTCUSDT"].tick_size == pytest.approx(0.1)  # live row verbatim
    # The 2026-07-27 measured snapshot recorded no tick, so the fallback row must say "unknown"
    # rather than invent one.
    assert resolved["ETHUSDT"].tick_size is None
    assert resolved["ETHUSDT"].min_notional == pytest.approx(40.0)  # headroom still applied


def test_a_non_positive_tick_is_rejected_at_construction() -> None:
    from auto_trade.app.venue_bracket import VenueQuantityFilter

    with pytest.raises(ValueError, match="tick_size"):
        VenueQuantityFilter(
            step_size=0.001, min_quantity=0.001, min_notional=5.0, tick_size=0.0
        )
