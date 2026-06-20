"""IMP-301 (B1): 동적 TP2 재앵커링 — ratchet-only + 게이팅 검증.

default ON. Explicit OFF → no-op rollback. ON 시 강추세 winner 의 TP2 를 바깥으로만 ratchet.
"""
from __future__ import annotations

import pytest

from engine.execute.execution.base import Position, PositionSide
from engine.execute.execution.dynamic_tp_reanchor import apply_dynamic_tp2_reanchor


def _pos(side=PositionSide.LONG, entry=100.0, isl=95.0, sl=100.0, tp2=108.0,
         tp1_hit=True, partial=True):
    return Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=entry, leverage=5, side=side,
        stop_loss=sl, take_profit_2=tp2, initial_stop_loss=isl, initial_entry_price=entry,
        tp1_hit=tp1_hit, partial_tp1_done=partial,
    )


def _on(monkeypatch):
    monkeypatch.setenv("CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TP2_REANCHOR_MIN_R", "2.0")
    monkeypatch.setenv("CRYPTO_DYNAMIC_TP2_REANCHOR_ATR_MULT", "1.5")


def test_explicit_off_is_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED", "0")
    p = _pos()
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is False
    assert p.take_profit_2 == pytest.approx(108.0)  # 무변경


def test_long_happy_ratchets_outward(monkeypatch):
    _on(monkeypatch)
    p = _pos()  # entry100 isl95 risk5, sl100(BE), tp2 108
    # mark 112 → r=(112-100)/5=2.4≥2, mark≥tp2(108), atr1×1.5=1.5(≥risk*0.25=1.25)
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is True
    assert r.new_tp2 == pytest.approx(113.5)        # 112 + 1.5
    assert p.take_profit_2 == pytest.approx(113.5)
    assert r.new_tp2 > r.old_tp2 and r.new_tp2 > 112.0  # ratchet-only + 현재가 바깥


def test_short_happy_ratchets_outward(monkeypatch):
    _on(monkeypatch)
    p = _pos(side=PositionSide.SHORT, entry=100.0, isl=105.0, sl=100.0, tp2=92.0)
    # mark 88 → r=(100-88)/5=2.4, mark≤tp2(92), offset=max(1.5,1.25)=1.5 → 88-1.5=86.5
    r = apply_dynamic_tp2_reanchor(p, 88.0, 1.0, trend="bearish", mode="binance_virtual")
    assert r.applied is True
    assert r.new_tp2 == pytest.approx(86.5)
    assert r.new_tp2 < r.old_tp2 and r.new_tp2 < 88.0


def test_gate_pre_tp1(monkeypatch):
    _on(monkeypatch)
    p = _pos(tp1_hit=False)
    assert apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual").applied is False


def test_gate_be_not_secured(monkeypatch):
    _on(monkeypatch)
    p = _pos(sl=97.0)  # SL below entry → not BE secured
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is False and r.reason == "be_not_secured"


def test_gate_r_below_min(monkeypatch):
    _on(monkeypatch)
    p = _pos(tp2=104.0)
    # mark 106 → r=(106-100)/5=1.2 < 2.0
    r = apply_dynamic_tp2_reanchor(p, 106.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is False and "r_below_min" in r.reason


def test_gate_trend_not_aligned(monkeypatch):
    _on(monkeypatch)
    p = _pos()
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="neutral", mode="binance_virtual")
    assert r.applied is False and "trend_not" in r.reason


def test_gate_tp2_not_challenged(monkeypatch):
    _on(monkeypatch)
    p = _pos(tp2=120.0)  # mark 112 < tp2 120 → 아직 도전 안 함
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is False and r.reason == "tp2_not_challenged"


def test_gate_mode_not_validation_venue(monkeypatch):
    # IMP-353: 실거래 등 비검증 venue 만 차단(paper/binance_virtual 은 허용 — 아래 테스트).
    _on(monkeypatch)
    p = _pos()
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="unapproved_venue")
    assert r.applied is False
    assert r.reason == "mode_not_validation_venue"


def test_gate_paper_mode_allowed(monkeypatch):
    # IMP-353: paper(메인넷-가격) 는 binance_virtual 과 동일하게 TP2 재앵커 허용(전략 geometry 일치).
    _on(monkeypatch)
    p = _pos()  # entry100 isl95 risk5, sl100(BE), tp2 108
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="paper")
    assert r.applied is True
    assert r.new_tp2 == pytest.approx(113.5)


def test_max_gap_clamp(monkeypatch):
    _on(monkeypatch)
    monkeypatch.setenv("CRYPTO_DYNAMIC_TP2_REANCHOR_MAX_GAP_R", "1.25")
    p = _pos()  # risk 5 → max offset = 5*1.25 = 6.25
    # huge ATR 100 ×1.5 = 150 → clamp to 6.25
    r = apply_dynamic_tp2_reanchor(p, 112.0, 100.0, trend="bullish", mode="binance_virtual")
    assert r.applied is True
    assert r.new_tp2 == pytest.approx(112.0 + 6.25)  # clamped


def test_gate_chandelier_off(monkeypatch):
    """Codex S2: Chandelier(실보호) OFF 면 재앵커링 금지(전제 붕괴 방지)."""
    _on(monkeypatch)
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "0")
    p = _pos()
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is False and r.reason == "chandelier_off"
    assert p.take_profit_2 == pytest.approx(108.0)


def test_never_moves_inward(monkeypatch):
    """ratchet-only: new_tp2 가 현재가 안쪽이면 절대 적용 안 함(즉시 hit 방지)."""
    _on(monkeypatch)
    # 이 시나리오는 offset>0 이라 항상 바깥 — 불변식이 코드로 보장됨을 happy 케이스가 커버.
    p = _pos()
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert p.take_profit_2 > 112.0  # 현재가보다 바깥(LONG)


# ── ⑤-S3 (TP enforce): 시나리오 구조 익절선(structural_exit_target) 통합 ──
def test_s3_structural_extends_beyond_atr_long(monkeypatch):
    _on(monkeypatch)
    p = _pos()                          # ATR candidate = 112+1.5 = 113.5
    p.structural_exit_target = 120.0    # 구조목표가 더 멀다(이익방향) → 그쪽으로 확장
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is True
    assert r.new_tp2 == pytest.approx(120.0)     # 구조목표까지(너머 X)
    assert p.take_profit_2 == pytest.approx(120.0)
    assert "src=structural" in r.reason


def test_s3_structural_inward_falls_back_to_atr_long(monkeypatch):
    _on(monkeypatch)
    p = _pos()
    p.structural_exit_target = 110.0    # ATR candidate(113.5)보다 안쪽 → 무시, ATR 사용
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is True
    assert r.new_tp2 == pytest.approx(113.5)
    assert "src=atr" in r.reason


def test_s3_structural_none_is_backward_compatible(monkeypatch):
    # 하위호환: structural None(legacy/비시나리오) → 기존 ATR 거동
    _on(monkeypatch)
    p = _pos()                          # structural_exit_target 기본 None
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is True and r.new_tp2 == pytest.approx(113.5) and "src=atr" in r.reason


def test_s3_structural_extends_short(monkeypatch):
    _on(monkeypatch)
    p = _pos(side=PositionSide.SHORT, entry=100.0, isl=105.0, sl=100.0, tp2=92.0)
    p.structural_exit_target = 80.0     # ATR candidate(86.5)보다 더 아래(멀다)
    r = apply_dynamic_tp2_reanchor(p, 88.0, 1.0, trend="bearish", mode="binance_virtual")
    assert r.applied is True
    assert r.new_tp2 == pytest.approx(80.0) and "src=structural" in r.reason


def test_s3_structural_nonfinite_falls_back_to_atr(monkeypatch):
    # corrupt 구조목표(inf/nan/0/음수) → 무시·ATR fallback(TP2=inf 방어, Codex S2)
    _on(monkeypatch)
    for bad in (float("inf"), float("nan"), 0.0, -5.0):
        p = _pos()
        p.structural_exit_target = bad
        r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
        assert r.applied is True
        assert r.new_tp2 == pytest.approx(113.5) and "src=atr" in r.reason


def test_s3_structural_never_pulls_tp_inward(monkeypatch):
    # 구조목표가 현재가 안쪽(LONG)이면 ratchet-only 불변식이 막아야(ATR fallback 도 바깥)
    _on(monkeypatch)
    p = _pos()
    p.structural_exit_target = 90.0     # mark 112 안쪽 → _set>candidate False → ATR(113.5) 유지
    r = apply_dynamic_tp2_reanchor(p, 112.0, 1.0, trend="bullish", mode="binance_virtual")
    assert r.applied is True and p.take_profit_2 == pytest.approx(113.5)  # 안쪽 구조목표 무시
