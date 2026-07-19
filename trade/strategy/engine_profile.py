"""engine/decide/signal/engine_profile.py — 매매 두뇌 키스톤 (L1 유형 프로필 + L3 진입 근거 로깅).

⭐ 2026-05-30. 수학 학습 메타포(TRADING_BRAIN_ARCHITECTURE.md)의 토대.

- **L1 EngineProfile**: 각 엔진="유형"이 어떤 *근거 조건*(key_conditions)에 의존하는지 선언.
- **공유 조건 추출기**: 봉/거래량/이평/RSI/ADX 등 세부 관찰 → 조건 강도 0..1 ("배경지식" 피처).
- **L3 EntryDecision**: 진입 시 *모든 근거(발화 엔진) + 각 조건강도 + conviction* 을 기록
  (`data/entry_decisions.jsonl`). → L2 ConvictionSizer(여러 근거→비중) + L3 Attribution(계산실수 vs
  잘못된 매칭) 의 입력.

설계 원칙: 로깅은 **행동 무관**(진입 결정 불변, 기록만) → default ON. 추출 실패는 명시적 중립(0.5)/생략.
새 유형 추가 시 `register_profile` 만 하면 자동 편입(미선언 엔진은 DEFAULT 프로필).
"""

from __future__ import annotations

import json
import logging
import math
import os
import statistics
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from trade.observe.analysis.cross_engine_confluence import _group_of
from trade.observe.analysis.effective_breadth import br_eff_from_groups
from trade.observe.analysis.indicators import adx
from trade.observe.analysis.technical import rsi, trend_direction_from_candles
from trade.infra.common.time_utils import iso_now_kst
from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger("crypto.engine.decide.signal.engine_profile")

_LOG_PATH = Settings.entry_decisions_path  # 경로 SSOT (byte-id, conftest 가 _LOG_PATH patch)


def entry_decision_log_enabled() -> bool:
    """진입 근거 로깅 활성. 행동 무관(기록만)이라 default ON."""
    raw = os.environ.get("CRYPTO_ENTRY_DECISION_LOG_ENABLED")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


# ─────────────────────────────────────────────────────────────────────────────
# 공유 조건 추출기 (세부 관찰 → signal side 지지 강도 0..1)
# ─────────────────────────────────────────────────────────────────────────────
def _candles(snapshot: Any, tf: str) -> list:
    return list(getattr(snapshot, f"candles_{tf}", ()) or ())


def _is_long(signal: Any) -> bool:
    return str(getattr(signal, "side", "") or "").lower() in ("long", "buy")


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def cond_trend_align(snapshot: Any, signal: Any) -> float:
    """1h EMA20/50 추세가 signal side 와 일치하면 1.0, 반대 0.0, 미상 0.5."""
    d = trend_direction_from_candles(_candles(snapshot, "1h"), 20, 50)
    if d is None:
        return 0.5
    if (d == "bullish") == _is_long(signal):
        return 1.0
    return 0.0


def cond_volume_surge(snapshot: Any, signal: Any) -> float:
    """최근 15m 거래량 / 직전 20봉 평균. 1x→0, 2x+→1.0."""
    c = _candles(snapshot, "15m")
    if len(c) < 21:
        return 0.5
    vols = [float(getattr(x, "volume", 0.0) or 0.0) for x in c]
    avg = sum(vols[-21:-1]) / 20.0
    if avg <= 0:
        return 0.5
    return _clamp01((vols[-1] / avg) - 1.0)


def cond_rsi_room(snapshot: Any, signal: Any) -> float:
    """signal side 로 갈 여지 (롱: 과매수 아님 / 숏: 과매도 아님). 0..1."""
    closes = [float(getattr(x, "close", 0.0) or 0.0) for x in _candles(snapshot, "15m")]
    r = rsi(closes, 14)
    if r is None:
        return 0.5
    return _clamp01((70.0 - r) / 40.0) if _is_long(signal) else _clamp01((r - 30.0) / 40.0)


def cond_adx_strength(snapshot: Any, signal: Any) -> float:
    """1h ADX 추세강도. 15→0, 40+→1.0 (추세형 유형의 근거)."""
    c = _candles(snapshot, "1h")
    if len(c) < 30:
        return 0.5
    a = adx([x.high for x in c], [x.low for x in c], [x.close for x in c], 14)
    if a is None:
        return 0.5
    return _clamp01((a.adx - 15.0) / 25.0)


# ── Step 2 심화 배치3 (IMP-259): 펀딩/센티 극단성 프리미티브 ──
# 정규화는 각 엔진의 *검증된 발화 임계*에 앵커: 임계에서 0.5(=발화 신호는 항상 quality 통과,
# over-block 없음), 임계의 2× 극단에서 1.0 → grade 변별. side-aware(contrarian 부호 정확).
# 임계값(0.0005/2.5/0.4/20/80)은 calibration(엔진 코드와 동일) — 직관-중요도가 아님.
_FUNDING_EXTREME_REF = 0.0005   # 표준 극단 펀딩(0.05%/8h) = FundingContrarian 임계
_LSR_LONG_EXTREME = 0.4         # LSR 롱 진입 임계(숏 과열)
_LSR_SHORT_EXTREME = 2.5        # LSR 숏 진입 임계(롱 과열)
_FG_THRESH = 20.0               # FearGreed 극단 임계(공포≤20 / 탐욕≥80), 중립 50


def cond_funding_extreme(snapshot: Any, signal: Any) -> float:
    """signal side 유리 펀딩 극단성. short=양수펀딩(롱과열 fade)/long=음수펀딩(숏과열 fade).
    임계 0.0005→0.5, 0.001→1.0, 반대부호→0. 미상 0.5."""
    f = getattr(snapshot, "funding_rate", None)
    if f is None:
        return 0.5
    favorable = float(f) if not _is_long(signal) else -float(f)
    return _clamp01(favorable / (2.0 * _FUNDING_EXTREME_REF))


def cond_lsr_extreme(snapshot: Any, signal: Any) -> float:
    """롱숏비율 극단성. short=高LSR(롱과열)/long=低LSR(숏과열). 중립 1.0→0, 엔진 임계→0.5. 미상 0.5."""
    lsr = getattr(snapshot, "long_short_ratio", None)
    if lsr is None:
        return 0.5
    lsr = float(lsr)
    if _is_long(signal):
        return _clamp01((1.0 - lsr) / (2.0 * (1.0 - _LSR_LONG_EXTREME)))
    return _clamp01((lsr - 1.0) / (2.0 * (_LSR_SHORT_EXTREME - 1.0)))


def cond_fear_greed_extreme(snapshot: Any, signal: Any) -> float:
    """공포탐욕 극단성. long=低(공포)/short=高(탐욕). 중립 50→0, 임계(20/80)→0.5. 미상 0.5."""
    fg = getattr(snapshot, "fear_greed_index", None)
    if fg is None:
        return 0.5
    fg = float(fg)
    denom = 2.0 * (50.0 - _FG_THRESH)  # = 60
    return _clamp01((50.0 - fg) / denom) if _is_long(signal) else _clamp01((fg - 50.0) / denom)


CONDITION_EXTRACTORS: Dict[str, Callable[[Any, Any], float]] = {
    "trend_align": cond_trend_align,
    "volume_surge": cond_volume_surge,
    "rsi_room": cond_rsi_room,
    "adx_strength": cond_adx_strength,
    "funding_extreme": cond_funding_extreme,
    "lsr_extreme": cond_lsr_extreme,
    "fear_greed_extreme": cond_fear_greed_extreme,
}


# ─────────────────────────────────────────────────────────────────────────────
# L1 EngineProfile + 레지스트리
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class EngineProfile:
    name: str
    tf: str                                  # scalp / day / swing
    side_bias: str                           # long / short / both
    key_conditions: Dict[str, float]         # {condition_name: weight}  (Σweight≈1 권장)
    regime_affinity: Dict[str, float] = field(default_factory=dict)


# 미선언 엔진 fallback — 4개 공유 조건 균등.
_DEFAULT_PROFILE = EngineProfile(
    name="DEFAULT", tf="scalp", side_bias="both",
    key_conditions={"trend_align": 0.25, "volume_surge": 0.25, "rsi_room": 0.25, "adx_strength": 0.25},
)

# ⚠️ 2026-05-30 #1 감사 정정: 이전 key_conditions/regime_affinity 는 *직관추정*이라 엔진 실제
# 로직과 어긋났음(adx 를 미사용 엔진에 부여, Scalp3m 역추세에 trend-following 부호반대 등).
# → 각 엔진 evaluate() 를 *읽고 검증된* 조건만, 동일가중(상대중요도는 추측 안 함). regime_affinity 는
# 미검증이라 비움(L0 scoping 소비 시점에 데이터로 결정). **한계**: 4개 generic 추출기
# (trend_align/volume_surge/rsi_room/adx_strength)는 MACD·Stoch·BB·Supertrend·EMA-cross·pullback 을
# 못 잡음 → 그 엔진은 검증가능 부분조건만 커버(근사). 완전 정확은 엔진-노출 조건(향후 리팩터) 필요.
_PROFILES: Dict[str, EngineProfile] = {
    # 1h EMA 추세(trend_align) + RSI 과매수아님(rsi_room). adx/volume_surge 미사용 → 제외.
    "TrendPullback": EngineProfile("TrendPullback", "day", "both",
        {"trend_align": 0.5, "rsi_room": 0.5}),
    # 1h 하락추세 + RSI 과매도아님. adx/volume 미사용 → 제외.
    "Breakdown": EngineProfile("Breakdown", "day", "short",
        {"trend_align": 0.5, "rsi_room": 0.5}),
    # 1h EMA 추세 + ADX≥20(실제 사용). volume_surge 미사용(MACD/Stoch 기반) → 제외.
    "MomentumBurst": EngineProfile("MomentumBurst", "scalp", "both",
        {"trend_align": 0.5, "adx_strength": 0.5}),
    # volume 필터(≥1.5×)만 generic 추출기로 검증가능. EMA9/21·Stoch 는 미커버.
    "Scalp1m": EngineProfile("Scalp1m", "scalp", "both", {"volume_surge": 1.0}),
    # RSI 극단(역추세 BB 평균회귀). trend_align 부호반대·volume 미사용 → 제외.
    "Scalp3m": EngineProfile("Scalp3m", "scalp", "both", {"rsi_room": 1.0}),
    # IMP-329: Day5m 주신호=Supertrend flip(확정 trigger), 거래량 1.2배는 보조 확인.
    # 기존 {volume_surge:1.0} 은 보조조건만 100% → vol_mult 1.2 라 clamp01 0.2 < cond_min
    # 0.5 오차단(2026-05-30 #1 사고 잔재: 엔진 주신호 미반영). supertrend_flip(신호 시 1.0
    # emit) + volume_confirm(vol_mult 정규화 emit) 으로 정합. 둘 다 generic extractor 없음
    # → Day5m 이 setup_conditions 로 emit 필수(누락 시 weighted_condition_strength 에서 제외).
    "Day5m": EngineProfile("Day5m", "day", "both", {"supertrend_flip": 1.0, "volume_confirm": 1.0}),
    # 1h EMA20/50 정렬. adx/rsi 미사용 → 제외. pullback 은 미커버.
    "Day15m": EngineProfile("Day15m", "day", "both", {"trend_align": 1.0}),
    # ── Step 2 심화 (IMP-258, 2026-05-30): 각 evaluate() re-read 검증 → 동일가중(값 1.0=정규화 평균).
    #    graded 프리미티브만; 이진 트리거(BB터치/크로스/돌파/골든포켓/펀딩·OI)는 변별력 없어 제외.
    # BB 스퀴즈 돌파 — 1h 추세정렬 + 볼륨분출(≥1.5×) + RSI 여지(<78/>22).
    "VolatilityContraction": EngineProfile("VolatilityContraction", "scalp", "both",
        {"trend_align": 1.0, "volume_surge": 1.0, "rsi_room": 1.0}),
    # 골든포켓 풀백 — 1h 추세정렬 + ADX≥25 + 볼륨(≥1.2×).
    "FibonacciPullback": EngineProfile("FibonacciPullback", "scalp", "both",
        {"trend_align": 1.0, "adx_strength": 1.0, "volume_surge": 1.0}),
    # VWAP 추세 reclaim/rejection — 1h 추세정렬 + ADX≥25 + 볼륨(≥1.5×).
    "VWAPReclaim": EngineProfile("VWAPReclaim", "scalp", "both",
        {"trend_align": 1.0, "adx_strength": 1.0, "volume_surge": 1.0}),
    # 중립펀딩+OI확장 추세 — 1h 추세정렬 + RSI 여지(<72/>28). 볼륨 0.7× 는 floor(분출 아님) → 제외.
    "FundingFlow": EngineProfile("FundingFlow", "scalp", "both",
        {"trend_align": 1.0, "rsi_room": 1.0}),
    # ── Step 2 심화 배치2 (IMP-258) ──
    # Donchian 채널 돌파(채널=이진) — 1h 추세정렬 + 볼륨분출(×mult) + RSI 여지(<long_max/>short_min).
    "DonchianVolumeBreakout": EngineProfile("DonchianVolumeBreakout", "day", "both",
        {"trend_align": 1.0, "volume_surge": 1.0, "rsi_room": 1.0}),
    # 세션 레인지 돌파(레인지=이진) — 1h 추세정렬 + 볼륨분출 + RSI 여지.
    "SessionRangeBreakout": EngineProfile("SessionRangeBreakout", "day", "both",
        {"trend_align": 1.0, "volume_surge": 1.0, "rsi_room": 1.0}),
    # CVD 다이버전스(divergence=이진 트리거) — 1h 추세정렬 + ADX≥min. 볼륨 0.75× floor → 제외.
    "CVDDivergence": EngineProfile("CVDDivergence", "swing", "both",
        {"trend_align": 1.0, "adx_strength": 1.0}),
    # ALMA 돌파+Stoch(이진) — 볼륨(≥1.5×)만 graded.
    "Scalp1mAlma": EngineProfile("Scalp1mAlma", "scalp", "both", {"volume_surge": 1.0}),
    # ── Step 2 심화 배치3 (IMP-259): 펀딩/센티 극단성 (신규 프리미티브, 단일 core 차원) ──
    # 펀딩 극단 fade — short=롱과열(+funding)/long=숏과열(−funding).
    "FundingContrarian": EngineProfile("FundingContrarian", "scalp", "both",
        {"funding_extreme": 1.0}),
    # 롱숏비율 극단 fade — short=高LSR/long=低LSR.
    "LongShortRatioExtreme": EngineProfile("LongShortRatioExtreme", "scalp", "both",
        {"lsr_extreme": 1.0}),
    # Phase 4 (2026-06-13): LSR funding_flat +EV 포켓 추출 엔진(원본 LSR 진입로직 위임 + funding_flat 게이트).
    # key_conditions 는 원본 LSR 과 동일(lsr_extreme) — funding_flat 은 엔진 게이트지 setup-quality
    # extractor 가 없어 profile 에 넣으면 미측정 skip(Codex S2). 게이트는 evaluate 가, 측정은 lsr_extreme.
    "LongShortRatioFlatFunding": EngineProfile("LongShortRatioFlatFunding", "scalp", "both",
        {"lsr_extreme": 1.0}),
    # 공포탐욕 극단 contrarian — long=공포≤20/short=탐욕≥80.
    "FearGreedExtreme": EngineProfile("FearGreedExtreme", "swing", "both",
        {"fear_greed_extreme": 1.0}),
    # ── Step 2 심화 배치4 (IMP-260) ──
    # Elliott 3파 진입 — 1h 추세정렬(파동방향) + ADX≥min + 볼륨 회복(last.volume, cond 측정봉 일치). 파동/divergence 이진.
    "ElliottWave": EngineProfile("ElliottWave", "swing", "both",
        {"trend_align": 1.0, "adx_strength": 1.0, "volume_surge": 1.0}),
    # ── Step 2 심화 배치5 (2026-05-31): engine-emitted setup_conditions (측정봉 일치) ──
    # Wyckoff Spring(long)/UTAD(short) — spring/upthrust 봉의 거래량분출·리클레임감소·스윙침범깊이.
    # generic 추출기는 [-1] 만 봐서 측정봉 불일치(spring 이 [-2]면 오측정) → 엔진이 직접 emit.
    # setup_primitives.spring_bar_conditions 키. 동일가중(상대중요도 추측 안 함).
    "WyckoffSpring": EngineProfile("WyckoffSpring", "swing", "long",
        {"spring_volume_surge": 1.0, "reclaim_volume_drop": 1.0, "sweep_penetration": 1.0}),
    "WyckoffUTAD": EngineProfile("WyckoffUTAD", "swing", "short",
        {"spring_volume_surge": 1.0, "reclaim_volume_drop": 1.0, "sweep_penetration": 1.0}),
    # KeltnerRSI (MR 하이브리드) — 밴드 밖→안 복귀 깊이 + RSI 50선 크로스 모멘텀.
    # generic cond_rsi_room 은 "복귀"·"50 크로스"를 못 잡음 → 엔진이 emit (측정봉 [-1] 일치).
    # setup_primitives.mr_band_conditions 키.
    "KeltnerRSI": EngineProfile("KeltnerRSI", "scalp", "both",
        {"mr_band_reclaim": 1.0, "rsi_50_momentum": 1.0}),
    # HTFSwingFailure (4h reversal) — 스윙 침범깊이 + 회복강도 + reversal RSI 여지(부호 반대).
    # generic cond_rsi_room 은 trend-following 부호라 reversal 엔진에 정반대 → 엔진 emit (측정봉 일치).
    "HTFSwingFailure": EngineProfile("HTFSwingFailure", "swing", "both",
        {"swing_penetration": 1.0, "reversal_close_strength": 1.0, "rsi_reversal_room": 1.0}),
    # LiquidationRecover (청산 cascade reversal) — 청산규모 + 스탑헌트 sweep깊이 + 회복강도.
    # generic 추출기엔 liquidation/sweep/recovery 차원이 전무 → 엔진 emit (측정봉 일치).
    "LiquidationRecover": EngineProfile("LiquidationRecover", "scalp", "both",
        {"liq_magnitude": 1.0, "sweep_depth": 1.0, "recovery_strength": 1.0}),
    # CrowdedSqueeze (contrarian confluence) — 펀딩·LSR 극단을 *엔진 자기 임계 앵커*로 측정.
    # generic cond_funding/lsr_extreme 은 다른 임계라 발화 신호를 over-block → 엔진 emit.
    "CrowdedSqueeze": EngineProfile("CrowdedSqueeze", "scalp", "both",
        {"funding_squeeze": 1.0, "lsr_squeeze": 1.0}),
    # FVG (fair value gap) — gap 크기 + mid revisit 근접도. ⚠️ 런타임 engine_name="FVGSignal"
    # (fvg_signal.py:347 실측 — _KNOWN_ENGINES 와도 정합). generic 추출기엔 gap 차원 전무 → emit.
    "FVGSignal": EngineProfile("FVGSignal", "scalp", "both",
        {"fvg_gap_size": 1.0, "fvg_mid_proximity": 1.0}),
    # LiquidityGap (orderbook microstructure) — OBI 중앙 프리미티브 + gap 크기.
    # generic 추출기엔 orderbook 차원 전무 → emit (orderbook 스냅샷 측정).
    "LiquidityGap": EngineProfile("LiquidityGap", "scalp", "both",
        {"obi_magnitude": 1.0, "gap_size": 1.0}),
}
# IMP-318 (2026-06-03, 검수 #6 = IMP-312 backlog): 미프로필 engine_name → get_profile 가
# DEFAULT(generic 4조건) 반환 → conviction/attribution 이 *잘못된 조건*으로 계산(학습 오염).
# ⚠️ _PROFILES 는 setup_quality_gate 자격을 **겸직**한다(executor.py 가 has_verified_profile
# = (name in _PROFILES) 로 entry 게이팅 적용). 따라서 프로필 추가 = 그 엔진 entry 게이팅 변경
# (behavioral) → 신규 프로필은 백테/검증 동반 별도 IMP. 그래서 "검증/백테 없이 DEFAULT 를
# 의식적으로 쓰는" 엔진만 아래 _PROFILE_EXEMPT 에 명시(silent 누락 아님). drift 가드
# (tests/test_engine_profile_coverage.py)가 runtime engine_name ⊆ (_PROFILES ∪ _PROFILE_EXEMPT)
# 강제 → 신규 엔진의 silent DEFAULT 편입을 fail-closed 검출.
_PROFILE_EXEMPT: frozenset = frozenset({
    # 실엔진·발화(trade_log 有). trend_align+volume_surge 검증가능하나 프로필 추가 시
    # setup_quality_gate 자동편입(entry 게이팅 변경) → 백테 동반 별도 behavioral IMP 로 분리.
    "MTFConfluenceSwing",
    # price-action 메타(2nd entry) — generic 추출기 미커버. 현재 미발화(trade_log 0). 발화 전 emitted setup_conditions.
    "AlBrooks2ndEntry",
    # Tier1 dispatcher 휴면(IMP-272 미배선, trade_log 0) — funding-cliff/OBI/liquidation 전용 차원, generic 미커버.
    "Tier1FundingCliff", "Tier1OBIExtreme", "Tier1LiquidationReentry",
    # AB-0023 SupportDipLong (신규 역추세 dip-buy, default OFF) — _PROFILES 편입 시 entry 게이팅
    # 변경(behavioral)이라 백테 동반 별도 IMP 까지 generic DEFAULT 의식적 사용. paper 관측용.
    "SupportDipLong",
    # AB-0029 VWAPBandReversion (신규 range fade, default OFF) — 동일 사유 generic DEFAULT.
    "VWAPBandReversion",
    # AB-0029 NakedPOCRevisit (신규 POC 자석, default OFF) — 동일 사유 generic DEFAULT.
    "NakedPOCRevisit",
    # AB-0029 E7 BasisExtremeFade (신규 basis 군집 fade, default OFF) — 동일 사유 generic DEFAULT.
    "BasisExtremeFade",
    # S2-(b) TrendInitiation (추세 초입 진입, 2026-06-30) — setup-quality 는 phase state(국면 전이)
    # 자체라 generic 추출기 미커버. entry_factors 로 근거 제공. 게이팅 미부여(EXEMPT) — 발화/forward
    # cohort 후 _MEASUREMENT_PROFILES 부여 검토(Stage-2).
    "TrendInitiation",
    # S7 TrendlineBounce (빗각 터치 반등, 2026-07-11 default ON paper 섀도우) — setup-quality 는
    # 빗각 geometry(동적 추세선 터치·기울기·터치수)라 generic 추출기 미커버. _PROFILES 편입 시
    # setup_quality_gate 자동편입(entry 게이팅 변경, behavioral) → 백테 동반 별도 IMP 까지 generic
    # DEFAULT 의식적 사용. 발화/forward cohort 후 _MEASUREMENT_PROFILES 부여 검토(Stage-2).
    "TrendlineBounce",
    # W2-S6 RangeBundle (레인지 fade family 복합 z-알파 번들, 2026-07-11 default ON paper 섀도우) —
    # setup-quality 는 구성 8엔진 합성 z-알파(번들 고유 차원)라 generic 추출기 미커버. _PROFILES 편입 시
    # setup_quality_gate 자동편입(entry 게이팅 변경, behavioral) → 백테 동반 별도 IMP 까지 generic
    # DEFAULT 의식적 사용. 발화/forward cohort 후 _MEASUREMENT_PROFILES 부여 검토(Stage-2).
    "RangeBundle",
    # ⬇ 아래 3종(+위 MTFConfluenceSwing)은 게이팅 EXEMPT 유지하되 _MEASUREMENT_PROFILES 에
    #   real key_conditions 부여(엔진 setup_conditions emit) → strength 는 더 이상 generic DEFAULT 아님.
    # IMP-377 A5 CrowdFade (군중↔스마트머니 괴리 동적 z fade) — 측정프로필 有(게이팅 EXEMPT).
    "CrowdFade",
    # IMP-377 A1-ext MaxPainPin (Deribit max-pain 핀 fade, default ON) — 측정프로필 有(게이팅 EXEMPT).
    "MaxPainPin",
    # 2026-07-13 GEXReversal (Deribit 딜러 GEX 만기반전 fade) — 측정프로필 有(게이팅 EXEMPT).
    "GEXReversal",
    # IMP-377 A2 SpotPerpCVD (spot-perp taker CVD 괴리 동적 z fade) — 측정프로필 有(게이팅 EXEMPT).
    "SpotPerpCVD",
    # Phase 5 차트패턴(2026-06-13, default-OFF) — setup-quality 는 패턴 geometry 자체(generic 추출기
    # 미커버)라 EXEMPT. 발화 시 entry_factors 로 근거 제공. 1개씩 활성(forward cohort + codex 후).
    "DoubleBottom", "DoubleTop", "HeadAndShoulders", "InverseHeadAndShoulders",
    "AscendingTriangle", "DescendingTriangle", "SymmetricalTriangle",
    "RangeBreakout", "BullFlag", "BearFlag", "RisingWedge", "FallingWedge", "CupAndHandle",
})
# 주: "ZoneScenario"(Phase 6 scenario-timed 진입 source 라벨)는 engine/decide/signal 시그널 엔진이 아니라
# engine/execute/execution 실행층 라벨 → 시그널 엔진 _PROFILE_EXEMPT(signal-scan 대상)에 넣지 않는다
# (test_exempt_entries_are_real_runtime_engines = signal-scan 대상만 허용). 학습/sl_basis 분리는
# _KNOWN_ENGINES + SL_BASIS_BY_ENGINE 등록으로 충분(둘 다 superset 허용).


def register_profile(profile: EngineProfile) -> None:
    """새 유형(엔진) 추가 시 프로필 등록. 주인님이 전략 줄 때 엔진과 함께 등록."""
    _PROFILES[profile.name] = profile


def get_profile(engine_name: str) -> EngineProfile:
    return _PROFILES.get(engine_name or "", _DEFAULT_PROFILE)


# ── 측정-전용 프로필(게이팅 디커플) ────────────────────────────────────────────
# 문제: _PROFILES 멤버십이 (a) conviction/attribution *측정용* key_conditions 와
# (b) setup_quality_gate *entry 게이팅 자격*(has_verified_profile)을 **겸직** → 미게이팅
# 엔진(EXEMPT)은 measurement strength 도 generic DEFAULT(=가짜 증거)로 떨어져 conviction 변별을
# 오염(generic 59%). 그렇다고 _PROFILES 에 넣으면 entry 게이팅이 바뀜(behavioral, 백테 필요).
# 해결: 측정용 프로필을 별도 레지스트리로 분리. EXEMPT 엔진도 real key_conditions 로 strength 가
# 측정되되(증거품질↑), has_verified_profile(게이팅)은 여전히 _PROFILES 만 봐서 entry 행동 불변.
# conviction sizing 은 default OFF(observe) → 본 측정 개선은 live 진입행동 무영향(관측-안전).
_MEASUREMENT_PROFILES: Dict[str, EngineProfile] = {
    # IMP-377 신규 fade 엔진 — _PROFILE_EXEMPT(게이팅 미부여) 유지하되 측정용 real key_conditions
    # 부여(엔진이 setup_conditions 로 emit, setup_primitives.*_conditions). 이전엔 DEFAULT generic
    # 으로 strength 측정 = conviction generic-59% 오염원. conviction sizing OFF → 관측-안전.
    # 각 dim·정규화·부호는 엔진 evaluate() 코드대조 + Codex(xhigh) 검증(fade 부호 뒤집힘 0).
    "CrowdFade": EngineProfile(
        "CrowdFade", "scalp", "both",
        {"div_zscore_extreme": 1.0, "div_magnitude": 1.0, "taker_aggression": 1.0}),
    "SpotPerpCVD": EngineProfile(
        "SpotPerpCVD", "scalp", "both",
        {"cvd_div_zscore": 0.5, "spot_perp_div_magnitude": 0.25, "perp_chase_imbalance": 0.25}),
    "MaxPainPin": EngineProfile(
        "MaxPainPin", "scalp", "both",
        {"pin_distance": 1.0, "expiry_proximity": 1.0, "oi_conviction": 1.0}),
    "GEXReversal": EngineProfile(
        "GEXReversal", "scalp", "both",
        {"gex_expiry_proximity": 1.0, "atm_oi_concentration": 1.0, "displacement_extent": 1.0}),
    # MTFConfluenceSwing 3-key: htf_trend_separation 은 엔진이 EMA 부호만 쓰고 graded gap 미계산
    # → "이미 계산됨" 위반이라 제외(별도 IMP 면 evaluate 에 gap 계산 추가 후 4-key).
    "MTFConfluenceSwing": EngineProfile(
        "MTFConfluenceSwing", "swing", "both",
        {"pullback_tightness": 1.0, "rvol_expansion": 1.0, "rs_leadership": 1.0}),
}


def register_measurement_profile(engine_name: str, profile: EngineProfile) -> None:
    """측정-전용 프로필 등록(게이팅 자격 미부여). EXEMPT 엔진의 conviction/attribution strength 를
    real key_conditions 로 측정시키되 setup_quality_gate 진입게이팅은 변경하지 않는다."""
    _MEASUREMENT_PROFILES[engine_name] = profile


def get_measurement_profile(engine_name: str) -> EngineProfile:
    """conviction/attribution **strength 측정용** 프로필. 우선순위: _PROFILES(게이팅 겸직) →
    _MEASUREMENT_PROFILES(측정 전용) → DEFAULT. **게이팅(has_verified_profile)은 본 함수가 아닌
    get_profile(=_PROFILES)만** 참조 = 측정/게이팅 디커플."""
    name = engine_name or ""
    return _PROFILES.get(name) or _MEASUREMENT_PROFILES.get(name) or _DEFAULT_PROFILE


def has_measurement_profile(engine_name: str) -> bool:
    """measurement strength 가 real key_conditions(=verified)로 산출되는지. False 면 DEFAULT
    generic(=가짜 증거). profile_verified 라벨의 SSOT(게이팅 _PROFILES 와 분리)."""
    name = engine_name or ""
    return name in _PROFILES or name in _MEASUREMENT_PROFILES


def extract_condition_evidence(engine_name: str, snapshot: Any, signal: Any) -> Dict[str, float]:
    """엔진 프로필의 key_conditions → {condition: 강도 0..1}. 추출 실패는 중립(0.5).

    심화 배치5: 엔진이 *자기 측정봉*에서 emit 한 `signal.setup_conditions` 가 있으면 그 키를
    **우선 사용**(generic 추출기의 측정봉 불일치 해소). emit 안 한 조건만 generic fallback.
    """
    prof = get_measurement_profile(engine_name)   # 측정용(게이팅 디커플) — EXEMPT 도 real conditions
    emitted = getattr(signal, "setup_conditions", None) or {}
    out: Dict[str, float] = {}
    for cond in prof.key_conditions:
        # 1순위: 엔진이 emit 한 측정봉-정확 조건
        if cond in emitted:
            try:
                out[cond] = round(float(emitted[cond]), 4)
                continue
            except (TypeError, ValueError):
                pass
        # 2순위: generic 추출기
        fn = CONDITION_EXTRACTORS.get(cond)
        if fn is None:
            continue
        try:
            out[cond] = round(float(fn(snapshot, signal)), 4)
        except Exception as exc:  # noqa: BLE001 — 조건 추출 실패는 중립 기록(거래 흐름 무영향)
            logger.debug("[engine_profile] cond %s/%s fail: %s", engine_name, cond, exc)
            out[cond] = 0.5
    return out


def weighted_condition_strength(engine_name: str, evidence: Dict[str, float]) -> float:
    """근거 조건들의 가중 평균 강도 (프로필 weight 기준). 0..1."""
    prof = get_measurement_profile(engine_name)   # 측정용(게이팅 디커플)
    num = 0.0
    den = 0.0
    for cond, w in prof.key_conditions.items():
        if cond in evidence:
            num += w * evidence[cond]
            den += w
    return round(num / den, 4) if den > 0 else 0.5


# ─────────────────────────────────────────────────────────────────────────────
# L3 EntryDecision (진입 근거 기록) + conviction
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class EntryDecision:
    ts: str
    symbol: str
    side: str
    chosen_engine: str
    regime: Optional[str]
    conviction: float          # 여러 근거 종합 확신도 (L2 ConvictionSizer 입력)
    n_bases: int               # chosen side 에 동의한 근거(엔진) 수
    bases: List[dict]          # [{engine, side, score, conditions:{name:strength}, strength}]
    entry_price: float
    stop_loss: float
    take_profit_1: Optional[float] = None
    grade: str = ""
    trade_style: str = ""
    # IMP-280 (3a): 신호→체결→대응→결과 join 키 + 시장 맥락(snapshot 순수 읽기, 추가 호출 0).
    decision_id: str = ""
    # IMP-280 (3d): 엔진 native SL basis 라벨(persona override 이전 = 엔진 의도). 미상 "".
    sl_basis: str = ""
    context: Optional[dict] = None

    def to_dict(self) -> dict:
        return asdict(self)


def _capitulation_observe_enabled() -> bool:
    """AB-0033: 진입 컨텍스트에 capitulation_1h 관측 라벨 기록 ON/OFF. 기본 ON(record-only).

    env ``CRYPTO_CAPITULATION_OBSERVE_ENABLED``. =0 이면 미기록(기존 동작 byte-identical).
    """
    return os.getenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _regime_engine_observe_enabled() -> bool:
    """레짐 엔진 observe 계측 ON/OFF. **기본 ON**(record-only, testnet=검증환경 도리, 2026-06-12).

    env ``CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED``(미설정=ON). 진입 ctx 에 regime_verdict/regime_label/
    regime_block_reasons 기록(forward 감사 trail). 행동 무변경(어떤 소비자도 이 키를 읽지 않음 — record-only)
    = 켜도 byte-identical 거동. analyzer(``scripts/analyze_regime_ev.py``)는 raw 필드에서 verdict 를 *재유도*
    하므로 cohort 측정은 ON/OFF 무관하나, 검증완료 record-only 는 ON 으로 라이브 기록을 남긴다(CHARTER
    default-OFF 금지). **OFF(=0)로 끄면 byte-identical** — A/B 효과분리 시에만 사용.
    """
    return os.getenv("CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _eligibility_observe_enabled() -> bool:
    """엔진 net-R eligibility observe 계측 ON/OFF. **기본 ON**(record-only, 검증완료 — 2026-06-12).

    env ``CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED``(미설정=ON). 진입 ctx 에 elig_verdict/elig_basis/
    elig_engine_net_r/elig_strength 기록(진입 시점 판정 영구 보존 = forward OOS 측정 무결성). testnet=
    검증환경 도리상 검증된 record-only 는 ON 관측(default-OFF 금지). OFF(=0)면 byte-identical(A/B 분리용).
    """
    return os.getenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


_ZS_TF_CANDLE = {
    "1m": "candles_1m", "3m": "candles_3m", "5m": "candles_5m", "15m": "candles_15m",
    "30m": "candles_30m", "1h": "candles_1h", "2h": "candles_2h", "4h": "candles_4h",
    "1d": "candles_1d", "1w": "candles_1w", "1mo": "candles_1mo",
}


def _zone_strength_ctx(snapshot: Any, tf: str, liq_levels=()):
    """zone 연속강도(trade.levels.cluster) proximity 입력(vol_ref, ZoneScoreContext)을 *target zone 자체
    TF* 캔들에서 산출. Codex S1: 15m 고정이 아니라 zone TF 로 VP/VWAP/EMA/ATR 을 맞춰야 proximity 가 정합
    (예: 4h target zone 을 15m VP 로 재면 오염). 반환 (vol_ref, ctx). 데이터<10 또는 atr≤0 → ctx=None
    (proximity feature None).
    R-4: liq_levels=((price,weight),...) — 호출부 조기산출 _lqm 재사용(재계산 0) → ctx.liq_levels 주입."""
    try:
        from trade.observe.analysis.technical import wilder_atr, ema_series
        from trade.observe.analysis.volume_profile import compute_volume_profile
        from trade.observe.analysis.vwap import compute_vwap
        from trade.levels.cluster import ZoneScoreContext
    except Exception:  # noqa: BLE001
        return None, None
    # Codex S2: 본문 산출 예외를 여기서 흡수(ctx=None) — proximity 실패가 강도 산출까지 날리지 않게.
    # proximity 실패 = (None,None) → base feature 만으로 강도 산출(honest-cap 이 결측 흡수).
    try:
        cs = list(getattr(snapshot, _ZS_TF_CANDLE.get(str(tf or ""), ""), ()) or ())
        if len(cs) < 10:
            return None, None
        vols = sorted(float(getattr(c, "volume", 0.0) or 0.0) for c in cs[-20:])
        vol_ref = vols[len(vols) // 2] if vols else None
        atr = wilder_atr(cs, 14) or 0.0
        if atr <= 0:
            return vol_ref, None
        vp = compute_volume_profile(cs)
        vw = compute_vwap(cs)
        closes = [float(getattr(c, "close", 0.0) or 0.0) for c in cs]
        emas = tuple((p, ema_series(closes, p)[-1]) for p in (20, 50, 100, 200) if len(closes) >= p)
        # R-4b: HVN/LVN node 분류용 volume 히스토그램(같은 zone-TF cs) → ctx. compute_volume_profile 과
        # 동일 cs(중복 build 1회 추가 — VolumeProfile 은 요약만 노출해 히스토그램 재사용 불가, frozen 보존 우선).
        from trade.observe.analysis.volume_profile import build_volume_histogram
        _vh = build_volume_histogram(cs)
        _hist, _pmin, _bsize = _vh if _vh else ((), 0.0, 0.0)
        return vol_ref, ZoneScoreContext(
            atr=atr, poc=vp.poc if vp else None, vah=vp.vah if vp else None,
            val=vp.val if vp else None, vwap=vw.vwap if vw else None, emas=emas,
            liq_levels=tuple(liq_levels or ()),   # R-4 직교 family(호출부 _lqm 재사용)
            vp_hist=_hist, vp_pmin=_pmin, vp_bsize=_bsize,   # R-4b HVN/LVN
        )
    except Exception:  # noqa: BLE001 — proximity 산출 실패 = base feature 보존(ctx None)
        return None, None


def _build_decision_context(
    snapshot: Any, *, regime: Optional[str], symbol: str,
    entry_price: float = 0.0, stop_loss: float = 0.0, side: str = "",
    take_profit_1: float = 0.0, engine: str = "", ts: str = "",
    trade_style: str = "",
) -> dict:
    """IMP-280: 진입 시점 시장 맥락 (build_entry_decision 이 이미 받은 snapshot 순수 읽기).

    실재하는 필드만 — 없는 값은 None (날조 금지). 추가 시장 호출 없음.
    """
    ctx: dict = {"regime": regime}

    def _g(name: str) -> Any:
        return getattr(snapshot, name, None)

    # 직접 필드 (MarketSnapshot)
    ctx["funding_rate"] = _g("funding_rate")
    ctx["oi_change_pct"] = _g("open_interest_change_pct")
    ctx["long_short_ratio"] = _g("long_short_ratio")
    # LSR self-relative percentile(0~100, observe 2026-06-11): 절대 2.5/0.4 임계가 심볼/레짐 blind 라
    # 군중 baseline(BTC≈1.7~SOL≈3.4) 차이를 '극단'으로 오발화(LongShortRatioExtreme 8,032=전체 70%).
    # 자기분포 percentile 을 진입결정마다 기록 → entry_decisions cohort 로 baseline(저-pct) vs 진짜
    # 극단(고-pct) net-R 비교(analyze_lsr_threshold.py). 미설정 None(byte-identical). enforce 는 cohort+codex 후.
    ctx["long_short_ratio_pct"] = _g("long_short_ratio_pct")
    ctx["fear_greed"] = _g("fear_greed_index")

    # RS / 섹터강도 (IMP-274 객체 — 있을 때만)
    rs = _g("relative_strength")
    if rs is not None:
        ctx["rs_percentile"] = getattr(rs, "percentile", None)
        ctx["rs_vs_btc_pct"] = getattr(rs, "vs_btc_pct", None)
        ctx["rs_outperforms_btc"] = getattr(rs, "outperforms_btc", None)
    sec = _g("sector_strength")
    if sec is not None:
        ctx["sector"] = getattr(sec, "sector", None)
        ctx["sector_percentile"] = getattr(sec, "percentile", None)

    # 파생 (candles 순수 계산, fail-soft)
    mark = 0.0          # 함수 스코프 — per-TF 사다리 + 아래 zone 블록 공유(B4)
    _srmap = None       # B4: sr_levels 단일 SSOT(전 TF 1회 산출) — 구식 _nearest_sr·build_zone_map 대체
    _liq_levels: tuple = ()   # R-4: 청산 magnet (price,weight) — _lqm 블록서 채워 zone 강도(zstr) 직교 family로 재사용
    # R-2 (2026-06-20, SR_OBSERVE_REDESIGN.md §4) — approach_character 1회 조기산출(zone try 와 *독립*).
    # zstr strength 의 approach_mod + 아래 appr_* emit 양쪽이 동일 결과 재사용 = 이중계산 회피(순수 함수).
    # zone try throw 와 무관하게 appr_* 가 종전처럼 산출되도록 *밖*에 둠(결합 회귀 차단). flag OFF → None.
    _appr_char = None
    if side and os.getenv("CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            from trade.observe.analysis.approach_character import classify_approach_character as _cac
            _appr_char = _cac(snapshot, side)
        except Exception:  # noqa: BLE001 — observe, 산출 실패는 진입 무관
            _appr_char = None
    try:
        from trade.observe.analysis.technical import trend_direction_from_candles, wilder_atr
        c1h = _g("candles_1h") or ()
        c4h = _g("candles_4h") or ()
        c15 = _g("candles_15m") or ()
        ctx["trend_1h"] = trend_direction_from_candles(c1h) if len(c1h) >= 51 else None
        ctx["trend_4h"] = trend_direction_from_candles(c4h) if len(c4h) >= 51 else None
        # 슬라이스 E-2 (설계 §6): 형식적 trend-vs-range 축(ADX+Hurst) observe — heuristic up_chop 보다
        # robust한 chop 판별. 행동 무변경(ctx 기록만, cohort 가 up_chop 대비 변별력 비교).
        # 가드 ≥51봉(ADX-14 는 ≥29, Hurst 는 adaptive max_lag=min(50,n//2) 로 ~51봉부터 실가동).
        if len(c1h) >= 51:
            from trade.observe.regime.regime_classifier import classify_trend_range
            _tr = classify_trend_range(
                [c.high for c in c1h], [c.low for c in c1h], [c.close for c in c1h])
            if _tr is not None:
                ctx["trend_range"] = _tr["trend_range"]
                ctx["adx_1h"] = _tr["adx"]
                ctx["hurst_1h"] = _tr["hurst"]
        mark = float(_g("mark_price") or 0.0)
        # 슬라이스 E-4 (설계 §3.3a/§6 D3): forward 청산 density map(OI×leverage proxy=volume-by-price) 의
        # 양방향 최강 자석(거리·강도) observe — sweep-then-reverse 자석 cohort 측정. 행동 무변경(ctx 기록만).
        if len(c1h) >= 51 and mark > 0:
            from trade.observe.analysis.liquidation_map import (
                build_liquidation_density_map, strongest_liq_magnet,
            )
            _lqm = build_liquidation_density_map(c1h)
            _up = strongest_liq_magnet(_lqm, "long", mark)    # favorable 위(short_zones)
            _dn = strongest_liq_magnet(_lqm, "short", mark)   # favorable 아래(long_zones)
            if _up is not None:
                ctx["liq_magnet_up_w"] = _up["weight"]
                ctx["liq_magnet_up_dist"] = _up["distance_pct"]
            if _dn is not None:
                ctx["liq_magnet_dn_w"] = _dn["weight"]
                ctx["liq_magnet_dn_dist"] = _dn["distance_pct"]
            # R-4 (SR_OBSERVE_REDESIGN.md §4): 동일 _lqm *재사용*(재계산 0) → zone-strength 직교 family 입력.
            # 양방향 청산 클러스터 (price, notional_weight) → 아래 zone 강도 블록 _zone_strength_ctx 로 전달.
            if _lqm is not None:
                _liq_levels = tuple(
                    (float(z.price), float(getattr(z, "notional_weight", 0.0) or 0.0))
                    for z in (list(_lqm.long_zones) + list(_lqm.short_zones))
                    if getattr(z, "price", 0.0)
                )
        # B4 (2026-06-14): per-TF S/R 사다리(15m/1h/4h)를 sr_levels(TF-aware strength-graded)로 통일 —
        # 구식 _nearest_sr(micro-pivot ±2 = 0.1% 노이즈 밴드 겹침, 대표님 불만 직결) 폐기. 진입좌표
        # (zone_scenario)와 동일 생산자 = 표시-코어 정합. record-only(소비자 0 — 진입결정 무관, 검증완료).
        # 전 TF 1회 산출 → 아래 zone(near/major/room) 블록과 공유(중복 build 0).
        if mark > 0:
            try:
                from trade.levels.api import build_sr_map as _bsm
                _srmap = _bsm(snapshot)
            except Exception:  # noqa: BLE001 — observe, 산출 실패는 진입 무관
                _srmap = None
            if _srmap is not None:
                # 방향성 선택(지지=현재가 아래·저항=위) — straddle 양쪽노출 역전/겹침 차단(표시 명확).
                from trade.levels.api import (select_directional_sr as _sdsr,
                                                       select_significant_sr as _sssr)
                for _tf in ("15m", "1h", "4h"):
                    _d = _sdsr(_srmap, (_tf,), mark)
                    _sz, _rz = _d.nearest_support, _d.nearest_resistance
                    ctx["sr_" + _tf + "_sup"] = float(_sz.center) if _sz is not None else None
                    ctx["sr_" + _tf + "_res"] = float(_rz.center) if _rz is not None else None
                    # #dashboard(2026-06-15): prominence 상위 *구조* 레벨(nearest 미세스윙과 별개). 표시가
                    # nearest 만 그려 HTF 가 현재가에 뭉치고 진짜 강한 구조를 숨기던 것 해소(대표님 지적).
                    # 표시 전용(진입 무관 — zone_scenario 는 nearest). reach 내 강한 1개.
                    _sig = _sssr(_srmap, (_tf,), mark, top_n=1)
                    _ssup = _sig["supports"][0] if _sig["supports"] else None
                    _sres = _sig["resistances"][0] if _sig["resistances"] else None
                    ctx["sr_" + _tf + "_sig_sup"] = float(_ssup.center) if _ssup is not None else None
                    ctx["sr_" + _tf + "_sig_res"] = float(_sres.center) if _sres is not None else None
                # #dashboard(2026-06-15): 15m S/R 실 zone 폭(lo/hi) — 렌더러가 ±0.12% *고정* band 대신
                # 실제 zone 경계로 색칠(대표님 지적: 고정 % 색칠 금지). 15m 만(렌더러가 15m 만 band 표시).
                _d15 = _sdsr(_srmap, ("15m",), mark)
                _s15, _r15 = _d15.nearest_support, _d15.nearest_resistance
                ctx["sr_15m_sup_lo"] = float(_s15.lo) if _s15 is not None else None
                ctx["sr_15m_sup_hi"] = float(_s15.hi) if _s15 is not None else None
                ctx["sr_15m_res_lo"] = float(_r15.lo) if _r15 is not None else None
                ctx["sr_15m_res_hi"] = float(_r15.hi) if _r15 is not None else None
                # [Wave1 S4 프룬 2026-07-11, H-8] 구 zf_*/zstr_* 44필드 상시 emit 제거 — 라이브 소비
                # 필드는 zstr_{sup,res}_strength 2개뿐(entry_evidence.apply_evidence_tilt favorability
                # 입력 → analysis_score ±5 tilt = order-path). 이 2필드와 산출 경로(_zone_strength_ctx
                # →compute_zone_features→compute_zone_strength, 승계=trade.levels.cluster)는 byte-identical
                # 유지. 나머지 42필드(zf_* 전부 + zstr_* q_base/s_conf/coverage/family_confluence/floor_ok/
                # approach_mod/mtf_mult)는 소비자 0(record-only 직렬화 부채) → emit 중단. 과거 로그 복원
                # 인덱스는 entry_decision_codec._CONTEXT_KEYS 에 보존(APPEND-ONLY). "zstr tilt 유지 vs
                # 해제" 판정은 H-9(오프라인 AUC 게이트) 소관. target zone = select_style_sr(signal style TF,
                # zone_scenario 와 동일 SSOT — Codex S1) · approach_mod=R-2 · mtf=R-5(전부 강도 입력 유지).
                try:
                    from trade.entry.trade_style_policy import get_style_spec, normalize_style
                    from trade.levels.api import select_style_sr as _ssel, mtf_confluence_mult as _mcm
                    from trade.levels.cluster import (
                        compute_zone_features as _czf,
                        compute_zone_strength as _czs,
                    )
                    from trade.observe.analysis.approach_character import approach_strength_mod as _asm
                    _style = normalize_style(trade_style)
                    if _style:
                        _ssr = _ssel(_srmap, get_style_spec(_style).sr_tfs, mark)
                        for _side, _zt in (("sup", _ssr.nearest_support),
                                           ("res", _ssr.nearest_resistance)):
                            if _zt is None:
                                continue
                            _vr, _zc = _zone_strength_ctx(snapshot, getattr(_zt, "tf", ""), _liq_levels)
                            _feat = _czf(_zt, vol_ref=_vr, ctx=_zc)
                            _role = "support" if _side == "sup" else "resistance"
                            _amod = _asm(_appr_char, _role)
                            _mtf = _mcm(_srmap, float(getattr(_zt, "center", 0.0) or 0.0), _role,
                                        getattr(_zt, "tf", ""))
                            ctx[f"zstr_{_side}_strength"] = _czs(
                                _feat, approach_mod=_amod, mtf_zone_mult=_mtf).strength
                except Exception:  # noqa: BLE001 — 산출 실패는 진입 비차단(fail-soft — tilt 는 결측 신호 재정규화)
                    pass
        if len(c15) >= 15 and mark > 0:
            atr = wilder_atr(c15, 14)
            ctx["atr_pct_15m"] = round(atr / mark * 100.0, 4) if atr else None
            vols = [float(getattr(c, "volume", 0.0) or 0.0) for c in c15]
            if len(vols) >= 21:
                avg = sum(vols[-21:-1]) / 20.0
                ctx["rvol_15m"] = round(vols[-1] / avg, 3) if avg > 0 else None
    except Exception:  # noqa: BLE001 — 맥락 산출 실패는 진입 결정 무관
        pass

    # Phase 1 (2026-06-13, 매매시스템 재설계 §BTC다중TF) — 진입 심볼의 전 TF 추세 라벨 +
    # HTF 정렬 스코어 observe. 대표님 미션 "각 TF별 추세 파악" 계측이자 BTC 다중TF 코어(Phase 3)의
    # cohort 토대. trend_direction_from_candles(EMA 정배열, 봇 표준) 재사용 — 재계산 아님.
    # 월봉(1mo)은 history<51(36봉)이라 단기 EMA(8/21)로 산출(정직 표기 — 50EMA 불가).
    # ⚠️ 소프트 프라이어 *측정* 전용 — 어떤 진입결정·방향게이트·사이징도 이 키를 읽지 않음
    #    (observe, byte-identical). 방향 게이트로 쓰는 것은 forward cohort + /codex-quant 후 별도.
    # htf_trend_align_score ∈ [-4,+4] = {1h,4h,1d,1w} bullish(+1)/bearish(-1)/None(0) 합.
    # rollback=CRYPTO_MTF_TREND_OBSERVE_ENABLED=0 → 신규 키 미기록(trend_1h/4h 만=기존 동작).
    if os.getenv("CRYPTO_MTF_TREND_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            from trade.observe.analysis.technical import trend_direction_from_candles as _tdc
            _tf_specs = (
                ("trend_5m", "candles_5m", 20, 50),    # B1(2026-06-13): 분봉 단기추세 통합(Trend Layer 2층)
                ("trend_3m", "candles_3m", 20, 50),
                ("trend_1m", "candles_1m", 20, 50),
                ("trend_15m", "candles_15m", 20, 50),
                ("trend_30m", "candles_30m", 20, 50),
                ("trend_1d", "candles_1d", 20, 50),
                ("trend_1w", "candles_1w", 20, 50),
                ("trend_1mo", "candles_1mo", 8, 21),  # 월봉 history<51 → 단기 EMA(정직 표기)
            )
            for _key, _attr, _fast, _slow in _tf_specs:
                _cs = _g(_attr) or ()
                ctx[_key] = _tdc(_cs, fast=_fast, slow=_slow) if len(_cs) >= _slow else None
            _align = 0
            for _t in (ctx.get("trend_1h"), ctx.get("trend_4h"),
                       ctx.get("trend_1d"), ctx.get("trend_1w")):
                if _t == "bullish":
                    _align += 1
                elif _t == "bearish":
                    _align -= 1
            ctx["htf_trend_align_score"] = _align
            # B1: 분봉 단기추세 통합 점수(1m/3m/5m bullish+1/bearish-1) = 거시와 분리된 단기 추세 상태.
            _st = 0
            for _t in (ctx.get("trend_1m"), ctx.get("trend_3m"), ctx.get("trend_5m")):
                if _t == "bullish":
                    _st += 1
                elif _t == "bearish":
                    _st -= 1
            ctx["short_term_trend_align_score"] = _st
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # Phase 3 (2026-06-13, 재설계 §BTC앵커) — BTC 다중TF 맥락 + 진입 정렬 observe → entry ctx.
    # 대표님 thesis "BTC 방향이 1순위(알트=BTC 베타)" 를 *측정*: 이 (알트) 진입이 BTC 다중TF 추세와
    # 정렬했나(btc_thesis_aligned: long↔confidence>0 / short↔confidence<0). cohort 로 'BTC-정렬 진입
    # net-R vs 역행(반등) 진입 net-R' 비교 → BTC 게이트가 EV 인지 vs 반등롱이 살아있는지(양립) 검증.
    # snapshot.btc_multitf_state 는 bot.py 가 스캔당 1회 주입(Phase 3-1). ⚠️ 측정 전용·소프트 — 어떤
    # 진입결정/방향게이트/사이징도 이 키를 안 읽음(observe, 하드게이트 금지 불변). enforce(BTC 정렬을
    # 가중치로)는 forward cohort n≥30 + /codex-quant 후. rollback=CRYPTO_BTC_ALIGN_OBSERVE_ENABLED=0.
    #
    # BTC 본체(2026-07-14): conf/per_tf 는 여전히 기록(앵커 상태 관측)하되, btc_thesis_aligned 는
    # *알트 vs BTC* 계약이므로 BTC 심볼에는 None. (예전: long+약세 conf → False → 대시보드
    # 'BTC 정렬 ✗' 자기참조 오해. 카운터-멀티TF 여부는 conf 부호·side 로 따로 읽으면 됨.)
    if side and os.getenv("CRYPTO_BTC_ALIGN_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            _bs = _g("btc_multitf_state")
            if _bs is not None:
                _conf = float(getattr(_bs, "trend_confidence", 0.0) or 0.0)
                _sl = str(side).lower()
                ctx["btc_trend_confidence"] = _conf
                ctx["btc_htf_align_score"] = getattr(_bs, "htf_align_score", None)
                _sym_u = str(getattr(snapshot, "symbol", None) or symbol or "").strip().upper()
                _is_btc = _sym_u in ("BTCUSDT", "BTCUSD", "BTC")
                # 진입 side 가 BTC 추세 방향과 정렬했나(soft). conf==0(혼조/미상) → None(강제 분류 안 함).
                # BTC 본체 → 베타 정렬 N/A (None). 알트만 long↔conf>0 / short↔conf<0.
                if _is_btc:
                    ctx["btc_thesis_aligned"] = None
                elif _conf > 0:
                    ctx["btc_thesis_aligned"] = (_sl == "long")
                elif _conf < 0:
                    ctx["btc_thesis_aligned"] = (_sl == "short")
                else:
                    ctx["btc_thesis_aligned"] = None
                _ptf = getattr(_bs, "per_tf_trend", {}) or {}
                ctx["btc_trend_1h"] = _ptf.get("1h")
                ctx["btc_trend_4h"] = _ptf.get("4h")
                ctx["btc_trend_1d"] = _ptf.get("1d")
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # Phase 3 (2026-06-13, 재설계 §상대강도) — RS per-TF observe → entry ctx.
    # 대표님 "(메이저 알트가 BTC 를) 더 많이 따라가느냐 덜 따라가느냐" = TF별 상대강도. 같은 lookback·
    # 같은 TF 에서 rs_tf = alt 수익률 − BTC 수익률(per_tf_return, P3-1 주입). >0 = 알트가 BTC 아웃퍼폼
    # (주도). 기존 relative_strength.vs_btc_pct 규약 동형. ⚠️ 측정 전용·소프트 — 진입결정/사이징 무관
    # (observe). ⚠️ '리더십 보너스(강한 알트 추격 가중)'는 FOMO 재발이라 *측정만*(대표님 결정 D3:
    # 측정·가중치만, 리더십 보너스 제외). enforce 는 cohort + /codex-quant 후. rollback=CRYPTO_RS_PER_TF_OBSERVE_ENABLED=0.
    if os.getenv("CRYPTO_RS_PER_TF_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            _bs = _g("btc_multitf_state")
            _btc_ret = getattr(_bs, "per_tf_return", None) if _bs is not None else None
            if _btc_ret:
                from trade.observe.analysis.btc_multitf_state import pct_change_over as _pco, _rs_lookback
                _lb = _rs_lookback()
                for _tf, _attr in (("1h", "candles_1h"), ("4h", "candles_4h"), ("1d", "candles_1d")):
                    _alt_ret = _pco(_g(_attr) or (), _lb)
                    _br = _btc_ret.get(_tf)
                    if _alt_ret is not None and _br is not None:
                        _rs = _alt_ret - _br
                        ctx[f"rs_{_tf}"] = round(_rs, 6)
                        ctx[f"rs_{_tf}_outperforms"] = _rs > 0
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # B2 ConfluenceZoneMap observe (2026-06-11, §16): 진입 시점 가격이 confluence band(다중 source-family
    # 겹침 구간)의 어디인가 기록. 핵심 측정: 숏이 발화했는데 *바로 아래 강한 지지 band* 가 있나(=ETH 패턴
    # "전저점=4h 지지면 반등→숏 죽음"). nearest support/resistance 거리(ATR)·density(family 다양성)·family.
    # 행동 무변경 record-only. break/hold(B5)·expected_net_R(B3)가 이 맥락을 소비. rollback=ENABLED=0.
    if os.getenv("CRYPTO_ZONE_MAP_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            # B4 (2026-06-14): zone near/major/room 을 sr_levels(전 TF _srmap, 위 per-TF 블록서 1회 산출)
            # 단일 SSOT 로 통일 — 구식 build_zone_map(전TF 병합·단일15m-ATR·role-by-center) 폐기. near_* 는
            # 진입좌표(zone_scenario)와 *동일* select_style_sr(style 참조 TF) = 표시-코어 정합(대표님 "거울").
            # compute_expected_net_r/compute_tp_structure_fit 은 StyleSR 을 duck-type(.nearest_support/_resistance
            # .lo/.hi/.density) 그대로 재사용(수식 무변경). record-only(소비자 0 — 진입결정·사이징 무관, 검증완료).
            from trade.levels.api import select_directional_sr as _sdsr2
            from trade.entry.trade_style_policy import get_style_spec as _gss2, normalize_style as _nst2
            _zstyle = _nst2(trade_style) or "day"     # 미상 시 day(15m/1h) 기본 ladder
            _ztfs = _gss2(_zstyle).sr_tfs
            if _srmap is not None and mark > 0:
                # 방향성 선택(지지 아래/저항 위) — 표시·room 정합. 진입 zone 대기(straddle 양쪽)는
                # zone_scenario(select_style_sr)가 별도 담당. near_*=방향성=역전/겹침 없음.
                ssr = _sdsr2(_srmap, _ztfs, mark)
                _sup, _res = ssr.nearest_support, ssr.nearest_resistance

                def _atr_of(_z):
                    _t = _srmap.by_tf.get(getattr(_z, "tf", "")) if _z is not None else None
                    _a = float(_t.atr) if _t is not None else 0.0
                    return _a if _a > 0 else 0.0
                _sa, _ra = _atr_of(_sup), _atr_of(_res)
                # dist = 현재가↔레벨(center) 거리/ATR_TF. 방향성 선택이라 지지 center<mark·저항 center>mark
                # → 항상 양수(구식 ZoneMap.dist_to_*_atr 의 hi/lo edge 기준은 straddle 서 음수 났음).
                ctx["zone_support_dist_atr"] = (round((mark - float(_sup.center)) / _sa, 3)
                                                if (_sup is not None and _sa > 0) else None)
                ctx["zone_resist_dist_atr"] = (round((float(_res.center) - mark) / _ra, 3)
                                               if (_res is not None and _ra > 0) else None)
                ctx["zone_support_density"] = _sup.density if _sup else None
                ctx["zone_resist_density"] = _res.density if _res else None
                ctx["zone_support_families"] = list(_sup.families) if _sup else None
                ctx["zone_resist_families"] = list(_res.families) if _res else None
                _all = [z for _t in _srmap.by_tf.values() for z in (_t.supports + _t.resistances)]
                ctx["zone_n"] = len(_all)
                # #dashboard: S/R 절대가격 — near=style nearest(진입좌표와 동일), major=전TF outer 경계.
                ctx["zone_support_price"] = float(_sup.center) if _sup is not None else None
                ctx["zone_resist_price"] = float(_res.center) if _res is not None else None
                _sc = [float(z.center) for _t in _srmap.by_tf.values() for z in _t.supports]
                _rc = [float(z.center) for _t in _srmap.by_tf.values() for z in _t.resistances]
                ctx["zone_major_support"] = min(_sc, default=None)
                ctx["zone_major_resistance"] = max(_rc, default=None)
                # C-3 (2026-06-20, SIGNAL_SCENARIO_REDESIGN.md §4) — price-action 시나리오 분류(observe).
                # 엔진명-라우팅(_route_scenario_type)이 *이름만* 보고 고른 scenario_type 을, 후보가 닿은
                # target zone(.lo/.hi)+candles 와의 실제 상호작용(침투·reclaim·follow-through·거래량)으로
                # 분류(Spring sweep-reclaim vs Breakdown vs MR)하고 **일치 여부 기록**. cohort 가 라우팅↔
                # 가격행동 불일치 진입의 net-R 을 검정 → 후속 enforce(라우팅 통일/상태머신 S1+, codex_required)
                # 근거. 신규 scn_pa_* 키 = 기록만(어떤 라우팅/상태전이/사이징도 안 읽음, byte-identical).
                if side and os.getenv("CRYPTO_SCENARIO_CLASSIFIER_OBSERVE_ENABLED", "1").strip().lower() not in (
                    "0", "false", "no", "off", ""
                ):
                    try:
                        from trade.strategy.scenario_classifier import classify_scenario
                        from trade.strategy.scenario.zone_scenario import _route_scenario_type
                        _tz = _sup if side == "long" else _res
                        _c15 = _g("candles_15m") or ()
                        if _tz is not None and _c15:
                            _route = _route_scenario_type(engine, side)
                            _sc_pa = classify_scenario(
                                side, _c15, float(_tz.lo), float(_tz.hi), mark,
                                route_scenario_type=_route,
                            )
                            if _sc_pa is not None:
                                ctx.update(_sc_pa.as_observe_dict())
                    except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
                        pass
                # born_pct 직결(A1): 진입가가 지지↔저항 band 의 어디인가(0=지지 위 여유有, 1=저항 코앞=끝물).
                if entry_price and _sup is not None and _res is not None:
                    try:
                        _lo = float(_sup.center)
                        _hi = float(_res.center)
                        if _hi > _lo:
                            _pir = (float(entry_price) - _lo) / (_hi - _lo)
                            ctx["zone_position_in_range"] = round(max(0.0, min(1.0, _pir)), 3)
                    except (TypeError, ValueError):
                        pass
                # B3 expected_net_R 기하 — room(다음 반대 zone)·fee·driftless null. driftless exp≡−fee
                # (zero-edge) — 진짜 엣지는 cohort empirical p_hit. uncalibrated p_hit 게이트 금지(observe).
                if entry_price and stop_loss and side:
                    from trade.observe.analysis.entry_quality import compute_expected_net_r
                    _eqr = compute_expected_net_r(entry_price, stop_loss, side, ssr)
                    if _eqr is not None:
                        ctx["eqr_room_fav_r"] = _eqr["room_fav_r"]
                        ctx["eqr_fee_r"] = _eqr["fee_r"]
                        ctx["eqr_p_hit_driftless"] = _eqr["p_hit_driftless"]
                        ctx["eqr_room_sufficient"] = _eqr["room_sufficient"]
                # 청산 깊이 observe (§16-3): 엔진 TP1(고정 RR) vs 구조 room. tp_vs_structure=beyond/at/short.
                # 행동 무변경. rollback=CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED=0.
                if (entry_price and stop_loss and side and take_profit_1 and os.getenv(
                    "CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED", "1"
                ).strip().lower() not in ("0", "false", "no", "off", "")):
                    from trade.levels.targets import compute_tp_structure_fit
                    _edf = compute_tp_structure_fit(entry_price, stop_loss, take_profit_1, side, ssr)
                    if _edf is not None:
                        ctx["tp1_r"] = _edf["tp1_r"]
                        ctx["tp_room_ratio"] = _edf["tp_room_ratio"]
                        ctx["tp_vs_structure"] = _edf["tp_vs_structure"]
        except Exception:  # noqa: BLE001 — observe, 실패해도 진입 결정 무관
            pass

    # Phase A1 (2026-06-13, blueprint §0 자리품질) — EQS 단일 헤드라인 observe. 외부AI 보강 #1:
    # "신호 좋아도 자리(RR) 나쁘면 차단" = born_pct 직접 치료. 분산된 자리품질 조각(SEQ rr · room ·
    # position)을 *계획 진입가 기준 RR + grade* 단일 헤드라인으로 통합 — room/position 은 위 zone
    # 블록이 이미 ctx 에 적재(eqr_room_fav_r/zone_position_in_range)하므로 주입 재사용(중복계산 0).
    # grade 경계 = 검증된 SEQ 결정경계(SEQ_RR_ABS_MIN/LIVE_RR_MIN/RR_ENTER_NOW) import 재사용
    # (직관 임계 금지, 0-A). ⚠️ observe 라벨일 뿐 게이트 아님 — enforce(나쁜자리 차단/size↓)는
    # forward net-R cohort(scripts/analyze_eqs_cohort.py grade별 net-R) + /codex-quant 후 별도.
    # rollback: 이 블록(eqs_rr/eqs_grade/eqs_components_complete)=CRYPTO_EQS_OBSERVE_ENABLED=0.
    # ⚠️ zone_position_in_range 는 위 zone-map 블록 소속 → 그 롤백은 CRYPTO_ZONE_MAP_OBSERVE_ENABLED=0
    # (Codex S2: A1 추가필드 전체 롤백은 두 플래그 모두 필요).
    if (side and entry_price and stop_loss and take_profit_1 and os.getenv(
        "CRYPTO_EQS_OBSERVE_ENABLED", "1"
    ).strip().lower() not in ("0", "false", "no", "off", "")):
        try:
            from trade.entry.entry_quality_score import compute_entry_quality_score
            _eqs = compute_entry_quality_score(
                entry_price, stop_loss, take_profit_1, side,
                room_fav_r=ctx.get("eqr_room_fav_r"),
                room_sufficient=ctx.get("eqr_room_sufficient"),
                position_in_range=ctx.get("zone_position_in_range"),
            )
            if _eqs is not None:
                ctx["eqs_rr"] = _eqs.rr
                ctx["eqs_grade"] = _eqs.grade
                ctx["eqs_components_complete"] = _eqs.components_complete
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # Phase A2 (2026-06-13, blueprint §0 Liquidity Layer) — Liquidity Trap Risk observe. 외부AI 보강 #2:
    # 청산맵을 TP뿐 아니라 *진입 위험도*에도. 진입이 익절경로에서 반대-포지션 청산 자석(long→위 short-liq
    # /short→아래 long-liq)을 통과하면 sweep-then-reverse 함정 위험. ⚠️liquidation_map=추정(보조) → raw
    # 신호(거리·경로통과·자석수)만 기록(직관 점수 금지, 0-A). 행동 무변경 observe(소비자 0). cohort=
    # analyze_liquidity_trap_cohort.py. enforce(size↓/보류)는 forward cohort + 실시간 청산 heatmap 후.
    # rollback=CRYPTO_LIQ_TRAP_OBSERVE_ENABLED=0(byte-identical).
    if (side and entry_price and take_profit_1 and os.getenv(
        "CRYPTO_LIQ_TRAP_OBSERVE_ENABLED", "1"
    ).strip().lower() not in ("0", "false", "no", "off", "")):
        try:
            from trade.observe.analysis.liquidity_trap_risk import compute_liquidity_trap_risk
            _ltr = compute_liquidity_trap_risk(side, entry_price, take_profit_1, snapshot)
            if _ltr is not None:
                ctx["liq_trap_distance_pct"] = _ltr["liq_trap_distance_pct"]
                ctx["liq_trap_in_path"] = _ltr["liq_trap_in_path"]
                ctx["liq_trap_cluster_count"] = _ltr["liq_trap_cluster_count"]
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # Phase B2 (2026-06-13, blueprint §0 Structure Layer) — MSS(Market Structure Shift) 독립 observe.
    # 외부AI 보강 #3: 추세보다 추세*전환 순간*이 돈 → LL·LH→HL·HH 전환을 추세와 *별도 계층*으로 감지.
    # detect_structure_shift(trend_reversal._swing_structure_flip 재사용, lookahead-safe) 로 1h/15m 의
    # 구조 flip(bullish/bearish/None) + mss_aligned(flip 방향=진입 side?) 기록. 행동 무변경 observe
    # (소비자 0). cohort=analyze_mss_cohort.py(fresh MSS-aligned 진입 net-R). enforce(MSS 가중치)는
    # forward cohort + /codex-quant 후. rollback=CRYPTO_MSS_OBSERVE_ENABLED=0(byte-identical).
    if (side and os.getenv("CRYPTO_MSS_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    )):
        try:
            from trade.observe.analysis.trend_reversal import detect_structure_shift
            _side_dir = "bullish_flip" if str(side).lower() == "long" else "bearish_flip"
            _mss_1h = detect_structure_shift(_g("candles_1h"))
            _mss_15m = detect_structure_shift(_g("candles_15m"))
            ctx["mss_flip_1h"] = _mss_1h
            ctx["mss_flip_15m"] = _mss_15m
            # aligned: 어느 TF든 진입 방향과 같은 구조전환이 막 일어났나(강한 confluence)
            ctx["mss_aligned"] = bool(_mss_1h == _side_dir or _mss_15m == _side_dir)
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # B5 approach character observe (2026-06-11, §16 ②DIRECTION): 진입 시점 *접근의 성격*
    # (RSI14·vol배수·6봉 속도 → orderly/panic → hold/break)을 기록. B3 room(=WHERE 거리)이 driftless
    # null(엣지 0)인 걸 채울 *방향 drift* 측정 = "이 진입이 zone 을 hold/break 하는 쪽으로 갔나
    # (appr_thesis_aligned)". support_bounce/resistance_reject study 양측 실증공식 포팅(임계 직관아님).
    # 순수 read-only·행동 무변경(observe). B2 와 독립(zone_map 불요 — 접근성격은 순수 price-action).
    # cohort=analyze_approach_character.py(thesis_aligned net-R 변별). enforce(방향게이트/regime DEMOTE)는
    # cohort n≥30 + /codex-quant 후에만. rollback=CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED=0(byte-identical).
    if side and os.getenv("CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            _ac = _appr_char   # R-2: 위(zone 블록) 조기산출 재사용 — 이중계산 회피(동일 snapshot+side 순수결과)
            if _ac is not None:
                ctx["appr_character"] = _ac["character"]
                ctx["appr_predicts"] = _ac["predicts"]
                ctx["appr_thesis_aligned"] = _ac["thesis_aligned"]
                ctx["appr_approaching"] = _ac["approaching"]
                ctx["appr_rsi_14"] = _ac["rsi_14"]
                ctx["appr_vol_ratio"] = _ac["vol_ratio"]
                ctx["appr_speed_pct"] = _ac["approach_speed_pct"]
        except Exception:  # noqa: BLE001 — observe, 실패해도 진입 결정 무관
            pass

    # Phase C (2026-06-13, blueprint §0 진입=확률시나리오) — A/B/C 확률 시나리오 observe. 외부AI 보강 #4:
    # 단일 시나리오 금지 → A(hold/bounce)·B(sweep)·C(break) 확률을 *실시간 갱신*(=대표님이 원한 "LLM
    # 생각 과정"). ⚠️확률=직관 아님 — P(hold)=approach_character 검증 study 실현율(orderly 0.74/panic
    # 0.31)·B(sweep)=A2 liq 자석 qualifier(질량분할 발명 회피). appr_character(B5)·liq_trap_in_path(A2)
    # 가 위에서 이미 산출 → 재사용(중복계산 0). 행동 무변경 observe(소비자 0). cohort=
    # analyze_scenario_prob_cohort.py(P(hold) 캘리브레이션 + dominant별 net-R). enforce(시나리오 가중)는
    # 캘리브레이션 + /codex-quant 후. rollback=CRYPTO_SCENARIO_PROB_OBSERVE_ENABLED=0(byte-identical).
    if (side and ctx.get("appr_character") is not None and os.getenv(
        "CRYPTO_SCENARIO_PROB_OBSERVE_ENABLED", "1"
    ).strip().lower() not in ("0", "false", "no", "off", "")):
        try:
            from trade.observe.analysis.scenario_probabilities import compute_zone_scenario_probabilities
            _sp = compute_zone_scenario_probabilities(
                ctx.get("appr_character"), ctx.get("liq_trap_in_path")
            )
            ctx["scenario_p_hold"] = _sp["scenario_p_hold"]
            ctx["scenario_p_break"] = _sp["scenario_p_break"]
            ctx["scenario_sweep"] = _sp["scenario_sweep"]
            ctx["scenario_dominant"] = _sp["scenario_dominant"]
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # Phase 1 (2026-06-13, 재설계 §anti-FOMO) — over_extension(끝물 진입 정도) → entry ctx observe.
    # born_pct 97%(끝물 FOMO) 근본을 *진입결정마다* 계측: ext_score(기하 과확장 0~1)·flow_confirm(흐름
    # 동의)·would_action(pass/size_down/queue_pullback/block). 현재 executor journal(over_extension, R9 이전엔
    # over_extension_observe)에만 있어 entry_decisions cohort 와 join 불가 → 동일 산출(evaluate_from_signal —
    # recompute 아님)을 entry ctx 에도 적재. ⚠️측정 전용 — executor veto 경로(opt-in 별개)와 무관, 행동 무변경.
    # rollback=CRYPTO_OVER_EXT_OBSERVE_CTX_ENABLED=0.
    if (side and entry_price and os.getenv(
        "CRYPTO_OVER_EXT_OBSERVE_CTX_ENABLED", "1"
    ).strip().lower() not in ("0", "false", "no", "off", "")):
        try:
            from types import SimpleNamespace as _SN
            from trade.execute import over_extension_gate as _oeg
            _oev = _oeg.evaluate_from_signal(_SN(side=side, entry_price=entry_price), snapshot)
            if _oev is not None:
                ctx["over_ext_score"] = round(_oev.ext_score, 4)
                ctx["over_ext_flow_confirm"] = round(_oev.flow_confirm, 4)
                ctx["over_ext_flow_strong"] = _oev.flow_strong
                ctx["over_ext_action"] = _oev.action
                ctx["over_ext_hardcap"] = _oev.hardcap
                # C-4 (2026-06-20, SIGNAL_SCENARIO_REDESIGN.md §5) — order-flow 상태 라벨(observe).
                # over_ext verdict(_oev) *컴포넌트만 재사용*(재계산·새 z-score·네트워크 0 = lookahead 위험 0)
                # → ABSORPTION(저-ext+강한 방향 flow+고거래량 = 매집, over_ext가 `pass`로 뭉개는 유일 비중복
                # 축) / EXHAUSTION(extended+flow역행 = over_ext block relabel, suppress는 데이터반증→observe만)
                # / AMBIGUOUS. of_state = 기록만(over_ext 단일 SSOT action 경로 불변, byte-identical).
                if os.getenv("CRYPTO_ORDER_FLOW_STATE_OBSERVE_ENABLED", "1").strip().lower() not in (
                    "0", "false", "no", "off", ""
                ):
                    try:
                        from trade.strategy.order_flow_state import classify_order_flow_state
                        _ofs = classify_order_flow_state(_oev)
                        if _ofs is not None:
                            ctx.update(_ofs.as_observe_dict())
                    except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
                        pass
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # Phase 1 (2026-06-13, 재설계 §진입타이밍) — zone_scenario would-be 진입좌표 → entry ctx observe.
    # 대표님 미션의 "얼마 오면 1차/2차 진입" 좌표를 *진입결정마다* 기록 + **zs_born_past_enter1_r**(실제
    # 진입가가 이상적 zone 진입가 enter1 을 추세방향으로 얼마나 지나쳤나, R 단위)= born_pct 97% 끝물진입의
    # per-decision 측정(>0=chase). build_zone_scenario(동일 planner 재사용) → enter1/enter2/sl/tp/room.
    # ⚠️측정 전용 — scenario_queue 실발주(P5)는 별개, 행동 무변경. rollback=CRYPTO_ZONE_SCENARIO_OBSERVE_ENABLED=0.
    if (side and os.getenv(
        "CRYPTO_ZONE_SCENARIO_OBSERVE_ENABLED", "1"
    ).strip().lower() not in ("0", "false", "no", "off", "")):
        try:
            from trade.strategy.scenario.zone_scenario import build_zone_scenario
            # B3b(S2): 실 trade_style 전달 — scalp 기본 시 DAY/SWING 진입의 zs_* observe 가 scalp TF
            # 좌표로 오염되던 것 교정. 미상 시 enqueue 경로(:1088)와 동일 'scalp' 폴백.
            # C-ZS1(2026-07-14): block_reason 전달 — 실패 시 침묵 키부재 → 사유 측정(성공률 진단).
            _zs_blk: list = []
            _zs = build_zone_scenario(
                snapshot, side, engine, trade_style=trade_style or "scalp",
                block_reason=_zs_blk,
            )
            if _zs is not None:
                ctx["zs_ok"] = True
                ctx["zs_enter1"] = _zs.enter1
                ctx["zs_enter2"] = _zs.enter2
                ctx["zs_structural_sl"] = _zs.structural_sl
                ctx["zs_tp"] = _zs.tp
                ctx["zs_tp2"] = getattr(_zs, "tp2", None)
                ctx["zs_room_fav_r"] = _zs.room_fav_r
                ctx["zs_room_sufficient"] = _zs.room_sufficient
                # 도면 메타(대시보드 시나리오 브리핑: 1·2차·leg·family)
                ctx["zs_leg_policy"] = getattr(_zs, "leg_policy", None) or None
                ctx["zs_entry_mode"] = getattr(_zs, "entry_mode", None) or None
                ctx["zs_scenario_type"] = getattr(_zs, "scenario_type", None) or None
                ctx["zs_observe_family"] = getattr(_zs, "observe_family", None) or None
                ctx["zs_exit_archetype"] = getattr(_zs, "exit_archetype", None) or None
                ctx["zs_target_lo"] = getattr(_zs, "target_lo", None)
                ctx["zs_target_hi"] = getattr(_zs, "target_hi", None)
                # OWNER E2: band / invalidation / scenario attribution keys
                _b1 = getattr(_zs, "entry_band1", None) or {}
                _b2 = getattr(_zs, "entry_band2", None) or {}
                if isinstance(_b1, dict):
                    ctx["zs_entry_band1_best"] = _b1.get("best")
                    ctx["zs_entry_band1_worst"] = _b1.get("worst")
                if isinstance(_b2, dict):
                    ctx["zs_entry_band2_best"] = _b2.get("best")
                    ctx["zs_entry_band2_worst"] = _b2.get("worst")
                ctx["zs_force_at_edge"] = bool(getattr(_zs, "force_at_edge", True))
                ctx["zs_plan_rr_worst"] = getattr(_zs, "plan_rr_at_full_fill_worst", None)
                _inv = getattr(_zs, "invalidation", None) or {}
                if isinstance(_inv, dict):
                    ctx["zs_invalidation_kind"] = _inv.get("kind")
                ctx["zs_scenario_id"] = getattr(_zs, "scenario_id", None) or None
                ctx["zs_strategy_id"] = getattr(_zs, "strategy_id", None) or None
                _risk = abs(_zs.enter1 - _zs.structural_sl)
                if entry_price and _risk > 0:
                    _past = ((entry_price - _zs.enter1)
                             if str(side).lower() == "long"
                             else (_zs.enter1 - entry_price))
                    ctx["zs_born_past_enter1_r"] = round(_past / _risk, 3)
            else:
                ctx["zs_ok"] = False
                ctx["zs_block_reason"] = (
                    str(_zs_blk[-1]) if _zs_blk else "unknown"
                )
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # AB-0033 (observe·record-only) — capitulation 환경 라벨(**1h** RSI<30+vol≥2x+급락).
    # ⚠️ 보조 환경맥락 라벨이지 AB-0029 의 *15m 진입봉* 거래량확인 instrument 가 아니다(quant 감사
    # 2026-06-09): project_support_bounce_study(Codex 검증)가 capitulation 변별력은 일/주 레벨 ~69%,
    # **intraday 15m ~35%(거의 무변별)** 이라 입증 — 1h capitulation × 15m Breakdown 진입은 TF 불일치.
    # AB-0029 의 진입봉 confirmation 1차 instrument 는 *이미 존재하는* `rvol_15m`(위 블록)이다. 본 라벨은
    # ① 1h 환경맥락 보조 stratify ② 타 cohort(SupportDipLong capitulation 가드 등) 재사용용. enforce
    # 판정 근거로 단독 사용 금지. 진입 결정·conviction·attribution 무관(신규 키, compute_mistake_id 미참조).
    # detect_capitulation_breakdown 는 execution 모듈 순수 함수 → lazy import(signal→execution 레이어 smell,
    # 향후 analysis/ 이전 검토. 부수효과 없음). 예외 시 False(키는 항상 존재 — None 모호성 제거, qa 감사).
    if _capitulation_observe_enabled():
        _capit = False
        try:
            from trade.execute.support_resistance_gate import detect_capitulation_breakdown
            _capit = bool(detect_capitulation_breakdown(snapshot))
        except Exception:  # noqa: BLE001 — 관측 라벨 산출 실패는 진입 결정 무관(False 유지)
            _capit = False
        ctx["capitulation_1h"] = _capit

    # 레짐 엔진 observe (2026-06-12, SYSTEM_DIAGNOSIS §Part 2): trend×vol×funding×OI 다요인을 단일
    # momentum verdict(allow/block/neutral)로 *합성*해 기록. 근거(§2-2/2-3 실측 net-R): block(출혈집중)=
    # up_chop −0.49R/mid_rvol −0.31R/TF_mixed −0.25R/funding_neg −0.36R; allow(breakeven근접)=trend_aligned
    # ∩ OI_up ∩ (high_rvol ∨ funding_flat). regime_classifier 는 *재계산 아님* — 위에서 이미 산출된 ctx
    # 스칼라(regime/trend_1h·4h/rvol_15m/funding_rate/oi_change_pct)를 analyze_conditional_ev 와 동일
    # 버킷으로 합성(SSOT). 행동 무변경 observe(진입결정·conviction·attribution·사이징·주문 무관).
    # enforce(verdict→진입차단)는 별도작업: cohort n≥30(analyze_regime_ev.py)+/codex-quant 후. **기본 ON**
    # (record-only, byte-identical — _regime_engine_observe_enabled() 기본 "1") — analyzer 는 raw 필드에서
    # 재유도하므로 이 키 없이도 측정. 임계는 §Part 2 실측치(직관 아님).
    if _regime_engine_observe_enabled():
        try:
            from trade.observe.regime.regime_classifier import classify_momentum_verdict
            _rv = classify_momentum_verdict(
                regime_label=ctx.get("regime"),
                trend_1h=ctx.get("trend_1h"),
                trend_4h=ctx.get("trend_4h"),
                rvol_15m=ctx.get("rvol_15m"),
                funding_rate=ctx.get("funding_rate"),
                oi_change_pct=ctx.get("oi_change_pct"),
            )
            if _rv is not None:
                ctx["regime_verdict"] = _rv["momentum_verdict"]
                ctx["regime_label"] = _rv["regime_label"]
                ctx["regime_block_reasons"] = _rv["block_reasons"]
        except Exception:  # noqa: BLE001 — observe, 실패해도 진입 결정 무관
            pass

    # 엔진 net-R eligibility observe (2026-06-12, §Part 2 / §5 P1): (engine, 현재 조건) → eligibility
    # verdict(eligible/downsize/suppress)을 *기록만* 한다. 근거: fade 2엔진(FearGreed+LSR, n40)=손실 64%
    # (§2-1), 유일 +EV 포켓=LSR×funding_flat(+0.010R/n11, §2-2). Kelly(글로벌 sizing)와 *겹치지 않는*
    # 가치: ① 조건-aware(LSR funding_flat 포켓 보존 — Kelly 글로벌은 LSR 통째 차단) ② eligibility 층
    # (candidate-selection/gate_policy 인접, sizing 아님). 맵=data/eligibility_map.json(net-R SSOT,
    # build_eligibility_map.py). 행동 무변경 observe(진입결정·conviction·attribution·사이징·주문 무관 —
    # 어떤 소비자도 이 키를 읽지 않음, regime_verdict 와 동일). **기본 ON**(record-only, byte-identical —
    # _eligibility_observe_enabled() 기본 "1") — 맵 부재
    # 시에도 None(미기록). enforce(verdict→억제/축소)는 forward cohort n≥30(analyze_eligibility_cohort.py)
    # + /codex-quant 후 별도. risk-monotonic(suppress 강도=−EV 깊이 비례) — blanket 아님.
    if engine and _eligibility_observe_enabled():
        try:
            from trade.observe.analysis.engine_eligibility import (
                classify_eligibility,
                feature_buckets_from_context,
                load_eligibility_map,
            )
            _emap = load_eligibility_map()
            if _emap is not None:
                # ts = decision ts(caller 가 EntryDecision.ts 와 *동일* 값 주입) → 기록 verdict 의
                # session 버킷이 cohort 재유도(persisted ts)와 일치(Codex S2: KST 경계 split 방지).
                # 미주입 시 iso_now_kst() fallback. regime= top-level fallback(_features 정합).
                _buckets = feature_buckets_from_context(
                    ctx, symbol=symbol, side=side, ts=(ts or iso_now_kst()),
                    regime=str(regime or ""),
                )
                _elig = classify_eligibility(engine, _buckets, _emap)
                if _elig is not None:
                    ctx["elig_verdict"] = _elig["verdict"]
                    ctx["elig_basis"] = _elig["basis"]
                    ctx["elig_engine_net_r"] = _elig["engine_net_r"]
                    ctx["elig_strength"] = _elig["strength"]
        except Exception:  # noqa: BLE001 — observe, 실패해도 진입 결정 무관
            pass

    try:
        from trade.observe.market_context.tier import classify_symbol_tier
        ctx["tier"] = classify_symbol_tier(symbol)
    except Exception:  # noqa: BLE001
        pass

    # M-1 (market_context 미러스윕 #2): Amihud 비유동성 observe metric. record-only — classify_symbol_tier
    # (risk 소비)는 불변. 정적 tier→측정유동성 토대(tier 연속화 enforce=M-4 forward 후). _g 일봉 재사용.
    try:
        from trade.observe.market_context.tier import compute_amihud_illiquidity
        _illiq = compute_amihud_illiquidity(_g("candles_1d"))
        if _illiq is not None:
            ctx["amihud_illiq"] = _illiq
    except Exception:  # noqa: BLE001 — observe-only, 진입 결정 무관
        pass

    # 뉴스 통합 N1-2 (WORK_news_trading_integration): 진입 결정 시점에 *실제 참고 가능했던* 뉴스를
    # decision_id 와 함께 기록(forward-only, 회고 join용). url 제외·count cap. snapshot.news 비면 무영향.
    try:
        _news = getattr(snapshot, "news", ()) or ()
        if _news:
            _keys = ("ts", "source", "provider", "headline", "symbols")
            ctx["news"] = [
                {k: d[k] for k in _keys if k in d}
                for d in _news[:8] if isinstance(d, dict)
            ]
    except Exception:  # noqa: BLE001 — 기록 실패는 흡수(진입 흐름 무영향)
        pass

    # C-2 (2026-06-20, SIGNAL_SCENARIO_REDESIGN.md §3.2) — 단일 신호 6차원 품질(observe).
    # 위에서 ctx 가 만든 필드(htf_trend_align_score·eqs_grade·rvol_15m·appr_rsi_14·over_ext_*·
    # regime_verdict·news)만 *재사용*(재계산 0) → effective_breadth de-correlation(raw 가중합 금지, D2)
    # + thesis_type-aware hard-veto(continuation 만 HTF veto = 방향=setup 보존). 신규 sq_* 키 = 기록만,
    # 어떤 진입결정/사이징/방향게이트도 안 읽음(byte-identical). enforce 는 forward AUC>0.55 후(설계 §8).
    if side and os.getenv("CRYPTO_SIGNAL_QUALITY_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            from trade.strategy.signal_quality import compute_signal_quality
            _sq = compute_signal_quality(side, engine, ctx)
            ctx.update(_sq.as_observe_dict())
        except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
            pass

    # C-5 (2026-06-20, SIGNAL_SCENARIO_REDESIGN.md §3.1) — 차트패턴 신뢰도 등급(observe label).
    # 기하≠수익(Lo 2000): pattern_tier=A/B/C_folklore 기록만(비-차트패턴=None). C-7 등급이 소비 후보
    # (tier-C down-weight). folklore *차단*은 weapon-toggle(default-OFF) 별도 — 여기선 라벨. byte-identical.
    try:
        from trade.strategy.pattern_reliability import pattern_tier as _ptier
        _pt = _ptier(engine)
        if _pt is not None:
            ctx["pattern_tier"] = _pt
    except Exception:  # noqa: BLE001 — observe, 진입 결정 무관
        pass

    # ①-갭1 (2026-06-21, MARKET_ANALYSIS_OBSERVE_REDESIGN.md §7) — 6그룹 market_state_score 결과를
    # 진입결정 ctx 에 영속(entry_decisions journal). 현재 CryptoAnalysisReport 의 메모리 observe 로만 존재 →
    # forward-IC/AUC 사후검정의 *데이터 배관 자체*가 미완(영속 안 하면 Stage 2 에서 "데이터 없음" dead-link).
    # analyze_snapshot 은 *동일 snapshot* 으로 재계산(진입가/SL 이후 데이터 미사용 = lookahead 0, forward-only)
    # 이고 _safe_market_state 가 fail-soft. **순수 observe** — entry_evidence/tilt 가 market_* 키를 안 읽음
    # (라이브 .score/grade/사이징 무변경, grep 확인). zs_/regime_verdict/elig_ 블록 동형 + 토글 없음(도리#6).
    try:
        from trade.observe.analysis.confluence import analyze_snapshot as _analyze_ms
        _msr = _analyze_ms(snapshot)
        if _msr is not None:
            ctx["market_state_score"] = _msr.market_state_score
            ctx["market_conviction"] = _msr.market_conviction
            ctx["market_group_scores"] = dict(_msr.market_group_scores or {})
            ctx["market_br_eff"] = _msr.market_br_eff
            ctx["market_n_active"] = _msr.market_n_active
            ctx["market_rho_bar"] = _msr.market_rho_bar
            ctx["market_coverage"] = _msr.market_coverage
    except Exception:  # noqa: BLE001 — observe, 진입 결정 무관(fail-soft 키 생략)
        pass
    return ctx


def _safe_strength(v: object) -> Optional[float]:
    """strength → finite float 또는 None(malformed/NaN/inf). 진입경로 crash 방지(Codex S3)."""
    try:
        f = float(v if v is not None else 0.0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def compute_conviction(bases: List[dict], chosen_side: str) -> float:
    """A' conviction = |Score|·√BR_eff (effective-breadth 인식 — D4 fix, AUC 0.49 치료).

    슬라이스 D (2026-06-20). 설계 SSOT = MARKET_ANALYSIS_OBSERVE_REDESIGN.md §3.4 + effective_breadth.
    구식(strength 단순합 + same-TF decay)은 상관 신호(같은 정보원)를 이중카운트해 net-R 무변별
    (AUC 0.49, project_conviction_uninformative). A' 은:
      (a) 동의 근거를 **직교 정보원 그룹**(`_group_of`, NOT tf)으로 묶고 그룹내 중복은 mean 으로
          denoise(=같은-소스 redundancy 무보상),
      (b) |Score| = mean(group_means) ∈ [0,1] (그룹수 무관 — breadth 는 √BR_eff 만 운반, 이중카운트 차단),
      (c) `br_eff_from_groups(n_active, n_groups)` 로 교차-소스 합의를 √BR_eff 보상.
    스케일 = `|Score|·√BR_eff` ∈ [0, ~√6≈2.45] (구식 strength-합 [0,2.4]과 동대역 → attribution tier·
    thesis confidence 등 기존 소비자 호환). 설계 §3.4 의 ·mean_shrunk_IC 는 **per-engine 측정 IC** 라
    forward 데이터 필요 → **slice E 로 연기**(현재 IC₀ 상수는 rank-invariant 라 곱하면 스케일만 축소 →
    attribution 절대tier degenerate, Codex S2 → 생략). slice E 에서 mean(shrunk_ic per engine) 로 가산.
    **증거품질 위생**: profile_verified=False(generic 0.5 strength=노이즈)는 집계 제외 — 단 verified 가
    0이면 fallback(전부)해 미프로파일 엔진 thesis 가 통째 0.0 으로 drop(consumer 가 ≤0 버림)되는 것 방지
    (feedback_learning_panel_hygiene). conviction→sizing 은 OFF 유지(관측-안전).
    """
    cs = (chosen_side or "").lower()
    agree: List[dict] = []
    for b in bases:
        if str(b.get("side", "")).lower() != cs:
            continue
        s = _safe_strength(b.get("strength"))   # malformed(문자열 등)·NaN → None(제외, 진입경로 crash 방지)
        if s is None:
            continue
        agree.append({"engine": b.get("engine"), "strength": s,
                      "profile_verified": bool(b.get("profile_verified"))})
    if not agree:
        return 0.0
    verified = [b for b in agree if b["profile_verified"]]
    used = verified if verified else agree   # verified 0 → fallback(전부, drop 방지)

    groups: Dict[str, List[float]] = {}
    for b in used:
        groups.setdefault(_group_of(b["engine"]), []).append(b["strength"])
    group_means = [statistics.fmean(s) for s in groups.values()]   # 그룹내 denoise
    score_abs = statistics.fmean(group_means)                      # |Score| ∈[0,1], 그룹수 무관
    br = br_eff_from_groups(len(used), len(groups))                # 상관 할인 후 독립 베팅 수
    return round(score_abs * math.sqrt(max(0.0, br)), 4)


def build_entry_decision(
    chosen_signal: Any,
    candidates: List[Any],
    snapshot: Any,
    *,
    regime: Optional[str] = None,
) -> EntryDecision:
    """선택된 신호 + 모든 발화 후보(근거) → EntryDecision (조건강도·conviction 포함)."""
    bases: List[dict] = []
    for c in candidates or []:
        eng = str(getattr(c, "engine_name", "") or "")
        ev = extract_condition_evidence(eng, snapshot, c)
        bases.append({
            "engine": eng,
            "tf": get_measurement_profile(eng).tf,   # 독립성 가중용 (같은 TF 중복 근거 할인)
            "side": str(getattr(c, "side", "") or "").lower(),
            "score": int(getattr(c, "analysis_score", 0) or 0),
            "conditions": ev,
            "strength": weighted_condition_strength(eng, ev),
            # IMP-318(#6): strength 가 real key_conditions(verified)로 산출됐는지. False 면 DEFAULT
            # generic 조건 → 오프라인 attribution 이 calc_error/wrong_match 판정에서 제외(잘못된
            # 조건으로 학습 방지). 측정/게이팅 디커플 후 = _PROFILES ∪ _MEASUREMENT_PROFILES
            # (has_measurement_profile). 추측 아닌 사실 라벨(additive).
            "profile_verified": has_measurement_profile(eng),
        })
    chosen_side = str(getattr(chosen_signal, "side", "") or "").lower()
    conviction = compute_conviction(bases, chosen_side)
    n_bases = sum(1 for b in bases if b["side"] == chosen_side)
    symbol = str(getattr(chosen_signal, "symbol", "") or "")
    # IMP-280 (3a): decision_id 우선 신호에 실린 값 재사용(bot.py 가 executor 로 전달) → 없으면 신규.
    decision_id = str(getattr(chosen_signal, "decision_id", "") or "") or uuid.uuid4().hex[:12]
    chosen_engine = str(getattr(chosen_signal, "engine_name", "") or "")
    # ts 를 한 번만 산출 — EntryDecision.ts 와 eligibility observe 의 session 버킷이 *동일* ts 를 쓰게
    # (Codex S2: 별도 iso_now_kst() 면 KST 경계서 기록 verdict ≠ cohort 재유도). decision_ts SSOT.
    decision_ts = iso_now_kst()
    # IMP-280 (3d): 엔진 native SL basis (persona override 이전 = 엔진 의도). 미상이면 "".
    try:
        from trade.levels.basis import resolve_sl_basis
        sl_basis = resolve_sl_basis(chosen_engine)
    except Exception:  # noqa: BLE001
        sl_basis = ""
    # Phase 1.5 S2 (2026-06-14): decision context 를 enqueue *전*에 1회 산출 → ① scenario rec 운반
    # (ThesisBuilder 그룹 A: regime_verdict/elig/btc 를 fire 까지 보존 = ADA 처방) ② EntryDecision 재사용.
    # _build_decision_context 는 순수(부수효과 0 — env 읽기 + ctx 반환만, line 958)라 순서 당김 = byte-identical.
    _ctx = _build_decision_context(
        snapshot, regime=regime, symbol=symbol,
        entry_price=float(getattr(chosen_signal, "entry_price", 0.0) or 0.0),
        stop_loss=float(getattr(chosen_signal, "stop_loss", 0.0) or 0.0),
        side=chosen_side,
        take_profit_1=float(getattr(chosen_signal, "take_profit_1", 0.0) or 0.0),
        engine=chosen_engine, ts=decision_ts,
        trade_style=str(getattr(chosen_signal, "trade_style", "") or ""),
    )
    # ④-D′ (2026-06-20, ENTRY_ORDER_REDESIGN.md §1-2) — 통합 진입증거를 analysis_score(진입 결정값)에 직접 녹임(A→A').
    # _ctx C-slice 신호(sq_score·scn_pa·of_state·zstr) + conviction 을 effective_breadth 로 결합 → 가산 tilt
    # delta=±5점·centered·shrink(breadth 가중, Codex S1). **record-only 폐기**: 중립증거=점수 불변(byte-identical),
    # 강=↑fire / 약=↓block → 실제 진입 결정을 바꿈. 좌표/born_pct 무관(점수만, |Δ|≤5 → 등급 다단점프 차단).
    # 학습 귀속=analysis_score_raw 분리 carry(scan-time 소비자는 raw candidate 읽음=오염 아님). 수치=문헌 prior
    # (0-A, 데이터 재보정 마지막). 롤백 kill=CRYPTO_ENTRY_EVIDENCE_TILT(=0 → raw 그대로=byte-identical). 적용범위=
    # REST scan→scenario queue/fire(WS scalp fast-path=후속 슬라이스). order-path+learning codex_required.
    _raw_score = int(getattr(chosen_signal, "analysis_score", 55) or 55)
    _entry_evidence = 0.0
    _aprime_score = _raw_score
    # D-4b(2026-06-23): profile-unverified 엔진(Tier1 등 generic conviction)은 evidence tilt 에서
    # conviction 제외 — generic DEFAULT 조건 기반 conviction 이 OBI/funding/liq 점수를 왜곡(Codex S1).
    # 시장상태 신호(sq/zstr/of/scn)는 보존(of_state 는 microstructure 에 오히려 유효).
    _pv = has_measurement_profile(chosen_engine)
    try:
        from trade.strategy.entry_evidence import compute_entry_evidence, apply_evidence_tilt
        _entry_evidence = compute_entry_evidence(_ctx, conviction, chosen_side, include_conviction=_pv)
        if os.getenv("CRYPTO_ENTRY_EVIDENCE_TILT", "1").strip().lower() not in (
            "0", "false", "no", "off", ""
        ):
            _aprime_score = apply_evidence_tilt(_raw_score, _ctx, conviction, chosen_side, include_conviction=_pv)
    except Exception:  # noqa: BLE001 — fail-soft, raw 폴백(byte-identical)
        _entry_evidence = 0.0
        _aprime_score = _raw_score
    # P2 (2026-06-21, ② 연결): √N_eff 합의(boost_v2 등)를 record-only carry — 라이브 count-ladder boost 의
    # A' 대체 forward 데이터 토대. observe(analysis_score 무영향·소비자 0). candidates 재사용(bot_scan 로그와
    # 동일 SSOT, byte-identical 행동). fail-soft(실패 시 빈 dict → 진입 무영향).
    _consensus_obs: dict = {}
    try:
        from trade.strategy.engine_consensus import compute_engine_consensus as _cons_v2
        _consensus_obs = _cons_v2(candidates or []).as_observe_dict()
    except Exception:  # noqa: BLE001 — observe carry 실패는 진입 무영향
        _consensus_obs = {}
    # W2-S5(레버 #2): ρ̂-shrinkage 합의 사이즈 배수 산출(scan-time — 동시발화 후보군이 여기서만 존재).
    # 같은 심볼·side 동의 엔진 수 K + 그들의 side_corr ρ̄ → 연속 배수 ∈[MIN,MAX](하드게이트 금지).
    # carry → scenario rec → fire signal → executor._compute_size_mult(CRYPTO_MIXING_ENABLED). fail-soft:
    # 실패/맵 부재 → 1.0(중립). ρ̂ 소스 = 기존 engine_corr_map.json side_corr(신규 수집 신설 0).
    #
    # ⭐ frozen-coordinate 도리 정합(lock): 이 배수는 **scan 시점에 1회 산출**되어 scenario rec 에 실려
    #   큐에 동결된다 — fire 시점에 재계산하지 않는다(zone 좌표·stop_floor 등 다른 scan-time 좌표와 동일
    #   동결 규율, project_flow_10component_restructure §frozen-coordinate). 큐 체류 중 후보군이 바뀌어도
    #   진입 배수는 발화 판정을 촉발한 그 순간의 breadth 를 반영 → look-변동 없는 결정적 사이징.
    # ⭐ F2 채널 역할 문서화: 동시발화 동의정보는 3채널에 유계 반영된다 — ① score boost(consensus_boost_v2,
    #   engine_consensus, record-only) = 신호 **선별/등급**, ② conviction tilt(analysis_score) = 진입 결정값,
    #   ③ consensus_factor(본 배수) = **사이징**(load-bearing). 역할이 분리돼 이중카운트가 아니다. 개수 기반
    #   count-ladder(구 라이브 boost) 를 본 √N_eff 배수로 **대체할지 여부는 페이퍼 성적 확정 후 판정**(현재는
    #   병존 — sizing 채널만 실측 breadth 로 전환, 선별/등급 채널은 기존 유지).
    _consensus_size_mult = 1.0
    try:
        from trade.strategy.mixing import consensus_size_mult as _consensus_mult, load_corr_lookup
        _cm_res = _consensus_mult(candidates or [chosen_signal], chosen_signal,
                                  corr_lookup=load_corr_lookup())
        _consensus_size_mult = float(_cm_res.size_mult)
        _consensus_obs.update(_cm_res.as_dict())   # 관측 carry(k_agree·ρ̄·N_eff — cohort 분석용)
    except Exception:  # noqa: BLE001 — 결합기 실패는 진입 무영향(중립 1.0)
        _consensus_size_mult = 1.0
    # 진입 유일 큐잉: own-level 시나리오(엔진 자기좌표). 2026-07-16 zone funnel 강제귀속 폐기.
    # is_scenario_entry_enabled() 항상 True. fail-soft.
    # [15단계맵 P1 봉합] enqueue=진입 메커니즘(로깅 플래그와 무관).
    try:
        from trade.strategy.scenario.pipeline import maybe_enqueue_scenario
        _carry = {
            "conviction": conviction,
            "entry_evidence": _entry_evidence,   # ④-D′ 진단/귀속 carry(부차 — 실채널은 analysis_score tilt)
            "n_bases": n_bases,
            "analysis_score": _aprime_score,           # ④-D′ A' tilt 적용된 진입 결정값
            "analysis_score_raw": _raw_score,          # ④-D′ 엔진 raw(학습 귀속 분리용 — 후속 라우팅)
            "regime_verdict": _ctx.get("regime_verdict", ""),
            "regime_block_reasons": _ctx.get("regime_block_reasons", []),
            "btc_thesis_aligned": _ctx.get("btc_thesis_aligned"),
            "elig_verdict": _ctx.get("elig_verdict", ""),
            "elig_engine_net_r": _ctx.get("elig_engine_net_r"),
            "elig_strength": _ctx.get("elig_strength", 0.0),
            **_consensus_obs,                          # P2: ② √N_eff 합의(consensus_boost_v2 등) record-only
            # W2-S5 레버 #2: load-bearing 배수(fire→executor) — obs 의 rounded 값 뒤에 unrounded 로 override.
            "consensus_size_mult": _consensus_size_mult,
        }
        # S2 (전략층, 2026-07-02): E/R-fire 소속 태깅 — STRATEGY_LAYER_DESIGN §1.5.
        # S3: regime_condition 합류 — 소속 전략의 국면조건 불충족(예: 역국면 dip 의 전략A)이면
        # 태생부터 R-fire 강등 태깅. fire-time fresh 재판정은 pipeline._fire 가 권위(§5.5-4).
        # 실패해도 enqueue 를 막지 않는다.
        try:
            from trade.strategy.strategies import regime_ctx_from_snapshot, resolve_signal_owner
            _carry["strategy_id"], _carry["fire_mode"] = resolve_signal_owner(
                str(chosen_engine or ""),
                regime_ctx_from_snapshot(snapshot, chosen_side),
            )
        except Exception as _st_exc:  # noqa: BLE001
            # fail-soft(enqueue 비차단)이되 무로그 침묵 금지(safety 검수 F5) — 전략층이 조용히
            # 비활성화되면 전 신호가 미태깅으로 흐른다. fire-time 재판정이 보정하나 가시화 필요.
            logger.warning("[strategy-layer] 소속 태깅 실패(미태깅 진행): %s", _st_exc)
        # B1: 조용한 or "scalp" 제거 — style 은 signal·strategy_id 로 maybe_enqueue 가 resolve.
        # 미상 시 enqueue block(style_unknown), 도면이 스캘프로 강등되지 않음.
        maybe_enqueue_scenario(
            snapshot, chosen_side, chosen_engine,
            decision_id=decision_id,
            trade_style=getattr(chosen_signal, "trade_style", None) or "",
            carry=_carry,
            signal=chosen_signal,   # ENTRY_ARCHITECTURE_REDESIGN 1c: own-level 경로용(flag OFF=funnel 무영향)
        )
    except Exception as _sc_exc:  # noqa: BLE001 — scenario observe 실패는 진입 결정 무영향(fail-soft)
        # R-3: 무음 삼킴 제거 — maybe_enqueue_scenario 는 진입의 유일 큐잉 경로라 조용히 실패하면
        # 진입이 멎어도 원인 불가시. fail-soft 거동은 불변, 관측(warning)만 추가.
        logger.warning("[scenario] maybe_enqueue_scenario failed (진입 결정 무영향): %r", _sc_exc)

    return EntryDecision(
        ts=decision_ts,
        symbol=symbol,
        side=chosen_side,
        chosen_engine=chosen_engine,
        regime=regime,
        conviction=conviction,
        n_bases=n_bases,
        bases=bases,
        entry_price=float(getattr(chosen_signal, "entry_price", 0.0) or 0.0),
        stop_loss=float(getattr(chosen_signal, "stop_loss", 0.0) or 0.0),
        take_profit_1=getattr(chosen_signal, "take_profit_1", None),
        grade=str(getattr(chosen_signal, "grade", "") or ""),
        trade_style=str(getattr(chosen_signal, "trade_style", "") or ""),
        decision_id=decision_id,
        sl_basis=sl_basis,
        context=_ctx,   # Phase 1.5 S2: enqueue 전 산출분 재사용(byte-identical)
    )


def log_entry_decision(decision: EntryDecision, *, path: Optional[Path] = None) -> None:
    """data/learning/entry_decisions.jsonl append (fail-soft — 거래 흐름 무영향).

    DATA_LAYER §E: context 키-단축 무손실 인코딩(전 피처 보존, ~40% 디스크 절감). 소비자는
    decode_record/iter_entry_decisions 로 복원(E-2 선배선). encode 실패 시 raw 폴백(fail-soft).
    """
    p = path or _LOG_PATH
    try:
        rec = decision.to_dict()
        try:
            from trade.learn.entry_decision_codec import encode_record
            rec = encode_record(rec)
        except Exception:  # noqa: BLE001 — 인코딩 실패는 raw 기록으로 폴백(데이터 손실 0)
            pass
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        logger.warning("[engine_profile] entry_decision log fail: %s", exc)


__all__ = [
    "EngineProfile", "EntryDecision", "CONDITION_EXTRACTORS",
    "entry_decision_log_enabled", "register_profile", "get_profile",
    "register_measurement_profile", "get_measurement_profile", "has_measurement_profile",
    "extract_condition_evidence", "weighted_condition_strength",
    "compute_conviction", "build_entry_decision", "log_entry_decision",
]
