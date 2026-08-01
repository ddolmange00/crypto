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

from auto_trade.infra.market_data import PublicMarketDataRequestBuilder, PublicRestRequest
from auto_trade.observe.models import Timeframe
from auto_trade.observe.quality import FieldQuality
from auto_trade.observe.sources.binance_rest import (
    BOOK_TICKER_PATH,
    DEPTH_PATH,
    KLINES_PATH,
    PREMIUM_INDEX_PATH,
    BinancePublicRestSource,
)
from auto_trade.replay import transport as transport_module
from auto_trade.replay.clock import VirtualClock
from auto_trade.replay.transport import (
    BOOK_DEPTH_SERIES,
    BOOK_TICKER_SERIES,
    FUNDING_RATE_SERIES,
    KLINES_SERIES,
    MARK_PRICE_KLINES_SERIES,
    HistoricalDatasetGap,
    HistoricalTransport,
    SeriesKey,
)


SYMBOL = "BTCUSDT"
START = datetime(2026, 3, 1, 0, 0, 0, tzinfo=timezone.utc)
MINUTE_MS = 60_000
BAR_COUNT = 10
_WIRE_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "observe"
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


def dataset() -> dict:
    return {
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
    wire_keys = set(json.loads(_WIRE_FIXTURE.read_text()))
    # 소비자가 읽는 키는 전부 있고(binance_rest.py:130-133 + ts key), 와이어에 없는 키는
    # 하나도 만들어내지 않는다(0-A: 역사 소스 없는 필드는 생략이지 날조가 아니다).
    assert {"symbol", "markPrice", "lastFundingRate", "time"} <= set(payload)
    assert set(payload) <= wire_keys
    assert isinstance(payload["time"], int)
    assert isinstance(payload["markPrice"], str)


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


def test_book_depth_vocabulary_is_open_for_the_surviving_archive_series() -> None:
    """대체 시리즈는 provider 가 실을 수 있고(어휘 개방), 소비 배선은 다음 슬라이스다."""
    assert SeriesKey(BOOK_DEPTH_SERIES, SYMBOL).series == BOOK_DEPTH_SERIES
    _, transport = _wired()
    with pytest.raises(HistoricalDatasetGap, match="does not serve"):
        transport.fetch(_request(DEPTH_PATH, {"symbol": SYMBOL, "limit": 5}))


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


def test_transport_refuses_non_public_get_and_has_no_network_capability() -> None:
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

    tree = ast.parse(inspect.getsource(transport_module))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    # urllib.parse(순수 문자열 코덱)는 허용, 와이어를 여는 모듈은 0.
    assert not {name for name in imported if name.startswith("urllib.request")}
    assert not {name for name in imported if name in {"socket", "ssl", "http.client"}}
