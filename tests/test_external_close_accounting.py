"""ghost-drop(외부/native 청산) 회계 순수 헬퍼 테스트 — external_close_accounting.

검증 축:
- userTrades 로 실현손익/수수료/VWAP 산출(gross realizedPnl = _close_full 규약 일치).
- 부분익절(TP1) 후 잔량만 외부청산 → 최근순 매칭으로 TP1 미접촉(이중카운트 회피).
- 경계 체결 pro-rate(수량 선형 안분).
- 커버 부족/청산-측 체결 없음 → None(호출자 추정 폴백).
- estimate_external_exit_price 폴백 순서/라벨(0-D 정직 표기).
"""
from __future__ import annotations

import os

import pytest

from engine.execute.execution.base import Position, PositionSide
from engine.execute.execution.external_close_accounting import (
    compute_external_close_pnl,
    conservative_risk_pnl,
    estimate_external_exit_price,
    is_ghost_drop_accounting_enabled,
)


def _t(side, qty, price, realized, commission, time_ms):
    return {
        "side": side, "qty": str(qty), "price": str(price),
        "realizedPnl": str(realized), "commission": str(commission), "time": time_ms,
    }


# ── compute_external_close_pnl ────────────────────────────────────────────────

def test_full_close_long_single_fill():
    r = compute_external_close_pnl(
        [_t("SELL", 1.0, 100.0, -50.0, 0.04, 2000)], is_long=True, target_qty=1.0,
    )
    assert r is not None
    assert r.realized_pnl == pytest.approx(-50.0)
    assert r.commission == pytest.approx(0.04)
    assert r.exit_price == pytest.approx(100.0)
    assert r.matched_qty == pytest.approx(1.0)
    assert r.trade_count == 1


def test_partial_tp1_then_external_no_double_count():
    """TP1(과거, +20) 후 잔량 0.6 외부청산(-30) → 잔량만 회계(TP1 미접촉)."""
    trades = [
        _t("SELL", 0.4, 110.0, 20.0, 0.02, 1000),   # TP1 (older — _close_partial 이 이미 record)
        _t("SELL", 0.6, 95.0, -30.0, 0.03, 2000),    # external close (newer)
    ]
    r = compute_external_close_pnl(trades, is_long=True, target_qty=0.6)
    assert r is not None
    assert r.realized_pnl == pytest.approx(-30.0)   # NOT -10 (would be if TP1 included)
    assert r.exit_price == pytest.approx(95.0)
    assert r.matched_qty == pytest.approx(0.6)
    assert r.trade_count == 1


def test_multi_fill_exact_coverage():
    """여러 청산 체결이 target 을 정확히 커버(슬라이스 없음) → 합산 + VWAP."""
    trades = [
        _t("SELL", 0.5, 100.0, -20.0, 0.04, 3000),   # newest
        _t("SELL", 1.0, 90.0, -30.0, 0.06, 2000),     # older, 합쳐 1.5 == target
    ]
    r = compute_external_close_pnl(trades, is_long=True, target_qty=1.5)
    assert r is not None
    assert r.realized_pnl == pytest.approx(-50.0)     # -20 + -30
    assert r.commission == pytest.approx(0.10)         # 0.04 + 0.06
    assert r.exit_price == pytest.approx((100.0 * 0.5 + 90.0 * 1.0) / 1.5)
    assert r.matched_qty == pytest.approx(1.5)
    assert r.trade_count == 2


def test_overshoot_volume_returns_none():
    """Codex 퀀트 S1: 청산-측 volume 이 잔량 초과(flip/open 혼입 의심) → slice 안 함 → None.

    단일 체결이 target 을 초과(flip 으로 close+open 혼합 가능)하면 realizedPnl 안분이 부정확 →
    보수적으로 None 반환(호출자 추정 폴백). target=1.0 인데 최신 체결이 2.0(LONG 1 보유 중
    SELL 2 = flip).
    """
    trades = [_t("SELL", 2.0, 100.0, -100.0, 0.10, 3000)]
    assert compute_external_close_pnl(trades, is_long=True, target_qty=1.0) is None


def test_end_ms_lookahead_bound_filters_later_trades():
    """Codex S1: end_ms 이후(탐지 후) 체결은 매칭에서 제외 → 무관 체결 오염 차단."""
    trades = [
        _t("SELL", 1.0, 95.0, -50.0, 0.04, 2000),     # 실제 청산(탐지 이전)
        _t("SELL", 1.0, 99.0, 30.0, 0.04, 9000),       # 탐지 이후(end_ms=5000 초과) → 제외
    ]
    r = compute_external_close_pnl(trades, is_long=True, target_qty=1.0, end_ms=5000)
    assert r is not None
    assert r.realized_pnl == pytest.approx(-50.0)      # 탐지 후 +30 체결 미반영
    assert r.exit_price == pytest.approx(95.0)
    # end_ms 없으면 최신순으로 +30 체결이 먼저 매칭됨(대조).
    r2 = compute_external_close_pnl(trades, is_long=True, target_qty=1.0)
    assert r2.realized_pnl == pytest.approx(30.0)


def test_short_close_uses_buy_side_and_ignores_open_noise():
    trades = [
        _t("SELL", 1.0, 200.0, 0.0, 0.0, 1000),       # short open (반대측 — 무시)
        _t("BUY", 1.0, 190.0, 10.0, 0.04, 2000),       # short close
    ]
    r = compute_external_close_pnl(trades, is_long=False, target_qty=1.0)
    assert r is not None
    assert r.realized_pnl == pytest.approx(10.0)
    assert r.exit_price == pytest.approx(190.0)


def test_insufficient_coverage_returns_none():
    r = compute_external_close_pnl(
        [_t("SELL", 0.3, 100.0, -10.0, 0.01, 2000)], is_long=True, target_qty=1.0,
    )
    assert r is None


def test_no_closing_side_trades_returns_none():
    r = compute_external_close_pnl(
        [_t("BUY", 1.0, 100.0, 0.0, 0.0, 1000)], is_long=True, target_qty=1.0,
    )
    assert r is None


def test_newer_zero_realized_open_does_not_displace_loss_close():
    """Codex S1: 손실 close 후 더 최신 반대방향 신규 open(같은 exchange side, realizedPnl=0)이
    매칭을 가로채 손실을 누락시키면 안 된다. zero-realized 행 배제로 실제 손실 close 매칭."""
    trades = [
        _t("SELL", 1.0, 95.0, -50.0, 0.04, 2000),    # LONG disaster_stop 손실 청산
        _t("SELL", 1.0, 96.0, 0.0, 0.04, 3000),       # 더 최신 SHORT 신규 진입(open, realized=0)
    ]
    r = compute_external_close_pnl(trades, is_long=True, target_qty=1.0)
    assert r is not None
    assert r.realized_pnl == pytest.approx(-50.0)      # NOT 0 (open 에 안 밀림)
    assert r.exit_price == pytest.approx(95.0)


def test_terminal_trade_id_is_max_matched_id():
    trades = [
        {**_t("SELL", 0.5, 100.0, -10.0, 0.0, 2000), "id": 111},
        {**_t("SELL", 0.5, 98.0, -12.0, 0.0, 3000), "id": 222},
    ]
    r = compute_external_close_pnl(trades, is_long=True, target_qty=1.0)
    assert r is not None
    assert r.terminal_trade_id == 222


def test_nonpositive_target_returns_none():
    assert compute_external_close_pnl(
        [_t("SELL", 1.0, 100.0, -5.0, 0.0, 1)], is_long=True, target_qty=0.0,
    ) is None


def test_malformed_rows_are_skipped():
    trades = [
        {"side": "SELL", "qty": "oops", "price": "100", "realizedPnl": "-5", "time": 1000},
        _t("SELL", 1.0, 100.0, -50.0, 0.04, 2000),
    ]
    r = compute_external_close_pnl(trades, is_long=True, target_qty=1.0)
    assert r is not None
    assert r.realized_pnl == pytest.approx(-50.0)


# ── estimate_external_exit_price (0-D 정직 표기) ──────────────────────────────

def _pos(symbol="BTCUSDT", side=PositionSide.LONG, entry=100.0, sl=95.0):
    return Position(symbol=symbol, quantity=1.0, entry_price=entry, leverage=5,
                    side=side, stop_loss=sl)


def test_estimate_prefers_mark():
    px, basis = estimate_external_exit_price("BTCUSDT", _pos(), {"BTCUSDT": 99.0})
    assert px == pytest.approx(99.0)
    assert basis == "마지막 mark"


def test_estimate_falls_back_to_sl_then_entry():
    px, basis = estimate_external_exit_price("BTCUSDT", _pos(sl=95.0), {})
    assert px == pytest.approx(95.0)
    assert basis == "native STOP(SL)"
    px2, basis2 = estimate_external_exit_price(
        "BTCUSDT", _pos(entry=100.0, sl=None), {},
    )
    assert px2 == pytest.approx(100.0)
    assert basis2 == "진입가(가격 미상)"


# ── conservative_risk_pnl (Codex S1: 추정 risk값 worst-of ≤0) ─────────────────

def test_conservative_risk_long_uses_worst_of_and_is_nonpositive():
    """LONG: stale-favorable mark(이익)여도 SL/entry worst 로 손실 포착, 항상 ≤0."""
    # mark 66000(이익측) 이지만 SL 64000 이 더 worst → 손실 -10/unit*qty.
    r = conservative_risk_pnl(is_long=True, entry=65000.0, stop_loss=64000.0,
                              mark=66000.0, qty=0.01)
    assert r == pytest.approx((64000.0 - 65000.0) * 0.01)  # -10.0
    assert r <= 0.0


def test_conservative_risk_short_uses_worst_of_and_is_nonpositive():
    """SHORT: worst = max(mark/SL/entry) → 항상 ≤0."""
    r = conservative_risk_pnl(is_long=False, entry=3000.0, stop_loss=3100.0,
                              mark=2950.0, qty=0.1)
    assert r == pytest.approx((3000.0 - 3100.0) * 0.1)     # -10.0
    assert r <= 0.0


def test_conservative_risk_handles_missing_mark_and_sl():
    # mark/SL 모두 없으면 entry 만 후보 → 0 (게이트 무영향).
    assert conservative_risk_pnl(is_long=True, entry=100.0, stop_loss=None,
                                 mark=None, qty=1.0) == pytest.approx(0.0)
    # mark 만 favorable, SL 없음 → entry worst → 0 (이익 반영 안 함).
    assert conservative_risk_pnl(is_long=True, entry=100.0, stop_loss=None,
                                 mark=110.0, qty=1.0) == pytest.approx(0.0)


# ── flag ──────────────────────────────────────────────────────────────────────

def test_flag_default_on_and_rollback(monkeypatch):
    monkeypatch.delenv("CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED", raising=False)
    assert is_ghost_drop_accounting_enabled() is True
    for off in ("0", "false", "no", "off"):
        monkeypatch.setenv("CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED", off)
        assert is_ghost_drop_accounting_enabled() is False
    monkeypatch.setenv("CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED", "1")
    assert is_ghost_drop_accounting_enabled() is True
