"""모델 북 계약 잠금 (R1-6) — "가정"이 정확히 무엇인지, 그리고 **주입 전에는 없는지**.

두 축을 잠근다:

1. **모델 자체** — 터치는 앵커 ± 반스프레드, 사다리는 선언한 간격·명목가, 그리고 그 payload 가
   **프로덕션 파서**(`observe/sources/binance_rest.py`)를 그대로 통과한다(와이어 패리티).
2. **주입 경계** — ``book_model`` 을 넣지 않은 transport 는 이 기능 추가 전과 같은 응답을 낸다
   (bookTicker = 데이터셋/404, depth = 미서빙 거절). 새 분기는 조립이 켤 때만 존재한다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.sources.binance_rest import (
    BOOK_TICKER_PATH,
    DEPTH_PATH,
    BinancePublicRestSource,
    book_ticker_from_payload,
    depth_to_book,
)
from auto_trade.storage.market_data import PublicMarketDataRequestBuilder, PublicRestRequest
from auto_trade.research.replay.book_model import MODELED_GRADE, ModeledBook
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.research.replay.transport import (
    MODELED_REST_PATHS,
    SERVED_REST_PATHS,
    FUNDING_RATE_SERIES,
    HistoricalDatasetGap,
    HistoricalTransport,
    KLINES_SERIES,
    MARK_PRICE_KLINES_SERIES,
    SeriesKey,
)


SYMBOL = "BTCUSDT"
START = datetime(2026, 3, 1, tzinfo=timezone.utc)
MINUTE_MS = 60_000
BAR_COUNT = 10
MODEL = ModeledBook()


def _ms(index: int) -> int:
    return int(START.timestamp() * 1000) + index * MINUTE_MS


def _bar(index: int, *, price: float) -> list:
    close = price + 1.0
    return [
        _ms(index),
        f"{price:.2f}",
        f"{price + 5.0:.2f}",
        f"{price - 5.0:.2f}",
        f"{close:.2f}",
        f"{10.0 + index:.3f}",
        _ms(index + 1) - 1,
        f"{close * (10.0 + index):.4f}",
        100 + index,
        f"{5.0 + index:.3f}",
        f"{close * (5.0 + index):.4f}",
        "0",
    ]


def _dataset() -> dict:
    return {
        SeriesKey(KLINES_SERIES, SYMBOL, "1m"): [
            _bar(index, price=60_000.0 + index) for index in range(BAR_COUNT)
        ],
        SeriesKey(MARK_PRICE_KLINES_SERIES, SYMBOL, "1m"): [
            _bar(index, price=60_010.0 + index) for index in range(BAR_COUNT)
        ],
        SeriesKey(FUNDING_RATE_SERIES, SYMBOL): [
            {"symbol": SYMBOL, "fundingTime": _ms(0), "fundingRate": "0.00010000"}
        ],
    }


def _wired(*, book_model=MODEL, minutes: float = 5.0):
    clock = VirtualClock(START)
    clock.advance(minutes * 60.0)
    transport = HistoricalTransport(
        clock=clock, dataset=_dataset(), book_model=book_model
    )
    return clock, transport


def _request(path: str, parameters: dict) -> PublicRestRequest:
    return PublicMarketDataRequestBuilder.binance_usdm().rest(path, parameters)


# ── 모델 자체 ────────────────────────────────────────────────────────────────────
def test_the_touch_is_the_anchor_plus_minus_half_the_declared_spread() -> None:
    bid, ask = MODEL.touch(60_000.0)

    half = MODEL.spread_bps / 2 / 10_000
    assert bid == pytest.approx(60_000.0 * (1 - half))
    assert ask == pytest.approx(60_000.0 * (1 + half))
    # 실측(2026-08-02 BTCUSDT 0.0159bp) 대비 넓은 쪽 = 우리에게 불리한 쪽.
    assert (ask - bid) / 60_000.0 * 10_000 == pytest.approx(MODEL.spread_bps)


def test_the_ladder_carries_the_declared_notional_at_the_declared_spacing() -> None:
    payload = MODEL.depth_payload(anchor_price=60_000.0, limit=100, last_update_id=7)

    assert payload["lastUpdateId"] == 7
    assert len(payload["asks"]) == MODEL.level_count == len(payload["bids"])
    asks = [(float(price), float(quantity)) for price, quantity in payload["asks"]]
    bids = [(float(price), float(quantity)) for price, quantity in payload["bids"]]
    # 사다리는 터치에서 멀어지고(오름/내림), 레벨마다 선언한 명목가를 싣는다.
    assert asks == sorted(asks)
    assert bids == sorted(bids, reverse=True)
    step = MODEL.level_step_bps / 10_000
    assert asks[1][0] == pytest.approx(asks[0][0] * (1 + step))
    assert bids[1][0] == pytest.approx(bids[0][0] * (1 - step))
    for price, quantity in asks + bids:
        assert price * quantity == pytest.approx(MODEL.level_notional_quote)


def test_a_depth_limit_narrows_the_published_ladder() -> None:
    payload = MODEL.depth_payload(anchor_price=60_000.0, limit=3, last_update_id=1)

    assert len(payload["asks"]) == 3 and len(payload["bids"]) == 3


def test_the_wire_payloads_parse_through_the_production_converters() -> None:
    """모델이 만든 것을 라이브 파서가 그대로 먹는다 — 리플레이 전용 우회 경로 0."""
    quote = book_ticker_from_payload(
        MODEL.book_ticker_payload(
            symbol=SYMBOL, anchor_price=60_000.0, event_time_ms=_ms(1)
        )
    )
    assert quote.symbol == SYMBOL
    assert quote.bid_price < quote.ask_price
    assert quote.event_time == START + timedelta(minutes=1)

    received_at = START + timedelta(minutes=2)
    book = depth_to_book(
        MODEL.depth_payload(anchor_price=60_000.0, limit=10, last_update_id=42),
        received_at=received_at,
    )
    assert book.received_at == received_at
    assert book.bids[0].price < book.asks[0].price
    assert len(book.asks) == MODEL.level_count


def test_a_degenerate_model_is_refused_instead_of_publishing_a_broken_book() -> None:
    for kwargs in (
        {"spread_bps": 0.0},
        {"spread_bps": -1.0},
        {"level_step_bps": 0.0},
        {"level_notional_quote": 0.0},
        {"level_count": 0},
    ):
        with pytest.raises(ValueError):
            ModeledBook(**kwargs)
    with pytest.raises(ValueError):
        ModeledBook().touch(0.0)


def test_the_parameters_carry_the_grade_and_every_dial() -> None:
    """리포트 인용 계약: 등급만 싣고 가정을 숨기면 MODELED 는 빈 라벨이다."""
    parameters = MODEL.parameters()

    assert parameters["grade"] == MODELED_GRADE
    for name in ("spread_bps", "level_count", "level_step_bps", "level_notional_quote"):
        assert parameters[name] == getattr(MODEL, name)
    assert "anchor" in parameters and "measurement_basis" in parameters


# ── 주입 경계 (라이브·데이터셋 거동 불변) ────────────────────────────────────────
def test_the_transport_anchors_the_modeled_book_on_the_last_closed_bar() -> None:
    clock, transport = _wired(minutes=5.0)
    source = BinancePublicRestSource(transport)

    # 확정된 마지막 1m 봉 = 00:04 봉(종가 60_005.0). 형성 중인 00:05 봉은 앵커가 될 수 없다.
    anchor = 60_005.0
    quote = source.book_ticker(SYMBOL)
    half = MODEL.spread_bps / 2 / 10_000
    assert quote.bid_price == pytest.approx(anchor * (1 - half))
    assert quote.ask_price == pytest.approx(anchor * (1 + half))
    # 견적의 출처 시각은 앵커 봉의 와이어 closeTime(= 봉의 마지막 밀리초)이다 —
    # "지금 찍힌 호가"로 라벨하지 않는다.
    assert quote.event_time == START + timedelta(minutes=5, milliseconds=-1)

    book = source.depth(SYMBOL, 5)
    assert book.asks[0].price == pytest.approx(anchor * (1 + half))
    assert book.received_at == clock.now()

    # 시계가 한 봉 더 가면 앵커도 한 봉 따라간다(PIT: 미래 봉은 절대 앵커가 아니다).
    clock.advance(60.0)
    assert source.book_ticker(SYMBOL).bid_price == pytest.approx(
        60_006.0 * (1 - half)
    )


def test_without_a_model_the_book_stays_absent() -> None:
    """주입 전 거동 불변: bookTicker 는 404(데이터셋 시리즈 없음), depth 는 큰 거절."""
    _, transport = _wired(book_model=None)

    response = transport.fetch(_request(BOOK_TICKER_PATH, {"symbol": SYMBOL}))
    assert response.status_code == 404
    assert "bookTicker" in json.loads(response.body)["replayAbsent"]
    with pytest.raises(HistoricalDatasetGap, match="does not serve /fapi/v1/depth"):
        transport.fetch(_request(DEPTH_PATH, {"symbol": SYMBOL, "limit": 5}))
    # 진입 레인이 쓰는 프로덕션 소스도 같은 fail-closed 를 본다(조용한 빈 북 금지).
    source = BinancePublicRestSource(transport)
    with pytest.raises(ValueError):
        source.book_ticker(SYMBOL)


def test_modeled_paths_join_the_served_set_only_when_the_model_is_injected() -> None:
    """드라이버의 구멍 분류가 읽는 집합 — 모델 없이는 호가 2경로가 '구조적 부재'다."""
    _, modeled = _wired()
    _, bare = _wired(book_model=None)

    assert bare.served_paths == SERVED_REST_PATHS
    assert modeled.served_paths == SERVED_REST_PATHS | MODELED_REST_PATHS
    assert DEPTH_PATH in MODELED_REST_PATHS and BOOK_TICKER_PATH in MODELED_REST_PATHS
    assert modeled.book_model is not None and bare.book_model is None


def test_a_model_anchor_hole_fails_loudly_instead_of_inventing_a_price() -> None:
    """앵커 봉이 아직 없으면(창 시작 전) 0 을 만들지 않고 데이터셋 구멍으로 올린다."""
    clock = VirtualClock(START)  # 첫 1m 봉조차 닫히지 않은 순간
    transport = HistoricalTransport(clock=clock, dataset=_dataset(), book_model=MODEL)

    with pytest.raises(HistoricalDatasetGap, match="modeled book has no price anchor"):
        transport.fetch(_request(DEPTH_PATH, {"symbol": SYMBOL, "limit": 5}))


def test_the_transport_refuses_a_non_model_object() -> None:
    clock = VirtualClock(START)
    with pytest.raises(TypeError, match="ModeledBook"):
        HistoricalTransport(clock=clock, dataset=_dataset(), book_model=object())
