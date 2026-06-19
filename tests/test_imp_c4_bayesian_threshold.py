"""IMP-C4 — Bayesian threshold advisor 단위 테스트."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from engine.risk.risk.bayesian_threshold import (
    BayesianThresholdAdvisor,
    BetaPosterior,
    GRADE_ORDER,
    get_default_advisor,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_BAYESIAN_THRESHOLD_ENABLED",
        "CRYPTO_BAYESIAN_MIN_SAMPLES",
        "CRYPTO_BAYESIAN_TARGET_WINRATE",
        "CRYPTO_BAYESIAN_CONFIDENCE",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def tmp_state(tmp_path):
    return tmp_path / "bayes.json"


# ── flag default OFF ────────────────────────────────────────────────────

def test_default_off():
    assert is_enabled() is False


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_BAYESIAN_THRESHOLD_ENABLED", "1")
    assert is_enabled() is True


# ── BetaPosterior ──────────────────────────────────────────────────────

def test_prior_is_uniform():
    p = BetaPosterior()
    assert p.alpha == 1.0
    assert p.beta == 1.0
    assert p.mean() == pytest.approx(0.5)


def test_update_win_increments_alpha():
    p = BetaPosterior()
    p.update(win=True)
    assert p.alpha == 2.0
    assert p.beta == 1.0
    assert p.mean() == pytest.approx(2.0 / 3.0)


def test_update_loss_increments_beta():
    p = BetaPosterior()
    p.update(win=False)
    assert p.alpha == 1.0
    assert p.beta == 2.0


def test_samples_count():
    p = BetaPosterior()
    for w in (True, True, False):
        p.update(w)
    assert p.samples == 3


def test_lower_bound_below_mean():
    p = BetaPosterior(alpha=10, beta=10, samples=18)
    lb = p.lower_confidence_bound(confidence=0.90)
    assert lb < p.mean()
    assert 0 < lb < 1


def test_lower_bound_strong_wins_high():
    p = BetaPosterior(alpha=100, beta=20, samples=118)
    lb = p.lower_confidence_bound(confidence=0.90)
    assert lb > 0.7   # 100/120=0.833, lb 약 0.78


def test_to_from_dict_roundtrip():
    p = BetaPosterior(alpha=5, beta=3, samples=6)
    d = p.to_dict()
    restored = BetaPosterior.from_dict(d)
    assert restored.alpha == 5
    assert restored.beta == 3
    assert restored.samples == 6


# ── BayesianThresholdAdvisor ─────────────────────────────────────────

def test_advisor_initial_state(tmp_state):
    adv = BayesianThresholdAdvisor(state_path=tmp_state)
    for g in GRADE_ORDER:
        assert adv.posterior_winrate(g) == pytest.approx(0.5)


def test_record_trade_outcome_persists(tmp_state):
    adv = BayesianThresholdAdvisor(state_path=tmp_state)
    adv.record_trade_outcome("A", win=True)
    adv.record_trade_outcome("A", win=True)
    adv.record_trade_outcome("A", win=False)
    summary = adv.posterior_summary("A")
    assert summary["samples"] == 3
    # 새 instance — disk reload
    adv2 = BayesianThresholdAdvisor(state_path=tmp_state)
    assert adv2.posterior_summary("A")["samples"] == 3


def test_unknown_grade_ignored(tmp_state):
    adv = BayesianThresholdAdvisor(state_path=tmp_state)
    adv.record_trade_outcome("X", win=True)  # 무시
    assert adv.posterior_summary("X") is None


# ── suggest_grade_cutoff ────────────────────────────────────────────

def test_suggest_returns_none_when_disabled(tmp_state):
    """default OFF → None (cutoff 변경 권장 X)."""
    adv = BayesianThresholdAdvisor(state_path=tmp_state, min_samples=5)
    for _ in range(10):
        adv.record_trade_outcome("A+", win=True)
    assert adv.suggest_grade_cutoff() is None


def test_suggest_returns_none_when_samples_insufficient(monkeypatch, tmp_state):
    monkeypatch.setenv("CRYPTO_BAYESIAN_THRESHOLD_ENABLED", "1")
    adv = BayesianThresholdAdvisor(
        state_path=tmp_state, min_samples=50, target_winrate=0.50,
    )
    for _ in range(10):
        adv.record_trade_outcome("A", win=True)
    # samples < min_samples → 검사 안함
    assert adv.suggest_grade_cutoff() is None


def test_suggest_picks_lowest_qualified_grade(monkeypatch, tmp_state):
    monkeypatch.setenv("CRYPTO_BAYESIAN_THRESHOLD_ENABLED", "1")
    adv = BayesianThresholdAdvisor(
        state_path=tmp_state, min_samples=10, target_winrate=0.40,
        confidence_level=0.90,
    )
    # A+: 90% winrate (충분히 높음)
    for _ in range(20):
        adv.record_trade_outcome("A+", win=True)
    for _ in range(2):
        adv.record_trade_outcome("A+", win=False)
    # A: 70% winrate (모자랄 수도)
    for _ in range(14):
        adv.record_trade_outcome("A", win=True)
    for _ in range(6):
        adv.record_trade_outcome("A", win=False)
    # B: 30% winrate (target 미달)
    for _ in range(6):
        adv.record_trade_outcome("B", win=True)
    for _ in range(14):
        adv.record_trade_outcome("B", win=False)
    cutoff = adv.suggest_grade_cutoff()
    # 가장 낮은 qualified grade — A 또는 A+ (lower bound 검증 필요)
    assert cutoff in ("A+", "A")


def test_suggest_returns_none_when_no_grade_qualifies(monkeypatch, tmp_state):
    monkeypatch.setenv("CRYPTO_BAYESIAN_THRESHOLD_ENABLED", "1")
    adv = BayesianThresholdAdvisor(
        state_path=tmp_state, min_samples=10, target_winrate=0.80,
        confidence_level=0.90,
    )
    # 모든 grade 50% winrate — 80% 미달
    for g in ("A+", "A", "B", "C"):
        for _ in range(10):
            adv.record_trade_outcome(g, win=True)
        for _ in range(10):
            adv.record_trade_outcome(g, win=False)
    assert adv.suggest_grade_cutoff() is None


def test_reset_clears_state(tmp_state):
    adv = BayesianThresholdAdvisor(state_path=tmp_state)
    for _ in range(5):
        adv.record_trade_outcome("A", win=True)
    adv.reset()
    summary = adv.posterior_summary("A")
    assert summary["samples"] == 0
    assert summary["alpha"] == 1.0


def test_all_summaries_returns_dict(tmp_state):
    adv = BayesianThresholdAdvisor(state_path=tmp_state)
    summaries = adv.all_summaries()
    assert set(summaries.keys()) == set(GRADE_ORDER)
    for g in GRADE_ORDER:
        assert "mean" in summaries[g]
        assert "lower_bound" in summaries[g]
        assert "samples" in summaries[g]


def test_default_advisor_singleton():
    a1 = get_default_advisor()
    a2 = get_default_advisor()
    assert a1 is a2


def test_state_file_recovery(tmp_state):
    """저장 후 재로딩 시 상태 복원."""
    adv = BayesianThresholdAdvisor(state_path=tmp_state)
    adv.record_trade_outcome("A+", win=True)
    adv.record_trade_outcome("A+", win=True)
    adv.record_trade_outcome("A+", win=False)
    # 새 객체 생성
    adv2 = BayesianThresholdAdvisor(state_path=tmp_state)
    p = adv2.posterior_summary("A+")
    assert p["samples"] == 3
    assert p["alpha"] == pytest.approx(3.0)  # 1 + 2 wins
    assert p["beta"] == pytest.approx(2.0)   # 1 + 1 loss


def test_corrupted_state_file_graceful(tmp_state):
    tmp_state.parent.mkdir(parents=True, exist_ok=True)
    tmp_state.write_text("not valid json {{{")
    # 손상된 파일 → 무시하고 기본 상태로 시작
    adv = BayesianThresholdAdvisor(state_path=tmp_state)
    assert adv.posterior_summary("A+")["samples"] == 0
