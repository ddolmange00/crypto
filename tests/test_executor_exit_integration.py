"""Integration tests — PositionMonitor + chandelier + triple_barrier + partial_exit.

⭐ 2026-05-23 cranky-wilbur Phase A.

검증 항목:
1. Time stop 통합 — 보유시간 초과 시 자동 청산
2. Chandelier ratchet 통합 — TP1 hit 후 ATR 제공 시 SL ratchet up
3. 우선순위 — Time stop > SL > TP2 > TP1
4. binance_virtual 미사용 (paper) 정합 — 기존 552 baseline 보존
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, TradeStyle, PositionSide
from engine.execute.execution.paper_broker import PaperBroker
from engine.execute.execution.position_monitor import PositionMonitor
from engine.risk.risk.risk_engine import RiskEngine


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        scalp_tp1_qty_pct=0.50,
        swing_tp1_qty_pct=0.33,
        scalp_to_swing_min_profit_pct=1.5,
    ).validate()


def _monitor(broker: PaperBroker, settings: Settings) -> PositionMonitor:
    return PositionMonitor(broker, settings, RiskEngine(settings))


def _open_long(broker, symbol, qty, price, sl=None, tp1=None, tp2=None):
    return broker.submit_order(
        OrderRequest(
            symbol=symbol, side=OrderSide.BUY, quantity=qty,
            stop_loss=sl, take_profit=tp1, take_profit_2=tp2,
        ),
        market_price=price,
    )


# ── 1. Time stop 통합 ────────────────────────────────────────────────────────

def test_integration_time_stop_triggers(tmp_path, monkeypatch):
    """보유시간 > scalp 60min → TIME_STOP 집행."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    # opened_at 65분 전
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)
    pos.max_favorable_r = 0.2  # L1: peak≥0.1 → early_loss_cut 면제(TIME_STOP mechanic 격리)

    monitor = _monitor(broker, settings)
    # 현재가는 TP/SL 범위 내, 손실측(64500) — W2(2026-07-07): 이익 러너는 부분익절+트레일이므로
    # 전량 시간컷 mechanic 은 손실측 mark 로 검증(손실 러너는 W2 무관 전량 시간컷).
    actions = monitor.check_and_act({"BTCUSDT": 64500.0})

    assert "BTCUSDT" not in broker.positions, "time_stop 시 전량 청산"
    assert any("TIME_STOP" in a for a in actions)


def test_integration_time_stop_not_triggered_fresh(tmp_path, monkeypatch):
    """보유시간 < max_hold → 정상 유지."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=10)

    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 65500.0})

    assert "BTCUSDT" in broker.positions
    assert not any("TIME_STOP" in a for a in actions)


def test_integration_time_stop_disabled(tmp_path, monkeypatch):
    """CRYPTO_TRIPLE_BARRIER_ENABLED=0 → time stop 미적용."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=1000)  # 매우 오래

    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 65500.0})

    # disabled → 청산 안 함
    assert "BTCUSDT" in broker.positions
    assert not any("TIME_STOP" in a for a in actions)


# ── 2. Chandelier ratchet 통합 ────────────────────────────────────────────────

def test_integration_chandelier_ratchet_after_tp1(tmp_path, monkeypatch):
    # IMP-064a follow-up: isolate from .env-enabled BE-R trigger
    monkeypatch.delenv("CRYPTO_BREAKEVEN_R_ENABLED", raising=False)
    """TP1 hit 후 ATR 제공 시 SL ratchet up."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.10, 65000.0, sl=64000.0, tp1=66000.0, tp2=68000.0)
    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.tp1_hit = True
    pos.stop_loss = 65000.0  # 이미 BE 이동된 상태
    pos.recent_high = None

    monitor = _monitor(broker, settings)
    # 기본 exit_profile(SCALP=2.0) 적용: 가격 67000, ATR=200 → SL = 67000 - 400 = 66600
    actions = monitor.check_and_act(
        {"BTCUSDT": 67000.0},
        atr_by_symbol={"BTCUSDT": 200.0},
    )

    refreshed = broker.positions["BTCUSDT"]
    assert refreshed.stop_loss == pytest.approx(66600.0)
    assert any("Chandelier" in a for a in actions)


def test_integration_chandelier_skipped_before_tp1(tmp_path, monkeypatch):
    """tp1_hit=False → chandelier 미적용 (entry SL 보존)."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.10, 65000.0, sl=64000.0, tp1=66000.0, tp2=68000.0)
    pos = broker._positions["BTCUSDT"]
    pos.tp1_hit = False

    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act(
        {"BTCUSDT": 65500.0},  # TP1 미달
        atr_by_symbol={"BTCUSDT": 200.0},
    )

    refreshed = broker.positions["BTCUSDT"]
    assert refreshed.stop_loss == 64000.0  # 변화 없음
    assert not any("Chandelier" in a for a in actions)


def test_integration_chandelier_no_atr_skipped(tmp_path, monkeypatch):
    """ATR 미제공 → chandelier no-op."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    # IMP-064a follow-up: isolate from .env-enabled BE-R trigger
    monkeypatch.delenv("CRYPTO_BREAKEVEN_R_ENABLED", raising=False)
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.10, 65000.0, sl=64000.0, tp1=66000.0, tp2=68000.0)
    pos = broker._positions["BTCUSDT"]
    pos.tp1_hit = True
    pos.stop_loss = 65000.0

    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 65500.0})  # atr_by_symbol=None, TP1 미도달

    refreshed = broker.positions["BTCUSDT"]
    assert refreshed.stop_loss == 65000.0  # 변화 없음
    assert not any("Chandelier" in a for a in actions)


# ── 3. 우선순위 ───────────────────────────────────────────────────────────────

def test_integration_priority_sl_over_time(tmp_path, monkeypatch):
    """IMP-306: 보유초과 + SL 동시 충족 → **SL_HIT 우선**(가격청산 실제 발생 = 정확 attribution).

    구버그: TIME_STOP 이 SL 선점해 손절을 TIME_STOP 으로 오귀속. 수정: SL/TP2(전량청산)가
    TIME_STOP 보다 먼저. PnL 동일(둘 다 mark 청산), exit_reason 만 정확.
    """
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    broker._positions["BTCUSDT"].opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)

    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})  # 보유 65≥60 AND mark<SL

    assert "BTCUSDT" not in broker.positions
    assert any("SL 집행" in a for a in actions)   # SL 우선
    assert not any("TIME_STOP" in a for a in actions)


def test_integration_priority_tp2_over_time(tmp_path, monkeypatch):
    """보유초과 + TP2 동시 충족 → TP2_HIT 우선(전량청산, 정확 attribution)."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)
    pos.tp1_hit = True  # TP2 체크는 tp1_hit 전제
    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 67100.0})  # 보유초과 AND mark≥TP2
    assert "BTCUSDT" not in broker.positions
    assert any("TP2 집행" in a for a in actions)
    assert not any("TIME_STOP" in a for a in actions)


def test_integration_time_stop_when_no_barrier(tmp_path, monkeypatch):
    """보유초과 + 가격 SL/TP 미도달(중간) → TIME_STOP 전량청산."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    broker._positions["BTCUSDT"].opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)
    broker._positions["BTCUSDT"].max_favorable_r = 0.2  # L1: peak≥0.1 → early_loss_cut 면제(TIME_STOP 격리)
    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 64500.0})  # 보유초과, 손실측 SL/TP 미도달(W2 무관 전량컷)
    assert "BTCUSDT" not in broker.positions
    assert any("TIME_STOP" in a for a in actions)


def test_integration_time_stop_full_close_over_tp1_partial(tmp_path, monkeypatch):
    """보유초과 + TP1(부분) 도달 → **TIME_STOP 전량청산 우선**(전량종료 보존, 부분 아님).

    W2(2026-07-07): 이익 러너 TIME_STOP 부분익절 도입으로 이 IMP-306 전량-우선 규칙은 rollback
    경로(CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED=0)에서만 성립 — flag OFF 로 그 경로를 고정 검증.
    default-ON(이익 러너 → 부분+트레일)은 test_position_monitor::test_w2_* 가 커버."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    monkeypatch.setenv("CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED", "0")  # W2 rollback = IMP-306 전량우선
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.10, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)  # 보유초과
    pos.trade_style = TradeStyle.SCALP
    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 66100.0})  # mark≥TP1 부분조건 AND 보유초과
    assert "BTCUSDT" not in broker.positions          # 전량청산(부분 아님)
    assert any("TIME_STOP" in a for a in actions)
    assert not any("TP1" in a for a in actions)


# ── 4. 회귀 — partial_tp1_done flag SSOT ──────────────────────────────────────

def test_integration_tp1_sets_partial_tp1_done_flag(tmp_path):
    """기존 TP1 분기 → partial_tp1_done flag 자동 갱신 (SSOT)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.10, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    assert pos.partial_tp1_done is False

    monitor = _monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 66100.0})

    refreshed = broker.positions["BTCUSDT"]
    assert refreshed.partial_tp1_done is True
    assert refreshed.tp1_hit is True
