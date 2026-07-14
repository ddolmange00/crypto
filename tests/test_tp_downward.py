"""EXHAUSTION TP 하향(조기익절) 판정 검증.

핵심 불변식:
- RUNNER(추세정렬 AND giveback작음) → 하향 금지(승자컷 방지).
- EXHAUSTION(추세죽음 OR giveback큼) AND 이익확보(fav≥lock_min) → 하향 제안.
- 현재가 안쪽 금지(candidate가 mark 너머 유지). 실제 하향(candidate<old_tp)일 때만.
"""
from __future__ import annotations

from trade.manage.tp_downward import evaluate_tp_downward


def _ev(side="long", mark=105.0, atr=2.0, fav=1.5, peak=1.6, aligned=True, tp1=110.0, tp2=115.0):
    return evaluate_tp_downward(
        side=side, mark=mark, atr=atr, favorable_r=fav, max_favorable_r=peak,
        trend_aligned=aligned, take_profit_1=tp1, take_profit_2=tp2)


def test_runner_no_lower():
    # 추세정렬 + giveback 작음(1.6-1.5=0.1) = RUNNER → 하향 금지.
    d = _ev(aligned=True, fav=1.5, peak=1.6)
    assert not d.should_lower and d.reason == "runner_no_lower"


def test_exhaustion_trend_dead_lowers():
    # 추세 미정렬(죽음) + 이익확보 → 하향. candidate=105+0.5*2=106 < tp1 110, > mark 105.
    d = _ev(aligned=False, fav=1.5, peak=1.6)
    assert d.should_lower and d.new_tp1 == 106.0 and d.new_tp2 == 106.0
    assert "exhaustion" in d.reason


def test_exhaustion_giveback_lowers():
    # 추세정렬이어도 peak 대비 큰 되돌림(2.0-1.0=1.0>0.5) = EXHAUSTION → 하향.
    d = _ev(aligned=True, fav=1.0, peak=2.0)
    assert d.should_lower


def test_not_enough_profit_no_lower():
    # fav < lock_min(1.0) → 어설픈 조기익절 방지.
    d = _ev(aligned=False, fav=0.5, peak=0.6)
    assert not d.should_lower and "not_enough_profit" in d.reason


def test_never_inside_mark():
    # candidate(106)가 이미 tp1(105.5)보다 크면(=하향 아님) new_tp1 None. mark 안쪽 금지.
    d = _ev(side="long", mark=105.0, atr=2.0, fav=1.5, peak=1.6, aligned=False, tp1=105.5, tp2=115.0)
    # candidate 106 > tp1 105.5 → tp1 하향 아님(None). tp2 115 → 하향 OK.
    assert d.new_tp1 is None and d.new_tp2 == 106.0


def test_short_side_lowers_upward():
    # SHORT: TP 는 mark 아래. candidate=mark-offset=95-1=94 > old_tp(90) → 하향(이익축소측).
    d = evaluate_tp_downward(
        side="short", mark=95.0, atr=2.0, favorable_r=1.5, max_favorable_r=1.6,
        trend_aligned=False, take_profit_1=90.0, take_profit_2=85.0)
    assert d.should_lower and d.new_tp1 == 94.0


def test_no_atr_no_lower():
    d = _ev(atr=None)
    assert not d.should_lower and d.reason == "no_mark_or_atr"


def test_sl_guard_rejects_tp_below_ratcheted_sl():
    # 미러스윕 #12 (Codex thread 019eec15 적발 S2): SL 이 BE/트레일로 mark 위(롱 110)로 ratchet 된 뒤
    # mark(109) 되돌림 1-cycle window. candidate=109+0.5*1=109.5 < SL 110 = 손실측 TP → SL 가드 차단.
    d = evaluate_tp_downward(
        side="long", mark=109.0, atr=1.0, favorable_r=1.8, max_favorable_r=2.5,
        trend_aligned=False, take_profit_1=115.0, take_profit_2=120.0, stop_loss=110.0)
    assert not d.should_lower and d.new_tp1 is None and d.new_tp2 is None
    # 대조: SL 이 candidate 이익측(108<109.5)이면 정상 하향 허용.
    d2 = evaluate_tp_downward(
        side="long", mark=109.0, atr=1.0, favorable_r=1.8, max_favorable_r=2.5,
        trend_aligned=False, take_profit_1=115.0, take_profit_2=120.0, stop_loss=108.0)
    assert d2.should_lower and d2.new_tp1 == 109.5


def test_sl_guard_short_rejects_tp_above_ratcheted_sl():
    # SHORT 대칭: SL 이 mark(91) 아래 90 으로 ratchet, candidate=91-0.5=90.5 > SL 90 = 손실측 → 차단.
    d = evaluate_tp_downward(
        side="short", mark=91.0, atr=1.0, favorable_r=1.8, max_favorable_r=2.5,
        trend_aligned=False, take_profit_1=85.0, take_profit_2=80.0, stop_loss=90.0)
    assert not d.should_lower and d.new_tp1 is None and d.new_tp2 is None


def test_sl_guard_none_backward_compat():
    # stop_loss 미제공(None) → 가드 skip(하위호환). 기존 동작 불변.
    d = _ev(aligned=False, fav=1.5, peak=1.6)  # stop_loss 인자 없음
    assert d.should_lower and d.new_tp1 == 106.0


# ── §8 결정16: conviction 우선(다인자) — TP 하향 conviction 조건화 ──
def test_conviction_high_no_lower(monkeypatch):
    """conviction≥θ(추세 살아있음) → runner → 하향 금지(러너 더 먹기). trend_aligned=False 여도 conviction 우선."""
    monkeypatch.delenv("CRYPTO_MANAGE_TP_DOWNWARD_THETA", raising=False)   # θ=0.0
    # 추세 미정렬(=구 로직이면 하향)이지만 conviction 양수(+0.5) → runner → 하향 금지
    d = evaluate_tp_downward(side="long", mark=105.0, atr=2.0, favorable_r=1.5, max_favorable_r=1.6,
                             trend_aligned=False, take_profit_1=110.0, take_profit_2=115.0,
                             conviction=0.5)
    assert not d.should_lower and d.reason == "runner_no_lower"

def test_conviction_low_lowers(monkeypatch):
    """conviction<θ(추세 약화) → 하향(조기익절). trend_aligned=True(구 로직이면 runner) 여도 conviction 우선."""
    monkeypatch.delenv("CRYPTO_MANAGE_TP_DOWNWARD_THETA", raising=False)
    d = evaluate_tp_downward(side="long", mark=105.0, atr=2.0, favorable_r=1.5, max_favorable_r=1.6,
                             trend_aligned=True, take_profit_1=110.0, take_profit_2=115.0,
                             conviction=-0.3)
    assert d.should_lower and d.new_tp1 == 106.0   # conviction 음 → 하향

def test_conviction_none_falls_back_to_runner():
    """conviction None → 기존 runner/trend_aligned 폴백(byte-identical)."""
    d = evaluate_tp_downward(side="long", mark=105.0, atr=2.0, favorable_r=1.5, max_favorable_r=1.6,
                             trend_aligned=True, take_profit_1=110.0, take_profit_2=115.0,
                             conviction=None)
    assert not d.should_lower and d.reason == "runner_no_lower"   # aligned+giveback작음=runner

def test_conviction_nan_falls_back():
    """conviction NaN → runner 폴백(안전)."""
    d = evaluate_tp_downward(side="long", mark=105.0, atr=2.0, favorable_r=1.5, max_favorable_r=1.6,
                             trend_aligned=False, take_profit_1=110.0, take_profit_2=115.0,
                             conviction=float("nan"))
    assert d.should_lower   # NaN→폴백→trend_aligned=False→하향
