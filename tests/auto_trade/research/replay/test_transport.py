"""HistoricalTransport 계약 잠금 — 와이어 shape 동일 · PIT(미래봉 차단) · 재현성 · 네트워크 0.

shape 검증은 "키 이름을 눈으로 맞춘다"가 아니라 **프로덕션 소비자에 그대로 물려서** 한다
(`BinancePublicRestSource` = 라이브가 쓰는 파서). 소비자가 파싱하면 shape 가 같은 것이다.
"""
from __future__ import annotations

import ast
import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from auto_trade.app.venue_bracket import (
    EXCHANGE_INFO_PATH,
    fetch_venue_quantity_filters,
    resolve_venue_quantity_filters,
)
from auto_trade.storage.market_data import PublicMarketDataRequestBuilder, PublicRestRequest
from auto_trade.market_data.models import Timeframe
from auto_trade.market_data.quality import FieldQuality
from auto_trade.market_data.sources import binance_rest
from auto_trade.market_data.sources.binance_rest import (
    BOOK_TICKER_PATH,
    DEPTH_PATH,
    FUNDING_RATE_INFO_PATH,
    FUNDING_RATE_HISTORY_PATH,
    GLOBAL_LSR_PATH,
    KLINES_PATH,
    OPEN_INTEREST_PATH,
    PREMIUM_INDEX_PATH,
    TAKER_RATIO_PATH,
    TOP_ACCOUNT_LSR_PATH,
    TOP_LSR_PATH,
    BinancePublicRestSource,
)
from auto_trade.market_data.source_fields import (
    CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
    CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    TOP_LONG_SHORT_RATIO_FIELD,
)
from auto_trade.research.replay import transport as transport_module
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.research.replay.transport import (
    AGG_TRADES_SERIES,
    CAPTURED_DEPTH_SERIES,
    CAPTURED_FUNDING_REPLAY_SOURCE,
    CapturedDepthSnapshot,
    captured_depth_content_digest,
    BOOK_DEPTH_SERIES,
    BOOK_TICKER_SERIES,
    FUNDING_RATE_SERIES,
    KLINES_SERIES,
    MARK_PRICE_KLINES_SERIES,
    METRICS_SERIES,
    HistoricalDatasetGap,
    HistoricalTransport,
    SeriesKey,
)


class _CoveredTape(list):
    """In-memory stand-in for the loader's verified UTC partition coverage contract."""
    coverage_intervals_ms = ()


def _tape(rows, *coverage):
    result = _CoveredTape(rows)
    result.coverage_intervals_ms = coverage
    return result


def _trade(aggregate_id, event_ms, **extra):
    return {"a": aggregate_id, "p": "60000", "q": "3", "f": aggregate_id,
            "l": aggregate_id, "T": event_ms, "m": True, **extra}


def _captured(*, event=None, receipt=None, **payload_extra):
    receipt = receipt or START + timedelta(seconds=3, microseconds=123456)
    source = "passive_measurement_decision_book"
    payload = {"lastUpdateId": 876, "bids": [["60000", "2"], ["59999", "3"]],
               "asks": [["60001", "4"], ["60002", "5"]], **payload_extra}
    return CapturedDepthSnapshot(
        SYMBOL, source, event, receipt, json.dumps(payload),
        captured_depth_content_digest(symbol=SYMBOL, source=source, event_time=event,
                                      received_at=receipt, payload=payload),
    )


SYMBOL = "BTCUSDT"
START = datetime(2026, 3, 1, 0, 0, 0, tzinfo=timezone.utc)
MINUTE_MS = 60_000
BAR_COUNT = 10
_WIRE_FIXTURE = (
    Path(__file__).resolve().parents[2]  # R1: research/replay/ 로 한 겹 깊어졌다
    / "market_data"
    / "fixtures"
    / "binance"
    / "premium_index.json"
)


def _ms(index: int) -> int:
    return int(START.timestamp() * 1000) + index * MINUTE_MS


def _bar(index: int, *, price: float) -> list:
    """Binance USD-M 와이어 kline 행(12칸) — 아카이브가 싣는 형태 그대로."""
    return [
        _ms(index),
        f"{price:.2f}",
        f"{price + 5.0:.2f}",
        f"{price - 5.0:.2f}",
        f"{price + 1.0:.2f}",
        f"{10.0 + index:.3f}",
        _ms(index + 1) - 1,
        f"{(price + 1.0) * (10.0 + index):.4f}",
        100 + index,
        f"{5.0 + index:.3f}",
        f"{(price + 1.0) * (5.0 + index):.4f}",
        "0",
    ]


# metrics 아카이브 = 5분 버킷. 데이터셋은 START 이전 구간까지 실어 divergence baseline
# (>=20 버킷, binance_rest.py:161)이 성립하는 실제 창을 재현한다.
METRICS_BUCKET_MINUTES = 5
METRICS_OFFSETS = tuple(range(-150, 30, METRICS_BUCKET_MINUTES))


def _metrics_row(offset_minutes: int) -> dict:
    """아카이브 metrics CSV 한 행(2026-08-01 실 zip 헤더 그대로)."""
    index = (offset_minutes - METRICS_OFFSETS[0]) // METRICS_BUCKET_MINUTES
    return {
        "create_time": (START + timedelta(minutes=offset_minutes)).strftime(
            "%Y-%m-%d %H:%M:%S"
        ),
        "symbol": SYMBOL,
        "sum_open_interest": f"{100_000.0 + index:.16f}",
        "sum_open_interest_value": f"{6_600_000_000.0 + index:.8f}",
        "count_toptrader_long_short_ratio": f"{1.60 + index / 1000.0:.8f}",
        "sum_toptrader_long_short_ratio": f"{1.50 + index / 1000.0:.8f}",
        "count_long_short_ratio": f"{1.40 + index / 1000.0:.8f}",
        "sum_taker_long_short_vol_ratio": f"{0.90 + index / 1000.0:.8f}",
    }


def _metrics_index(offset_minutes: int) -> int:
    return (offset_minutes - METRICS_OFFSETS[0]) // METRICS_BUCKET_MINUTES


def dataset() -> dict:
    return {
        SeriesKey(METRICS_SERIES, SYMBOL): [
            _metrics_row(offset) for offset in METRICS_OFFSETS
        ],
        SeriesKey(KLINES_SERIES, SYMBOL, "1m"): [
            _bar(index, price=60_000.0 + index) for index in range(BAR_COUNT)
        ],
        SeriesKey(MARK_PRICE_KLINES_SERIES, SYMBOL, "1m"): [
            _bar(index, price=60_010.0 + index) for index in range(BAR_COUNT)
        ],
        SeriesKey(FUNDING_RATE_SERIES, SYMBOL): [
            {"symbol": SYMBOL, "fundingTime": _ms(0), "fundingRate": "0.00010000"},
            {"symbol": SYMBOL, "fundingTime": _ms(480), "fundingRate": "0.00020000"},
        ],
        SeriesKey(BOOK_TICKER_SERIES, SYMBOL): [
            {
                "symbol": SYMBOL,
                "bidPrice": f"{60_000.0 + index:.2f}",
                "bidQty": "3.0",
                "askPrice": f"{60_001.0 + index:.2f}",
                "askQty": "4.0",
                "time": _ms(index),
                "lastUpdateId": 1000 + index,
            }
            for index in range(BAR_COUNT)
        ],
    }


def _wired(minutes: float = 5.0, *, dataset_rows: dict = None):
    clock = VirtualClock(START)
    clock.advance(minutes * 60.0)
    rows = dataset() if dataset_rows is None else dataset_rows
    return clock, HistoricalTransport(clock=clock, dataset=rows)


def _request(path: str, parameters: dict) -> PublicRestRequest:
    return PublicMarketDataRequestBuilder.binance_usdm().rest(path, parameters)


def test_tape_now_boundary_and_1000_same_timestamp_id_tail():
    clock = VirtualClock(START)
    event_ms = _ms(0)
    rows = _tape([_trade(n, event_ms) for n in range(1001)] + [_trade(1001, event_ms + 1)],
                 (event_ms, event_ms + 86400000))
    transport = HistoricalTransport(clock=clock, dataset={SeriesKey(AGG_TRADES_SERIES, SYMBOL): rows})
    def page(**params):
        return transport.fetch(_request(binance_rest.AGG_TRADES_PATH, {"symbol": SYMBOL, **params}))
    first = page(startTime=event_ms, limit=1000)
    assert len(json.loads(first.body)) == 1000
    assert json.loads(first.body)[-1]["a"] == 999
    assert dict(first.headers)[binance_rest.AGG_TRADES_SOURCE_HEADER] == "eventtime_assumed"
    assert dict(first.headers)["x-auto-trade-agg-trades-coverage-through-ms"] == str(event_ms - 1)
    second = page(fromId=1000, limit=1000)
    assert [row["a"] for row in json.loads(second.body)] == [1000]
    assert dict(second.headers)["x-auto-trade-agg-trades-coverage-through-ms"] == str(event_ms)
    assert json.loads(page(fromId=1001).body) == []  # next print is still future
    clock.advance(0.001)
    assert [row["a"] for row in json.loads(page(fromId=1001).body)] == [1001]
    assert json.loads(page(fromId=1002).body) == []  # verified daily archive tail


@pytest.mark.parametrize("coverage", [(), ((0, 1),)])
def test_tape_unknown_or_expired_coverage_cannot_return_a_short_page(coverage):
    clock = VirtualClock(START)
    rows = _tape([_trade(9, _ms(0))], *coverage)
    transport = HistoricalTransport(clock=clock, dataset={SeriesKey(AGG_TRADES_SERIES, SYMBOL): rows})
    with pytest.raises(HistoricalDatasetGap, match="coverage"):
        transport.fetch(_request(binance_rest.AGG_TRADES_PATH, {"symbol": SYMBOL, "startTime": _ms(0)}))


def test_tape_exact_partition_end_is_not_covered_and_missing_tape_is_not_empty():
    clock = VirtualClock(START)
    clock.advance(86400)
    rows = _tape([_trade(9, _ms(0))], (_ms(0), _ms(0) + 86400000))
    request = _request(binance_rest.AGG_TRADES_PATH, {"symbol": SYMBOL, "fromId": 10})
    with pytest.raises(HistoricalDatasetGap, match="coverage"):
        HistoricalTransport(clock=clock, dataset={SeriesKey(AGG_TRADES_SERIES, SYMBOL): rows}).fetch(request)
    with pytest.raises(HistoricalDatasetGap):
        HistoricalTransport(clock=clock, dataset={}).fetch(request)


@pytest.mark.parametrize("extra, expected", [({}, None), ({"nq": "0"}, 0.0), ({"nq": "1.25"}, 1.25)])
def test_tape_preserves_optional_normal_quantity_through_native_consumer(extra, expected):
    clock = VirtualClock(START)
    rows = _tape([_trade(9, _ms(0), **extra)], (_ms(0), _ms(0) + 86400000))
    transport = HistoricalTransport(clock=clock, dataset={SeriesKey(AGG_TRADES_SERIES, SYMBOL): rows})
    trade = BinancePublicRestSource(transport).agg_trades(SYMBOL, start_time=START)[0]
    assert trade.quantity == 3.0
    assert trade.normal_quantity == expected
    assert trade.reception_basis == "archive_event_time_assumed"


def test_capture_receipt_gates_visibility_and_stays_original_after_query_clock_advances():
    from auto_trade.research.replay.book_model import ModeledBook

    clock = VirtualClock(START)
    record = _captured(event=START)
    transport = HistoricalTransport(clock=clock, dataset={SeriesKey(CAPTURED_DEPTH_SERIES, SYMBOL): [record]},
                                    captured_depth_symbols=(SYMBOL,), book_model=ModeledBook())
    request = _request(DEPTH_PATH, {"symbol": SYMBOL, "limit": 1})
    assert transport.fetch(request).status_code == 404
    clock.advance(3.123456)
    response = transport.fetch(request)
    assert response.status_code == 200
    assert response.received_time == record.received_at
    assert response.received_monotonic == pytest.approx(3.123456)
    assert json.loads(response.body)["bids"] == [["60000", "2"]]
    headers = dict(response.headers)
    assert headers["x-auto-trade-depth-basis"] == "CAPTURED_BOOK_LEVELS"
    assert headers["x-auto-trade-depth-content-sha256"] == record.content_sha256
    assert headers["x-auto-trade-depth-content-hash-scope"] == "canonical_capture_document"
    clock.advance(30)
    later = transport.fetch(request)
    assert later.received_time == response.received_time
    assert later.received_monotonic == response.received_monotonic
    book = BinancePublicRestSource(transport).depth(SYMBOL, 1)
    assert book.received_at == record.received_at
    quote = BinancePublicRestSource(transport).book_ticker(SYMBOL)
    assert quote.event_time == START


def test_capture_unknown_event_time_remains_null_and_ticker_is_unavailable():
    clock = VirtualClock(START)
    clock.advance(5)
    record = _captured()
    transport = HistoricalTransport(clock=clock, dataset={SeriesKey(CAPTURED_DEPTH_SERIES, SYMBOL): [record]},
                                    captured_depth_symbols=(SYMBOL,))
    response = transport.fetch(_request(DEPTH_PATH, {"symbol": SYMBOL}))
    assert response.status_code == 200
    assert "T" not in json.loads(response.body) and "E" not in json.loads(response.body)
    assert dict(response.headers)["x-auto-trade-depth-event-time"] == ""
    assert transport.fetch(_request(BOOK_TICKER_PATH, {"symbol": SYMBOL})).status_code == 404


@pytest.mark.parametrize("rows", [None, []])
def test_declared_capture_absence_never_falls_back_to_model(rows):
    from auto_trade.research.replay.book_model import ModeledBook

    clock = VirtualClock(START)
    clock.advance(300)
    data = dataset()
    if rows is not None:
        data[SeriesKey(CAPTURED_DEPTH_SERIES, SYMBOL)] = rows
    transport = HistoricalTransport(clock=clock, dataset=data, book_model=ModeledBook(),
                                    captured_depth_symbols=(SYMBOL,))
    for path in (DEPTH_PATH, BOOK_TICKER_PATH):
        assert transport.fetch(_request(path, {"symbol": SYMBOL})).status_code == 404


def test_capture_rejects_future_event_and_disagreement_with_retained_wire_event():
    with pytest.raises(ValueError, match="follows original receipt"):
        _captured(event=START + timedelta(seconds=5))
    with pytest.raises(ValueError, match="wire event"):
        _captured(T=_ms(0))
    with pytest.raises(ValueError, match="disagrees"):
        _captured(event=START, T=_ms(0) + 1)


def test_capture_source_frame_identity_is_hash_bound_and_checked_against_receipt():
    from dataclasses import replace

    record = _captured()
    frame = f"depth:{SYMBOL}:876:{record.received_at.isoformat()}"
    def with_frame(value):
        return replace(record, source_frame_id=value, content_sha256=captured_depth_content_digest(
            symbol=record.symbol, source=record.source, event_time=record.event_time,
            received_at=record.received_at, payload=json.loads(record.payload_json), source_frame_id=value))
    assert with_frame(frame).source_frame_id == frame
    with pytest.raises(ValueError, match="checksum"):
        replace(record, source_frame_id=frame)
    with pytest.raises(ValueError, match="update ID"):
        with_frame(frame.replace(":876:", ":877:"))
    with pytest.raises(ValueError, match="original receipt"):
        with_frame(f"depth:{SYMBOL}:876:{START.isoformat()}")


def test_capture_before_monotonic_origin_is_unavailable_without_receipt_relabeling():
    clock = VirtualClock(START + timedelta(seconds=10))
    record = _captured()
    transport = HistoricalTransport(clock=clock, dataset={SeriesKey(CAPTURED_DEPTH_SERIES, SYMBOL): [record]},
                                    captured_depth_symbols=(SYMBOL,))
    response = transport.fetch(_request(DEPTH_PATH, {"symbol": SYMBOL}))
    assert response.status_code == 404
    assert "monotonic origin" in response.body


def test_captured_funding_mark_survives_conflicting_candle_anchor_and_query_time_changes():
    rows = dataset()
    original = {"symbol": SYMBOL, "fundingTime": _ms(0), "fundingRate": "-0.00001",
                "markPrice": "2466.98020155", "_markPriceSource": CAPTURED_FUNDING_REPLAY_SOURCE,
                "_captureReceivedAt": (START + timedelta(days=1)).isoformat(),
                "_replayAvailability": "eventtime_assumed"}
    rows[SeriesKey(FUNDING_RATE_SERIES, SYMBOL)] = [original]
    clock, transport = _wired(dataset_rows=rows)
    # The candle anchor is ~60000; capture charge mark must remain ~2467.
    request = _request(FUNDING_RATE_HISTORY_PATH, {"symbol": SYMBOL})
    first = json.loads(transport.fetch(request).body)[0]
    clock.advance(60)
    second = json.loads(transport.fetch(request).body)[0]
    assert first == second == original


# -- shape parity with the live wire -----------------------------------------


def test_production_parser_consumes_klines_and_book_ticker_unchanged() -> None:
    _, transport = _wired()
    source = BinancePublicRestSource(transport)

    candles = source.klines(SYMBOL, Timeframe.M1, 100)
    assert len(candles) == 5  # 00:00~00:04 만 확정 (00:05 봉은 형성 중)
    assert candles[0].open_time == START
    assert candles[-1].close_time == START + timedelta(minutes=5)
    assert candles[-1].close == pytest.approx(60_005.0)
    # 와이어 인덱스 7~10(order-flow)까지 같은 자리에 실려야 파서가 집는다.
    assert candles[0].trade_count == 100
    assert candles[0].taker_buy_volume == pytest.approx(5.0)

    # 호가 프린트는 봉과 달리 '찍힌 순간'에 알려진다 → now 와 동각인 행까지 포함.
    quote = source.book_ticker(SYMBOL)
    assert quote.symbol == SYMBOL
    assert quote.bid_price == pytest.approx(60_005.0)
    assert quote.ask_price == pytest.approx(60_006.0)
    assert quote.event_time == START + timedelta(minutes=5)


def test_premium_index_payload_matches_the_recorded_wire_object() -> None:
    clock, transport = _wired()
    source = BinancePublicRestSource(transport)

    fields = source.premium_index_fields(SYMBOL)
    assert fields["mark_price"].meta.quality is FieldQuality.VALID
    assert fields["mark_price"].value == pytest.approx(60_015.0)
    assert fields["funding_rate"].meta.quality is FieldQuality.VALID
    assert fields["funding_rate"].value == pytest.approx(0.0001)

    payload = json.loads(
        transport.fetch(_request(PREMIUM_INDEX_PATH, {"symbol": SYMBOL})).body
    )
    wire_keys = set(json.loads(_WIRE_FIXTURE.read_text(encoding="utf-8")))
    # 소비자가 읽는 키는 전부 있고(binance_rest.py:130-133 + ts key), 와이어에 없는 키는
    # 하나도 만들어내지 않는다(0-A: 역사 소스 없는 필드는 생략이지 날조가 아니다).
    assert {"symbol", "markPrice", "lastFundingRate", "time"} <= set(payload)
    assert set(payload) <= wire_keys
    assert isinstance(payload["time"], int)
    assert isinstance(payload["markPrice"], str)


def test_funding_history_uses_the_same_instant_archived_mark_boundary() -> None:
    _, transport = _wired()
    facts = BinancePublicRestSource(transport).funding_rate_history(SYMBOL)

    assert len(facts) == 1
    assert facts[0].settlement_at == START
    assert facts[0].mark_price == pytest.approx(60_010.0)
    assert facts[0].source == "binance_archive_mark_1m_boundary_open"


def test_funding_info_static_default_is_served_with_honest_replay_provenance() -> None:
    clock, transport = _wired()
    source = BinancePublicRestSource(transport, monotonic=clock.monotonic)
    history = source.funding_rate_history(SYMBOL)

    response = transport.fetch(_request(FUNDING_RATE_INFO_PATH, {}))
    schedule = source.funding_schedule(SYMBOL, history)

    assert response.status_code == 200 and response.body == "[]"
    assert response.received_time == clock.now()
    assert FUNDING_RATE_INFO_PATH in transport.served_paths
    assert schedule is not None and schedule.interval_hours == 8
    assert schedule.source == "replay_static_default_8h"


def _funding_dataset(*settlements: int) -> dict:
    """표준 데이터셋 + 정산 시각만 갈아끼운 fundingRate 시리즈."""
    rows = dataset()
    rows[SeriesKey(FUNDING_RATE_SERIES, SYMBOL)] = [
        {"fundingTime": stamp, "fundingRate": "0.00010000"} for stamp in settlements
    ]
    return rows


def _funding_rows(transport) -> list:
    return json.loads(
        transport.fetch(_request(FUNDING_RATE_HISTORY_PATH, {"symbol": SYMBOL})).body
    )


def test_funding_mark_resolution_covers_millisecond_settlement_jitter() -> None:
    """구시대 아카이브의 ms 지터 정산도 **그 순간 알 수 있던** mark 를 얻는다 (5년 창 tick 0).

    실측 근거: BTCUSDT 2021-08 fundingRate 첫 행 ``calc_time=1627776000005``
    (= 2021-08-01T00:00:00.005Z)인데 mark 1m 첫 봉은 openTime ``1627776000000``. 정산이 창의
    **첫 봉 안에서** 일어나면 ①정확 일치도 ②직전 종가(앞선 봉이 없다)도 못 잡아 종전에는
    ``HistoricalDatasetGap`` → 런 중단이었다(5년 배치가 tick 0 에서 죽은 원인).
    5년 창 5,478 정산 중 44.7%가 1m 격자 밖이다.
    """
    # 창의 첫 봉(00:00~00:00:59.999) 안에서 5ms 늦게 정산 — 5년 데이터의 첫 행과 같은 모양.
    jittered = _ms(0) + 5
    _, transport = _wired(dataset_rows=_funding_dataset(jittered))

    rows = _funding_rows(transport)
    assert len(rows) == 1
    assert rows[0]["fundingTime"] == jittered
    # 덮는 봉의 **시가** = openTime(정산보다 5ms 앞선 프린트) → 미래 정보가 아니다.
    assert rows[0]["markPrice"] == "60010.00"
    assert rows[0]["_markPriceSource"] == "binance_archive_mark_1m_covering_open"

    fact = BinancePublicRestSource(transport).funding_rate_history(SYMBOL)[0]
    assert fact.mark_price == pytest.approx(60_010.0)
    # PIT: 붙은 mark 의 출처 시각(봉 openTime)이 정산 시각을 앞선다.
    assert _ms(0) <= jittered


def test_jittered_settlement_after_the_first_bar_still_uses_the_prior_close() -> None:
    """첫 봉 밖의 지터 정산은 **종전 그대로** 직전 종가로 풀린다 (판정 이동 금지).

    새 팔(덮는 봉)을 직전 종가보다 먼저 두면 이미 ②로 풀리던 정산이 전부 옮겨간다 —
    30일 창만 해도 93건 중 34건이 1m 격자 밖이라 그 런의 성적표 바이트가 달라진다.
    그래서 세 번째 팔은 ①②가 모두 빈 자리에서만 쓴다.
    """
    jittered = _ms(3) + 7
    _, transport = _wired(dataset_rows=_funding_dataset(jittered))

    rows = _funding_rows(transport)
    assert len(rows) == 1
    # 직전(index 2) 봉의 종가 = price + 1.0 = 60_013.00 — 덮는 봉(index 3)의 시가가 아니다.
    assert rows[0]["markPrice"] == "60013.00"
    assert rows[0]["_markPriceSource"] == "binance_archive_mark_1m_prior_close"


def test_settlement_exactly_on_a_bar_open_keeps_the_boundary_print() -> None:
    """정산이 봉 시작과 정확히 같으면 종전 ①팔(경계 프린트) 그대로 — 문자열까지 불변."""
    _, transport = _wired(dataset_rows=_funding_dataset(_ms(0), _ms(3)))

    rows = _funding_rows(transport)
    assert [row["_markPriceSource"] for row in rows] == [
        "binance_archive_mark_1m_boundary_open",
        "binance_archive_mark_1m_boundary_open",
    ]
    assert [row["markPrice"] for row in rows] == ["60010.00", "60013.00"]


def test_settlement_predating_every_mark_bar_still_fails_loudly() -> None:
    """정산이 첫 봉보다도 앞서면 데이터셋에 PIT 증거가 없다 — 종전대로 크게 실패.

    월 파티션 fundingRate 와 일 파티션 klines 의 창이 어긋나면(월 중간에서 시작하는
    데이터셋) 이 자리가 열린다. 지어낸 mark 로 덮지 않는다 — 데이터셋 결함이므로 런이 선다.
    """
    _, transport = _wired(dataset_rows=_funding_dataset(_ms(0) - 60_000))

    with pytest.raises(HistoricalDatasetGap, match="predates every PIT mark"):
        transport.fetch(_request(FUNDING_RATE_HISTORY_PATH, {"symbol": SYMBOL}))


def test_short_window_funding_history_skips_unsupported_month_prefix_but_keeps_anchor() -> None:
    """A monthly archive prefix outside the causal mark seed cannot kill tick zero."""
    unsupported = _ms(0) - 8 * 60 * 60 * 1000
    anchor = _ms(0)
    later = _ms(3)
    _, transport = _wired(
        dataset_rows=_funding_dataset(unsupported, anchor, later)
    )

    rows = _funding_rows(transport)
    assert [row["fundingTime"] for row in rows] == [anchor, later]
    assert all(int(row["fundingTime"]) >= _ms(0) for row in rows)
    assert rows[0]["_markPriceSource"] == "binance_archive_mark_1m_boundary_open"


def test_response_clocks_come_from_the_virtual_timeline() -> None:
    clock, transport = _wired()

    response = transport.fetch(_request(BOOK_TICKER_PATH, {"symbol": SYMBOL}))

    assert response.status_code == 200
    assert response.received_time == clock.now()
    # cache_age(quality.py:102) 가 음수/거대값이 되지 않으려면 같은 좌표계여야 한다.
    assert response.received_monotonic == pytest.approx(clock.monotonic())


# -- PIT: lookahead 차단 (S0) --------------------------------------------------


def test_forming_bar_is_never_served_and_appears_only_after_it_closes() -> None:
    clock, transport = _wired(minutes=5.0)

    body = transport.fetch(
        _request(KLINES_PATH, {"symbol": SYMBOL, "interval": "1m", "limit": 100})
    ).body
    assert [row[0] for row in json.loads(body)] == [_ms(i) for i in range(5)]

    clock.advance(59.999)  # 아직 00:05 봉의 마지막 밀리초 전
    body = transport.fetch(
        _request(KLINES_PATH, {"symbol": SYMBOL, "interval": "1m", "limit": 100})
    ).body
    assert [row[0] for row in json.loads(body)] == [_ms(i) for i in range(5)]

    clock.advance(0.001)  # 00:06:00.000 = 00:05 봉 확정
    body = transport.fetch(
        _request(KLINES_PATH, {"symbol": SYMBOL, "interval": "1m", "limit": 100})
    ).body
    assert [row[0] for row in json.loads(body)] == [_ms(i) for i in range(6)]


def test_explicit_window_cannot_reach_past_the_virtual_now() -> None:
    _, transport = _wired(minutes=5.0)

    body = transport.fetch(
        _request(
            KLINES_PATH,
            {
                "symbol": SYMBOL,
                "interval": "1m",
                "startTime": _ms(2),
                "endTime": _ms(BAR_COUNT),  # 데이터셋 끝까지 요구해도
                "limit": 1000,
            },
        )
    ).body
    assert [row[0] for row in json.loads(body)] == [_ms(2), _ms(3), _ms(4)]


def test_latest_row_selection_ignores_wire_order_and_future_rows() -> None:
    clock = VirtualClock(START)
    clock.advance(300.0)
    rows = dataset()[SeriesKey(BOOK_TICKER_SERIES, SYMBOL)]
    shuffled = list(reversed(rows))
    transport = HistoricalTransport(
        clock=clock,
        dataset={
            SeriesKey(BOOK_TICKER_SERIES, SYMBOL): shuffled,
        },
    )

    payload = json.loads(
        transport.fetch(_request(BOOK_TICKER_PATH, {"symbol": SYMBOL})).body
    )
    assert payload["time"] == _ms(5)


def test_latest_row_cache_tracks_a_monotonic_now_exactly_and_survives_rewind() -> None:
    """스탬프 시리즈 캐시는 now 를 좌표로 쓸 뿐 상태를 앞으로 흘리지 않는다.

    ``_latest_row`` 는 premiumIndex(=매 프레임)와 bookTicker 를 떠받치는데, 종전에는 요청마다
    시리즈 전 행을 훑어 최댓값을 찾았다(5년 창 fundingRate 5,478행 × 매 틱). 정렬 좌표 + bisect
    로 바꾸면서 잠글 세 가지:

    ① **경계 정확도** — 리플레이 시각은 단조 전진하므로 캐시가 데워진 transport 와 그 시각에
       갓 만든 transport 의 응답이 매 경계에서 바이트 동일해야 한다(캐시가 값을 옮기지 않는다).
    ② **역행 안전** — 시각이 뒤로 가도(같은 인스턴스가 과거 좌표로 조회된다: funding 경계 조회가
       바로 그 경로다 — ``_funding_wire_row`` 는 now 가 아니라 *정산 시각*으로 봉을 묻는다)
       앞선 조회의 결과가 새어 들어오면 안 된다.
    ③ **같은 now 반복** — 한 틱 안에서 6개 레인이 같은 시각으로 여러 번 조회한다. 같은 좌표는
       항상 같은 바이트여야 한다(레인 순서가 성적표를 바꾸면 재현성이 깨진다).
    """
    paths = (
        _request(PREMIUM_INDEX_PATH, {"symbol": SYMBOL}),
        _request(BOOK_TICKER_PATH, {"symbol": SYMBOL}),
    )
    warm_clock, warm = _wired(minutes=0.0)

    # ① 단조 전진: 매 경계에서 cold 기준과 대조.
    seen: dict = {}
    for minutes in range(1, 10):
        warm_clock.advance(60.0)
        _cold_clock, cold = _wired(minutes=float(minutes))
        for request in paths:
            body = warm.fetch(request).body
            assert body == cold.fetch(request).body
            seen[(minutes, request.url)] = body

    # ② 역행: 시계는 뒤로 못 가지만(VirtualClock.advance 가 음수를 거부한다) **좌표는 뒤로 온다** —
    #    funding 경계 조회가 now 가 아니라 정산 시각으로 봉을 묻는 실제 경로다
    #    (transport.py ``_funding_wire_row`` → ``_closed_bars(now_ms=funding_time)``).
    #    그래서 "now 는 단조"라는 가정 위에 커서를 얹으면 이 경로에서 바로 깨진다.
    for minutes in (8, 5, 2, 9):
        past_ms = int((START + timedelta(minutes=minutes)).timestamp() * 1000)
        _cold_clock, cold = _wired(minutes=float(minutes))
        assert warm._premium_index_payload(
            {"symbol": SYMBOL}, now_ms=past_ms
        ) == cold._premium_index_payload({"symbol": SYMBOL}, now_ms=past_ms)
        assert warm._book_ticker_payload(
            {"symbol": SYMBOL}, now_ms=past_ms
        ) == cold._book_ticker_payload({"symbol": SYMBOL}, now_ms=past_ms)

    # ③ 같은 now 반복 = 한 틱 안 여러 레인.
    for request in paths:
        bodies = {warm.fetch(request).body for _lane in range(6)}
        assert len(bodies) == 1


def test_required_series_gap_fails_loudly_instead_of_faking_a_row() -> None:
    clock = VirtualClock(START - timedelta(minutes=1))  # 데이터셋 첫 행보다 앞선 시각
    transport = HistoricalTransport(clock=clock, dataset=dataset())

    with pytest.raises(HistoricalDatasetGap):  # mark price 봉이 아직 없음
        transport.fetch(_request(PREMIUM_INDEX_PATH, {"symbol": SYMBOL}))

    rows = dataset()
    del rows[SeriesKey(FUNDING_RATE_SERIES, SYMBOL)]
    _, without_funding = _wired(dataset_rows=rows)
    with pytest.raises(HistoricalDatasetGap):  # funding 은 필수 — 조용한 0 대체 금지
        without_funding.fetch(_request(PREMIUM_INDEX_PATH, {"symbol": SYMBOL}))

    _, served = _wired()
    with pytest.raises(HistoricalDatasetGap):  # R1 이 서빙하지 않는 경로
        served.fetch(_request(DEPTH_PATH, {"symbol": SYMBOL, "limit": 5}))
    with pytest.raises(HistoricalDatasetGap):  # 데이터셋에 없는 심볼의 필수 시리즈
        served.fetch(
            _request(KLINES_PATH, {"symbol": "ETHUSDT", "interval": "1m", "limit": 5})
        )


# -- bookTicker = 선택 시리즈 (아카이브 2024-03-31 이후 미발행) ------------------


def test_absent_book_ticker_is_reported_as_no_data_never_synthesized() -> None:
    """아카이브에 bookTicker 가 없어도 top-of-book 을 지어내지 않는다(lead 판정 2026-08-01)."""
    rows = dataset()
    del rows[SeriesKey(BOOK_TICKER_SERIES, SYMBOL)]
    _, transport = _wired(dataset_rows=rows)

    response = transport.fetch(_request(BOOK_TICKER_PATH, {"symbol": SYMBOL}))
    payload = json.loads(response.body)

    assert response.status_code == 404  # 라이브의 '데이터 없음'과 같은 비-200 경로
    assert "replayAbsent" in payload  # 왜 없는지가 응답에 남는다
    assert not {"bidPrice", "askPrice", "bidQty", "askQty"} & set(payload)
    # 소비자 등급판정은 프로덕션이 소유 — 합성 호가가 아니라 fail-closed 거절이 나온다.
    with pytest.raises(ValueError, match="http_status:404"):
        BinancePublicRestSource(transport).book_ticker(SYMBOL)


def test_book_ticker_before_the_first_print_uses_the_same_no_data_contract() -> None:
    clock = VirtualClock(START - timedelta(minutes=1))
    transport = HistoricalTransport(clock=clock, dataset=dataset())

    response = transport.fetch(_request(BOOK_TICKER_PATH, {"symbol": SYMBOL}))

    assert response.status_code == 404
    assert response.received_time == clock.now()


def test_book_depth_rows_never_become_a_synthesized_order_book() -> None:
    """아카이브 bookDepth 는 ±1~5% 누적 깊이 버킷이라 호가 레벨을 복원할 수 없다.

    (2026-08-01 실 zip: 열 = timestamp·percentage·depth·notional, lastUpdateId·레벨 가격 없음.)
    provider 가 그 행을 실어도 ``/fapi/v1/depth`` 는 합성하지 않고 크게 거절한다 — 합성 호가는
    스프레드·capacity 를 '측정된 사실'인 척 성과에 섞는다(bookTicker 와 동일 판정).
    """
    assert SeriesKey(BOOK_DEPTH_SERIES, SYMBOL).series == BOOK_DEPTH_SERIES
    rows = dataset()
    rows[SeriesKey(BOOK_DEPTH_SERIES, SYMBOL)] = [
        {
            "timestamp": "2026-03-01 00:00:09",
            "percentage": percentage,
            "depth": "9351.409",
            "notional": "958538153.5925",
        }
        for percentage in (-5, -4, -3, -2, -1, 1, 2, 3, 4, 5)
    ]
    _, transport = _wired(dataset_rows=rows)

    with pytest.raises(HistoricalDatasetGap, match="does not serve"):
        transport.fetch(_request(DEPTH_PATH, {"symbol": SYMBOL, "limit": 5}))


def test_exchange_info_snapshot_is_served_to_the_real_venue_filter_consumer() -> None:
    """스냅샷을 실으면 조립의 수량 격자 읽기가 폴백이 아니라 **스냅샷**을 먹는다.

    shape 검증은 눈이 아니라 프로덕션 소비자(`app/venue_bracket`)로 한다 — 그것이 파싱하면
    와이어 계약이 지켜진 것이고, 리플레이 사이징의 2배 보수 편향이 사라진 것이다.
    """
    body = json.dumps(
        {
            "serverTime": 1785088817221,
            "symbols": [
                {
                    "symbol": SYMBOL,
                    "filters": [
                        {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                        {
                            "filterType": "MARKET_LOT_SIZE",
                            "stepSize": "0.001",
                            "minQty": "0.001",
                        },
                        {"filterType": "MIN_NOTIONAL", "notional": "100"},
                    ],
                }
            ],
        }
    )
    clock = VirtualClock(START)
    clock.advance(300.0)
    transport = HistoricalTransport(clock=clock, dataset=dataset(), exchange_info=body)

    response = transport.fetch(_request(EXCHANGE_INFO_PATH, {}))
    assert response.status_code == 200
    assert response.body == body  # 와이어 바이트 그대로(재직렬화 0)
    assert response.received_time == clock.now()  # 신선도는 가상 좌표에서 잰다
    assert EXCHANGE_INFO_PATH in transport.served_paths
    assert transport.serves_exchange_info is True

    resolved = resolve_venue_quantity_filters(
        (SYMBOL,), fetch_venue_quantity_filters(transport, (SYMBOL,))
    )
    row = resolved[SYMBOL]
    # 폴백 경로였다면 최소치가 x2 로 부풀려진다(min_notional 200 / min_qty 0.002).
    assert (row.step_size, row.min_quantity, row.min_notional) == (0.001, 0.001, 100.0)


def test_without_a_snapshot_the_venue_filters_fall_back_and_say_so(caplog) -> None:
    """스냅샷 없는 (구) 데이터셋의 거동은 예전 그대로 — 폴백 + 경고(조용한 정상 금지)."""
    caplog.set_level("WARNING")
    _, transport = _wired()

    assert transport.serves_exchange_info is False
    assert EXCHANGE_INFO_PATH not in transport.served_paths
    assert fetch_venue_quantity_filters(transport, (SYMBOL,)) == {}
    row = resolve_venue_quantity_filters((SYMBOL,))[SYMBOL]
    assert (row.min_quantity, row.min_notional) == (0.002, 100.0)  # x2 상향 편향
    assert "FELL BACK" in "\n".join(record.getMessage() for record in caplog.records)


def test_unserved_allowlist_paths_fail_loudly_and_are_enumerated() -> None:
    """⑤ 처리 방침 잠금: 서빙 경로는 allowlist 부분집합이고, 나머지는 200 위장 없이 거절."""
    from auto_trade.storage.market_data import _PUBLIC_REST_PATHS

    assert transport_module.SERVED_REST_PATHS <= _PUBLIC_REST_PATHS
    unserved = _PUBLIC_REST_PATHS - transport_module.SERVED_REST_PATHS
    # aggTrades now serves verified archive partitions; absent tape still raises a gap.
    assert unserved == {
        "/fapi/v1/depth",
        "/fapi/v1/exchangeInfo",
        "/fapi/v1/time",
        "/futures/data/openInterestHist",
    }

    _, transport = _wired()
    for path, parameters in (
        ("/fapi/v1/time", {}),
        ("/fapi/v1/exchangeInfo", {}),
        ("/futures/data/openInterestHist", {"symbol": SYMBOL, "period": "5m", "limit": 1}),
    ):
        with pytest.raises(HistoricalDatasetGap, match="does not serve"):
            transport.fetch(_request(path, parameters))


# -- metrics = 파생 4경로(OI·crowd LSR·taker·top LSR)의 역사 소스 -----------------


def test_production_parser_reads_every_metrics_backed_field() -> None:
    """capture 가 매 프레임 부르는 4경로(capture.py:219-222)가 전부 VALID 로 파싱된다."""
    _, transport = _wired()
    source = BinancePublicRestSource(transport)
    newest = _metrics_index(0)  # now=00:05 → 닫힌 마지막 버킷 = create_time 00:00

    open_interest = source.open_interest_field(SYMBOL)["open_interest"]
    assert open_interest.meta.quality is FieldQuality.VALID
    assert open_interest.value == pytest.approx(100_000.0 + newest)
    # OI 는 구간 끝의 스냅샷 → 라이브 라벨과 같이 T+5m.
    assert open_interest.meta.event_time == START + timedelta(minutes=5)

    crowd = source.long_short_ratio_field(SYMBOL)["long_short_ratio"]
    assert crowd.meta.quality is FieldQuality.VALID
    assert crowd.value == pytest.approx(1.40 + newest / 1000.0)
    assert crowd.meta.event_time == START + timedelta(minutes=5)

    top = source.top_long_short_ratio_field(SYMBOL)[TOP_LONG_SHORT_RATIO_FIELD]
    assert top.meta.quality is FieldQuality.VALID
    assert top.value == pytest.approx(1.50 + newest / 1000.0)

    taker = source.taker_buy_sell_ratio_field(SYMBOL)["taker_buy_sell_ratio"]
    assert taker.meta.quality is FieldQuality.VALID
    assert taker.value == pytest.approx(0.90 + newest / 1000.0)
    # taker 는 구간의 유량 → 라이브와 같이 구간 시작(T)으로 라벨된다.
    assert taker.meta.event_time == START

    # 파생쌍은 두 LSR 히스토리를 함께 읽는다(baseline >= 20 버킷).
    divergence = source.positioning_divergence_fields(SYMBOL)
    assert divergence[CROWD_TOP_DIVERGENCE_FIELD].meta.quality is FieldQuality.VALID
    assert divergence[CROWD_TOP_DIVERGENCE_Z_FIELD].meta.quality is FieldQuality.VALID


def test_top_account_archive_column_remains_raw_evidence_not_a_live_source_leg() -> None:
    """Historical transport preserves the raw column; the live source no longer requests it."""
    _, transport = _wired()
    response = transport.fetch(
        _request(TOP_ACCOUNT_LSR_PATH, {"symbol": SYMBOL, "period": "5m", "limit": 1})
    )
    assert response.status_code == 200
    assert json.loads(response.body)[0]["longShortRatio"]

    fields = BinancePublicRestSource(transport).positioning_fields(SYMBOL)
    assert CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD not in fields
    assert CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD not in fields
    assert fields["long_short_ratio"].meta.quality is FieldQuality.VALID
    assert fields[CROWD_TOP_DIVERGENCE_FIELD].meta.quality is FieldQuality.VALID


def test_dataset_without_the_top_account_column_is_absent_not_synthesized() -> None:
    """구 데이터셋(그 열 없음) = 404 정직한 부재. 런을 죽이지도, 값을 만들지도 않는다."""
    rows = dataset()
    rows[SeriesKey(METRICS_SERIES, SYMBOL)] = [
        {
            column: value
            for column, value in row.items()
            if column != "count_toptrader_long_short_ratio"
        }
        for row in rows[SeriesKey(METRICS_SERIES, SYMBOL)]
    ]
    _, transport = _wired(dataset_rows=rows)

    response = transport.fetch(
        _request(TOP_ACCOUNT_LSR_PATH, {"symbol": SYMBOL, "period": "5m", "limit": 1})
    )
    assert response.status_code == 404
    assert "count_toptrader_long_short_ratio" in json.loads(response.body)["replayAbsent"]

    # The absent archive column is not synthesized, and the retired live leg is not emitted.
    fields = BinancePublicRestSource(transport).positioning_fields(SYMBOL)
    for name in (CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD, CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD):
        assert name not in fields
    assert fields["long_short_ratio"].meta.quality is FieldQuality.VALID
    assert fields[CROWD_TOP_DIVERGENCE_FIELD].meta.quality is FieldQuality.VALID


def test_metrics_row_is_withheld_until_its_five_minute_window_closes() -> None:
    """행 create_time=T 는 구간 [T, T+5m) 을 서술한다 → 가용시각은 T+5m (PIT, S0)."""
    clock, transport = _wired(minutes=0.0)
    clock.advance(5 * 60.0 - 0.001)  # 00:04:59.999 — 00:00 버킷은 아직 닫히지 않았다

    payload = json.loads(
        transport.fetch(_request(OPEN_INTEREST_PATH, {"symbol": SYMBOL})).body
    )
    assert payload["time"] == int(START.timestamp() * 1000)  # 직전 버킷(-5m)의 T+5m

    clock.advance(0.001)  # 00:05:00.000 — 00:00 버킷 확정
    payload = json.loads(
        transport.fetch(_request(OPEN_INTEREST_PATH, {"symbol": SYMBOL})).body
    )
    assert payload["time"] == int((START + timedelta(minutes=5)).timestamp() * 1000)
    assert payload["openInterest"] == f"{100_000.0 + _metrics_index(0):.16f}"
    # 와이어 키 전량과 정확히 일치(라이브 실측 = symbol/openInterest/time).
    assert set(payload) == {"symbol", "openInterest", "time"}


def test_ratio_rows_use_each_endpoints_live_timestamp_convention() -> None:
    _, transport = _wired()
    bucket_ms = int(START.timestamp() * 1000)  # 닫힌 마지막 버킷 create_time = 00:00

    for path, value_key in (
        (GLOBAL_LSR_PATH, "longShortRatio"),
        (TOP_LSR_PATH, "longShortRatio"),
        # D-3: 같은 '구간 끝 스냅샷' 규약(T+5m)·같은 와이어 키 집합.
        (TOP_ACCOUNT_LSR_PATH, "longShortRatio"),
    ):
        rows = json.loads(
            transport.fetch(
                _request(path, {"symbol": SYMBOL, "period": "5m", "limit": 1})
            ).body
        )
        assert [row["timestamp"] for row in rows] == [bucket_ms + 300_000]
        # 소스 없는 와이어 키는 만들어내지 않는다(0-A) — 소비자가 읽는 키만 존재.
        assert set(rows[0]) == {"symbol", "timestamp", value_key}

    taker_rows = json.loads(
        transport.fetch(
            _request(TAKER_RATIO_PATH, {"symbol": SYMBOL, "period": "5m", "limit": 1})
        ).body
    )
    assert [row["timestamp"] for row in taker_rows] == [bucket_ms]
    assert set(taker_rows[0]) == {"timestamp", "buySellRatio"}


def test_ratio_history_pages_ascending_like_the_wire() -> None:
    _, transport = _wired()
    closed = [offset for offset in METRICS_OFFSETS if offset <= 0]

    full = json.loads(
        transport.fetch(
            _request(GLOBAL_LSR_PATH, {"symbol": SYMBOL, "period": "5m", "limit": 288})
        ).body
    )
    assert len(full) == len(closed)
    stamps = [row["timestamp"] for row in full]
    assert stamps == sorted(stamps)  # 오름차순 = 라이브 순서

    # limit 미지정 = 와이어 기본 30행(실측), 그리고 항상 '가장 최근' 창.
    default = json.loads(
        transport.fetch(_request(GLOBAL_LSR_PATH, {"symbol": SYMBOL, "period": "5m"})).body
    )
    assert len(default) == 30
    assert default[-1]["timestamp"] == full[-1]["timestamp"]


def test_metrics_rows_are_selected_by_bucket_not_by_wire_order() -> None:
    rows = dataset()
    rows[SeriesKey(METRICS_SERIES, SYMBOL)] = list(
        reversed(rows[SeriesKey(METRICS_SERIES, SYMBOL)])
    )
    _, transport = _wired(dataset_rows=rows)

    payload = json.loads(
        transport.fetch(_request(OPEN_INTEREST_PATH, {"symbol": SYMBOL})).body
    )
    assert payload["time"] == int((START + timedelta(minutes=5)).timestamp() * 1000)


def test_absent_metrics_series_is_reported_as_no_data_never_synthesized() -> None:
    rows = dataset()
    del rows[SeriesKey(METRICS_SERIES, SYMBOL)]
    _, transport = _wired(dataset_rows=rows)

    response = transport.fetch(_request(OPEN_INTEREST_PATH, {"symbol": SYMBOL}))
    assert response.status_code == 404
    assert "replayAbsent" in json.loads(response.body)
    assert "openInterest" not in json.loads(response.body)

    # 등급판정은 프로덕션 소유: 값이 아니라 UNAVAILABLE 이 나온다(0.0 대체 금지).
    observed = BinancePublicRestSource(transport).open_interest_field(SYMBOL)[
        "open_interest"
    ]
    assert observed.value is None
    assert observed.meta.quality is FieldQuality.UNAVAILABLE
    assert observed.meta.errors == ("http_status:404",)

    ratio = BinancePublicRestSource(transport).taker_buy_sell_ratio_field(SYMBOL)[
        "taker_buy_sell_ratio"
    ]
    assert ratio.value is None
    assert ratio.meta.quality is FieldQuality.UNAVAILABLE


def test_metrics_before_the_first_closed_bucket_uses_the_same_no_data_contract() -> None:
    clock = VirtualClock(START + timedelta(minutes=METRICS_OFFSETS[0]))  # 첫 버킷 시작 순간
    transport = HistoricalTransport(clock=clock, dataset=dataset())

    for path, parameters in (
        (OPEN_INTEREST_PATH, {"symbol": SYMBOL}),
        (GLOBAL_LSR_PATH, {"symbol": SYMBOL, "period": "5m", "limit": 1}),
    ):
        response = transport.fetch(_request(path, parameters))
        assert response.status_code == 404
        assert response.received_time == clock.now()


def test_unsupported_ratio_period_fails_loudly_instead_of_relabelling_5m() -> None:
    _, transport = _wired()

    with pytest.raises(ValueError, match="5m buckets only"):
        transport.fetch(
            _request(TOP_LSR_PATH, {"symbol": SYMBOL, "period": "1h", "limit": 1})
        )


def test_malformed_metrics_row_fails_closed_rather_than_serving_a_hole() -> None:
    rows = dataset()
    broken = [dict(row) for row in rows[SeriesKey(METRICS_SERIES, SYMBOL)]]
    broken[-1]["create_time"] = "01/03/2026 00:00"
    rows[SeriesKey(METRICS_SERIES, SYMBOL)] = broken
    _, transport = _wired(dataset_rows=rows)
    with pytest.raises(ValueError, match="create_time"):
        transport.fetch(_request(OPEN_INTEREST_PATH, {"symbol": SYMBOL}))

    rows = dataset()
    missing = [dict(row) for row in rows[SeriesKey(METRICS_SERIES, SYMBOL)]]
    # 서빙 대상이 되는 '닫힌 마지막 버킷'(create_time 00:00)의 열을 지운다.
    del missing[METRICS_OFFSETS.index(0)]["sum_open_interest"]
    rows[SeriesKey(METRICS_SERIES, SYMBOL)] = missing
    _, transport = _wired(dataset_rows=rows)
    with pytest.raises(ValueError, match="sum_open_interest"):
        transport.fetch(_request(OPEN_INTEREST_PATH, {"symbol": SYMBOL}))


# -- 재현성 · provider 계약 · 네트워크 0 ---------------------------------------


def test_same_dataset_and_timeline_produce_byte_identical_responses() -> None:
    first_clock, first = _wired()
    second_clock, second = _wired()
    request = _request(KLINES_PATH, {"symbol": SYMBOL, "interval": "1m", "limit": 3})

    for _step in range(3):
        left = first.fetch(request)
        right = second.fetch(request)
        assert left.body == right.body
        assert left.received_time == right.received_time
        assert left.received_monotonic == right.received_monotonic
        first_clock.advance(60.0)
        second_clock.advance(60.0)

    # 시간이 흐른 뒤에도 "같은 입력 = 같은 응답"이지 "항상 같은 응답"은 아니다.
    assert first.fetch(request).body != json.dumps([])


def test_serving_caches_match_a_cold_serve_and_survive_caller_mutation() -> None:
    """서빙 캐시(2026-08-16 핫스팟 수술)는 재조립만 없앨 뿐 응답을 만들지 않는다.

    ① 오래 돌아 캐시가 데워진 transport 와 **그 시점에 갓 만든** transport 의 응답이 바이트
       동일해야 한다 — 어긋나면 캐시가 값을 옮기고 있다는 뜻이고, 그 순간 성적표는 데이터가
       아니라 캐시 상태의 함수가 된다(재현성 파괴).
    ② 캐시가 내주는 payload 를 호출자가 헐어도 다음 응답이 오염되지 않아야 한다(얕은 사본
       계약) — 캐시된 행 자체를 넘기면 소비자의 정규화 한 줄이 이후 전 틱을 조용히 물들인다.
    """
    warm_clock, warm = _wired(minutes=0.0)
    requests = (
        _request(KLINES_PATH, {"symbol": SYMBOL, "interval": "1m", "limit": 3}),
        _request(FUNDING_RATE_HISTORY_PATH, {"symbol": SYMBOL, "limit": 100}),
        _request(GLOBAL_LSR_PATH, {"symbol": SYMBOL, "period": "5m", "limit": 288}),
        _request(TAKER_RATIO_PATH, {"symbol": SYMBOL, "period": "5m", "limit": 288}),
        _request(OPEN_INTEREST_PATH, {"symbol": SYMBOL}),
        _request(PREMIUM_INDEX_PATH, {"symbol": SYMBOL}),
    )
    for minutes in range(1, 9):
        warm_clock.advance(60.0)
        _cold_clock, cold = _wired(minutes=float(minutes))
        for request in requests:
            assert warm.fetch(request).body == cold.fetch(request).body

    now_ms = int(warm_clock.now().timestamp() * 1000)
    funding_body = warm.fetch(requests[1]).body
    served_funding = warm._funding_rate_history_payload(
        {"symbol": SYMBOL, "limit": "100"}, now_ms=now_ms
    )
    served_funding[0]["markPrice"] = "1.0"
    served_funding[0]["injectedByCaller"] = True
    assert warm.fetch(requests[1]).body == funding_body

    ratio_body = warm.fetch(requests[2]).body
    served_ratio = warm._metrics_payload(
        GLOBAL_LSR_PATH,
        {"symbol": SYMBOL, "period": "5m", "limit": "288"},
        now_ms=now_ms,
    )
    served_ratio[0]["longShortRatio"] = "1.0"
    served_ratio[-1]["injectedByCaller"] = True
    assert warm.fetch(requests[2]).body == ratio_body

    klines_body = warm.fetch(requests[0]).body
    served_bars = warm._klines_payload(
        {"symbol": SYMBOL, "interval": "1m", "limit": "3"}, now_ms=now_ms
    )
    served_bars[0][4] = "1.0"
    assert warm.fetch(requests[0]).body == klines_body


def test_callable_provider_is_accepted_like_a_mapping() -> None:
    clock = VirtualClock(START)
    clock.advance(300.0)
    rows = dataset()
    calls = []

    def provider(key: SeriesKey):
        calls.append(key)
        return rows[key]

    transport = HistoricalTransport(clock=clock, dataset=provider)
    body = transport.fetch(
        _request(KLINES_PATH, {"symbol": SYMBOL, "interval": "1m", "limit": 2})
    ).body

    assert calls == [SeriesKey(KLINES_SERIES, SYMBOL, "1m")]
    assert [row[0] for row in json.loads(body)] == [_ms(3), _ms(4)]


def test_series_key_rejects_incoherent_coordinates() -> None:
    with pytest.raises(ValueError, match="unknown dataset series"):
        SeriesKey("depth", SYMBOL)
    with pytest.raises(ValueError, match="requires an interval"):
        SeriesKey(KLINES_SERIES, SYMBOL)
    with pytest.raises(ValueError, match="takes no interval"):
        SeriesKey(FUNDING_RATE_SERIES, SYMBOL, "1m")
    assert SeriesKey(KLINES_SERIES, "btcusdt", "1m").symbol == SYMBOL


def test_transport_refuses_non_public_get() -> None:
    _, transport = _wired()

    with pytest.raises(ValueError, match="non-allowlisted path"):
        transport.fetch(
            PublicRestRequest(
                method="GET", url="https://fapi.binance.com/fapi/v1/order?symbol=BTCUSDT"
            )
        )
    with pytest.raises(ValueError, match="GET only"):
        transport.fetch(
            PublicRestRequest(
                method="POST", url="https://fapi.binance.com/fapi/v1/ticker/bookTicker"
            )
        )
    with pytest.raises(ValueError, match="non-allowlisted URL"):
        transport.fetch(
            PublicRestRequest(
                method="GET", url="https://evil.example.com/fapi/v1/ticker/bookTicker"
            )
        )

def _imported_modules(tree: ast.AST) -> set:
    """``import x.y`` · ``from x.y import z`` 가 끌어오는 **모듈 경로 전량**.

    ``from urllib import request`` 는 module=``urllib``·name=``request`` 로 파싱되므로
    module 이름만 모으면 잡히지 않는다 — 실제 사고 경로라서 결합해 본다.
    """
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)
    return imported


def test_transport_module_cannot_open_a_wire_by_any_import_form() -> None:
    """네트워크 capability 0 = import 전수(별칭·부분 import·동적 import 우회 포함) 검사."""
    tree = ast.parse(inspect.getsource(transport_module))
    imported = _imported_modules(tree)

    # urllib.parse(순수 문자열 코덱)만 허용 — 소켓을 여는 어떤 모듈도 없다.
    assert "urllib.parse" in imported
    forbidden_roots = (
        "urllib.request",
        "urllib.error",
        "http.client",
        "http.server",
        "socket",
        "ssl",
        "asyncio",
        "selectors",
        "requests",
        "httpx",
        "aiohttp",
        "urllib3",
        "websocket",
        "websockets",
        "subprocess",
        "os",
        "ftplib",
        "telnetlib",
        "smtplib",
        "xmlrpc",
        "webbrowser",
        "importlib",
        "ctypes",
        "multiprocessing",
    )
    offenders = sorted(
        name
        for name in imported
        for root in forbidden_roots
        if name == root or name.startswith(f"{root}.")
    )
    assert offenders == [], f"replay transport imports wire-capable modules: {offenders}"

    # 동적 우회(`__import__("socket")` · `importlib.import_module(...)` · `eval`/`exec`)도
    # import 문으로 나타나지 않으므로 호출 이름으로 따로 막는다.
    dynamic = sorted(
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"__import__", "eval", "exec", "compile", "open"}
    )
    assert dynamic == [], f"replay transport uses dynamic import/eval: {dynamic}"
    attribute_calls = sorted(
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"import_module", "urlopen", "socket", "create_connection", "run"}
    )
    assert attribute_calls == [], f"replay transport calls a wire/import helper: {attribute_calls}"

    # 이식성 회귀 가드: 이 파일이 import 하는 프로덕션 모듈도 와이어를 열면 안 된다
    # (경로 상수 SSOT 로 binance_rest 를 끌어온다 — 그쪽이 소켓을 열면 여기로 새어든다).
    parser_tree = ast.parse(inspect.getsource(binance_rest))
    parser_imports = _imported_modules(parser_tree)
    assert not [
        name
        for name in parser_imports
        for root in ("urllib.request", "http.client", "socket", "requests", "httpx", "aiohttp")
        if name == root or name.startswith(f"{root}.")
    ]
