"""tests/test_attribution.py — L3 채점/귀속 (맞은/틀린 이유, conviction 검증).

calc_error vs wrong_match 2분류 · 보수적 유니크 링크(모호시 미링크) · conviction→승률.
"""
from __future__ import annotations

from engine.learn.review.position_reconstructor import CleanPosition
from engine.learn.review.attribution import (
    attribute_loss,
    attribution_report,
    conviction_outcome_stats,
    link_decisions_to_outcomes,
)


def _pos(symbol="BTCUSDT", direction="LONG", signal="TrendPullback", entry=100.0,
         open_ts="2026-05-30T01:00:00+09:00", outcome="loss", net_pnl=-5.0, net_r=-1.0,
         opener_id=""):
    return CleanPosition(
        symbol=symbol, direction=direction, signal=signal, open_ts=open_ts,
        close_ts="2026-05-30T02:00:00+09:00", avg_entry_price=entry, total_qty=1.0,
        n_legs=1, has_addon=False, gross_pnl=net_pnl, total_fee=0.0, net_pnl=net_pnl,
        pnl_pct=-1.0, outcome=outcome, r_multiple=net_r, r_multiple_net=net_r,
        opener_id=opener_id)


def _dec(symbol="BTCUSDT", side="long", engine="TrendPullback", entry=100.0,
         ts="2026-05-30T01:00:00+09:00", conviction=1.0, strength=0.6, conditions=None,
         decision_id=None):
    d = {
        "symbol": symbol, "side": side, "chosen_engine": engine, "entry_price": entry,
        "ts": ts, "conviction": conviction,
        "bases": [{"engine": engine, "tf": "day", "side": side, "strength": strength,
                   "conditions": conditions or {"trend_align": strength}}],
    }
    if decision_id is not None:
        d["decision_id"] = decision_id
    return d


# ─────────────────────────────────────────────────────────────────────────────
# 패배 2분류
# ─────────────────────────────────────────────────────────────────────────────
def test_attribute_loss_calc_error_when_conditions_strong():
    d = _dec(strength=0.7, conditions={"trend_align": 0.8, "adx_strength": 0.7})
    a = attribute_loss(d)
    assert a["mode"] == "calc_error"     # 조건 강했는데 패 → 파라미터 문제
    assert a["weak_conditions"] == []


def test_attribute_loss_wrong_match_when_conditions_weak():
    d = _dec(strength=0.3, conditions={"trend_align": 0.2, "adx_strength": 0.3})
    a = attribute_loss(d)
    assert a["mode"] == "wrong_match"    # 핵심조건 약한데 적용 → 매칭 문제
    assert set(a["weak_conditions"]) == {"trend_align", "adx_strength"}


def test_attribute_loss_unknown_when_no_chosen_basis():
    d = _dec()
    d["bases"] = [{"engine": "OtherEngine", "strength": 0.9, "conditions": {}}]
    assert attribute_loss(d)["mode"] == "unknown"


# ─────────────────────────────────────────────────────────────────────────────
# 보수적 링크
# ─────────────────────────────────────────────────────────────────────────────
def test_link_unique_match():
    r = link_decisions_to_outcomes([_dec()], [_pos()])
    assert len(r["linked"]) == 1 and r["n_unlinked_positions"] == 0


def test_link_ambiguous_unlinked():
    """후보 2개+ → 추측 안 함(미링크)."""
    r = link_decisions_to_outcomes([_dec(), _dec()], [_pos()])
    assert len(r["linked"]) == 0 and r["n_unlinked_positions"] == 1


def test_link_price_mismatch_no_link():
    r = link_decisions_to_outcomes([_dec(entry=100.0)], [_pos(entry=110.0)])
    assert len(r["linked"]) == 0


def test_link_engine_mismatch_no_link():
    r = link_decisions_to_outcomes([_dec(engine="Breakdown")], [_pos(signal="TrendPullback")])
    assert len(r["linked"]) == 0


# ── decision_id EXACT 승격 + 인과창 lookahead 차단 (learning_loop §6) ──────────

def test_link_exact_by_decision_id():
    """opener_id→decision_id 권위키로 EXACT 매칭(가격/ts 근접 무관하게 결정론적 링크)."""
    dec = _dec(decision_id="abc123", conviction=1.7)
    # 가격이 fuzzy tol 밖(200 vs 100)이라 fuzzy 라면 미링크 — EXACT 면 그래도 링크.
    pos = _pos(opener_id="op1", entry=200.0)
    r = link_decisions_to_outcomes([dec], [pos], opener_decision_ids={"op1": "abc123"})
    assert len(r["linked"]) == 1 and r["n_unlinked_positions"] == 0
    assert r["linked"][0]["conviction"] == 1.7


def test_link_exact_consumed_once():
    """동일 decision_id 가 두 opener 에 매핑돼도 1:1 소비(둘째는 미링크)."""
    dec = _dec(decision_id="abc123")
    p1 = _pos(opener_id="op1")
    p2 = _pos(opener_id="op2")
    r = link_decisions_to_outcomes(
        [dec], [p1, p2], opener_decision_ids={"op1": "abc123", "op2": "abc123"})
    assert len(r["linked"]) == 1 and r["n_unlinked_positions"] == 1


def test_link_authority_key_no_fuzzy_misassign():
    """권위키(opener_id→decision_id) 보유 opener 는 EXACT 실패 시 *다른* decision 으로 fuzzy
    오배정하지 않고 미링크(audit S1: 오배정 차단)."""
    # decisions 에 매칭 decision_id 없음(by_id 부재) — 같은 symbol/engine/price 의 다른 decision 만 존재.
    other = _dec(decision_id="other999", conviction=0.3)
    pos = _pos(opener_id="op1")
    r = link_decisions_to_outcomes(
        [other], [pos], opener_decision_ids={"op1": "missing_did"})
    assert len(r["linked"]) == 0 and r["n_unlinked_positions"] == 1


def test_link_fuzzy_lookahead_blocked():
    """레거시 opener(decision_id 없음)의 fuzzy: 체결 *후* 로깅된 미래 decision 은 매칭 안 됨
    (대칭 abs() 였으면 매칭됐을 측정 lookahead 차단)."""
    # 체결 01:00, decision 은 01:05(체결 5분 後) → grace(2s) 밖 → 미매칭.
    dec_future = _dec(ts="2026-05-30T01:05:00+09:00")
    pos = _pos(open_ts="2026-05-30T01:00:00+09:00")  # opener_id="" → fuzzy 경로
    r = link_decisions_to_outcomes([dec_future], [pos])
    assert len(r["linked"]) == 0 and r["n_unlinked_positions"] == 1


def test_link_fuzzy_past_decision_ok():
    """fuzzy: 체결 *이전* decision 은 인과창 내 매칭(정상 인과)."""
    dec_past = _dec(ts="2026-05-30T00:55:00+09:00")   # 체결 5분 前(lookback 900s 내)
    pos = _pos(open_ts="2026-05-30T01:00:00+09:00")
    r = link_decisions_to_outcomes([dec_past], [pos])
    assert len(r["linked"]) == 1


def test_link_fuzzy_consumed_once():
    """fuzzy 1:1 소비: 한 legacy decision 이 두 position 에 재링크 안 됨(이중카운트 차단, Codex S2)."""
    dec = _dec(ts="2026-05-30T01:00:00+09:00")        # decision_id 없음 → fuzzy
    p1 = _pos(open_ts="2026-05-30T01:00:00+09:00")    # opener_id="" → fuzzy
    p2 = _pos(open_ts="2026-05-30T01:00:00+09:00")
    r = link_decisions_to_outcomes([dec], [p1, p2])
    assert len(r["linked"]) == 1 and r["n_unlinked_positions"] == 1


# ─────────────────────────────────────────────────────────────────────────────
# conviction → 승률 검증
# ─────────────────────────────────────────────────────────────────────────────
def test_conviction_outcome_stats_buckets():
    linked = [
        {"conviction": 0.4, "outcome": "loss", "r_multiple_net": -1.0},
        {"conviction": 1.8, "outcome": "win", "r_multiple_net": 2.0},
        {"conviction": 1.9, "outcome": "win", "r_multiple_net": 1.5},
    ]
    stats = conviction_outcome_stats(linked)
    assert stats["<0.6"]["win_rate"] == 0.0
    assert stats[">=1.5"]["n"] == 2 and stats[">=1.5"]["win_rate"] == 100.0


# ─────────────────────────────────────────────────────────────────────────────
# 종합 리포트
# ─────────────────────────────────────────────────────────────────────────────
def test_attribution_report_integrates():
    decisions = [
        _dec(symbol="BTCUSDT", strength=0.3, conviction=0.5),                       # loss, wrong_match
        _dec(symbol="ETHUSDT", entry=50.0, strength=0.8, conviction=1.8),           # win
    ]
    positions = [
        _pos(symbol="BTCUSDT", outcome="loss", net_r=-1.0),
        _pos(symbol="ETHUSDT", entry=50.0, outcome="win", net_pnl=5.0, net_r=1.5),
    ]
    rep = attribution_report(decisions, positions)
    assert rep["n_linked"] == 2
    assert rep["loss_modes"].get("wrong_match") == 1
    assert "conviction_stats" in rep


# ── IMP-318 (#6): 미프로필 엔진 attribution 오염 분리 ────────────────────────

def test_attribute_loss_unprofiled_default_excluded():
    """프로필 미보유 엔진(profile_verified=False) → strength 강해도 calc_error/wrong_match 아닌
    unprofiled_default 로 분리(DEFAULT generic strength 로 2분류 오염 방지)."""
    d = _dec(engine="MTFConfluenceSwing", strength=0.9)  # 강하지만 미프로필
    d["bases"][0]["profile_verified"] = False
    a = attribute_loss(d)
    assert a["mode"] == "unprofiled_default"
    assert a["chosen_strength"] == 0.9  # 값은 기록(투명성)


def test_attribute_loss_profiled_still_classified():
    """profile_verified=True 면 기존 calc_error/wrong_match 로직 그대로."""
    d = _dec(engine="TrendPullback", strength=0.9)
    d["bases"][0]["profile_verified"] = True
    assert attribute_loss(d)["mode"] == "calc_error"
    d2 = _dec(engine="TrendPullback", strength=0.3)
    d2["bases"][0]["profile_verified"] = True
    assert attribute_loss(d2)["mode"] == "wrong_match"


def test_attribute_loss_old_record_fallback_to_profiles():
    """구 레코드(profile_verified 필드 없음) → 현재 _PROFILES 멤버십 fallback.
    TrendPullback(프로필 有)=분류 / MTFConfluenceSwing(프로필 無)=unprofiled."""
    d_prof = _dec(engine="TrendPullback", strength=0.9)  # 필드 없음
    assert "profile_verified" not in d_prof["bases"][0]
    assert attribute_loss(d_prof)["mode"] == "calc_error"
    d_unprof = _dec(engine="MTFConfluenceSwing", strength=0.9)  # 필드 없음, 미프로필
    assert attribute_loss(d_unprof)["mode"] == "unprofiled_default"
