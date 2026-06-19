"""2026-06-11: 시간청산 임박 트리거 (LLM 선제 홀딩 리뷰).

핀: (1) time_stop_imminent 가 단독으로 trigger threshold(60) 교차 → 청산 전 LLM 리뷰 보장.
   (2) flag/frac/floor 헬퍼 파싱·기본값. (3) 손실 버티기 금지 — r_floor 기본 0(비손실만).
"""
import pytest

from engine.learn.ai_native.trigger_scorer import TriggerEvent, compute_score, trigger_threshold
from engine.learn.ai_native import orchestrator as orch


def test_time_stop_imminent_crosses_threshold_alone():
    score, contributing = compute_score([TriggerEvent("time_stop_imminent")])
    assert score >= trigger_threshold()   # 단독으로 LLM 리뷰 발화 보장
    assert any(name == "time_stop_imminent" for name, _ in contributing)


def test_flag_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_TIME_STOP_TRIGGER_ENABLED", raising=False)
    assert orch._time_stop_trigger_enabled() is True
    monkeypatch.setenv("CRYPTO_AINC_TIME_STOP_TRIGGER_ENABLED", "0")
    assert orch._time_stop_trigger_enabled() is False


def test_frac_default_and_bounds(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_TIME_STOP_TRIGGER_FRAC", raising=False)
    assert orch._time_stop_trigger_frac() == 0.8
    monkeypatch.setenv("CRYPTO_AINC_TIME_STOP_TRIGGER_FRAC", "1.5")   # out of (0,1] → default
    assert orch._time_stop_trigger_frac() == 0.8
    monkeypatch.setenv("CRYPTO_AINC_TIME_STOP_TRIGGER_FRAC", "0.5")
    assert orch._time_stop_trigger_frac() == 0.5


def test_no_loser_exclusion_helper_removed():
    # 주인님 교정 2026-06-11: 손실 포지션 제외 가드 제거 — '물렸다가 반등 직전 시간청산'이
    # 최악이므로 loser 도 트리거해야 함. r_floor 헬퍼는 더 이상 존재하지 않는다.
    assert not hasattr(orch, "_time_stop_trigger_r_floor")
