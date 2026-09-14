"""Deribit chain parse layer: real-shape payloads, join discipline, skip vs fail-loud.

The JSON bodies below are trimmed VERBATIM field sets from the live public endpoints (probed
2026-07-26), so a vendor field rename fails here instead of silently thinning the profile.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from auto_trade.storage.deribit_endpoints import (
    BOOK_SUMMARY_PATH,
    INDEX_PRICE_PATH,
    INSTRUMENTS_PATH,
)
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse
from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource
from auto_trade.market_data.sources.macro_sources import MacroFetchError


NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)
EXPIRY_MS = 1785052800000  # 2026-07-26 08:00Z — a real Deribit expiry stamp
STAMP_MS = 1785048443333  # a real book-summary creation_timestamp


def _expiry(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


_INDEX = {"jsonrpc": "2.0", "result": {"index_price": 64340.63, "estimated_delivery_price": 64340.63}}

_INSTRUMENTS = {
    "jsonrpc": "2.0",
    "result": [
        {
            "instrument_name": "BTC-26JUL26-58000-C",
            "kind": "option",
            "option_type": "call",
            "strike": 58000.0,
            "expiration_timestamp": EXPIRY_MS,
            "contract_size": 1.0,
            "is_active": True,
        },
        {
            "instrument_name": "BTC-26JUL26-58000-P",
            "kind": "option",
            "option_type": "put",
            "strike": 58000.0,
            "expiration_timestamp": EXPIRY_MS,
            "contract_size": 1.0,
            "is_active": True,
        },
        {
            "instrument_name": "BTC-28AUG26-59000-P",
            "kind": "option",
            "option_type": "put",
            "strike": 59000.0,
            "expiration_timestamp": EXPIRY_MS + 33 * 86400_000,
            "contract_size": 1.0,
            "is_active": True,
        },
    ],
}

_BOOK_SUMMARY = {
    "jsonrpc": "2.0",
    "result": [
        {
            "instrument_name": "BTC-26JUL26-58000-C",
            "open_interest": 120.0,
            "mark_iv": 39.7,
            "underlying_price": 64566.4,
            "interest_rate": 0.0,
            "creation_timestamp": STAMP_MS,
            "mark_price": 0.014,
        },
        {
            "instrument_name": "BTC-26JUL26-58000-P",
            "open_interest": 80.0,
            "mark_iv": 41.2,
            "underlying_price": 64566.4,
            "interest_rate": 0.0,
            "creation_timestamp": STAMP_MS - 1000,
            "mark_price": 0.011,
        },
        {
            "instrument_name": "BTC-28AUG26-59000-P",
            "open_interest": 822.0,
            "mark_iv": 39.7,
            "underlying_price": 64890.1,
            "interest_rate": 0.0,
            "creation_timestamp": STAMP_MS - 5000,
            "mark_price": 0.0148,
        },
    ],
}


class _FakeTransport:
    """Serves each allowlisted path from a canned payload, and records what was requested."""

    def __init__(self, *, index=None, instruments=None, book=None, status=200) -> None:
        self._bodies = {
            INDEX_PRICE_PATH: index if index is not None else _INDEX,
            INSTRUMENTS_PATH: instruments if instruments is not None else _INSTRUMENTS,
            BOOK_SUMMARY_PATH: book if book is not None else _BOOK_SUMMARY,
        }
        self._status = status
        self.requests = []

    def fetch(self, request) -> TransportResponse:
        self.requests.append((request.path, dict(request.params)))
        body = self._bodies[request.path]
        return TransportResponse(
            status_code=self._status,
            body=body if isinstance(body, str) else json.dumps(body),
            headers=(),
            received_time=NOW,
            received_monotonic=1.0,
        )


def test_chain_joins_geometry_to_quotes_and_converts_units() -> None:
    transport = _FakeTransport()
    fetched = DeribitOptionChainSource(transport).fetch_chain("btc")
    chain = fetched.chain
    assert chain.currency == "BTC"
    assert chain.spot == pytest.approx(64340.63)
    assert fetched.skipped_rows == 0
    assert len(chain.quotes) == 3
    call = next(q for q in chain.quotes if q.instrument_name.endswith("58000-C"))
    assert call.option_type == "call"
    assert call.strike == pytest.approx(58000.0)
    assert call.expiry == _expiry(EXPIRY_MS)
    assert call.open_interest == pytest.approx(120.0)
    assert call.contract_size == pytest.approx(1.0)
    # mark_iv arrives in PERCENT and must be stored as a decimal for the gamma math.
    assert call.implied_vol == pytest.approx(0.397)
    # The expiry's own forward, not the spot index.
    assert call.forward_price == pytest.approx(64566.4)
    # The chain stamp is the NEWEST quote timestamp (the liveness coordinate).
    assert chain.snapshot_at == datetime.fromtimestamp(STAMP_MS / 1000.0, tz=timezone.utc)


def test_only_allowlisted_public_paths_are_requested() -> None:
    transport = _FakeTransport()
    DeribitOptionChainSource(transport).fetch_chain("BTC")
    paths = [path for path, _params in transport.requests]
    assert set(paths) == {INDEX_PRICE_PATH, INSTRUMENTS_PATH, BOOK_SUMMARY_PATH}
    for _path, params in transport.requests:
        assert "api_key" not in params and "signature" not in params


def test_a_quote_without_instrument_geometry_is_skipped_not_guessed() -> None:
    book = {
        "jsonrpc": "2.0",
        "result": _BOOK_SUMMARY["result"]
        + [
            {
                "instrument_name": "BTC-99DEC99-1-C",  # not in get_instruments
                "open_interest": 5.0,
                "mark_iv": 50.0,
                "underlying_price": 64000.0,
                "creation_timestamp": STAMP_MS,
            }
        ],
    }
    fetched = DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")
    assert len(fetched.chain.quotes) == 3
    assert fetched.skipped_rows == 1
    # Classified as UNJOINED (an expiry-roll artefact), not as malformed data.
    assert fetched.unjoined_rows == 1
    assert all("99DEC99" not in q.instrument_name for q in fetched.chain.quotes)


@pytest.mark.parametrize(
    "bad_row",
    [
        {"instrument_name": "BTC-26JUL26-58000-C", "open_interest": 1.0, "mark_iv": 0.0,
         "underlying_price": 64000.0, "creation_timestamp": STAMP_MS},
        {"instrument_name": "BTC-26JUL26-58000-C", "open_interest": 1.0, "mark_iv": None,
         "underlying_price": 64000.0, "creation_timestamp": STAMP_MS},
        {"instrument_name": "BTC-26JUL26-58000-C", "open_interest": -1.0, "mark_iv": 40.0,
         "underlying_price": 64000.0, "creation_timestamp": STAMP_MS},
        {"instrument_name": "BTC-26JUL26-58000-C", "open_interest": 1.0, "mark_iv": 40.0,
         "underlying_price": 0.0, "creation_timestamp": STAMP_MS},
        "not-an-object",
    ],
)
def test_a_malformed_row_is_skipped_and_counted(bad_row) -> None:
    book = {"jsonrpc": "2.0", "result": [bad_row] + _BOOK_SUMMARY["result"]}
    fetched = DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")
    assert len(fetched.chain.quotes) == 3
    assert fetched.skipped_rows == 1
    # Malformed, NOT an expiry-roll artefact — the two counters must not be conflated.
    assert fetched.unjoined_rows == 0


def test_zero_open_interest_rows_are_carried_and_filtered_by_the_profile_builder() -> None:
    """The parse layer does not decide relevance — it keeps a valid 0-OI row verbatim."""
    book = {
        "jsonrpc": "2.0",
        "result": [
            dict(_BOOK_SUMMARY["result"][0], open_interest=0.0),
            _BOOK_SUMMARY["result"][1],
        ],
    }
    fetched = DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")
    assert {q.open_interest for q in fetched.chain.quotes} == {0.0, 80.0}
    assert fetched.skipped_rows == 0


def test_non_200_is_a_loud_fetch_error_not_an_empty_chain() -> None:
    with pytest.raises(MacroFetchError, match="HTTP 503"):
        DeribitOptionChainSource(_FakeTransport(status=503)).fetch_chain("BTC")


def test_jsonrpc_error_object_is_a_loud_fetch_error() -> None:
    payload = {"jsonrpc": "2.0", "error": {"code": 10001, "message": "nope"}}
    with pytest.raises(MacroFetchError, match="vendor error"):
        DeribitOptionChainSource(_FakeTransport(index=payload)).fetch_chain("BTC")


def test_unparseable_body_is_a_loud_fetch_error() -> None:
    with pytest.raises(MacroFetchError, match="unparseable JSON"):
        DeribitOptionChainSource(_FakeTransport(index="{not json")).fetch_chain("BTC")


def test_missing_index_price_is_a_loud_fetch_error() -> None:
    with pytest.raises(MacroFetchError, match="index_price"):
        DeribitOptionChainSource(
            _FakeTransport(index={"result": {"estimated_delivery_price": 1.0}})
        ).fetch_chain("BTC")


def test_empty_instrument_list_is_a_loud_fetch_error() -> None:
    with pytest.raises(MacroFetchError, match="empty instrument list"):
        DeribitOptionChainSource(
            _FakeTransport(instruments={"result": []})
        ).fetch_chain("BTC")


def test_a_chain_with_no_usable_quote_is_a_loud_fetch_error() -> None:
    book = {"jsonrpc": "2.0", "result": [{"instrument_name": "unknown", "open_interest": 1.0}]}
    with pytest.raises(MacroFetchError, match="no usable option quotes"):
        DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")


def test_a_chain_without_any_usable_timestamp_refuses_to_fabricate_provenance() -> None:
    book = {
        "jsonrpc": "2.0",
        "result": [dict(row, creation_timestamp=None) for row in _BOOK_SUMMARY["result"]],
    }
    with pytest.raises(MacroFetchError, match="no usable snapshot timestamp"):
        DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")


def test_an_unsupported_currency_is_refused_before_any_request() -> None:
    transport = _FakeTransport()
    with pytest.raises(MacroFetchError, match="not allowlisted"):
        DeribitOptionChainSource(transport).fetch_chain("DOGE")
    assert transport.requests == []


def test_network_failure_becomes_a_fetch_error_the_collector_can_grade_dead() -> None:
    class _Dead:
        def fetch(self, request):
            raise TransportNetworkError("https://www.deribit.com/x", reason="timeout")

    with pytest.raises(MacroFetchError, match="network failure"):
        DeribitOptionChainSource(_Dead()).fetch_chain("ETH")


def test_eth_uses_its_own_index_name() -> None:
    transport = _FakeTransport()
    DeribitOptionChainSource(transport).fetch_chain("ETH")
    index_params = next(p for path, p in transport.requests if path == INDEX_PRICE_PATH)
    assert index_params == {"index_name": "eth_usd"}


# --- mark_iv unit tripwire (safety-lens S3) --------------------------------------------


def test_a_decimal_mark_iv_would_be_skipped_loudly_not_silently_scaled_100x() -> None:
    """If the venue ever switched ``mark_iv`` to decimals every row lands ~0.004 -> skipped.

    Without the band, a 0.397 payload would be read as 0.00397 vol and the whole chain's gamma
    would be wrong by orders of magnitude while looking perfectly healthy.
    """
    book = {
        "jsonrpc": "2.0",
        "result": [dict(row, mark_iv=row["mark_iv"] / 100.0) for row in _BOOK_SUMMARY["result"]],
    }
    with pytest.raises(MacroFetchError, match="no usable option quotes"):
        DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")


@pytest.mark.parametrize("mark_iv", [0.5, 0.9, 501.0, 10_000.0])
def test_an_out_of_band_implied_vol_row_is_skipped_and_counted(mark_iv: float) -> None:
    book = {
        "jsonrpc": "2.0",
        "result": [dict(_BOOK_SUMMARY["result"][0], mark_iv=mark_iv)] + _BOOK_SUMMARY["result"][1:],
    }
    fetched = DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")
    assert fetched.skipped_rows == 1
    assert len(fetched.chain.quotes) == 2


@pytest.mark.parametrize("mark_iv", [1.0, 39.7, 500.0])
def test_a_plausible_percent_implied_vol_is_accepted(mark_iv: float) -> None:
    book = {
        "jsonrpc": "2.0",
        "result": [dict(_BOOK_SUMMARY["result"][0], mark_iv=mark_iv)],
    }
    fetched = DeribitOptionChainSource(_FakeTransport(book=book)).fetch_chain("BTC")
    assert fetched.skipped_rows == 0
    assert fetched.chain.quotes[0].implied_vol == pytest.approx(mark_iv / 100.0)


def test_geometry_is_fetched_after_the_book_summary_so_an_expiry_roll_loses_no_row() -> None:
    """Order lock. The two endpoints are separate snapshots; at 08:00 UTC the roll de-syncs them.

    Measured 2026-07-26 08:05Z with the OLD order (geometry first): the book summary already carried
    the newly listed 30JUL series that the earlier geometry snapshot lacked, so 32 live rows were
    skipped for want of a strike/expiry. Geometry must therefore be the LATER snapshot.
    """
    transport = _FakeTransport()
    DeribitOptionChainSource(transport).fetch_chain("BTC")
    order = [path for path, _params in transport.requests]
    assert order.index(BOOK_SUMMARY_PATH) < order.index(INSTRUMENTS_PATH)


def test_a_newly_listed_instrument_is_covered_when_geometry_is_the_later_snapshot() -> None:
    """The roll case end-to-end: geometry knows a series the book summary also lists -> 0 skipped."""
    rolled_expiry = EXPIRY_MS + 4 * 86400_000
    instruments = {
        "jsonrpc": "2.0",
        "result": _INSTRUMENTS["result"]
        + [
            {
                "instrument_name": "BTC-30JUL26-62000-C",
                "option_type": "call",
                "strike": 62000.0,
                "expiration_timestamp": rolled_expiry,
                "contract_size": 1.0,
            }
        ],
    }
    book = {
        "jsonrpc": "2.0",
        "result": _BOOK_SUMMARY["result"]
        + [
            {
                "instrument_name": "BTC-30JUL26-62000-C",
                "open_interest": 12.0,
                "mark_iv": 44.0,
                "underlying_price": 64700.0,
                "interest_rate": 0.0,
                "creation_timestamp": STAMP_MS,
            }
        ],
    }
    fetched = DeribitOptionChainSource(
        _FakeTransport(instruments=instruments, book=book)
    ).fetch_chain("BTC")
    assert fetched.skipped_rows == 0
    assert fetched.unjoined_rows == 0
    assert any(q.instrument_name == "BTC-30JUL26-62000-C" for q in fetched.chain.quotes)
