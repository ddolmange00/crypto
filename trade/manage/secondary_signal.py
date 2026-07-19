"""trade/manage/secondary_signal.py — 2차 신호 통합 조정층 (POSITION_MGMT_REDESIGN §2-D).

포지션 보유 중 동/역방향 전략이 **또 발화**할 때 홀딩·불타기·물타기·부분청산·손절·역전을 하나의
**순수 결정함수** `resolve_secondary_signal(...) → ManageAction` 로 정한다. 현 3경로(reverse_exit 이진
전량·pyramiding 하드코딩·guard 차단)의 이원화(§3-J)를 이 단일 dispatch 로 수렴(배선=slice 2b).

## 4축 입력 (설계 §2-D)
  ① 관계 R  : SAME_DIR / REVERSE_DIR / CORR_SAME / CORR_REVERSE (동심볼/상관 × 동/역방향)
  ② 상태 S  : SEED / PROOF / TREND_ALIVE / EXHAUSTION (lifecycle_state SSOT) + thesis(structure_intact)
  ③ conviction C : 연속 [-1,1] (새 신호 conviction + 현 conviction_delta 종합, caller 산출)
  ④ thesis T : structure_intact (bool)

## 7 액션 taxonomy
  PYRAMID(불타기=강세 add·anti-martingale) · LADDER_ADD(계획 눌림 add·평단·bounded) ·
  PARTIAL_REDUCE(부분청산) · CUT(손절/청산) · REVERSE(청산 후 역진입) · HOLD · BLOCK_NEW(신규차단).

## 결정 매트릭스 (설계 §2-D 표 — 연속 soft-band, 하드는 안전만)
  열 선택: not structure_intact → loser(thesis broken) 열 · TREND_ALIVE → winner+momentum 열 ·
           EXHAUSTION → winner+소진 열 · else(SEED/PROOF) → PROOF(thesis intact) 열.
  | 관계\상태 | TREND_ALIVE | EXHAUSTION | PROOF | loser |
  | SAME      | PYRAMID(C비례) | HOLD | LADDER_ADD | BLOCK_NEW(+구조컷은 caller) |
  | REVERSE   | PARTIAL_REDUCE | CUT / C↑↑→REVERSE | HOLD/PARTIAL(C) | CUT / C↑↑→REVERSE |
  | CORR_REV  | PARTIAL_REDUCE | PARTIAL_REDUCE | HOLD | CUT |
  | CORR_SAME | heat내 PYRAMID else BLOCK_NEW | HOLD | heat내 LADDER_ADD else BLOCK_NEW | BLOCK_NEW |

## 도리 (대표님)
- **마틴게일 금지**: loser(thesis broken)+SAME = BLOCK_NEW(add 금지). LADDER_ADD 는 thesis_intact ∧
  bounded(heat) ∧ conviction 양수에서만 = 사전계획 레그(파산수학 §5 준수).
- **하드코딩 회피**: 임계(reverse_conviction·heat_cap)는 env soft-band, 매트릭스는 명시 dispatch(§H).
- 순수 함수·부작용 0 · 단일 발주경로는 caller(submit_order_with_risk_gate) · LLM 은 conviction 가산만.
"""
from __future__ import annotations

import os
from enum import Enum
from typing import Optional, Tuple

# lifecycle_state SSOT 재사용 (재발명 0)
from trade.manage.lifecycle_state import SEED, PROOF, TREND_ALIVE, EXHAUSTION


class ManageAction(str, Enum):
    PYRAMID = "PYRAMID"                # 불타기 — 강세 add(더 높은 가), anti-martingale
    LADDER_ADD = "LADDER_ADD"          # 계획 분할 add(더 낮은 가·평단), bounded
    PARTIAL_REDUCE = "PARTIAL_REDUCE"  # 부분청산
    CUT = "CUT"                        # 손절/전량청산
    REVERSE = "REVERSE"                # 청산 후 역진입
    HOLD = "HOLD"                      # 무행동(유지)
    BLOCK_NEW = "BLOCK_NEW"            # 신규(add/역진입) 차단


class Relationship(str, Enum):
    SAME_DIR = "SAME_DIR"          # 동심볼 · 동방향
    REVERSE_DIR = "REVERSE_DIR"    # 동심볼 · 역방향
    CORR_SAME = "CORR_SAME"        # 상관심볼 · 동방향
    CORR_REVERSE = "CORR_REVERSE"  # 상관심볼 · 역방향


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return v if v == v else default   # NaN → default


def reverse_conviction_theta() -> float:
    """역신호 conviction 이 이 임계 이상이면 CLOSE/CUT 을 REVERSE(청산 후 역진입)로 승격. 연속 soft-band.
    default 0.6 — 역방향 확신이 강할 때만 방향전환(휩쏘 방지). =높이면 REVERSE 보수."""
    return _env_float("CRYPTO_SECONDARY_REVERSE_CONVICTION_THETA", 0.6)


def classify_relationship(pos_side: str, new_side: str, *, same_symbol: bool) -> Optional[Relationship]:
    """(포지션 방향, 새 신호 방향, 동심볼 여부) → Relationship. 방향 미상/무효 → None(무행동 caller)."""
    p = "long" if "long" in str(pos_side or "").lower() else ("short" if "short" in str(pos_side or "").lower() else None)
    n = str(new_side or "").lower()
    if p is None or n not in ("long", "short"):
        return None
    same_dir = (p == n)
    if same_symbol:
        return Relationship.SAME_DIR if same_dir else Relationship.REVERSE_DIR
    return Relationship.CORR_SAME if same_dir else Relationship.CORR_REVERSE


def _state_column(state: str, structure_intact: bool) -> str:
    """상태+thesis → 매트릭스 열 키. thesis 붕괴가 최우선(loser 열)."""
    if not structure_intact:
        return "loser"
    if state == TREND_ALIVE:
        return "trend_alive"
    if state == EXHAUSTION:
        return "exhaustion"
    return "proof"   # SEED/PROOF (thesis intact, 이익 미확보)


def resolve_secondary_signal(
    relationship: Optional[Relationship],
    state: str,
    *,
    conviction: float,
    structure_intact: bool,
    heat_pct: float = 0.0,
    heat_cap: float = 0.06,
) -> Tuple[ManageAction, str]:
    """4축 → 단일 ManageAction (순수 판정, 발주·부작용 0). reason 1줄 동봉.

    conviction: 연속 [-1,1] — REVERSE 승격·add 자격에 소비. heat_pct/heat_cap: 상관 add 예산(Elder 6%).
    """
    if relationship is None:
        return ManageAction.HOLD, "relationship_unknown"
    col = _state_column(state, structure_intact)
    c = float(conviction) if conviction == conviction else 0.0   # NaN→0. position-thesis-relative(양=생존).
    heat_ok = float(heat_pct) < float(heat_cap)

    if relationship is Relationship.SAME_DIR:
        if col == "trend_alive":
            return ManageAction.PYRAMID, "same+trend_alive→불타기(C비례)"
        if col == "exhaustion":
            return ManageAction.HOLD, "same+exhaustion→추가 없음(소진)"
        if col == "proof":
            # 계획 눌림 add = thesis intact ∧ conviction 양수에서만(마틴게일 아님)
            if c > 0:
                return ManageAction.LADDER_ADD, "same+proof(C>0)→계획 add(평단)"
            return ManageAction.HOLD, "same+proof(C≤0)→대기(add 유보)"
        return ManageAction.BLOCK_NEW, "same+loser(thesis broken)→add 금지(마틴게일 차단)"

    if relationship is Relationship.REVERSE_DIR:
        # ⚠️ conviction c 는 **position-thesis-relative**(양=포지션 생존). 역신호 강도 = 포지션 thesis
        #   사멸 정도 = **−c**(quant-reviewer S1 정정: 구 `rev_hi=c≥θ` 는 프레임 반전 — 롱 강세일 때
        #   REVERSE 되는 해로운 버그였음). REVERSE 승격 = 역신호 강함 = 포지션 강하게 죽어감 = −c ≥ θ.
        _rev_strength = -c
        _rev_hi = _rev_strength >= reverse_conviction_theta()
        if col == "trend_alive":
            return ManageAction.PARTIAL_REDUCE, "reverse+winner→부분청산+트레일조임"
        if col == "exhaustion":
            return (ManageAction.REVERSE, "reverse+exhaustion+역신호强(−c≥θ)→청산후 역진입") if _rev_hi \
                else (ManageAction.CUT, "reverse+exhaustion→이익확보 청산")
        if col == "proof":
            return (ManageAction.PARTIAL_REDUCE, "reverse+proof+역신호(−c>0=포지션 약화)→부분청산") if _rev_strength > 0 \
                else (ManageAction.HOLD, "reverse+proof→유지")
        return (ManageAction.REVERSE, "reverse+loser+역신호强(−c≥θ)→역진입") if _rev_hi \
            else (ManageAction.CUT, "reverse+loser(thesis붕괴 확증)→컷")

    if relationship is Relationship.CORR_REVERSE:
        if col in ("trend_alive", "exhaustion"):
            return ManageAction.PARTIAL_REDUCE, "corr_reverse→합성헷지 축소(부분청산)"
        if col == "proof":
            return ManageAction.HOLD, "corr_reverse+proof→유지"
        return ManageAction.CUT, "corr_reverse+loser→컷"

    # CORR_SAME
    if col == "trend_alive":
        return (ManageAction.PYRAMID, "corr_same+trend_alive+heat내→불타기") if heat_ok \
            else (ManageAction.BLOCK_NEW, "corr_same+trend_alive+heat초과→차단")
    if col == "exhaustion":
        return ManageAction.HOLD, "corr_same+exhaustion→유지"
    if col == "proof":
        return (ManageAction.LADDER_ADD, "corr_same+proof+heat내→계획 add") if heat_ok \
            else (ManageAction.BLOCK_NEW, "corr_same+proof+heat초과→차단")
    return ManageAction.BLOCK_NEW, "corr_same+loser→add 금지"


def gather_position_state(
    position,
    mark: float,
    *,
    trend_bias: Optional[str] = None,
    within_grace: bool = False,
) -> dict:
    """scan 시점(신규 신호 × 기존 포지션)에 resolver 상태축을 산출 — **monitor SSOT 재사용**(divergence 0).

    favorable_r = `compute_r_multiple(position, mark)`(breakeven_r SSOT, monitor 와 동일 공식) ·
    max_favorable_r = `position.max_favorable_r`(monitor 가 갱신·저장한 peak) ·
    trend_aligned = trend_bias("bullish"/"bearish") vs 포지션 방향 ·
    state = `classify_state(...)`(lifecycle_state SSOT — SEED/PROOF/TREND_ALIVE/EXHAUSTION).

    monitor 의 classify_state 호출(position_monitor.py:777)과 **동일 함수·핵심 입력(fav/peak) 동일 SSOT**
    → **action-equivalent divergence 0**(quant-reviewer S3 정정: 완전 동일은 아님 — within_grace 는 scan 서
    미전달(SEED↔PROOF 갈림)이나 둘 다 "proof" 열로 수렴해 액션 불변 · trend_bias 소스는 scan=trend_phase /
    monitor=trend_by_symbol 상이 가능·저영향). 순수·부작용 0. conviction 은 별도(caller 팩터 정규화)."""
    from trade.manage.breakeven_r import compute_r_multiple
    from trade.manage.lifecycle_state import classify_state

    fav = compute_r_multiple(position, mark)
    peak = getattr(position, "max_favorable_r", None)
    is_long = "long" in str(getattr(position, "side", "")).lower()
    aligned: Optional[bool] = None
    if trend_bias in ("bullish", "bearish"):
        aligned = (trend_bias == "bullish") if is_long else (trend_bias == "bearish")
    state = classify_state(
        favorable_r=fav,
        max_favorable_r=peak,
        trend_aligned=aligned,
        within_grace=within_grace,
        tp1_hit=bool(getattr(position, "tp1_hit", False)),
    )
    return {"favorable_r": fav, "max_favorable_r": peak, "trend_aligned": aligned, "state": state}


def partial_reduce_frac() -> float:
    """PARTIAL_REDUCE 청산 비율(기존 수량 대비). default 0.5. env CRYPTO_SECONDARY_PARTIAL_REDUCE_FRAC."""
    v = _env_float("CRYPTO_SECONDARY_PARTIAL_REDUCE_FRAC", 0.5)
    return min(1.0, max(0.0, v))


def add_frac_max() -> float:
    """PYRAMID/LADDER_ADD add 수량 상한(기존 수량 대비). conviction 비례로 이 상한까지. default 0.5
    (add ≤ 기존의 50% = anti-martingale: 추가레그가 코어보다 작음). env CRYPTO_SECONDARY_ADD_FRAC_MAX."""
    v = _env_float("CRYPTO_SECONDARY_ADD_FRAC_MAX", 0.5)
    return min(1.0, max(0.0, v))


def max_pyramid_legs() -> int:
    """add(PYRAMID/LADDER_ADD) 총 레그 상한 — 이미 pyramid_legs≥이 값이면 add 차단(무한 stacking 방지,
    설계 §2-D:117). default 3(pyramiding_engine SWING_TREND tier 정합). env CRYPTO_SECONDARY_MAX_PYRAMID_LEGS.
    heat 예산은 submit_order_with_risk_gate(risk_engine) 가 별도 backstop."""
    raw = os.getenv("CRYPTO_SECONDARY_MAX_PYRAMID_LEGS")
    if raw is None or str(raw).strip() == "":
        return 3
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return 3
    return v if v >= 1 else 3


def structure_broken_theta() -> float:
    """구조 factor < θ 면 thesis broken(loser 열). θ = soft-band(직전 swing 아래 이탈 깊이 허용).
    default -0.2 — 얕은 dip 은 intact, 깊은 이탈만 broken(휩쏘 방지). 구조 factor 부재 → intact(보수)."""
    return _env_float("CRYPTO_SECONDARY_STRUCTURE_BROKEN_THETA", -0.2)


def gather_conviction(candles, atr: Optional[float], is_long: bool) -> dict:
    """scan 시점 conviction 축 — **conviction_from_candles SSOT 재사용**(monitor 관리틱과 동형: 모멘텀
    EMA-slope + 구조 여유폭). conviction_delta + structure_intact(구조 factor≥θ) 파생. 순수·부작용 0."""
    from trade.manage.manage_conviction import conviction_from_candles
    mc = conviction_from_candles(candles=candles, atr=atr, is_long=is_long)
    struct = mc.components.get("structure")   # 정규화 구조 factor ∈[-1,1] (관측 시)
    intact = True if struct is None else (float(struct) >= structure_broken_theta())
    return {"conviction": float(mc.delta), "structure_intact": intact,
            "structure_factor": struct, "n_factors": mc.n_factors}


def resolve_for_new_signal(
    position,
    mark: float,
    new_signal,
    *,
    candles,
    atr: Optional[float],
    trend_bias: Optional[str] = None,
    same_symbol: bool = True,
    within_grace: bool = False,
    heat_pct: float = 0.0,
    heat_cap: float = 0.06,
) -> Tuple[ManageAction, str, dict]:
    """신규 신호 × 기존 포지션 → ManageAction (단일 진입 — scan 배선이 호출). 4축을 gather 후 resolver.

    gather: state=gather_position_state(monitor SSOT) · conviction=gather_conviction(SSOT) ·
    relationship=classify_relationship · thesis=structure_intact(구조 factor). 순수·부작용 0(발주는 caller).
    반환 (action, reason, ctx) — ctx = 결정 근거(로깅/replay 감사용)."""
    is_long = "long" in str(getattr(position, "side", "")).lower()
    st = gather_position_state(position, mark, trend_bias=trend_bias, within_grace=within_grace)
    cv = gather_conviction(candles, atr, is_long)
    rel = classify_relationship(getattr(position, "side", ""), getattr(new_signal, "side", ""),
                                same_symbol=same_symbol)
    action, reason = resolve_secondary_signal(
        rel, st["state"], conviction=cv["conviction"], structure_intact=cv["structure_intact"],
        heat_pct=heat_pct, heat_cap=heat_cap)
    ctx = {"relationship": rel.value if rel else None, "state": st["state"],
           "favorable_r": st["favorable_r"], "conviction": cv["conviction"],
           "structure_intact": cv["structure_intact"], "reason": reason}
    return action, reason, ctx


def execute_manage_action(
    broker,
    risk_engine,
    position,
    action: ManageAction,
    *,
    mark: float,
    conviction: float = 0.0,
    reason: str = "",
) -> dict:
    """ManageAction → 실주문 매핑 (단일 발주경로 submit_order_with_risk_gate). **CUT/PARTIAL/REVERSE=
    reduce_only 축소·PYRAMID/LADDER_ADD=add(risk 재통과)·HOLD/BLOCK_NEW=무주문**. 반환 dict:
      proceed_to_open : 이 신호로 신규/역 포지션을 계속 열지(REVERSE=청산 후 True, 그 외 False=스킵) ·
      submitted       : 발주된 OrderResult 리스트 · action/reason.

    ⚠️ add(PYRAMID/LADDER_ADD) 수량 = min(add_frac_max, clamp(conviction,0,1)×add_frac_max)×기존수량
       = **anti-martingale(추가≤기존)** + risk_engine 재통과(heat/레버 게이트). reduce 는 reduce_only.
       no-retreat·마틴게일 차단은 resolver(BLOCK_NEW)가 이미 상류 처리 — 여기선 매핑만."""
    from trade.execute.base import OrderRequest, OrderSide, PositionSide

    out = {"proceed_to_open": False, "submitted": [], "action": action.value, "reason": reason}
    if action in (ManageAction.HOLD, ManageAction.BLOCK_NEW):
        return out                                  # 무주문 — 신규 진입도 스킵(BLOCK_NEW=차단·HOLD=유지)
    if position is None:
        out["proceed_to_open"] = (action == ManageAction.REVERSE)
        return out

    is_long = position.side == PositionSide.LONG
    qty = float(getattr(position, "quantity", 0.0) or 0.0)
    lev = int(getattr(position, "leverage", 1) or 1)
    if qty <= 0:
        out["proceed_to_open"] = (action == ManageAction.REVERSE)
        return out

    from trade.execute.risk_submit import submit_order_with_risk_gate
    from trade.execute.base import order_has_fill

    def _submit(side, q, reduce_only):
        if q <= 0:
            return None
        req = OrderRequest(symbol=position.symbol, side=side, quantity=q,
                           leverage=lev, reduce_only=reduce_only)
        res = submit_order_with_risk_gate(broker, risk_engine, req, mark)
        out["submitted"].append(res)
        return res

    def _record_close(res):
        """청산 체결 시 실현손익을 risk_engine 에 피드(kill_switch 일손실/연속손실 카운터 정합 —
        legacy reverse_exit scan.py:1074 동형). 미체결/pnl 0/risk_engine 부재 → no-op."""
        if res is None or risk_engine is None or not order_has_fill(res):
            return
        fill = getattr(res, "fill", None)
        pnl = float(getattr(fill, "realized_pnl", 0.0) or 0.0) if fill is not None else 0.0
        if pnl != 0.0:
            try:
                risk_engine.record_trade_result(pnl)
                out["recorded_pnl"] = out.get("recorded_pnl", 0.0) + pnl
            except Exception:  # noqa: BLE001 — 피드 실패가 청산 자체를 되돌리지 않음(로깅만)
                pass

    close_side = OrderSide.SELL if is_long else OrderSide.BUY   # reduce = 포지션 반대
    add_side = OrderSide.BUY if is_long else OrderSide.SELL     # add = 포지션 동일

    if action in (ManageAction.CUT, ManageAction.REVERSE):
        _res = _submit(close_side, qty, True)                   # 전량 청산(reduce_only)
        _filled = _res is not None and order_has_fill(_res)
        out["close_filled"] = _filled
        _record_close(_res)                                     # 봉합②: kill_switch 손실피드
        # REVERSE=청산 **체결 후에만** 역진입 진행(pending/blocked 시 역진입 금지 = reverse_exit 안전 동형)
        out["proceed_to_open"] = (action == ManageAction.REVERSE) and _filled
    elif action == ManageAction.PARTIAL_REDUCE:
        _record_close(_submit(close_side, qty * partial_reduce_frac(), True))  # 부분청산 + 손실피드
    elif action in (ManageAction.PYRAMID, ManageAction.LADDER_ADD):
        # 봉합⑤: pyramid 총 레그 상한(무한 stacking 방지, §2-D:117). heat=risk_engine backstop.
        legs = int(getattr(position, "pyramid_legs", 0) or 0)
        if legs >= max_pyramid_legs():
            out["reason"] = f"{reason} (max_legs {legs}≥{max_pyramid_legs()} 도달 → add 차단)"
            out["add_blocked"] = "max_legs"
            return out
        c = conviction if conviction == conviction else 0.0     # NaN→0
        add_q = qty * add_frac_max() * min(1.0, max(0.0, c))    # anti-martingale·conviction 비례
        _add_res = _submit(add_side, add_q, False)              # add(risk 재통과)
        # 봉합⑤ 실작동(재검증 S1): add 체결 시 pyramid_legs 증가 → max_legs cap 이 **cross-cycle** 로 작동
        #   (미증가 시 매 사이클 0 재판정 = 무한 stacking). legacy IMP-088(scan.py:1310) 동형.
        if _add_res is not None and order_has_fill(_add_res):
            try:
                position.pyramid_legs = int(getattr(position, "pyramid_legs", 0) or 0) + 1
                out["pyramid_legs"] = position.pyramid_legs
            except Exception:  # noqa: BLE001 — 증가 실패(속성 없음 등)는 로깅만, 발주 자체 무영향
                pass
    return out


# ── 에피소드 1회 제한 (라이브 churn 방지) ──────────────────────────────────
# 2026-07-20 실사고: FILUSDT 가 REVERSE_DIR/PROOF/PARTIAL_REDUCE 서명이 지속되는 동안 매 스캔 틱
# (~25s)마다 부분청산을 재발화해 잔량을 25→12→…→dust 로 갈아버림(수수료·손실 누출·9+연발).
# 근본원인 = §2-D resolver 가 "동일 조건 지속"과 "새 신호"를 구분 못 함(매 틱 새로 판정 → 재발주).
# 근본해결 = 같은 판정 에피소드(조건 최초 성립~소멸)당 order-emitting 액션 1회. 시간 쿨다운이 아니라
# 조건-에피소드 시맨틱(설계 의도 = 1회성 대응). HOLD/BLOCK_NEW 는 무주문이라 애초 churn 무관 → 제외.

# order-emitting 액션 = 실제 발주(부분청산·컷·역전·불타기·물타기). HOLD/BLOCK_NEW = 무주문(게이트 무의미).
_ORDER_EMITTING_ACTIONS = frozenset({
    ManageAction.PARTIAL_REDUCE, ManageAction.CUT, ManageAction.REVERSE,
    ManageAction.PYRAMID, ManageAction.LADDER_ADD,
})


def episode_signature(state, relationship, action: ManageAction) -> str:
    """§2-D 판정 에피소드 서명 = (상태·관계·액션). conviction 원값은 제외 — 밴드 결정은 이미 action 에
    반영돼 있어(예: PARTIAL_REDUCE vs CUT vs REVERSE) 서명이 같으면 '동일 조건 지속'(같은 에피소드)."""
    _act = action.value if isinstance(action, ManageAction) else str(action)
    return f"{state}|{relationship}|{_act}"


def episode_should_fire(position, action: ManageAction, *, state, relationship) -> bool:
    """에피소드 1회 제한 판정(순수·부작용 0) — 동일 (state·rel·action) 서명이 직전 발화와 같으면
    (=조건이 계속 성립 중) 재발화 금지 → False.

    - order-emitting 액션(부분청산·컷·역전·불타기·물타기)만 대상. HOLD/BLOCK_NEW=무주문 → 항상 True.
    - 발화 확정(체결) 시 caller 가 `mark_episode_fired` 로 서명을 position 에 기록한다.
    - '조건 소멸 후 재성립 시에만 재허용': 다른 order-action 이 발화하면 서명이 갱신되고, 원 조건이
      다시 성립하면 서명이 달라져 재허용된다(=설계 의도 '1회성 대응' 유지, 무한 churn 만 차단)."""
    if action not in _ORDER_EMITTING_ACTIONS:
        return True
    sig = episode_signature(state, relationship, action)
    return sig != getattr(position, "_sec_last_action_sig", None)


def mark_episode_fired(position, action: ManageAction, *, state, relationship) -> None:
    """order-emitting 액션이 실제 체결된 뒤 포지션에 에피소드 서명을 기록(다음 틱 동일 서명 재발화 차단).
    저장 위치 = position 객체 속성(pyramid_legs·_playbook_* 등 기존 런타임 속성 패턴 재사용 — 신규
    파일/스토어 없음). 포지션이 청산·재진입되면 새 객체라 서명도 자연 초기화(cross-position 누수 0).
    미체결(blocked/pending)은 caller 가 미기록 → 재시도 허용. 속성 설정 실패는 로깅 없이 무시(발주 무영향)."""
    if action not in _ORDER_EMITTING_ACTIONS:
        return
    try:
        position._sec_last_action_sig = episode_signature(state, relationship, action)
    except Exception:  # noqa: BLE001 — 속성 설정 실패는 발주 자체 무영향(프리즌 dataclass 등 이론적 케이스)
        pass


__all__ = (
    "ManageAction", "Relationship", "resolve_secondary_signal",
    "classify_relationship", "reverse_conviction_theta", "gather_position_state",
    "gather_conviction", "structure_broken_theta", "resolve_for_new_signal",
    "partial_reduce_frac", "add_frac_max", "max_pyramid_legs", "execute_manage_action",
    "episode_signature", "episode_should_fire", "mark_episode_fired",
)
