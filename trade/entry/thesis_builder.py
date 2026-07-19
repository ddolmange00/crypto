"""engine/decide/thesis/thesis_builder.py — Phase 1.5 ThesisBuilder (Observe→Scenario→**Thesis**→Order).

대표님 재설계(2026-06-14): ADA 사고 본질 = "생각이 틀린 게 아니라 *생각이 주문으로 전달 안 됨*".
`_build_decision_context`(engine_profile)가 산출하는 30여 결정론 스칼라(regime_verdict/eligibility/
EQS/approach…)가 주문경로(build_scenario_signal→execute_signal) 어디서도 안 읽혔다. ThesisBuilder 가
그 단절 다리 — 주문 직전 이미-산출된 신호를 *구조화된 Thesis* 로 합성한다. **[S4c score-ensemble]
이제 HARD disqualifier(eqs_poor=RR<1·coord·미지 토큰=fail-closed)만 발주를 차단(is_valid=False)하고,
SOFT(approach_panic)는 차단 대신 score_penalty 로 강등 → executor classify_grade 합류(곱붕괴 해소).**

⚠️ **결정론 불변:** LLM 호출 0건. 이미 산출된 스칼라의 재배선/재산출만(AI Native 관리층과 무관).
⚠️ **이중평가 금지(설계 핵심):** zone fire 는 이미 executor.execute_signal 풀게이트(SEQ/fee_edge/
   regime_side/duplicate/kill/risk)를 통과한다 → ThesisBuilder 는 그것들을 *재평가하지 않는다*.
   - regime momentum-block(D3) = **[방향 재설계 site3, 도리#1] hard-veto 폐기**. 구 v1(Worst-Pocket:
     trend-follow ∧ regime-block ∧ 4h 역행 → REJECT)은 regime 이 방향을 막는 것이라 폐기. 추세추종 counter-
     trend 도 발화하고, regime_verdict_fire 는 journal/observe(소프트 컨텍스트)로만 fresh-recompute. regime
     방향영향은 confluence.score 가중(site1)으로만.
   - 그룹 B(fire-시점 snapshot 재계산): EQS RR(fire mark)·approach_character. (over_extension=executor SSOT, S4c.)
   - eligibility(D4): **observe-only(veto 아님, defer)** — 데이터-게이팅 폐기(도리#2: 진입확립 전 데이터=쓰레기).
     elig 필드는 Thesis 보존(journal/표시)하되 is_valid 미반영.
   - regime *방향* hard-block: confluence(site1)·regime_side_gate(site2)·D3(site3) 전부 폐기 — regime 은 방향 veto 아님.
   ThesisBuilder HARD veto(활성) = **D2(RR geometry, eqs_poor=RR<1)만**. D6(approach panic)=SOFT(감점, S4c).
   D7(over_ext)=**thesis 미평가**(S4c: executor._apply_over_extension_gate SSOT, 이중평가 회피 — R9 default
   OFF=dormant). D3 regime·D4 elig·D5 conviction = veto 아님(soft/observe/OFF). 미지 disqualifier = HARD(fail-closed).

임계 원칙(0-A): 새 직관 임계 금지 — 전부 기존 캘리브값 재사용(SEQ RR SSOT·regime momentum 셀 버킷).

S3: fire-시점 veto **배선됨**(행동변경 키스톤). **배선 위치 = `trade/strategy/scenario/pipeline.py`
`evaluate_scenario_fire_prechecks`**(2026-06-16 bot.py→pipeline 이전, bot.py 직접참조 0). execute *전*
build_thesis 호출 → is_valid=False 면 "blocked" 반환 → scenario_queue 가 leg revert+retry(무발주). 모든
disqualifier 는 fire-시점 fresh(stale carry veto 0). recompute/게이트 예외는 전부 fail-soft(over-block·
crash 금지, G5; thesis build 예외 자체는 2026-06-21 Codex S1 로 fail-CLOSED=skip). risk_engine.kill_switch 는
여전히 veto *후* 최종 게이트(우회 불가, G5).
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from trade.entry.entry_quality_score import (
    compute_rr, cost_r_from_geometry, grade_from_rr, is_deep_negative_ev,
)

logger = logging.getLogger("crypto.engine.decide.thesis.thesis_builder")

# confidence 순위용 EQS rank (⚠️ 표시/순위 전용 — veto 아님. is_valid 은 disqualifier 로만 판정.
# cohort 검증값 아니라 conviction(S2 운반) 부재 시 폴백일 뿐. D-conf 안전default = "순위신호만").
_GRADE_RANK = {"good": 0.8, "fair": 0.6, "weak": 0.4, "poor": 0.2}

# ── score-ensemble (S4c): SOFT 화이트리스트만 감점-강등, 그 외(eqs_poor/coord/미지 토큰)는 전부 HARD(binary
#    차단). **fail-closed**(deep-review S3): 미래 추가될 disqualifier 는 명시적으로 SOFT 분류되기 전까지 자동
#    HARD = 안전(미상 토큰이 조용히 발주를 허용하지 않음). SOFT = D6 approach_panic(미시구조 붕괴 시그니처)만.
#    ⚠️ over_extension(D7)은 SOFT 후보지만 executor._apply_over_extension_gate 가 SSOT(이중평가 회피) — thesis
#    에서 평가하지 않는다(deep-review S2: thesis-soft + executor-hard 이중게이트 비대칭 해소). over_ext score화는
#    executor 단일경로에서 별도 슬라이스(현재 default OFF=dormant, 데이터반증 R9).
_SOFT_DISQ = frozenset({"approach_panic"})


@dataclass(frozen=True)
class Thesis:
    """주문 직전 결정론 집계 산출물. disqualifiers 비어야만 주문 허용(is_valid)."""

    symbol: str
    side: str                                   # "long" | "short"
    source_engine: str                          # 원엔진(scenario_fire 가 ZoneScenario 로 찍기 전 본명)
    decision_id: str                            # 경험체인 join
    thesis: List[str]                           # 찬성 근거(진입방향 동의)
    disqualifiers: List[str]                    # 막을 이유(그룹 A·B 판정 결과) — 비어야 발주
    entry_zone: Tuple[float, float]             # (target_lo, target_hi)
    sl: float                                   # structural_sl
    tp: List[float]                             # [structural tp ...]
    rr: Optional[float]                         # fire mark 기준 재산출 RR(그룹 B)
    style: str                                  # rec.trade_style (강제는 Phase4 defer)
    confidence: float                           # 순위신호(veto 아님)
    eqs: Optional[str]                          # eqs grade(good/fair/weak/poor)
    # E7(2026-07-12, 백서 04 S4): conviction/n_bases/entry_evidence record-only 필드 삭제 — pipeline 소비 0
    #   (is_valid/발주 판정 미사용, AUC≈0.49 무변별). conviction 은 confidence(순위신호, _compute_confidence)로만
    #   잔존. 산출·carry·로깅(EntryDecision→entry_decisions.jsonl·ScenarioRecord→queue journal)은 보존(재측정·rollup).
    scenario: Dict[str, Dict[str, float]] = field(default_factory=dict)   # A/B/C {p,target}
    block_reasons: List[str] = field(default_factory=list)                # fire-시점 momentum block_reasons(표시용)
    regime_verdict_fire: str = ""        # G3 fire-시점 fresh momentum verdict(allow/block/neutral/"") — 표시·재구성용

    @property
    def is_valid(self) -> bool:
        """유효 Thesis = **HARD disqualifier 없음(=SOFT 화이트리스트 밖 disq 0)** ∧ symbol ∧ side 정합 (S4c).
        과거엔 disqualifiers 가 하나라도 있으면 차단(곱붕괴). 이제 SOFT(approach_panic)만 score_penalty 로
        강등하고, eqs_poor(RR<1)·coord·미지 토큰은 전부 binary 차단(fail-closed).
        (Codex S2: decision_id 미검사·confidence 절대임계 veto 안 함 — D-conf.)"""
        _hard = any(d not in _SOFT_DISQ for d in self.disqualifiers)
        return (not _hard) and bool(self.symbol) and self.side in ("long", "short")

    @property
    def soft_disqualifiers(self) -> List[str]:
        """차단하지 않고 score 감점만 하는 disqualifier(SOFT 화이트리스트) — D6 approach_panic."""
        return [d for d in self.disqualifiers if d in _SOFT_DISQ]

    @property
    def score_penalty(self) -> float:
        """soft disqualifier 합산 감점(>=0). executor 가 gate_score 에서 차감(zone_aux penalty 와 합류).
        값 SSOT = score_funnel.quality_penalty (1차 equal-weight prior, env override)."""
        n = len(self.soft_disqualifiers)
        if n <= 0:
            return 0.0
        from trade.entry.score_funnel import quality_penalty
        return float(n) * quality_penalty()

    def to_dict(self) -> dict:
        return asdict(self)


def _coords_valid(side: str, mark: float, sl: float, tp: float) -> bool:
    """좌표 무결성(scenario_fire 와 동일): long sl<mark<tp / short tp<mark<sl."""
    if not (mark > 0 and sl > 0 and tp > 0):
        return False
    return (sl < mark < tp) if side == "long" else (tp < mark < sl)


def _compute_confidence(conviction: float, eqs_grade: Optional[str]) -> float:
    """순위신호(veto 아님). conviction(carried, S2~) 우선, 없으면 EQS rank 폴백. 새 가중치 직관 아님
    (rank-only 표시용 — is_valid 은 disqualifier 로만 판정하므로 무해).
    슬라이스 D(2026-06-20): compute_conviction = |Score|·√BR_eff ∈[0,~2.45](구식 strength-합 [0,2.4]과
    동대역 — IC₀ 상수 생략으로 스케일 보존, Codex S2). 여기 min(1.0,·) clamp 는 구식과 동일하게 작동.
    confidence 는 veto-free rank-only 표시(절대임계 veto 없음, D-conf)."""
    base = float(conviction) if conviction and conviction > 0 else _GRADE_RANK.get(eqs_grade or "", 0.5)
    return round(max(0.0, min(1.0, base)), 4)


def _safe_float(x: Any, default: float = 0.0) -> float:
    """malformed rec 값(문자열 등)에도 build_thesis 가 crash 안 하게(Codex S2 fail-soft 보강)."""
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _is_trend_following(engine: str) -> bool:
    """G2 SSOT: regime_side_gate._TREND_FOLLOWING 재사용(손-재정의 금지). 추세추종 엔진만 momentum-block
    (D3) 대상 — reversal/support-bounce/contrarian(역추세) 엔진은 면제(bear/up_chop 서도 발화=반등보존,
    100%-숏 회귀 차단). import 실패·미상 엔진 → 보수적 면제(over-block 금지, regime_side legacy 와 정합)."""
    try:
        from trade.execute.regime_side_gate import _TREND_FOLLOWING
        return str(engine or "") in _TREND_FOLLOWING
    except Exception:  # noqa: BLE001 — import 드리프트 시 면제(과차단 금지)
        return False


def _recompute_momentum_verdict(snapshot: Any) -> Optional[dict]:
    """G3: fire-시점 fresh snapshot → momentum verdict 재계산(stale carry veto 금지). 순수·zero-network.

    입력 prep 는 engine_profile._build_decision_context(engine_profile.py:526-537)와 동일식 — bucketing
    SSOT=classify_momentum_verdict, cell SSOT=classify_regime_cell(직접=순수, tag_regime 의 disk hysteresis
    회피, safety G3), trend SSOT=trend_direction_from_candles. rvol 식만 1줄 mirror(드리프트 시 동기 필요).
    반환 dict(momentum_verdict/block_reasons/…) 또는 입력 전부 미상 시 None. 캔들 부족=입력 None→graceful.
    """
    from trade.observe.analysis.technical import trend_direction_from_candles
    from trade.observe.regime.regime_cell import classify_regime_cell
    from trade.observe.regime.regime_classifier import classify_momentum_verdict
    cell, _ = classify_regime_cell(snapshot)
    # unknown-sentinel 정규화(deep-review S3): classify_regime_cell 'unknown' ≠ classify_momentum_verdict
    #   _UNKNOWN('?') → 'unknown' 을 None 으로 넘겨야 '전입력 미상 → None' early-return 이 정상 발동(거짓
    #   non-None verdict 누수 차단). 'unknown'/'' → None.
    regime_label = cell if (cell and cell != "unknown") else None
    c1h = list(getattr(snapshot, "candles_1h", ()) or ())
    c4h = list(getattr(snapshot, "candles_4h", ()) or ())
    c15 = list(getattr(snapshot, "candles_15m", ()) or ())
    trend_1h = trend_direction_from_candles(c1h) if len(c1h) >= 51 else None
    trend_4h = trend_direction_from_candles(c4h) if len(c4h) >= 51 else None
    rvol_15m = None
    if len(c15) >= 21:
        vols = [float(getattr(c, "volume", 0.0) or 0.0) for c in c15]
        avg = sum(vols[-21:-1]) / 20.0
        rvol_15m = round(vols[-1] / avg, 3) if avg > 0 else None
    return classify_momentum_verdict(
        regime_label=regime_label, trend_1h=trend_1h, trend_4h=trend_4h, rvol_15m=rvol_15m,
        funding_rate=getattr(snapshot, "funding_rate", None),
        oi_change_pct=getattr(snapshot, "open_interest_change_pct", None),
    )


# [방향 재설계 site3, 도리#1] _thesis_misaligned 삭제 — D3 regime_block veto(유일 소비자) 폐기로 미사용.
# 진입 side 가 4h 추세와 반대여도(추세추종 counter-trend) 더 이상 차단 안 함. regime/추세는 소프트 가중만.


def build_thesis(
    rec: Dict[str, Any],
    leg: str,
    mark: float,
    snapshot: Optional[Any] = None,
) -> Tuple[Optional[Thesis], List[str]]:
    """scenario rec + fire 시점 mark/snapshot → (Thesis | None, 사유리스트).

    반환:
      (Thesis, [])         — 유효 Thesis(is_valid). 발주 허용.
      (Thesis, [사유...])  — disqualifier 비지 않음. 발주 보류(Thesis 는 journal 용으로 반환).
      (None,   [사유...])  — 좌표 무효/필수필드 결손. 발주 금지.

    순수함수(주문 X)·LLM 0·재계산 최소(rec 운반값 우선, 그룹 B 만 snapshot 재산출).
    snapshot=None → 그룹 B(approach/over_ext) skip(후방호환). 그룹 A 는 rec 필드 부재 시 미발화(S2 전).
    """
    side = str(rec.get("side") or "").lower()
    symbol = str(rec.get("symbol") or "")
    try:
        m = float(mark)
        sl = float(rec.get("structural_sl"))
        tp = float(rec.get("tp"))
    except (TypeError, ValueError):
        return None, ["coord_missing"]
    if not symbol or side not in ("long", "short"):
        return None, ["bad_side_or_symbol"]

    # D1 — 좌표 무결성(현 build_scenario_signal None 과 동치)
    if not _coords_valid(side, m, sl, tp):
        return None, ["coord_invalid"]

    disq: List[str] = []

    # D2 — EQS poor (fire RR < SEQ_RR_ABS_MIN). 그룹 B. compute_rr/grade SSOT 재사용(5중 추가 금지).
    # RC2-(D)(2026-06-29, 대표님 결정 ⓐ): 2-leg(enter2 보유)는 structural_sl 이 leg2 *아래* 라 leg1(mark)→
    #   deep-SL RR 이 계획 RR 을 과소평가 → enqueue(zone_scenario RC2 blended)는 통과했는데 fire 가 재veto
    #   = 2-leg 래더 발화불가(0-fill 기여). enqueue 와 *동일 SSOT* 로 정렬: 계획 평단(blended-avg = 실 leg1
    #   fill=mark + 계획 enter2, 정적 0.6/0.4 = ladder_weights default) 기준 RR. 깊은 SL 은 래더 계획(leg2)이
    #   정당화하며, leg1-only 손실은 leg_risk_budget(Σrisk=예산, leg1 몫)로 bound + SL 도달엔 enter2 선통과
    #   (=leg2 체결, 평단개선) 필요(gap-down 제외=드묾). 단일-leg(enter2 None)=mark 그대로(불변). ⓐ의
    #   "별도 tight leg1-SL"은 기하상 불가(leg1-floor>enter2→leg2前 stop·no-retreat 위반)라 *의도*만 실현.
    _rr_basis = m
    _e2 = rec.get("enter2")
    if _e2 is not None:
        try:
            _e2f = float(_e2)
            if _e2f > 0.0:
                from trade.execute.blended_avg_rr_gate import blended_avg_entry, STATIC_BLENDED_LEG_WEIGHTS
                _w1, _w2 = STATIC_BLENDED_LEG_WEIGHTS   # SSOT(갭감사 2026-06-30: enqueue/fire 0.6/0.4 통일)
                _rr_basis = blended_avg_entry([(_w1, m), (_w2, _e2f)]) or m
        except (TypeError, ValueError):
            _rr_basis = m
    rr = compute_rr(_rr_basis, sl, tp, side)
    eqs_grade = grade_from_rr(rr)   # confidence(_compute_confidence)·eqs 필드용 — 유지
    # D2 컷을 enqueue rr_poor(zone_scenario)와 **동일 EV SSOT**(is_negative_ev)로 통일 — enqueue↔fire
    # 이원화 제거(2-lens S2 latent, 2026-07-05).
    # EV Stage-2 P2: enqueue 와 **동일 p_win 소스**(resolve_entry_p_win — engine_health TTL 캐시,
    # fail-soft prior) 주입 — enqueue EV 통과 → fire 재거부 churn 방지(동일 engine/style → 동일 p_win).
    from trade.entry.win_prior import resolve_entry_p_win
    # E3(2026-07-12): fee/slippage cost_R 편입 — enqueue/seq 와 3점 동일 SSOT. _rr_basis/sl = compute_rr 와
    # 동일 geometry. funding 미주입(parity). cost_R>0 → EV 조임(fee_edge 등가 흡수, research §C filled BP=0).
    _d2_cost_r = cost_r_from_geometry(_rr_basis, sl, str(rec.get("trade_style") or ""), side)
    # graded −EV(2026-07-15): deep(구조적 garbage)만 hard disq. 얕은 −EV 는 thesis 유효 통과 →
    # 사이징은 seq 단일 지점(ev_soft_size_mult)서 처리(fire grade 강등 없음 = 이중감점 회피).
    # scenario_type-aware prior — enqueue(zone_scenario)·seq·kelly 와 동일 scenario_type 전달로 p_win SSOT.
    if is_deep_negative_ev(rr, p_win=resolve_entry_p_win(
            str(rec.get("engine") or ""), str(rec.get("trade_style") or ""),
            str(rec.get("scenario_type") or "")), cost_r=_d2_cost_r):
        # OWNER B3 (2026-07-15): 계획 풀스케일 RR(band_worst)이 건강하면 fire 순간 mark RR
        # deep −EV 를 HARD 로 안 죽임 — soft(사이즈)로 넘김. 계획 자체가 garbage 면 HARD.
        _plan_rr_ok = False
        try:
            _pwr = rec.get("plan_rr_at_full_fill_worst")
            if _pwr is not None and float(_pwr) >= 1.2:
                _plan_rr_ok = True
        except (TypeError, ValueError):
            _plan_rr_ok = False
        if _plan_rr_ok and rec.get("room_soft_size"):
            # reanchor 거부로 frozen 유지 중 — hard 차단 대신 soft (fire size mult 가 축소)
            pass
        elif _plan_rr_ok and rr is not None and float(rr) >= 0.85:
            # 계획 건강 + live RR 아직 절멸 전 → soft (사이징 경로)
            pass
        else:
            disq.append("eqs_poor")

    # D3 — [방향 재설계 site3, 도리#1] regime_block HARD-VETO 폐기. 구 v1 은 trend_follow ∧ momentum_block
    #   ∧ thesis_misaligned(4h 역행)일 때 REJECT 했으나, regime 이 방향을 막는 것은 도리#1 위반 — 폐기.
    #   추세추종 counter-trend(예: 하락장 trend-pullback 롱)도 발화하고, regime 방향영향은 confluence.score
    #   소프트 가중(site1)으로만 반영(역풍이면 raw 낮아져 자연히 낮은 등급). regime_verdict_fire/block_reasons 는
    #   journal/observe 로만 fresh-recompute(소프트 컨텍스트, veto 아님). reversal/지지반등은 원래 면제(무관).
    regime_verdict_fire = ""
    regime_block_reasons_fire: List[str] = []
    if snapshot is not None and _is_trend_following(str(rec.get("engine") or "")):
        try:
            _rv = _recompute_momentum_verdict(snapshot)
            if _rv is not None:
                regime_verdict_fire = str(_rv.get("momentum_verdict") or "")
                regime_block_reasons_fire = list(_rv.get("block_reasons") or [])
                # [방향 재설계 site3, 도리#1] D3 regime_block HARD-VETO 폐기 — regime 은 방향을 막지 않는다.
                # regime_verdict_fire/block_reasons 는 journal/observe(소프트 컨텍스트)로만 보존(Thesis 필드).
                # 추세추종 counter-trend 도 발화하고, regime 방향영향은 confluence.score 가중(site1)으로만.
        except Exception:  # noqa: BLE001 — recompute 실패는 fail-soft(journal 누락만, crash 금지)
            pass

    # D4 — eligibility=suppress: **DEFER(observe-only, veto 아님)**. eligibility 층은 forward OOS
    #   cohort(n≥30)+/codex-quant 전 enforce 미검증(memory project_engine_eligibility_p1) + safety lens
    #   가 LSR×funding_flat +EV 포켓 거짓억제 위험으로 flag. elig 필드는 Thesis 보존(journal/표시)하되
    #   is_valid 미반영 — 검증 후 별도 작업서 veto 승격(D3 와 동일하게 fresh-recompute 로).

    # D5 — conviction 미달: 보류(OFF). conviction AUC 0.49 무변별 → 단독 veto 금지(D-d5 안전default).
    #      conviction 은 confidence 순위신호로만 사용.

    # D6 — 그룹 B(snapshot 재계산). snapshot 없으면 skip(후방호환). 게이트 예외는 fail-soft(미발화).
    if snapshot is not None:
        # D6 — approach=panic ∧ thesis 역행(접근 성격이 진입방향과 역drift = 붕괴 시그니처) → SOFT(감점).
        try:
            from trade.observe.analysis.approach_character import classify_approach_character
            _appr = classify_approach_character(snapshot, side)
            if (_appr is not None and _appr.get("character") == "panic"
                    and _appr.get("thesis_aligned") is False):
                disq.append("approach_panic")
        except Exception:  # noqa: BLE001 — 게이트 산출 실패는 disqualifier 미발화(보수, 진입 결정 마스킹 X)
            pass
    # D7 — over_extension: thesis 에서 평가하지 않는다(S4c, deep-review S2). executor._apply_over_extension_gate
    #   가 SSOT(이중평가 회피) — over_ext 는 default OFF(dormant, 데이터반증 R9)인 executor 단일경로 게이트.
    #   thesis-soft + executor-hard 비대칭(soft 강등이 executor binary block 에 무효화되던) 해소.

    # [방향 재설계] regime 방향 hard-block 은 전 사이트(confluence/regime_side_gate/D3)서 폐기 — veto 없음.

    conviction = _safe_float(rec.get("conviction"), 0.0)   # confidence(_compute_confidence) 전용 — E7 이후 Thesis 미저장
    thesis_reasons = [str(rec.get("engine") or "?")]  # S2 에서 bases 요약으로 확장
    # ZoneScenario rec 는 구조 tp(단일)만 보유 — tp2 확장은 build_scenario_signal 의 fire-time 책임.
    # Thesis.tp = 구조 익절좌표(단일). (deep-review S3: 과거 rec['take_profit_2'] dead-read 제거.)
    tp_list = [tp]

    thesis = Thesis(
        symbol=symbol,
        side=side,
        source_engine=str(rec.get("engine") or ""),
        decision_id=str(rec.get("decision_id") or ""),
        thesis=thesis_reasons,
        disqualifiers=disq,
        entry_zone=(_safe_float(rec.get("target_lo"), 0.0), _safe_float(rec.get("target_hi"), 0.0)),
        sl=sl,
        tp=tp_list,
        rr=rr,
        style=str(rec.get("trade_style") or "scalp"),
        confidence=_compute_confidence(conviction, eqs_grade),
        eqs=eqs_grade,
        scenario={},
        # G6 표시·재구성: fire-시점 fresh block_reasons 우선(없으면 carry — observe 표시 폴백).
        block_reasons=regime_block_reasons_fire or list(rec.get("regime_block_reasons") or []),
        regime_verdict_fire=regime_verdict_fire,
    )
    return thesis, disq


__all__ = ["Thesis", "build_thesis"]
