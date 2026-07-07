"""engine/decide/signal/signal_quality.py — 단일 신호 cross-DIMENSION 품질 (effective_breadth, observe).

② 차트패턴/방향 A→A' 슬라이스 C-2. 설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §3.2.
①시장분석의 effective_breadth 결합을 *한 신호의 품질 차원*에 적용.

## C-1 과 무엇이 다른가 (중복 아님 — 박사 진단 2026-06-20)
- C-1 `engine_consensus` = **엔진 간** 합의(몇 개 독립 ENGINE 이 같은 방향 동의 = cross-ENGINE).
- C-2 (본 모듈) = **한 신호 내** 품질(그 단일 신호의 증거가 HTF/location/volume·CVD/momentum/
  geometry/context **6 직교 차원**에 얼마나 두텁게 쌓였나 = cross-DIMENSION).
한 신호가 단독 발화(conviction 낮음, n_groups=1)여도 6차원 증거스택이 강할 수 있고 그 역도 성립 →
두 척도는 직교(설계 §1). compute_conviction(엔진 간)과 별개 = 이중구현 아님.

## 왜 raw 가중합 금지 (D2 — AUC 0.49 치료)
6 차원은 상관(HTF↔momentum↔geometry = 전부 가격추세 파생). 단순 Σ(w·g) 는 상관 차원을 *독립 표*처럼
중복카운트 → 가격추세 한 표가 3표로 부풀어 변별 소멸(project_conviction_uninformative, AUC 0.49).
A' = `n_eff_from_corr`(활성 차원 상관 부분행렬) 로 **유효 독립 차원 수**를 구해 √N_eff 로 할인.
→ 다양한 직교차원 확인(HTF+volume+location)이 한 클러스터 확인(HTF+momentum+geometry)보다 높게 채점.
conviction(slice D, 엔진 간 |Score|·√BR_eff)과 *동형* — 차원 버전.

## 패턴 folklore (Lo-Mamaysky-Wang 2000)
geometry 비중 최저(10) = 기하학적 모양(대칭삼각·페넌트) 자체는 수익 예측력 낮음. edge 는 *확인조건*
(volume·location·HTF). 본 모듈은 차원을 확인조건 강도로 채점(모양 trigger 가중 아님). folklore 패턴
방향 trigger 차단은 C-5.

## HARD VETO = thesis_type-aware (방향=setup 불변 보존, load-bearing)
HTF 역행 veto 는 **continuation thesis(TREND_PULLBACK/BREAKOUT)에만** 적용. reversal thesis
(SUPPORT_BOUNCE/LIQUIDITY_SWEEP/RANGE_REVERSAL)는 역추세가 곧 논거(지지반등롱이 하락추세서 정당,
DIRECTION_LOGIC_REDESIGN 잠금) → veto 면제. UNKNOWN 도 fail-safe 면제. C-5(2026-06-20) med-conflict
해소 후 명시 면제 = Day5m + TrendInitiation(P3-2, 2026-07-07 — 둘 다 confirmed trend-flip = 새 HTF
추세 탄생이라 lagging HTF 역행이 구조적). CVDDivergence(continuation 확정)는 veto 적용 교정,
MaxPainPin(RANGE_REVERSAL 교정)은 자동 면제(아래 _HTF_VETO_EXCLUDE_ENGINES 참조). 블랭킷 HTF veto =
제거됐던 방향 하드게이트 재도입 = S1 회귀 → 반드시 thesis 가드.

## 도리 정합
- ⚠️**④-D′(커밋 8c648be) 이후 정정**: quality_score(sq_score)는 `entry_evidence._collect_favorability_signals`
  → `apply_evidence_tilt` 가 favorability 신호로 **읽어 analysis_score ±5점 변경 → fire-grade(차단/사이징)에 간접 영향**
  (kill = `CRYPTO_ENTRY_EVIDENCE_TILT=0`). veto 는 여전히 *기록*(차단 아님). forward AUC>0.55 검정(§8) 전 직접 enforce 금지.
  (구 "어떤 호출부도 안 읽음/byte-identical" 문구는 ④-D′ 배선으로 stale — 2026-06-22 정정.)
- ctx 재사용·**재계산 0**: _build_decision_context 가 이미 만든 필드만 읽음(engine_profile 의 "중복계산 0").
- 순수 함수·부작용 0. 수치=문헌/설계 prior(0-A, forward-IC 보정 대상).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

from engine.decide.thesis.thesis_type import ThesisType, resolve_thesis_type
from engine.observe.analysis.effective_breadth import n_eff_from_corr

# ── 6 품질 차원 (설계 §3.2 — 가중 = 상대 정보량 prior, forward-IC 보정 대상) ──────────────
# 합 100. geometry 최저(folklore≠수익, Lo 2000). HTF 최고(상위TF 정렬 = 최강 확인조건).
_DIM_WEIGHTS: Dict[str, float] = {
    "htf": 0.25,        # 상위TF 추세 정렬 (htf_trend_align_score)
    "location": 0.20,   # S/R 위치 품질 (eqs_grade + zone_position)
    "volume_cvd": 0.20, # 거래량 + 능동 오더플로 (rvol_15m + over_ext flow_confirm)
    "momentum": 0.15,   # 모멘텀 여력 (appr_rsi_14, 비-소진)
    "geometry": 0.10,   # 기하 (over_ext_score 역 = 비-FOMO) — 최저(folklore)
    "context": 0.10,    # 환경 (regime_verdict + news)
}
_DIM_ORDER: Tuple[str, ...] = ("htf", "location", "volume_cvd", "momentum", "geometry", "context")

# 차원 간 페어 상관 prior (대칭, 대각=1). 가격추세 파생끼리 상관↑, 오더플로·환경은 ~직교.
# 연구/설계 prior — forward-IC 보정 대상(추측 아닌 합의값, feedback_0a_research_consensus_not_guess).
_DIM_RHO: Dict[Tuple[str, str], float] = {
    ("htf", "momentum"): 0.40, ("htf", "geometry"): 0.40, ("htf", "location"): 0.20,
    ("momentum", "geometry"): 0.35, ("location", "geometry"): 0.30,
    ("htf", "volume_cvd"): 0.15, ("momentum", "volume_cvd"): 0.15,
    ("location", "volume_cvd"): 0.10, ("geometry", "volume_cvd"): 0.10,
    # context(환경)·volume_cvd(플로) = 가격구조와 거의 직교 → 미등록 페어는 _RHO_DEFAULT.
}
_RHO_DEFAULT = 0.10  # 미등록 차원 페어 기본(~직교 정보원)

# thesis_type 분류 — HTF 역행 veto 는 continuation 에만.
_CONTINUATION_THESES = frozenset({ThesisType.TREND_PULLBACK, ThesisType.BREAKOUT})
# C-5 해소(med-conflict thesis_type 확정 후): HTF veto 명시 면제 = **Day5m 만**.
#  · Day5m(BREAKOUT/continuation): Supertrend flip = 새 추세 *탄생* → lagging HTF(1h/4h/1d/1w)는 fresh
#    flip 에 구조적으로 역행 → veto 적용 시 모든 정당한 추세전환 진입을 오차단 = 원리적 면제(계속).
#  · CVDDivergence: TREND_PULLBACK(genuine continuation, 1h EMA+DI 정렬 요구) 확정 → HTF 역행은 진짜
#    위험(상위TF 역행 bounce) → 면제 해제 = veto 적용(교정, C-5). reversal 아님.
#  · MaxPainPin: RANGE_REVERSAL(reversal) 확정 → _CONTINUATION_THESES 밖 = 자동 면제(명시 불요) → 제거.
#  · TrendInitiation(P3-2, lead 판정 2026-07-07): Day5m 동일 원리 — KIND_CONFIRMED CHoCH/BOS flip =
#    새 HTF 추세 탄생 → lagging HTF 는 구조적 역행이라 veto 시 정당한 초입 진입 전건 오차단 = 면제.
_HTF_VETO_EXCLUDE_ENGINES = frozenset({"Day5m", "TrendInitiation"})

# 임계 (설계/연구 prior — forward 보정 대상).
_HTF_OPPOSE_STRONG = 2      # |signed_align| ≥ 2 (상위 4TF 중 2+ 역행) = 강한 HTF 역행
_RVOL_VETO = 1.0            # rvol < 1.0 = 평균이하 거래량(추종 부재)
_CVD_AGAINST_VETO = -0.30   # flow_confirm < -0.30 = CVD/플로 역행(divergence)
_EQS_POOR = "poor"          # eqs_grade poor = mid-range/무공간


def _finite(v: object, default: float = 0.0) -> float:
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def _rho(a: str, b: str) -> float:
    if a == b:
        return 1.0
    return _DIM_RHO.get((a, b), _DIM_RHO.get((b, a), _RHO_DEFAULT))


# ── 차원별 점수 추출기 (ctx 재사용, [0,1] 또는 None=미활성) ──────────────────────────────
def _score_htf(side: str, ctx: Mapping[str, Any]) -> Optional[float]:
    """htf_trend_align_score [-4,+4] side-relative → [0,1]. None/0 → 미활성(중립 정보없음)."""
    raw = ctx.get("htf_trend_align_score")
    if raw is None:
        return None
    signed = _finite(raw) if side == "long" else -_finite(raw)
    if signed == 0:
        return None  # 혼조 = 정보없음(honest-cap, 강제 0.5 금지)
    return _clamp01(0.5 + 0.5 * (signed / 4.0))


def _score_location(side: str, ctx: Mapping[str, Any]) -> Optional[float]:
    """eqs_grade(poor/weak/fair/good) → [0,1]. zone_position 으로 미세조정."""
    grade = ctx.get("eqs_grade")
    if grade is None:
        return None
    base = {"good": 1.0, "fair": 0.66, "weak": 0.33, "poor": 0.0}.get(str(grade).lower())
    if base is None:
        return None
    return _clamp01(base)


def _score_volume_cvd(side: str, ctx: Mapping[str, Any]) -> Optional[float]:
    """rvol_15m(거래량) + over_ext_flow_confirm(CVD·플로, side-relative -1..+1) 평균."""
    parts: List[float] = []
    rvol = ctx.get("rvol_15m")
    if rvol is not None:
        # rvol 0.5→0, 1.0→0.33, 2.0→1.0 (선형 clamp).
        parts.append(_clamp01((_finite(rvol) - 0.5) / 1.5))
    flow = ctx.get("over_ext_flow_confirm")
    if flow is not None:
        # flow_confirm -1(divergence)..+1(confirm) → [0,1] (이미 side-relative).
        parts.append(_clamp01(0.5 + 0.5 * _finite(flow)))
    if not parts:
        return None
    return sum(parts) / len(parts)


def _score_momentum(side: str, ctx: Mapping[str, Any]) -> Optional[float]:
    """appr_rsi_14 → 모멘텀 여력. long=상승여력(과매수 소진 페널티), short=미러. 텐트형."""
    rsi = ctx.get("appr_rsi_14")
    if rsi is None:
        return None
    r = _finite(rsi)
    fav = r if side == "long" else (100.0 - r)  # side-relative: long=높을수록 모멘텀↑
    # 텐트: fav 50→0.5 기준, 50~70 양호(상승여력+추세), >80 소진 페널티, <30 약세.
    if fav <= 30.0:
        g = fav / 30.0 * 0.33                         # 0..0.33 (약세)
    elif fav <= 70.0:
        g = 0.33 + (fav - 30.0) / 40.0 * 0.67         # 0.33..1.0 (건강한 모멘텀)
    else:
        g = max(0.4, 1.0 - (fav - 70.0) / 30.0 * 0.6) # 1.0→0.4 (소진 페널티)
    return _clamp01(g)


def _score_geometry(side: str, ctx: Mapping[str, Any]) -> Optional[float]:
    """over_ext_score(FOMO 기하확장 0..1) 역 = 비-과확장 품질. 높은 확장=낮은 품질(끝물추격)."""
    ext = ctx.get("over_ext_score")
    if ext is None:
        return None
    return _clamp01(1.0 - _finite(ext))


def _score_context(side: str, ctx: Mapping[str, Any]) -> Optional[float]:
    """regime_verdict(allow/block/neutral = 환경 favorability) + news 페널티.

    ⚠️ momentum_verdict 는 *방향-무관* 허용상태(allow/block/neutral)지 bull/bear 방향이 아니다
    (regime_classifier.py:186, 2026-06-15 "regime 은 방향 막지 않음"). long/short 동일하게
    allow=우호환경(↑)·block=비우호(↓)·neutral=중립으로 채점(Codex S2 — side-relative bull/bear 매핑은
    폐기된 방향읽기 재도입이라 오류). 방향성은 HTF/momentum 차원이 운반.
    """
    verdict = ctx.get("regime_verdict")
    news = ctx.get("news")
    if verdict is None and not news:
        return None
    g = 0.5
    if verdict is not None:
        v = str(verdict).lower()
        if v == "allow":
            g = 0.70   # 우호적 레짐(추세-vol-펀딩 정렬) = 환경 품질↑ (방향 무관)
        elif v == "block":
            g = 0.30   # 비우호적 레짐(chop/역행 vol) = 환경 품질↓
        # neutral / 기타 → 0.5
    if news:  # 활성 뉴스 존재 = 환경 불확실(소폭 할인). 재난-차단은 veto 레이어가 별도 기록.
        g -= 0.10
    return _clamp01(g)


_DIM_EXTRACTORS = {
    "htf": _score_htf, "location": _score_location, "volume_cvd": _score_volume_cvd,
    "momentum": _score_momentum, "geometry": _score_geometry, "context": _score_context,
}


# ── HARD VETO (thesis_type-aware, observe 기록만 — 차단 아님) ────────────────────────────
def _compute_vetoes(side: str, engine_name: str, thesis: ThesisType,
                    ctx: Mapping[str, Any]) -> Tuple[str, ...]:
    """거짓신호 hard-veto 사유 집합(observe). HTF 역행은 continuation thesis 에만(방향=setup 보존)."""
    vetoes: List[str] = []

    # ① HTF 역행 — continuation thesis 만 (reversal/UNKNOWN/med-conflict 면제).
    if thesis in _CONTINUATION_THESES and engine_name not in _HTF_VETO_EXCLUDE_ENGINES:
        raw = ctx.get("htf_trend_align_score")
        if raw is not None:
            signed = _finite(raw) if side == "long" else -_finite(raw)
            if signed <= -_HTF_OPPOSE_STRONG:
                vetoes.append("htf_opposition_continuation")

    # ② RVOL < 1 (평균이하 거래량 = 추종 부재).
    rvol = ctx.get("rvol_15m")
    if rvol is not None and _finite(rvol, 1.0) < _RVOL_VETO:
        vetoes.append("rvol_below_1")

    # ③ CVD/플로 역행 (over_ext_flow_confirm 강한 음수, side-relative).
    flow = ctx.get("over_ext_flow_confirm")
    if flow is not None and _finite(flow, 0.0) < _CVD_AGAINST_VETO:
        vetoes.append("cvd_divergence_against")

    # ④ mid-range / 무공간 (eqs_grade poor).
    grade = ctx.get("eqs_grade")
    if grade is not None and str(grade).lower() == _EQS_POOR:
        vetoes.append("mid_range_poor_location")

    # ⑤ 뉴스 블랙아웃 (재난 severity). news_sentiment_gate 와 정합 — 여기선 ctx 의 news 만 기록.
    news = ctx.get("news")
    if news and _news_blackout(news):
        vetoes.append("news_blackout")

    return tuple(vetoes)


def _news_blackout(news: Any) -> bool:
    """ctx['news'](list) 중 재난-급(high severity) 존재 여부. 보수적 키 매칭(observe)."""
    try:
        for item in news or ():
            sev = None
            if isinstance(item, Mapping):
                sev = item.get("severity") or item.get("impact")
            else:
                sev = getattr(item, "severity", None) or getattr(item, "impact", None)
            if sev is not None and _finite(sev, 0.0) >= 70.0:
                return True
    except (TypeError, ValueError):
        return False
    return False


@dataclass(frozen=True)
class SignalQuality:
    """단일 신호 6차원 품질(observe). 라이브 grade/sizing 과 별개 진단 척도."""
    side: str
    quality_score: float            # 헤드라인 = Q·√N_eff (de-correlated, [0,~2.45], 가능시 grade 입력)
    quality_level: float            # 가중평균 Q ([0,1], 해석가능 — raw 가중합 아님, 참고용)
    quality_breadth: float          # √N_eff (활성 차원 상관 할인 후 유효 독립 수의 제곱근)
    n_active: int                   # 활성(데이터 존재) 품질 차원 수
    n_eff: float                    # n_eff_from_corr(활성 차원 부분행렬)
    group_scores: Dict[str, float] = field(default_factory=dict)
    vetoes: Tuple[str, ...] = field(default_factory=tuple)
    would_reject: bool = False      # veto≥1 = 거짓신호 후보(observe — 차단 아님)
    thesis_type: str = "unknown"

    def as_observe_dict(self) -> dict:
        return {
            "sq_score": round(self.quality_score, 4),
            "sq_level": round(self.quality_level, 4),
            "sq_breadth": round(self.quality_breadth, 4),
            "sq_n_active": self.n_active,
            "sq_n_eff": round(self.n_eff, 4),
            "sq_groups": {k: round(v, 3) for k, v in self.group_scores.items()},
            "sq_vetoes": list(self.vetoes),
            "sq_would_reject": self.would_reject,
            "sq_thesis": self.thesis_type,
        }


def compute_signal_quality(side: str, engine_name: str,
                           ctx: Mapping[str, Any]) -> SignalQuality:
    """한 신호의 6차원 품질 결합(observe). ctx 재사용(재계산 0), effective_breadth de-correlation.

    side: "long"/"short". engine_name: signal.engine_name (thesis_type 라우팅). ctx: 진입 결정 context.
    headline quality_score = Q(가중평균 [0,1]) · √N_eff(활성차원 상관할인). raw 가중합 금지(D2).
    """
    s = str(side or "").lower()
    name = str(engine_name or "")
    thesis = resolve_thesis_type(name)

    # 1) 활성 차원 점수 수집 (None=미활성 → honest-cap, 제외).
    active: List[Tuple[str, float, float]] = []  # (dim, score[0,1], weight)
    group_scores: Dict[str, float] = {}
    for dim in _DIM_ORDER:
        g = _DIM_EXTRACTORS[dim](s, ctx)
        if g is None:
            continue
        gv = _clamp01(_finite(g, 0.0))
        group_scores[dim] = gv
        active.append((dim, gv, _DIM_WEIGHTS[dim]))

    if not active:
        _v = _compute_vetoes(s, name, thesis, ctx)   # 1회만 산출(Codex S3 — 이중호출 제거)
        return SignalQuality(side=s, quality_score=0.0, quality_level=0.0,
                             quality_breadth=0.0, n_active=0, n_eff=0.0,
                             vetoes=_v, would_reject=bool(_v),
                             thesis_type=thesis.value)

    # 2) 가중평균 Q (활성 차원 가중 재정규화 — 미활성 honest-cap).
    w_sum = sum(w for _, _, w in active)
    q_level = sum(g * w for _, g, w in active) / w_sum if w_sum > 0 else 0.0

    # 3) N_eff = 활성 차원 상관 부분행렬 (D2 — 상관 차원 이중카운트 할인).
    dims = [d for d, _, _ in active]
    corr = [[_rho(a, b) for b in dims] for a in dims]
    n_eff = n_eff_from_corr(corr)
    breadth = math.sqrt(max(0.0, n_eff))

    # 4) 헤드라인 = Q·√N_eff (conviction 동형 — 다양 직교차원 확인이 클러스터 확인보다 높게).
    quality_score = _clamp01(q_level) * breadth

    vetoes = _compute_vetoes(s, name, thesis, ctx)
    return SignalQuality(
        side=s, quality_score=round(quality_score, 4), quality_level=round(q_level, 4),
        quality_breadth=round(breadth, 4), n_active=len(active), n_eff=round(n_eff, 4),
        group_scores=group_scores, vetoes=vetoes, would_reject=bool(vetoes),
        thesis_type=thesis.value,
    )


__all__ = ["SignalQuality", "compute_signal_quality"]
