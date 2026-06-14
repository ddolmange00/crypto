"""engine/signal/thesis_builder.py — Phase 1.5 ThesisBuilder (Observe→Scenario→**Thesis**→Order).

대표님 재설계(2026-06-14): ADA 사고 본질 = "생각이 틀린 게 아니라 *생각이 주문으로 전달 안 됨*".
`_build_decision_context`(engine_profile)가 산출하는 30여 결정론 스칼라(regime_verdict/eligibility/
EQS/approach…)가 주문경로(build_scenario_signal→execute_signal) 어디서도 안 읽혔다. ThesisBuilder 가
그 단절 다리 — 주문 직전 이미-산출된 신호를 *구조화된 Thesis* 로 합성하고 **disqualifiers 가 비어야만**
주문을 허용한다.

⚠️ **결정론 불변:** LLM 호출 0건. 이미 산출된 스칼라의 재배선/재산출만(AI Native 관리층과 무관).
⚠️ **이중평가 금지(설계 핵심):** zone fire 는 이미 executor.execute_signal 풀게이트(SEQ/fee_edge/
   regime_side/duplicate/kill/risk)를 통과한다 → ThesisBuilder 는 그것들을 *재평가하지 않는다*.
   - regime momentum-block(D3) = **Worst-Pocket Eliminator(대표님 v1, 2026-06-14)**: "최악 거래 제거"
     전용 hard veto(좋은 거래 선택 아님). **3-조건 AND** 일 때만 REJECT — ① trend-follow 엔진
     (_TREND_FOLLOWING SSOT; reversal 면제=G2 반등보존) ② regime block(fire-시점 fresh-recompute, stale
     carry 아님=G3; classify_regime_cell+momentum_verdict) ③ thesis 명백 반대(_thesis_misaligned: 진입
     side 가 큰 4h 추세 반대 = ADA류). block *전체*를 hard veto 안 함(상승장 저항거부숏·하락장 지지반등롱
     보존). 넓은 품질필터는 3~4주 cohort(blocked count/win/net-R/avoided-loss) 후 score component 로 강등.
   - 그룹 B(fire-시점 snapshot 재계산): EQS RR(fire mark)·approach_character·over_extension.
   - eligibility(D4): **observe-only(veto 아님, defer)** — forward OOS cohort(n≥30)+/codex-quant 전
     enforce 미검증(memory project_engine_eligibility_p1) + safety lens LSR×funding_flat +EV 포켓 거짓억제
     위험. elig 필드는 Thesis 에 보존(journal/표시)하되 is_valid 미반영. 검증 후 별도작업서 veto 승격.
   - 그룹 C(executor 가 이미 enforce): regime *방향* hard-block → **판정 금지**(이중차단 방지, G1).
   ThesisBuilder veto(활성) = D2(RR geometry)+D3(Worst-Pocket: trend-follow∧regime-block∧thesis-반대)+D6(approach panic).
   D7(over_ext)=**mode-gated**(over_extension_gate.mode() 존중, default observe=dormant — enforce 데이터
   반증이라 몰래 켜기 금지). D4(elig)=**defer**(observe-only, forward cohort 전 미enforce). D5(conviction)=OFF.
   ⚠️ D3/D6 는 각 분류기 docstring 의 'observe' 를 *대표님 키스톤 지시*(생각→주문)로 sanctioned-enforce 승격.

임계 원칙(0-A): 새 직관 임계 금지 — 전부 기존 캘리브값 재사용(SEQ RR SSOT·regime momentum 셀 버킷).

S3(본 파일 + bot.py): fire-시점 veto **배선됨**(행동변경 키스톤). bot.py _fire_fn 이 execute_signal *전*
build_thesis 호출 → is_valid=False 면 "blocked" 반환 → scenario_queue 가 leg revert+retry(무발주). 모든
disqualifier 는 fire-시점 fresh(stale carry veto 0). recompute/게이트 예외는 전부 fail-soft(over-block·
crash 금지, G5). risk_engine.kill_switch 는 여전히 veto *후* 최종 게이트(우회 불가, G5).
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from engine.analysis.entry_quality_score import compute_rr, grade_from_rr

logger = logging.getLogger("crypto.thesis_builder")

# confidence 순위용 EQS rank (⚠️ 표시/순위 전용 — veto 아님. is_valid 은 disqualifier 로만 판정.
# cohort 검증값 아니라 conviction(S2 운반) 부재 시 폴백일 뿐. D-conf 안전default = "순위신호만").
_GRADE_RANK = {"good": 0.8, "fair": 0.6, "weak": 0.4, "poor": 0.2}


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
    conviction: float                           # rec 운반값(S2~; 재계산 불가 — bases 소실)
    n_bases: int                                # rec 운반값(S2~)
    scenario: Dict[str, Dict[str, float]] = field(default_factory=dict)   # A/B/C {p,target}
    block_reasons: List[str] = field(default_factory=list)                # fire-시점 momentum block_reasons(표시용)
    regime_verdict_fire: str = ""        # G3 fire-시점 fresh momentum verdict(allow/block/neutral/"") — 표시·재구성용

    @property
    def is_valid(self) -> bool:
        """유효 Thesis = disqualifiers 빔 ∧ symbol 존재 ∧ side 정합. (Codex S2: decision_id 는 검사 안 함 —
        경험체인 join 키일 뿐 거래유효 조건 아님. 누락 join-id 로 구조적 정상 거래를 veto 하면 안 됨.
        confidence 절대임계 veto 도 안 함 — D-conf.)"""
        return (not self.disqualifiers) and bool(self.symbol) and self.side in ("long", "short")

    def to_dict(self) -> dict:
        return asdict(self)


def _coords_valid(side: str, mark: float, sl: float, tp: float) -> bool:
    """좌표 무결성(scenario_fire 와 동일): long sl<mark<tp / short tp<mark<sl."""
    if not (mark > 0 and sl > 0 and tp > 0):
        return False
    return (sl < mark < tp) if side == "long" else (tp < mark < sl)


def _compute_confidence(conviction: float, eqs_grade: Optional[str]) -> float:
    """순위신호(veto 아님). conviction(carried, S2~) 우선, 없으면 EQS rank 폴백. 새 가중치 직관 아님
    (rank-only 표시용 — is_valid 은 disqualifier 로만 판정하므로 무해)."""
    base = float(conviction) if conviction and conviction > 0 else _GRADE_RANK.get(eqs_grade or "", 0.5)
    return round(max(0.0, min(1.0, base)), 4)


def _safe_float(x: Any, default: float = 0.0) -> float:
    """malformed rec 값(문자열 등)에도 build_thesis 가 crash 안 하게(Codex S2 fail-soft 보강)."""
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _safe_int(x: Any, default: int = 0) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def _is_trend_following(engine: str) -> bool:
    """G2 SSOT: regime_side_gate._TREND_FOLLOWING 재사용(손-재정의 금지). 추세추종 엔진만 momentum-block
    (D3) 대상 — reversal/support-bounce/contrarian(역추세) 엔진은 면제(bear/up_chop 서도 발화=반등보존,
    100%-숏 회귀 차단). import 실패·미상 엔진 → 보수적 면제(over-block 금지, regime_side legacy 와 정합)."""
    try:
        from engine.execution.regime_side_gate import _TREND_FOLLOWING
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
    from engine.analysis.technical import trend_direction_from_candles
    from engine.regime.regime_cell import classify_regime_cell
    from engine.regime.regime_classifier import classify_momentum_verdict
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


def _thesis_misaligned(side: str, snapshot: Any) -> bool:
    """Worst-Pocket: 진입 side 가 *큰 시간봉(4h) 전체추세*와 **명백히 반대**인가 (ADA: 4h bearish 인데 long).

    True 는 4h 추세가 진입 반대일 때만 — flat/미상(<50봉)/정렬은 False(보수: '최악 포켓'만 제거,
    aligned/모호 진입은 보존 = 대표님 철학 '하락장 지지반등롱·상승장 저항거부숏' 보존). 4h 가 '큰 시간봉'
    SSOT(engine_profile 와 동일 trend_direction_from_candles). fresh(snapshot) — stale carry 아님(G3).
    ⚠️ v1=심볼 자체 4h(알트는 BTC 동행). BTC-앵커 정렬(btc_multitf_state)은 그 레이어 enforce 시 보강."""
    try:
        from engine.analysis.technical import trend_direction_from_candles
        c4h = list(getattr(snapshot, "candles_4h", ()) or ())
        if len(c4h) < 51:
            return False                       # 추세 미상 → 반대 아님(보수, 과차단 금지)
        t4 = trend_direction_from_candles(c4h)  # bullish / bearish / None
        if side == "long":
            return t4 == "bearish"
        if side == "short":
            return t4 == "bullish"
        return False
    except Exception:  # noqa: BLE001 — 산출 실패는 '반대 아님'(fail-soft, 과차단 금지)
        return False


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

    # D2 — EQS poor (fire mark 기준 RR < SEQ_RR_ABS_MIN). 그룹 B. compute_rr/grade SSOT 재사용(5중 추가 금지).
    rr = compute_rr(m, sl, tp, side)
    eqs_grade = grade_from_rr(rr)
    if rr is None or eqs_grade == "poor":
        disq.append("eqs_poor")

    # D3 — Worst-Pocket Eliminator (대표님 v1, 2026-06-14): "최악 거래 제거" 전용 hard veto.
    #   역할 = *좋은 거래 선택이 아니라* ADA류(전체추세와 반대인데 trend-follow 진입)만 제거.
    #   ⛔ 3-조건 AND 일 때만 REJECT:
    #     ① engine_type == trend_follow  (_TREND_FOLLOWING SSOT — reversal/지지반등 면제 = G2 반등보존)
    #     ② regime_verdict == block      (G3 fire-시점 fresh-recompute, stale carry 아님 — bleed bucket)
    #     ③ thesis_aligned == false      (진입이 큰 4h 추세와 명백히 반대 = _thesis_misaligned)
    #   block 전체를 hard veto 하지 않음(상승장 저항거부숏·하락장 지지반등롱 보존). 넓은 품질필터는
    #   3~4주 cohort(blocked count/win/net-R/avoided-loss) 누적 후 score component 로 강등(별도 작업).
    #   G1: momentum bleed-bucket(up_chop/funding_neg/mid_rvol/tf_mixed)만 — regime *방향*은 regime_side_gate
    #       가 이미 fail-closed enforce(이중차단 금지). snapshot None → 미veto(fail-soft). 예외도 fail-soft(G5).
    regime_verdict_fire = ""
    regime_block_reasons_fire: List[str] = []
    if snapshot is not None and _is_trend_following(str(rec.get("engine") or "")):
        try:
            _rv = _recompute_momentum_verdict(snapshot)
            if _rv is not None:
                regime_verdict_fire = str(_rv.get("momentum_verdict") or "")
                regime_block_reasons_fire = list(_rv.get("block_reasons") or [])
                if regime_verdict_fire == "block" and _thesis_misaligned(side, snapshot):
                    disq.append("regime_block")
        except Exception:  # noqa: BLE001 — recompute 실패는 veto 미발화(fail-soft, over-block·crash 금지)
            pass

    # D4 — eligibility=suppress: **DEFER(observe-only, veto 아님)**. eligibility 층은 forward OOS
    #   cohort(n≥30)+/codex-quant 전 enforce 미검증(memory project_engine_eligibility_p1) + safety lens
    #   가 LSR×funding_flat +EV 포켓 거짓억제 위험으로 flag. elig 필드는 Thesis 보존(journal/표시)하되
    #   is_valid 미반영 — 검증 후 별도 작업서 veto 승격(D3 와 동일하게 fresh-recompute 로).

    # D5 — conviction 미달: 보류(OFF). conviction AUC 0.49 무변별 → 단독 veto 금지(D-d5 안전default).
    #      conviction 은 confidence 순위신호로만 사용.

    # D6/D7 — 그룹 B(snapshot 재계산). snapshot 없으면 skip(후방호환). 게이트 예외는 fail-soft(미발화).
    if snapshot is not None:
        # D6 — approach=panic ∧ thesis 역행(접근 성격이 진입방향과 역drift = 붕괴 시그니처)
        try:
            from engine.analysis.approach_character import classify_approach_character
            _appr = classify_approach_character(snapshot, side)
            if (_appr is not None and _appr.get("character") == "panic"
                    and _appr.get("thesis_aligned") is False):
                disq.append("approach_panic")
        except Exception:  # noqa: BLE001 — 게이트 산출 실패는 disqualifier 미발화(보수, 진입 결정 마스킹 X)
            pass
        # D7 — over_extension=block(끝물 chase). ⚠️ **over_extension_gate.mode() 존중** — default observe
        #   면 veto 안 함(executor.py:642 와 동일 계약). over_ext enforce 는 데이터 반증(memory
        #   project_over_extension_enforce_refuted: block=least-bad·ext↑→net-R↑ 3중 반증) → 몰래
        #   enforce 금지(deep-review S2). CRYPTO_OVER_EXTENSION_GATE_MODE=enforce 명시 전 dormant.
        try:
            from engine.execution import over_extension_gate as _oeg
            if _oeg.mode() == "enforce":
                _oev = _oeg.evaluate_from_signal(SimpleNamespace(side=side, entry_price=m), snapshot)
                if _oev is not None and getattr(_oev, "action", "") == "block":
                    disq.append("over_ext_block")
        except Exception:  # noqa: BLE001
            pass

    # 그룹 C(regime 방향 hard-block)는 executor.execute_signal 이 이미 enforce → 여기서 판정 안 함.

    conviction = _safe_float(rec.get("conviction"), 0.0)   # Codex S2: try 밖 변환 fail-soft 화
    n_bases = _safe_int(rec.get("n_bases"), 0)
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
        conviction=conviction,
        n_bases=n_bases,
        scenario={},
        # G6 표시·재구성: fire-시점 fresh block_reasons 우선(없으면 carry — observe 표시 폴백).
        block_reasons=regime_block_reasons_fire or list(rec.get("regime_block_reasons") or []),
        regime_verdict_fire=regime_verdict_fire,
    )
    return thesis, disq


__all__ = ["Thesis", "build_thesis"]
