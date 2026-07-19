"""trade/strategy/scenario/fire.py — zone scenario 실발주 어댑터 (Phase 6, 2026-06-13 재설계).

[2026-06-17 P5] engine/execute/execution/ → engine/decide/scenario/ 이동(구 경로=re-export wrapper).
[Wave 2 S1 2026-07-11] engine/decide/scenario/scenario_fire.py → trade/strategy/scenario/fire.py 이주(로직 무변경).


born_pct 97%(진입이 last.close=끝물에 발생) 근본치료. scenario_queue 가 가격이 zone 좌표(enter1/
enter2)로 *돌아왔을 때* fire_fn 을 호출하면, 본 어댑터가 그 시점 mark 로 **MARKET 진입 TradeSignal**
을 구성한다(가격이 이미 zone 에 도달 = 끝물 추격 아님). SL/TP 는 구조 좌표(structural_sl / tp =
다음 반대 zone). 호출부(bot.py)는 이 신호를 **executor.execute_signal(full-gate: kill/duplicate/
fee_edge/SEQ/risk) 경유**로만 발주한다 — risk_submit 직행 금지(게이트 우회 차단, OVERHAUL §5b).

⚠️ 순수 함수(주문 X) — TradeSignal 만 만든다. 실발주·게이트는 호출부 책임. 좌표 무효 시 None.
   MARKET 즉시진입이라 미체결 lifecycle 불요(가격이 zone 도달 후 트리거되므로 정합).
"""
from __future__ import annotations

import hashlib
import logging
import math
from typing import Any, Dict, Optional

from dataclasses import replace
from trade.strategy.entry_system.types import EntryPlan
from trade.strategy.mixing import clamp_consensus_mult
from trade.strategy.scenario.zone_scenario import compute_tp2
from trade.strategy.scenario.types import (
    SL_BASIS_OWN_LEVEL,
    SL_BASIS_SCENARIO_STRUCTURAL,
)
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger("crypto.trade.strategy.scenario.fire")


def _scenario_entry_coid(rec: Dict[str, Any], leg: str) -> Optional[str]:
    """scenario 진입 OrderRequest 의 deterministic client_order_id (미러스윕 #11 확정 S1).

    근본: market entry 가 coid 미전달 → broker 가 매 호출 uuid 생성 → lost-response(주문은 매칭됐는데
    응답 유실)→REJECTED→scenario_queue 가 무주문 오판 재발주 → *새 coid* 로 중복체결(double-fill).
    수정: 같은 scenario 의도(동일 zone rec, 동일 leg)면 항상 같은 coid → 재발주가 거래소 dedup(-4116)에
    걸리고, broker 의 lost-response 정산(get_order by origClientOrderId)이 실체결을 진실 보고해 재발주
    체인을 끊는다.

    ⚠️ 앵커 = **scenario_id 단독**(Codex 검수3 S1 — decision_id 제외). 이유:
    - scenario_id 는 enqueue 시 1회 mint(uuid, scenario_queue.py:293) 후 **revert(in-place 재전이)
      에도, '우월후보 replace' 병합(scenario_queue.py:318-327 preserve list)에도 보존**되는 유일한
      안정·고유 앵커다. 재발주 전 구간에서 불변 → 재시도 coid 가 반드시 collide.
    - **decision_id 는 replace 병합 시 새 후보 값으로 교체**(preserve list 에 없음) → coid seed 에 넣으면
      lost-response→reconcile실패→revert 사이에 replace 가 끼면 coid 가 바뀌어 dedup 을 못 받는다
      (잔여 double-fill 창). 그래서 의도적으로 제외.
    - **leg 동봉**: leg1/leg2 는 scenario_id 공유 → leg 를 빼면 서로 false-collide(다른 의도된 주문이
      같은 coid). leg 로 분리.
    - scenario_id 부재(비정상/단위 rec)면 None → broker uuid 폴백(기존 동작, 재발주 dedup 미수령).

    coid 형식: ``sc-<sha1(seed)[:24]>`` (27자 ≤ Binance 36자, 영숫자+'-' = 안전 charset). 96-bit →
    충돌 확률 무시가능(수학적 0 아님, S3 — 다만 동일 seed 는 결정적이라 의도된 collide 만 발생).
    """
    sid = str(rec.get("scenario_id") or "")
    if not sid:
        return None
    seed = f"{sid}|{rec.get('symbol', '')}|{rec.get('side', '')}|{leg}"
    return "sc-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]


def _safe_score(v: Any, default: int = 55) -> int:
    """carry analysis_score → 유효 양의 정수. 누락/0/음수/비숫자(corrupt rec) → default(=B 중립 기준점).
    grade-gate 0점 자동탈락·음수/예외 전파(error→no-retry) 방지(B3b Codex S2)."""
    try:
        s = int(v)
        return s if s > 0 else default
    except (TypeError, ValueError):
        return default


def _safe_mult(v: Any, default: float = 1.0) -> float:
    """carry consensus_size_mult → [MIN, MAX] 유효 양의 float. 누락/0/음수/비숫자/NaN → default(중립 1.0).

    소비 seam 재클램프(W2-S5 S2): 디스크 rec 손상·env drift 로 mixing 산출 밖 값이 들어와도
    [MIN, MAX] 로 유계 보장(SSOT=mixing.clamp_consensus_mult — scan-time 산출과 동일 경계).
    """
    return clamp_consensus_mult(v, default)


def _safe_tp2(carry: Any, tp1: float, mark: float, side: str) -> Optional[float]:
    """carry tp2 → 유한·양수·방향정합(long: tp2≥tp1 / short: tp2≤tp1) 검증(소비 seam 방어, W2-S9 S2).

    None/누락/NaN/inf/≤0/부호역전 carry → `compute_tp2`(SSOT, fire-mark 앵커) 재산출 폴백. 폴백도
    무효(short 극단기하 ≤0 등)면 None(tp2 는 **보조 청산 좌표** — TP2 레그 생략, 발주 차단 아님;
    Position store 가 `take_profit_2 is not None` 로 처리). _safe_score/_safe_mult 손상 carry 방어
    패턴과 대칭 — 같은 rec 의 sibling carry 는 방어되는데 tp2 만 무검증이던 비대칭 봉합.
    """
    def _ok(x: float) -> bool:
        if not math.isfinite(x) or x <= 0.0:
            return False
        return x >= tp1 if side == "long" else x <= tp1

    try:
        t = float(carry)
        if _ok(t):
            return t
    except (TypeError, ValueError):
        pass
    fb = compute_tp2(tp1, mark, side)
    if fb is not None and _ok(fb):
        return fb
    logger.warning("scenario tp2 무효(carry=%r fallback=%r) → None(TP2 레그 생략) side=%s tp1=%s mark=%s",
                   carry, fb, side, tp1, mark)
    return None


def build_scenario_signal(rec: Dict[str, Any], leg: str, mark: float) -> Optional[TradeSignal]:
    """scenario record(dict) + leg + 현재 mark → MARKET 진입 TradeSignal. 좌표 무효 시 None.

    rec: ZoneScenario dict (symbol/side/engine/structural_sl/tp/trade_style/decision_id ...).
    leg: "leg1"|"leg2" (관측·attribution 라벨). mark: 현재가(MARKET 진입가).
    SL = structural_sl(구조 너머), TP1 = tp(다음 반대 zone), TP2 = tp 너머 확장.
    engine_name = 원엔진(own-level 경로, 2026-07-16 zone funnel 폐기). 레거시 큐는 ScenarioFire 폴백.
    """
    side = str(rec.get("side") or "").lower()
    if side not in ("long", "short"):
        return None
    symbol = str(rec.get("symbol") or "")
    if not symbol:
        return None
    try:
        m = float(mark)
        sl = float(rec.get("structural_sl"))
        tp = float(rec.get("tp"))
    except (TypeError, ValueError):
        return None
    if not (m > 0 and sl > 0 and tp > 0):
        return None

    # OWNER: WAIT_BETTER arm — armed_limit_price 가 더 유리하면 그 가격으로 진입 힌트
    # (paper/market fill 시 유리 체결 가정; 실 LIMIT resting 은 maker lifecycle 이 담당)
    try:
        _arm = rec.get("armed_limit_price")
        if _arm is not None:
            _af = float(_arm)
            if _af > 0 and _af == _af:
                if side == "long" and sl < _af < m:
                    m = _af  # 더 낮은 진입(유리)
                elif side == "short" and m < _af < sl:
                    m = _af  # 더 높은 진입(유리)
    except (TypeError, ValueError):
        pass

    # 좌표 무결성: long sl<entry<tp / short tp<entry<sl (진입 시점 정합 — 어긋나면 발주 금지)
    if side == "long":
        if not (sl < m < tp):
            return None
    else:
        if not (tp < m < sl):
            return None
    # W2-S7(H-7): TP2 = 좌표 SSOT(ZoneScenario.tp2 — enqueue enter1 앵커, refresh 재앵커 반영) 직접 소비.
    #   None(구 큐 레코드/재시작 하위호환 — tp2 키 없는 디스크 rec) 또는 손상(NaN/inf/≤0/방향역전) carry →
    #   compute_tp2(SSOT, fire-mark 앵커) 재산출 폴백. 폴백도 무효(short 극단기하)면 None(보조 좌표 —
    #   TP2 레그 생략, 발주 차단 아님). _safe_score/_safe_mult 소비 seam 방어 패턴과 대칭(W2-S9 S2).
    tp2 = _safe_tp2(rec.get("tp2"), tp, m, side)

    # B1: fire 시 trade_style 조용한 scalp 폴백 금지 — rec 값 또는 strategy_id → StrategySpec.
    from trade.strategy.scenario.policy import (
        resolve_scenario_trade_style,
        scenario_min_sl_distance,
    )
    _resolved_fire_style = resolve_scenario_trade_style(
        trade_style=rec.get("trade_style"),
        strategy_id=rec.get("strategy_id"),
    )
    if _resolved_fire_style is None:
        return None

    # Phase S2 + B2: fire-시점 최소 SL 거리 = enqueue 와 동일 policy(style-scaled).
    # stop_floor carve-out 으로 zone 은 floor 미적용 → 여기가 노이즈 즉시손절 가드.
    try:
        if abs(m - sl) < scenario_min_sl_distance(m, _resolved_fire_style):
            return None
    except Exception:  # noqa: BLE001 — 산출 실패 시 안전가드 검증 불가 → 발주 금지
        return None

    _orig_engine = str(rec.get("engine") or "")
    # A-E1: 큐 도면 메타 → manage 상속 패키지 (재계산 금지, rec SSOT)
    from trade.manage.scenario_inherit import inherit_from_queue_rec
    _inh = inherit_from_queue_rec(rec)
    _inh_f = _inh.as_order_fields()
    # OWNER B3: band_worst 보수 풀스케일 RR + band fill quality → consensus soft mult
    _size_mult = _safe_mult(rec.get("consensus_size_mult"))
    _plan_rr_note = ""
    try:
        from trade.strategy.scenario.entry_band import (
            entry_band_from_dict, plan_rr_at_full_fill,
        )
        from trade.execute.blended_avg_rr_gate import STATIC_BLENDED_LEG_WEIGHTS as _bw
        _w1, _w2 = _bw
        _b1 = entry_band_from_dict(rec.get("entry_band1"))
        _b2 = entry_band_from_dict(rec.get("entry_band2"))
        _rr_worst = plan_rr_at_full_fill(
            _b1, _b2, sl, tp, side, conservative=True,
            w1=float(_w1), w2=float(_w2),
            enter1=rec.get("enter1"), enter2=rec.get("enter2"),
        )
        _rr_mid = plan_rr_at_full_fill(
            _b1, _b2, sl, tp, side, conservative=False,
            w1=float(_w1), w2=float(_w2),
            enter1=rec.get("enter1"), enter2=rec.get("enter2"),
        )
        if _rr_worst is not None and _rr_worst == _rr_worst:
            if _rr_worst < 1.0:
                _size_mult = max(0.7, _size_mult * 0.75)
            elif _rr_worst < 1.3:
                _size_mult = max(0.75, _size_mult * 0.9)
            elif _rr_worst >= 2.0:
                _size_mult = min(1.35, _size_mult * 1.12)
            _plan_rr_note = f"plan_rr_worst={_rr_worst:.2f}"
            if _rr_mid is not None:
                _plan_rr_note += f"/mid={_rr_mid:.2f}"
        if _b1 is not None and leg == "leg1":
            _bw_w = abs(float(_b1.worst) - float(_b1.best))
            if _bw_w > 0:
                if side == "long":
                    _q = max(0.0, min(1.0, (float(_b1.worst) - m) / _bw_w))
                else:
                    _q = max(0.0, min(1.0, (m - float(_b1.worst)) / _bw_w))
                if _q >= 0.7:
                    _size_mult = min(1.4, _size_mult * 1.08)
                elif _q <= 0.25:
                    _size_mult = max(0.7, _size_mult * 0.92)
                _plan_rr_note = (_plan_rr_note + f" band_q={_q:.2f}").strip()
        # DEEP_FAVORABLE: 밴드 best 너머 유리 체결 → 동일 1R 에 평단 개선, soft size +
        _ba = str(rec.get("band_action") or "")
        if _ba == "DEEP_FAVORABLE":
            _size_mult = min(1.45, _size_mult * 1.06)
            _plan_rr_note = ((_plan_rr_note + " deep_fav").strip() if _plan_rr_note else "deep_fav")
        elif _ba in ("URGENCY_FORCE", "NEAR_EDGE_FORCE"):
            # 마지노선/긴급 = 약간 보수 (기회는 잡되 사이즈 축소)
            _size_mult = max(0.72, _size_mult * 0.92)
            _plan_rr_note = ((_plan_rr_note + f" {_ba.lower()}").strip() if _plan_rr_note else _ba.lower())
    except Exception:  # noqa: BLE001
        pass
    # OWNER: 재앵커 거부(room 축소 관측) 시 사이즈 soft 축소 — 발주는 유지(공격적 기회 보존)
    if rec.get("room_soft_size"):
        _size_mult = max(0.65, _size_mult * 0.85)
        _plan_rr_note = ((_plan_rr_note + " room_soft").strip() if _plan_rr_note else "room_soft")
    _size_mult = _safe_mult(_size_mult)
    # OWNER A3: enter2 가격 → setup_conditions(Dict[str,float]) 로 ladder 가 도면 2차 소비
    _setup: Optional[Dict[str, float]] = None
    try:
        _setup_acc: Dict[str, float] = {}
        _raw_sc = rec.get("setup_conditions")
        if isinstance(_raw_sc, dict):
            for _sk, _sv in _raw_sc.items():
                try:
                    _fv = float(_sv)
                    if _fv == _fv:
                        _setup_acc[str(_sk)] = _fv
                except (TypeError, ValueError):
                    continue
        _e2c = rec.get("enter2")
        if _e2c is not None:
            _e2f = float(_e2c)
            if _e2f == _e2f and _e2f > 0:
                _setup_acc["enter2"] = _e2f
        # leg2 플래그(float) — duplicate_guard scale-in carve-out + 사이징
        if str(leg).lower() in ("leg2", "enter2", "2"):
            _setup_acc["is_leg2"] = 1.0
            _setup_acc["leg"] = 2.0
        else:
            _setup_acc["is_leg2"] = 0.0
            _setup_acc["leg"] = 1.0
        _setup = _setup_acc or None
    except (TypeError, ValueError):
        _setup = None
    # OWNER A3: leg2 는 잔여 비중만 (전량 1R 재진입 금지 — ~w2 분율)
    if str(leg).lower() in ("leg2", "enter2", "2"):
        try:
            from trade.execute.blended_avg_rr_gate import STATIC_BLENDED_LEG_WEIGHTS as _bw_leg
            _w2 = float(_bw_leg[1]) if len(_bw_leg) > 1 else 0.4
            _base = _safe_mult(rec.get("consensus_size_mult"))
            _size_mult = max(0.25, min(0.50, _base * _w2))
            _plan_rr_note = ((_plan_rr_note + f" leg2_w={_w2:.2f}").strip()
                             if _plan_rr_note else f"leg2_w={_w2:.2f}")
        except Exception:  # noqa: BLE001
            _size_mult = max(0.25, min(0.45, _size_mult * 0.4))
            _plan_rr_note = ((_plan_rr_note + " leg2_soft").strip() if _plan_rr_note else "leg2_soft")
        _size_mult = _safe_mult(_size_mult)
    signal = TradeSignal(
        symbol=symbol,
        side=side,
        entry_price=m,                       # MARKET — 가격이 zone 도달
        stop_loss=sl,
        take_profit_1=tp,
        take_profit_2=tp2,
        reason=(
            f"own-level scenario {leg} 진입 @ {m:.6f} "
            f"(engine={_orig_engine or '?'}, SL {sl:.6f}/TP {tp:.6f})"
        ),
        # 2026-07-16: zone funnel 폐기 — 도면=엔진 자기좌표(own_level). 학습 귀속도 원엔진으로
        # (구 engine_name="ZoneScenario" 격리 라벨은 zone 강제귀속 시절 오염 방지용이었음).
        # 원엔진 부재(레거시 큐)만 ScenarioFire 폴백.
        engine_name=(_orig_engine or "ScenarioFire"),
        source_engine=_orig_engine,
        trade_style=_resolved_fire_style,
        decision_id=str(rec.get("decision_id") or ""),
        # coid 멱등 (미러스윕 #11 확정 S1): deterministic client_order_id 로 lost-response
        # 후 재발주 중복체결 차단. executor 가 OrderRequest.client_order_id 로 전달 → broker 가
        # newClientOrderId 로 발주 + 예외 시 origClientOrderId 정산. None 폴백=기존 uuid 동작.
        client_order_id=_scenario_entry_coid(rec, leg),
        sl_basis=(
            SL_BASIS_OWN_LEVEL
            # ST_OWN_LEVEL 상수의 실값 = "own_level"; rec 는 값을 저장하므로 리터럴 "ST_OWN_LEVEL"
            # 비교는 dead 였다(grok 2026-07-19). 값 비교만 유지.
            if str(rec.get("scenario_type") or "") == "own_level"
            or str(rec.get("observe_family") or "") == "own_level"
            else SL_BASIS_SCENARIO_STRUCTURAL
        ),
        # analysis_score (B3b, 2026-06-14): enqueue 시 carry 된 chosen signal 의 *실 점수* 사용
        # (zone_scenario.py carry analysis_score). 55 하드코딩 폐기 — grade(grade.py 가 analysis_score
        # 임계 tier/style/regime별 grade_min 으로 산출)가 zone 진입에도 실 등급으로 변별(SEG3-F4/SEG5-F8).
        # 누락/0/음수/비숫자(corrupt rec) → 55(중립 기준점, _safe_score: grade-gate 0점·예외전파 방지).
        analysis_score=_safe_score(rec.get("analysis_score")),
        analysis_score_raw=_safe_score(rec.get("analysis_score_raw") or rec.get("analysis_score")),
        setup_conditions=_setup,
        # S3 (전략층 §5.5): fire-time 재판정 반영된 rec 태그 carry → executor R-fire scout 소비.
        # 미태깅(pre-S2 잔존 rec/빈 레지스트리) = ""(무영향, §6 parity).
        strategy_id=str(rec.get("strategy_id") or ""),
        fire_mode=str(rec.get("fire_mode") or ""),
        scenario_id=str(rec.get("scenario_id") or ""),
        # W2-S5 + OWNER B3: 합의 배수 × worst-case RR / band fill soft mult
        consensus_size_mult=_size_mult,
        # A-E1 manage 상속
        structural_exit_target=_inh_f["structural_exit_target"],
        structural_invalidation=_inh_f["structural_invalidation"],
        exit_target_density=_inh_f["exit_target_density"],
        scenario_basis=_inh_f["scenario_basis"],
        scenario_type=_inh_f["scenario_type"],
        exit_archetype=_inh_f["exit_archetype"],
        observe_family=_inh_f["observe_family"],
        leg_policy=_inh_f["leg_policy"],
        entry_mode=_inh_f["entry_mode"],
        manage_tp_profile=_inh_f["manage_tp_profile"],
        manage_trail_profile=_inh_f["manage_trail_profile"],
        confirm_mode=_inh_f["confirm_mode"],
        entry_factors=tuple(
            x for x in (
                f"scenario {leg} (own-level 도면 도달)",
                f"engine={_orig_engine or 'ScenarioFire'}",
                f"structural_sl {sl:.6f}",
                f"tp {tp:.6f}",
                f"leg_policy={_inh_f['leg_policy'] or 'n/a'}",
                f"scenario_id={rec.get('scenario_id') or ''}",
                _plan_rr_note,
            ) if x
        ),
    )
    plan = EntryPlan(
        symbol=signal.symbol,
        side=signal.side,
        entry_price=signal.entry_price,
        stop_loss=signal.stop_loss,
        take_profit_1=signal.take_profit_1,
        take_profit_2=signal.take_profit_2,
        risk_pct=0.0,
        signal=signal,
    )
    signal = replace(signal, entry_plan=plan)
    return replace(plan, signal=signal).signal
