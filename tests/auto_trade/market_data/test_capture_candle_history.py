"""U9-b1 엔진 배선 — capture 가 REST 대신 캔들 이력 저장소에서 창을 읽는 경로의 계약.

핵심 주장 세 개:

1. **동일성** — 같은 입력을 주면 저장소 경유 프레임이 직접-REST 프레임과 byte-identical 하다
   (frame_id 는 확정 창을 해시하므로 이것이 창 동일성의 증명이다).
2. **증분** — 두 번째 캡처는 전 창을 다시 받지 않는다(작은 limit 한 번).
3. **격리** — 한 TF 의 동기화 실패는 그 TF 창 부재일 뿐이고, 오래된 저장 창이 신선한 척
   서빙되지 않는다.
"""

from __future__ import annotations

import json
import math
from urllib.parse import parse_qsl, urlsplit

from auto_trade.storage.candle_history import SqliteCandleHistoryStore
from auto_trade.market_data.capture import build_symbol_frame
from auto_trade.market_data.models import Timeframe, timeframe_seconds
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource

from tests.auto_trade.scan_fixtures import (
    BASE,
    BASE_PRICE,
    SCAN_FETCH_LIMITS,
    FakeScanTransport,
    KLINES_PATH,
    _response,
    clock,
)


class StableKlineTransport(FakeScanTransport):
    """``FakeScanTransport`` 와 같은 본문을 쓰되, 봉 값이 **open_time 으로만** 결정된다.

    기본 픽스처의 ``synthetic_kline_rows`` 는 가격을 *요청 안에서의 index* 로 만들기 때문에
    같은 봉이라도 ``limit`` 이 달라지면 값이 달라진다 — 실제 거래소에는 없는 성질이고, 증분
    동기화(작은 limit)를 그대로 태우면 매 틱 전 봉이 "정정"으로 보인다. 여기서는 open_time 을
    좌표로 삼아 그 픽스처 인공물을 제거한다.
    """

    def fetch(self, request):
        split = urlsplit(request.url)
        if split.path != KLINES_PATH:
            return super().fetch(request)
        self.requests.append(request)
        query = dict(parse_qsl(split.query))
        interval = query["interval"]
        limit = int(query["limit"])
        step_ms = timeframe_seconds(Timeframe(interval)) * 1000
        last_open_ms = (int(BASE.timestamp() * 1000) // step_ms) * step_ms
        rows = []
        for offset in range(limit - 1, -1, -1):
            open_ms = last_open_ms - offset * step_ms
            price = BASE_PRICE * (1.0 + 0.0005 * math.sin((open_ms // step_ms) / 5.0))
            rows.append([
                open_ms,
                f"{price * 0.9995}", f"{price * 1.001}", f"{price * 0.999}", f"{price}",
                f"{100.0 + (open_ms // step_ms) % 97}",
            ])
        return _response(json.dumps(rows))


def _source() -> BinancePublicRestSource:
    return BinancePublicRestSource(transport=StableKlineTransport())


def _store(tmp_path, name: str = "candle_history.sqlite3") -> SqliteCandleHistoryStore:
    return SqliteCandleHistoryStore(tmp_path / name, knowledge_clock=lambda: BASE)


def _kline_limits(transport) -> list[int]:
    limits = []
    for request in transport.requests:
        split = urlsplit(request.url)
        if split.path == KLINES_PATH:
            limits.append(int(dict(parse_qsl(split.query))["limit"]))
    return limits


def test_store_backed_frame_is_byte_identical_to_the_direct_rest_frame(tmp_path):
    direct = build_symbol_frame(
        _source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )
    store = _store(tmp_path)
    try:
        backed = build_symbol_frame(
            _source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
            candle_history=store,
        )
    finally:
        store.close()

    assert backed.frame_id == direct.frame_id
    assert set(backed.candles) == set(direct.candles)
    for timeframe, series in direct.candles.items():
        assert backed.candles[timeframe] == series
    assert backed.klines_received_times == direct.klines_received_times


def test_second_capture_reuses_the_store_instead_of_refetching_the_window(tmp_path):
    store = _store(tmp_path)
    try:
        source = _source()
        first = build_symbol_frame(
            source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
            candle_history=store,
        )
        cold = _kline_limits(source._transport)

        source2 = _source()
        second = build_symbol_frame(
            source2, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
            candle_history=store,
        )
        warm = _kline_limits(source2._transport)
    finally:
        store.close()

    assert second.frame_id == first.frame_id
    # 콜드 스타트는 엔진 창 전체, 두 번째는 TF 당 정정 재조회 폭만.
    assert max(cold) == max(SCAN_FETCH_LIMITS.values())
    assert len(warm) == len(cold)          # TF 당 여전히 한 번씩만 부른다
    assert max(warm) <= 3                  # 새로 열린 봉 1 + 정정 재조회 2
    assert sum(warm) < sum(cold)


def test_sync_failure_isolates_that_timeframe_without_serving_a_stale_window(tmp_path, caplog):
    store = _store(tmp_path)
    try:
        build_symbol_frame(
            _source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
            candle_history=store,
        )

        class FailingH4(StableKlineTransport):
            def fetch(self, request):
                split = urlsplit(request.url)
                query = dict(parse_qsl(split.query))
                if split.path == KLINES_PATH and query.get("interval") == "4h":
                    raise ConnectionError("synthetic 4h outage")
                return super().fetch(request)

        degraded = build_symbol_frame(
            BinancePublicRestSource(transport=FailingH4()), "BTCUSDT", clock=clock,
            fetch_limits=SCAN_FETCH_LIMITS, candle_history=store,
        )
    finally:
        store.close()

    # 저장소에는 4h 봉이 남아 있지만, 동기화가 실패한 프레임에는 그 창이 **없다**.
    assert Timeframe.H4 not in degraded.candles
    assert Timeframe.H1 in degraded.candles


def test_store_serves_the_deeper_window_when_the_engine_asks_for_more(tmp_path):
    """U9-b2 가 창을 키우는 순간 REST 없이 서빙된다 — 상한은 요구가 아니라 보유량이다."""
    store = _store(tmp_path)
    try:
        source = _source()
        build_symbol_frame(
            source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
            candle_history=store,
        )
        held = store.stored_bars("BTCUSDT", Timeframe.M15)
        deeper = store.window("BTCUSDT", Timeframe.M15, bars=2016, as_of=BASE)
    finally:
        store.close()

    assert len(deeper.bars) == held
    assert deeper.reason == f"insufficient_history:15m:2016/{held}"
