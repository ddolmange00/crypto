from __future__ import annotations

import inspect
import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List
from urllib.parse import parse_qsl, urlsplit

import pytest

from auto_trade.infra.market_data import PublicRestRequest
from auto_trade.observe.builder import build_symbol_snapshot
from auto_trade.observe.health import DataHealthState, FieldRequirement
from auto_trade.observe.models import (
    FundingSettlementFact,
    MarketConditionSet,
    MarketRegime,
    Timeframe,
)
from auto_trade.observe.quality import FieldQuality, FreshnessPolicy, assess_quality
from auto_trade.observe.sources.base import (
    COOLDOWN_STATUS_CODES,
    CooldownRequired,
    TransportResponse,
    parse_retry_after,
)
from auto_trade.observe.sources.binance_rest import (
    CORE_FIELD_NAMES,
    CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
    CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    DEPTH_PATH,
    KLINES_PATH,
    TOP_ACCOUNT_LSR_PATH,
    TOP_LONG_SHORT_RATIO_FIELD,
    TOP_LSR_PATH,
    BinancePublicRestSource,
    _FUNDING_INFO_FAILURE_TTL_SECONDS,
    _FUNDING_INFO_SUCCESS_TTL_SECONDS,
    _robust_zscore,
)

# Legacy pure z-score (trade/observe/analysis/positioning.py:111-135): the V3
# producer must reproduce it byte-for-byte on identical inputs (parity proof).
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "binance"

PREMIUM_PATH = "/fapi/v1/premiumIndex"
OPEN_INTEREST_PATH = "/fapi/v1/openInterest"
LSR_PATH = "/futures/data/globalLongShortAccountRatio"
TAKER_PATH = "/futures/data/takerlongshortRatio"
FUNDING_HISTORY_PATH = "/fapi/v1/fundingRate"
FUNDING_INFO_PATH = "/fapi/v1/fundingInfo"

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


def test_funding_history_preserves_exact_charge_time_mark_and_receive_clock() -> None:
    first_ms = int((RECEIVED_AT - timedelta(hours=8)).timestamp() * 1000)
    second_ms = int((RECEIVED_AT - timedelta(minutes=5)).timestamp() * 1000)
    transport = RecordingTransport(
        {
            FUNDING_HISTORY_PATH: _response(
                json.dumps(
                    [
                        {
                            "symbol": "BTCUSDT",
                            "fundingRate": "0.0001",
                            "fundingTime": first_ms,
                            "markPrice": "65000.5",
                        },
                        {
                            "symbol": "BTCUSDT",
                            "fundingRate": "-0.0002",
                            "fundingTime": second_ms,
                            "markPrice": "65123.0",
                        },
                    ]
                )
            )
        }
    )

    facts = BinancePublicRestSource(transport=transport).funding_rate_history("BTCUSDT")

    assert [item.funding_rate for item in facts] == pytest.approx([0.0001, -0.0002])
    assert [item.mark_price for item in facts] == pytest.approx([65000.5, 65123.0])
    assert [item.settlement_at for item in facts] == [
        datetime.fromtimestamp(first_ms / 1000, tz=timezone.utc),
        datetime.fromtimestamp(second_ms / 1000, tz=timezone.utc),
    ]
    assert all(item.available_at == RECEIVED_AT for item in facts)


def test_funding_schedule_uses_adjusted_interval_and_exact_history_anchor() -> None:
    settled_at = RECEIVED_AT - timedelta(hours=4, minutes=5)
    history = BinancePublicRestSource(
        transport=RecordingTransport(
            {
                FUNDING_HISTORY_PATH: _response(
                    json.dumps(
                        [
                            {
                                "symbol": "BTCUSDT",
                                "fundingRate": "0.0001",
                                "fundingTime": int(
                                    (settled_at - timedelta(hours=4)).timestamp() * 1000
                                ),
                                "markPrice": "64900.0",
                            },
                            {
                                "symbol": "BTCUSDT",
                                "fundingRate": "0.0001",
                                "fundingTime": int(settled_at.timestamp() * 1000),
                                "markPrice": "65000.5",
                            },
                        ]
                    )
                )
            }
        )
    ).funding_rate_history("BTCUSDT")
    source = BinancePublicRestSource(
        transport=RecordingTransport(
            {
                FUNDING_INFO_PATH: _response(
                    json.dumps([{"symbol": "BTCUSDT", "fundingIntervalHours": 4}])
                )
            }
        )
    )

    schedule = source.funding_schedule("BTCUSDT", history)

    assert schedule is not None
    assert schedule.interval_hours == 4
    assert schedule.anchor_settlement_at == settled_at
    assert schedule.expected_between(
        settled_at - timedelta(minutes=1), settled_at + timedelta(hours=8)
    ) == (settled_at, settled_at + timedelta(hours=4), settled_at + timedelta(hours=8))


def test_successful_funding_info_absence_means_the_venue_default_interval() -> None:
    settled_at = RECEIVED_AT - timedelta(hours=8)

    schedule = BinancePublicRestSource(
        transport=RecordingTransport({FUNDING_INFO_PATH: _response("[]")})
    ).funding_schedule(
        "BTCUSDT",
        (
            FundingSettlementFact(
                settlement_at=settled_at,
                funding_rate=0.0001,
                mark_price=65000.0,
                available_at=RECEIVED_AT,
            ),
        ),
    )

    assert schedule is not None and schedule.interval_hours == 8


def _funding_history(symbol: str) -> tuple[FundingSettlementFact, ...]:
    return (
        FundingSettlementFact(
            settlement_at=RECEIVED_AT - timedelta(hours=8),
            funding_rate=0.0001,
            mark_price=65000.0,
            available_at=RECEIVED_AT,
            source=f"test:{symbol}",
        ),
    )


def test_funding_info_success_is_shared_across_symbols_and_expires() -> None:
    assert _FUNDING_INFO_FAILURE_TTL_SECONDS < _FUNDING_INFO_SUCCESS_TTL_SECONDS
    now = [100.0]
    transport = RecordingTransport(
        {
            FUNDING_INFO_PATH: _response(
                json.dumps(
                    [
                        {"symbol": "BTCUSDT", "fundingIntervalHours": 4},
                        {"symbol": "ETHUSDT", "fundingIntervalHours": 2},
                    ]
                )
            )
        }
    )
    source = BinancePublicRestSource(transport, monotonic=lambda: now[0])

    btc = source.funding_schedule("BTCUSDT", _funding_history("BTCUSDT"))
    eth = source.funding_schedule("ETHUSDT", _funding_history("ETHUSDT"))
    assert (btc.interval_hours, eth.interval_hours) == (4, 2)
    assert len(transport.requests) == 1

    now[0] += _FUNDING_INFO_SUCCESS_TTL_SECONDS - 0.01
    assert source.funding_schedule("BTCUSDT", _funding_history("BTCUSDT")) is not None
    assert len(transport.requests) == 1
    now[0] += 0.02
    assert source.funding_schedule("BTCUSDT", _funding_history("BTCUSDT")) is not None
    assert len(transport.requests) == 2


def test_funding_info_failure_is_negative_cached_then_retried() -> None:
    now = [10.0]
    transport = RecordingTransport({FUNDING_INFO_PATH: _response("", status=500)})
    source = BinancePublicRestSource(transport, monotonic=lambda: now[0])

    assert source.funding_schedule("BTCUSDT", _funding_history("BTCUSDT")) is None
    transport.responses[FUNDING_INFO_PATH] = _response("[]")
    now[0] += _FUNDING_INFO_FAILURE_TTL_SECONDS - 0.01
    assert source.funding_schedule("ETHUSDT", _funding_history("ETHUSDT")) is None
    assert len(transport.requests) == 1

    now[0] += 0.02
    recovered = source.funding_schedule("ETHUSDT", _funding_history("ETHUSDT"))
    assert recovered is not None and recovered.interval_hours == 8
    assert len(transport.requests) == 2


def test_funding_info_concurrent_symbols_are_single_flight() -> None:
    class FirstFetchBlocks:
        def __init__(self) -> None:
            self.requests: List[PublicRestRequest] = []
            self.first_entered = threading.Event()
            self.release_first = threading.Event()

        def fetch(self, request: PublicRestRequest) -> TransportResponse:
            self.requests.append(request)
            if len(self.requests) == 1:
                self.first_entered.set()
                assert self.release_first.wait(timeout=2.0)
            return _response("[]")

    transport = FirstFetchBlocks()
    source = BinancePublicRestSource(transport, monotonic=lambda: 1.0)
    second_started = threading.Event()

    def second_call():
        second_started.set()
        return source.funding_schedule("ETHUSDT", _funding_history("ETHUSDT"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(
            source.funding_schedule, "BTCUSDT", _funding_history("BTCUSDT")
        )
        assert transport.first_entered.wait(timeout=1.0)
        second = pool.submit(second_call)
        assert second_started.wait(timeout=1.0)
        try:
            with pytest.raises(FutureTimeoutError):
                second.result(timeout=0.05)
        finally:
            transport.release_first.set()
        assert first.result(timeout=1.0) is not None
        assert second.result(timeout=1.0) is not None

    assert len(transport.requests) == 1


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('[{"symbol":"BTCUSDT","fundingIntervalHours":4},'
         '{"symbol":"BTCUSDT","fundingIntervalHours":8}]', "duplicate"),
        ('[{"symbol":"BTCUSDT","fundingIntervalHours":true}]', "integer"),
    ],
)
def test_funding_info_inner_rows_keep_fail_closed_validation(body, message) -> None:
    # The cache refactor moved the WIRE read out of funding_schedule; the per-row
    # acceptance (duplicate symbol rows, non-integer interval) must stay fail-closed
    # behind it — a shared read must not soften what the per-symbol read rejected.
    source = BinancePublicRestSource(
        RecordingTransport({FUNDING_INFO_PATH: _response(body)}), monotonic=lambda: 0.0
    )
    with pytest.raises(ValueError, match=message):
        source.funding_schedule("BTCUSDT", _funding_history("BTCUSDT"))


def test_funding_schedule_preserves_historical_cadence_changes() -> None:
    from auto_trade.observe.models import FundingScheduleFact

    opened_at = RECEIVED_AT.replace(hour=12, minute=3, second=0, microsecond=0)
    at_12 = opened_at.replace(minute=0)
    at_16 = at_12 + timedelta(hours=4)
    at_20 = at_16 + timedelta(hours=4)
    next_04 = at_20 + timedelta(hours=8)
    schedule = FundingScheduleFact(
        interval_hours=8,
        anchor_settlement_at=next_04,
        available_at=next_04 + timedelta(minutes=1),
        historical_settlements=(at_12, at_16, at_20, next_04),
    )

    assert schedule.expected_between(opened_at, next_04 + timedelta(minutes=1)) == (
        at_16,
        at_20,
        next_04,
    )


def test_depth_stamps_the_fresh_transport_receive_time_no_cache_backdate() -> None:
    # Freshness contract the shadow fill lanes rely on (entry/reduce/add honest-fill clock): every
    # ``depth()`` call issues a fresh public GET and stamps the returned book's ``received_at`` from
    # THAT response's real transport receive time — never a cached/backdated instant. This is what
    # structurally guarantees a fill's ``book.as_of`` is >= its decision watermark in production (the
    # fetch happens at execution, after the decision), so a stale-cached book cannot backdate a fill
    # earlier than the decision that requested it. A distinct per-call receive time proves no cache.
    depth_body = json.dumps(
        {"lastUpdateId": 7, "bids": [["100.0", "5.0"]], "asks": [["101.0", "5.0"]]}
    )
    first_receive = RECEIVED_AT + timedelta(seconds=11)
    first = TransportResponse(
        status_code=200,
        body=depth_body,
        headers=(),
        received_time=first_receive,
        received_monotonic=MONOTONIC,
    )
    transport = RecordingTransport({DEPTH_PATH: first})
    source = BinancePublicRestSource(transport=transport)

    book = source.depth("BTCUSDT", 5)
    assert book.received_at == first_receive  # stamped from THIS response, not a constant/cache

    # A second call returning a LATER receive time re-stamps to that later instant (fresh each fetch).
    second_receive = first_receive + timedelta(seconds=13)
    transport.responses[DEPTH_PATH] = TransportResponse(
        status_code=200,
        body=depth_body,
        headers=(),
        received_time=second_receive,
        received_monotonic=MONOTONIC + 1.0,
    )
    assert source.depth("BTCUSDT", 5).received_at == second_receive
    assert len(transport.requests) == 2  # a real GET per call — no memoization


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


def test_overflow_source_timestamp_is_invalid_not_uncaught_overflow() -> None:
    # A finite but absurd ms (1.78e18 -> year ~5.6e7) overflows datetime.fromtimestamp;
    # it must grade INVALID through the field contract, never escape the producer as
    # an unhandled OverflowError/OSError.
    payload = json.loads(_fixture("open_interest.json"))
    payload["time"] = int(1.78e18)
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
        assert "future_source_timestamp" in observed.meta.errors
        # Kill-flap root fix (2026-07-21): the value is PRESERVED alongside the INVALID grade
        # (it passed every value-domain check; only the timestamp leads our clock). The grade
        # stays INVALID so every VALID-gating consumer still rejects it — but the event_time is
        # kept so the reducer can bound-check the skew. Lookahead grading tolerance unchanged.
        assert observed.value is not None
        assert observed.meta.event_time is not None
    assert fields["mark_price"].value == pytest.approx(63990.45292029)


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
# klines() fetch method fail-closed (429/418 -> cooldown, non-200/empty -> ValueError)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", (429, 418))
def test_klines_http_429_and_418_raise_shared_cooldown(status) -> None:
    transport = RecordingTransport(
        {KLINES_PATH: _response("", status=status, headers=(("Retry-After", "5"),))}
    )
    source = BinancePublicRestSource(transport=transport)

    with pytest.raises(CooldownRequired) as exc_info:
        source.klines("BTCUSDT", Timeframe.H1, 100)

    assert exc_info.value.status_code == status
    assert exc_info.value.path == KLINES_PATH
    assert exc_info.value.retry_after_seconds == 5.0


def test_klines_non_200_raises_value_error_not_empty_series() -> None:
    transport = RecordingTransport({KLINES_PATH: _response("oops", status=500)})
    source = BinancePublicRestSource(transport=transport)

    with pytest.raises(ValueError, match="klines fetch failed"):
        source.klines("BTCUSDT", Timeframe.H1, 100)


@pytest.mark.parametrize("body", ("[]", ""))
def test_klines_empty_payload_raises_value_error_not_empty_series(body) -> None:
    transport = RecordingTransport({KLINES_PATH: _response(body)})
    source = BinancePublicRestSource(transport=transport)

    with pytest.raises(ValueError, match="klines fetch failed"):
        source.klines("BTCUSDT", Timeframe.H1, 100)


# ---------------------------------------------------------------------------
# builder integration: fields flow through the watermark/quality gate
# ---------------------------------------------------------------------------


def test_core_fields_flow_through_builder_quality_gate_to_healthy_snapshot() -> None:
    source = BinancePublicRestSource(transport=_happy_transport())
    fields = _collect_core_fields(source)

    # CORE 는 전부 있어야 하고, additive(index_price — 2026-08-02 basis 축)는 CORE 계약을
    # 오염시키지 않는다: 존재는 허용하되 CORE 집합의 부분집합 여부로는 검사하지 않는다.
    assert set(CORE_FIELD_NAMES) <= set(fields)
    assert set(fields) - set(CORE_FIELD_NAMES) <= {"index_price"}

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
    assert set(CORE_FIELD_NAMES) <= set(snapshot.fields)
    assert set(snapshot.fields) - set(CORE_FIELD_NAMES) <= {"index_price"}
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


# ---------------------------------------------------------------------------
# H2c: top-trader ("smart money") position ratio + derived crowd<->top divergence
# ---------------------------------------------------------------------------


DERIVED_NOW = datetime(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc)
DERIVED_RECEIVED_AT = DERIVED_NOW + timedelta(seconds=5)


def _lsr_history_rows(values, *, newest=DERIVED_NOW, step=timedelta(minutes=5)):
    """Ascending (oldest -> newest) LSR rows; the last value maps to ``newest``."""
    count = len(values)
    rows = []
    for index, value in enumerate(values):
        bucket = newest - step * (count - 1 - index)
        rows.append(
            {
                "symbol": "BTCUSDT",
                "longShortRatio": str(value),
                "timestamp": int(bucket.timestamp() * 1000),
            }
        )
    return rows


def _derived_response(body, *, received_time=DERIVED_RECEIVED_AT, status=200):
    return TransportResponse(
        status_code=status,
        body=body,
        headers=(),
        received_time=received_time,
        received_monotonic=MONOTONIC,
    )


def _divergence_source(crowd_values, top_values, account_values=None, **response_kwargs):
    # ``account_values`` = the D-3 top-trader ACCOUNT leg. It defaults to the position leg so
    # every pre-D-3 test keeps its exact two-leg feed while the third route still answers
    # (``positioning_fields`` fetches it; ``positioning_divergence_fields`` does not).
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows(crowd_values)), **response_kwargs
            ),
            TOP_LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows(top_values)), **response_kwargs
            ),
            TOP_ACCOUNT_LSR_PATH: _derived_response(
                json.dumps(
                    _lsr_history_rows(
                        top_values if account_values is None else account_values
                    )
                ),
                **response_kwargs,
            ),
        }
    )
    return BinancePublicRestSource(transport=transport), transport


def _divergences(crowd_values, top_values):
    """Expected aligned ln(crowd/top) series when both share the same buckets."""
    return [math.log(c) - math.log(t) for c, t in zip(crowd_values, top_values)]


# ── robust z parity (verdict 1: legacy pure-function port) ───────────────────


def test_robust_zscore_matches_hand_calculation_and_legacy_function() -> None:
    # Baseline of ten 1.0 + ten 3.0 -> median 2.0, |v-median| all 1.0 -> MAD 1.0.
    baseline = [1.0] * 10 + [3.0] * 10
    current = 5.0
    hand = (current - 2.0) / (1.0 * 1.4826)

    result = _robust_zscore(current, baseline, min_samples=20)

    assert result == pytest.approx(hand)
    assert result == pytest.approx(2.023472278429786)


def test_robust_zscore_fail_closed_below_min_samples_and_on_zero_mad() -> None:
    assert _robust_zscore(1.0, [0.0] * 19, min_samples=20) is None  # < min_samples
    assert _robust_zscore(1.0, [0.5] * 20, min_samples=20) is None  # MAD == 0
    assert _robust_zscore(float("nan"), [0.0, 2.0] * 10, min_samples=20) is None


# ── top-trader ratio field (reuses _latest_row_field) ────────────────────────


def test_top_long_short_ratio_uses_latest_row_by_timestamp() -> None:
    source, _ = _divergence_source([1.5, 1.6, 1.62], [1.4, 1.45, 1.48])

    observed = source.top_long_short_ratio_field("BTCUSDT")[TOP_LONG_SHORT_RATIO_FIELD]

    assert observed.value == pytest.approx(1.48)
    assert observed.meta.event_time == DERIVED_NOW
    assert observed.meta.quality is FieldQuality.VALID


def test_top_long_short_ratio_non_positive_is_invalid() -> None:
    rows = [{"longShortRatio": "0", "timestamp": int(DERIVED_NOW.timestamp() * 1000)}]
    transport = RecordingTransport({TOP_LSR_PATH: _derived_response(json.dumps(rows))})
    source = BinancePublicRestSource(transport=transport)

    observed = source.top_long_short_ratio_field("BTCUSDT")[TOP_LONG_SHORT_RATIO_FIELD]

    assert observed.meta.quality is FieldQuality.INVALID
    assert observed.value is None


# ── derived divergence pair: happy path (values + dual timestamps) ───────────


def test_divergence_pair_is_valid_and_matches_legacy_zscore() -> None:
    # 21 aligned buckets: 20 oscillating baseline + one extreme current bucket.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    top = [1.6] * 21
    source, _ = _divergence_source(crowd, top)

    fields = source.positioning_divergence_fields("BTCUSDT")
    divergence = fields[CROWD_TOP_DIVERGENCE_FIELD]
    z_score = fields[CROWD_TOP_DIVERGENCE_Z_FIELD]

    divs = _divergences(crowd, top)
    assert divergence.value == pytest.approx(divs[-1])
    assert z_score.value is not None
    for observed in (divergence, z_score):
        assert observed.meta.quality is FieldQuality.VALID
        assert observed.meta.event_time == DERIVED_NOW  # newest common bucket
        assert observed.meta.received_time == DERIVED_RECEIVED_AT
        assert observed.value is not None


def test_divergence_requests_are_allowlisted_public_get_only() -> None:
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    source, transport = _divergence_source(crowd, [1.6] * 21)

    source.positioning_divergence_fields("BTCUSDT")

    assert {urlsplit(r.url).path for r in transport.requests} == {LSR_PATH, TOP_LSR_PATH}
    for request in transport.requests:
        assert request.method == "GET"
        assert request.url.startswith("https://fapi.binance.com/")
        query_keys = {key for key, _ in parse_qsl(urlsplit(request.url).query)}
        assert query_keys <= {"symbol", "period", "limit"}
        assert ("limit", "288") in parse_qsl(urlsplit(request.url).query)


# ── timestamp-aligned zip (only common buckets; wire order untrusted) ────────


def test_only_common_buckets_align_and_newest_drives_the_current_value() -> None:
    # Crowd and top share 21 buckets; each carries one extra non-common bucket
    # that must be dropped by the join (crowd oldest-only, top newest-only).
    shared_crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    shared_top = [1.6] * 21
    crowd_rows = _lsr_history_rows(shared_crowd)
    top_rows = _lsr_history_rows(shared_top)
    # Top gets an extra newer, unmatched bucket (5m past the shared newest).
    top_rows.append(
        {
            "longShortRatio": "9.9",
            "timestamp": int((DERIVED_NOW + timedelta(minutes=5)).timestamp() * 1000),
        }
    )
    # Crowd rows reversed on the wire — ordering must not be trusted.
    crowd_rows.reverse()
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(json.dumps(crowd_rows)),
            TOP_LSR_PATH: _derived_response(
                json.dumps(top_rows),
                received_time=DERIVED_RECEIVED_AT + timedelta(minutes=5),
            ),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_divergence_fields("BTCUSDT")
    divergence = fields[CROWD_TOP_DIVERGENCE_FIELD]

    # The unmatched top 9.9 bucket has no crowd partner -> excluded; the newest
    # *common* bucket (crowd 2.4 vs top 1.6 at DERIVED_NOW) is the current value.
    assert divergence.meta.event_time == DERIVED_NOW
    assert divergence.value == pytest.approx(math.log(2.4) - math.log(1.6))


def test_no_common_bucket_fails_closed_missing() -> None:
    # Offset top buckets by 1 minute so no timestamp matches crowd.
    crowd_rows = _lsr_history_rows([1.6] * 21)
    top_rows = _lsr_history_rows(
        [1.5] * 21, newest=DERIVED_NOW + timedelta(minutes=1)
    )
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(json.dumps(crowd_rows)),
            TOP_LSR_PATH: _derived_response(
                json.dumps(top_rows),
                received_time=DERIVED_RECEIVED_AT + timedelta(minutes=1),
            ),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_divergence_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.MISSING
        assert observed.value is None
        assert "no_aligned_divergence_bucket" in observed.meta.errors


# ── fail-closed: min_samples, MAD, fetch failure, future skew ────────────────


def test_insufficient_baseline_fails_closed_missing() -> None:
    # 20 aligned buckets -> baseline of 19 (< min_samples 20) -> z undefined.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(19)] + [2.4]
    source, _ = _divergence_source(crowd, [1.6] * 20)

    fields = source.positioning_divergence_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.MISSING
        assert observed.value is None
        assert "insufficient_divergence_baseline" in observed.meta.errors


def test_zero_mad_baseline_fails_closed_missing() -> None:
    # A flat baseline (all divergences identical) has MAD 0 -> z undefined.
    source, _ = _divergence_source([1.6] * 20 + [2.4], [1.6] * 21)

    fields = source.positioning_divergence_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.MISSING
        assert observed.value is None
        assert "insufficient_divergence_baseline" in observed.meta.errors


@pytest.mark.parametrize("failing_path", (LSR_PATH, TOP_LSR_PATH))
def test_either_fetch_failure_fails_closed_both_fields(failing_path) -> None:
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    responses = {
        LSR_PATH: _derived_response(json.dumps(_lsr_history_rows(crowd))),
        TOP_LSR_PATH: _derived_response(json.dumps(_lsr_history_rows([1.6] * 21))),
    }
    responses[failing_path] = _derived_response("oops", status=500)
    source = BinancePublicRestSource(transport=RecordingTransport(responses))

    fields = source.positioning_divergence_fields("BTCUSDT")

    assert set(fields) == {CROWD_TOP_DIVERGENCE_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD}
    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.UNAVAILABLE
        assert observed.value is None


def test_empty_top_history_fails_closed_missing() -> None:
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(json.dumps(_lsr_history_rows([1.6] * 21))),
            TOP_LSR_PATH: _derived_response("[]"),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_divergence_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.MISSING
        assert observed.value is None


def test_future_newest_bucket_beyond_skew_is_invalid_not_valid() -> None:
    # Newest common bucket 120s ahead of the receive clock -> lookahead guard.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    received = DERIVED_NOW - timedelta(seconds=120)
    source, _ = _divergence_source(crowd, [1.6] * 21, received_time=received)

    fields = source.positioning_divergence_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.INVALID
        assert observed.value is None
        assert "future_source_timestamp" in observed.meta.errors


@pytest.mark.parametrize(
    ("crowd_received", "top_received"),
    (
        (DERIVED_RECEIVED_AT, DERIVED_RECEIVED_AT + timedelta(seconds=60)),
        (DERIVED_RECEIVED_AT + timedelta(seconds=60), DERIVED_RECEIVED_AT),
    ),
)
def test_derived_receive_clock_is_the_earlier_leg_conservative(
    crowd_received, top_received
) -> None:
    # The pair fuses two independent fetches, so its emitted receive clock must be
    # the *earlier*-received leg — never the top leg alone. Reporting the earlier
    # clock keeps the downstream receive-age gate conservative: a laggard fetch
    # cannot look fresh behind a newer one.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows(crowd)), received_time=crowd_received
            ),
            TOP_LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows([1.6] * 21)), received_time=top_received
            ),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_divergence_fields("BTCUSDT")

    earliest = min(crowd_received, top_received)
    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.VALID
        assert observed.meta.received_time == earliest


def test_derived_skew_guard_binds_on_the_earlier_leg() -> None:
    # Newest bucket 5s ahead of the earlier receive clock (skew > 1s tolerance) but
    # behind the later one. Using the earlier leg (conservative) grades the
    # lookahead INVALID; the older top-only clock would have wrongly passed it.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    early = DERIVED_NOW - timedelta(seconds=5)  # earlier leg -> event is +5s ahead
    late = DERIVED_NOW + timedelta(seconds=5)  # later leg -> event is 5s behind
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows(crowd)), received_time=early
            ),
            TOP_LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows([1.6] * 21)), received_time=late
            ),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_divergence_fields("BTCUSDT")

    for observed in fields.values():
        assert observed.meta.quality is FieldQuality.INVALID
        assert "future_source_timestamp" in observed.meta.errors


@pytest.mark.parametrize(
    "method_name",
    ("top_long_short_ratio_field", "positioning_divergence_fields", "positioning_fields"),
)
def test_derived_methods_reject_malformed_symbol_before_any_request(method_name) -> None:
    source, transport = _divergence_source([1.6] * 21, [1.5] * 21)

    with pytest.raises(ValueError):
        getattr(source, method_name)("btcusdt")
    assert transport.requests == []


# ── D-2: the crowd endpoint serves the latest field AND the window from ONE fetch ──


def test_positioning_fields_issues_exactly_one_get_per_ratio_endpoint() -> None:
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    source, transport = _divergence_source(crowd, [1.6] * 21)

    source.positioning_fields("BTCUSDT")

    paths = [urlsplit(request.url).path for request in transport.requests]
    assert paths.count(LSR_PATH) == 1
    assert paths.count(TOP_LSR_PATH) == 1
    # D-3: the unit-matched leg is one MORE endpoint, still exactly one GET (and the crowd
    # window it is joined against is the same single fetch, not a second one).
    assert paths.count(TOP_ACCOUNT_LSR_PATH) == 1
    for request in transport.requests:
        assert request.method == "GET"
        query = dict(parse_qsl(urlsplit(request.url).query))
        assert query["limit"] == "288"


def test_positioning_fields_lsr_matches_the_dedicated_single_row_producer() -> None:
    # The de-duplication is a routing change, so the graded result must be indistinguishable from
    # the dedicated limit=1 producer on the same feed: value, event_time AND quality.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    source, _ = _divergence_source(crowd, [1.6] * 21)

    shared = source.positioning_fields("BTCUSDT")["long_short_ratio"]
    dedicated = source.long_short_ratio_field("BTCUSDT")["long_short_ratio"]

    assert shared.value == pytest.approx(2.4) == pytest.approx(dedicated.value)
    assert shared.meta.event_time == dedicated.meta.event_time == DERIVED_NOW
    assert shared.meta.quality is dedicated.meta.quality is FieldQuality.VALID


def test_positioning_fields_returns_the_full_field_set_including_the_pair() -> None:
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    source, _ = _divergence_source(crowd, [1.6] * 21)

    fields = source.positioning_fields("BTCUSDT")

    assert set(fields) == {
        "long_short_ratio",
        CROWD_TOP_DIVERGENCE_FIELD,
        CROWD_TOP_DIVERGENCE_Z_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    }
    assert all(observed.meta.quality is FieldQuality.VALID for observed in fields.values())


def test_a_top_leg_failure_drops_only_the_pair_not_the_crowd_field() -> None:
    # The pair is atomic because it genuinely needs both legs; the crowd field needs only the
    # crowd leg. Sharing one fetch must not widen the atomic drop.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(json.dumps(_lsr_history_rows(crowd))),
            TOP_LSR_PATH: _derived_response("", status=503),
            TOP_ACCOUNT_LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows([1.6] * 21))
            ),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_fields("BTCUSDT")

    assert fields["long_short_ratio"].meta.quality is FieldQuality.VALID
    assert fields["long_short_ratio"].value == pytest.approx(2.4)
    for name in (CROWD_TOP_DIVERGENCE_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD):
        assert fields[name].meta.quality is not FieldQuality.VALID
        assert fields[name].value is None
    # D-3: the two pairs are independent legs of the same crowd window — the position leg's
    # outage must not drop the unit-matched pair with it.
    for name in (CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD, CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD):
        assert fields[name].meta.quality is FieldQuality.VALID
        assert fields[name].value is not None


def test_a_crowd_leg_failure_grades_every_field_that_reads_it() -> None:
    # One whole-response failure is one fact: every field derived from that endpoint fails with
    # it, and the top endpoint is not even asked (nothing usable could come of it).
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response("", status=503),
            TOP_LSR_PATH: _derived_response(json.dumps(_lsr_history_rows([1.6] * 21))),
            TOP_ACCOUNT_LSR_PATH: _derived_response(
                json.dumps(_lsr_history_rows([1.55] * 21))
            ),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_fields("BTCUSDT")

    assert set(fields) == {
        "long_short_ratio",
        CROWD_TOP_DIVERGENCE_FIELD,
        CROWD_TOP_DIVERGENCE_Z_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    }
    for observed in fields.values():
        assert observed.value is None
        assert observed.meta.quality is FieldQuality.UNAVAILABLE
        assert "http_status:503" in observed.meta.errors
    assert [urlsplit(r.url).path for r in transport.requests] == [LSR_PATH]


# ── D-3: the unit-matched (account vs account) divergence pair ───────────────
#
# The pre-D-3 pair divides the crowd ACCOUNT ratio by the top-trader POSITION ratio, so its
# logarithm mixes "how many accounts are long" with "how much notional is long". D-3 adds the
# unit-matched reading from ``topLongShortAccountRatio`` beside it (the old pair is kept: its
# consumers and its rolling z baseline depend on it).


def test_top_account_pair_is_unit_matched_and_reads_the_account_endpoint() -> None:
    # Three DISTINCT legs, so a pair built from the wrong endpoint cannot pass by coincidence.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    source, transport = _divergence_source(crowd, [1.9] * 21, account_values=[1.5] * 21)

    fields = source.positioning_fields("BTCUSDT")
    divergence = fields[CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD]
    z_score = fields[CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD]

    # ln(crowd ACCOUNT ratio / top ACCOUNT ratio) — the account leg, not the position leg.
    assert divergence.value == pytest.approx(math.log(2.4) - math.log(1.5))
    # ...and the legacy pair still reads the position leg from the same crowd window.
    assert fields[CROWD_TOP_DIVERGENCE_FIELD].value == pytest.approx(
        math.log(2.4) - math.log(1.9)
    )
    for observed in (divergence, z_score):
        assert observed.meta.quality is FieldQuality.VALID
        assert observed.meta.event_time == DERIVED_NOW  # newest common bucket
        assert observed.meta.received_time == DERIVED_RECEIVED_AT
        assert observed.value is not None

    account_requests = [
        request
        for request in transport.requests
        if urlsplit(request.url).path == TOP_ACCOUNT_LSR_PATH
    ]
    assert len(account_requests) == 1
    assert account_requests[0].method == "GET"
    assert account_requests[0].url.startswith("https://fapi.binance.com/")
    assert dict(parse_qsl(urlsplit(account_requests[0].url).query)) == {
        "symbol": "BTCUSDT",
        "period": "5m",
        "limit": "288",
    }


def test_top_account_z_baseline_excludes_its_own_bucket() -> None:
    # Lookahead discipline: baseline = rows[:-1], current = rows[-1]. Self-inclusion would
    # still produce a finite number, so the second assertion proves the first is not vacuous.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    account = [1.5] * 21
    source, _ = _divergence_source(crowd, [1.6] * 21, account_values=account)

    z_score = source.positioning_fields("BTCUSDT")[CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD]

    divs = _divergences(crowd, account)
    assert z_score.value == pytest.approx(
        _robust_zscore(divs[-1], divs[:-1], min_samples=20)
    )
    assert z_score.value != pytest.approx(
        _robust_zscore(divs[-1], divs, min_samples=20)
    )


def test_top_account_pair_future_bucket_beyond_skew_is_invalid_not_valid() -> None:
    # Same defence-in-depth as the legacy pair: a bucket leading the receive clock by more
    # than the skew tolerance never grades VALID (value dropped alongside the label).
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    source, _ = _divergence_source(
        crowd,
        [1.6] * 21,
        account_values=[1.5] * 21,
        received_time=DERIVED_NOW - timedelta(seconds=120),
    )

    fields = source.positioning_fields("BTCUSDT")

    for name in (
        CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    ):
        assert fields[name].meta.quality is FieldQuality.INVALID
        assert fields[name].value is None
        assert "future_source_timestamp" in fields[name].meta.errors


def test_top_account_leg_failure_leaves_the_legacy_pair_and_crowd_field_intact() -> None:
    # The added third leg must not widen any existing atomic drop: its outage is scoped to
    # its own pair (the legacy pair genuinely needs only the crowd + position legs).
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    transport = RecordingTransport(
        {
            LSR_PATH: _derived_response(json.dumps(_lsr_history_rows(crowd))),
            TOP_LSR_PATH: _derived_response(json.dumps(_lsr_history_rows([1.6] * 21))),
            TOP_ACCOUNT_LSR_PATH: _derived_response("", status=503),
        }
    )
    source = BinancePublicRestSource(transport=transport)

    fields = source.positioning_fields("BTCUSDT")

    assert fields["long_short_ratio"].meta.quality is FieldQuality.VALID
    assert fields["long_short_ratio"].value == pytest.approx(2.4)
    for name in (CROWD_TOP_DIVERGENCE_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD):
        assert fields[name].meta.quality is FieldQuality.VALID
        assert fields[name].value is not None
    for name in (
        CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    ):
        assert fields[name].meta.quality is FieldQuality.UNAVAILABLE
        assert fields[name].value is None
        assert "http_status:503" in fields[name].meta.errors


def test_top_account_pair_is_absent_from_the_dedicated_divergence_producer() -> None:
    # ``positioning_divergence_fields`` is the legacy-pair-only entry point (its callers,
    # e.g. the RF3 end-to-end test, feed a two-route transport). D-3 must not silently make
    # it require a third endpoint — the new pair is produced by ``positioning_fields``.
    crowd = [1.6 + (0.05 if i % 2 else -0.05) for i in range(20)] + [2.4]
    source, transport = _divergence_source(crowd, [1.6] * 21, account_values=[1.5] * 21)

    fields = source.positioning_divergence_fields("BTCUSDT")

    assert set(fields) == {CROWD_TOP_DIVERGENCE_FIELD, CROWD_TOP_DIVERGENCE_Z_FIELD}
    assert TOP_ACCOUNT_LSR_PATH not in {
        urlsplit(request.url).path for request in transport.requests
    }


# ── bookTicker / depth fetchers (I-3c feasibility inputs) ────────────────────

from auto_trade.observe.models import BookLevel, OrderBookSnapshot  # noqa: E402
from auto_trade.observe.sources.binance_rest import (  # noqa: E402
    BOOK_TICKER_PATH,
    DEPTH_PATH,
    BookTickerQuote,
    book_ticker_from_payload,
    depth_to_book,
)

_BOOK_TICKER_MS = 1784319146000
_BOOK_TICKER_BODY = json.dumps(
    {
        "symbol": "BTCUSDT",
        "bidPrice": "99.90",
        "bidQty": "5.0",
        "askPrice": "100.10",
        "askQty": "7.0",
        "time": _BOOK_TICKER_MS,
        "lastUpdateId": 123,
    }
)
_DEPTH_BODY = json.dumps(
    {
        "lastUpdateId": 456,
        "E": _BOOK_TICKER_MS,
        "T": _BOOK_TICKER_MS,
        "bids": [["99.90", "5.0"], ["99.80", "3.0"]],
        "asks": [["100.10", "7.0"], ["100.20", "4.0"]],
    }
)


def test_book_ticker_parses_touch_and_is_non_crossed() -> None:
    transport = RecordingTransport({BOOK_TICKER_PATH: _response(_BOOK_TICKER_BODY)})
    source = BinancePublicRestSource(transport=transport)

    quote = source.book_ticker("BTCUSDT")

    assert isinstance(quote, BookTickerQuote)
    assert quote.symbol == "BTCUSDT"
    assert quote.bid_price == pytest.approx(99.90)
    assert quote.ask_price == pytest.approx(100.10)
    assert quote.bid_quantity == pytest.approx(5.0)
    assert quote.ask_quantity == pytest.approx(7.0)
    assert quote.event_time == datetime.fromtimestamp(
        _BOOK_TICKER_MS / 1000.0, tz=timezone.utc
    )


def test_book_ticker_rejects_crossed_wire_book() -> None:
    with pytest.raises(ValueError):
        book_ticker_from_payload(
            {
                "symbol": "BTCUSDT",
                "bidPrice": "101.0",
                "bidQty": "1.0",
                "askPrice": "100.0",
                "askQty": "1.0",
                "time": _BOOK_TICKER_MS,
            }
        )


def test_book_ticker_missing_key_fails_closed() -> None:
    with pytest.raises(ValueError):
        book_ticker_from_payload(
            {"symbol": "BTCUSDT", "bidPrice": "100.0", "time": _BOOK_TICKER_MS}
        )


def test_book_ticker_http_error_raises_value_error() -> None:
    transport = RecordingTransport(
        {BOOK_TICKER_PATH: _response("", status=500)}
    )
    source = BinancePublicRestSource(transport=transport)
    with pytest.raises(ValueError):
        source.book_ticker("BTCUSDT")


def test_depth_parses_into_ordered_non_crossed_snapshot() -> None:
    transport = RecordingTransport({DEPTH_PATH: _response(_DEPTH_BODY)})
    source = BinancePublicRestSource(transport=transport)

    book = source.depth("BTCUSDT", 10)

    assert isinstance(book, OrderBookSnapshot)
    assert book.last_update_id == 456
    assert book.bids[0] == BookLevel(99.90, 5.0)
    assert book.asks[0] == BookLevel(100.10, 7.0)
    # Best bid strictly below best ask (non-crossed invariant enforced by the model).
    assert book.bids[0].price < book.asks[0].price


def test_depth_skips_zero_size_levels() -> None:
    book = depth_to_book(
        {
            "lastUpdateId": 1,
            "bids": [["99.9", "5.0"], ["99.8", "0"]],
            "asks": [["100.1", "7.0"]],
        },
        received_at=RECEIVED_AT,
    )
    assert len(book.bids) == 1
    assert book.bids[0] == BookLevel(99.9, 5.0)
    # The transport receive clock is stamped onto the book for the honest shadow-fill
    # lookahead anchor (no timestamp laundering).
    assert book.received_at == RECEIVED_AT


def test_depth_rejects_missing_last_update_id() -> None:
    with pytest.raises(ValueError):
        depth_to_book(
            {"bids": [["99.9", "5.0"]], "asks": [["100.1", "7.0"]]},
            received_at=RECEIVED_AT,
        )


def test_depth_rejects_non_positive_limit() -> None:
    transport = RecordingTransport({DEPTH_PATH: _response(_DEPTH_BODY)})
    source = BinancePublicRestSource(transport=transport)
    with pytest.raises(ValueError):
        source.depth("BTCUSDT", 0)
    assert transport.requests == []


# ── maker 캠페인 슬라이스 A: aggTrades tape 생산자 (설계 SSOT = 07_execute/MAKER_WIRING_DESIGN.md §②) ──


AGG_PATH = "/fapi/v1/aggTrades"


def _agg_rows(start_id: int, count: int, *, start_ms: int = 1784319146000):
    rows = []
    for offset in range(count):
        rows.append(
            {
                "a": start_id + offset,
                "p": f"{65000 + offset}.10",
                "q": "0.250",
                "f": 900 + offset * 3,
                "l": 902 + offset * 3,
                "T": start_ms + offset * 100,
                "m": offset % 2 == 0,
            }
        )
    return rows


def test_agg_trades_page_parses_side_aware_contiguous_tape() -> None:
    import json as _json

    transport = RecordingTransport({AGG_PATH: _response(_json.dumps(_agg_rows(5000, 3)))})
    source = BinancePublicRestSource(transport=transport)
    trades = source.agg_trades("BTCUSDT", from_id=5000)
    assert [t.aggregate_id for t in trades] == [5000, 5001, 5002]
    assert trades[0].buyer_is_maker is True and trades[1].buyer_is_maker is False
    assert trades[0].first_trade_id == 900 and trades[0].last_trade_id == 902
    # 요청 표면: allowlist 경로 + fromId 파라미터, 자격증명 표면 0
    request = transport.requests[-1]
    assert urlsplit(request.url).path == AGG_PATH
    assert "fromId=5000" in request.url and request.method == "GET"


def test_agg_trades_rejects_a_gapped_tape_fail_closed() -> None:
    import json as _json

    rows = _agg_rows(5000, 3)
    rows[2]["a"] = 5004  # 구멍 — "빈 구간에 체결 없음"을 증명 못 하는 tape
    transport = RecordingTransport({AGG_PATH: _response(_json.dumps(rows))})
    source = BinancePublicRestSource(transport=transport)
    with pytest.raises(ValueError, match="contiguous"):
        source.agg_trades("BTCUSDT", from_id=5000)


def test_agg_trades_rejects_malformed_rows_and_seconds_scale_time() -> None:
    import json as _json

    source = BinancePublicRestSource(
        transport=RecordingTransport({AGG_PATH: _response(_json.dumps([{"a": 1}]))})
    )
    with pytest.raises(ValueError, match="malformed"):
        source.agg_trades("BTCUSDT", from_id=1)
    rows = _agg_rows(1, 1)
    rows[0]["T"] = 1784319146  # 초 스케일 오배선
    source = BinancePublicRestSource(
        transport=RecordingTransport({AGG_PATH: _response(_json.dumps(rows))})
    )
    with pytest.raises(ValueError, match="millisecond"):
        source.agg_trades("BTCUSDT", from_id=1)


def test_agg_trades_cursor_params_are_mutually_exclusive() -> None:
    source = BinancePublicRestSource(transport=RecordingTransport({}))
    with pytest.raises(ValueError, match="exactly one"):
        source.agg_trades("BTCUSDT")
    with pytest.raises(ValueError, match="exactly one"):
        source.agg_trades(
            "BTCUSDT", from_id=1, start_time=RECEIVED_AT
        )


def test_agg_trades_start_time_page_uses_ms_epoch() -> None:
    import json as _json

    transport = RecordingTransport({AGG_PATH: _response(_json.dumps(_agg_rows(1, 1)))})
    source = BinancePublicRestSource(transport=transport)
    source.agg_trades("BTCUSDT", start_time=RECEIVED_AT, limit=500)
    url = transport.requests[-1].url
    assert f"startTime={int(RECEIVED_AT.timestamp() * 1000)}" in url
    assert "limit=500" in url


def test_agg_trades_start_time_ceils_submillisecond_acceptance() -> None:
    """A floor would request a trade timestamped before the actual acceptance instant."""
    import json as _json

    accepted_at = RECEIVED_AT + timedelta(microseconds=456)
    transport = RecordingTransport({AGG_PATH: _response(_json.dumps(_agg_rows(1, 1)))})
    source = BinancePublicRestSource(transport=transport)

    source.agg_trades("BTCUSDT", start_time=accepted_at)

    query = dict(parse_qsl(urlsplit(transport.requests[-1].url).query))
    assert int(query["startTime"]) == int(RECEIVED_AT.timestamp() * 1000) + 1


def test_agg_trades_path_is_allowlisted_but_credentials_stay_forbidden() -> None:
    from auto_trade.infra.market_data import PublicMarketDataRequestBuilder

    builder = PublicMarketDataRequestBuilder.binance_usdm()
    request = builder.rest(AGG_PATH, {"symbol": "BTCUSDT", "fromId": 1})
    assert request.method == "GET" and request.url.startswith("https://fapi.binance.com")
    with pytest.raises(ValueError, match="credential"):
        builder.rest(AGG_PATH, {"symbol": "BTCUSDT", "signature": "x"})
    with pytest.raises(ValueError, match="allowlisted"):
        builder.rest("/fapi/v1/order", {"symbol": "BTCUSDT"})
