from __future__ import annotations

import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List
from urllib.parse import parse_qsl, urlsplit

import pytest

from auto_trade.infra.market_data import PublicRestRequest
from auto_trade.observe.builder import build_symbol_snapshot
from auto_trade.observe.health import DataHealthState, FieldRequirement
from auto_trade.observe.models import MarketConditionSet, MarketRegime
from auto_trade.observe.quality import FieldQuality, FreshnessPolicy, assess_quality
from auto_trade.observe.sources.base import (
    COOLDOWN_STATUS_CODES,
    CooldownRequired,
    TransportResponse,
    parse_retry_after,
)
from auto_trade.observe.sources.binance_rest import (
    CORE_FIELD_NAMES,
    BinancePublicRestSource,
)


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "binance"

PREMIUM_PATH = "/fapi/v1/premiumIndex"
OPEN_INTEREST_PATH = "/fapi/v1/openInterest"
LSR_PATH = "/futures/data/globalLongShortAccountRatio"
TAKER_PATH = "/futures/data/takerlongshortRatio"

# Fixture source timestamps (ms epoch, verified live probe 2026-07-18).
PREMIUM_TS = datetime.fromtimestamp(1784319146000 / 1000.0, tz=timezone.utc)
OPEN_INTEREST_TS = datetime.fromtimestamp(1784319140852 / 1000.0, tz=timezone.utc)
LSR_LATEST_TS = datetime.fromtimestamp(1784319000000 / 1000.0, tz=timezone.utc)
TAKER_LATEST_TS = datetime.fromtimestamp(1784318700000 / 1000.0, tz=timezone.utc)

RECEIVED_AT = PREMIUM_TS + timedelta(seconds=5)
MONOTONIC = 100.0


class RecordingTransport:
    """Injected fake transport: path -> canned TransportResponse, records requests."""

    def __init__(self, responses: Dict[str, TransportResponse]) -> None:
        self.responses = responses
        self.requests: List[PublicRestRequest] = []

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        self.requests.append(request)
        return self.responses[urlsplit(request.url).path]


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _response(body: str, status: int = 200, headers=()) -> TransportResponse:
    return TransportResponse(
        status_code=status,
        body=body,
        headers=tuple(headers),
        received_time=RECEIVED_AT,
        received_monotonic=MONOTONIC,
    )


def _happy_transport() -> RecordingTransport:
    return RecordingTransport(
        {
            PREMIUM_PATH: _response(_fixture("premium_index.json")),
            OPEN_INTEREST_PATH: _response(_fixture("open_interest.json")),
            LSR_PATH: _response(_fixture("global_long_short_account_ratio.json")),
            TAKER_PATH: _response(_fixture("taker_long_short_ratio.json")),
        }
    )


def _collect_core_fields(source: BinancePublicRestSource) -> Dict[str, object]:
    fields: Dict[str, object] = {}
    fields.update(source.premium_index_fields("BTCUSDT"))
    fields.update(source.open_interest_field("BTCUSDT"))
    fields.update(source.long_short_ratio_field("BTCUSDT"))
    fields.update(source.taker_buy_sell_ratio_field("BTCUSDT"))
    return fields


def _conditions() -> MarketConditionSet:
    return MarketConditionSet(MarketRegime.RANGE, frozenset(), ("test",), RECEIVED_AT, 1)


# ---------------------------------------------------------------------------
# safety surface
# ---------------------------------------------------------------------------


def test_all_requests_are_allowlisted_public_get_only() -> None:
    transport = _happy_transport()
    source = BinancePublicRestSource(transport=transport)

    _collect_core_fields(source)

    assert {urlsplit(r.url).path for r in transport.requests} == {
        PREMIUM_PATH,
        OPEN_INTEREST_PATH,
        LSR_PATH,
        TAKER_PATH,
    }
    for request in transport.requests:
        assert request.method == "GET"
        assert request.url.startswith("https://fapi.binance.com/")
        query_keys = {key for key, _ in parse_qsl(urlsplit(request.url).query)}
        assert query_keys <= {"symbol", "period", "limit"}


def test_constructor_has_no_credential_signature_or_order_surface() -> None:
    params = set(inspect.signature(BinancePublicRestSource.__init__).parameters)
    assert not params & {"api_key", "api_secret", "secret", "credentials", "signature"}

    source = BinancePublicRestSource(transport=_happy_transport())
    for forbidden in (
        "api_key",
        "secret",
        "signature",
        "sign",
        "order",
        "create_order",
        "place_order",
        "cancel_order",
        "account",
        "listen_key",
    ):
        assert not hasattr(source, forbidden)


# ---------------------------------------------------------------------------
# happy-path parsing (values + dual timestamps)
# ---------------------------------------------------------------------------


def test_premium_index_parses_mark_price_and_funding_rate() -> None:
    source = BinancePublicRestSource(transport=_happy_transport())

    fields = source.premium_index_fields("BTCUSDT")
    mark = fields["mark_price"]
    funding = fields["funding_rate"]

    assert mark.value == pytest.approx(63990.45292029)
    assert funding.value == pytest.approx(-0.00000556)
    for observed in (mark, funding):
        assert observed.meta.quality is FieldQuality.VALID
        assert observed.meta.event_time == PREMIUM_TS
        assert assess_quality(
            observed,
            FreshnessPolicy(600, 600),
            now=RECEIVED_AT,
            monotonic_now=MONOTONIC + 1.0,
        ) is FieldQuality.VALID


def test_open_interest_parses_value_and_source_time() -> None:
    source = BinancePublicRestSource(transport=_happy_transport())

    observed = source.open_interest_field("BTCUSDT")["open_interest"]

    assert observed.value == pytest.approx(99999.583)
    assert observed.meta.quality is FieldQuality.VALID
    assert observed.meta.event_time == OPEN_INTEREST_TS


def test_long_short_ratio_uses_latest_row() -> None:
    source = BinancePublicRestSource(transport=_happy_transport())

    observed = source.long_short_ratio_field("BTCUSDT")["long_short_ratio"]

    assert observed.value == pytest.approx(1.6076)
    assert observed.meta.event_time == LSR_LATEST_TS
    assert observed.meta.quality is FieldQuality.VALID


def test_taker_buy_sell_ratio_uses_latest_row() -> None:
    source = BinancePublicRestSource(transport=_happy_transport())

    observed = source.taker_buy_sell_ratio_field("BTCUSDT")["taker_buy_sell_ratio"]

    assert observed.value == pytest.approx(0.5781)
    assert observed.meta.event_time == TAKER_LATEST_TS
    assert observed.meta.quality is FieldQuality.VALID


def test_source_and_local_timestamps_are_both_preserved() -> None:
    source = BinancePublicRestSource(transport=_happy_transport())

    observed = source.premium_index_fields("BTCUSDT")["mark_price"]

    assert observed.meta.event_time == PREMIUM_TS
    assert observed.meta.received_time == RECEIVED_AT
    assert observed.meta.received_monotonic == MONOTONIC
    assert observed.meta.event_time != observed.meta.received_time


# ---------------------------------------------------------------------------
# quality contract: malformed/NaN -> INVALID, empty -> MISSING (never 0.0)
# ---------------------------------------------------------------------------


def test_nan_payload_is_invalid_for_that_field_only() -> None:
    transport = RecordingTransport(
        {PREMIUM_PATH: _response(_fixture("premium_index_nan.json"))}
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.premium_index_fields("BTCUSDT")

    assert fields["mark_price"].meta.quality is FieldQuality.INVALID
    assert fields["mark_price"].value is None
    assert fields["mark_price"].value != 0.0
    assert fields["funding_rate"].meta.quality is FieldQuality.VALID
    assert fields["funding_rate"].value == pytest.approx(-0.00000556)


def test_malformed_json_is_invalid() -> None:
    transport = RecordingTransport({OPEN_INTEREST_PATH: _response("{not json")})
    source = BinancePublicRestSource(transport=transport)

    observed = source.open_interest_field("BTCUSDT")["open_interest"]

    assert observed.meta.quality is FieldQuality.INVALID
    assert observed.value is None
    assert "malformed_json" in observed.meta.errors


def test_missing_value_key_is_invalid_for_that_field_only() -> None:
    payload = json.loads(_fixture("premium_index.json"))
    del payload["markPrice"]
    transport = RecordingTransport({PREMIUM_PATH: _response(json.dumps(payload))})
    source = BinancePublicRestSource(transport=transport)

    fields = source.premium_index_fields("BTCUSDT")

    assert fields["mark_price"].meta.quality is FieldQuality.INVALID
    assert fields["mark_price"].value is None
    assert fields["funding_rate"].meta.quality is FieldQuality.VALID


@pytest.mark.parametrize(
    ("path", "body", "method_name"),
    (
        (LSR_PATH, "[]", "long_short_ratio_field"),
        (PREMIUM_PATH, "{}", "premium_index_fields"),
        (OPEN_INTEREST_PATH, "", "open_interest_field"),
    ),
)
def test_empty_response_is_missing_not_zero(path, body, method_name) -> None:
    transport = RecordingTransport({path: _response(body)})
    source = BinancePublicRestSource(transport=transport)

    fields = getattr(source, method_name)("BTCUSDT")

    assert fields
    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.MISSING
        assert observed.value is None
        assert observed.value != 0.0


def test_transport_http_error_maps_to_unavailable() -> None:
    transport = RecordingTransport({TAKER_PATH: _response("oops", status=500)})
    source = BinancePublicRestSource(transport=transport)

    observed = source.taker_buy_sell_ratio_field("BTCUSDT")["taker_buy_sell_ratio"]

    assert observed.meta.quality is FieldQuality.UNAVAILABLE
    assert observed.value is None


# ---------------------------------------------------------------------------
# producer fail-closed hardening (O2 review follow-up: timestamps, ordering,
# domain bounds, parameter format)
# ---------------------------------------------------------------------------


def test_missing_source_timestamp_is_never_valid() -> None:
    payload = json.loads(_fixture("premium_index.json"))
    del payload["time"]
    transport = RecordingTransport({PREMIUM_PATH: _response(json.dumps(payload))})
    source = BinancePublicRestSource(transport=transport)

    fields = source.premium_index_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.UNKNOWN_TIME
        assert observed.value is None
        assert "missing_source_timestamp" in observed.meta.errors


def test_garbage_source_timestamp_is_invalid() -> None:
    payload = json.loads(_fixture("open_interest.json"))
    payload["time"] = "garbage"
    transport = RecordingTransport({OPEN_INTEREST_PATH: _response(json.dumps(payload))})
    source = BinancePublicRestSource(transport=transport)

    observed = source.open_interest_field("BTCUSDT")["open_interest"]

    assert observed.meta.quality is FieldQuality.INVALID
    assert observed.value is None
    assert "invalid_source_timestamp" in observed.meta.errors


def test_future_source_timestamp_beyond_skew_is_invalid() -> None:
    payload = json.loads(_fixture("premium_index.json"))
    payload["time"] = int((RECEIVED_AT + timedelta(seconds=120)).timestamp() * 1000)
    transport = RecordingTransport({PREMIUM_PATH: _response(json.dumps(payload))})
    source = BinancePublicRestSource(transport=transport)

    fields = source.premium_index_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.INVALID
        assert observed.value is None
        assert "future_source_timestamp" in observed.meta.errors


def test_future_source_timestamp_within_skew_stays_valid() -> None:
    # Same tolerance as the quality-contract future-skew boundary — no dual standard.
    payload = json.loads(_fixture("premium_index.json"))
    payload["time"] = int((RECEIVED_AT + timedelta(seconds=0.5)).timestamp() * 1000)
    transport = RecordingTransport({PREMIUM_PATH: _response(json.dumps(payload))})
    source = BinancePublicRestSource(transport=transport)

    observed = source.premium_index_fields("BTCUSDT")["mark_price"]

    assert observed.meta.quality is FieldQuality.VALID
    assert observed.value == pytest.approx(63990.45292029)


def test_seconds_scale_epoch_is_invalid_not_stale_masked() -> None:
    payload = json.loads(_fixture("open_interest.json"))
    payload["time"] = 1784319140  # seconds — would decode to ~1970 if trusted as ms
    transport = RecordingTransport({OPEN_INTEREST_PATH: _response(json.dumps(payload))})
    source = BinancePublicRestSource(transport=transport)

    observed = source.open_interest_field("BTCUSDT")["open_interest"]

    assert observed.meta.quality is FieldQuality.INVALID
    assert observed.value is None
    assert assess_quality(
        observed,
        FreshnessPolicy(600, 600),
        now=RECEIVED_AT,
        monotonic_now=MONOTONIC + 1.0,
    ) is FieldQuality.INVALID  # not STALE


@pytest.mark.parametrize(
    ("fixture_name", "path", "method_name", "field_name", "latest_value", "latest_ts"),
    (
        (
            "global_long_short_account_ratio.json",
            LSR_PATH,
            "long_short_ratio_field",
            "long_short_ratio",
            1.6076,
            LSR_LATEST_TS,
        ),
        (
            "taker_long_short_ratio.json",
            TAKER_PATH,
            "taker_buy_sell_ratio_field",
            "taker_buy_sell_ratio",
            0.5781,
            TAKER_LATEST_TS,
        ),
    ),
)
def test_descending_rows_still_select_latest_by_timestamp(
    fixture_name, path, method_name, field_name, latest_value, latest_ts
) -> None:
    rows = json.loads(_fixture(fixture_name))
    rows.reverse()  # newest first — wire ordering must not be trusted
    transport = RecordingTransport({path: _response(json.dumps(rows))})
    source = BinancePublicRestSource(transport=transport)

    observed = getattr(source, method_name)("BTCUSDT")[field_name]

    assert observed.value == pytest.approx(latest_value)
    assert observed.meta.event_time == latest_ts
    assert observed.meta.quality is FieldQuality.VALID


def test_single_row_payload_selects_that_row() -> None:
    rows = [json.loads(_fixture("global_long_short_account_ratio.json"))[-1]]
    transport = RecordingTransport({LSR_PATH: _response(json.dumps(rows))})
    source = BinancePublicRestSource(transport=transport)

    observed = source.long_short_ratio_field("BTCUSDT")["long_short_ratio"]

    assert observed.value == pytest.approx(1.6076)
    assert observed.meta.event_time == LSR_LATEST_TS
    assert observed.meta.quality is FieldQuality.VALID


def test_single_row_without_timestamp_is_unknown_time() -> None:
    transport = RecordingTransport(
        {LSR_PATH: _response(json.dumps([{"longShortRatio": "1.5"}]))}
    )
    source = BinancePublicRestSource(transport=transport)

    observed = source.long_short_ratio_field("BTCUSDT")["long_short_ratio"]

    assert observed.meta.quality is FieldQuality.UNKNOWN_TIME
    assert observed.value is None


def test_multiple_rows_without_timestamps_are_invalid() -> None:
    rows = [{"longShortRatio": "1.0"}, {"longShortRatio": "2.0"}]
    transport = RecordingTransport({LSR_PATH: _response(json.dumps(rows))})
    source = BinancePublicRestSource(transport=transport)

    observed = source.long_short_ratio_field("BTCUSDT")["long_short_ratio"]

    assert observed.meta.quality is FieldQuality.INVALID
    assert observed.value is None


@pytest.mark.parametrize("bad_mark_price", ("0", "-63990.45"))
def test_non_positive_mark_price_is_invalid(bad_mark_price) -> None:
    payload = json.loads(_fixture("premium_index.json"))
    payload["markPrice"] = bad_mark_price
    transport = RecordingTransport({PREMIUM_PATH: _response(json.dumps(payload))})
    source = BinancePublicRestSource(transport=transport)

    fields = source.premium_index_fields("BTCUSDT")

    assert fields["mark_price"].meta.quality is FieldQuality.INVALID
    assert fields["mark_price"].value is None
    # funding_rate may legitimately be negative — untouched by the price bound.
    assert fields["funding_rate"].meta.quality is FieldQuality.VALID
    assert fields["funding_rate"].value == pytest.approx(-0.00000556)


def test_negative_open_interest_is_invalid_but_zero_is_valid() -> None:
    negative = json.loads(_fixture("open_interest.json"))
    negative["openInterest"] = "-5"
    zero = json.loads(_fixture("open_interest.json"))
    zero["openInterest"] = "0"

    source = BinancePublicRestSource(
        transport=RecordingTransport({OPEN_INTEREST_PATH: _response(json.dumps(negative))})
    )
    observed = source.open_interest_field("BTCUSDT")["open_interest"]
    assert observed.meta.quality is FieldQuality.INVALID
    assert observed.value is None

    source = BinancePublicRestSource(
        transport=RecordingTransport({OPEN_INTEREST_PATH: _response(json.dumps(zero))})
    )
    observed = source.open_interest_field("BTCUSDT")["open_interest"]
    assert observed.meta.quality is FieldQuality.VALID
    assert observed.value == 0.0


@pytest.mark.parametrize(
    ("path", "method_name", "field_name", "value_key", "bad_value"),
    (
        (LSR_PATH, "long_short_ratio_field", "long_short_ratio", "longShortRatio", "0"),
        (TAKER_PATH, "taker_buy_sell_ratio_field", "taker_buy_sell_ratio", "buySellRatio", "-0.5"),
    ),
)
def test_non_positive_ratio_is_invalid(path, method_name, field_name, value_key, bad_value) -> None:
    rows = [{value_key: bad_value, "timestamp": 1784319000000}]
    transport = RecordingTransport({path: _response(json.dumps(rows))})
    source = BinancePublicRestSource(transport=transport)

    observed = getattr(source, method_name)("BTCUSDT")[field_name]

    assert observed.meta.quality is FieldQuality.INVALID
    assert observed.value is None


@pytest.mark.parametrize("bad_symbol", ("", "btcusdt", "BTC USDT", "BTC/USDT", "BT"))
def test_malformed_symbol_is_rejected_before_any_request(bad_symbol) -> None:
    transport = _happy_transport()
    source = BinancePublicRestSource(transport=transport)

    for method_name in (
        "premium_index_fields",
        "open_interest_field",
        "long_short_ratio_field",
        "taker_buy_sell_ratio_field",
    ):
        with pytest.raises(ValueError):
            getattr(source, method_name)(bad_symbol)
    assert transport.requests == []


@pytest.mark.parametrize("bad_period", ("", "7m", "5M", "1w", "5m&limit=500"))
def test_malformed_period_is_rejected_before_any_request(bad_period) -> None:
    transport = _happy_transport()
    source = BinancePublicRestSource(transport=transport)

    with pytest.raises(ValueError):
        source.long_short_ratio_field("BTCUSDT", period=bad_period)
    with pytest.raises(ValueError):
        source.taker_buy_sell_ratio_field("BTCUSDT", period=bad_period)
    assert transport.requests == []


# ---------------------------------------------------------------------------
# 429/418 shared cooldown + Retry-After
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", (429, 418))
def test_http_429_and_418_raise_shared_cooldown_event(status) -> None:
    transport = RecordingTransport(
        {PREMIUM_PATH: _response("", status=status, headers=(("Retry-After", "7"),))}
    )
    source = BinancePublicRestSource(transport=transport)

    with pytest.raises(CooldownRequired) as exc_info:
        source.premium_index_fields("BTCUSDT")

    event = exc_info.value
    assert event.status_code == status
    assert event.retry_after_seconds == 7.0
    assert event.path == PREMIUM_PATH
    assert event.received_time == RECEIVED_AT


def test_cooldown_status_codes_are_exactly_429_and_418() -> None:
    assert COOLDOWN_STATUS_CODES == frozenset({429, 418})
    with pytest.raises(ValueError):
        CooldownRequired(
            status_code=200,
            retry_after_seconds=None,
            path=PREMIUM_PATH,
            received_time=RECEIVED_AT,
        )


def test_cooldown_without_retry_after_header_carries_none() -> None:
    transport = RecordingTransport({LSR_PATH: _response("", status=429)})
    source = BinancePublicRestSource(transport=transport)

    with pytest.raises(CooldownRequired) as exc_info:
        source.long_short_ratio_field("BTCUSDT")

    assert exc_info.value.retry_after_seconds is None


def test_retry_after_parsing_variants() -> None:
    at = RECEIVED_AT
    assert parse_retry_after((("Retry-After", "7"),), received_time=at) == 7.0
    assert parse_retry_after((("retry-after", "3"),), received_time=at) == 3.0
    assert parse_retry_after((("Retry-After", "0"),), received_time=at) == 0.0

    http_date = (at + timedelta(seconds=90)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    assert parse_retry_after(
        (("Retry-After", http_date),), received_time=at
    ) == pytest.approx(90.0)

    past_date = (at - timedelta(seconds=90)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    assert parse_retry_after((("Retry-After", past_date),), received_time=at) == 0.0

    assert parse_retry_after((), received_time=at) is None
    assert parse_retry_after((("Retry-After", "garbage"),), received_time=at) is None
    assert parse_retry_after((("Retry-After", "nan"),), received_time=at) is None
    assert parse_retry_after((("Retry-After", ""),), received_time=at) is None


# ---------------------------------------------------------------------------
# builder integration: fields flow through the watermark/quality gate
# ---------------------------------------------------------------------------


def test_core_fields_flow_through_builder_quality_gate_to_healthy_snapshot() -> None:
    source = BinancePublicRestSource(transport=_happy_transport())
    fields = _collect_core_fields(source)

    assert set(fields) == set(CORE_FIELD_NAMES)

    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields=fields,
        candles={},
        requirements=tuple(
            FieldRequirement(name, 900, 900) for name in sorted(CORE_FIELD_NAMES)
        ),
        market_conditions=_conditions(),
        captured_at=RECEIVED_AT,
        monotonic_now=MONOTONIC + 1.0,
    )

    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert set(snapshot.fields) == set(CORE_FIELD_NAMES)
    assert snapshot.fields["mark_price"].value == pytest.approx(63990.45292029)
    # Oldest required field event_time (taker ratio row) bounds the watermark.
    assert snapshot.coherent_watermark == TAKER_LATEST_TS


def test_stale_required_field_blocks_builder_snapshot() -> None:
    # Time-axis integration: the taker row is ~451s older than captured_at, so a
    # 300s transport-age contract must grade it STALE and refuse HEALTHY.
    source = BinancePublicRestSource(transport=_happy_transport())
    fields = _collect_core_fields(source)

    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields=fields,
        candles={},
        requirements=tuple(
            FieldRequirement(name, 300, 900) for name in sorted(CORE_FIELD_NAMES)
        ),
        market_conditions=_conditions(),
        captured_at=RECEIVED_AT,
        monotonic_now=MONOTONIC + 1.0,
    )

    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert "taker_buy_sell_ratio" in snapshot.data_health.stale_fields
    assert "mark_price" not in snapshot.data_health.stale_fields


def test_invalid_field_cannot_bypass_builder_quality_gate() -> None:
    transport = _happy_transport()
    transport.responses[PREMIUM_PATH] = _response(_fixture("premium_index_nan.json"))
    source = BinancePublicRestSource(transport=transport)
    fields = _collect_core_fields(source)

    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields=fields,
        candles={},
        requirements=tuple(
            FieldRequirement(name, 900, 900) for name in sorted(CORE_FIELD_NAMES)
        ),
        market_conditions=_conditions(),
        captured_at=RECEIVED_AT,
        monotonic_now=MONOTONIC + 1.0,
    )

    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert "mark_price" in snapshot.data_health.invalid_fields
