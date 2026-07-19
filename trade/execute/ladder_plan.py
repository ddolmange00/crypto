"""engine/execute/execution/ladder_plan.py — IMP-284 (MVP slice ③-A) 분할진입 plan 생성기 (순수).

2-leg 지정가 분할진입의 **계획 layer** — 주문/상태변경 X, 순수 계산.
`leg_risk_budget.allocate_leg_risk()`(MVP②) + 구조 SL(MVP①)을 조합해 leg1/leg2 entry·qty 산출.

⚠️ **실제 leg2 지정가 제출/추적은 본 모듈 책임 아님**(MVP③-C lifecycle). 현재 repo 에는 pending
open-order reconcile 가 없어 leg2 GTC LIMIT 을 제출하고 "나중 체결"을 기대하면 S1(GPT 검증).
본 모듈은 plan 만 만들고, 집행은 후속 슬라이스가 담당.

자격(대표님 2026-07-07): **trade_style 기준** — day·swing 은 2-leg 필수, scalp 은 단발.
구 "스윙 엔진 화이트리스트"(엔진 이름) 폐기. env CRYPTO_LADDER_STYLES override.

leg2 가격(IMP-324): `leg2_placement.select_leg2_placement` 위임 — **구조 지지선**(피보 골든포켓/
스윙 저고점) 우선. day·swing 은 2차 필수이므로 구조 후보 없으면 **고정 fraction fallback 으로
leg2 보장**(CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK default ON, 2026-07-07 — 구 reject→single-leg 폐기).
flag `CRYPTO_LADDER_ENTRY_ENABLED`(default ON — explicit OFF is rollback/diagnostic).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from trade.execute.leg_risk_budget import allocate_leg_risk

# 2차진입(leg2) 자격 = **trade_style 기준**(대표님 2026-07-07 결정): day·swing 은 2차진입 필수,
# scalp 은 1차 단발. 구 IMP-324 "진짜 스윙 엔진 화이트리스트"(엔진 이름 기준·스윙 한정)는 폐기 —
# 엔진이 아니라 style 이 leg 수를 결정한다(단타도 2-leg). env CRYPTO_LADDER_STYLES 로 override.
LADDER_STYLES = frozenset({"day", "swing"})


def is_ladder_enabled() -> bool:
    return os.getenv("CRYPTO_LADDER_ENTRY_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")


def is_ladder_execute_enabled() -> bool:
    """IMP-284 ③-C Slice6: leg1/leg2 **실발주** 게이트. default ON(2026-07-02 도리 집행 — 아래 반환값 "1").

    ON 시 적격 엔진 진입을 leg1(MARKET, plan.legs[0].qty) + leg2(post-only LIMIT, 구조지지선)로
    분할. binance_virtual + pending maker lifecycle ON + trade_logger 존재가 추가 전제(executor
    preflight — paper/미연결은 leg2 resting 불가). is_ladder_enabled 도 함께 ON 이어야 plan 생성됨.
    """
    # default ON (2026-07-02 도리 집행: 검증완료 기능=ON, OFF=정비용 rollback)
    return os.getenv("CRYPTO_LADDER_EXECUTE_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")


def _ladder_styles() -> frozenset:
    raw = os.getenv("CRYPTO_LADDER_STYLES", "").strip()
    if not raw:
        return LADDER_STYLES
    return frozenset(s.strip().lower() for s in raw.split(",") if s.strip())


def _blended_noise_k() -> float:
    """§b/B4: 평단-after-add noise 거리 배수 k(≥1). 평단이 SL 노이즈권(k×min_sl_pct) 안이면 추가 무효.

    default 1.0(noise floor 와 동일 거리). Stage-2 cohort 튜닝 대상. 비정상/<1 → 1.0 폴백.
    """
    raw = os.getenv("CRYPTO_LADDER_BLENDED_NOISE_K", "1.0")
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 1.0
    return v if (math.isfinite(v) and v >= 1.0) else 1.0


def _leg_weights() -> Tuple[float, float]:
    # §b/B2 decreasing 테이퍼(2026-06-29): 동적 weights OFF 시 정적 fallback. default 0.6,0.4(leg1 큼,
    # 설계 prior [0.6,0.4]) — 구 0.5,0.5 균등에서 decreasing 으로. env 로 leg2>leg1 줘도 아래에서
    # leg1≥leg2 로 정렬(증가형 금지 불변식 — 동적경로 cap 0.50 과 동일 방식고정).
    raw = os.getenv("CRYPTO_LADDER_LEG_WEIGHTS", "0.6,0.4").strip()
    w1, w2 = 0.6, 0.4
    try:
        parts = [float(s) for s in raw.split(",")]
        if len(parts) == 2 and all(p > 0 for p in parts):
            w1, w2 = parts[0], parts[1]
    except (TypeError, ValueError):
        pass
    # decreasing 강제: leg1(즉시 leg) ≥ leg2(지정가 추가 leg). 역전 입력은 swap.
    if w2 > w1:
        w1, w2 = w2, w1
    return w1, w2


@dataclass(frozen=True)
class LadderLeg:
    kind: str            # "leg1"(즉시) / "leg2"(지정가 대기)
    entry_price: float
    qty: float
    weight: float
    risk: float


@dataclass(frozen=True)
class LadderPlan:
    eligible: bool
    reason: str
    engine: str
    side: str
    structural_sl: float
    legs: Tuple[LadderLeg, ...]
    total_qty: float
    total_risk: float
    budget: float
    leg2_placement: Any = None   # IMP-324: Leg2Placement 메타(전략/레벨/reject 사유 — 저널·관측)


def _is_scale_in_policy(leg_policy: Any) -> bool:
    lp = str(leg_policy or "").strip().lower().replace("-", "_")
    return lp in ("scale_in", "ladder", "two_leg", "2leg")


def scale_ladder_plan_to_abs_notional(
    plan: LadderPlan,
    *,
    equity: float,
    max_abs_notional_pct: float,
) -> LadderPlan:
    """leg1+leg2 **합산** notional 을 equity×abs_pct 안에 비례 축소.

    배경(2026-07-16 실측 XRP): leg1 이 단일주문 abs cap 을 거의 다 쓰면 leg2 post-filter 잔여가
    3~4 qty 로 붕괴 → "2차진입 안 함" 체감. risk 예산은 60/40 인데 abs notional 은 leg1 단독 적용
    이라 생긴 구멍. **공동 예약**으로 두 레그 비율(weight)을 유지한 채 합산 한도 안으로 줄인다.
    """
    if not plan.eligible or len(plan.legs) != 2:
        return plan
    try:
        eq = float(equity)
        pct = float(max_abs_notional_pct)
    except (TypeError, ValueError):
        return plan
    if not (math.isfinite(eq) and eq > 0 and math.isfinite(pct) and pct > 0):
        return plan
    leg1, leg2 = plan.legs[0], plan.legs[1]
    try:
        e1 = float(leg1.entry_price)
        e2 = float(leg2.entry_price)
        q1 = float(leg1.qty)
        q2 = float(leg2.qty)
    except (TypeError, ValueError):
        return plan
    if e1 <= 0 or e2 <= 0 or q1 <= 0 or q2 <= 0:
        return plan
    total_n = q1 * e1 + q2 * e2
    cap_n = eq * pct
    if total_n <= 0 or total_n <= cap_n * (1.0 + 1e-12):
        return plan
    scale = cap_n / total_n
    if not (math.isfinite(scale) and 0.0 < scale < 1.0):
        return plan
    nq1 = q1 * scale
    nq2 = q2 * scale
    # risk 도 동일 비율(거리 불변) — post-filter remaining/budget 정합
    nr1 = float(leg1.risk) * scale
    nr2 = float(leg2.risk) * scale
    return LadderPlan(
        eligible=True,
        reason=f"{plan.reason}+abs_joint_scale" if plan.reason else "abs_joint_scale",
        engine=plan.engine,
        side=plan.side,
        structural_sl=plan.structural_sl,
        legs=(
            LadderLeg(leg1.kind, e1, nq1, leg1.weight, nr1),
            LadderLeg(leg2.kind, e2, nq2, leg2.weight, nr2),
        ),
        total_qty=nq1 + nq2,
        total_risk=nr1 + nr2,
        budget=float(plan.budget) * scale if plan.budget else (nr1 + nr2),
        leg2_placement=plan.leg2_placement,
    )


def is_ladder_eligible(trade_style: Any, *, leg_policy: Any = None) -> bool:
    """2차진입 자격.

    · **OWNER A3**: ``leg_policy=scale_in`` 이면 style 무관 2-leg (scalp 시나리오 단발 붕괴 봉합).
    · 그 외: trade_style ∈ {day, swing}(기본). scalp 단독 시그널(scale_in 없음)=단발.
    미상/None → False(단발). is_ladder_enabled() 와 AND.
    """
    if not is_ladder_enabled():
        return False
    if _is_scale_in_policy(leg_policy):
        return True
    from trade.entry.trade_style_policy import normalize_style
    return normalize_style(trade_style) in _ladder_styles()


def build_ladder_plan(
    *,
    signal: Any,
    structural_sl: float,
    equity: float,
    risk_pct: float,
    combined_mult: float = 1.0,
    candles_1h: Any = None,
    risk_budget_cap: Optional[float] = None,
) -> LadderPlan:
    """2-leg 분할진입 plan (순수). 부적격/무효 시 eligible=False (호출자는 단발 유지).

    IMP-324: leg2 = `leg2_placement.select_leg2_placement`(구조 지지선: 피보/스윙) 우선.
    자격 = trade_style ∈ {day, swing}(2026-07-07). day/swing 은 구조 후보 없어도 고정 fraction
    fallback 으로 leg2 보장(2차진입 필수). scalp/style-미상 → style_not_eligible(단발).

    risk_budget_cap (W2-S9 S1): per-trade risk cap. 지정 시 총 leg risk 예산이 단일주문 경로와 동일한
      cap 을 넘지 못하게 clamp(allocate_leg_risk 위임 — 배수 상방 leg 분할 우회 봉합).
    """
    engine = str(getattr(signal, "engine_name", "") or "")
    side = str(getattr(signal, "side", "") or "").lower()
    entry = float(getattr(signal, "entry_price", 0.0) or 0.0)

    def _no(reason: str, placement: Any = None) -> LadderPlan:
        return LadderPlan(False, reason, engine, side, float(structural_sl or 0.0),
                          (), 0.0, 0.0, 0.0, placement)

    if not is_ladder_enabled():
        return _no("ladder_disabled")
    from trade.entry.trade_style_policy import normalize_style
    _lp_sig = getattr(signal, "leg_policy", None)
    if not _is_scale_in_policy(_lp_sig):
        if normalize_style(getattr(signal, "trade_style", None)) not in _ladder_styles():
            return _no("style_not_eligible")
    if side not in ("long", "short") or entry <= 0:
        return _no("bad_signal")
    sl = float(structural_sl or 0.0)
    if sl <= 0:
        return _no("bad_structural_sl")
    is_long = side == "long"
    if (is_long and sl >= entry) or ((not is_long) and sl <= entry):
        return _no("sl_wrong_side")

    # OWNER: 시나리오 enter2 가 있으면 구조 피보보다 **도면 2차 구간** 우선 (1:1 시나리오 계약)
    leg2: Optional[float] = None
    placement = None
    try:
        _sc = getattr(signal, "setup_conditions", None)
        _e2_raw = None
        if isinstance(_sc, dict):
            _e2_raw = _sc.get("enter2") or _sc.get("leg2_price")
        if _e2_raw is None:
            _e2_raw = getattr(signal, "enter2", None)
        if _e2_raw is not None:
            _e2f = float(_e2_raw)
            if math.isfinite(_e2f) and _e2f > 0:
                # 롱: sl < enter2 ≤ entry · 숏: entry ≤ enter2 < sl
                if is_long and sl < _e2f <= entry:
                    leg2 = _e2f
                elif (not is_long) and entry <= _e2f < sl:
                    leg2 = _e2f
    except (TypeError, ValueError):
        leg2 = None

    # IMP-324: 시나리오 enter2 없을 때만 구조 지지선(피보/스윙) 폴백
    if leg2 is None:
        from trade.execute.leg2_placement import (
            Leg2PlacementContext, select_leg2_placement,
        )
        placement = select_leg2_placement(Leg2PlacementContext(
            side=side, entry_price=entry, structural_sl=sl,
            candles_1h=tuple(candles_1h or ()),
        ))
        if not placement.valid or placement.price is None:
            return _no(f"leg2_placement:{placement.reason}", placement)
        leg2 = float(placement.price)
    else:
        # 합성 placement 메타 (관측용)
        from trade.execute.leg2_placement import Leg2Placement, Leg2Candidate
        try:
            _cand = Leg2Candidate(
                price=float(leg2), strategy="scenario", source="scenario_enter2",
                level="enter2",
            )
            placement = Leg2Placement(
                valid=True, reason="scenario_enter2", price=float(leg2),
                selected=_cand, candidates=(_cand,), rejected=(),
            )
        except Exception:  # noqa: BLE001
            placement = None

    # IMP-284 ③-C Slice6: 구조 기반 동적 leg1:leg2 비중(주인님 — 50:50 고정 반대). 산정불가 시
    # env 기본(0.5,0.5)로 fallback. Σrisk=budget 불변(allocate_leg_risk 가 weight 정규화).
    w1, w2 = _leg_weights()
    from trade.execute.ladder_weights import (
        compute_dynamic_leg_weights, is_ladder_dynamic_weights_enabled,
    )
    if is_ladder_dynamic_weights_enabled():
        _sel = getattr(placement, "selected", None)
        _atr1h = None
        try:
            from trade.observe.analysis.technical import wilder_atr
            _c = tuple(candles_1h or ())
            if _c:
                _atr1h = wilder_atr(_c, 14)
        except Exception:  # noqa: BLE001 — ATR 실패는 vol_penalty 0(보수)
            _atr1h = None
        _dw = compute_dynamic_leg_weights(
            entry=entry, structural_sl=sl, leg2_price=leg2,
            strategy=getattr(_sel, "strategy", "") or "",
            level=getattr(_sel, "level", "") or "",
            atr_1h=_atr1h,
        )
        if _dw is not None:
            w1, w2 = _dw.leg1, _dw.leg2

    rp = allocate_leg_risk(
        equity=equity, risk_pct=risk_pct, combined_mult=combined_mult,
        structural_sl=sl, side=side, leg_entries=[entry, leg2], leg_weights=[w1, w2],
        risk_budget_cap=risk_budget_cap,
    )
    if not rp.valid:
        return _no(f"risk_alloc:{rp.reason}", placement)

    # ⭐ §b/B3+B4 (2026-06-29): 평단(blended-avg) RR + noise 게이트. leg2 추가가 평단 RR 을 -EV 선
    # (RR_abs_min) 아래로 떨어뜨리거나(B3), 평단이 SL 노이즈권(k×min_sl_pct) 안이면(B4) **2-leg 무효화
    # → 단일진입**(_no = 기존 placement-fail 과 동일 fallback; 호출부가 단일 MARKET full-budget 처리,
    # leg1 2배위험 구조상 불가). 메모리 fill≈0 교훈: 초기진입은 §a 등급이 판정 — 여기선 *나쁜 추가만*
    # 막고 단일진입은 유지(진입 봉쇄 아님). B3·B4 둘 다 충족해야 leg2 발주(RR 게이트는 평단이 SL 에
    # 붙어 분모↓로 RR 이 *커지는* 경우를 못 잡으므로 B4 거리가드가 별도 필수).
    from trade.strategy.scenario.policy import scenario_min_sl_pct
    from trade.execute.blended_avg_rr_gate import (
        blended_avg_entry, passes_blended_rr_gate,
    )
    _legs_g = ((rp.legs[0].qty, entry), (rp.legs[1].qty, leg2))
    _avg = blended_avg_entry(_legs_g)
    # B4(noise) — TP 불필요(평단·SL 만 사용): 평단이 SL 노이즈권(k×min_sl_pct) 안이면 추가 무효.
    # RR 게이트가 못 잡는 "평단이 SL 에 붙어 RR 이 분모↓로 *커지는* death-trap" 을 잡는 독립 가드라
    # _tp 유무와 무관하게 항상 검사한다(검수 보완 2026-06-29: B3 와 분리).
    if _avg is None:
        return _no("blended_gate:bad_avg", placement)
    if abs(_avg - sl) < _blended_noise_k() * scenario_min_sl_pct() * _avg:
        return _no("blended_gate:avg_sl_noise", placement)
    # B3(RR) — TP 필요: leg2 추가 후 평단 RR < RR_abs_min 이면 추가 무효(나쁜 추가만 차단, 단일진입 유지).
    _tp = float(getattr(signal, "take_profit_1", 0.0) or 0.0)
    if _tp > 0:
        _ok_rr, _brr = passes_blended_rr_gate(_legs_g, sl, _tp, side)
        if not _ok_rr:
            return _no(f"blended_gate:blended_rr_low(rr={_brr})", placement)

    legs = (
        LadderLeg("leg1", entry, rp.legs[0].qty, rp.legs[0].weight, rp.legs[0].risk),
        LadderLeg("leg2", leg2, rp.legs[1].qty, rp.legs[1].weight, rp.legs[1].risk),
    )
    return LadderPlan(True, "ok", engine, side, sl, legs,
                      rp.total_qty, rp.total_risk, rp.budget, placement)
