"""IMP-284 MVP③-A — 순수 LadderPlan 생성기 테스트."""
from __future__ import annotations

import pytest

from trade.execute.ladder_plan import (
    LadderLeg,
    LadderPlan,
    build_ladder_plan,
    is_ladder_eligible,
    scale_ladder_plan_to_abs_notional,
)
from trade.strategy.engines.trend_pullback import TradeSignal


def _sig(engine="FibonacciPullback", side="long", entry=100.0, take_profit_1=None, trade_style="swing"):
    # §b/B3 게이트 추가(2026-06-29): 평단 RR≥1 통과하도록 TP 를 side-방향 현실값으로(기존 고정 101.0
    # 은 long RR=0.5·short 역방향 = 비현실 fixture → 게이트 정당차단). leg2 placement/qty 는 tp 무관.
    # 2026-07-07: ladder 자격이 style 기준(day/swing)으로 바뀌어 fixture 기본 trade_style="swing".
    if take_profit_1 is None:
        take_profit_1 = entry * 1.05 if str(side).lower() == "long" else entry * 0.95
    tp2 = entry * 1.08 if str(side).lower() == "long" else entry * 0.92
    return TradeSignal(symbol="BTCUSDT", side=side, entry_price=entry, stop_loss=99.0,
                       take_profit_1=take_profit_1, take_profit_2=tp2, reason="t",
                       engine_name=engine, trade_style=trade_style)


@pytest.fixture(autouse=True)
def _ladder_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_LADDER_STYLES", raising=False)  # 기본 LADDER_STYLES(day/swing) 사용
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_RISK_FRACTION", "0.33")
    monkeypatch.setenv("CRYPTO_LADDER_LEG_WEIGHTS", "0.5,0.5")
    # IMP-324: 구조 leg2(피보/스윙) 가 기본. 캔들 없는 기존 fixed-fraction 테스트는
    # fallback 명시 허용으로 leg2=fraction 검증(구조후보 있으면 priority 상 구조가 우선).
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "1")


def test_disabled_by_default(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "0")
    assert is_ladder_eligible("swing") is False
    p = build_ladder_plan(signal=_sig(), structural_sl=98.0, equity=10000, risk_pct=0.01,
                          combined_mult=1.0)
    assert not p.eligible and p.reason == "ladder_disabled"


def test_scalp_style_not_eligible():
    # scalp 단독(scale_in 없음) = 1차 단발. OWNER scale_in 은 별도 테스트.
    assert is_ladder_eligible("scalp") is False
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", trade_style="scalp"),
                          structural_sl=98.0, equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert not p.eligible and p.reason == "style_not_eligible"


def test_scalp_scale_in_owner_a3_eligible():
    """OWNER A3: leg_policy=scale_in 이면 scalp 도 2-leg ladder · enter2 도면 우선."""
    assert is_ladder_eligible("scalp", leg_policy="scale_in") is True
    import dataclasses
    sig = _sig(engine="ZoneScenario", trade_style="scalp", entry=100.0)
    sig = dataclasses.replace(
        sig, leg_policy="scale_in", setup_conditions={"enter2": 99.2},
    )
    p = build_ladder_plan(signal=sig, structural_sl=98.0, equity=10000, risk_pct=0.01,
                          combined_mult=1.0)
    assert p.eligible and len(p.legs) == 2
    assert p.legs[1].entry_price == pytest.approx(99.2)


def test_day_and_swing_styles_eligible():
    # 단타(day)·스윙(swing) 둘 다 2차진입 자격 — 엔진 이름 무관.
    assert is_ladder_eligible("day") is True
    assert is_ladder_eligible("swing") is True
    p = build_ladder_plan(signal=_sig(engine="Breakdown", trade_style="day"), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert p.eligible and len(p.legs) == 2


def test_meanrev_engine_builds_2leg():
    # 캔들 없음 + ALLOW_FIXED_FALLBACK(fixture) → leg2=fixed fraction (구조후보 없을 때).
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert p.eligible and len(p.legs) == 2
    # leg2 = 100 - (100-98)*0.33 = 99.34 (fixed_fraction fallback, 눌림 지정가)
    assert p.legs[1].entry_price == pytest.approx(99.34)
    assert p.legs[0].kind == "leg1" and p.legs[1].kind == "leg2"
    # 핵심 불변식: 풀체결 총 risk == budget (= 10000*0.01*1.0 = 100)
    assert p.total_risk == pytest.approx(100.0)
    assert p.budget == pytest.approx(100.0)
    # §b/B2 decreasing 테이퍼(2026-06-29): leg1 비중 ≥ leg2 비중(증가형 금지). 구 assert(leg2 qty>leg1)
    # 는 균등 weight 부산물이라 폐기 — decreasing 에선 weight 대소가 불변식.
    assert p.legs[0].weight >= p.legs[1].weight


def test_blended_rr_gate_rejects_bad_addition():
    # §b/B3: leg2 추가 후 평단 RR<1(tp 너무 가까움) → 2-leg 무효화(_no, 단일진입 fallback).
    # entry=100 sl=98 tp=100.5 → 평단~99.6, RR=(100.5-99.6)/(99.6-98)≈0.56 < RR_abs_min(1.0).
    p = build_ladder_plan(signal=_sig(entry=100.0, take_profit_1=100.5), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert not p.eligible
    assert p.reason.startswith("blended_gate:blended_rr_low")


def test_blended_rr_gate_allows_good_addition():
    # §b/B3: 평단 RR≥1(tp 충분) → 2-leg 유지(나쁜 추가만 막음, 좋은 추가는 통과).
    p = build_ladder_plan(signal=_sig(entry=100.0, take_profit_1=108.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert p.eligible and len(p.legs) == 2


def test_static_leg_weights_decreasing_default(monkeypatch):
    # §b/B2: 동적 weights OFF → 정적 fallback default 0.6,0.4(decreasing, leg1≥leg2).
    monkeypatch.setenv("CRYPTO_LADDER_DYNAMIC_WEIGHTS", "0")
    monkeypatch.delenv("CRYPTO_LADDER_LEG_WEIGHTS", raising=False)
    from trade.execute.ladder_plan import _leg_weights
    w1, w2 = _leg_weights()
    assert w1 == pytest.approx(0.6) and w2 == pytest.approx(0.4)
    # env 로 증가형(leg2>leg1) 줘도 swap 으로 decreasing 강제.
    monkeypatch.setenv("CRYPTO_LADDER_LEG_WEIGHTS", "0.3,0.7")
    w1b, w2b = _leg_weights()
    assert w1b >= w2b


def test_risk_budget_cap_clamps_boosted_ladder():
    # W2-S9 S1: combined_mult>1.0(consensus 부스트)로 부풀린 총 leg risk 가 per-trade cap 을 넘지 못하게
    #   build_ladder_plan 이 clamp 위임 — Σ(qty_i×|entry_i−sl|) ≤ cap(단일주문 경로와 동일 불변식).
    cap = 100.0   # equity×risk_pct×sym_mult = 10000×0.01×1.0
    _kw = dict(signal=_sig(entry=100.0, take_profit_1=108.0), structural_sl=98.0,
               equity=10000, risk_pct=0.01, combined_mult=1.5)
    p_uncapped = build_ladder_plan(**_kw)
    assert p_uncapped.eligible and p_uncapped.total_risk == pytest.approx(1.5 * cap)  # 구 거동=초과
    p_capped = build_ladder_plan(**_kw, risk_budget_cap=cap)
    assert p_capped.eligible and len(p_capped.legs) == 2
    assert p_capped.total_risk <= cap + 1e-6                     # 수정 후 = cap 이내
    assert p_capped.total_risk == pytest.approx(cap)


def test_blended_noise_gate_rejects_avg_pinned_to_sl(monkeypatch):
    # §b/B4: leg2 가 SL 바로 위 → 평단이 SL 노이즈권 → RR 은 높아도(B3 통과) B4 가 reject.
    # leg2_placement 거리가드 해제 + RISK_FRACTION 0.97(leg2≈SL+0.06) 로 평단을 SL 에 핀.
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_RISK_FRACTION", "0.97")
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_MIN_SL_GAP_R", "0.0")
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_MIN_ENTRY_GAP_R", "0.0")
    p = build_ladder_plan(signal=_sig(entry=100.0, take_profit_1=110.0),  # RR 매우 높음 → B3 통과
                          structural_sl=98.0, equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert not p.eligible
    assert "avg_sl_noise" in p.reason


def test_blended_noise_gate_runs_without_tp(monkeypatch):
    # §b/B4 는 TP 없어도 작동(B3 와 분리). TP=0 → B3 skip 이지만 B4 가 평단-SL 핀을 잡아야 함.
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_RISK_FRACTION", "0.97")
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_MIN_SL_GAP_R", "0.0")
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_MIN_ENTRY_GAP_R", "0.0")
    p = build_ladder_plan(signal=_sig(entry=100.0, take_profit_1=0.0),  # TP 없음 → B3 skip
                          structural_sl=98.0, equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert not p.eligible
    assert "avg_sl_noise" in p.reason


def test_short_side_leg2_above():
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", side="short", entry=100.0),
                          structural_sl=102.0, equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert p.eligible
    # 숏 leg2 = 100 + (102-100)*0.33 = 100.66
    assert p.legs[1].entry_price == pytest.approx(100.66)
    assert p.total_risk == pytest.approx(100.0)


def test_sl_wrong_side_rejected():
    # 롱인데 structural_sl 이 entry 위 → 무효
    p = build_ladder_plan(signal=_sig(side="long", entry=100.0), structural_sl=101.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    assert not p.eligible and p.reason == "sl_wrong_side"


def test_env_style_override(monkeypatch):
    # CRYPTO_LADDER_STYLES override — 기본 {day,swing} 를 임의 style 집합으로 대체.
    monkeypatch.setenv("CRYPTO_LADDER_STYLES", "scalp")
    assert is_ladder_eligible("scalp") is True
    assert is_ladder_eligible("swing") is False  # override 로 기본목록(day/swing) 대체됨


def test_leg2_fraction_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_RISK_FRACTION", "0.5")
    p = build_ladder_plan(signal=_sig(entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0)
    # leg2 = 100 - 2*0.5 = 99.0
    assert p.legs[1].entry_price == pytest.approx(99.0)


# ─── MVP③-B: executor 관찰 배선 parity (주문 무변경) ──────────────────────

def _exec_report(tmp_path, ladder_on, monkeypatch, tag):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "1" if ladder_on else "0")
    from config.settings import Settings
    from trade.entry.executor import Executor
    from trade.execute.paper_broker import PaperBroker
    from trade.risk.risk_engine import RiskContext, RiskEngine
    settings = Settings(paper_order_log=tmp_path / f"o_{tag}.jsonl").validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.0})
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=98.0,
                      take_profit_1=104.0, take_profit_2=106.0, reason="t",
                      engine_name="FibonacciPullback", analysis_score=85)
    return ex.execute_signal(sig, ctx)


def test_executor_ladder_observe_is_parity(tmp_path, monkeypatch):
    """ladder ON(관찰) vs OFF → 동일 status (관찰배선이 주문/사이징 무변경 = parity)."""
    r_off = _exec_report(tmp_path, False, monkeypatch, "off")
    r_on = _exec_report(tmp_path, True, monkeypatch, "on")
    assert r_on.status == r_off.status  # 관찰은 체결 결과를 바꾸지 않음
    assert "ladder" not in (r_on.reason or "").lower()  # ladder 가 차단/간섭 안 함


# ─── IMP-324: leg2 = 구조 지지선(피보/스윙) 배선 ───────────────────────────────

class _Candle:
    def __init__(self, h, l, c):
        self.high = h; self.low = l; self.close = c


class _FL:
    def __init__(self, direction, levels):
        self.direction = direction; self.levels = levels
        self.swing_low = 90.0; self.swing_high = 110.0


def test_leg2_uses_structural_fib_when_candles_present(monkeypatch):
    """구조 후보(피보 골든포켓) 존재 → leg2 = 피보 레벨(고정 0.33 아님). priority 상 구조 우선."""
    import trade.levels.sources.fib as fib
    # uptrend 골든포켓 0.618=99.34? 명확히 구분되게 0.618=99.0(불변식 통과), 0.5=99.6
    monkeypatch.setattr(fib, "detect_fib_levels", lambda *a, **k: _FL("uptrend", {0.5: 99.6, 0.618: 99.0}))
    candles = tuple(_Candle(100, 100, 100) for _ in range(60))
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0, candles_1h=candles)
    assert p.eligible
    # leg2 = 피보 0.618 = 99.0 (fixed_fraction 99.34 아님 = 구조 우선 확인)
    assert p.legs[1].entry_price == pytest.approx(99.0)
    assert p.leg2_placement.selected.strategy == "fib_golden_pocket"
    assert p.total_risk == pytest.approx(100.0)   # risk budget 불변식 유지


def test_no_structural_and_no_fallback_single_leg(monkeypatch):
    """구조 후보 없음(캔들 없음) + fixed fallback OFF → eligible=False(single-leg)."""
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "0")
    p = build_ladder_plan(signal=_sig(engine="FibonacciPullback", entry=100.0), structural_sl=98.0,
                          equity=10000, risk_pct=0.01, combined_mult=1.0, candles_1h=())
    assert not p.eligible
    assert p.reason.startswith("leg2_placement:")


def test_scale_ladder_plan_to_abs_notional_joint_reserve():
    """leg1+leg2 합산 notional > equity×abs → 비율 유지하며 공동 축소 (2차 잔량 고아 방지)."""
    plan = LadderPlan(
        eligible=True,
        reason="ok",
        engine="Scalp3m",
        side="long",
        structural_sl=1.1028,
        legs=(
            LadderLeg("leg1", 1.1103, 3936.735, 0.62, 61.44),
            LadderLeg("leg2", 1.10822, 3267.986, 0.38, 36.90),
        ),
        total_qty=7204.721,
        total_risk=98.34,
        budget=98.34,
    )
    # 실측 XRP 형상: cash≈4915, abs=0.5 → cap≈2457. 축소 전 total notional ≫ cap.
    scaled = scale_ladder_plan_to_abs_notional(
        plan, equity=4915.64, max_abs_notional_pct=0.5,
    )
    assert scaled.eligible
    n1 = scaled.legs[0].qty * scaled.legs[0].entry_price
    n2 = scaled.legs[1].qty * scaled.legs[1].entry_price
    cap = 4915.64 * 0.5
    assert n1 + n2 <= cap + 1e-6
    # 비중 유지(±1%)
    r0 = plan.legs[0].qty / plan.legs[1].qty
    r1 = scaled.legs[0].qty / scaled.legs[1].qty
    assert abs(r0 - r1) / r0 < 0.01
    # 2차가 의미 있는 크기 (cap 의 20% 이상 notional)
    assert n2 >= cap * 0.20
    # no-op when already under cap
    small = scale_ladder_plan_to_abs_notional(
        plan, equity=1_000_000.0, max_abs_notional_pct=0.5,
    )
    assert small.legs[0].qty == pytest.approx(plan.legs[0].qty)
