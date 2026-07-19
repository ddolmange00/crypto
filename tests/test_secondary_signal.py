"""resolve_secondary_signal (POSITION_MGMT_REDESIGN §2-D) — 매트릭스 전 셀 + 도리 커버.

순수 결정함수: 4축(관계·상태·conviction·thesis) → ManageAction. 마틴게일 차단·REVERSE 승격 검증.
"""
from __future__ import annotations

import pytest

from trade.manage.lifecycle_state import SEED, PROOF, TREND_ALIVE, EXHAUSTION
from trade.manage.secondary_signal import (
    ManageAction, Relationship, resolve_secondary_signal, classify_relationship,
)


def _r(rel, state, **kw):
    kw.setdefault("conviction", 0.5)
    kw.setdefault("structure_intact", True)
    return resolve_secondary_signal(rel, state, **kw)[0]


# ── 관계 분류 ─────────────────────────────────────────────
def test_classify_relationship():
    assert classify_relationship("long", "long", same_symbol=True) is Relationship.SAME_DIR
    assert classify_relationship("long", "short", same_symbol=True) is Relationship.REVERSE_DIR
    assert classify_relationship("long", "long", same_symbol=False) is Relationship.CORR_SAME
    assert classify_relationship("short", "long", same_symbol=False) is Relationship.CORR_REVERSE
    assert classify_relationship("LONG", "long", same_symbol=True) is Relationship.SAME_DIR  # 대소문자
    assert classify_relationship("flat", "long", same_symbol=True) is None
    assert classify_relationship("long", "sideways", same_symbol=True) is None


# ── SAME_DIR 행 ───────────────────────────────────────────
def test_same_trend_alive_pyramids():
    assert _r(Relationship.SAME_DIR, TREND_ALIVE) is ManageAction.PYRAMID

def test_same_exhaustion_holds():
    assert _r(Relationship.SAME_DIR, EXHAUSTION) is ManageAction.HOLD

def test_same_proof_ladder_when_conviction_positive():
    assert _r(Relationship.SAME_DIR, PROOF, conviction=0.3) is ManageAction.LADDER_ADD
    assert _r(Relationship.SAME_DIR, PROOF, conviction=-0.1) is ManageAction.HOLD  # C≤0 대기
    assert _r(Relationship.SAME_DIR, SEED, conviction=0.3) is ManageAction.LADDER_ADD

def test_same_loser_blocks_martingale():
    # ⭐ thesis 붕괴 + 동방향 = add 금지(마틴게일 차단) — conviction 높아도 불변
    assert _r(Relationship.SAME_DIR, TREND_ALIVE, structure_intact=False, conviction=0.9) is ManageAction.BLOCK_NEW
    assert _r(Relationship.SAME_DIR, PROOF, structure_intact=False) is ManageAction.BLOCK_NEW


# ── REVERSE_DIR 행 ────────────────────────────────────────
def test_reverse_winner_partial():
    assert _r(Relationship.REVERSE_DIR, TREND_ALIVE) is ManageAction.PARTIAL_REDUCE

def test_reverse_exhaustion_cut_or_reverse():
    # ⚠️ 역신호 강도 = −conviction(position-relative). 강한 역신호 = conviction 음수(포지션 죽어감).
    assert _r(Relationship.REVERSE_DIR, EXHAUSTION, conviction=-0.3) is ManageAction.CUT     # 약한 역신호
    assert _r(Relationship.REVERSE_DIR, EXHAUSTION, conviction=-0.9) is ManageAction.REVERSE  # 강한 역신호(−c≥θ)
    assert _r(Relationship.REVERSE_DIR, EXHAUSTION, conviction=0.9) is ManageAction.CUT       # 롱 강세=REVERSE 안 함(정정)

def test_reverse_proof():
    assert _r(Relationship.REVERSE_DIR, PROOF, conviction=-0.3) is ManageAction.PARTIAL_REDUCE  # 포지션 약화→축소
    assert _r(Relationship.REVERSE_DIR, PROOF, conviction=0.2) is ManageAction.HOLD             # 포지션 생존→유지

def test_reverse_loser_cut_or_reverse():
    # thesis 붕괴 + 역신호 = 컷(확증); 강한 역신호(−c≥θ) → 역진입
    assert _r(Relationship.REVERSE_DIR, PROOF, structure_intact=False, conviction=-0.3) is ManageAction.CUT
    assert _r(Relationship.REVERSE_DIR, PROOF, structure_intact=False, conviction=-0.9) is ManageAction.REVERSE

def test_reverse_conviction_frame_corrected():
    """⭐ quant-reviewer S1 정정 회귀가드: 역신호는 conviction 음수(포지션 thesis 사멸)에서 REVERSE.
    구 버그(롱 강세 c≥θ 일 때 REVERSE)가 재발하면 실패."""
    # 롱 포지션 + 진짜 강한 하락(역신호 강함=c 음수) → REVERSE (뒤집기)
    assert _r(Relationship.REVERSE_DIR, EXHAUSTION, conviction=-0.8) is ManageAction.REVERSE
    # 롱 포지션 + 강세 생존(c 양수) + 약한 역신호 → 절대 REVERSE 아님(승자 뒤집기 방지)
    assert _r(Relationship.REVERSE_DIR, EXHAUSTION, conviction=0.8) is ManageAction.CUT
    assert _r(Relationship.REVERSE_DIR, PROOF, structure_intact=False, conviction=0.8) is ManageAction.CUT


# ── CORR_REVERSE / CORR_SAME 행 ───────────────────────────
def test_corr_reverse():
    assert _r(Relationship.CORR_REVERSE, TREND_ALIVE) is ManageAction.PARTIAL_REDUCE
    assert _r(Relationship.CORR_REVERSE, EXHAUSTION) is ManageAction.PARTIAL_REDUCE
    assert _r(Relationship.CORR_REVERSE, PROOF) is ManageAction.HOLD
    assert _r(Relationship.CORR_REVERSE, PROOF, structure_intact=False) is ManageAction.CUT

def test_corr_same_heat_budget():
    # heat 예산 내 → add, 초과 → 차단
    assert resolve_secondary_signal(Relationship.CORR_SAME, TREND_ALIVE, conviction=0.5,
                                    structure_intact=True, heat_pct=0.02, heat_cap=0.06)[0] is ManageAction.PYRAMID
    assert resolve_secondary_signal(Relationship.CORR_SAME, TREND_ALIVE, conviction=0.5,
                                    structure_intact=True, heat_pct=0.08, heat_cap=0.06)[0] is ManageAction.BLOCK_NEW
    assert resolve_secondary_signal(Relationship.CORR_SAME, PROOF, conviction=0.5,
                                    structure_intact=True, heat_pct=0.02, heat_cap=0.06)[0] is ManageAction.LADDER_ADD
    assert _r(Relationship.CORR_SAME, EXHAUSTION) is ManageAction.HOLD
    assert _r(Relationship.CORR_SAME, PROOF, structure_intact=False) is ManageAction.BLOCK_NEW


# ── 안전/엣지 ─────────────────────────────────────────────
def test_none_relationship_holds():
    assert resolve_secondary_signal(None, TREND_ALIVE, conviction=0.5, structure_intact=True)[0] is ManageAction.HOLD

def test_nan_conviction_safe():
    assert _r(Relationship.SAME_DIR, PROOF, conviction=float("nan")) is ManageAction.HOLD  # NaN→0→C≤0

def test_reverse_theta_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_SECONDARY_REVERSE_CONVICTION_THETA", "0.9")
    # 역신호 강도 0.7(=−conviction) < θ 0.9 → CUT(REVERSE 아님)
    assert _r(Relationship.REVERSE_DIR, EXHAUSTION, conviction=-0.7) is ManageAction.CUT


# ── gather_position_state (scan 시점 상태축 산출 — monitor SSOT 재사용) ──
def test_gather_position_state(monkeypatch):
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.manage.lifecycle_state import TREND_ALIVE, EXHAUSTION, PROOF, SEED

    # compute_r_multiple 격리(R 수학은 breakeven_r 서 별도 검증) — gather/state 로직만 검사
    monkeypatch.setattr("trade.manage.breakeven_r.compute_r_multiple", lambda pos, mk: pos._fav)
    monkeypatch.setenv("CRYPTO_MANAGE_PROOF_R", "0.5")
    monkeypatch.setenv("CRYPTO_MANAGE_GIVEBACK_CAP", "0.5")

    def _pos(side, fav, peak, tp1=False):
        return SimpleNamespace(side=side, _fav=fav, max_favorable_r=peak, tp1_hit=tp1)

    # winner + 추세정렬 + peak 근처 → TREND_ALIVE
    g = ss.gather_position_state(_pos("PositionSide.LONG", 1.2, 1.3), 100.0, trend_bias="bullish")
    assert g["favorable_r"] == 1.2 and g["state"] == TREND_ALIVE and g["trend_aligned"] is True

    # winner + 추세역행 → EXHAUSTION(fav≥proof ∧ 미정렬)
    g = ss.gather_position_state(_pos("PositionSide.LONG", 1.2, 1.3), 100.0, trend_bias="bearish")
    assert g["state"] == EXHAUSTION and g["trend_aligned"] is False

    # 이익 미확보(fav<proof) + grace 밖 → PROOF
    g = ss.gather_position_state(_pos("PositionSide.LONG", 0.1, 0.1), 100.0, trend_bias="bullish")
    assert g["state"] == PROOF

    # grace 내 → SEED
    g = ss.gather_position_state(_pos("PositionSide.LONG", 0.1, 0.1), 100.0, trend_bias=None, within_grace=True)
    assert g["state"] == SEED

    # short 방향: bearish=aligned
    g = ss.gather_position_state(_pos("PositionSide.SHORT", 1.2, 1.3), 100.0, trend_bias="bearish")
    assert g["trend_aligned"] is True and g["state"] == TREND_ALIVE
    # trend_bias 미상 → aligned None(classify_state 가 None 허용)
    g = ss.gather_position_state(_pos("PositionSide.LONG", 1.2, 1.3), 100.0, trend_bias=None)
    assert g["trend_aligned"] is None


# ── gather_conviction (conviction_from_candles SSOT 재사용) ──
def test_gather_conviction(monkeypatch):
    import trade.manage.secondary_signal as ss
    from trade.manage.manage_conviction import ManageConviction

    # SSOT 격리 — conviction_from_candles 반환 제어
    def _fake(*, candles, atr, is_long):
        return ManageConviction(0.4, 2, {"momentum": 0.5, "structure": 0.3}, "weighted")
    monkeypatch.setattr("trade.manage.manage_conviction.conviction_from_candles", _fake)
    monkeypatch.delenv("CRYPTO_SECONDARY_STRUCTURE_BROKEN_THETA", raising=False)  # default -0.2

    g = ss.gather_conviction([], 2.0, True)
    assert g["conviction"] == 0.4 and g["structure_intact"] is True  # struct 0.3 ≥ -0.2

    # 구조 factor 깊은 음 → broken
    def _broken(*, candles, atr, is_long):
        return ManageConviction(-0.5, 2, {"momentum": -0.3, "structure": -0.7}, "weighted")
    monkeypatch.setattr("trade.manage.manage_conviction.conviction_from_candles", _broken)
    g = ss.gather_conviction([], 2.0, True)
    assert g["structure_intact"] is False  # -0.7 < -0.2

    # 구조 factor 부재 → intact(보수)
    def _nostruct(*, candles, atr, is_long):
        return ManageConviction(0.2, 1, {"momentum": 0.2}, "weighted")
    monkeypatch.setattr("trade.manage.manage_conviction.conviction_from_candles", _nostruct)
    g = ss.gather_conviction([], 2.0, True)
    assert g["structure_intact"] is True and g["structure_factor"] is None


def test_resolve_for_new_signal_orchestration(monkeypatch):
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.manage.manage_conviction import ManageConviction

    monkeypatch.setattr("trade.manage.breakeven_r.compute_r_multiple", lambda pos, mk: 1.2)  # winner
    monkeypatch.setattr("trade.manage.manage_conviction.conviction_from_candles",
                        lambda **kw: ManageConviction(0.5, 2, {"structure": 0.4}, "weighted"))
    monkeypatch.setenv("CRYPTO_MANAGE_PROOF_R", "0.5")
    monkeypatch.setenv("CRYPTO_MANAGE_GIVEBACK_CAP", "0.5")

    pos = SimpleNamespace(side="PositionSide.LONG", max_favorable_r=1.3, tp1_hit=False)
    # 동방향 신규 신호 + winner + 추세정렬(TREND_ALIVE) → PYRAMID
    sig_same = SimpleNamespace(side="long")
    action, reason, ctx = ss.resolve_for_new_signal(
        pos, 100.0, sig_same, candles=[], atr=2.0, trend_bias="bullish", same_symbol=True)
    assert action is ss.ManageAction.PYRAMID
    assert ctx["state"] and ctx["relationship"] == "SAME_DIR" and ctx["favorable_r"] == 1.2

    # 역방향 신규 신호 + winner + trend_alive → PARTIAL_REDUCE
    sig_rev = SimpleNamespace(side="short")
    action, _, _ = ss.resolve_for_new_signal(
        pos, 100.0, sig_rev, candles=[], atr=2.0, trend_bias="bullish", same_symbol=True)
    assert action is ss.ManageAction.PARTIAL_REDUCE


# ── execute_manage_action (7액션 → 주문 매핑, mock 발주) ──
def test_execute_manage_action(monkeypatch):
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.execute.base import OrderSide, PositionSide

    captured = []
    def _fake_submit(broker, risk_engine, req, mark):
        captured.append(req)
        return SimpleNamespace(status="FILLED", fill=SimpleNamespace(realized_pnl=0.0))
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate", _fake_submit)
    monkeypatch.delenv("CRYPTO_SECONDARY_PARTIAL_REDUCE_FRAC", raising=False)  # 0.5
    monkeypatch.delenv("CRYPTO_SECONDARY_ADD_FRAC_MAX", raising=False)         # 0.5

    def _pos():
        return SimpleNamespace(symbol="BTCUSDT", side=PositionSide.LONG, quantity=10.0, leverage=5)

    def _run(action, **kw):
        captured.clear()
        return ss.execute_manage_action(None, None, _pos(), action, mark=100.0, **kw)

    # CUT = 전량 청산(SELL reduce_only) · proceed_to_open False
    o = _run(ss.ManageAction.CUT)
    assert len(captured) == 1 and captured[0].side == OrderSide.SELL
    assert captured[0].reduce_only is True and captured[0].quantity == 10.0
    assert o["proceed_to_open"] is False

    # REVERSE = 전량 청산 + proceed_to_open True(청산 후 역진입)
    o = _run(ss.ManageAction.REVERSE)
    assert captured[0].quantity == 10.0 and captured[0].reduce_only is True
    assert o["proceed_to_open"] is True

    # PARTIAL_REDUCE = 50% 청산(reduce_only)
    o = _run(ss.ManageAction.PARTIAL_REDUCE)
    assert captured[0].side == OrderSide.SELL and captured[0].quantity == 5.0 and captured[0].reduce_only is True

    # PYRAMID = add(BUY, conviction 비례, reduce_only False). conviction 1.0 → 10×0.5×1.0=5.0
    o = _run(ss.ManageAction.PYRAMID, conviction=1.0)
    assert captured[0].side == OrderSide.BUY and captured[0].quantity == 5.0 and captured[0].reduce_only is False

    # PYRAMID conviction 0.4 → 10×0.5×0.4=2.0 (anti-martingale: add<기존)
    o = _run(ss.ManageAction.PYRAMID, conviction=0.4)
    assert captured[0].quantity == 2.0 and captured[0].quantity < 10.0

    # HOLD/BLOCK_NEW = 무주문
    assert _run(ss.ManageAction.HOLD)["submitted"] == [] and len(captured) == 0
    assert _run(ss.ManageAction.BLOCK_NEW)["submitted"] == [] and len(captured) == 0

    # position None + REVERSE → proceed True(열 것), 무주문
    captured.clear()
    o = ss.execute_manage_action(None, None, None, ss.ManageAction.REVERSE, mark=100.0)
    assert o["proceed_to_open"] is True and len(captured) == 0


def test_execute_short_position_sides(monkeypatch):
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.execute.base import OrderSide, PositionSide
    captured = []
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate",
                        lambda b, r, req, m: captured.append(req) or SimpleNamespace(status="FILLED", fill=None))
    pos = SimpleNamespace(symbol="ETHUSDT", side=PositionSide.SHORT, quantity=8.0, leverage=3)
    # SHORT: close=BUY reduce_only · add=SELL
    ss.execute_manage_action(None, None, pos, ss.ManageAction.CUT, mark=50.0)
    assert captured[0].side == OrderSide.BUY and captured[0].reduce_only is True
    captured.clear()
    ss.execute_manage_action(None, None, pos, ss.ManageAction.PYRAMID, mark=50.0, conviction=1.0)
    assert captured[0].side == OrderSide.SELL and captured[0].reduce_only is False


def test_reverse_requires_close_fill(monkeypatch):
    """REVERSE: 청산이 pending(미체결)이면 proceed_to_open=False → 역진입 금지(reverse_exit 안전 동형)."""
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.execute.base import PositionSide

    # 청산 주문이 NEW(pending, fill 없음) 반환 → order_has_fill False
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate",
                        lambda b, r, req, m: SimpleNamespace(status="NEW", fill=None))
    pos = SimpleNamespace(symbol="BTCUSDT", side=PositionSide.LONG, quantity=10.0, leverage=5)
    o = ss.execute_manage_action(None, None, pos, ss.ManageAction.REVERSE, mark=100.0)
    assert o["close_filled"] is False and o["proceed_to_open"] is False   # pending → 역진입 금지


# ── 봉합②⑤ (2-lens): 청산 손실피드 + pyramid 레그 cap ──
def test_close_feeds_kill_switch(monkeypatch):
    """봉합②: CUT/PARTIAL/REVERSE 청산 체결 시 risk_engine.record_trade_result(pnl) 호출(kill_switch 손실피드)."""
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.execute.base import PositionSide

    recorded = []
    class _RE:
        def record_trade_result(self, pnl): recorded.append(pnl)
    # 청산 체결 -12.5 pnl
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate",
                        lambda b, r, req, m: SimpleNamespace(status="FILLED",
                                                             fill=SimpleNamespace(realized_pnl=-12.5)))
    pos = SimpleNamespace(symbol="BTCUSDT", side=PositionSide.LONG, quantity=10.0, leverage=5, pyramid_legs=0)
    o = ss.execute_manage_action(None, _RE(), pos, ss.ManageAction.CUT, mark=100.0)
    assert recorded == [-12.5] and o["recorded_pnl"] == -12.5   # kill_switch 에 손실 반영

    # PARTIAL 도 피드
    recorded.clear()
    ss.execute_manage_action(None, _RE(), pos, ss.ManageAction.PARTIAL_REDUCE, mark=100.0)
    assert recorded == [-12.5]

    # add(PYRAMID)는 청산 아님 → record 없음
    recorded.clear()
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate",
                        lambda b, r, req, m: SimpleNamespace(status="FILLED", fill=SimpleNamespace(realized_pnl=0.0)))
    ss.execute_manage_action(None, _RE(), pos, ss.ManageAction.PYRAMID, mark=100.0, conviction=1.0)
    assert recorded == []


def test_pyramid_max_legs_cap(monkeypatch):
    """봉합⑤: pyramid_legs≥max_pyramid_legs 면 add 차단(무한 stacking 방지)."""
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.execute.base import PositionSide

    submitted = []
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate",
                        lambda b, r, req, m: submitted.append(req) or SimpleNamespace(status="FILLED", fill=None))
    monkeypatch.delenv("CRYPTO_SECONDARY_MAX_PYRAMID_LEGS", raising=False)  # default 3

    # 레그 3 도달 → add 차단
    pos3 = SimpleNamespace(symbol="BTCUSDT", side=PositionSide.LONG, quantity=10.0, leverage=5, pyramid_legs=3)
    o = ss.execute_manage_action(None, None, pos3, ss.ManageAction.PYRAMID, mark=100.0, conviction=1.0)
    assert o["submitted"] == [] and o.get("add_blocked") == "max_legs" and len(submitted) == 0

    # 레그 1 → add 허용 + **pyramid_legs 증가**(재검증 S1: cross-cycle cap 작동)
    submitted.clear()
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate",
                        lambda b, r, req, m: submitted.append(req) or SimpleNamespace(
                            status="FILLED", fill=SimpleNamespace(realized_pnl=0.0)))
    pos1 = SimpleNamespace(symbol="BTCUSDT", side=PositionSide.LONG, quantity=10.0, leverage=5, pyramid_legs=1)
    o = ss.execute_manage_action(None, None, pos1, ss.ManageAction.PYRAMID, mark=100.0, conviction=1.0)
    assert len(submitted) == 1 and pos1.pyramid_legs == 2 and o["pyramid_legs"] == 2   # 체결→레그 증가


def test_pyramid_cross_cycle_cap(monkeypatch):
    """재검증 S1 회귀가드: 같은 포지션에 반복 add 하면 pyramid_legs 누적→max_legs 에서 차단(무한 stacking 방지)."""
    from types import SimpleNamespace
    import trade.manage.secondary_signal as ss
    from trade.execute.base import PositionSide
    n = []
    monkeypatch.setattr("trade.execute.risk_submit.submit_order_with_risk_gate",
                        lambda b, r, req, m: n.append(1) or SimpleNamespace(
                            status="FILLED", fill=SimpleNamespace(realized_pnl=0.0)))
    monkeypatch.setenv("CRYPTO_SECONDARY_MAX_PYRAMID_LEGS", "3")
    pos = SimpleNamespace(symbol="BTCUSDT", side=PositionSide.LONG, quantity=10.0, leverage=5, pyramid_legs=0)
    # 반복 발화: legs 0→1→2→3, 4번째는 cap(3) 도달로 차단
    outs = [ss.execute_manage_action(None, None, pos, ss.ManageAction.PYRAMID, mark=100.0, conviction=1.0)
            for _ in range(5)]
    assert len(n) == 3               # 3회만 체결(4·5번째 차단)
    assert pos.pyramid_legs == 3
    assert outs[3].get("add_blocked") == "max_legs" and outs[4].get("add_blocked") == "max_legs"


# ── 에피소드 1회 제한 (라이브 churn 방지, 2026-07-20 실사고 근본수정) ──────────────
from trade.manage.secondary_signal import (  # noqa: E402
    episode_should_fire, mark_episode_fired, episode_signature,
)


def _episode_pos():
    """position stub — 임의 속성 setattr 허용(런타임 Position 과 동형)."""
    from types import SimpleNamespace
    return SimpleNamespace()


def test_episode_repeat_capped_to_one():
    """⭐ FILUSDT 9연발 churn 재현 가드: 동일 (state·rel·PARTIAL_REDUCE) 서명이 10틱 지속돼도
    실발화(체결)는 최초 1회뿐. 이 테스트가 실패하면 dust 갈이 churn 재발."""
    pos = _episode_pos()
    fires = 0
    for _ in range(10):
        if episode_should_fire(pos, ManageAction.PARTIAL_REDUCE, state=PROOF, relationship="REVERSE_DIR"):
            fires += 1
            mark_episode_fired(pos, ManageAction.PARTIAL_REDUCE, state=PROOF, relationship="REVERSE_DIR")
    assert fires == 1


def test_episode_reallow_after_condition_change():
    """'조건 소멸 후 재성립 시에만 재허용' — 다른 order-action 이 사이에 발화하면 원 조건 재성립 시 재허용."""
    pos = _episode_pos()
    sig = dict(state=PROOF, relationship="REVERSE_DIR")
    assert episode_should_fire(pos, ManageAction.PARTIAL_REDUCE, **sig)
    mark_episode_fired(pos, ManageAction.PARTIAL_REDUCE, **sig)
    assert not episode_should_fire(pos, ManageAction.PARTIAL_REDUCE, **sig)   # 동일 서명 지속 → 차단
    # 조건 변화(state=TREND_ALIVE) → 발화 + 서명 갱신
    assert episode_should_fire(pos, ManageAction.PARTIAL_REDUCE, state=TREND_ALIVE, relationship="REVERSE_DIR")
    mark_episode_fired(pos, ManageAction.PARTIAL_REDUCE, state=TREND_ALIVE, relationship="REVERSE_DIR")
    # 원 서명 재성립 → 재허용(최신 서명 TREND_ALIVE 와 달라짐)
    assert episode_should_fire(pos, ManageAction.PARTIAL_REDUCE, **sig)


def test_episode_holds_always_fire_and_not_marked():
    """HOLD/BLOCK_NEW=무주문 → 항상 통과 + 서명 미기록(게이트 무의미 대상 제외)."""
    pos = _episode_pos()
    for act in (ManageAction.HOLD, ManageAction.BLOCK_NEW):
        assert episode_should_fire(pos, act, state=PROOF, relationship="SAME_DIR")
        mark_episode_fired(pos, act, state=PROOF, relationship="SAME_DIR")
    assert not hasattr(pos, "_sec_last_action_sig")   # no-op 은 서명 기록 안 함


def test_episode_all_order_actions_gated():
    """§3-K: PARTIAL_REDUCE 뿐 아니라 CUT·REVERSE·PYRAMID·LADDER_ADD 전 order-action 동일 게이트."""
    for act in (ManageAction.CUT, ManageAction.REVERSE, ManageAction.PYRAMID, ManageAction.LADDER_ADD):
        pos = _episode_pos()
        assert episode_should_fire(pos, act, state=TREND_ALIVE, relationship="SAME_DIR")
        mark_episode_fired(pos, act, state=TREND_ALIVE, relationship="SAME_DIR")
        assert not episode_should_fire(pos, act, state=TREND_ALIVE, relationship="SAME_DIR")


def test_episode_signature_excludes_conviction_and_no_cross_leak():
    """서명 = (state·rel·action)만 — conviction 미세 변동이 dedup 무력화 못 함 + 포지션 간 누수 0."""
    assert (episode_signature(PROOF, "SAME_DIR", ManageAction.LADDER_ADD)
            == episode_signature(PROOF, "SAME_DIR", ManageAction.LADDER_ADD))
    p1, p2 = _episode_pos(), _episode_pos()
    mark_episode_fired(p1, ManageAction.PARTIAL_REDUCE, state=PROOF, relationship="REVERSE_DIR")
    assert episode_should_fire(p2, ManageAction.PARTIAL_REDUCE, state=PROOF, relationship="REVERSE_DIR")


# ── §2-D 청산 알림 (2026-07-20 실사고: 침묵 경로 배선 — 에피소드당 1회) ──────────
def test_notify_secondary_close_sends():
    from types import SimpleNamespace
    from bot_app.scan_helpers import _notify_secondary_close
    from trade.execute.base import PositionSide

    sent = []
    bot = SimpleNamespace(send=lambda text: sent.append(text))
    pos = SimpleNamespace(side=PositionSide.LONG)
    fill = SimpleNamespace(quantity=800.5, price=2.345, realized_pnl=-1.23)
    _notify_secondary_close(bot, symbol="FILUSDT", position=pos, action=ManageAction.PARTIAL_REDUCE,
                            fill=fill, mark=2.34, reason="reverse+proof→부분청산")
    assert len(sent) == 1
    assert "FILUSDT" in sent[0] and "부분청산" in sent[0]


def test_notify_secondary_close_failsafe():
    """bot 부재 / fill 부재 / send 예외 → 무발신·무예외(청산 회계 무영향)."""
    from types import SimpleNamespace
    from bot_app.scan_helpers import _notify_secondary_close
    from trade.execute.base import PositionSide

    # bot None → 조용히 반환
    _notify_secondary_close(None, symbol="X", position=None, action=ManageAction.CUT,
                            fill=object(), mark=1.0, reason="")
    # fill None → 조용히 반환
    _notify_secondary_close(object(), symbol="X", position=None, action=ManageAction.CUT,
                            fill=None, mark=1.0, reason="")
    # send 예외 → 삼켜짐(예외 전파 안 함)
    def _boom(text):
        raise RuntimeError("telegram down")
    bot = SimpleNamespace(send=_boom)
    pos = SimpleNamespace(side=PositionSide.SHORT)
    fill = SimpleNamespace(quantity=1.0, price=1.0, realized_pnl=0.0)
    _notify_secondary_close(bot, symbol="X", position=pos, action=ManageAction.CUT,
                            fill=fill, mark=1.0, reason="")   # 예외 안 나면 통과
