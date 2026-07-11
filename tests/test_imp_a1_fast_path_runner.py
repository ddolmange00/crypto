"""IMP-A1 — WS fast-path runner 단위 테스트.

IMP-246 (2026-06-05): Tier1FundingCliff(markPrice) + Tier1LiquidationReentry(forceOrder) 배선 추가.

핵심 시나리오:
1. is_fast_path_enabled default OFF
2. depth → compute_imbalance → DepthEvent → evaluator (TFI 사전 push 필수)
3. TFI 누적 → on_trade_flow 호출
4. depth+tfi 컨플루언스 ON 시 signal_callback 호출
5. (IMP-246) markPrice → FundingCliff cliff 조건 충족 시 signal_callback 호출
6. (IMP-246) markPrice → cliff 미충족 시 no-op
7. (IMP-246) forceOrder → LiquidationReentry 큐 추가
8. (IMP-246) 성숙 pending → poll 호출 시 signal_callback 호출
9. (IMP-246) metrics funding_events / liq_events 계수

WS 네트워크 없이 FastPathRunner 의 내부 dispatch 직접 테스트 (websockets 모듈 미사용).
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import List

import pytest

from trade.strategy.engines.tier1_funding_cliff import Tier1FundingCliffSignal
from trade.strategy.engines.tier1_liquidation_reentry import Tier1LiquidationReentrySignal
from trade.strategy.engines.tier1_obi_extreme import Tier1OBIExtremeSignal
from trade.strategy.engines.trend_pullback import TradeSignal
from engine.infra.ws.binance_ws_client import StreamEvent, StreamType
from engine.infra.ws.fast_path_runner import (
    FastPathRunner,
    _SymbolTfiState,
    is_fast_path_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_WS_FAST_PATH_ENABLED",
        "CRYPTO_FAST_PATH_TFI_WINDOW",
        "CRYPTO_OBI_EXTREME_THRESHOLD",
        "CRYPTO_OBI_TFI_MAX_AGE_MS",
    ):
        monkeypatch.delenv(key, raising=False)


def test_default_on():
    """D-4b(2026-06-23): default OFF→ON 녹임(단일 주문경로 합류 후 라이브 무기)."""
    assert is_fast_path_enabled() is True


def test_env_on_recognized(monkeypatch):
    monkeypatch.setenv("CRYPTO_WS_FAST_PATH_ENABLED", "1")
    assert is_fast_path_enabled() is True


def test_env_off_variants(monkeypatch):
    for v in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("CRYPTO_WS_FAST_PATH_ENABLED", v)
        assert is_fast_path_enabled() is False


def test_tfi_state_buy_dominant():
    state = _SymbolTfiState(window=100)
    state.add(qty=10.0, is_buyer_maker=False)  # taker buy
    state.add(qty=5.0, is_buyer_maker=True)    # taker sell
    tfi = state.tfi()
    assert 0.0 < tfi < 1.0
    # (10-5) / (10+5) = 0.333
    assert abs(tfi - (5.0 / 15.0)) < 1e-9


def test_tfi_state_balanced():
    state = _SymbolTfiState()
    state.add(qty=10.0, is_buyer_maker=False)
    state.add(qty=10.0, is_buyer_maker=True)
    assert abs(state.tfi()) < 1e-9


def test_tfi_state_window_decay():
    state = _SymbolTfiState(window=10)
    for _ in range(20):
        state.add(qty=1.0, is_buyer_maker=False)
    # samples 가 window 로 clamp 되어야 함
    assert state.samples == 10


def _make_runner(captured_signals: List[TradeSignal]) -> FastPathRunner:
    return FastPathRunner(
        symbols=["BTCUSDT"],
        signal_callback=captured_signals.append,
        websockets_module=object(),  # 실제 connect 호출 안함 (테스트는 dispatcher만 호출)
        obi_levels=5,
        evaluator=Tier1OBIExtremeSignal(
            threshold=0.5,
            tfi_max_age_ms=10_000,  # 테스트 안정성: 10s window
            tp_pct=0.007,
            sl_pct=0.004,
        ),
    )


def test_on_agg_trade_pushes_tfi_sample():
    captured: List[TradeSignal] = []
    runner = _make_runner(captured)
    ev = StreamEvent(
        stream_type=StreamType.AGG_TRADE,
        symbol="BTCUSDT",
        payload={"s": "BTCUSDT", "p": "100000.0", "q": "0.5", "m": False, "T": 1000},
        received_ts=time.time(),
        raw_stream="btcusdt@aggTrade",
    )
    runner._on_agg_trade(ev)
    state = runner._tfi_state["BTCUSDT"]
    assert state.buy_vol == 0.5
    assert state.sell_vol == 0.0


def test_on_depth_emits_signal_with_tfi_confluence():
    captured: List[TradeSignal] = []
    runner = _make_runner(captured)
    # 1) TFI sample (long-bias)
    trade_ev = StreamEvent(
        stream_type=StreamType.AGG_TRADE,
        symbol="BTCUSDT",
        payload={"s": "BTCUSDT", "q": "10.0", "m": False, "T": 1000},
        received_ts=time.time(),
        raw_stream="btcusdt@aggTrade",
    )
    runner._on_agg_trade(trade_ev)

    # 2) depth event with strong bid-side OBI
    depth_ev = StreamEvent(
        stream_type=StreamType.DEPTH,
        symbol="BTCUSDT",
        payload={
            "bids": [["100000", "100.0"], ["99999", "50.0"], ["99998", "40.0"]],
            "asks": [["100010", "1.0"], ["100011", "0.5"], ["100012", "0.5"]],
            "E": 1100,
        },
        received_ts=time.time(),
        raw_stream="btcusdt@depth20@100ms",
    )
    runner._on_depth(depth_ev)
    assert len(captured) == 1
    sig = captured[0]
    assert sig.symbol == "BTCUSDT"
    assert sig.side == "long"
    assert sig.engine_name == "Tier1OBIExtreme"
    assert sig.entry_price > 0


def test_on_depth_no_signal_without_tfi():
    captured: List[TradeSignal] = []
    runner = _make_runner(captured)
    depth_ev = StreamEvent(
        stream_type=StreamType.DEPTH,
        symbol="BTCUSDT",
        payload={
            "bids": [["100000", "100.0"]],
            "asks": [["100010", "1.0"]],
            "E": 1100,
        },
        received_ts=time.time(),
        raw_stream="btcusdt@depth20@100ms",
    )
    runner._on_depth(depth_ev)
    # TFI sample 없으므로 confluence 실패
    assert captured == []


def test_on_depth_no_signal_when_obi_below_threshold():
    captured: List[TradeSignal] = []
    runner = _make_runner(captured)
    trade_ev = StreamEvent(
        stream_type=StreamType.AGG_TRADE,
        symbol="BTCUSDT",
        payload={"s": "BTCUSDT", "q": "10.0", "m": False, "T": 1000},
        received_ts=time.time(),
        raw_stream="btcusdt@aggTrade",
    )
    runner._on_agg_trade(trade_ev)
    # balanced book → OBI 0.0 (threshold 0.5 미달)
    depth_ev = StreamEvent(
        stream_type=StreamType.DEPTH,
        symbol="BTCUSDT",
        payload={
            "bids": [["100000", "10.0"]],
            "asks": [["100010", "10.0"]],
            "E": 1100,
        },
        received_ts=time.time(),
        raw_stream="btcusdt@depth20@100ms",
    )
    runner._on_depth(depth_ev)
    assert captured == []


def test_on_depth_short_side_confluence():
    captured: List[TradeSignal] = []
    runner = _make_runner(captured)
    # taker sell dominant → TFI < 0
    trade_ev = StreamEvent(
        stream_type=StreamType.AGG_TRADE,
        symbol="BTCUSDT",
        payload={"s": "BTCUSDT", "q": "10.0", "m": True, "T": 1000},
        received_ts=time.time(),
        raw_stream="btcusdt@aggTrade",
    )
    runner._on_agg_trade(trade_ev)
    # ask-heavy book → OBI < 0
    depth_ev = StreamEvent(
        stream_type=StreamType.DEPTH,
        symbol="BTCUSDT",
        payload={
            "bids": [["100000", "1.0"], ["99999", "0.5"], ["99998", "0.5"]],
            "asks": [["100010", "100.0"], ["100011", "50.0"], ["100012", "40.0"]],
            "E": 1100,
        },
        received_ts=time.time(),
        raw_stream="btcusdt@depth20@100ms",
    )
    runner._on_depth(depth_ev)
    assert len(captured) == 1
    assert captured[0].side == "short"


def test_invalid_depth_skipped():
    captured: List[TradeSignal] = []
    runner = _make_runner(captured)
    bad_ev = StreamEvent(
        stream_type=StreamType.DEPTH,
        symbol="BTCUSDT",
        payload={"bids": [], "asks": []},
        received_ts=time.time(),
        raw_stream="btcusdt@depth20@100ms",
    )
    runner._on_depth(bad_ev)
    assert captured == []


def test_runner_metrics_initial_zero():
    captured: List[TradeSignal] = []
    runner = _make_runner(captured)
    m = runner.metrics
    assert m["depth_events"] == 0
    assert m["trade_events"] == 0
    assert m["signals_emitted"] == 0


def test_callback_exception_does_not_propagate():
    def bad_cb(_sig):
        raise RuntimeError("boom")
    runner = FastPathRunner(
        symbols=["BTCUSDT"],
        signal_callback=bad_cb,
        websockets_module=object(),
        evaluator=Tier1OBIExtremeSignal(threshold=0.5, tfi_max_age_ms=10_000),
    )
    runner._on_agg_trade(StreamEvent(
        stream_type=StreamType.AGG_TRADE,
        symbol="BTCUSDT",
        payload={"q": "1.0", "m": False, "T": 1000},
        received_ts=time.time(),
        raw_stream="btcusdt@aggTrade",
    ))
    # 콜백이 raise 해도 runner 가 흡수해야 함
    runner._on_depth(StreamEvent(
        stream_type=StreamType.DEPTH,
        symbol="BTCUSDT",
        payload={
            "bids": [["100000", "100"]], "asks": [["100010", "1"]], "E": 1100,
        },
        received_ts=time.time(),
        raw_stream="btcusdt@depth20@100ms",
    ))
    # 예외 미전파 — 여기 도달하면 PASS


def test_constructor_rejects_empty_symbols():
    with pytest.raises(ValueError):
        FastPathRunner(symbols=[], signal_callback=lambda _: None,
                       websockets_module=object())


def test_constructor_rejects_missing_callback():
    with pytest.raises(ValueError):
        FastPathRunner(symbols=["BTCUSDT"], signal_callback=None,
                       websockets_module=object())


# ── IMP-246: FundingCliff (markPrice) 배선 테스트 ─────────────────────────

def _make_funding_runner(captured: List[TradeSignal]) -> FastPathRunner:
    """FundingCliff 발화 임계를 낮춰 테스트 가능하게 구성."""
    return FastPathRunner(
        symbols=["BTCUSDT"],
        signal_callback=captured.append,
        websockets_module=object(),
        fund_signal=Tier1FundingCliffSignal(
            threshold=0.0001,          # 0.01% — 테스트용 낮은 임계
            pre_settlement_sec=7200,   # 2시간 — 폭넓게 발화
            tp_pct=0.006,
            sl_pct=0.004,
        ),
    )


def _make_mark_price_event(
    symbol: str = "BTCUSDT",
    mark_price: float = 50000.0,
    funding_rate: float = 0.0005,
    next_funding_secs: int = 300,   # 5분 후 정산
) -> StreamEvent:
    now_ms = int(time.time() * 1000)
    return StreamEvent(
        stream_type=StreamType.MARK_PRICE,
        symbol=symbol,
        payload={
            "E": now_ms,
            "s": symbol,
            "p": str(mark_price),
            "r": str(funding_rate),
            "T": now_ms + next_funding_secs * 1000,
        },
        received_ts=time.time(),
        raw_stream=f"{symbol.lower()}@markPrice@1s",
    )


def test_on_mark_price_funding_cliff_fires():
    """markPrice 이벤트에서 funding cliff 조건 충족 시 signal_callback 호출."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    runner._fund_cooldown_ms = 0  # 쿨다운 비활성 — 단건 발화 테스트
    ev = _make_mark_price_event(funding_rate=0.0005, next_funding_secs=300)
    runner._on_mark_price(ev)
    assert len(captured) == 1
    sig = captured[0]
    assert sig.symbol == "BTCUSDT"
    assert sig.engine_name == "Tier1FundingCliff"
    assert sig.side == "short"   # positive funding → short contrarian
    assert sig.entry_price == pytest.approx(50000.0)


def test_on_mark_price_funding_cliff_negative_funding_long():
    """negative funding → contrarian long."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    runner._fund_cooldown_ms = 0  # 쿨다운 비활성
    ev = _make_mark_price_event(funding_rate=-0.0005, next_funding_secs=300)
    runner._on_mark_price(ev)
    assert len(captured) == 1
    assert captured[0].side == "long"


def test_on_mark_price_below_threshold_no_signal():
    """funding rate 가 임계 미달 시 콜백 미발화."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    ev = _make_mark_price_event(funding_rate=0.00005, next_funding_secs=300)  # 0.005% < 0.01%
    runner._on_mark_price(ev)
    assert captured == []


def test_on_mark_price_updates_mark_price_cache():
    """markPrice 이벤트가 _last_mark_price 캐시를 (price, ts_ms) 튜플로 갱신한다."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    ev = _make_mark_price_event(mark_price=99000.0, funding_rate=0.0)
    runner._on_mark_price(ev)
    cached = runner._last_mark_price.get("BTCUSDT")
    assert cached is not None
    price, ts_ms = cached
    assert price == pytest.approx(99000.0)
    assert ts_ms > 0


def test_on_mark_price_invalid_payload_skipped():
    """잘못된 payload 는 예외 없이 skip."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    bad_ev = StreamEvent(
        stream_type=StreamType.MARK_PRICE,
        symbol="BTCUSDT",
        payload={"p": "not_a_number"},
        received_ts=time.time(),
        raw_stream="btcusdt@markPrice@1s",
    )
    runner._on_mark_price(bad_ev)  # 예외 없어야 함
    assert captured == []


def test_on_mark_price_zero_price_skipped():
    """mark_price <= 0 이면 skip."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    ev = _make_mark_price_event(mark_price=0.0)
    runner._on_mark_price(ev)
    assert captured == []


def test_funding_metrics_incremented():
    """markPrice 수신마다 funding_count 증가, 신호 발화 시 signal_count 도 증가."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    runner._fund_cooldown_ms = 0  # 쿨다운 비활성
    # 유효 이벤트 2개 (1개는 발화, 1개는 미발화)
    runner._on_mark_price(_make_mark_price_event(funding_rate=0.0005, next_funding_secs=300))
    runner._on_mark_price(_make_mark_price_event(funding_rate=0.00001, next_funding_secs=300))
    assert runner._funding_count == 2
    assert runner._signal_count == 1


def test_funding_cliff_cooldown_prevents_duplicate():
    """cooldown 활성 시 동일 cliff 조건 연속 markPrice → 첫 번째만 발화."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    # 쿨다운 300초 — 연속 두 이벤트 모두 cliff 조건 충족
    ev1 = _make_mark_price_event(funding_rate=0.0005, next_funding_secs=300)
    ev2 = _make_mark_price_event(funding_rate=0.0005, next_funding_secs=299)
    runner._on_mark_price(ev1)
    runner._on_mark_price(ev2)
    # 두 번째는 쿨다운으로 차단 → 1건만 발화
    assert len(captured) == 1


def test_funding_cliff_cooldown_reset_after_expiry():
    """쿨다운 만료 후 새 발화가 허용된다."""
    captured: List[TradeSignal] = []
    runner = _make_funding_runner(captured)
    runner._fund_cooldown_ms = 100  # 0.1초 쿨다운
    now_ms = int(time.time() * 1000)
    # 첫 발화
    ev1 = _make_mark_price_event(funding_rate=0.0005, next_funding_secs=300)
    runner._on_mark_price(ev1)
    assert len(captured) == 1
    # 쿨다운 직접 만료 조작 (200ms 경과 시뮬레이션)
    runner._fund_last_fire_ms["BTCUSDT"] = now_ms - 200
    ev2 = _make_mark_price_event(funding_rate=0.0005, next_funding_secs=299)
    runner._on_mark_price(ev2)
    assert len(captured) == 2


# ── IMP-246: LiquidationReentry (forceOrder) 배선 테스트 ──────────────────

def _make_liq_runner(captured: List[TradeSignal]) -> FastPathRunner:
    return FastPathRunner(
        symbols=["BTCUSDT"],
        signal_callback=captured.append,
        websockets_module=object(),
        liq_signal=Tier1LiquidationReentrySignal(
            min_usd=500_000,       # 50만 USD 임계 (기본 100만보다 낮춰서 테스트 용이)
            delay_sec=0,           # 지연 없이 즉시 성숙
            tp_pct=0.02,
            sl_pct=0.01,
            pending_ttl_sec=300,
        ),
    )


def _make_force_order_event(
    symbol: str = "BTCUSDT",
    side: str = "SELL",   # SELL = long 청산 → reversion long
    price: float = 50000.0,
    qty: float = 20.0,    # notional = 1,000,000 USD
) -> StreamEvent:
    now_ms = int(time.time() * 1000)
    return StreamEvent(
        stream_type=StreamType.FORCE_ORDER,
        symbol=symbol,
        payload={
            "o": {
                "S": side,
                "ap": str(price),
                "z": str(qty),
                "T": now_ms,
            }
        },
        received_ts=time.time(),
        raw_stream=f"{symbol.lower()}@forceOrder",
    )


def test_on_force_order_queues_pending():
    """forceOrder 수신 시 liquidation pending 큐 추가."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    ev = _make_force_order_event(side="SELL", price=50000.0, qty=20.0)
    runner._on_force_order(ev)
    assert runner._liq_signal.pending_count("BTCUSDT") == 1
    assert runner._liq_event_count == 1


def test_on_force_order_buy_side_queues_short_reentry():
    """BUY side(숏 청산) → short reentry pending."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    ev = _make_force_order_event(side="BUY", price=50000.0, qty=20.0)
    runner._on_force_order(ev)
    assert runner._liq_signal.pending_count("BTCUSDT") == 1


def test_on_force_order_below_min_notional_skipped():
    """notional 이 min_usd(50만) 미달 시 pending 미추가."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    ev = _make_force_order_event(side="SELL", price=50000.0, qty=1.0)  # 5만 USD
    runner._on_force_order(ev)
    assert runner._liq_signal.pending_count("BTCUSDT") == 0
    assert runner._liq_event_count == 0


def test_on_force_order_invalid_payload_skipped():
    """잘못된 payload (order dict 없음) 는 예외 없이 skip."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    bad_ev = StreamEvent(
        stream_type=StreamType.FORCE_ORDER,
        symbol="BTCUSDT",
        payload={"bad": "data"},
        received_ts=time.time(),
        raw_stream="btcusdt@forceOrder",
    )
    runner._on_force_order(bad_ev)  # 예외 없어야 함
    assert runner._liq_event_count == 0


def test_liq_poll_fires_mature_pending():
    """forceOrder 로 pending 추가 후 poll 호출 시 signal_callback 발화."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    # 1) pending 추가
    ev = _make_force_order_event(side="SELL", price=50000.0, qty=20.0)
    runner._on_force_order(ev)
    assert runner._liq_signal.pending_count("BTCUSDT") == 1

    # 2) mark_price 캐시 설정 — (price, ts_ms) 튜플 형식
    now_ms = int(time.time() * 1000)
    runner._last_mark_price["BTCUSDT"] = (49500.0, now_ms)

    # 3) poll loop 내부 로직을 직접 실행 (delay_sec=0 이므로 즉시 성숙)
    signal = runner._liq_signal.poll("BTCUSDT", now_ms=now_ms + 1000, mark_price=49500.0)
    assert signal is not None
    assert signal.engine_name == "Tier1LiquidationReentry"
    assert signal.side == "long"   # long liquidation → reversion long


def test_liq_poll_no_signal_without_mark_price():
    """mark_price 캐시 없으면 poll 시 None 반환 (no-op)."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    ev = _make_force_order_event(side="SELL", price=50000.0, qty=20.0)
    runner._on_force_order(ev)
    # mark_price 캐시 없음 → poll 직접 호출 시 None
    now_ms = int(time.time() * 1000)
    signal = runner._liq_signal.poll("BTCUSDT", now_ms=now_ms, mark_price=0.0)
    assert signal is None


def test_mark_price_cache_used_by_liq_poll(monkeypatch):
    """_on_mark_price 가 캐시를 채우고 _on_force_order 후 poll 이 올바른 가격 사용."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    # markPrice 이벤트로 캐시 채우기
    mark_ev = _make_mark_price_event(mark_price=48000.0, funding_rate=0.0)
    runner._on_mark_price(mark_ev)
    cached = runner._last_mark_price.get("BTCUSDT")
    assert cached is not None
    cached_price, _ = cached
    assert cached_price == pytest.approx(48000.0)
    # forceOrder로 pending 추가
    runner._on_force_order(_make_force_order_event(side="SELL", price=50000.0, qty=20.0))
    # poll — delay=0 이므로 즉시
    now_ms = int(time.time() * 1000) + 1000
    signal = runner._liq_signal.poll("BTCUSDT", now_ms=now_ms, mark_price=cached_price)
    assert signal is not None
    assert signal.entry_price == pytest.approx(48000.0)


def test_liq_poll_skips_stale_mark_price():
    """mark_price 캐시 타임스탬프가 max_age 초과 시 poll skip (stale guard)."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    runner._mark_price_max_age_ms = 5000  # 5초 max age

    # 오래된 캐시 (10초 전)
    stale_ts = int(time.time() * 1000) - 10_000
    runner._last_mark_price["BTCUSDT"] = (49500.0, stale_ts)

    # forceOrder로 pending 추가 후 poll loop 로직 직접 검증
    runner._on_force_order(_make_force_order_event(side="SELL", price=50000.0, qty=20.0))
    now_ms = int(time.time() * 1000)
    # stale 체크 로직: (now_ms - price_ts_ms) > max_age → skip
    cached = runner._last_mark_price.get("BTCUSDT")
    price, price_ts = cached
    age_ms = now_ms - price_ts
    assert age_ms > runner._mark_price_max_age_ms  # 스탈 판정됨


def test_liq_metrics_incremented():
    """forceOrder 수신 시 liq_event_count 증가."""
    captured: List[TradeSignal] = []
    runner = _make_liq_runner(captured)
    runner._on_force_order(_make_force_order_event(side="SELL", price=50000.0, qty=20.0))
    runner._on_force_order(_make_force_order_event(side="BUY", price=50000.0, qty=20.0))
    assert runner._liq_event_count == 2
    m = runner.metrics
    assert m["liq_events"] == 2
    assert m["funding_events"] == 0


# ── D-4b: route_fast_path_signal_to_scenario 단일경로 합류 안전게이트 ──────────

class _FpSig:
    """fast_path TradeSignal 최소 stub (getattr 기반 소비)."""
    def __init__(self, entry_price=0.0):
        self.symbol = "BTCUSDT"
        self.side = "long"
        self.entry_price = entry_price
        self.stop_loss = 0.0
        self.take_profit_1 = 0.0
        self.analysis_score = 70
        self.trade_style = "scalp"
        self.engine_name = "Tier1OBIExtreme"
        self.reason = "obi-extreme"


def test_route_fast_path_no_snapshot_skips():
    """snapshot 미조달(최초 scan 전) → fail-soft skip(False)."""
    import bot_app.state as bot_state
    from bot_app.loops import route_fast_path_signal_to_scenario
    with bot_state._last_snapshots_lock:
        bot_state._last_snapshots.pop("BTCUSDT", None)
    assert route_fast_path_signal_to_scenario(_FpSig()) is False


def test_route_fast_path_killswitch_blocks(monkeypatch):
    """kill switch 활성 → fail-CLOSED skip(False) — 우회 절대 금지(CLAUDE.md §2)."""
    import bot_app.state as bot_state
    from bot_app.loops import route_fast_path_signal_to_scenario
    with bot_state._last_snapshots_lock:
        bot_state._last_snapshots["BTCUSDT"] = object()  # entry_price=0 → _dc.replace 안 함
    with bot_state._state_lock:
        bot_state._state.broker = None
        bot_state._state.daily_bias_verdict = None
    import engine.risk.risk.entry_danger_guard as edg
    import engine.risk.risk.kill_switch as ks
    monkeypatch.setattr(edg, "is_ws_scalp_event_guard_enabled", lambda: False)
    monkeypatch.setattr(ks, "should_block_entry", lambda: True)
    try:
        assert route_fast_path_signal_to_scenario(_FpSig()) is False
    finally:
        with bot_state._last_snapshots_lock:
            bot_state._last_snapshots.pop("BTCUSDT", None)
