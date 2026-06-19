"""#2 Tradeability 통합 read-model 검증 (engine/observe/analysis/tradeability.py).

핀: precedence(STAND_DOWN>CAUTIOUS>NORMAL)·SSOT 범주(session/bias/event85/kill)·vol 보조 caution·
   score=verdict-capped liquidity rollup·fail-soft(None). observe=아무것도 막지 않음(순수 집계).
"""
from engine.observe.analysis.event_hierarchy import STAND_DOWN_SEVERITY
from engine.observe.analysis.tradeability import (
    CAUTIOUS,
    NORMAL,
    STAND_DOWN,
    compute_tradeability,
)


# ── NORMAL: 어떤 차단/주의도 없음 → liquidity 그대로 ──
def test_normal_passthrough():
    t = compute_tradeability(bias_verdict="LONG_FAVORED", session_permission="ALLOWED",
                             liquidity_score=82)
    assert t.verdict == NORMAL and t.score == 82 and t.reasons == ()


# ── STAND_DOWN 범주 (SSOT) — 각 트리거 ──
def test_standdown_bias():
    t = compute_tradeability(bias_verdict="STAND_DOWN", session_permission="ALLOWED", liquidity_score=90)
    assert t.verdict == STAND_DOWN and "bias_stand_down" in t.reasons and t.score <= 20


def test_standdown_session_blocked():
    t = compute_tradeability(session_permission="BLOCKED", liquidity_score=90)
    assert t.verdict == STAND_DOWN and "session_blocked" in t.reasons


def test_standdown_event_tier1():
    t = compute_tradeability(session_permission="ALLOWED", event_severity=STAND_DOWN_SEVERITY, liquidity_score=90)
    assert t.verdict == STAND_DOWN and any("event_severity" in r for r in t.reasons)


def test_standdown_kill_switch():
    t = compute_tradeability(session_permission="ALLOWED", kill_block=True, liquidity_score=90)
    assert t.verdict == STAND_DOWN and "kill_switch" in t.reasons


# ── CAUTIOUS (보조) ──
def test_cautious_session():
    t = compute_tradeability(session_permission="CAUTIOUS", liquidity_score=80)
    assert t.verdict == CAUTIOUS and "session_cautious" in t.reasons and t.score <= 60


def test_cautious_vol_panic_not_standdown():
    """vol panic 은 단독 STAND_DOWN 아님 — CAUTIOUS(고변동도 거래 가능, 과차단 방지)."""
    t = compute_tradeability(session_permission="ALLOWED", vol_state="panic", liquidity_score=80)
    assert t.verdict == CAUTIOUS and "vol_panic" in t.reasons


def test_cautious_vol_of_vol():
    t = compute_tradeability(session_permission="ALLOWED", vol_of_vol_high=True, liquidity_score=80)
    assert t.verdict == CAUTIOUS and "vol_of_vol_high" in t.reasons


def test_cautious_active_event_below_tier1():
    t = compute_tradeability(session_permission="ALLOWED", event_severity=STAND_DOWN_SEVERITY - 1, liquidity_score=80)
    assert t.verdict == CAUTIOUS and "event_active" in t.reasons


# ── precedence: STAND_DOWN 이 CAUTIOUS 를 이김 (둘 다 성립 시) ──
def test_precedence_standdown_over_cautious():
    t = compute_tradeability(session_permission="BLOCKED", vol_state="panic", liquidity_score=90)
    assert t.verdict == STAND_DOWN  # blocked(standdown) > vol panic(cautious)
    assert "session_blocked" in t.reasons and "vol_panic" in t.reasons  # caution 사유도 보존


# ── score = verdict-capped liquidity rollup ──
def test_score_capping():
    # liquidity 낮으면 NORMAL 이어도 그 값; STAND_DOWN 은 20 cap, CAUTIOUS 는 60 cap
    assert compute_tradeability(session_permission="ALLOWED", liquidity_score=15).score == 15
    assert compute_tradeability(session_permission="BLOCKED", liquidity_score=15).score == 15  # min(15,20)
    assert compute_tradeability(session_permission="CAUTIOUS", liquidity_score=90).score == 60  # min(90,60)


# ── fail-soft: 전부 None → NORMAL(base 50), 안 터짐 ──
def test_failsoft_all_none():
    t = compute_tradeability()
    assert t.verdict == NORMAL and t.score == 50 and t.reasons == ()
