"""L1 early_loss_cut(조기 손실컷) 순수 predicate 검증.

데이터(mfe_path 73포지션): hold≥10분·peak favorable_r<0.1R·TP1 미체결 루저 → 순EV +0.243R/트리거.
predicate 는 부작용 0 — 발동 조건 AND 게이트 + env 튜닝 + None/비유한 보수 폴백만 검증한다.
"""
from __future__ import annotations

import math

from engine.manage.manage.early_loss_cut import (
    early_loss_cut_enabled,
    should_early_loss_cut,
)


def _call(hold=10, peak=0.05, cur=-0.3, tp1=False):
    return should_early_loss_cut(
        hold_minutes=hold, peak_favorable_r=peak,
        current_favorable_r=cur, tp1_hit=tp1,
    )


def test_default_enabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    assert early_loss_cut_enabled() is True


def test_fires_on_stalled_loser(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    # hold 10min, peak 0.05R(<0.1), 현재 -0.3R(loss), TP1 미체결 → 발동.
    assert _call(hold=10, peak=0.05, cur=-0.3, tp1=False) is True


def test_not_fired_tp1_hit(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    assert _call(tp1=True) is False


def test_not_fired_peak_reached(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    # peak 0.5R(≥0.1) → 진짜 무브 왔던 포지션, 조기컷 대상 아님.
    assert _call(peak=0.5) is False


def test_not_fired_before_min_hold(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    # 9분 < 10분 → 아직 평가창 전.
    assert _call(hold=9) is False


def test_not_fired_when_currently_profitable(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    # peak<0.1 이나 현재 +0.05R(이익 중) → 면제(보수).
    assert _call(peak=0.05, cur=0.05) is False


def test_flag_off_never_fires(monkeypatch):
    monkeypatch.setenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", "0")
    assert early_loss_cut_enabled() is False
    assert _call() is False


def test_none_or_nonfinite_r_no_cut(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    assert should_early_loss_cut(hold_minutes=10, peak_favorable_r=None,
                                 current_favorable_r=-0.3, tp1_hit=False) is False
    assert should_early_loss_cut(hold_minutes=10, peak_favorable_r=0.05,
                                 current_favorable_r=None, tp1_hit=False) is False
    assert should_early_loss_cut(hold_minutes=10, peak_favorable_r=math.nan,
                                 current_favorable_r=-0.3, tp1_hit=False) is False


def test_env_tuning(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    monkeypatch.setenv("CRYPTO_EARLY_LOSS_CUT_MIN_HOLD_MIN", "20")
    monkeypatch.setenv("CRYPTO_EARLY_LOSS_CUT_PEAK_R", "0.05")
    # 10분 < 튜닝 20분 → 미발동.
    assert _call(hold=10, peak=0.02) is False
    # 20분 + peak 0.02(<0.05) → 발동.
    assert _call(hold=20, peak=0.02) is True
    # 20분이나 peak 0.08(≥0.05 튜닝 임계) → 미발동.
    assert _call(hold=20, peak=0.08) is False
