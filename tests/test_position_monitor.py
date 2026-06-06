"""Tests for PositionMonitor — SL/TP 집행, 스타일별 부분 청산, 승격, 추매."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config.settings import Settings
from engine.execution.base import OrderRequest, OrderSide, TradeStyle
from engine.execution.paper_broker import PaperBroker
from engine.execution.position_monitor import PositionMonitor
from engine.risk.risk_engine import RiskEngine
import engine.risk.kill_switch as ks


# ── 공통 픽스처 ────────────────────────────────────────────────────────────────

def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        scalp_tp1_qty_pct=0.50,
        swing_tp1_qty_pct=0.33,
        scalp_to_swing_min_profit_pct=1.5,
        swing_pyramid_max_legs=2,
        swing_pyramid_profit_pct=1.0,
    ).validate()


def _make_monitor(broker: PaperBroker, settings: Settings) -> PositionMonitor:
    return PositionMonitor(broker, settings, RiskEngine(settings))


def _open_long(broker: PaperBroker, symbol: str, qty: float, price: float,
               stop_loss=None, take_profit=None, take_profit_2=None):
    return broker.submit_order(
        OrderRequest(
            symbol=symbol,
            side=OrderSide.BUY,
            quantity=qty,
            stop_loss=stop_loss,
            take_profit=take_profit,
            take_profit_2=take_profit_2,
        ),
        market_price=price,
    )


def _open_short(broker: PaperBroker, symbol: str, qty: float, price: float,
                stop_loss=None, take_profit=None, take_profit_2=None):
    return broker.submit_order(
        OrderRequest(
            symbol=symbol,
            side=OrderSide.SELL,
            quantity=qty,
            stop_loss=stop_loss,
            take_profit=take_profit,
            take_profit_2=take_profit_2,
        ),
        market_price=price,
    )


# ── SL 집행 ───────────────────────────────────────────────────────────────────

def test_sl_triggered_long(tmp_path):
    """롱 포지션 mark_price <= stop_loss → 전량 청산."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)
    assert "BTCUSDT" in broker.positions

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})  # mark < SL

    assert "BTCUSDT" not in broker.positions
    assert any("SL 집행" in a for a in actions)


def test_sl_triggered_short(tmp_path):
    """숏 포지션 mark_price >= stop_loss → 전량 청산."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_short(broker, "BTCUSDT", qty=0.01, price=65000.0,
                stop_loss=66000.0, take_profit=64000.0)
    assert "BTCUSDT" in broker.positions

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 66100.0})  # mark >= SL

    assert "BTCUSDT" not in broker.positions
    assert any("SL 집행" in a for a in actions)


def test_sl_not_triggered(tmp_path):
    """SL 미도달 → 포지션 유지."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 64500.0})  # mark > SL

    assert "BTCUSDT" in broker.positions
    assert not any("SL 집행" in a for a in actions)


def test_sl_none_skipped(tmp_path):
    """stop_loss=None → SL 체크 스킵, 포지션 유지."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=None, take_profit=66000.0)

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 60000.0})  # 급락해도 SL 없음

    assert "BTCUSDT" in broker.positions
    assert not any("SL 집행" in a for a in actions)


def test_no_stop_loss_blocks_automatic_tp_management(tmp_path):
    """stop_loss 없는 포지션은 TP가 닿아도 수동 reconcile 전까지 자동 관리하지 않는다."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=None, take_profit=66000.0)

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 66100.0})

    assert "BTCUSDT" in broker.positions
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.01)
    assert actions == []


def test_btc_fast_sl_tightens_before_sl_check(tmp_path, monkeypatch):
    """Phase 2C-B: BTC regime-change flag can tighten SL before TP1."""
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ATR_MULT", "0.8")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)
    pos = broker._positions["BTCUSDT"]
    pos.regime_changed = True

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act(
        {"BTCUSDT": 65000.0},
        atr_by_symbol={"BTCUSDT": 250.0},
    )

    assert "BTCUSDT" in broker.positions
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(64800.0)
    assert any("BTC fast SL" in a for a in actions)


# ── TP1 집행 (스타일별 부분 청산) ─────────────────────────────────────────────

def test_tp1_scalp_50pct(tmp_path):
    """SCALP 롱 TP1 도달 → 50% 청산, tp1_hit=True, stop_loss=entry_price."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 66100.0})  # mark >= TP1

    assert "BTCUSDT" in broker.positions, "부분 청산 후 포지션 남아야 함"
    remaining = broker.positions["BTCUSDT"]
    assert abs(remaining.quantity - 0.05) < 0.001, "50% 청산 → 남은 수량 ≈ 0.05"
    assert remaining.tp1_hit is True
    assert abs(remaining.stop_loss - remaining.entry_price) < 1.0, "SL이 entry로 이동"
    assert any("TP1 집행" in a for a in actions)


def test_tp1_d6_vol_partial_off_is_identity(tmp_path, monkeypatch):
    """D6 slice2: CRYPTO_EXIT_VOL_PARTIAL_MODE off(default) → 정적 50% 청산(byte-identical)."""
    monkeypatch.delenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", raising=False)
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    broker._positions["BTCUSDT"].trade_style = TradeStyle.SCALP
    monitor = _make_monitor(broker, settings)
    # vol_state=panic 전달해도 off 면 무영향 → 50% 청산(남은 0.05).
    monitor.check_and_act({"BTCUSDT": 66100.0}, vol_state_by_symbol={"BTCUSDT": "panic"})
    assert abs(broker.positions["BTCUSDT"].quantity - 0.05) < 0.001


def test_tp1_d6_vol_partial_enforce_panic_takes_more(tmp_path, monkeypatch):
    """D6 slice2: enforce + panic → scalp 0.50×1.5=0.75 청산(남은 ≈0.025)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_MODE", "enforce")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    broker._positions["BTCUSDT"].trade_style = TradeStyle.SCALP
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 66100.0}, vol_state_by_symbol={"BTCUSDT": "panic"})
    # 0.10 * 0.75 = 0.075 청산 → 남은 ≈ 0.025
    assert abs(broker.positions["BTCUSDT"].quantity - 0.025) < 0.002


def test_d6_maxhold_enforce_panic_cuts_time_stop(tmp_path, monkeypatch):
    """D6 slice3: enforce + panic → max_hold 60*0.5=30 → 40분 보유 TIME_STOP 발화(off 면 60 미만 잔존)."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    settings = _make_settings(tmp_path)
    # off: max_hold 60 > 40분 보유 → TIME_STOP 미발화(포지션 잔존).
    monkeypatch.delenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", raising=False)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=40)
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 65500.0}, vol_state_by_symbol={"BTCUSDT": "panic"})
    assert "BTCUSDT" in broker.positions, "off: 40<60 → TIME_STOP 미발화, 잔존"

    # enforce: panic → max_hold 30 < 40분 → TIME_STOP 발화(전량청산).
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_MODE", "enforce")
    broker2 = PaperBroker(settings)
    _open_long(broker2, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p2 = broker2._positions["BTCUSDT"]
    p2.trade_style = TradeStyle.SCALP
    p2.opened_at = datetime.now(timezone.utc) - timedelta(minutes=40)
    monitor2 = _make_monitor(broker2, settings)
    monitor2.check_and_act({"BTCUSDT": 65500.0}, vol_state_by_symbol={"BTCUSDT": "panic"})
    assert "BTCUSDT" not in broker2.positions, "enforce panic: max_hold 30<40 → TIME_STOP 전량청산"


def test_tp1_d6_misconfig_nan_pct_guarded(tmp_path):
    """Codex S1: settings pct 오설정(NaN — 미검증 settings)이어도 라이브 가드 finite→0.30 → NaN qty 차단.

    validate() 는 이제 NaN tp1_qty_pct 를 fail-fast 로 reject 한다(config-load 위생).
    이 테스트는 defense-in-depth(소비지점 D6 가드)를 검증하므로, validate 를 의도적으로
    우회해 NaN 이 monitor 까지 도달하는 경로(런타임 apply_vol_state_to_partial_pct 등)를 흉내낸다.
    """
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        scalp_tp1_qty_pct=float("nan"),   # 오설정 — 가드 없으면 NaN close_qty(전량/미정의)
        swing_tp1_qty_pct=0.33,
        scalp_to_swing_min_profit_pct=1.5,
        swing_pyramid_max_legs=2,
        swing_pyramid_profit_pct=1.0,
    )  # NOTE: .validate() 생략 — validate 는 이제 NaN 을 reject(아래 D6 가드가 2차 방어선)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    broker._positions["BTCUSDT"].trade_style = TradeStyle.SCALP
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 66100.0})   # NaN → guard 0.30 → 30% 청산
    # NaN 차단 — 30% 청산 후 70% runner 잔존(전량청산/NaN qty 아님).
    assert "BTCUSDT" in broker.positions, "NaN pct 가드 — 전량청산/NaN 금지"
    rem = broker.positions["BTCUSDT"].quantity
    assert rem == rem and abs(rem - 0.07) < 0.002, f"30% 청산 → 남은 ≈0.07 (got {rem})"


def test_tp1_swing_33pct(tmp_path):
    """SWING 롱 TP1 도달 → 33% 청산, tp1_hit=True."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SWING

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 66100.0})

    assert "BTCUSDT" in broker.positions
    remaining = broker.positions["BTCUSDT"]
    # 0.10 * 0.33 = 0.033 청산 → 남은 ≈ 0.067
    assert remaining.quantity < 0.10
    assert abs(remaining.quantity - 0.067) < 0.002
    assert remaining.tp1_hit is True
    assert any("TP1 집행" in a for a in actions)


def test_tp1_short_scalp(tmp_path):
    """숏 SCALP TP1 도달 → 50% 청산."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_short(broker, "BTCUSDT", qty=0.10, price=65000.0,
                stop_loss=66000.0, take_profit=64000.0, take_profit_2=63000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})  # mark <= TP1

    assert "BTCUSDT" in broker.positions
    remaining = broker.positions["BTCUSDT"]
    assert abs(remaining.quantity - 0.05) < 0.001
    assert remaining.tp1_hit is True
    assert any("TP1 집행" in a for a in actions)


def test_tp1_fee_aware_be_long(tmp_path, monkeypatch):
    """TP1 partial close moves SL to fee-aware secured BE when enabled."""
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("FEE_RATE", "0.0004")
    monkeypatch.setenv("SLIPPAGE_BPS", "1.0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    broker._positions["BTCUSDT"].trade_style = TradeStyle.SCALP

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 66100.0})

    remaining = broker.positions["BTCUSDT"]
    assert remaining.tp1_hit is True
    expected = remaining.entry_price + abs(remaining.entry_price - remaining.initial_stop_loss) * 0.2
    assert remaining.stop_loss == pytest.approx(expected)
    assert any("TP1 집행" in a for a in actions)


def test_tp1_fee_aware_be_short(tmp_path, monkeypatch):
    """SHORT TP1 partial close moves SL below entry in the favourable direction."""
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("FEE_RATE", "0.0004")
    monkeypatch.setenv("SLIPPAGE_BPS", "1.0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_short(broker, "BTCUSDT", qty=0.10, price=65000.0,
                stop_loss=66000.0, take_profit=64000.0, take_profit_2=63000.0)
    broker._positions["BTCUSDT"].trade_style = TradeStyle.SCALP

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})

    remaining = broker.positions["BTCUSDT"]
    assert remaining.tp1_hit is True
    expected = remaining.entry_price - abs(remaining.initial_stop_loss - remaining.entry_price) * 0.2
    assert remaining.stop_loss == pytest.approx(expected)
    assert any("TP1 집행" in a for a in actions)


def test_tp1_fee_aware_does_not_retreat_better_sl(tmp_path, monkeypatch):
    """TP1 secured BE must not loosen an already tighter stop."""
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("FEE_RATE", "0.0004")
    monkeypatch.setenv("SLIPPAGE_BPS", "1.0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.stop_loss = 65300.0

    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 66100.0})

    remaining = broker.positions["BTCUSDT"]
    assert remaining.stop_loss == pytest.approx(65300.0)


def test_tp1_reduce_only_ignores_consecutive_loss_entry_gate(tmp_path):
    """TP1 partial exit must not be blocked by entry-only consecutive loss limits."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_short(broker, "BTCUSDT", qty=0.10, price=65000.0,
                stop_loss=66000.0, take_profit=64000.0, take_profit_2=63000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    risk = RiskEngine(settings)
    for _ in range(settings.max_consecutive_losses):
        risk.record_trade_result(-10.0)

    monitor = PositionMonitor(broker, settings, risk)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})

    assert "BTCUSDT" in broker.positions
    remaining = broker.positions["BTCUSDT"]
    assert abs(remaining.quantity - 0.05) < 0.001
    assert remaining.tp1_hit is True
    assert any("TP1 집행" in a for a in actions)


# ── TP2 집행 ──────────────────────────────────────────────────────────────────

def test_tp2_after_tp1(tmp_path):
    """tp1_hit=True 인 포지션, TP2 도달 → 전량 청산."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.05, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)

    pos = broker._positions["BTCUSDT"]
    pos.tp1_hit = True  # TP1은 이미 도달한 것으로 설정

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 67100.0})  # mark >= TP2

    assert "BTCUSDT" not in broker.positions, "TP2 도달 시 전량 청산"
    assert any("TP2 집행" in a for a in actions)


def test_tp2_without_tp1_skip(tmp_path):
    """tp1_hit=False → TP2 체크 안 함 (TP1 미도달 상태에서 TP2 가격에 도달해도 TP2 집행 없음)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)

    pos = broker._positions["BTCUSDT"]
    assert pos.tp1_hit is False

    monitor = _make_monitor(broker, settings)
    # TP2 가격(67000)보다 높지만 TP1(66000)도 높으므로 TP1 먼저 실행
    actions = monitor.check_and_act({"BTCUSDT": 67100.0})

    # TP1이 먼저 실행되어야 함 (TP2가 직접 실행되면 안 됨)
    assert any("TP1 집행" in a for a in actions), "TP1 먼저 실행"
    assert not any("TP2 집행" in a for a in actions), "TP2는 이 턴에 실행되지 않음"


# ── SCALP→SWING 승격 ──────────────────────────────────────────────────────────

def test_promotion_triggers(tmp_path):
    """SCALP 포지션 +1.5% 수익 → trade_style이 'swing'으로 변경."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    entry = 65000.0
    _open_long(broker, "BTCUSDT", qty=0.01, price=entry,
               stop_loss=64000.0, take_profit=66500.0, take_profit_2=68000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.tp1_hit = False

    # +1.5% 이상 mark price: 65000 * 1.016 = 66040
    mark = entry * 1.016

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": mark})

    refreshed = broker.positions.get("BTCUSDT")
    assert refreshed is not None
    assert refreshed.trade_style == TradeStyle.SWING or str(refreshed.trade_style) == "swing"
    assert any("SCALP→SWING" in a for a in actions)


def test_promotion_not_triggered_low_profit(tmp_path):
    """+0.5% 수익 → SCALP 유지."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    entry = 65000.0
    _open_long(broker, "BTCUSDT", qty=0.01, price=entry,
               stop_loss=64000.0, take_profit=66500.0, take_profit_2=68000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP

    mark = entry * 1.005  # +0.5% (기준 1.5% 미달)

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": mark})

    refreshed = broker.positions.get("BTCUSDT")
    assert refreshed is not None
    assert refreshed.trade_style == TradeStyle.SCALP
    assert not any("SCALP→SWING" in a for a in actions)


def test_promotion_not_triggered_tp1_hit(tmp_path):
    """tp1_hit=True → 승격 안 함."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    entry = 65000.0
    _open_long(broker, "BTCUSDT", qty=0.01, price=entry,
               stop_loss=64000.0, take_profit=66500.0, take_profit_2=68000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.tp1_hit = True

    mark = entry * 1.020  # +2.0%, 충분한 수익

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": mark})

    assert not any("SCALP→SWING" in a for a in actions)


# ── 추매 (불타기) ─────────────────────────────────────────────────────────────

def test_pyramid_swing_triggers(tmp_path, monkeypatch):
    """SWING 포지션 +1.1% 수익 → 추매 주문 발생, pyramid_legs += 1.

    IMP-308 S1-2: 본 셋업(0.10 BTC@65k=6500 notional)은 equity(10k)의 65%로 abs notional
    cap(50%) 초과한 비현실적 케이스 → pyramid 트리거 로직만 격리하려 abs cap 비활성.
    (abs cap 이 add-on 총합을 막는 동작은 test_risk_engine add-on 테스트가 커버.)"""
    from dataclasses import replace
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    settings = replace(_make_settings(tmp_path), max_abs_notional_pct=0.0)
    broker = PaperBroker(settings)
    entry = 65000.0
    _open_long(broker, "BTCUSDT", qty=0.10, price=entry,
               stop_loss=64000.0, take_profit=66500.0, take_profit_2=68000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SWING
    pos.leverage = 3
    pos.tp1_hit = False
    pos.pyramid_legs = 0
    pos.initial_quantity = 0.10

    mark = entry * 1.012  # +1.2% (기준 1.0% 초과)

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": mark})

    assert any("추매" in a for a in actions)
    # 추매 후 포지션 수량 증가
    refreshed = broker.positions.get("BTCUSDT")
    assert refreshed is not None
    assert refreshed.quantity > 0.10


def test_pyramid_scalp_blocked(tmp_path, monkeypatch):
    """SCALP 포지션 → 추매 안 함."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    entry = 65000.0
    _open_long(broker, "BTCUSDT", qty=0.10, price=entry,
               stop_loss=64000.0, take_profit=66500.0, take_profit_2=68000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.initial_quantity = 0.10

    mark = entry * 1.020  # 높은 수익이라도

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": mark})

    # SCALP에서는 추매 없음 (승격 여부와 무관하게 이 시점 스타일 기준)
    # 승격이 먼저 일어날 수 있으나, 추매는 promote된 후 다음 check_and_act 에서 발생
    assert not any("추매" in a for a in actions)


def test_pyramid_small_alt_policy_blocked(tmp_path, monkeypatch):
    """소형 알트는 style 조건이 맞아도 티어 정책상 추매 금지."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_POLICY_ADDON_SMALL_ENABLED", raising=False)
    settings = replace(_make_settings(tmp_path), symbols=("DOGEUSDT",))
    broker = PaperBroker(settings)
    entry = 0.10
    _open_long(broker, "DOGEUSDT", qty=1000.0, price=entry,
               stop_loss=0.095, take_profit=0.105, take_profit_2=0.11)

    pos = broker._positions["DOGEUSDT"]
    pos.trade_style = TradeStyle.SWING
    pos.tp1_hit = False
    pos.pyramid_legs = 0
    pos.initial_quantity = 1000.0

    mark = entry * 1.012

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"DOGEUSDT": mark})

    assert not any("추매" in a for a in actions)
    refreshed = broker.positions.get("DOGEUSDT")
    assert refreshed is not None
    assert refreshed.quantity == pytest.approx(1000.0)


def test_pyramid_max_legs_blocked(tmp_path, monkeypatch):
    """pyramid_legs=2(최대) → 추매 안 함."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    entry = 65000.0
    _open_long(broker, "BTCUSDT", qty=0.10, price=entry,
               stop_loss=64000.0, take_profit=66500.0, take_profit_2=68000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SWING
    pos.tp1_hit = False
    pos.pyramid_legs = 2  # 최대치
    pos.initial_quantity = 0.10

    mark = entry * 1.020

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": mark})

    assert not any("추매" in a for a in actions)


def test_pyramid_disabled_by_addon_env(tmp_path, monkeypatch):
    """CRYPTO_ADDON_ENABLED default/off means monitor add-on is advisory only."""
    monkeypatch.delenv("CRYPTO_ADDON_ENABLED", raising=False)
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    entry = 65000.0
    _open_long(broker, "BTCUSDT", qty=0.10, price=entry,
               stop_loss=64000.0, take_profit=66500.0, take_profit_2=68000.0)
    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SWING
    pos.tp1_hit = False
    pos.pyramid_legs = 0
    pos.initial_quantity = 0.10

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": entry * 1.012})

    assert not any("추매" in a for a in actions)
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.10)


# ── ALL_BLOCK 킬스위치 청산 차단 ──────────────────────────────────────────────

@pytest.fixture(autouse=False)
def reset_kill_state(tmp_path, monkeypatch):
    """각 킬스위치 테스트 후 상태 초기화."""
    monkeypatch.setenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")
    monkeypatch.setenv("CRYPTO_FREQ_KILL_COUNT", "5")
    # 킬스위치 파일을 임시 경로로 리디렉션
    kill_path = tmp_path / "kill_switch.json"
    monkeypatch.setattr(ks, "_KILL_PATH", str(kill_path))
    yield
    # 테스트 후 파일 제거 (다음 테스트 격리)
    if kill_path.exists():
        kill_path.unlink()


def test_all_block_kills_sl_execution(tmp_path, reset_kill_state):
    """ALL_BLOCK 킬스위치 활성화 → SL 조건 충족해도 청산 실행 안 됨."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)
    assert "BTCUSDT" in broker.positions

    ks.set_kill(active=True, reason="긴급정지 테스트", mode="all_block")

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})  # mark < SL

    # ALL_BLOCK → 청산 실행 안 됨
    assert "BTCUSDT" in broker.positions, "ALL_BLOCK 모드에서 포지션이 청산되면 안 됨"
    assert not any("SL 집행" in a for a in actions)


def test_entry_only_allows_sl_execution(tmp_path, reset_kill_state):
    """entry_only 킬스위치 활성화 → SL 조건 충족 시 청산 정상 실행."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)
    assert "BTCUSDT" in broker.positions

    ks.set_kill(active=True, reason="진입차단 테스트", mode="entry_only")

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})  # mark < SL

    # entry_only → 청산은 허용
    assert "BTCUSDT" not in broker.positions, "entry_only 모드에서 SL 청산은 허용"
    assert any("SL 집행" in a for a in actions)


def test_all_block_kills_tp1_execution(tmp_path, reset_kill_state):
    """ALL_BLOCK 킬스위치 활성화 → TP1 조건 충족해도 부분 청산 실행 안 됨."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)

    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP

    ks.set_kill(active=True, reason="긴급정지 테스트", mode="all_block")

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 66100.0})  # mark >= TP1

    # ALL_BLOCK → TP1 부분 청산 차단
    remaining = broker.positions.get("BTCUSDT")
    assert remaining is not None, "ALL_BLOCK 모드에서 포지션이 청산되면 안 됨"
    assert abs(remaining.quantity - 0.10) < 0.001, "수량이 변하면 안 됨"
    assert not any("TP1 집행" in a for a in actions)


def test_kill_inactive_allows_sl(tmp_path, reset_kill_state):
    """킬스위치 비활성 → SL 청산 정상 실행."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)

    # 킬스위치 비활성 상태 (파일 없음)
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})

    assert "BTCUSDT" not in broker.positions
    assert any("SL 집행" in a for a in actions)
