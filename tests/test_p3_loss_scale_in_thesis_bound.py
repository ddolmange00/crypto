"""P3 (2026-06-29) — 테제-바운드 손실측 scale-in 불변식 회귀 lock.

설계 SSOT = flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md §b + GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md §6.5.

P3 핵심 = 손실 영역(역행) 물타기를 마틴게일이 아닌 *규율 scale-in* 으로 박제. 본 테스트는 그 불변식을
회귀로 잠근다(이미 구현된 P2 토대 + S1 eager-cancel 의 *행동 계약*):

  ① 반응적 물타기 금지(anti-martingale): pyramiding 엔진은 *손실 중(R<0)* 추가를 절대 안 한다.
     손실측 추가는 오직 *사전계획 resting ladder leg2*(P2) 로만 — geometry(enter1>enter2>SL)·Σrisk
     캡·blended-RR 게이트가 진입 *전* 예산화. (averaging-down ≠ scaling-in, deep-spec §b 리서치 #1)
  ② 테제 무효화 → 추가 영구중단(§6.5 결정트리 ① / 불변식#3): parent 가 full-close(thesis 무효화·
     time-stop·disaster·reverse) 되면 resting leg2 는 죽은 테제 고아 fill 이 되므로 체결거부+취소.
     paper = simulate_resting_fills orphan-guard 가 same-tick 차단(+store 정리). binance_virtual =
     evaluate_cancel parent_flat(test_pending_maker_cancel) + loops.py S1 eager-cancel.

> 동일-tick 안전(simulate-after-check_and_act)·총qty 캡·style add 캡·SL raise·orphan(no-parent/반대방향)
> 은 test_imp088_pyramiding / test_paper_resting_limit / test_pending_maker_cancel 이 이미 lock. 본 파일은
> *P3 의도(손실측 마틴게일 차단)* 를 명시적으로 잠그는 추가 레이어.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execute.execution.base import (
    OrderRequest, OrderSide, OrderType, Position, PositionSide,
)
from engine.execute.execution.persona_classifier import PERSONA_SWING_TREND
from engine.execute.execution.pyramiding_engine import evaluate_addon
from engine.execute.execution.paper_broker import PaperBroker
from config.settings import Settings


def _pos(*, side=PositionSide.LONG, entry=100.0, isl=98.0,
         persona=PERSONA_SWING_TREND, pyramid_legs=0):
    p = Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=entry, leverage=5,
        side=side, stop_loss=isl, signal_engine=persona,
        opened_at=datetime.now(timezone.utc),
    )
    p.initial_quantity = 1.0
    p.initial_stop_loss = isl
    p.pyramid_legs = pyramid_legs
    return p


# ── ① 반응적 물타기 금지 (anti-martingale): 손실 중 추가 절대 X ──────────────
def test_no_reactive_addon_in_drawdown_long(monkeypatch):
    """LONG 이 손실(mark<entry, R<0) 일 때 pyramiding 추가 차단 — 반응적 물타기=마틴게일 금지."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(side=PositionSide.LONG, entry=100.0, isl=98.0)  # 1R=102
    out = evaluate_addon(pos, mark=98.5, signal_side="long")   # R≈-0.75 (손실)
    assert out.should_add is False
    assert "r=" in out.reason  # R 트리거 미달로 차단(불타기는 이익 중에만)


def test_no_reactive_addon_in_drawdown_short(monkeypatch):
    """SHORT 이 손실(mark>entry, R<0) 일 때 추가 차단."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(side=PositionSide.SHORT, entry=100.0, isl=102.0)  # 1R=98
    out = evaluate_addon(pos, mark=101.5, signal_side="short")   # R≈-0.75 (손실)
    assert out.should_add is False
    assert "r=" in out.reason


def test_no_reactive_addon_at_breakeven(monkeypatch):
    """본전(R=0)에서도 추가 X — 손실측 scale-in 은 사전계획 ladder leg2 로만, 반응적 add 아님."""
    monkeypatch.setenv("CRYPTO_ADDON_ENABLED", "1")
    pos = _pos(side=PositionSide.LONG, entry=100.0, isl=98.0)
    out = evaluate_addon(pos, mark=100.0, signal_side="long")  # R=0
    assert out.should_add is False


# ── ② 테제 무효화/full-close → resting leg2 고아 체결거부+취소 (paper same-tick) ──
def _resting_broker(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    return PaperBroker(Settings(paper_order_log=tmp_path / "orders.jsonl").validate())


def test_thesis_cut_parent_flat_rejects_and_cancels_leg2(tmp_path, monkeypatch):
    """parent 가 존재하다 full-close(thesis 무효화 등)로 사라진 뒤 leg2 가 cross 해도 체결거부 + store 정리.

    P2 orphan-guard 가 §6.5① "테제 무효화→추가 중단" 을 same-tick 으로 실현(check_and_act 가 먼저
    parent flat → 그 후 simulate 가 parent 부재 감지). 죽은 테제 물타기(마틴게일) 차단.
    """
    b = _resting_broker(tmp_path, monkeypatch)
    # leg1 parent(LONG) + 더 깊은 leg2 resting(enter2=98 < entry=100)
    b.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01), 100.0)
    b.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                                order_type=OrderType.LIMIT, price=98.0, post_only=True), 100.0)
    assert len(b.resting_orders()) == 1
    # === 테제 무효화 컷 모사: parent full-close(_close_full → reduce-to-zero → 키 제거) ===
    b.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
                                reduce_only=True), 100.0)
    assert "BTCUSDT" not in b.positions  # parent flat
    # leg2 가격 도달(98≤98 cross) — 그러나 parent 부재 → 고아 체결거부 + resting 제거
    filled = b.simulate_resting_fills({"BTCUSDT": 98.0})
    assert filled == []                       # 죽은 테제 물타기 차단
    assert not b.resting_orders()             # 고아 영구잔존 방지(store 정리)
    assert "BTCUSDT" not in b.positions       # 고아 신규진입 안 생김


def test_thesis_alive_parent_present_leg2_fills(tmp_path, monkeypatch):
    """대조군: 테제 생존(parent 동방향 존재) 시 leg2 는 정상 scale-in 체결 — 과차단 회귀가드."""
    b = _resting_broker(tmp_path, monkeypatch)
    b.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01), 100.0)
    b.submit_order(OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
                                order_type=OrderType.LIMIT, price=98.0, post_only=True), 100.0)
    filled = b.simulate_resting_fills({"BTCUSDT": 98.0})
    assert len(filled) == 1                    # 테제 생존 → 계획된 평단 체결
    assert not b.resting_orders()
    assert b.positions["BTCUSDT"].quantity == pytest.approx(0.02)  # leg1+leg2 병합
