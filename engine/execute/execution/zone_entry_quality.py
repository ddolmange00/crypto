"""engine/execute/execution/zone_entry_quality.py — zone fire-시점 보조게이트 (adx/alt/micro).

[방향 재설계 2026-06-15, 도리#1/#6] 게이트 mode 토글(_gate_mode + CRYPTO_ZONE_*_GATE_MODE) 폐기.
게이트는 '켜고/끄는' 토글이 아니라 *종류*에 따라 거동이 코드로 고정된다(도리#6: default-off/observe
토글 없음 — mainnet 실거래만 차단). 종류 구분 기준 = **진입 side 를 입력으로 쓰는가**:

  · 품질/추세강도(side 무관) → **score_penalty 감점**(S4b: 과거 binary 하드블록 → score 합류).
      - adx: 추세강도(ADX) — long/short 대칭. 추세추종 엔진만 대상(counter-trend 면제 — 저-ADX 가
        정상인 역추세/지지반등 zone 보호).
      - alt 품질종류: liquidity(스프레드·거래대금·청산리스크·오더북결측) / rvol_low(거래량) /
        score_low(점수임계) / grade_c(복합 저품질). 알트 도메인 실행/유동성 사실(방향 의견 0).
  · 방향성(side 를 입력으로 쓰는 것) → 감점/enforce 금지(도리#1: 방향은 S/R 이 결정. regime/MTF/flow/BTC
    는 confluence.score 소프트 가중만이지 하드 veto 가 아니다). 기록만 한다(차단하지 않음):
      - alt 방향종류: btc_misalign(BTC방향 vs side) / orderflow_opposite(flow vs side) /
        squeeze(숏 전용 스퀴즈, alt_gate.py:592 side=='short') / funding_extreme(군집).
        soft 경로 = market_bias / confluence.score.
      - micro opposite-orderflow: fire-시점 역압(side 의존). soft 경로 = scan 시점
        confluence.score.score_micro_by_tier.

반환 {"block"(=항상 False), "block_reason", "score_penalty", "penalty_breakdown",
      "observe":[{gate,would_block,kind,reason}], "source_engine","tier","trend_follow"}.

[score-ensemble 2026-06-26, S4b] 품질/추세강도(alt 품질·adx)도 더는 *독립 fire-차단*(binary veto)하지
않는다 — 그게 곱붕괴/TC파괴로 fill≈0 를 만든 근본(ENTRY_GATE_ARCHITECTURE_REDESIGN.md). 대신
``score_penalty`` 로 합류 → executor 가 gate_score 에서 차감 후 *단일* classify_grade 가 판정(한 차원
약세를 다른 차원이 보상). block 은 항상 False(안전 hard 는 pipeline coord·thesis D2·risk_engine 별도).
observe 리스트는 journal 기록(차단 아님).

순수 read-only(주문 X). 임계: penalty 만 신설(_ENTRY_QUALITY_PENALTY_DEFAULT=10, 문헌 prior·env).
"""
from __future__ import annotations

import logging
import math
import os
from typing import Any, Dict

logger = logging.getLogger(__name__)

# ── score-ensemble 강등 penalty (S4b, ENTRY_GATE_ARCHITECTURE_REDESIGN.md §갈아엎기) ──
# directional/quality 게이트(alt 품질·adx)가 *독립 fire-차단*(binary veto = 곱붕괴/TC파괴 = fill≈0,
# 2026-06-26 진단)하는 대신 analysis_score 감점으로 합류 → executor 가 차감 후 단일 classify_grade 판정.
# 1차 equal-weight prior(연구: 단순 equal 가중이 정교 최적가중을 자주 이김 — Numin/ICAIF; 정교 IC가중은
# forward-IC 측정 후 Stage2). default 10 ≈ 1 grade-band(cutoff~55-75, A=75/A+=85) → 강신호 1-miss 생존,
# 약신호 or 2+ miss 차단(soft-AND). env override = forward 보정 대상(직관 동결 아님, feedback_0a).
# ⚠️ 안전: penalty 는 directional/quality 만(설계 §score 후보). 안전 불변식(coord/SL/RR<1/risk/kill)은
# 별도 hard cascade(pipeline coord·thesis D2·risk_engine) — 절대 penalty 로 강등 안 함.
_ENTRY_QUALITY_PENALTY_DEFAULT = 10.0


def _quality_penalty() -> float:
    try:
        v = float(os.getenv("CRYPTO_ENTRY_QUALITY_PENALTY", _ENTRY_QUALITY_PENALTY_DEFAULT))
    except (TypeError, ValueError):
        return _ENTRY_QUALITY_PENALTY_DEFAULT
    # inf/nan/음수 = 오설정 footgun(inf 면 전건 차단) → default 폴백(fail-OPEN 보수, deep-review S3).
    if not math.isfinite(v) or v < 0:
        return _ENTRY_QUALITY_PENALTY_DEFAULT
    return v

# alt 품질종류(side 무관) — 상시 enforce. 방향종류(btc_misalign/orderflow_opposite/squeeze/
# funding_extreme/other)는 도리#1 로 enforce 제외(soft 경로 = market_bias / confluence.score).
# 화이트리스트(blacklist 아님): 'side 를 입력으로 안 쓴다'가 증명된 종류만 하드블록.
_ALT_QUALITY_KINDS = frozenset({"liquidity", "rvol_low", "score_low", "grade_c"})

# ⚠️ kind-whitelist 만으론 부족(Codex S1 2026-06-15): _classify_block_kind(alt_gate.py:69)이 *복합/
# side-의존* reason 에 단일 kind 를 부여 → 방향성분이 품질 kind 껍데기로 새어 enforce 될 수 있다:
#   ① "btc_misaligned(down) + low_score(45)"(alt_score.py:294, side 사용) → "low_score" 가
#      "btc_misalign" 보다 먼저 매칭(alt_gate.py:91 vs :93) → kind="score_low"(품질 껍데기).
#   ② "phase_2d_hard_gate: liquidation_risk … side=long"(alt_gate.py:400, side 사용) → kind="liquidity".
# → reason 에 방향성 토큰이 하나라도 있으면 *순수 품질이 아니다* → enforce 제외(도리#1). 이중 가드.
_DIRECTIONAL_REASON_TOKENS = ("btc_misalign", "liquidation_risk", "orderflow_misalign",
                              "squeeze", "funding_extreme")


def _is_trend_following(engine: str) -> bool:
    """G2 SSOT 재사용(regime_side_gate._TREND_FOLLOWING). 추세추종 엔진만 adx 대상 —
    reversal/지지반등/contrarian 면제(저-ADX 가 정상인 역추세 zone 보호). import 실패→면제(과차단 금지)."""
    try:
        from engine.execute.execution.regime_side_gate import _TREND_FOLLOWING
        return str(engine or "") in _TREND_FOLLOWING
    except Exception:  # noqa: BLE001 — import 드리프트 시 면제(보수)
        return False


def evaluate_zone_aux_gates(signal: Any, snapshot: Any, btc_snapshot: Any) -> Dict[str, Any]:
    """zone fire-시점 alt/micro/adx 보조게이트 평가.

    품질/추세강도 게이트(adx·alt 품질종류)는 상시 enforce(하드블록), 방향성 게이트(alt 방향종류·
    micro opposite-orderflow)는 기록만(도리#1 — soft 경로는 confluence.score). 반환 dict 의
    block=True 는 품질 enforce 하드블록일 때만. observe 리스트는 journal/cohort 용 would-block 기록.
    """
    side = str(getattr(signal, "side", "") or "").lower()
    symbol = str(getattr(signal, "symbol", "") or "")
    # ⚠️ source_engine (engine_name='ZoneScenario' 아님) — polarity SSOT lookup 정합.
    source_engine = str(getattr(signal, "source_engine", "") or getattr(signal, "engine_name", "") or "")
    observe = []
    # S4b: enforced_block(binary veto) → score_penalty(합류). 안전 불변식 아님(품질/추세강도만).
    # S4a 토대 재사용(ScorePenaltyLedger): 누적·breakdown SSOT(S4c~ 도 동일 ledger 합류 예정).
    from engine.decide.signal.score_funnel import ScorePenaltyLedger
    ledger = ScorePenaltyLedger()

    def _emit_penalty(gate: str, reason: str) -> None:
        pen = _quality_penalty()
        if not ledger.add(gate, pen, reason):   # pen<=0/비유한 = no-op(ledger 가드)
            return
        try:
            from engine.decide.signal.score_funnel import record_funnel
            record_funnel("zone_aux." + gate, "penalty", path="fire", symbol=symbol,
                          side=side, penalty=pen, reason=reason)
        except Exception:  # noqa: BLE001 — 텔레메트리 실패가 fire 경로 안 깸
            pass

    try:
        from engine.decide.signal.tier_classifier import classify_symbol_tier
        tier = classify_symbol_tier(symbol)
    except Exception:  # noqa: BLE001 — tier 미상은 게이트 graceful(small-alt 정책으로 흡수)
        tier = ""
    trend_follow = _is_trend_following(source_engine)

    # ── alt gate: 품질종류만 enforce(방향종류는 기록만, 도리#1). BTC tier 는 alt_gate 내부서 auto no-op ──
    try:
        from engine.decide.signal.alt_gate import evaluate_alt_gate
        _ar = evaluate_alt_gate(signal, snapshot, btc_snapshot)
        _wb = not bool(getattr(_ar, "passed", True))
        _kind = str(getattr(_ar, "block_kind", "") or "")
        _reason = str(getattr(_ar, "block_reason", "") or "")
        _reason_l = _reason.lower()
        # 이중 가드: kind 가 품질 화이트리스트 ∧ reason 에 방향성 토큰이 하나도 없을 때만 순수 품질.
        _quality = (_kind in _ALT_QUALITY_KINDS
                    and not any(_tok in _reason_l for _tok in _DIRECTIONAL_REASON_TOKENS))
        observe.append({"gate": "alt", "would_block": _wb, "kind": _kind, "reason": _reason})
        if _wb and _quality:   # 품질종류(side 무관) → score 감점(독립 차단 X). 방향종류는 통과(도리#1).
            _emit_penalty("alt." + (_kind or "quality"), "alt:" + (str(getattr(_ar, "block_reason", "") or _kind)))
    except Exception as _e:  # noqa: BLE001 — fail-OPEN(loud)
        logger.error("[zone_aux_gate] alt fail-open %s: %s", symbol, _e)

    # ── micro gate: opposite-orderflow = side 의존 방향성 → enforce 금지(도리#1). fire-시점 provenance 기록만.
    #    soft 경로 = scan 시점 confluence.score.score_micro_by_tier. reversal(source_engine) 면제. ──
    if not trend_follow:
        observe.append({"gate": "micro", "would_block": False, "kind": "",
                        "reason": "exempt:counter_trend"})
    else:
        try:
            from engine.decide.signal.tiered_micro_scorer import check_micro_hard_block
            _micro = getattr(snapshot, "microstructure", None)
            _wb = bool(check_micro_hard_block(_micro, tier, side)) if _micro is not None else False
            observe.append({"gate": "micro", "would_block": _wb, "kind": "micro_directional",
                            "reason": "micro_opposite_orderflow" if _wb else ""})
            # 도리#1: side 의존 방향성 → enforced_block 설정 안 함(soft 경로 = confluence.score).
        except Exception as _e:  # noqa: BLE001 — fail-OPEN(loud)
            logger.error("[zone_aux_gate] micro fail-open %s: %s", symbol, _e)

    # ── adx gate: 추세강도(품질, side 무관) → 상시 enforce. counter-trend 면제(저-ADX 정상). ──
    if not trend_follow:
        observe.append({"gate": "adx", "would_block": False, "kind": "",
                        "reason": "exempt:counter_trend"})
    else:
        try:
            from engine.decide.signal.tier_entry_filter import check_adx_tier
            _hb, _sd, _reason = check_adx_tier(snapshot, tier)
            _wb = bool(_hb)
            observe.append({"gate": "adx", "would_block": _wb, "kind": "adx_hard_block",
                            "reason": str(_reason or "")})
            if _wb:   # 추세강도(품질, side 무관) → score 감점(AQR sin-a-little: regime=연속 틸트, binary veto 아님)
                _emit_penalty("adx", str(_reason or "adx_hard_block"))
        except Exception as _e:  # noqa: BLE001 — fail-OPEN(loud)
            logger.error("[zone_aux_gate] adx fail-open %s: %s", symbol, _e)

    # block 은 항상 False(품질/추세강도 = score 합류, 독립 fire-차단 폐기). 안전 hard 는 pipeline/thesis/risk.
    return {"block": False, "block_reason": "", "score_penalty": ledger.total(),
            "penalty_breakdown": [{"gate": c.gate, "points": c.points, "reason": c.reason}
                                  for c in ledger.breakdown()],
            "observe": observe,
            "source_engine": source_engine, "tier": tier, "trend_follow": trend_follow}


__all__ = ["evaluate_zone_aux_gates"]
