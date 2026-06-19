"""IMP-203 Sprint 4-B — LLMReviewer (Dual 합의).

Dual LLM 호출 → 합의 로직 → LLMReviewResponse 최종.

합의 로직 (IMP-200 §1 안전망 + 누적 P&L 보호):
    | 케이스 | 처리 |
    |---|---|
    | 둘 다 응답 + 액션 일치 + avg(confidence) ≥ MIN_AGREE_CONFIDENCE | 그 액션 실행 |
    | 둘 다 응답 + 액션 불일치 | 보수 액션 HOLD (또는 TIGHTEN_SL 단독 일치 시 그것) |
    | 한쪽만 응답 | 그 모델 단독 진행 (fallback=True 마킹, HOLD 강제 X) |
    | 둘 다 실패 | HOLD fallback (fallback=True) |

L2 sanity (SafetyConstraints) — 모든 응답에 적용:
    - LONG: new_sl 가 entry 이상으로 후퇴 X
    - SHORT: new_sl 가 entry 이하로 후퇴 X
    - addon_qty_ratio cap 적용
    - new_sl 거리가 max_sl_pct 초과 거부

L4 kill-switch 는 ActionExecutor (Sprint 4-C) 가 처리.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Optional

from typing import Any

from engine.learn.ai_native.context_builder import build_prompt, parse_response
from engine.learn.ai_native.llm_client import ModelRole, gbnf_schema_enabled, generate_json
from engine.learn.ai_native.schemas import (
    ACTIONS,
    LLMReviewRequest,
    LLMReviewResponse,
    PositionSnapshot,
    SafetyConstraints,
)

logger = logging.getLogger("crypto.engine.learn.ai_native.llm_reviewer")


# ── 환경 변수 ────────────────────────────────────────────────────────────────


def min_agree_confidence() -> float:
    """Dual 일치 시 평균 confidence 임계."""
    try:
        return max(0.0, min(1.0, float(os.environ.get("CRYPTO_AINC_MIN_AGREE_CONF", "0.6"))))
    except (TypeError, ValueError):
        return 0.6


def conservative_action_on_disagreement() -> str:
    """불일치 시 보수 액션. default HOLD."""
    val = os.environ.get("CRYPTO_AINC_DISAGREE_ACTION", "HOLD").strip().upper()
    return val if val in ACTIONS else "HOLD"


def review_mode() -> str:
    """리뷰 모드 선택.

    - ``self_consistency`` (default): 단일 모델 N회 호출 → 다수결 (Wang et al. 2022).
      메모리 안정 + hallucination 방어.
    - ``dual``: A/B 모델 병렬 합의 (legacy). 메모리 부족 시 timeout 빈발.
    """
    val = os.environ.get("CRYPTO_AINC_REVIEW_MODE", "self_consistency").strip().lower()
    return val if val in ("self_consistency", "dual") else "self_consistency"


def sc_n_samples() -> int:
    """self-consistency 호출 횟수. default 3 (odd 권장 — 다수결 명확).

    IMP-370: clamp 하한 2→1. 단일 ollama 포화(M4/16GB, GPU 1개) relief 용으로 n=1
    허용 (CRYPTO_AINC_SC_N_SAMPLES=1 → 관리 LLM 호출 3배↓). n=1 은 다수결 없이
    단일 샘플을 채택하되 sanitize_response / tier policy / confidence floor /
    no-retreat / risk gate / kill switch 가 안전을 담당(consensus 는 hallucination
    방어 보조였음). needed=1//2+1=1 이라 단일 응답이 그대로 majority 통과.
    """
    try:
        n = int(os.environ.get("CRYPTO_AINC_SC_N_SAMPLES", "3"))
        return max(1, min(7, n))
    except (TypeError, ValueError):
        return 3


def sc_temperature() -> float:
    """self-consistency sampling temperature. default 0.3 (약간만 분산)."""
    try:
        t = float(os.environ.get("CRYPTO_AINC_SC_TEMPERATURE", "0.3"))
        return max(0.0, min(1.0, t))
    except (TypeError, ValueError):
        return 0.3


# ── 응답 스키마 ──────────────────────────────────────────────────────────────


_REQUIRED_KEYS: tuple[str, ...] = ("action", "confidence")


def _mgmt_schema() -> dict[str, Any]:
    """P3 (2026-06-12) 관리 LLM 응답 JSON Schema (GBNF schema-constrained decoding).

    - ``action`` 은 ACTIONS enum 으로 제약(허용 외 액션 토큰 자체 차단). required = _REQUIRED_KEYS
      (action·confidence) 파생 — parse_response 가 나머지(reasoning/params/next_review/risk_flags)를
      안전 기본값으로 채우므로 누락 허용(optional).
    - ``params`` 는 *free-form object*(``{"type":"object"}``) — 액션별 키(new_sl/trail_atr_mult/
      exit_ratio 등)가 다르므로 schema 로 고정하지 않고, *값 검증·클램프는 sanitize_response 가
      서버측 SSOT* 로 강제(GPT 구조감사: schema 는 구문 보장이지 런타임 안전 대체 아님). 즉 schema 는
      "키 존재·action 유효성"만 보장하고, 가격/SL후퇴금지/tier/kill/거리cap 은 기존 clamp 가 유지.
    """
    return {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "confidence": {"type": "number"},
            "reasoning": {"type": "string"},
            "params": {"type": "object"},
            "next_review_in_min": {"type": "integer"},
            "risk_flags": {"type": "array", "items": {"type": "string"}},
        },
        "required": list(_REQUIRED_KEYS),
    }


# ── L2 sanity ────────────────────────────────────────────────────────────────


def _is_long(side: str) -> bool:
    return side.upper() == "LONG"


def sanitize_response(
    response: LLMReviewResponse,
    position: PositionSnapshot,
    constraints: SafetyConstraints,
) -> LLMReviewResponse:
    """L2 sanity 검증. 위반 시 보수 액션으로 강등.

    원본 dataclass 가 frozen — `dataclasses.replace` 로 새 인스턴스 반환.
    """
    import dataclasses as _dc

    risk_flags = list(response.risk_flags)
    params = dict(response.params)
    action = response.action

    long = _is_long(position.side)
    entry = float(position.entry)
    current = float(position.current)

    # ── new_sl 검증 (SL 후퇴 방지 + max_sl_pct) ────────────────────────────
    new_sl = params.get("new_sl")
    if new_sl is not None:
        try:
            new_sl_f = float(new_sl)
        except (TypeError, ValueError):
            params.pop("new_sl", None)
            risk_flags.append("invalid_sl_value")
        else:
            # SL 후퇴 검사 (constraints.no_sl_retreat)
            if constraints.no_sl_retreat:
                # LONG: new_sl 은 기존 sl 보다 같거나 위. SHORT 은 반대.
                if long and new_sl_f < position.sl:
                    risk_flags.append("sl_retreat_blocked")
                    params.pop("new_sl", None)
                    if action == "TIGHTEN_SL":
                        action = "HOLD"
                elif (not long) and new_sl_f > position.sl:
                    risk_flags.append("sl_retreat_blocked")
                    params.pop("new_sl", None)
                    if action == "TIGHTEN_SL":
                        action = "HOLD"
            # max_sl_pct: 현재가 대비 SL 거리 cap
            if "new_sl" in params:
                dist_pct = abs(current - new_sl_f) / current if current else 0.0
                if dist_pct > constraints.max_sl_pct:
                    risk_flags.append("sl_distance_exceeds_cap")
                    params.pop("new_sl", None)
                    if action == "TIGHTEN_SL":
                        action = "HOLD"

    # ── addon_qty_ratio cap ───────────────────────────────────────────────
    if action == "ADD_PARTIAL":
        ratio = params.get("addon_qty_ratio")
        try:
            ratio_f = float(ratio) if ratio is not None else 0.0
        except (TypeError, ValueError):
            ratio_f = 0.0
        # 누적 cap: (qty + addon) / initial_qty ≤ max_addon_qty_mult
        future_total = position.qty + (position.initial_qty * ratio_f)
        if position.initial_qty > 0 and future_total / position.initial_qty > constraints.max_addon_qty_mult:
            # cap 까지 줄임
            allowed = max(0.0, constraints.max_addon_qty_mult * position.initial_qty - position.qty)
            new_ratio = allowed / position.initial_qty if position.initial_qty > 0 else 0.0
            if new_ratio <= 0.001:
                action = "HOLD"
                params.pop("addon_qty_ratio", None)
                risk_flags.append("addon_cap_reached")
            else:
                params["addon_qty_ratio"] = round(new_ratio, 4)
                risk_flags.append("addon_capped")

    # ── exit_ratio clamp ─────────────────────────────────────────────────
    if action == "PARTIAL_EXIT":
        try:
            ex = float(params.get("exit_ratio", 0.0) or 0.0)
        except (TypeError, ValueError):
            ex = 0.0
        ex = max(0.0, min(1.0, ex))
        if ex <= 0.001:
            action = "HOLD"
            risk_flags.append("exit_ratio_zero")
        else:
            params["exit_ratio"] = round(ex, 4)

    # ── trail_atr_mult clamp [0.5, 10.0] (TRAIL_LOOSE / TRAIL_TIGHT) ─────
    if action in ("TRAIL_LOOSE", "TRAIL_TIGHT"):
        try:
            mult = float(params.get("trail_atr_mult", 0.0) or 0.0)
        except (TypeError, ValueError):
            mult = 0.0
        if mult <= 0:
            # invalid → HOLD (LLM 응답에 핵심 param 누락)
            action = "HOLD"
            risk_flags.append("trail_mult_missing")
        else:
            clamped = max(0.5, min(10.0, mult))
            if clamped != mult:
                risk_flags.append("trail_mult_clamped")
            params["trail_atr_mult"] = round(clamped, 3)

    # ── hedge_qty_ratio cap (≤ 0.5) ──────────────────────────────────────
    if action == "HEDGE_SMALL":
        try:
            hr = float(params.get("hedge_qty_ratio", 0.0) or 0.0)
        except (TypeError, ValueError):
            hr = 0.0
        hr = max(0.0, min(0.5, hr))
        if hr <= 0.001:
            action = "HOLD"
            risk_flags.append("hedge_ratio_zero")
        else:
            params["hedge_qty_ratio"] = round(hr, 4)

    # ── new_tp1/tp2 거리 cap ─────────────────────────────────────────────
    for tp_key in ("new_tp1", "new_tp2"):
        if tp_key in params:
            try:
                tp_f = float(params[tp_key])
            except (TypeError, ValueError):
                params.pop(tp_key)
                risk_flags.append(f"invalid_{tp_key}")
                continue
            dist_pct = abs(tp_f - current) / current if current else 0.0
            if dist_pct > constraints.max_tp_distance_pct:
                risk_flags.append(f"{tp_key}_distance_exceeds_cap")
                params.pop(tp_key)

    # ── IMP-370: horizon 액션 필수 param backstop ────────────────────────
    # EXTEND_HORIZON/DOWNGRADE_HORIZON 은 executor 에서 유효 tp 없이도
    # trade_style 을 swing/scalp 으로 무조건 전환한다(action_executor _dispatch).
    # 위 cap/validity 검사로 new_tp2/new_tp1 이 제거되면 "근거 없는 style flip" 이
    # 되므로 HOLD 로 강등해 sanitize 가 진짜 backstop 이 되게 한다(compact prompt 가
    # 수치 스펙을 생략해 노출이 커진 케이스 포함; 기존 full prompt 의 잠재 결함도 해소).
    if action == "EXTEND_HORIZON" and "new_tp2" not in params:
        action = "HOLD"
        risk_flags.append("extend_horizon_no_valid_tp2")
    elif action == "DOWNGRADE_HORIZON" and "new_tp1" not in params:
        action = "HOLD"
        risk_flags.append("downgrade_horizon_no_valid_tp1")

    return _dc.replace(
        response,
        action=action,
        params=params,
        risk_flags=risk_flags[:10],
    )


# ── Dual 호출 ────────────────────────────────────────────────────────────────


def _call_one_model(
    role: ModelRole,
    prompt: str,
    *,
    out: dict,
    key: str,
) -> None:
    """단일 모델 호출 — threading worker."""
    try:
        parsed, meta = generate_json(
            role, prompt, required_keys=_REQUIRED_KEYS,
            schema=_mgmt_schema() if gbnf_schema_enabled() else None,
        )
        out[key] = (parsed, meta)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[llm_reviewer] worker fail role=%s err=%s", role.value, exc)
        out[key] = (None, {"model": "", "role": role.value, "latency_ms": 0.0, "fallback_reason": str(exc)})


def _fallback_hold(reason: str, position_side: str) -> LLMReviewResponse:
    flags = ["llm_dual_fail"]
    short_reason = reason.split("(")[0].strip()
    if short_reason and short_reason != "llm_dual_fail":
        flags.append(f"dual_{short_reason}")
    return LLMReviewResponse(
        action="HOLD",
        confidence=0.0,
        reasoning=f"fallback: {reason}",
        params={},
        next_review_in_min=5,
        risk_flags=flags[:10],
        llm_model="",
        llm_latency_ms=0.0,
        fallback=True,
    )


def dual_review(req: LLMReviewRequest) -> LLMReviewResponse:
    """LLM 리뷰 진입점 — env 모드 분기.

    - ``self_consistency`` (default): 단일 모델 N회 호출 → 다수결.
    - ``dual``: A/B 모델 병렬 합의 (legacy).

    함수 시그니처 유지 (orchestrator 호환).
    """
    if review_mode() == "self_consistency":
        return self_consistency_review(req)
    return _dual_model_review(req)


def _dual_model_review(req: LLMReviewRequest) -> LLMReviewResponse:
    """Legacy dual A/B 합의 (메모리 충분 시 사용)."""
    prompt = build_prompt(req)
    out: dict[str, tuple[Optional[dict], dict]] = {}

    t_a = threading.Thread(
        target=_call_one_model,
        args=(ModelRole.REALTIME_A, prompt),
        kwargs={"out": out, "key": "a"},
    )
    t_b = threading.Thread(
        target=_call_one_model,
        args=(ModelRole.REALTIME_B, prompt),
        kwargs={"out": out, "key": "b"},
    )
    t_a.start()
    t_b.start()
    t_a.join()
    t_b.join()

    parsed_a, meta_a = out.get("a", (None, {}))
    parsed_b, meta_b = out.get("b", (None, {}))

    return _consensus_from_pair(parsed_a, meta_a, parsed_b, meta_b, req)


def self_consistency_review(
    req: LLMReviewRequest,
    *,
    n_samples: Optional[int] = None,
    temperature: Optional[float] = None,
) -> LLMReviewResponse:
    """단일 모델 N회 sampling → 다수결 합의 (Wang et al. 2022).

    - 동일 prompt를 POSITION_MANAGER 모델로 N회 호출 (temperature>0 으로 분산; IMP-371)
    - 액션별 그룹화 → 과반수 액션 채택
    - 그룹 내 평균 confidence ≥ threshold → 발주
    - 과반수 없거나 conf 부족 → fallback HOLD (단 TIGHTEN_SL 1개 이상 → 안전 우선)
    """
    n = n_samples if n_samples is not None else sc_n_samples()
    temp = temperature if temperature is not None else sc_temperature()

    prompt = build_prompt(req)
    responses: list[LLMReviewResponse] = []
    last_meta: dict = {}
    # P3: GBNF schema-constrained decoding(키 누락 0). flag OFF → None=기존 format='json'.
    _schema = _mgmt_schema() if gbnf_schema_enabled() else None

    for i in range(n):
        try:
            parsed, meta = generate_json(
                ModelRole.POSITION_MANAGER,  # IMP-371: 관리 LLM 을 진입(REALTIME_A)과 분리
                prompt,
                required_keys=_REQUIRED_KEYS,
                temperature=temp,
                schema=_schema,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[self_consistency] sample %d/%d fail: %s", i + 1, n, exc)
            continue
        last_meta = meta
        if parsed is None:
            continue
        resp = parse_response(parsed, meta)
        if resp is not None:
            responses.append(resp)

    return _consensus_from_n_samples(responses, req, total=n, last_meta=last_meta)


def _consensus_from_n_samples(
    responses: list[LLMReviewResponse],
    req: LLMReviewRequest,
    *,
    total: int,
    last_meta: dict,
) -> LLMReviewResponse:
    """N samples → 다수결 → 합의 응답."""
    if not responses:
        return _fallback_hold(
            f"sc_all_fail(n={total})",
            req.position.side,
        )

    # 액션별 카운트
    from collections import Counter

    action_counts = Counter(r.action for r in responses)
    top_action, top_count = action_counts.most_common(1)[0]
    needed = total // 2 + 1  # 과반수 (총 N 기준)

    # 과반수 미달 — TIGHTEN_SL 우선 안전 채택
    if top_count < needed:
        for r in responses:
            if r.action == "TIGHTEN_SL":
                sanitized = sanitize_response(
                    _mark_fallback(r, reason="sc_no_majority_safer"),
                    req.position,
                    req.constraints,
                )
                return sanitized
        return _fallback_hold(
            f"sc_no_majority(n={total} got={len(responses)} top={top_action}={top_count})",
            req.position.side,
        )

    # 다수결 그룹 추출
    majority = [r for r in responses if r.action == top_action]
    avg_conf = sum(r.confidence for r in majority) / len(majority)

    threshold = min_agree_confidence()
    if avg_conf < threshold:
        return _fallback_hold(
            f"sc_low_conf(avg={avg_conf:.2f}<{threshold:.2f})",
            req.position.side,
        )

    # safer params — 다수결 그룹 내 페어와이즈 reduce
    winner = majority[0]
    for r in majority[1:]:
        winner = _pick_safer_params(winner, r)

    merged_model = f"sc_n={total}_got={len(responses)}_maj={top_count}"
    merged_latency = max(r.llm_latency_ms for r in majority)
    merged = _replace_response(
        winner,
        confidence=round(avg_conf, 4),
        llm_model=merged_model,
        llm_latency_ms=merged_latency,
    )
    return sanitize_response(merged, req.position, req.constraints)


def _consensus_from_pair(
    parsed_a: Optional[dict],
    meta_a: dict,
    parsed_b: Optional[dict],
    meta_b: dict,
    req: LLMReviewRequest,
) -> LLMReviewResponse:
    """Dual 결과 → 합의 응답. 분리해서 단위테스트 용이성 확보."""
    resp_a = parse_response(parsed_a, meta_a) if parsed_a else None
    resp_b = parse_response(parsed_b, meta_b) if parsed_b else None

    # 둘 다 실패
    if resp_a is None and resp_b is None:
        return _fallback_hold("dual_timeout", req.position.side)

    # 한쪽만 응답 — 단독 진행 (HOLD 강제 X)
    if resp_a is None:
        sanitized = sanitize_response(resp_b, req.position, req.constraints)  # type: ignore[arg-type]
        return _mark_fallback(sanitized, reason="b_only")
    if resp_b is None:
        sanitized = sanitize_response(resp_a, req.position, req.constraints)
        return _mark_fallback(sanitized, reason="a_only")

    # 둘 다 응답 — 합의 검사
    threshold = min_agree_confidence()
    avg_conf = (resp_a.confidence + resp_b.confidence) / 2.0

    if resp_a.action == resp_b.action and avg_conf >= threshold:
        # 일치 — 더 보수적인 params 채택 (예: addon_qty_ratio 작은 쪽 / exit_ratio 큰 쪽)
        winner = _pick_safer_params(resp_a, resp_b)
        merged_model = f"{resp_a.llm_model}+{resp_b.llm_model}"
        merged = _replace_response(
            winner,
            confidence=round(avg_conf, 4),
            llm_model=merged_model,
            llm_latency_ms=max(resp_a.llm_latency_ms, resp_b.llm_latency_ms),
        )
        return sanitize_response(merged, req.position, req.constraints)

    # 불일치 또는 confidence 부족
    # 단, TIGHTEN_SL 처럼 보수적 액션 한쪽이라도 있으면 안전 우선 채택
    conservative = conservative_action_on_disagreement()
    if conservative == "TIGHTEN_SL":
        for r in (resp_a, resp_b):
            if r.action == "TIGHTEN_SL":
                return sanitize_response(_mark_fallback(r, reason="disagree_safer"), req.position, req.constraints)

    return _fallback_hold(
        f"disagree(a={resp_a.action} b={resp_b.action} avg_conf={avg_conf:.2f}<{threshold})",
        req.position.side,
    )


def _pick_safer_params(a: LLMReviewResponse, b: LLMReviewResponse) -> LLMReviewResponse:
    """동일 액션 — 더 보수적인 params 선택."""
    if a.action != b.action:
        return a
    p_a = dict(a.params)
    p_b = dict(b.params)
    if a.action == "ADD_PARTIAL":
        # 작은 ratio 채택
        try:
            ra = float(p_a.get("addon_qty_ratio", 0.0) or 0.0)
            rb = float(p_b.get("addon_qty_ratio", 0.0) or 0.0)
            return a if ra <= rb else b
        except (TypeError, ValueError):
            return a
    if a.action == "PARTIAL_EXIT":
        # 더 많이 청산하는 쪽 (안전)
        try:
            ra = float(p_a.get("exit_ratio", 0.0) or 0.0)
            rb = float(p_b.get("exit_ratio", 0.0) or 0.0)
            return a if ra >= rb else b
        except (TypeError, ValueError):
            return a
    if a.action == "HEDGE_SMALL":
        try:
            ra = float(p_a.get("hedge_qty_ratio", 0.0) or 0.0)
            rb = float(p_b.get("hedge_qty_ratio", 0.0) or 0.0)
            return a if ra <= rb else b
        except (TypeError, ValueError):
            return a
    # 그 외 — 첫 모델 채택
    return a


def _mark_fallback(resp: LLMReviewResponse, reason: str) -> LLMReviewResponse:
    return _replace_response(
        resp,
        fallback=True,
        risk_flags=list(resp.risk_flags) + [f"dual_{reason}"],
    )


def _replace_response(resp: LLMReviewResponse, **changes) -> LLMReviewResponse:
    import dataclasses as _dc
    return _dc.replace(resp, **changes)
