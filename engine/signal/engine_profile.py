"""engine/signal/engine_profile.py — 매매 두뇌 키스톤 (L1 유형 프로필 + L3 진입 근거 로깅).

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
import os
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from engine.analysis.indicators import adx
from engine.analysis.technical import rsi, trend_direction_from_candles
from engine.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.signal.engine_profile")

_LOG_PATH = Path("/Users/ljm/CRYPTO_PROJECT/data/entry_decisions.jsonl")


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
    # ⬇ 아래 3종(+위 MTFConfluenceSwing)은 게이팅 EXEMPT 유지하되 _MEASUREMENT_PROFILES 에
    #   real key_conditions 부여(엔진 setup_conditions emit) → strength 는 더 이상 generic DEFAULT 아님.
    # IMP-377 A5 CrowdFade (군중↔스마트머니 괴리 동적 z fade) — 측정프로필 有(게이팅 EXEMPT).
    "CrowdFade",
    # IMP-377 A1-ext MaxPainPin (Deribit max-pain 핀 fade, default ON) — 측정프로필 有(게이팅 EXEMPT).
    "MaxPainPin",
    # IMP-377 A2 SpotPerpCVD (spot-perp taker CVD 괴리 동적 z fade) — 측정프로필 有(게이팅 EXEMPT).
    "SpotPerpCVD",
})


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


def _build_decision_context(
    snapshot: Any, *, regime: Optional[str], symbol: str,
    entry_price: float = 0.0, stop_loss: float = 0.0, side: str = "",
    take_profit_1: float = 0.0, engine: str = "", ts: str = "",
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
    try:
        from engine.analysis.technical import trend_direction_from_candles, wilder_atr
        c1h = _g("candles_1h") or ()
        c4h = _g("candles_4h") or ()
        c15 = _g("candles_15m") or ()
        ctx["trend_1h"] = trend_direction_from_candles(c1h) if len(c1h) >= 51 else None
        ctx["trend_4h"] = trend_direction_from_candles(c4h) if len(c4h) >= 51 else None
        mark = float(_g("mark_price") or 0.0)
        if len(c15) >= 15 and mark > 0:
            atr = wilder_atr(c15, 14)
            ctx["atr_pct_15m"] = round(atr / mark * 100.0, 4) if atr else None
            vols = [float(getattr(c, "volume", 0.0) or 0.0) for c in c15]
            if len(vols) >= 21:
                avg = sum(vols[-21:-1]) / 20.0
                ctx["rvol_15m"] = round(vols[-1] / avg, 3) if avg > 0 else None
    except Exception:  # noqa: BLE001 — 맥락 산출 실패는 진입 결정 무관
        pass

    # B2 ConfluenceZoneMap observe (2026-06-11, §16): 진입 시점 가격이 confluence band(다중 source-family
    # 겹침 구간)의 어디인가 기록. 핵심 측정: 숏이 발화했는데 *바로 아래 강한 지지 band* 가 있나(=ETH 패턴
    # "전저점=4h 지지면 반등→숏 죽음"). nearest support/resistance 거리(ATR)·density(family 다양성)·family.
    # 행동 무변경 record-only. break/hold(B5)·expected_net_R(B3)가 이 맥락을 소비. rollback=ENABLED=0.
    if os.getenv("CRYPTO_ZONE_MAP_OBSERVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ):
        try:
            from engine.analysis.confluence_zone_map import build_zone_map
            _zm = build_zone_map(snapshot)
            if _zm is not None:
                _sup, _res = _zm.nearest_support, _zm.nearest_resistance
                ctx["zone_support_dist_atr"] = _zm.dist_to_support_atr()
                ctx["zone_resist_dist_atr"] = _zm.dist_to_resistance_atr()
                ctx["zone_support_density"] = _sup.density if _sup else None
                ctx["zone_resist_density"] = _res.density if _res else None
                ctx["zone_support_families"] = list(_sup.families) if _sup else None
                ctx["zone_resist_families"] = list(_res.families) if _res else None
                ctx["zone_n"] = len(_zm.zones)
                # B3 expected_net_R 기하 (§16, #1 레버): 진입 entry/SL + zone map → room(다음 반대
                # zone 까지)·fee·driftless null. ⚠️driftless exp≡−fee(zero-edge) — 진짜 엣지는 cohort
                # empirical p_hit(MFE≥room 도달률)이 측정. uncalibrated p_hit 게이트 금지(observe).
                if entry_price and stop_loss and side:
                    from engine.analysis.entry_quality import compute_expected_net_r
                    _eqr = compute_expected_net_r(entry_price, stop_loss, side, _zm)
                    if _eqr is not None:
                        ctx["eqr_room_fav_r"] = _eqr["room_fav_r"]
                        ctx["eqr_fee_r"] = _eqr["fee_r"]
                        ctx["eqr_p_hit_driftless"] = _eqr["p_hit_driftless"]
                        ctx["eqr_room_sufficient"] = _eqr["room_sufficient"]
                # 청산 깊이 observe (§16-3 관리층, 2026-06-12): 엔진 TP1(고정 RR geometry) vs 구조
                # room(다음 반대 zone). tp_vs_structure=beyond(구조 너머=MR 도달난망→시간컷 위험)/at
                # (맞춤)/short(못 미침). "MR=TP@저항" 처방을 cohort 로 검증. 행동 무변경.
                # rollback=CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED=0. enforce(MR TP→구조)는 cohort+codex+백테 후.
                if (entry_price and stop_loss and side and take_profit_1 and os.getenv(
                    "CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED", "1"
                ).strip().lower() not in ("0", "false", "no", "off", "")):
                    from engine.analysis.exit_depth import compute_tp_structure_fit
                    _edf = compute_tp_structure_fit(entry_price, stop_loss, take_profit_1, side, _zm)
                    if _edf is not None:
                        ctx["tp1_r"] = _edf["tp1_r"]
                        ctx["tp_room_ratio"] = _edf["tp_room_ratio"]
                        ctx["tp_vs_structure"] = _edf["tp_vs_structure"]
        except Exception:  # noqa: BLE001 — observe, 실패해도 진입 결정 무관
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
            from engine.analysis.approach_character import classify_approach_character
            _ac = classify_approach_character(snapshot, side)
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
            from engine.execution.support_resistance_gate import detect_capitulation_breakdown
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
    # enforce(verdict→진입차단)는 별도작업: cohort n≥30(analyze_regime_ev.py)+/codex-quant 후. **기본 OFF**
    # (byte-identical) — analyzer 는 raw 필드에서 재유도하므로 이 키 없이도 측정. 임계는 §Part 2 실측치(직관 아님).
    if _regime_engine_observe_enabled():
        try:
            from engine.analysis.regime_classifier import classify_regime
            _rv = classify_regime(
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
    # 어떤 소비자도 이 키를 읽지 않음, regime_verdict 와 동일). **기본 OFF**(byte-identical) — 맵 부재
    # 시에도 None(미기록). enforce(verdict→억제/축소)는 forward cohort n≥30(analyze_eligibility_cohort.py)
    # + /codex-quant 후 별도. risk-monotonic(suppress 강도=−EV 깊이 비례) — blanket 아님.
    if engine and _eligibility_observe_enabled():
        try:
            from engine.analysis.engine_eligibility import (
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
        from engine.signal.tier_classifier import classify_symbol_tier
        ctx["tier"] = classify_symbol_tier(symbol)
    except Exception:  # noqa: BLE001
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
    return ctx


_INDEP_DECAY = 0.5  # 같은 TF 중복 근거 할인율 (독립 근거가 더 가치)


def compute_conviction(bases: List[dict], chosen_side: str) -> float:
    """chosen side 에 동의한 근거들의 *독립성 가중* 강도 합 = 확신도.

    개수만이 아니라 (a) 강도 가중 (b) **독립성 가중**: 같은 TF 의 중복 근거는 할인
    (decay^rank), 서로 다른 TF(독립) 근거는 가산. 독립적·강한 근거가 많을수록 확신↑.
    tf 미상 basis 는 독립 취급(할인 없음).
    """
    cs = (chosen_side or "").lower()
    agree = [b for b in bases if str(b.get("side", "")).lower() == cs]
    groups: Dict[str, List[float]] = {}
    for i, b in enumerate(agree):
        tf = b.get("tf") or f"_indep_{i}"   # tf 없으면 각자 독립 그룹
        groups.setdefault(str(tf), []).append(float(b.get("strength", 0.0) or 0.0))
    total = 0.0
    for strengths in groups.values():
        for rank, s in enumerate(sorted(strengths, reverse=True)):
            total += s * (_INDEP_DECAY ** rank)
    return round(total, 4)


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
        from engine.signal.sl_basis_registry import resolve_sl_basis
        sl_basis = resolve_sl_basis(chosen_engine)
    except Exception:  # noqa: BLE001
        sl_basis = ""
    # P1 scan-pass(ZONE_SCENARIO_OVERHAUL): scenario_entry 켜졌으면 zone 시나리오 좌표 산출+enqueue
    # (observe — 실 execute 와 *병행* 측정, 주문 0). default OFF → no-op(byte-identical). fail-soft.
    try:
        from engine.analysis.zone_scenario import maybe_enqueue_scenario
        maybe_enqueue_scenario(
            snapshot, chosen_side, chosen_engine,
            decision_id=decision_id,
            trade_style=str(getattr(chosen_signal, "trade_style", "") or "scalp"),
        )
    except Exception:  # noqa: BLE001 — scenario observe 실패는 진입 결정 무영향
        pass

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
        context=_build_decision_context(
            snapshot, regime=regime, symbol=symbol,
            entry_price=float(getattr(chosen_signal, "entry_price", 0.0) or 0.0),
            stop_loss=float(getattr(chosen_signal, "stop_loss", 0.0) or 0.0),
            side=chosen_side,
            take_profit_1=float(getattr(chosen_signal, "take_profit_1", 0.0) or 0.0),
            engine=chosen_engine, ts=decision_ts,
        ),
    )


def log_entry_decision(decision: EntryDecision, *, path: Optional[Path] = None) -> None:
    """data/entry_decisions.jsonl append (fail-soft — 거래 흐름 무영향)."""
    p = path or _LOG_PATH
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(decision.to_dict(), ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        logger.warning("[engine_profile] entry_decision log fail: %s", exc)


__all__ = [
    "EngineProfile", "EntryDecision", "CONDITION_EXTRACTORS",
    "entry_decision_log_enabled", "register_profile", "get_profile",
    "register_measurement_profile", "get_measurement_profile", "has_measurement_profile",
    "extract_condition_evidence", "weighted_condition_strength",
    "compute_conviction", "build_entry_decision", "log_entry_decision",
]
