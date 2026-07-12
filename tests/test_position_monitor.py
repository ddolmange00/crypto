"""Tests for PositionMonitor — SL/TP 집행, 스타일별 부분 청산, 승격, 추매."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config.settings import Settings
from trade.execute.base import OrderRequest, OrderSide, PositionSide, TradeStyle
from trade.execute.paper_broker import PaperBroker
from trade.manage.position_monitor import PositionMonitor
from trade.risk.risk_engine import RiskEngine
import trade.risk.kill_switch as ks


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
    """R9(2026-06-23): BTC fast profit-lock — moved≥trigger_R 시 SL tighten(regime 트리거 제거됨)."""
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ATR_MULT", "0.8")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_TRIGGER_R", "0.3")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)

    monitor = _make_monitor(broker, settings)
    # moved=400 ≥ threshold(risk 1000×0.3=300) → fast_profit_r tighten. candidate=65400-250×0.8=65200.
    actions = monitor.check_and_act(
        {"BTCUSDT": 65400.0},
        atr_by_symbol={"BTCUSDT": 250.0},
    )

    assert "BTCUSDT" in broker.positions
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(65200.0)
    assert any("BTC fast SL" in a for a in actions)


# ── TP1 집행 (스타일별 부분 청산) ─────────────────────────────────────────────

def test_tp1_scalp_50pct(tmp_path):
    """SCALP 롱 TP1 도달 → 50% 청산, tp1_hit=True, SL은 fee-aware secured BE."""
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
    expected_offset = (remaining.entry_price - remaining.initial_stop_loss) * 0.2
    assert remaining.stop_loss == pytest.approx(remaining.entry_price + expected_offset)
    assert any("TP1 집행" in a for a in actions)


def test_tp1_d6_vol_partial_off_is_identity(tmp_path, monkeypatch):
    """D6 slice2: CRYPTO_EXIT_VOL_PARTIAL_ENABLED explicit off → 정적 50% 청산(rollback 경로)."""
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "0")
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
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1")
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
    # 명시 off(rollback — default 는 ON, 2026-07-02): max_hold 60 > 40분 → TIME_STOP 미발화(포지션 잔존).
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_ENABLED", "0")
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=40)
    p.max_favorable_r = 0.2  # L1: peak≥0.1 → early_loss_cut 면제(maxhold 로직 검증 격리)
    monitor = _make_monitor(broker, settings)
    # W2(2026-07-07): mark 는 손실측(64500, SL 64000 미hit) — vol-maxhold enforce 검증을 W2 이익
    # 러너 부분익절과 분리(손실 러너는 W2 무관 전량 시간컷 유지).
    monitor.check_and_act({"BTCUSDT": 64500.0}, vol_state_by_symbol={"BTCUSDT": "panic"})
    assert "BTCUSDT" in broker.positions, "off: 40<60 → TIME_STOP 미발화, 잔존"

    # enforce: panic → max_hold 30 < 40분 → TIME_STOP 발화(전량청산).
    monkeypatch.setenv("CRYPTO_EXIT_VOL_MAXHOLD_ENABLED", "1")
    broker2 = PaperBroker(settings)
    _open_long(broker2, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p2 = broker2._positions["BTCUSDT"]
    p2.trade_style = TradeStyle.SCALP
    p2.opened_at = datetime.now(timezone.utc) - timedelta(minutes=40)
    p2.max_favorable_r = 0.2  # L1: peak≥0.1 → early_loss_cut 면제(maxhold 로직 검증 격리)
    monitor2 = _make_monitor(broker2, settings)
    monitor2.check_and_act({"BTCUSDT": 64500.0}, vol_state_by_symbol={"BTCUSDT": "panic"})
    assert "BTCUSDT" not in broker2.positions, "enforce panic: max_hold 30<40 → TIME_STOP 전량청산"


# ── W2 (2026-07-07 승자 조기컷 S1): 이익 러너 TIME_STOP → 부분익절 + 트레일 전환 ──────────────

def test_w2_timestop_profit_partial_and_trail(tmp_path):
    """이익 중(fav_r>0)·TP1 미도달 러너가 TIME_STOP due → 전량청산 대신 50% 부분익절 + SL→BE.
    잔량은 잔존(트레일 관리 이양). trend 미전달 → W1 연장 없음(native 컷 due)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=120)  # >60 native, grace 밖
    monitor = _make_monitor(broker, settings)
    # mark 65300 = +0.3R(이익), TP1(66000) 미도달.
    actions = monitor.check_and_act({"BTCUSDT": 65300.0})
    assert "BTCUSDT" in broker.positions, "이익 러너는 전량 시간컷 금지(부분+트레일)"
    rem = broker.positions["BTCUSDT"].quantity
    assert abs(rem - 0.05) < 0.002, f"50% 부분익절 → 잔량 ≈0.05 (got {rem})"
    assert any("부분익절" in a for a in actions), f"부분익절 액션 없음: {actions}"
    # SL→BE ratchet: 원 SL(64000) 위로 이동(≈entry 65000).
    assert broker.positions["BTCUSDT"].stop_loss > 64000.0
    assert not broker.positions["BTCUSDT"].tp1_hit, "time_stop partial 은 tp1_hit 를 세우지 않음"

    # 2차 틱: 여전히 due·이익이나 _time_stop_partial_done 가드 → 재-partial 없음(잔량 불변).
    monitor.check_and_act({"BTCUSDT": 65300.0})
    assert "BTCUSDT" in broker.positions
    assert abs(broker.positions["BTCUSDT"].quantity - 0.05) < 0.002, "재-partial 금지(1회)"


def test_w2_f2_subbuffer_profit_full_timestop(tmp_path):
    """F2(2-lens 수렴 2026-07-08): 0<fav_r≤BE buffer(0.2R) 구간은 부분전환 금지 — BE SL 이 현재가
    너머라 다음 틱 즉시 SL 스톱아웃(TIME_STOP 이 SL 로 라벨 오염)이므로 전량 TIME_STOP(정직 라벨) 유지."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=120)
    p.max_favorable_r = 0.2  # L1 조기손실컷 면제(peak≥0.1) — TIME_STOP 경로 격리
    monitor = _make_monitor(broker, settings)
    # mark 65100 = +0.1R — 이익이지만 BE buffer(0.2R) 미만 → 부분전환 없이 전량 시간컷.
    actions = monitor.check_and_act({"BTCUSDT": 65100.0})
    assert "BTCUSDT" not in broker.positions, "sub-buffer 이익은 전량 시간컷(부분전환 금지)"
    assert any("TIME_STOP 집행" in a for a in actions), f"전량 TIME_STOP 액션 없음: {actions}"


def test_w2_f2_tight_stop_fee_dominated_floor(tmp_path):
    """quant S2-1(2026-07-08): 타이트 스톱(<0.5%)은 fee_offset 이 r_offset(0.2R) 초과 → 게이트 하한이
    be_offset_r 로 올라가, fav_r 이 0.2R 은 넘지만 fee-도달R 미만이면 부분전환 금지(전량 TIME_STOP).
    entry 65000·SL 64740(0.4%, risk_dist=260): r_offset=52, fee_offset=round_trip(0.001)·65000=65
    → be_offset=65 price → be_offset_r=65/260≈0.25R. fav_r=+0.22R(mark 65057.2)은 0.2 초과·0.25 미만."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64740.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=120)
    p.max_favorable_r = 0.5  # L1 면제
    monitor = _make_monitor(broker, settings)
    # mark 65057.2 → fav_r=(65057.2-65000)/260≈+0.22R: r_offset floor(0.2)는 넘으나 be_offset_r(0.25) 미만.
    actions = monitor.check_and_act({"BTCUSDT": 65057.2})
    assert "BTCUSDT" not in broker.positions, "fee-지배 타이트 스톱: 0.2<fav<0.25R 는 전량 TIME_STOP(부분전환 금지)"
    assert any("TIME_STOP 집행" in a for a in actions), f"전량 TIME_STOP 아님: {actions}"


def test_w2_f1_partial_done_persists_restart(tmp_path, monkeypatch):
    """F1(2-lens 수렴 2026-07-08): time_stop_partial_done 이 broker save/load 로 영속 —
    재시작(새 broker 인스턴스) 후에도 재-partial 금지(0.5^n churn 차단).
    IMP-353 선례 미러: persist env 재활성(conftest 전역 OFF) + positions_path 명시."""
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=tmp_path / "positions_paper.json",
        scalp_tp1_qty_pct=0.50,
        swing_tp1_qty_pct=0.33,
        scalp_to_swing_min_profit_pct=1.5,
        swing_pyramid_max_legs=2,
        swing_pyramid_profit_pct=1.0,
    ).validate()
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=120)
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 65300.0})  # +0.3R > buffer → 부분익절 발화
    assert broker.positions["BTCUSDT"].time_stop_partial_done is True
    # 재시작 모사: 같은 상태경로의 새 broker 가 디스크에서 복원.
    broker2 = PaperBroker(settings)
    p2 = broker2.positions.get("BTCUSDT")
    assert p2 is not None and p2.time_stop_partial_done is True, "재시작 후 플래그 영속"
    qty_before = p2.quantity
    monitor2 = _make_monitor(broker2, settings)
    monitor2.check_and_act({"BTCUSDT": 65300.0})
    assert "BTCUSDT" in broker2.positions
    assert abs(broker2.positions["BTCUSDT"].quantity - qty_before) < 1e-9, "재시작 후 재-partial 금지"


def test_w2_timestop_loss_full_cut_unchanged(tmp_path):
    """손실 중(fav_r<=0) 포지션은 W2 무관하게 기존대로 전량 시간컷(거동 불변)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=120)
    p.max_favorable_r = 0.2  # L1: peak≥0.1 → early_loss_cut 면제(무버가 시간초과 = TIME_STOP 소관)
    monitor = _make_monitor(broker, settings)
    # mark 64500 = -0.5R(손실), SL(64000) 미hit.
    actions = monitor.check_and_act({"BTCUSDT": 64500.0})
    assert "BTCUSDT" not in broker.positions, "손실 러너 → 전량 시간컷(불변)"
    assert any("TIME_STOP 집행" in a for a in actions), f"전량 시간컷 액션 없음: {actions}"


def test_w2_flag_off_profit_full_cut_rollback(tmp_path, monkeypatch):
    """CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED=0 → 이익 러너도 전량 시간컷(구거동 rollback)."""
    monkeypatch.setenv("CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED", "0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=120)
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 65300.0})  # 이익이지만 flag OFF
    assert "BTCUSDT" not in broker.positions, "flag OFF → 이익 러너도 전량 시간컷"
    assert any("TIME_STOP 집행" in a for a in actions)


# ── L1 EARLY_LOSS_CUT (조기 손실컷) ─────────────────────────────────────────────

def test_early_loss_cut_fires_on_stalled_loser(tmp_path):
    """hold≥10분·peak favorable_r<0.1R·현재 loss·TP1 미체결 → 전량 조기 손실컷(BE-R/SL/TIME_STOP 前)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=12)  # ≥10, native 60 미만(TIME_STOP 미due)
    monitor = _make_monitor(broker, settings)
    # mark 64760 = (64760-65000)/1000 = -0.24R(loss). SL(64000) 미hit. peak 미설정 → 현재값(loss)<0.1.
    actions = monitor.check_and_act({"BTCUSDT": 64760.0})
    assert "BTCUSDT" not in broker.positions, "정체 루저 → 조기 손실컷 전량청산"
    assert any("EARLY_LOSS_CUT" in a for a in actions), f"조기컷 액션 없음: {actions}"


def test_early_loss_cut_not_fired_peak_reached(tmp_path):
    """peak favorable_r≥0.1R(진짜 무브 왔던 포지션) → 조기컷 대상 아님(포지션 유지)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=12)
    p.max_favorable_r = 0.5  # 과거 0.5R 도달 → peak≥0.1
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 64760.0})  # 현재 loss 이나 peak 0.5
    assert "BTCUSDT" in broker.positions, "peak 도달 포지션은 조기컷 금지"
    assert not any("EARLY_LOSS_CUT" in a for a in actions)


def test_early_loss_cut_flag_off_rollback(tmp_path, monkeypatch):
    """CRYPTO_EARLY_LOSS_CUT_ENABLED=0 → 조기컷 미발동(포지션 유지 = rollback)."""
    monkeypatch.setenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", "0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=12)
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 64760.0})  # 조기컷 조건 충족이나 flag OFF
    assert "BTCUSDT" in broker.positions, "flag OFF → 조기컷 미발동(포지션 유지)"
    assert not any("EARLY_LOSS_CUT" in a for a in actions)


def test_early_loss_cut_blocked_by_kill_switch(tmp_path, reset_kill_state):
    """ALL_BLOCK 킬스위치 활성 → should_block_exit continue 뒤라 조기컷도 미발동(안전가드 존중)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.10, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    p = broker._positions["BTCUSDT"]
    p.trade_style = TradeStyle.SCALP
    p.opened_at = datetime.now(timezone.utc) - timedelta(minutes=12)
    ks.set_kill(active=True, reason="긴급정지 테스트", mode="all_block")
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 64760.0})  # 조기컷 조건 충족이나 ALL_BLOCK
    assert "BTCUSDT" in broker.positions, "ALL_BLOCK → 조기컷 미발동(SL 미hit 이라 보호SL carveout 도 안 함)"
    assert not any("EARLY_LOSS_CUT" in a for a in actions)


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

def test_promotion_triggers(tmp_path, monkeypatch):
    """legacy profit-only 승격: trend gate explicit OFF 시 trade_style이 'swing'으로 변경."""
    monkeypatch.setenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "0")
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
    pos.max_favorable_r = 1.8  # peak 1.8; mark 66200 → cur R ~1.2 → retrace ~0.6 ∈ [0.2,1.0]

    # 불타기 SSOT(evaluate_addon) 통합: R≥임계 + **살짝꺾였다 반등확인**(candles 해머 + peak retrace)
    # → 추매 + SL raise. 구 %-profit 트리거 폐기 반영(2026-07-08).
    # mark 66200 (slippage 반영 후에도 R>1.0 확보 — 진입가가 slippage 로 65000 위).
    mark = 66200.0
    _C = type("C", (), {})

    def _c(o, h, l, cl):
        x = _C(); x.open = o; x.high = h; x.low = l; x.close = cl; return x
    # 마지막 봉 = 해머(long 반등): 작은 몸통 + 긴 아래꼬리 + 미미한 위꼬리 (shape 기반, 절대값 무관)
    candles = [_c(101, 101.5, 100.5, 101.0), _c(100.8, 101, 100.5, 100.7), _c(100.5, 100.65, 99.0, 100.6)]
    sl_before = pos.stop_loss

    # Grok 모델-독립 검수 S1(2026-07-09) 회귀방지: 추매 후 legs 증가·SL-raise 가 재영속되는지 —
    # save 호출 시점의 pyramid_legs 를 기록해 **증가 후(=1)** 저장이 있었는지 확인(scan IMP-353 대칭).
    _saved_legs = []
    _orig_save = broker._save_positions_to_disk
    broker._save_positions_to_disk = lambda: (
        _saved_legs.append(broker.positions["BTCUSDT"].pyramid_legs) or _orig_save())

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": mark}, candles_by_symbol={"BTCUSDT": candles})

    assert any("추매" in a for a in actions)
    # 추매 후 포지션 수량 증가
    refreshed = broker.positions.get("BTCUSDT")
    assert refreshed is not None
    assert refreshed.quantity > 0.10
    # SL raise(evaluate_addon: 직전 평단으로 상향) — 구 %-profit 트리거엔 없던 안전
    assert refreshed.stop_loss > sl_before
    # ⭐ Grok S1: legs 증가(=1) 후 재영속 발생 확인(누락 시 재시작 후 undercount)
    assert 1 in _saved_legs, f"pyramid_legs 증가 후 재영속 누락 — saved={_saved_legs}"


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


def test_all_block_kills_sl_execution(tmp_path, reset_kill_state, monkeypatch):
    """F3 carve-out OFF → ALL_BLOCK 이 SL 청산까지 차단(기존 trap 동작 = 롤백 검증).

    ⚠️ default(ON)에서는 보호 SL 이 발화한다(생존). 그 동작은
    tests/test_f3_all_block_protective_sl.py::test_all_block_protective_sl_fires 가 핀.
    """
    monkeypatch.setenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", "0")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)
    assert "BTCUSDT" in broker.positions

    ks.set_kill(active=True, reason="긴급정지 테스트", mode="all_block")

    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})  # mark < SL

    # carve-out OFF → ALL_BLOCK 청산 차단(기존 동작)
    assert "BTCUSDT" in broker.positions, "carve-out OFF 면 ALL_BLOCK 에서 청산되면 안 됨"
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


# ── 거래소 native(disaster_stop)·외부 청산 ghost-drop 알림 (QA 2026-06-07) ──────

class _GhostDropBroker:
    """reconcile_runtime 이 ghost-drop 으로 외부 청산을 감지하는 최소 broker 스텁.

    실제 BinanceVirtualBroker 의 reconcile_runtime 은 거래소 positionRisk 에서 사라진
    로컬 포지션을 _positions 에서 del 하고 그 symbol 리스트를 반환한다. 여기서는 첫 호출에
    지정 symbol 을 드롭(거래소 native disaster_stop 발동 시뮬)하고 그 리스트를 반환한다.
    """

    def __init__(self, positions: dict, drop_symbols: list[str]):
        self._positions = dict(positions)
        self._drop = list(drop_symbols)
        self.reconcile_calls = 0

    @property
    def positions(self) -> dict:
        return dict(self._positions)

    def reconcile_runtime(self, snapshot=None, *, allow_fetch=True,
                          max_snapshot_age_sec=60.0) -> list[str]:
        self.reconcile_calls += 1
        dropped = [s for s in self._drop if s in self._positions]
        for s in dropped:
            del self._positions[s]
        self._drop = []  # 1회만 드롭(다음 틱엔 이미 사라짐)
        return dropped


class _RecordingNotifier:
    def __init__(self):
        self.updates = []

    def send_position_update(self, update):
        self.updates.append(update)
        return None


def _ghost_position(symbol: str, side: PositionSide, entry: float, sl: float):
    from trade.execute.base import Position
    return Position(
        symbol=symbol, quantity=0.01, entry_price=entry, leverage=5,
        side=side, stop_loss=sl, take_profit_1=entry * 1.01,
        take_profit_2=entry * 1.02,
        opened_at=datetime.now(timezone.utc) - timedelta(minutes=12),
    )


def test_external_close_ghost_drop_notifies_once(tmp_path):
    """거래소 native(disaster_stop)/외부 청산으로 ghost-drop → 'closed' 알림 1회 발송."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    broker = _GhostDropBroker({"BTCUSDT": pos}, drop_symbols=["BTCUSDT"])
    notifier = _RecordingNotifier()
    monitor = PositionMonitor(broker, settings, RiskEngine(settings), notifier=notifier)

    actions = monitor.check_and_act({"BTCUSDT": 63950.0})  # 마지막 mark = 추정 청산가

    # ghost-drop action 기록 + closed 알림 정확히 1회
    assert any("유령 포지션 제거" in a for a in actions)
    assert len(notifier.updates) == 1
    upd = notifier.updates[0]
    assert upd.update_type == "closed"
    assert upd.symbol == "BTCUSDT"
    assert upd.side == "LONG"
    assert upd.entry_price == 65000.0
    assert upd.current_price == 63950.0       # mark 우선 폴백
    # LONG entry 65000 → exit 63950 = 손실
    assert upd.unrealized_pnl_pct < 0
    assert "거래소 직접청산" in upd.reason_title
    assert upd.pnl_is_estimate is True  # Codex S3: 추정 청산가 기반 → 정직 마커
    # disaster_stop/외부·수동 + basis(mark) 는 details 에 정직 표기
    assert any("disaster_stop" in d for d in upd.reason_details)
    assert any("마지막 mark" in d for d in upd.reason_details)


def test_external_close_uses_sl_when_mark_absent(tmp_path):
    """mark 미제공 시 native STOP(=SL) 로 청산가 폴백."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("ETHUSDT", PositionSide.SHORT, entry=3000.0, sl=3100.0)
    broker = _GhostDropBroker({"ETHUSDT": pos}, drop_symbols=["ETHUSDT"])
    notifier = _RecordingNotifier()
    monitor = PositionMonitor(broker, settings, RiskEngine(settings), notifier=notifier)

    actions = monitor.check_and_act({})  # mark 없음 → SL 폴백

    assert any("유령 포지션 제거" in a for a in actions)
    assert len(notifier.updates) == 1
    upd = notifier.updates[0]
    assert upd.current_price == 3100.0        # SL 폴백
    # SHORT entry 3000 → exit 3100 = 손실
    assert upd.unrealized_pnl_pct < 0
    # mark 없음 → basis 는 'native STOP(SL)' 로 정직 표기(0-D)
    assert any("native STOP(SL)" in d for d in upd.reason_details)


def test_external_close_no_double_notify_when_nothing_dropped(tmp_path):
    """드롭 없음(거래소에 여전히 존재) → 알림 0건 (_close_full 와 비중첩 확인).

    stop_loss=None 으로 두어 per-symbol 자동관리 루프 진입 전 early-continue(unmanaged)
    되게 한다 — 본 테스트의 관심사는 'ghost-drop 0건이면 external-close 알림 0건' 검증.
    """
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    pos.stop_loss = None  # unmanaged → per-symbol 루프 early-continue
    broker = _GhostDropBroker({"BTCUSDT": pos}, drop_symbols=[])
    notifier = _RecordingNotifier()
    monitor = PositionMonitor(broker, settings, RiskEngine(settings), notifier=notifier)

    monitor.check_and_act({"BTCUSDT": 64500.0})

    assert broker.reconcile_calls == 1
    assert len(notifier.updates) == 0


# ── ghost-drop 회계 반영: risk_engine + trade_logger (QA 2026-06-07 Codex S1) ──

class _CountingRiskEngine(RiskEngine):
    """record_trade_result 호출 횟수/값을 기록하는 spy(비중첩·이중카운트 검증용)."""

    def __init__(self, settings):
        super().__init__(settings)
        self.recorded: list[float] = []

    def record_trade_result(self, realized_pnl: float) -> None:
        self.recorded.append(realized_pnl)
        super().record_trade_result(realized_pnl)


class _AccountingGhostBroker(_GhostDropBroker):
    """ghost-drop + userTrades(fetch_user_trades) 지원 broker 스텁."""

    def __init__(self, positions, drop_symbols, user_trades=None,
                 fetch_returns_none: bool = False):
        super().__init__(positions, drop_symbols)
        self._user_trades = user_trades or {}
        self._fetch_returns_none = fetch_returns_none
        self.fetch_calls = 0

    def fetch_user_trades(self, symbol, *, start_ms=None, limit=200):
        self.fetch_calls += 1
        if self._fetch_returns_none:
            return None
        return list(self._user_trades.get(symbol, []))


def _ut(side, qty, price, realized, commission, time_ms):
    return {
        "side": side, "qty": str(qty), "price": str(price),
        "realizedPnl": str(realized), "commission": str(commission), "time": time_ms,
    }


def _make_trade_logger(tmp_path):
    from trade.learn.trade_logger import TradeLogger
    return TradeLogger(log_path=str(tmp_path / "trade_log.json"))


def test_external_close_accounting_uses_usertrades_ssot(tmp_path):
    """ghost-drop → userTrades(SSOT) 로 실현손익을 risk_engine + trade_logger 반영.

    추정치(mark 기준 -10.5)와 다른 realizedPnl(-12.0)을 userTrades 로 주어, 회계가 추정이
    아닌 거래소 SSOT 를 썼음을 증명한다.
    """
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    # userTrades: 잔량 0.01 전부 청산. realizedPnl = -12.0 (mark 기반 추정 -10.5 와 구분).
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0255, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    tl = _make_trade_logger(tmp_path)
    monitor = PositionMonitor(broker, settings, risk, trade_logger=tl)

    monitor.check_and_act({"BTCUSDT": 63950.0})

    # risk_engine: 정확히 1회, userTrades 실현손익(-12.0) 반영 + 연속손실 1.
    assert broker.fetch_calls == 1
    assert risk.recorded == [pytest.approx(-12.0)]
    ctx = risk.get_risk_context_update()
    assert ctx["daily_pnl"] == pytest.approx(-12.0)
    assert ctx["consecutive_losses"] == 1
    # trade_logger: EXTERNAL_CLOSE close 레코드(SELL/LONG) + userTrades 청산가/수수료.
    rows = tl._load()
    closes = [r for r in rows if r.get("exit_reason") == "EXTERNAL_CLOSE"]
    assert len(closes) == 1
    c = closes[0]
    assert c["side"] == "SELL" and c["direction"] == "LONG"
    assert c["price"] == pytest.approx(63900.0)
    assert c["qty"] == pytest.approx(0.01)
    assert c["fee"] == pytest.approx(0.0255)


def test_external_close_skew_grace_excludes_post_detection_fill(tmp_path):
    """C-S1 (Codex 2026-06-07): post-detection 무관 profit 체결이 skew-grace 상한(기본 2s) 밖이라
    제외되어 verified streak reset 우회를 막는다. grace 10s→2s 축소 전: +5s 내 최신 +30 profit
    이 손실 -12 를 최신순 매칭으로 대체 → 가짜 이익 reset. 후: 탐지 직전 실 close(-12)만 매칭."""
    import time
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    now_ms = int(time.time() * 1000)
    trades = {"BTCUSDT": [
        _ut("SELL", 0.01, 63900.0, -12.0, 0.0255, now_ms - 1000),   # 실 close(탐지 직전, 손실)
        _ut("SELL", 0.01, 64500.0, 30.0, 0.0258, now_ms + 5000),    # 무관 profit(탐지 +5s, grace 2s 밖)
    ]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk)

    monitor.check_and_act({"BTCUSDT": 63950.0})

    # grace(2s) 밖 +30 제외 → 탐지 직전 손실(-12)만 반영(streak reset 우회 차단).
    assert risk.recorded == [pytest.approx(-12.0)]
    assert risk.get_risk_context_update()["consecutive_losses"] == 1


def test_external_close_skew_grace_includes_slightly_late_real_close(tmp_path):
    """skew 흡수 유지: 실 close 가 탐지 직후(grace 내)여도 회계된다 + 과거 TP1 false-match 안 함.
    (two-tier strict-first 가 skew 시 과거 TP1 을 잡던 회귀 방지 — 최신순이 실 close 우선)."""
    import time
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    now_ms = int(time.time() * 1000)
    trades = {"BTCUSDT": [
        _ut("SELL", 0.01, 70000.0, 50.0, 0.02, now_ms - 3_600_000),  # 과거 TP1(1시간 전, +50) — 잡으면 안 됨
        _ut("SELL", 0.01, 63900.0, -12.0, 0.0255, now_ms + 800),     # 실 close(skew +0.8s, grace 내)
    ]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk)

    monitor.check_and_act({"BTCUSDT": 63950.0})

    # 최신순 → skew 된 실 close(-12) 매칭(과거 TP1 +50 false-match 아님).
    assert risk.recorded == [pytest.approx(-12.0)]


def test_external_close_accounting_pairs_opener_for_net_r(tmp_path):
    """trade_logger 에 opener 가 있으면 ghost-drop close 가 pair 를 닫는다(net-R 재구성 토대)."""
    settings = _make_settings(tmp_path)
    tl = _make_trade_logger(tmp_path)
    # opener 먼저 기록(동일 venue/mode 로 pair 매칭).
    mode = getattr(settings, "mode", "paper")
    opener_id = tl.log_trade(
        symbol="ETHUSDT", side="SELL", direction="SHORT", qty=0.1, price=3000.0,
        signal="breakdown_signal", mode=mode,
    )
    pos = _ghost_position("ETHUSDT", PositionSide.SHORT, entry=3000.0, sl=3100.0)
    pos.quantity = 0.1
    pos.signal_engine = "breakdown_signal"
    # SHORT 청산 = BUY. exit 3050 → realized = (3000-3050)*0.1 = -5.0.
    trades = {"ETHUSDT": [_ut("BUY", 0.1, 3050.0, -5.0, 0.012, 6000)]}
    broker = _AccountingGhostBroker({"ETHUSDT": pos}, ["ETHUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk, trade_logger=tl)

    monitor.check_and_act({"ETHUSDT": 3050.0})

    rows = tl._load()
    opener = [r for r in rows if r["id"] == opener_id][0]
    assert opener["pair_id"] is not None  # ghost-drop close 가 opener 를 닫음
    assert risk.recorded == [pytest.approx(-5.0)]


def test_external_close_accounting_estimate_fallback_when_no_fetch(tmp_path):
    """브로커가 userTrades 미지원(fetch 없음) → 추정 폴백 + EXTERNAL_CLOSE_ESTIMATE."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    broker = _GhostDropBroker({"BTCUSDT": pos}, ["BTCUSDT"])  # fetch_user_trades 없음
    risk = _CountingRiskEngine(settings)
    tl = _make_trade_logger(tmp_path)
    monitor = PositionMonitor(broker, settings, risk, trade_logger=tl)

    monitor.check_and_act({"BTCUSDT": 63950.0})  # mark 기반 추정 exit

    # 추정 실현손익 = (63950-65000)*0.01 = -10.5.
    assert risk.recorded == [pytest.approx(-10.5)]
    rows = tl._load()
    closes = [r for r in rows if r.get("exit_reason") == "EXTERNAL_CLOSE_ESTIMATE"]
    assert len(closes) == 1
    assert closes[0]["price"] == pytest.approx(63950.0)


def test_external_close_accounting_estimate_fallback_when_fetch_returns_none(tmp_path):
    """fetch_user_trades 가 None(조회 실패) → 추정 폴백."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    broker = _AccountingGhostBroker(
        {"BTCUSDT": pos}, ["BTCUSDT"], fetch_returns_none=True,
    )
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk)

    monitor.check_and_act({"BTCUSDT": 63950.0})

    assert broker.fetch_calls == 1
    assert risk.recorded == [pytest.approx(-10.5)]


def test_external_close_estimate_profit_recorded_as_conservative_loss(tmp_path):
    """Codex S1: stale-favorable mark 의 가짜 이익을 risk 게이트에 이익으로 박지 않는다.

    LONG entry 65000, SL 64000 이 disaster_stop 으로 닫혔는데 mark 가 66000 으로 stale-상승 →
    mark 추정만 보면 +이익. 하지만 risk 반영값은 worst-of(mark/SL/entry) 보수적 ≤0 →
    SL 기반 -10.0 손실로 반영(손실게이트 안전 방향, 가짜 이익 reset 차단). trade_log 에는
    EXTERNAL_CLOSE_ESTIMATE + mark 추정가(66000)로 기록(학습이 식별).
    """
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    broker = _GhostDropBroker({"BTCUSDT": pos}, ["BTCUSDT"])  # userTrades 미지원 → 추정
    risk = _CountingRiskEngine(settings)
    tl = _make_trade_logger(tmp_path)
    monitor = PositionMonitor(broker, settings, risk, trade_logger=tl)

    monitor.check_and_act({"BTCUSDT": 66000.0})  # stale-상승 mark → mark 추정은 이익

    # risk: 가짜 이익이 아니라 worst-of SL 기반 보수적 손실 -10.0.
    assert len(risk.recorded) == 1
    assert risk.recorded[0] == pytest.approx((64000.0 - 65000.0) * 0.01)  # -10.0
    assert risk.recorded[0] <= 0.0
    # trade_log: 추정 마커 + mark 추정가.
    rows = tl._load()
    closes = [r for r in rows if r.get("exit_reason") == "EXTERNAL_CLOSE_ESTIMATE"]
    assert len(closes) == 1
    assert closes[0]["price"] == pytest.approx(66000.0)


def test_external_close_verified_profit_is_recorded_to_risk(tmp_path):
    """검증(userTrades) 경로의 이익은 정직하게 risk 에 반영(클램프 안 함)."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 66000.0, 10.0, 0.0, 5000)]}  # 실현 이익 +10
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk)

    monitor.check_and_act({"BTCUSDT": 66000.0})

    assert risk.recorded == [pytest.approx(10.0)]  # 검증 이익은 반영


def test_external_close_accounting_records_exactly_once_no_double(tmp_path):
    """비중첩: ghost-drop 회계는 정확히 1회 — _close_full 과 중첩 기록 없음.

    reconcile 가 per-symbol 루프보다 먼저 드롭 symbol 을 제거하므로 같은 틱 _close_full 미접촉.
    """
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk)

    monitor.check_and_act({"BTCUSDT": 63950.0})
    # 두 번째 틱: 이미 드롭됨 → 추가 회계 없음.
    monitor.check_and_act({"BTCUSDT": 63950.0})

    assert len(risk.recorded) == 1


def test_external_close_accounting_dedup_same_identity(tmp_path):
    """같은 청산 identity 재처리(재adopt→재드롭 race 모사) → dedup, 이중 기록 안 함."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, [], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk)

    # 동일 position 으로 직접 2회 회계 → 2번째는 dedup-skip.
    monitor._account_external_close("BTCUSDT", pos, {"BTCUSDT": 63950.0})
    monitor._account_external_close("BTCUSDT", pos, {"BTCUSDT": 63950.0})

    assert len(risk.recorded) == 1


def test_external_close_accounting_flag_off_noop(tmp_path, monkeypatch):
    """flag OFF → 회계 미반영(기존 동작 = 알림만). risk/trade_log 무변경."""
    monkeypatch.setenv("CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED", "0")
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    tl = _make_trade_logger(tmp_path)
    notifier = _RecordingNotifier()
    monitor = PositionMonitor(broker, settings, risk, notifier=notifier, trade_logger=tl)

    monitor.check_and_act({"BTCUSDT": 63950.0})

    assert risk.recorded == []           # 회계 미반영
    assert broker.fetch_calls == 0       # userTrades 조회조차 안 함
    assert tl._load() == []              # trade_log 무변경
    assert len(notifier.updates) == 1    # 알림은 기존대로 1회(미변경)


# ── per-position 예외 격리 (2026-06-07 except-masking sweep, Codex S2 회귀) ──────

class _RaisingClock:
    """opened_at.timestamp() 에서 터지는 코드버그/계약 드리프트(AttributeError 등) 모사 sentinel."""

    def timestamp(self):  # 의도적 예외 — 관리 루프 glue 가 한 포지션에서 터지는 상황.
        raise RuntimeError("injected position-management bug")


def test_per_position_isolation_protects_other_exits(tmp_path, caplog):
    """한 포지션 관리 중 예외가 나도 같은 틱의 다른 포지션 SL 집행은 보호된다.

    배경: check_and_act() for-loop body 를 per-iteration try/except 로 감쌌다(except-
    masking sweep S1). bad 포지션(ETHUSDT)의 unguarded glue(opened_at.timestamp())가
    터져도 good 포지션(BTCUSDT)의 SL 집행이 막히지 않아야 한다(exits partial fail-open 방지).
    bad 포지션은 '그 틱만' skip 될 뿐 청산/가둠 되지 않고 다음 틱 재시도 가능해야 한다.
    """
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)

    # bad 포지션을 '먼저' 넣어, 앞선 포지션 실패가 뒤 포지션 집행을 막지 않음을 검증.
    _open_long(broker, "ETHUSDT", qty=0.1, price=3000.0,
               stop_loss=2900.0, take_profit=3100.0)
    broker.positions["ETHUSDT"].opened_at = _RaisingClock()  # 관리 중 예외 주입

    # good 포지션: mark < SL → 정상 SL 집행 대상.
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0,
               stop_loss=64000.0, take_profit=66000.0)

    monitor = _make_monitor(broker, settings)
    with caplog.at_level("CRITICAL"):
        # ETH mark > SL(미히트)이라, ETH 가 닫힌다면 그건 SL 이 아닌 버그 — 격리 검증에 무관.
        actions = monitor.check_and_act({"ETHUSDT": 2950.0, "BTCUSDT": 63900.0})

    # (a) 격리가 다른 포지션 exit 를 보호: good 포지션 SL 집행됨.
    assert "BTCUSDT" not in broker.positions
    assert any("SL 집행" in a and "BTCUSDT" in a for a in actions)

    # (b) exit-trap 없음: bad 포지션은 가두지 않고 그 틱만 skip → 여전히 열려 다음 틱 재시도 가능.
    assert "ETHUSDT" in broker.positions

    # 코드버그 표면화: ETHUSDT 에 대해 CRITICAL 로그가 기록(exc_info 경로).
    assert any(
        r.levelname == "CRITICAL"
        and "position management failed" in r.getMessage()
        and "ETHUSDT" in r.getMessage()
        for r in caplog.records
    )


# ── ⑤-S4 thesis 무효화 실청산 (2026-06-23, 검증설계=live·observe 토글 제거) ──────────────

def test_s4_thesis_exit_closes_on_confirmed_invalidation(tmp_path):
    """⑤-S4: 종가확인(closed_close) structural_invalidation 이탈 → reduce_only 전량청산(항상 live)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=60000.0, take_profit=70000.0)
    pos = broker.positions["BTCUSDT"]
    pos.scenario_type = "breakout_retest_long"
    pos.structural_invalidation = 64000.0
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act(
        {"BTCUSDT": 63900.0}, closed_close_by_symbol={"BTCUSDT": 63900.0})  # 종가확인 breach
    assert "BTCUSDT" not in broker.positions                 # 청산됨
    assert any("thesis 무효화" in a for a in actions)


def test_s4_requires_closed_close_no_wick_cut(tmp_path):
    """⑤-S4: 종가확인(closed_close) 없으면 mark(wick) 기준 청산 안 함(조기컷 방지, Codex S1)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=60000.0, take_profit=70000.0)
    pos = broker.positions["BTCUSDT"]
    pos.scenario_type = "breakout_retest_long"
    pos.structural_invalidation = 64000.0
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})    # closed_close 미제공 → mark 폴백 차단
    assert "BTCUSDT" in broker.positions                     # wick 보호: 유지
    assert not any("thesis 무효화" in a for a in actions)


def test_s4_holds_when_thesis_intact(tmp_path):
    """⑤-S4: thesis 유효(invalidation 미이탈)면 청산 안 함."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=60000.0, take_profit=70000.0)
    pos = broker.positions["BTCUSDT"]
    pos.scenario_type = "breakout_retest_long"
    pos.structural_invalidation = 64000.0
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act(
        {"BTCUSDT": 64500.0}, closed_close_by_symbol={"BTCUSDT": 64500.0})  # price > inv → 유효
    assert "BTCUSDT" in broker.positions
    assert not any("thesis 무효화" in a for a in actions)


def test_s4_no_inputs_is_noop(tmp_path):
    """⑤-S4: scenario_type/structural_invalidation 미설정 → 무효화 입력 없음 → 청산 안 함(기존 거동 무영향)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=60000.0, take_profit=70000.0)
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 64500.0})
    assert "BTCUSDT" in broker.positions
    assert not any("thesis 무효화" in a for a in actions)


# ── ⑤-S5 구조 SL backstop (2026-06-23, GPT 검수 + 검증설계=live·observe 토글 제거) ──────────

def test_s5_structural_sl_long_tighten_allowed(tmp_path, monkeypatch):
    """LONG inval=100 atr=4 buf=0.5 → target=98. 기존 SL 95 → 98 tighten 허용(no-retreat·항상 live)."""
    monkeypatch.setenv("CRYPTO_STRUCTURAL_SL_BUFFER_ATR", "0.5")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=105.0, stop_loss=95.0, take_profit=130.0)
    broker.positions["BTCUSDT"].structural_invalidation = 100.0
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 102.0}, atr_by_symbol={"BTCUSDT": 4.0})  # mark>target=98 → no SL hit
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(98.0)         # 95→98 tighten


def test_s5_structural_sl_long_rejects_loosening(tmp_path, monkeypatch):
    """LONG target=98 인데 기존 SL 99(더 타이트) → 98 거부(no-retreat=느슨화 차단)."""
    monkeypatch.setenv("CRYPTO_STRUCTURAL_SL_BUFFER_ATR", "0.5")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=105.0, stop_loss=99.0, take_profit=130.0)
    broker.positions["BTCUSDT"].structural_invalidation = 100.0
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 102.0}, atr_by_symbol={"BTCUSDT": 4.0})
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(99.0)         # 유지(거부)


def test_s5_structural_sl_short_tighten_allowed(tmp_path, monkeypatch):
    """SHORT inval=100 atr=4 buf=0.5 → target=102. 기존 SL 105 → 102 tighten 허용."""
    monkeypatch.setenv("CRYPTO_STRUCTURAL_SL_BUFFER_ATR", "0.5")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_short(broker, "BTCUSDT", qty=0.01, price=95.0, stop_loss=105.0, take_profit=70.0)
    broker.positions["BTCUSDT"].structural_invalidation = 100.0
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 98.0}, atr_by_symbol={"BTCUSDT": 4.0})    # mark<target=102 → no SL hit
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(102.0)        # 105→102 tighten


def test_s5_structural_sl_short_rejects_loosening(tmp_path, monkeypatch):
    """SHORT target=102 인데 기존 SL 101(더 타이트) → 102 거부."""
    monkeypatch.setenv("CRYPTO_STRUCTURAL_SL_BUFFER_ATR", "0.5")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_short(broker, "BTCUSDT", qty=0.01, price=95.0, stop_loss=101.0, take_profit=70.0)
    broker.positions["BTCUSDT"].structural_invalidation = 100.0
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 98.0}, atr_by_symbol={"BTCUSDT": 4.0})
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(101.0)        # 유지(거부)


def test_s5_noop_without_inval_or_atr(tmp_path):
    """⑤-S5: structural_invalidation 또는 atr 미제공 → SL 좌표 무변경(기존 거동 무영향)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=105.0, stop_loss=95.0, take_profit=130.0)
    broker.positions["BTCUSDT"].structural_invalidation = 100.0
    monitor = _make_monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 102.0})   # atr_by_symbol 미제공 → S5 skip
    assert broker.positions["BTCUSDT"].stop_loss == pytest.approx(95.0)         # 무변경


def test_s5_skipped_when_s4_closes(tmp_path):
    """S4/S5 경합: S4 close tick 엔 continue → S5 set 미실행(포지션 청산됨)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=105.0, stop_loss=90.0, take_profit=130.0)
    pos = broker.positions["BTCUSDT"]
    pos.scenario_type = "breakout_retest_long"
    pos.structural_invalidation = 100.0
    monitor = _make_monitor(broker, settings)
    actions = monitor.check_and_act(
        {"BTCUSDT": 99.0}, atr_by_symbol={"BTCUSDT": 4.0},
        closed_close_by_symbol={"BTCUSDT": 99.0})   # S4 종가확인 breach → close → continue
    assert "BTCUSDT" not in broker.positions                  # S4 가 청산
    assert any("thesis 무효화" in a for a in actions)
    assert not any("구조 SL backstop" in a for a in actions)  # S5 미실행


# ── W5-S6b #4 (slless-position-skips-maxloss): SL-less %-기반 보수 백스톱 ──────

def test_slless_long_crash_forces_pct_backstop_close(tmp_path):
    """SL-less LONG 대폭락 → %-백스톱 강제 청산 (구: no-SL continue 가 전 백스톱 스킵 = 방치).

    임계 유도 = MAX_LOSS_R cap(2.5) × CRYPTO_ADOPT_MAX_SL_PCT(0.05) = 12.5% 역행.
    65000 → 55000 = -15.4% > 12.5% → 강제 청산."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=None)
    monitor = _make_monitor(broker, settings)

    monitor.check_and_act({"BTCUSDT": 55000.0})

    assert "BTCUSDT" not in broker.positions


def test_slless_short_crash_forces_pct_backstop_close(tmp_path):
    """SL-less SHORT 대폭등(역행) → 동일 %-백스톱 (side 부호 대칭)."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_short(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=None)
    monitor = _make_monitor(broker, settings)

    monitor.check_and_act({"BTCUSDT": 75000.0})  # +15.4% 역행 > 12.5%

    assert "BTCUSDT" not in broker.positions


def test_slless_below_pct_backstop_keeps_position(tmp_path):
    """임계 미만 역행(-7.7% < 12.5%)은 기존 거동(no-SL 방치 경고 + 유지) — test_sl_none_skipped 와 정합."""
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=None)
    monitor = _make_monitor(broker, settings)

    monitor.check_and_act({"BTCUSDT": 60000.0})

    assert "BTCUSDT" in broker.positions


def test_slless_backstop_off_when_cap_disabled(tmp_path, monkeypatch):
    """CRYPTO_MAX_LOSS_R_CAP=""(명시 OFF) → %-백스톱도 함께 OFF(기존 rollback 계약 상속)."""
    monkeypatch.setenv("CRYPTO_MAX_LOSS_R_CAP", "")
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=None)
    monitor = _make_monitor(broker, settings)

    monitor.check_and_act({"BTCUSDT": 55000.0})

    assert "BTCUSDT" in broker.positions


# ── W5-S6b #2 (ghost-close-accounting-crash-window): pending 영속 + 재기동 재회계 ──

def test_ghost_accounting_crash_then_restart_accounts_exactly_once(tmp_path):
    """수집 후 회계 중 크래시 시뮬 → 재기동 상당(새 monitor) 첫 check_and_act 가 pending 을
    소비해 record_trade_result 정확히 1회 + EXTERNAL_CLOSE 학습 기록 복원."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0255, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    tl = _make_trade_logger(tmp_path)
    monitor = PositionMonitor(broker, settings, risk, trade_logger=tl)

    # 회계 함수가 죽는 크래시 시뮬(수집→pending 영속은 완료된 뒤).
    def _crash(*a, **kw):
        raise RuntimeError("simulated crash during accounting")
    monitor._account_external_close = _crash

    with pytest.raises(RuntimeError):
        monitor.check_and_act({"BTCUSDT": 63950.0})
    assert risk.recorded == []  # 크래시 — 구 코드였다면 이 회계는 영구 유실

    # 재기동 상당: 새 프로세스 = 새 monitor(인메모리 dedup/플래그 초기화).
    broker2 = _AccountingGhostBroker({}, [], user_trades=trades)
    monitor2 = PositionMonitor(broker2, settings, risk, trade_logger=tl)
    monitor2.check_and_act({"BTCUSDT": 63950.0})

    assert risk.recorded == [pytest.approx(-12.0)]  # 정확히 1회 복원
    rows = tl._load()
    closes = [r for r in rows if r.get("exit_reason") == "EXTERNAL_CLOSE"]
    assert len(closes) == 1

    # 3차 기동: 해소 마킹됨 → 재회계 없음(이중 카운팅 금지).
    broker3 = _AccountingGhostBroker({}, [], user_trades=trades)
    monitor3 = PositionMonitor(broker3, settings, risk, trade_logger=tl)
    monitor3.check_and_act({"BTCUSDT": 63950.0})
    assert risk.recorded == [pytest.approx(-12.0)]  # 불변(1회 그대로)


def test_ghost_accounting_committed_but_unresolved_not_double_counted(tmp_path):
    """2-lens S2 봉합 pin(crash-after-accounting): 회계 side-effect(record+log+accounted 마커)
    커밋 후 resolved 마킹 **전** 크래시 → 재기동 replay 가 record_trade_result 를 재호출하지
    않는다(디스크 accounted 키 시딩 dedup). 구 코드는 in-memory seen 만이라 verified WIN 에서
    daily_pnl 이중 가산(일손실 게이트 완화 방향)이 가능했다."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0255, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    tl = _make_trade_logger(tmp_path)
    monitor = PositionMonitor(broker, settings, risk, trade_logger=tl)

    # resolved 마킹만 실패하는 크래시 시뮬 — 회계(record+log+accounted 마커)는 전부 커밋됨.
    def _resolved_crash(pending_id):
        raise RuntimeError("simulated crash before resolved marker")
    monitor._mark_ghost_pending_resolved = _resolved_crash

    with pytest.raises(RuntimeError):                    # 프로세스 사망 상당
        monitor.check_and_act({"BTCUSDT": 63950.0})
    assert risk.recorded == [pytest.approx(-12.0)]      # 1회 커밋됨

    # 재기동 상당 — pending 은 미해소로 남았지만 accounted 키 시딩이 재회계를 dedup skip.
    broker2 = _AccountingGhostBroker({}, [], user_trades=trades)
    monitor2 = PositionMonitor(broker2, settings, risk, trade_logger=tl)
    monitor2.check_and_act({"BTCUSDT": 63950.0})
    assert risk.recorded == [pytest.approx(-12.0)], "committed-but-unresolved 가 이중 카운팅됨"
    rows = tl._load()
    closes = [r for r in rows if r.get("exit_reason") == "EXTERNAL_CLOSE"]
    assert len(closes) == 1                              # 학습 기록도 1회


def test_ghost_accounting_completed_pending_not_replayed_after_restart(tmp_path):
    """정상 완주(회계 성공 → resolved 마킹) 후 재기동 → replay 0건(이중 카운팅 금지)."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0255, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    risk = _CountingRiskEngine(settings)
    monitor = PositionMonitor(broker, settings, risk)
    monitor.check_and_act({"BTCUSDT": 63950.0})
    assert risk.recorded == [pytest.approx(-12.0)]

    broker2 = _AccountingGhostBroker({}, [], user_trades=trades)
    monitor2 = PositionMonitor(broker2, settings, risk)
    monitor2.check_and_act({"BTCUSDT": 63950.0})
    assert risk.recorded == [pytest.approx(-12.0)]  # 재기동 후 재회계 없음


# ── W5 마감 deep-review #6/#7/#8: LOSS record-fail at-least-once + ALL_BLOCK 하 백스톱 발화 ──

class _RaisingRiskEngine(RiskEngine):
    """record_trade_result 가 항상 raise(risk_state.json 쓰기 실패 시뮬)."""

    def __init__(self, settings):
        super().__init__(settings)
        self.attempts = 0

    def record_trade_result(self, realized_pnl: float) -> None:
        self.attempts += 1
        raise RuntimeError("simulated risk_state write failure")


def test_ghost_loss_record_failure_bails_and_replay_reaccounts_once(tmp_path):
    """#6: LOSS record_trade_result 실패 → _account_external_close 가 False 반환(accounted/resolved
    미기록·trade_logger 미기록 bail) → 재기동 replay 가 정확히 1회 재회계(at-least-once 보존).
    구 코드는 마커+True 로 손실 영구 미카운팅(비보수 방향)."""
    settings = _make_settings(tmp_path)
    pos = _ghost_position("BTCUSDT", PositionSide.LONG, entry=65000.0, sl=64000.0)
    trades = {"BTCUSDT": [_ut("SELL", 0.01, 63900.0, -12.0, 0.0255, 5000)]}
    broker = _AccountingGhostBroker({"BTCUSDT": pos}, ["BTCUSDT"], user_trades=trades)
    raising = _RaisingRiskEngine(settings)
    tl = _make_trade_logger(tmp_path)
    monitor = PositionMonitor(broker, settings, raising, trade_logger=tl)

    monitor.check_and_act({"BTCUSDT": 63950.0})
    assert raising.attempts == 1                                   # record 시도됨(실패)
    # bail: _log_exit 前 반환 → EXTERNAL_CLOSE 학습 close 미기록(이중 방지)
    assert not [r for r in tl._load() if r.get("exit_reason") == "EXTERNAL_CLOSE"]

    # 재기동: 정상 risk engine → replay 가 pending 소비해 정확히 1회 재회계
    broker2 = _AccountingGhostBroker({}, [], user_trades=trades)
    risk2 = _CountingRiskEngine(settings)
    monitor2 = PositionMonitor(broker2, settings, risk2, trade_logger=tl)
    monitor2.check_and_act({"BTCUSDT": 63950.0})
    assert risk2.recorded == [pytest.approx(-12.0)]                # at-least-once 보존(유실 0)
    closes = [r for r in tl._load() if r.get("exit_reason") == "EXTERNAL_CLOSE"]
    assert len(closes) == 1                                        # 이중 미기록


def test_slless_pct_backstop_fires_under_all_block(tmp_path, monkeypatch):
    """#7: SL-less %-백스톱이 ALL_BLOCK(should_block_exit True) 하에서도 발화 — 백스톱을
    should_block_exit *위*에 둔 이유(SL 없는 포지션이 킬 중 무방어 방치되지 않게)를 pin.
    SL 이 None 이라 protective-SL carve-out 은 발화 불가 = 청산은 오직 %-백스톱뿐(격리)."""
    monkeypatch.setattr("trade.manage.position_monitor.should_block_exit", lambda: True)
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=None)
    monitor = _make_monitor(broker, settings)

    monitor.check_and_act({"BTCUSDT": 55000.0})   # -15.4% > 12.5% 임계

    assert "BTCUSDT" not in broker.positions       # ALL_BLOCK 에도 %-백스톱이 청산


def test_max_loss_r_backstop_fires_with_sl_under_all_block(tmp_path, monkeypatch):
    """#8: R-기반 MAX_LOSS_R 백스톱(SL 존재·fav_r≤-cap)이 ALL_BLOCK 하에서도 발화하고
    exit_reason=max_loss_r_backstop 로 청산(플레인 SL 아님 — R-백스톱 경로 실행 증명)."""
    monkeypatch.setattr("trade.manage.position_monitor.should_block_exit", lambda: True)
    settings = _make_settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", qty=0.01, price=65000.0, stop_loss=64000.0)
    broker.positions["BTCUSDT"].initial_stop_loss = 64000.0   # 1R=1000 명시
    tl = _make_trade_logger(tmp_path)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings), trade_logger=tl)

    monitor.check_and_act({"BTCUSDT": 62000.0})   # fav_r=(62000-65000)/1000=-3.0 ≤ -2.5 cap

    assert "BTCUSDT" not in broker.positions
    closes = [r for r in tl._load() if r.get("exit_reason") == "max_loss_r_backstop"]
    assert len(closes) == 1, f"R-백스톱 exit_reason 미기록: {[r.get('exit_reason') for r in tl._load()]}"
