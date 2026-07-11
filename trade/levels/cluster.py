"""trade/levels/cluster.py — S/R zone 연속강도 합성 (구 zone_score.py 승계, Wave1 S4 2026-07-11).

구 `engine/observe/analysis/zone_score.py` 에서 **연속강도 경로만 로직 무변경 이동**(도리 B — 구파일 삭제):
GradedZone raw feature 정규화(compute_zone_features) → 승법 결합 강도(compute_zone_strength).
`grade_zones`(이진 S/A/B/C — folklore 터치임계, 라이브 소비자 0)는 백서 02 결정 2·6-b 로 프룬
(복원 필요 시 git 이력의 zone_score.py).

## 소비 지형 (S4 기준 — 정직 표기)
- **라이브(order-path)**: engine_profile 이 `zstr_{sup,res}_strength` 2필드만 emit →
  entry_evidence.apply_evidence_tilt 의 favorability 입력(analysis_score ±5 tilt = fire/grade 결정값).
  이 경로는 byte-identical 보존 대상 — "zstr tilt 유지 vs 해제" 판정은 H-9(오프라인 AUC 게이트) 소관.
- **오프라인**: scripts/analysis/analyze_zone_strength_forward.py(R-3 AUC 검증) + 과거 entry_decisions
  zf_* 로그 IC 분석(analyze_zone_score.py). zf_*/나머지 zstr_* 상시 emit 은 S4 에서 프룬
  (H-8 — 소비자 0 인 record-only 직렬화 부채).
- **강도점수를 라이브 게이트/사이징에 신규 배선 금지** — 소비 게이트는 M3/M4(Park-Irwin) 후.

## 보존 불변식 (flow_V2/02_levels/research.md §A-5 ⭐ — 유실 = 회귀)
1. **None = 결측(0 위장 금지)** — 결측 feature 는 honest-cap(full Σw 로 나눔, present-mass 재정규화가
   약 feature 를 승격하던 것 차단) + coverage 로 데이터 불완전을 정직 표기.
2. **정규화 SSOT 재사용**(새 곡선 발명 금지): setup_primitives 임계앵커 규약 = 의미있는 임계에서 0.5,
   임계의 2×극단에서 1.0, 모두 _clamp01([0,1]).
3. **GradedZone(frozen) 절대 미수정** — 순수 함수(부작용 0). 전 산출 구조 frozen.
4. `_norm_width` NaN/비유한/음수 → 0.0(Codex S2) · `_wt` 비음수(Codex S3) · noisy-OR 이중카운트 차단
   (s_vol = touch-bar 거래량 ⊕ VP proximity, 가산 아님).
5. retest 역U(peak=3) 보존(§4.1 log 아님). dead τ "2h" 엔트리는 승계 시 제거
   (H-5 — sr_levels._TF_ATTR 에 2h TF 부재, plan D8 선반영).

## 정직 표기 (구 zone_score 헤더 승계)
- 정규화 *방법*(임계앵커·역U·지수감쇠 형태)은 established(문헌+코드 검증). 구체 *계수*(PROM_REF·역U
  peak·TAU 등)는 weak_shadow_tune = 연구 prior 출발점, 섀도우 매매결과로 보정(0-A 진의: 추측 아닌
  연구합의값 — feedback_0a_research_consensus_not_guess). 각 상수에 confidence 주석.
- 가중합 하드코딩 금지: _BASE_PRIOR_WEIGHTS 는 문헌 prior(IC-reweightable named dict) — IC>0 그룹보정
  가중으로 교체 예정(동결 아님). conviction AUC 0.49 무변별 실패 재방 금지.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from engine.observe.analysis.effective_breadth import br_eff_from_groups
from trade.levels.model import GradedZone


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
# [S4/H-5] dead τ "2h" 제거 — sr_levels._TF_ATTR 에 2h TF 부재(도달 불가 엔트리).
_RECENCY_TAU_BARS = {        # weak_shadow_tune (절대 τ), 단조성(LTF 빠름<HTF 느림)은 이론확정
    "1m": 60.0, "3m": 60.0, "5m": 60.0, "15m": 48.0,
    "30m": 60.0, "1h": 72.0, "4h": 60.0,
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
    """GradedZone → 정규화 [0,1] component feature (가중치 미적용 — IC>0 가중은 후속 게이트).

    None = 산출 불가(입력 데이터 부재) → 가중합 시 honest-cap(결측이 점수를 정직하게 깎음, 승격 금지).
    각 필드는 §6 component 의 *부분* — VP(POC/VAH/VAL)·VWAP·EMA·liq·vnode 는 ctx(ZoneScoreContext) 주입.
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
    liq_proximity: Optional[float] = None   # R-4 청산 magnet proximity(직교 파생-포지셔닝 family; ctx 필요)
    hvn_score: Optional[float] = None       # R-4b HVN/LVN volume-node 강도(구조 흡수 family; ctx 필요)

    def as_observe_dict(self) -> Dict[str, float]:
        """정규화 feature dict (None 드롭 — 결측 키 미기록 = false 0 차단).

        [S4] 라이브 상시 emit 은 프룬됨(H-8) — 현 소비자 = 오프라인 분석/테스트(불변식 표면)."""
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
        if self.liq_proximity is not None:
            out["zf_liq_proximity"] = self.liq_proximity
        if self.hvn_score is not None:
            out["zf_hvn_score"] = self.hvn_score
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
    vol_ref 부재/≤0 또는 v 비유한 → None(결측, honest-cap 이 흡수)."""
    if vol_ref is None or vol_ref <= 0:
        return None
    try:
        v = float(volume_at_level)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v < 0:
        return None     # NaN/음수 거래량 = 데이터 결함 → 결측(0 으로 위장 금지)
    denom = math.log1p(2.0)
    norm = math.log1p(v / vol_ref) / denom if denom > 0 else 0.0
    return _clamp01(norm)


@dataclass(frozen=True)
class ZoneScoreContext:
    """zone proximity component(VP/VWAP/EMA/liq/vnode) 산출 입력 — snapshot 에서 1회 산출해 주입.
    전부 Optional(결측 → 해당 feature None, honest-cap 흡수). atr>0 필수(proximity 척도)."""
    atr: float
    poc: Optional[float] = None
    vah: Optional[float] = None
    val: Optional[float] = None
    vwap: Optional[float] = None
    emas: Tuple[Tuple[int, float], ...] = ()   # (period, ema_value) — 예: ((20,v),(50,v),(200,v))
    liq_levels: Tuple[Tuple[float, float], ...] = ()  # R-4: (청산 magnet price, weight∈[0,1]) — 직교 family
    vp_hist: Tuple[float, ...] = ()   # R-4b: volume-by-price 히스토그램(HVN/LVN node 분류) — build_volume_histogram
    vp_pmin: float = 0.0              # R-4b: 히스토그램 price_min
    vp_bsize: float = 0.0             # R-4b: 히스토그램 bucket_size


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


def _norm_hvn_score(center: float, vp_hist, vp_pmin: float, vp_bsize: float) -> Optional[float]:
    """R-4b — zone center 의 volume-node 강도 → [0,1]. HVN(고볼륨 shelf=강한 S/R)=1 / LVN(저볼륨 void=약한
    S/R)=0. = center 버킷 volume / 최대(POC) 버킷 volume. 직교 family(파생 아닌 *구조 흡수* — OHLC 위치와
    별개 정보). 거리 curve 아니라 _prox 미사용(node 강도지 근접 아님). 무효/범위밖 → None."""
    if not vp_hist or vp_bsize <= 0 or center <= 0:
        return None
    # 하단 범위밖 명시 가드(deep-review S2): center<vp_pmin 이면 (center−pmin)/bsize<0 인데 int() 의
    # 0-방향 절단이 (pmin−bsize, pmin) 구간을 idx 0 으로 오귀속 → docstring 계약("범위밖→None") 위반.
    # idx 산출 前 하단 컷(상단 범위밖은 아래 idx>=len(vp_hist) 가드가 유지).
    if float(center) < float(vp_pmin):
        return None
    try:
        idx = int((float(center) - float(vp_pmin)) / float(vp_bsize))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if idx < 0 or idx >= len(vp_hist):
        return None   # zone 이 히스토그램 범위 밖 = node 정보 없음(결측, s_conf 재정규화 흡수)
    peak = max(vp_hist)
    if peak <= 0:
        return None
    return _clamp01(float(vp_hist[idx]) / peak)


def _norm_liq_proximity(center: float, liq_levels, atr: float) -> Optional[float]:
    """R-4 (SR_OBSERVE_REDESIGN.md §4) — 청산 magnet proximity → [0,1]. zone 이 고밀도 청산 클러스터에
    붙을수록 강한 *파생-포지셔닝* S/R(OHLC 구조와 직교 family). max(_prox(center,lvl)·weight) over magnet
    levels. _prox 재사용(레벨 공식 신설 0, 도리 불변식). 결측/무효 → None(s_conf 재정규화 흡수)."""
    if atr <= 0 or center <= 0 or not liq_levels:
        return None
    cands = []
    for lvl, weight in liq_levels:
        if lvl and lvl > 0 and math.isfinite(lvl):
            cands.append(_prox(center, lvl, atr) * _clamp01(float(weight or 0.0)))
    return _clamp01(max(cands)) if cands else None


def compute_zone_features(
    zone: GradedZone,
    *,
    vol_ref: Optional[float] = None,
    ctx: Optional[ZoneScoreContext] = None,
) -> ZoneFeatures:
    """GradedZone → ZoneFeatures (정규화 [0,1], 가중치 미적용).

    순수 함수(부작용 0, GradedZone frozen 미변경). 소비자 = compute_zone_strength / 오프라인 분석.
    vol_ref = touch-bar 거래량 정규화 기준(median bar volume). None 이면 volume_at_level=None.
    ctx = VP/VWAP/EMA proximity 산출 입력(ZoneScoreContext). None 또는 atr≤0 이면 proximity feature 전부 None.
    """
    tf = str(getattr(zone, "tf", "") or "")
    center = float(getattr(zone, "center", 0.0) or 0.0)
    vp = vwap = ema = liq = hvn = None
    if ctx is not None and getattr(ctx, "atr", 0.0) and ctx.atr > 0:
        vp = _norm_vp_proximity(center, ctx.poc, ctx.vah, ctx.val, ctx.atr)
        vwap = _norm_vwap_proximity(center, ctx.vwap, ctx.atr)
        ema = _norm_ema_proximity(center, ctx.emas, ctx.atr)
        liq = _norm_liq_proximity(center, getattr(ctx, "liq_levels", ()), ctx.atr)  # R-4 직교 family
        hvn = _norm_hvn_score(center, getattr(ctx, "vp_hist", ()),   # R-4b HVN/LVN node (atr 무관)
                              getattr(ctx, "vp_pmin", 0.0), getattr(ctx, "vp_bsize", 0.0))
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
        liq_proximity=liq,
        hvn_score=hvn,
    )


# ══════════════════════════════════════════════════════════════════════════════════════════════
# ZoneStrength 결합 (§4.1, MARKET_ANALYSIS_OBSERVE_REDESIGN.md §4.1 — 구 zone_score S3 slice B)
# ══════════════════════════════════════════════════════════════════════════════════════════════
# 박사패널(퀀트+TA, 2026-06-19) 압박검증 교정 반영:
#   ① s_vol = volume_at_level ⊕ vp_proximity noisy-OR (1 볼륨족 — 이중카운트 차단, §4.3)
#   ② s_approach = 분리 주입 modifier(approach_character.py 별도 모듈 — fired-entry signal, 레이어위반 방지)
#   ③ width_precision = 강도에서 제외(실행 좌표 정밀도 관심사 — 강한 broad HVN shelf 벌점 방지)
#   ④ 결측 볼륨 = honest-cap(full Σw 로 나눔 — present-mass 재정규화가 약 feature 승격하던 것 차단) + coverage
# 도리 정합: 가중치=문헌 prior(0-A, IC-reweightable named dict)·retest 역U 보존(§4.1 log 아님)·
# volume_at_POC 없음→vol_ref(median bar vol) 사용(GradedZone 미보유).

# 결합 prior 가중(established 형태=승법 anchor×가법 base / weak_shadow_tune 계수 — IC 로 교체, 동결 아님).
_BASE_PRIOR_WEIGHTS: Dict[str, float] = {
    "s_vol": 0.35,              # 볼륨족(touch-bar vol ⊕ VP proximity) — 단일 최대(Auction Market Theory)
    "retest": 0.25,            # touch 역U(코드 보존)
    "pivot_prominence": 0.20,  # swing 규모
    "recency": 0.20,           # age 감쇠
}  # Σ=1.0. width_precision 제외(실행 관심사)·s_approach 제외(주입 modifier).

_CONF_FAMILY_WEIGHTS: Dict[str, float] = {  # §4.3 family prior(multiplier 입력 — present family 만)
    "struct": 0.50,   # family_diversity(source 다양성)
    "value": 0.30,    # vwap_proximity(기관 평단 동적 S/R)
    "dyn": 0.20,      # ema_proximity(EMA 동적 S/R)
    "deriv": 0.30,    # R-4: liq_proximity(청산 magnet — OHLC 구조와 직교 파생-포지셔닝). prior=value 동대역
                      #      (IC-reweightable). 핵심: 직교 family 라 present 시 n_fam↑→√br_eff↑(R-3 변별無 치료)
    "vnode": 0.30,    # R-4b: hvn_score(HVN/LVN volume-node — 구조 흡수 강도, HVN↔liq-cluster co-confirm 문헌)
}

_ZS_APPROACH_CLAMP = 0.5          # approach_mod 경계(±) → hold mult [0.5,1.5] (§4.4)
_ZS_FLOOR_COVERAGE = 0.5          # 절대floor: 데이터 coverage 하한
_ZS_FLOOR_PROM = 0.10             # 절대floor: micro-pivot 노이즈 배제(prominence 정규화값)


def _finite_or(v: object, default: float = 0.0) -> float:
    """float 변환 + NaN/inf → default."""
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _noisy_or(*vals: Optional[float]) -> Optional[float]:
    """noisy-OR `1 − Π(1−q)` over present(non-None) 값. 같은 족 상관 증거 결합(가산 이중카운트 아님).
    전부 None → None(결측). 1개만 present → 그 값."""
    present = [_clamp01(v) for v in vals if v is not None]
    if not present:
        return None
    prod = 1.0
    for q in present:
        prod *= (1.0 - q)
    return _clamp01(1.0 - prod)


@dataclass(frozen=True)
class ZoneStrength:
    """ZoneFeatures → 단일 강도 점수(§4.1).

    strength = Q_base · (1+s_conf) · mtf_zone_mult · (1+approach_mod)  (전부 승법 magnet).
    [S4] grade_zones(이진 population 분위)는 프룬 — 연속 strength 가 유일 산출(소비 게이트 = M3/M4)."""
    strength: float            # 연속 강도(≥0)
    q_base: float              # 가법 base [0,1] (honest-capped)
    s_conf: float              # confluence multiplier 입력 [0,1]
    coverage: float            # Σw_present/Σw_all (볼륨 결측 시 <1 = 데이터 불완전 신호)
    family_confluence: float   # s_conf·√N_eff 진단(직교 family 수 보상, §4.3)
    floor_ok: bool             # 절대floor 통과(touch≥1 ∧ prom≥micro ∧ coverage≥thr)

    def as_observe_dict(self) -> Dict[str, float]:
        """진단 dict. [S4] 라이브 emit 은 strength 1필드만(engine_profile) — 본 dict 는 오프라인/테스트."""
        return {
            "zs_strength": self.strength, "zs_q_base": self.q_base, "zs_s_conf": self.s_conf,
            "zs_coverage": self.coverage, "zs_family_confluence": self.family_confluence,
            "zs_floor_ok": 1.0 if self.floor_ok else 0.0,
        }


def compute_zone_strength(
    features: ZoneFeatures,
    *,
    approach_mod: float = 0.0,
    mtf_zone_mult: float = 1.0,
    weights: Optional[Dict[str, float]] = None,
) -> ZoneStrength:
    """ZoneFeatures → ZoneStrength (§4.1 승법 결합). 순수 함수.

    approach_mod = §4.4 hold/break(R-2 주입 approach_strength_mod; study hold-ratio +0.233 orderly /
        −0.483 panic / 0 neutral, approaching 일치 zone 에만). [−0.5,0.5] 클램프.
    mtf_zone_mult = §4.2 cross-TF magnet(주입 — trade.levels.api.mtf_confluence_mult). 비유한/≤0 → 1.0.
    weights = base prior(None=_BASE_PRIOR_WEIGHTS). IC 게이트 단계가 ic_weight(shrunk_ic) 로 교체.
    """
    w = weights or _BASE_PRIOR_WEIGHTS
    # ① s_vol = 볼륨족 noisy-OR(touch-bar 거래량 ⊕ VP proximity) — 이중카운트 차단
    s_vol = _noisy_or(features.volume_at_level, features.vp_proximity)
    base_feats: Dict[str, Optional[float]] = {
        "s_vol": s_vol,
        "retest": features.retest,
        "pivot_prominence": features.pivot_prominence,
        "recency": features.recency,
    }
    # ④ honest-cap: 결측은 full Σw 로 나눔(present-mass 재정규화 금지 — 약 feature 승격 차단).
    # 가중치는 비음수 강제(IC-reweight 확장점 — 음수/비유한 가중이 coverage 를 [0,1] 밖으로 내던 것 차단, Codex S3).
    def _wt(k: str) -> float:
        return max(0.0, _finite_or(w.get(k, 0.0), 0.0))
    total_w = sum(_wt(k) for k in base_feats)
    present_w = sum(_wt(k) for k, v in base_feats.items() if v is not None)
    q_base = 0.0
    if total_w > 0:
        acc = sum(_wt(k) * _clamp01(v) for k, v in base_feats.items() if v is not None)
        q_base = _clamp01(acc / total_w)
    coverage = present_w / total_w if total_w > 0 else 0.0

    # s_conf: family 별 q, 가중평균(present family 만). vp 는 s_vol 로 갔으므로 value=vwap, dyn=ema.
    # R-4: deriv=liq_proximity(직교 파생 family) 추가 → n_fam 1-2→최대4, √br_eff_from_groups 변동 생성(G3 직격).
    fam_q: Dict[str, Optional[float]] = {
        "struct": features.family_diversity,
        "value": features.vwap_proximity,
        "dyn": features.ema_proximity,
        "deriv": features.liq_proximity,
        "vnode": features.hvn_score,
    }
    cw = _CONF_FAMILY_WEIGHTS
    conf_w = sum(cw[k] for k, v in fam_q.items() if v is not None)
    s_conf = 0.0
    if conf_w > 0:
        s_conf = _clamp01(
            sum(cw[k] * _clamp01(v) for k, v in fam_q.items() if v is not None) / conf_w
        )
    n_fam = sum(1 for v in fam_q.values() if v is not None)
    family_confluence = s_conf * math.sqrt(max(0.0, br_eff_from_groups(n_fam, n_fam)))

    # 곱셈 magnet stack
    mtf = _finite_or(mtf_zone_mult, 1.0)
    if mtf <= 0:
        mtf = 1.0
    amod = max(-_ZS_APPROACH_CLAMP, min(_ZS_APPROACH_CLAMP, _finite_or(approach_mod, 0.0)))
    strength = q_base * (1.0 + s_conf) * mtf * (1.0 + amod)

    # 절대 floor
    floor_ok = (
        features.retest > _TOUCH_CURVE[0]               # touch≥1 (touch=0 → 정확히 0.20)
        and features.pivot_prominence >= _ZS_FLOOR_PROM  # micro-pivot 노이즈 배제
        and coverage >= _ZS_FLOOR_COVERAGE               # 데이터 불완전(볼륨 결측 등) 배제
    )
    return ZoneStrength(
        strength=max(0.0, strength), q_base=q_base, s_conf=s_conf,
        coverage=coverage, family_confluence=family_confluence, floor_ok=floor_ok,
    )


__all__ = [
    "ZoneFeatures", "ZoneScoreContext", "compute_zone_features",
    "ZoneStrength", "compute_zone_strength",
]
