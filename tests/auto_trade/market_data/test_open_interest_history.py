"""U4 openInterestHist 생산자 — 파서·파라미터 allowlist·창 보존·LSR 창 동반 반환.

The bot had a consumer for open-interest HISTORY and no producer: it observed one point per scan
tick and could only reconstruct the past from its own stored ticks, so a restart or a degraded tick
left the change-rate organ blind. These tests lock the producer's contract and the fact that the
LSR windows the positioning GET already pays for are now returned instead of discarded.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Dict, List
from urllib.parse import parse_qsl, urlsplit

import pytest

from auto_trade.storage.market_data import PublicRestRequest, _PUBLIC_REST_PATHS
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    GLOBAL_LSR_PATH,
    OPEN_INTEREST_HIST_PATH,
    TOP_LSR_PATH,
    BinancePublicRestSource,
)

NOW = datetime(2026, 9, 13, 0, 0, tzinfo=timezone.utc)
BUCKET_MS = int((NOW.timestamp() - 300) * 1000)


def _response(body: str, *, status: int = 200) -> TransportResponse:
    return TransportResponse(
        status_code=status, body=body, headers=(), received_time=NOW, received_monotonic=1.0,
    )


class _Transport:
    def __init__(self, bodies: Dict[str, str]) -> None:
        self._bodies = bodies
        self.requests: List[PublicRestRequest] = []

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        self.requests.append(request)
        path = urlsplit(request.url).path
        return _response(self._bodies.get(path, "[]"))


def _hist_body(count: int = 3, *, start: int = BUCKET_MS) -> str:
    return json.dumps(
        [
            {
                "symbol": "BTCUSDT",
                "sumOpenInterest": f"{1000.0 + index}",
                "sumOpenInterestValue": f"{64000000.0 + index}",
                "timestamp": start - (count - 1 - index) * 300_000,
            }
            for index in range(count)
        ]
    )


def _ratio_body(values, key="longShortRatio", *, start: int = BUCKET_MS) -> str:
    return json.dumps(
        [
            {"symbol": "BTCUSDT", key: f"{value}",
             "timestamp": start - (len(values) - 1 - index) * 300_000}
            for index, value in enumerate(values)
        ]
    )


def test_the_endpoint_is_on_the_public_allowlist() -> None:
    assert OPEN_INTEREST_HIST_PATH in _PUBLIC_REST_PATHS


def test_the_window_is_parsed_ascending_with_its_source_event_times() -> None:
    transport = _Transport({OPEN_INTEREST_HIST_PATH: _hist_body(3)})
    source = BinancePublicRestSource(transport)
    rows = source.open_interest_history("BTCUSDT")
    assert [value for _stamp, value in rows] == [1000.0, 1001.0, 1002.0]
    stamps = [stamp for stamp, _value in rows]
    assert stamps == sorted(stamps)
    assert stamps[-1] == datetime.fromtimestamp(BUCKET_MS / 1000, tz=timezone.utc)


def test_only_the_allowlisted_parameters_are_sent() -> None:
    transport = _Transport({OPEN_INTEREST_HIST_PATH: _hist_body(1)})
    BinancePublicRestSource(transport).open_interest_history("BTCUSDT", limit=288)
    query = dict(parse_qsl(urlsplit(transport.requests[0].url).query))
    assert set(query) <= {"symbol", "period", "limit", "startTime", "endTime"}
    assert query["symbol"] == "BTCUSDT" and query["period"] == "5m" and query["limit"] == "288"


def test_a_malformed_or_failed_response_yields_no_history_rather_than_a_guess() -> None:
    source = BinancePublicRestSource(_Transport({OPEN_INTEREST_HIST_PATH: "not json"}))
    assert source.open_interest_history("BTCUSDT") == ()


def test_unusable_rows_are_skipped_not_zero_filled() -> None:
    body = json.dumps(
        [
            {"symbol": "BTCUSDT", "sumOpenInterest": "0", "timestamp": BUCKET_MS - 600_000},
            {"symbol": "BTCUSDT", "sumOpenInterest": "abc", "timestamp": BUCKET_MS - 300_000},
            {"symbol": "BTCUSDT", "sumOpenInterest": "1500.0", "timestamp": None},
            {"symbol": "BTCUSDT", "sumOpenInterest": "1600.0", "timestamp": BUCKET_MS},
        ]
    )
    source = BinancePublicRestSource(_Transport({OPEN_INTEREST_HIST_PATH: body}))
    rows = source.open_interest_history("BTCUSDT")
    # A zero open interest would claim the market's whole exposure vanished; an unparsable one
    # carries no information. Both are absent, never 0.0.
    assert [value for _stamp, value in rows] == [1600.0]


@pytest.mark.parametrize("limit", [0, -1, 501, 1.5, True])
def test_an_out_of_range_limit_fails_loudly(limit) -> None:
    source = BinancePublicRestSource(_Transport({}))
    with pytest.raises(ValueError):
        source.open_interest_history("BTCUSDT", limit=limit)


def test_positioning_windows_are_returned_without_a_second_request() -> None:
    transport = _Transport(
        {
            GLOBAL_LSR_PATH: _ratio_body([1.5, 1.6, 1.7]),
            TOP_LSR_PATH: _ratio_body([1.4, 1.45, 1.48]),
        }
    )
    source = BinancePublicRestSource(transport)
    fields, windows = source.positioning_fields_with_windows("BTCUSDT")
    assert len(transport.requests) == 2  # one GET per endpoint, exactly as before
    assert set(windows) == {"global_lsr", "top_position_lsr"}
    assert [value for _stamp, value in windows["global_lsr"]] == [1.5, 1.6, 1.7]
    assert [value for _stamp, value in windows["top_position_lsr"]] == [1.4, 1.45, 1.48]
    assert "long_short_ratio" in fields


def test_positioning_fields_keeps_its_historical_shape() -> None:
    transport = _Transport(
        {
            GLOBAL_LSR_PATH: _ratio_body([1.5, 1.6, 1.7]),
            TOP_LSR_PATH: _ratio_body([1.4, 1.45, 1.48]),
        }
    )
    source = BinancePublicRestSource(transport)
    fields = source.positioning_fields("BTCUSDT")
    paired, _windows = BinancePublicRestSource(
        _Transport(
            {
                GLOBAL_LSR_PATH: _ratio_body([1.5, 1.6, 1.7]),
                TOP_LSR_PATH: _ratio_body([1.4, 1.45, 1.48]),
            }
        )
    ).positioning_fields_with_windows("BTCUSDT")
    assert set(fields) == set(paired)
    assert fields["long_short_ratio"].value == paired["long_short_ratio"].value


def test_a_failed_top_leg_contributes_no_window_and_does_not_poison_the_crowd_leg() -> None:
    transport = _Transport({GLOBAL_LSR_PATH: _ratio_body([1.5, 1.6]), TOP_LSR_PATH: "not json"})
    source = BinancePublicRestSource(transport)
    fields, windows = source.positioning_fields_with_windows("BTCUSDT")
    assert set(windows) == {"global_lsr"}
    assert fields["long_short_ratio"].value == 1.6


# ── A3 #8 (S2): 원시 producer 가 카탈로그와 같은 fail-closed 심볼 검증을 따른다 ─────────────────


def test_a_response_for_a_different_symbol_is_refused() -> None:
    """Repro: a BTCUSDT request answered with ``symbol=ETHUSDT`` returned 12345 to the raw consumer.

    The source catalog rejects that payload outright (``response_symbol_mismatch``), so the two
    paths graded the SAME response differently — and the kinetics organ reads the raw one. A venue
    or proxy answering with another instrument is a fault, never a reading.
    """
    body = json.dumps(
        [{"symbol": "ETHUSDT", "sumOpenInterest": "12345",
          "sumOpenInterestValue": "1", "timestamp": BUCKET_MS}]
    )
    source = BinancePublicRestSource(_Transport({OPEN_INTEREST_HIST_PATH: body}))
    assert source.open_interest_history("BTCUSDT") == ()


def test_one_foreign_row_refuses_the_whole_window() -> None:
    """A mixed payload is not partly trustworthy: the response itself is not what was asked for."""
    body = json.dumps(
        [
            {"symbol": "BTCUSDT", "sumOpenInterest": "1000",
             "sumOpenInterestValue": "1", "timestamp": BUCKET_MS - 300_000},
            {"symbol": "ETHUSDT", "sumOpenInterest": "2000",
             "sumOpenInterestValue": "1", "timestamp": BUCKET_MS},
        ]
    )
    source = BinancePublicRestSource(_Transport({OPEN_INTEREST_HIST_PATH: body}))
    assert source.open_interest_history("BTCUSDT") == ()


def test_a_row_without_a_symbol_field_is_still_accepted() -> None:
    """The control: the venue may omit the echo; absence is not a mismatch (catalog parity)."""
    body = json.dumps(
        [{"sumOpenInterest": "1000", "sumOpenInterestValue": "1", "timestamp": BUCKET_MS}]
    )
    source = BinancePublicRestSource(_Transport({OPEN_INTEREST_HIST_PATH: body}))
    assert [value for _stamp, value in source.open_interest_history("BTCUSDT")] == [1000.0]
