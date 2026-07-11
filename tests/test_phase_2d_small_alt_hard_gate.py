"""Phase 2-D — Small-alt event-momentum hard gate 단위 테스트.

hard checks:
1. RVOL >= min threshold
2. quote_volume_recent (1h) >= min threshold
3. spread_stability (current spread <= max threshold)
4. orderflow OBI or TFI alignment with side
5. adverse liquidation-risk block
6. tier_policy small-alt authority + entry_score_min

default ON for Phase 2-D; env opt-out remains available.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List, Optional

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from engine.decide.signal.alt_gate import (
    _compute_obi,
    _compute_recent_quote_volume,
    _evaluate_small_alt_hard_gate,
    _is_phase_2d_hard_gate_enabled,
    evaluate_alt_gate,
)
from trade.strategy.engines.trend_pullback import TradeSignal


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED",
        "CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT",
        "CRYPTO_SMALL_ALT_MAX_SPREAD_PCT",
        "CRYPTO_SMALL_ALT_MIN_OBI_ALIGN",
        "CRYPTO_SMALL_ALT_MIN_TFI_ALIGN",
        "CRYPTO_SMALL_ALT_LIQUIDATION_RISK_USDT",
        "CRYPTO_PHASE_2D_MIN_RVOL",
        "CRYPTO_SMALL_ALT_VOL_GATE_ENABLED",
        "CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED",
        "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
        "CRYPTO_PHASE_2D_TIMING_WEIGHT_SCALP",
        "CRYPTO_PHASE_2D_TIMING_WEIGHT_DAY",
        "CRYPTO_PHASE_2D_TIMING_WEIGHT_SWING",
    ):
        monkeypatch.delenv(key, raising=False)


def _candles(n: int = 30, base: float = 1.0, vol: float = 100_000.0) -> List[Candle]:
    now = datetime.now(timezone.utc)
    out: List[Candle] = []
    for i in range(n):
        ts = now - timedelta(minutes=15 * (n - i))
        out.append(Candle(timestamp=ts, open=base, high=base * 1.001,
                           low=base * 0.999, close=base, volume=vol))
    return out


def _event_candles(
    n: int = 30,
    base: float = 1.0,
    prior_vol: float = 100_000.0,
    current_vol: float = 500_000.0,
) -> List[Candle]:
    out = _candles(n=n, base=base, vol=prior_vol)
    last = out[-1]
    out[-1] = Candle(
        timestamp=last.timestamp,
        open=last.open,
        high=last.high,
        low=last.low,
        close=last.close,
        volume=current_vol,
    )
    return out


def _orderbook(bid_qty: float = 100.0, ask_qty: float = 100.0,
               bid_price: float = 1.0, ask_price: float = 1.001) -> dict:
    return {
        "bid_prices": [bid_price],
        "ask_prices": [ask_price],
        "bid_volumes": [bid_qty, bid_qty / 2, bid_qty / 4, bid_qty / 8, bid_qty / 16],
        "ask_volumes": [ask_qty, ask_qty / 2, ask_qty / 4, ask_qty / 8, ask_qty / 16],
    }


def _snapshot(
    *,
    symbol: str = "PEPEUSDT",
    candles: Optional[List[Candle]] = None,
    orderbook: Optional[dict] = None,
) -> MarketSnapshot:
    return MarketSnapshot(
        symbol=symbol,
        mark_price=1.0,
        funding_rate=0.0,
        candles_15m=candles if candles is not None else _candles(),
        candles_1h=_candles(n=20),
        orderbook=orderbook if orderbook is not None else _orderbook(),
    )


def _signal(symbol: str = "PEPEUSDT", side: str = "long",
            analysis_score: int = 70, trade_style: str = "scalp") -> TradeSignal:
    return TradeSignal(
        symbol=symbol,
        side=side,
        entry_price=1.0,
        stop_loss=0.99,
        take_profit_1=1.01,
        take_profit_2=1.02,
        reason="test",
        analysis_score=analysis_score,
        trade_style=trade_style,
    )


# ── flag default ON / opt-out ───────────────────────────────────────────

def test_hard_gate_default_on():
    assert _is_phase_2d_hard_gate_enabled() is True


def test_hard_gate_env_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "0")
    assert _is_phase_2d_hard_gate_enabled() is False


# ── helpers ─────────────────────────────────────────────────────────────

def test_compute_recent_quote_volume_returns_sum():
    cs = _candles(n=4, base=1.0, vol=100_000.0)  # 1.0 × 100k × 4 = 400k
    snap = _snapshot(candles=cs)
    qv = _compute_recent_quote_volume(snap, lookback=4)
    assert qv == pytest.approx(400_000.0)


def test_compute_recent_quote_volume_none_empty_snapshot():
    snap = MarketSnapshot(symbol="X", mark_price=1.0, funding_rate=0.0,
                          candles_15m=[], candles_1h=[])
    assert _compute_recent_quote_volume(snap) is None


def test_compute_obi_balanced():
    snap = _snapshot(orderbook=_orderbook(bid_qty=100.0, ask_qty=100.0))
    obi = _compute_obi(snap, levels=5)
    assert obi == pytest.approx(0.0)


def test_compute_obi_bid_dominant():
    snap = _snapshot(orderbook=_orderbook(bid_qty=300.0, ask_qty=100.0))
    obi = _compute_obi(snap)
    assert obi is not None and obi > 0.4


def test_compute_obi_ask_dominant():
    snap = _snapshot(orderbook=_orderbook(bid_qty=100.0, ask_qty=300.0))
    obi = _compute_obi(snap)
    assert obi is not None and obi < -0.4


def test_compute_obi_no_orderbook_returns_none():
    # _snapshot의 default fallback 우회 — MarketSnapshot 직접 생성 (orderbook=None)
    snap = MarketSnapshot(
        symbol="PEPEUSDT", mark_price=1.0, funding_rate=0.0,
        candles_15m=_candles(), candles_1h=_candles(n=10), orderbook=None,
    )
    assert _compute_obi(snap) is None


# ── hard gate evaluator ─────────────────────────────────────────────────

def test_hard_gate_passes_when_all_checks_ok(monkeypatch):
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100000")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    # high volume + tight spread + bid-dominant book
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert passed, reason


def test_hard_gate_malformed_numeric_env_uses_safe_defaults(monkeypatch):
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "bad-number")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "bad-number")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    cs = _event_candles(n=10, base=1.0, prior_vol=1_000_000.0, current_vol=4_000_000.0)
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert passed, reason


def test_hard_gate_blocks_low_rvol(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _candles(n=10, base=1.0, vol=500_000.0)  # RVOL ≈ 1.0
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "rvol" in reason


def test_hard_gate_blocks_low_quote_volume(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "10000000")
    cs = _event_candles(n=10, base=1.0, prior_vol=100.0, current_vol=500.0)
    snap = _snapshot(candles=cs)
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "quote_vol" in reason


def test_hard_gate_blocks_wide_spread(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.0005")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_price=1.0, ask_price=1.005)  # 0.5% spread
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "spread" in reason


def test_hard_gate_blocks_long_with_ask_heavy_book(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=50.0, ask_qty=500.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "orderflow" in reason.lower()


def test_hard_gate_blocks_short_with_bid_heavy_book(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=500.0, ask_qty=50.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="short", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "orderflow" in reason.lower()


def test_hard_gate_allows_tfi_alignment_when_top5_obi_neutral(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_TFI_ALIGN", "0.1")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = {
        "bid_prices": [1.0],
        "ask_prices": [1.0005],
        "bid_volumes": [100, 100, 100, 100, 100, 2000],
        "ask_volumes": [100, 100, 100, 100, 100],
    }
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert passed, reason


def test_hard_gate_blocks_no_orderbook(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    snap = _snapshot(candles=cs, orderbook=None)
    snap = MarketSnapshot(
        symbol="PEPEUSDT", mark_price=1.0, funding_rate=0.0,
        candles_15m=cs, candles_1h=_candles(n=10), orderbook=None,
    )
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "spread_unavailable" in reason


def test_hard_gate_low_analysis_score_no_longer_blocks(monkeypatch):
    """⭐P1b(2026-06-29): entry_score_min 방향-편향 score veto 제거(G1 0-fill·도리#1).
    과거엔 analysis_score < entry_score_min 이면 차단(directional veto: confluence 방향점수에 절대
    cutoff = 역추세 좋은자리 사멸)이었으나, 이제 score 는 진입을 막지 않는다 — side-neutral 품질
    (rvol/quote_vol/spread/orderflow/liquidation, step1~5)만 통과하면 pass. 진입 score 권위는
    executor cond_sat(IMP-255) + grade scout(P1a)."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    sig = _signal(side="long", analysis_score=10)  # very low — 더이상 score 로 차단 안 됨
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    # side-neutral 품질(step1~5) 통과 → score 무관하게 pass. reason 에 score/entry_score_min 부재.
    assert passed, f"P1b: 저점수 단독 차단 금지 — reason={reason}"


def test_hard_gate_blocks_adverse_liquidation(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_LIQUIDATION_RISK_USDT", "100000")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    snap = MarketSnapshot(
        symbol=snap.symbol,
        mark_price=snap.mark_price,
        funding_rate=snap.funding_rate,
        candles_15m=snap.candles_15m,
        candles_1h=snap.candles_1h,
        orderbook=snap.orderbook,
        liquidation_usdt=250_000.0,
        long_short_ratio=1.5,
    )
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "liquidation_risk" in reason


def test_hard_gate_allows_favorable_liquidation(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_LIQUIDATION_RISK_USDT", "100000")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    snap = MarketSnapshot(
        symbol=snap.symbol,
        mark_price=snap.mark_price,
        funding_rate=snap.funding_rate,
        candles_15m=snap.candles_15m,
        candles_1h=snap.candles_1h,
        orderbook=snap.orderbook,
        liquidation_usdt=-250_000.0,
        long_short_ratio=1.5,
    )
    sig = _signal(side="long", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert passed, reason


def test_hard_gate_blocks_short_with_negative_liquidation(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_LIQUIDATION_RISK_USDT", "100000")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=100.0, ask_qty=300.0,
                    bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    snap = MarketSnapshot(
        symbol=snap.symbol,
        mark_price=snap.mark_price,
        funding_rate=snap.funding_rate,
        candles_15m=snap.candles_15m,
        candles_1h=snap.candles_1h,
        orderbook=snap.orderbook,
        liquidation_usdt=-250_000.0,
        long_short_ratio=1.5,
    )
    sig = _signal(side="short", analysis_score=80)
    passed, reason = _evaluate_small_alt_hard_gate(sig, snap)
    assert not passed
    assert "liquidation_risk" in reason


# ── integration: evaluate_alt_gate dispatcher ─────────────────────────

def test_alt_gate_skips_hard_gate_when_disabled(monkeypatch):
    """opt-out → small_alt 진입 시 hard gate 호출 X."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "0")
    # vol gate / squeeze guard 비활성하여 잡음 줄임
    monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
    snap = _snapshot()
    sig = _signal(side="long")
    # btc snapshot None → neutral
    result = evaluate_alt_gate(sig, snap, btc_snapshot=None)
    assert result.tier == "small_alt"
    # default OFF 이므로 hard gate block_reason 가 reason 에 없음
    assert "phase_2d_hard_gate" not in (result.block_reason or "")


def test_alt_gate_malformed_legacy_rvol_env_does_not_crash(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", "bad-number")
    snap = _snapshot()
    sig = _signal(side="long")
    result = evaluate_alt_gate(sig, snap, btc_snapshot=None)
    assert result.tier == "small_alt"
    assert not result.passed
    assert "small_alt_vol_gate" in (result.block_reason or "")


def test_alt_gate_invokes_hard_gate_when_enabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "10000000000")  # 10B → 확실 block
    snap = _snapshot()
    sig = _signal(side="long")
    result = evaluate_alt_gate(sig, snap, btc_snapshot=None)
    assert not result.passed
    assert "phase_2d_hard_gate" in result.block_reason


# ── S2-b: style-aware 타이밍 게이트 (rvol/orderflow/spread) ─────────────────

def test_s2b_swing_bypasses_low_rvol(monkeypatch):
    """swing(weight 0) → rvol floor 면제(scalp 면 block). BOT_ON: rvol 이 정당 swing short 차단."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _candles(n=10, base=1.0, vol=500_000.0)  # RVOL ≈ 1.0 < 1.5
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0, bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    # scalp → block
    passed_sc, reason_sc = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="scalp"), snap)
    assert not passed_sc and "rvol" in reason_sc
    # swing → bypass
    passed_sw, reason_sw = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="swing"), snap)
    assert passed_sw, reason_sw


def test_s2b_day_relaxes_rvol(monkeypatch):
    """day(weight 0.5) → rvol floor 절반(0.75). RVOL≈1.0 통과(scalp 1.5 면 block)."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _candles(n=10, base=1.0, vol=500_000.0)  # RVOL ≈ 1.0
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0, bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    passed, reason = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="day"), snap)
    assert passed, reason


def test_s2b_swing_bypasses_orderflow_misalign(monkeypatch):
    """swing → orderflow misalign(long+ask-heavy) 면제(scalp 면 block)."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=50.0, ask_qty=500.0, bid_price=1.0, ask_price=1.0005)
    snap = _snapshot(candles=cs, orderbook=ob)
    passed_sc, reason_sc = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="scalp"), snap)
    assert not passed_sc and "orderflow" in reason_sc.lower()
    passed_sw, reason_sw = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="swing"), snap)
    assert passed_sw, reason_sw


def test_s2b_swing_bypasses_wide_spread(monkeypatch):
    """swing → wide spread 면제(scalp 면 block). 즉시체결 정밀도가 multi-day 무의미."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.0005")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0, bid_price=1.0, ask_price=1.005)  # 0.5%
    snap = _snapshot(candles=cs, orderbook=ob)
    passed_sc, reason_sc = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="scalp"), snap)
    assert not passed_sc and "spread" in reason_sc
    passed_sw, reason_sw = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="swing"), snap)
    assert passed_sw, reason_sw


def test_s2b_swing_still_blocked_by_quote_vol(monkeypatch):
    """품질·안전 게이트(quote_vol)는 style-blind — swing 도 차단."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "10000000")
    cs = _event_candles(n=10, base=1.0, prior_vol=100.0, current_vol=500.0)
    snap = _snapshot(candles=cs)
    passed, reason = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="swing"), snap)
    assert not passed and "quote_vol" in reason


def test_s2b_swing_still_blocked_by_adverse_liquidation(monkeypatch):
    """품질·안전 게이트(liquidation)는 style-blind — swing 도 차단."""
    monkeypatch.setenv("CRYPTO_PHASE_2D_MIN_RVOL", "1.5")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_QUOTE_VOL_USDT", "100")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MAX_SPREAD_PCT", "0.01")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_MIN_OBI_ALIGN", "0.1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_LIQUIDATION_RISK_USDT", "100000")
    cs = _event_candles(n=10, base=1.0, prior_vol=100_000.0, current_vol=500_000.0)
    ob = _orderbook(bid_qty=300.0, ask_qty=100.0, bid_price=1.0, ask_price=1.0005)
    base = _snapshot(candles=cs, orderbook=ob)
    snap = MarketSnapshot(
        symbol=base.symbol, mark_price=base.mark_price, funding_rate=base.funding_rate,
        candles_15m=base.candles_15m, candles_1h=base.candles_1h, orderbook=base.orderbook,
        liquidation_usdt=250_000.0, long_short_ratio=1.5,
    )
    passed, reason = _evaluate_small_alt_hard_gate(
        _signal(side="long", analysis_score=80, trade_style="swing"), snap)
    assert not passed and "liquidation_risk" in reason


def test_s2b_legacy_vol_gate_style_aware_full_path(monkeypatch):
    """전체 evaluate_alt_gate() 경로: legacy small_alt_vol_gate(3.0x) 도 style-aware.

    Codex S2: phase-2d 만 면제하면 그 뒤 legacy rvol gate 가 swing 을 막음 → 양쪽 일관 적용 확인.
    """
    monkeypatch.setenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "0")  # legacy gate 격리
    monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", "3.0")
    cs = _candles(n=10, base=1.0, vol=500_000.0)  # RVOL ≈ 1.0 < 3.0
    snap = _snapshot(candles=cs)
    # scalp → legacy vol gate 차단
    r_sc = evaluate_alt_gate(_signal(side="long", trade_style="scalp"), snap, btc_snapshot=None)
    assert not r_sc.passed and "small_alt_vol_gate" in (r_sc.block_reason or "")
    # swing → legacy vol gate 면제(다른 사유로 막힐 순 있어도 vol_gate 는 아님)
    r_sw = evaluate_alt_gate(_signal(side="long", trade_style="swing"), snap, btc_snapshot=None)
    assert "small_alt_vol_gate" not in (r_sw.block_reason or "")


def test_s2b_timing_weight_monotone_and_defaults():
    """weight 단조 scalp≥day≥swing + scalp=1.0(byte-identical)·swing=0.0(면제)·unknown→scalp."""
    from engine.decide.signal.alt_gate import _phase_2d_timing_weight
    sc = _phase_2d_timing_weight("scalp")
    dy = _phase_2d_timing_weight("day")
    sw = _phase_2d_timing_weight("swing")
    assert sc == 1.0 and sw == 0.0
    assert sc >= dy >= sw
    assert _phase_2d_timing_weight("garbage") == 1.0  # fail-safe → scalp(엄격)
    assert _phase_2d_timing_weight(None) == 1.0
