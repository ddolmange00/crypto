"""engine/analysis/zone_score.py — S/R Zone 점수엔진 합성층 (S1: raw feature 정규화 emit).

대표님 §6 'S/R 산출 엔진' 재설계. 박사패널(미시구조/통계/퀀트/행동재무) 연구·합의 + 적대검토
(ACCEPT-WITH-CORRECTIONS, 2026-06-15) 기반. SSOT 설계근거: project_pre_entry_pipeline_gap 메모리.

## 설계 불변식 (연구 established — 잠정 아님)
1. **가중합 지금 하드코딩 금지.** 정당 경로 = ①component raw [0,1] emit(observe, *본 S1*) → ②component별
   IC(feature_ic.spearman_ic) → ③IC>0 만 그룹보정 가중 → ④합성(S3). 데이터없는 Σwᵢxᵢ 하드코딩은
   conviction AUC 0.49 무변별 실패 재방(confidence_calibration 실증). → **본 모듈은 정규화 feature 만
   내놓고 weighted-sum/grade/role 은 후속 슬라이스**(S2 IC측정 → S3 가중합 → S4 등급 단조성 검증).
2. **정규화 SSOT 재사용** (새 곡선 발명 금지 = component 비교불가+과적합): setup_primitives 임계앵커 규약
   = 의미있는 임계에서 0.5, 임계의 2×극단에서 1.0, 모두 _clamp01([0,1]). 본 모듈 _clamp01 동형.
3. **GradedZone(frozen) 절대 미수정.** 본 모듈은 GradedZone 의 6 raw feature(prominence_atr/touch_count/
   volume_at_level/family_density/age_bars/width_atr)를 *입력* 받아 정규화만 한다(sr_levels.py:76-98).
4. **다중공선성 주의(S3 처리):** prominence/touch/volume/family 는 같은 OHLC 파생 → S3 가중합 시 그룹보정
   (가격기하 그룹 내부 max, 유동성 그룹 가산) + effective-N(ρ̂). 본 S1 은 raw emit 이라 무관(가중 안 함).

## 정직 표기 (적대검토 시정)
- 정규화 *방법*(임계앵커·역U·지수감쇠 형태)은 established(문헌+코드 검증).
- 구체 *계수*(PROM_REF·역U peak·TAU 등)는 weak_shadow_tune = 연구 prior 출발점, 섀도우 매매결과로 보정
  (0-A 진의: 추측 아닌 연구합의값, cohort/섀도우로 점진 수정 — feedback_0a_research_consensus_not_guess).
  각 상수에 confidence 주석.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from engine.analysis.sr_levels import GradedZone


def _clamp01(v: float) -> float:
    """[0,1] 클램프 (setup_primitives._clamp01 정규화 SSOT 동형, NaN→0.0)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(f):
        return 0.0
    return max(0.0, min(1.0, f))


# ── 정규화 상수 (연구 prior, confidence 주석 — weak_shadow_tune = 섀도우 보정 대상) ──────────────

# Pivot prominence: ATR-정규화 무차원(이미 GradedZone.prominence_atr). 임계앵커 = 1×ATR→0.5, 2×ATR→1.0.
# 근거: setup_primitives 임계앵커 규약(established). micro floor 0.5×ATR(D2 라이브밴드 0.11~0.17%≈0.3~0.5ATR,
# moderate) 미만은 노이즈. _PROM_REF_ATR 의 '2.0' 은 2×극단=1.0 앵커(established 형태) — major pivot 경계.
_PROM_REF_ATR = 2.0          # established(임계앵커 형태). prom_atr/2.0 → 1×ATR=0.5, 2×ATR=1.0
_PROM_MICRO_FLOOR_ATR = 0.5  # moderate(D2 라이브밴드 근거). 미만 = micro-pivot 노이즈 → 감쇠
_PROM_MICRO_MULT = 0.3       # weak_shadow_tune. micro floor 미만 prominence 감쇠계수

# Retest touch_count: 역U(흡수역설) 곡선. 형태(역U·peak~2-3)=established(arXiv 2101.07410 단조 vs
# practitioner 흡수감소 양쪽 봉합), 정확 계수=weak_shadow_tune(P6 cohort touch-bucket×react-rate 로 확정).
_TOUCH_CURVE = {0: 0.20, 1: 0.45, 2: 0.75, 3: 1.0, 4: 0.85, 5: 0.60}  # weak_shadow_tune (peak=3)
_TOUCH_OVERTEST = 0.45       # weak_shadow_tune. 6회+ = 과테스트(유동성 흡수→돌파임박) 고정값

# Family diversity(confluence): 서로 다른 source family 수(swing/vpvr/fib/key/round, 최대 5).
# established(다양성=독립증거, 다중공선성 방어의 핵심 축 — 단순 겹침 count 아님).
_FAMILY_MAX = 5.0            # established(sr_levels family 5종)

# Recency: 지수감쇠 exp(-age/τ). 형태=established(실무표준 Bookmap/arXiv 2101.07410). τ(반감기 봉수)
# TF별 차등 = weak_shadow_tune(LTF<HTF 단조 이론확정, 절대값은 age_bars↔hold-rate half-life 역산 필요).
_RECENCY_TAU_BARS = {        # weak_shadow_tune (절대 τ), 단조성(LTF 빠름<HTF 느림)은 이론확정
    "1m": 60.0, "3m": 60.0, "5m": 60.0, "15m": 48.0,
    "30m": 60.0, "1h": 72.0, "2h": 70.0, "4h": 60.0,
    "1d": 30.0, "1w": 20.0, "1mo": 12.0,
}
_RECENCY_TAU_DEFAULT = 60.0  # τ 미상 TF
_RECENCY_FLOOR = 0.2         # weak_shadow_tune. old HTF 잔존 의미(완전소멸 방지)

# Width(정밀도): 좁을수록 진입좌표 정밀. (hi-lo)/ATR. established 형태(좁음=정밀), 기준은 sr_levels
# _MAX_BAND_WIDTH_ATR=1.0(정상/megaband 경계) 재사용 = moderate.
_WIDTH_REF_ATR = 1.0         # moderate(sr_levels._MAX_BAND_WIDTH_ATR 재사용)

# S1-rest proximity component (VP/VWAP/EMA = 동적/거래량 레벨에 zone 이 얼마나 붙었나).
# proximity = exp(-dist_atr / scale): dist=scale×ATR → e^-1≈0.37, dist=0 → 1.0. scale=weak_shadow_tune.
_PROX_SCALE_ATR = 1.0        # weak_shadow_tune. 1×ATR 거리 → 0.37
_VP_POC_MULT = 1.0           # established(POC=시장합의 fair value=최강 VP S/R, Auction Theory)
_VP_VA_MULT = 0.7            # weak_shadow_tune(VAH/VAL=value area 경계, POC보다 약)
# EMA period 위계(200>50>20>100)=이론확정, 정확계수=weak_shadow_tune(TF×period IC 후). 200=기관 watch 최강.
_EMA_PERIOD_MULT = {200: 1.0, 50: 0.85, 20: 0.70, 100: 0.55}
_EMA_PERIOD_MULT_DEFAULT = 0.5


@dataclass(frozen=True)
class ZoneFeatures:
    """GradedZone → 정규화 [0,1] component feature (가중치 미적용 — S3 가 IC>0 으로 가중).

    None = 산출 불가(입력 데이터 부재) → S3 가중합 시 *가용 component 만으로 재정규화*(결측이 점수 안 깎음).
    각 필드는 §6 component 의 *부분* — VP(POC/VAH/VAL)·VWAP·EMA·anchored·liq·orderbook 은 별도 producer
    (후속 슬라이스). 본 S1 은 GradedZone 즉시가용 6 raw feature 정규화만.
    """
    tf: str
    pivot_prominence: float          # §6-1 Pivot strength (prominence 축)
    retest: float                    # §6-9 Retest history (touch_count 역U)
    volume_at_level: Optional[float] # §6-2 부분 (touch-bar 거래량; vol_ref 필요, 없으면 None)
    family_diversity: float          # confluence (다중공선성 방어 축)
    recency: float                   # §6-10 Recency (age decay)
    width_precision: float           # zone 정밀도 (좁을수록 1)
    vp_proximity: Optional[float] = None    # §6-2 VP (POC/VAH/VAL proximity; ctx 필요)
    vwap_proximity: Optional[float] = None  # §6-3 VWAP line proximity (ctx 필요)
    ema_proximity: Optional[float] = None   # §6-4 EMA 동적 S/R proximity (ctx 필요)

    def as_observe_dict(self) -> Dict[str, float]:
        """entry_decisions observe 기록용 (None 드롭 — 결측 키 미기록 = false 0 차단)."""
        out: Dict[str, float] = {
            "zf_pivot_prominence": self.pivot_prominence,
            "zf_retest": self.retest,
            "zf_family_diversity": self.family_diversity,
            "zf_recency": self.recency,
            "zf_width_precision": self.width_precision,
        }
        if self.volume_at_level is not None:
            out["zf_volume_at_level"] = self.volume_at_level
        if self.vp_proximity is not None:
            out["zf_vp_proximity"] = self.vp_proximity
        if self.vwap_proximity is not None:
            out["zf_vwap_proximity"] = self.vwap_proximity
        if self.ema_proximity is not None:
            out["zf_ema_proximity"] = self.ema_proximity
        return out


def _norm_prominence(prom_atr: float) -> float:
    """Pivot prominence → [0,1]. 임계앵커(1×ATR=0.5, 2×ATR=1.0) + micro floor 감쇠."""
    p = max(0.0, float(prom_atr or 0.0))
    base = _clamp01(p / _PROM_REF_ATR)
    if p < _PROM_MICRO_FLOOR_ATR:
        base *= _PROM_MICRO_MULT  # micro-pivot 노이즈 감쇠
    return _clamp01(base)


def _norm_retest(touch_count: int) -> float:
    """Retest → [0,1]. 역U 곡선(peak=3, 과테스트 감쇠). 흡수역설 봉합."""
    n = max(0, int(touch_count or 0))
    if n >= 6:
        return _TOUCH_OVERTEST
    return _TOUCH_CURVE.get(n, _TOUCH_OVERTEST)


def _norm_family(family_density: int) -> float:
    """Family diversity → [0,1]. 서로 다른 source family 수 / 최대(5)."""
    d = max(0, int(family_density or 0))
    return _clamp01(d / _FAMILY_MAX)


def _norm_recency(age_bars: int, tf: str) -> float:
    """Recency → [0,1]. 지수감쇠 exp(-age/τ_TF), floor."""
    age = max(0, int(age_bars or 0))
    tau = _RECENCY_TAU_BARS.get(tf, _RECENCY_TAU_DEFAULT)
    if tau <= 0:
        return 1.0
    val = math.exp(-age / tau)
    return _clamp01(max(_RECENCY_FLOOR, val))


def _norm_width(width_atr: float) -> float:
    """Width precision → [0,1]. 좁을수록 1(정밀), _WIDTH_REF_ATR 이상이면 0.
    NaN/비유한/음수 → 0.0(중립 — Codex S2: 'nan or 0.0' 가 max precision 1.0 으로 새던 것 차단)."""
    try:
        w = float(width_atr)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(w) or w < 0:
        return 0.0
    return _clamp01(1.0 - w / _WIDTH_REF_ATR)


def _norm_volume(volume_at_level: float, vol_ref: float) -> Optional[float]:
    """Touch-bar 거래량 → [0,1]. vol_ref(기준 거래량, 예: median bar volume) 대비.
    근거: 거래량 long-tail → v/vol_ref 의 log-ratio = log1p(v/vol_ref)/log1p(2.0).
    SSOT 2×극단 앵커: v=2×vol_ref → 1.0, v=0 → 0.0 (그 사이 log-saturation). [Codex S2: 구
    log1p(v)/(2·log1p(vol_ref)) 는 2×에서 1.0 안 됨 = 주석/수식 불일치 → 교정.]
    vol_ref 부재/≤0 또는 v 비유한 → None(결측, S3 재정규화가 흡수)."""
    if vol_ref is None or vol_ref <= 0:
        return None
    try:
        v = float(volume_at_level)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v < 0:
        return None     # NaN/음수 거래량 = 데이터 결함 → 결측(0 으로 위장 금지, S3 재정규화 흡수)
    denom = math.log1p(2.0)
    norm = math.log1p(v / vol_ref) / denom if denom > 0 else 0.0
    return _clamp01(norm)


@dataclass(frozen=True)
class ZoneScoreContext:
    """zone proximity component(VP/VWAP/EMA) 산출 입력 — snapshot 에서 1회 산출해 주입.
    전부 Optional(결측 → 해당 feature None, S3 재정규화 흡수). atr>0 필수(proximity 척도)."""
    atr: float
    poc: Optional[float] = None
    vah: Optional[float] = None
    val: Optional[float] = None
    vwap: Optional[float] = None
    emas: Tuple[Tuple[int, float], ...] = ()   # (period, ema_value) — 예: ((20,v),(50,v),(200,v))


def _prox(a: float, b: float, atr: float) -> float:
    """가격 근접도 [0,1] = exp(-|a-b|/(scale×ATR)). atr≤0 → 0."""
    if atr <= 0:
        return 0.0
    try:
        return math.exp(-abs(float(a) - float(b)) / (_PROX_SCALE_ATR * atr))
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _norm_vp_proximity(center: float, poc, vah, val, atr: float) -> Optional[float]:
    """VP proximity → [0,1]. POC(×1.0)/VAH·VAL(×0.7) 중 최강 근접. 입력 결측 → None."""
    if atr <= 0 or center <= 0:
        return None
    cands = []
    for lvl, mult in ((poc, _VP_POC_MULT), (vah, _VP_VA_MULT), (val, _VP_VA_MULT)):
        if lvl and lvl > 0 and math.isfinite(lvl):
            cands.append(_prox(center, lvl, atr) * mult)
    return _clamp01(max(cands)) if cands else None


def _norm_vwap_proximity(center: float, vwap, atr: float) -> Optional[float]:
    """VWAP line proximity → [0,1]. zone 이 VWAP(기관 평단)에 붙을수록 강한 동적 S/R. 결측 → None."""
    if atr <= 0 or center <= 0 or not vwap or vwap <= 0 or not math.isfinite(vwap):
        return None
    return _clamp01(_prox(center, vwap, atr))


def _norm_ema_proximity(center: float, emas, atr: float) -> Optional[float]:
    """EMA 동적 S/R proximity → [0,1]. period 위계(200>50>20>100) 가중 × 근접. 결측 → None."""
    if atr <= 0 or center <= 0 or not emas:
        return None
    cands = []
    for period, val in emas:
        if val and val > 0 and math.isfinite(val):
            mult = _EMA_PERIOD_MULT.get(int(period), _EMA_PERIOD_MULT_DEFAULT)
            cands.append(_prox(center, val, atr) * mult)
    return _clamp01(max(cands)) if cands else None


def compute_zone_features(
    zone: GradedZone,
    *,
    vol_ref: Optional[float] = None,
    ctx: Optional[ZoneScoreContext] = None,
) -> ZoneFeatures:
    """GradedZone → ZoneFeatures (정규화 [0,1], 가중치 미적용 = observe).

    순수 함수(부작용 0, GradedZone frozen 미변경). 소비자 = S2 IC 분석 / entry_decisions observe.
    vol_ref = touch-bar 거래량 정규화 기준(median bar volume). None 이면 volume_at_level=None.
    ctx = VP/VWAP/EMA proximity 산출 입력(ZoneScoreContext). None 또는 atr≤0 이면 proximity feature 전부 None.
    """
    tf = str(getattr(zone, "tf", "") or "")
    center = float(getattr(zone, "center", 0.0) or 0.0)
    vp = vwap = ema = None
    if ctx is not None and getattr(ctx, "atr", 0.0) and ctx.atr > 0:
        vp = _norm_vp_proximity(center, ctx.poc, ctx.vah, ctx.val, ctx.atr)
        vwap = _norm_vwap_proximity(center, ctx.vwap, ctx.atr)
        ema = _norm_ema_proximity(center, ctx.emas, ctx.atr)
    return ZoneFeatures(
        tf=tf,
        pivot_prominence=_norm_prominence(getattr(zone, "prominence_atr", 0.0)),
        retest=_norm_retest(getattr(zone, "touch_count", 0)),
        volume_at_level=_norm_volume(getattr(zone, "volume_at_level", 0.0), vol_ref)
        if vol_ref else None,
        family_diversity=_norm_family(getattr(zone, "family_density", 0)),
        recency=_norm_recency(getattr(zone, "age_bars", 0), tf),
        width_precision=_norm_width(getattr(zone, "width_atr", 0.0)),
        vp_proximity=vp,
        vwap_proximity=vwap,
        ema_proximity=ema,
    )


__all__ = ["ZoneFeatures", "ZoneScoreContext", "compute_zone_features"]
