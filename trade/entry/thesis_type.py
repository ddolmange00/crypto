"""engine/decide/thesis/thesis_type.py — ThesisType 3축 직교 모델 (P3.5, 2026-06-14).

TF_STYLE_SR_REDESIGN P3.5 + S_TIER_ARCHITECTURE. 매매를 **3축 직교**로 분해:
  ① side  (LONG/SHORT)         — 방향 (signal.side / PositionSide)
  ② style (SCALP/DAY/SWING)    — horizon (TradeStyle, P0~P3)
  ③ thesis_type (이 모듈)      — 셋업 논리("왜" 진입하는가)

thesis_type 은 S_TIER 의 Projection / Scenario-Tree / Thesis-Invalidation 이 연결되는 축이다
(예: BREAKOUT→polarity-flip 시나리오, LIQUIDITY_SWEEP→스윕-되돌림 목표가, RANGE_REVERSAL→
무효화=추세전환). ⚠️ LONG 은 style 이 아니다(side 축) — 3축을 섞지 않는다.

엔진→thesis_type 매핑은 각 engine evaluate() 의 **실제 트리거 로직**에서 도출(2026-06-14
4 병렬 Explore 감사, file:line 근거 — 0-A 추측 금지). 확신 med/경계 충돌만 주석 표기(P5
enforce 전 evaluate() 재확인 대상). 신규 엔진은 여기 등록 전까지 UNKNOWN(조용한 오분류 차단).

⚠️ **순수 분류 모듈(주문/사이징 무영향).** 현재 소비자 = `signal_quality.py`(C-2, observe HTF-veto
exemption + 기록 라벨) **하나뿐**. _route_scenario_type 은 frozenset 사용(thesis 미사용), THESIS_DEFAULT_STYLE
은 라이브 소비자 없음 → thesis 재분류는 observe-기록만 바꿈(라이브 주문 byte-identical). med-conflict 3엔진은
C-5(2026-06-20)서 해소(CVDDivergence=TREND_PULLBACK 확정·Day5m=BREAKOUT·MaxPainPin=RANGE_REVERSAL 교정).
"""
from __future__ import annotations

from enum import Enum
from typing import Optional


class ThesisType(str, Enum):
    BREAKOUT = "breakout"              # 레벨/레인지/구조 돌파 → 지속(measured move)
    SUPPORT_BOUNCE = "support_bounce"  # 지지/저항 밴드에서 반등·거부
    LIQUIDITY_SWEEP = "liquidity_sweep"  # 스톱헌트/유동성 스윕(거짓돌파) 후 반전
    TREND_PULLBACK = "trend_pullback"  # 추세 내 눌림/되돌림 → 지속
    RANGE_REVERSAL = "range_reversal"  # 극단(오실레이터/포지셔닝/센티먼트) fade → 평균회귀
    UNKNOWN = "unknown"                # 미등록/미상(추측 금지)


# 엔진 → ThesisType. 근거 = 각 evaluate() 실로직(4 Explore 감사 2026-06-14, file:line).
# 키 = 실제 signal.engine_name (grep canonical). med/충돌은 주석.
ENGINE_THESIS: dict = {
    # ── TREND_PULLBACK (추세 내 눌림 → 지속) ──
    "TrendPullback": ThesisType.TREND_PULLBACK,        # 1h 추세 + 15m EMA20 눌림 + reclaim
    "Breakdown": ThesisType.TREND_PULLBACK,            # 숏 미러(하락추세 데드캣 거부)
    "FibonacciPullback": ThesisType.TREND_PULLBACK,    # 0.618 골든포켓 retrace
    "Day15m": ThesisType.TREND_PULLBACK,               # 1h 추세 + 15m 눌림 트리거
    "MTFConfluenceSwing": ThesisType.TREND_PULLBACK,   # 4h+1h 정렬 + 1h 눌림
    "ElliottWave": ThesisType.TREND_PULLBACK,          # wave2 retrace → wave3
    "CVDDivergence": ThesisType.TREND_PULLBACK,        # C-5 해소: evaluate()는 1h EMA20>50 + DI 정렬
                                                       #  요구(cvd_divergence_signal.py:134-173) = trend-aligned
                                                       #  continuation(divergence=타이밍 trigger). regime_side_gate
                                                       #  의 "reversal" 주석은 독립 frozenset(thesis 미사용)=무관.
    # ── BREAKOUT (돌파 → 지속) ──
    "MomentumBurst": ThesisType.BREAKOUT,              # MACD 0선 + Stoch 교차 임펄스
    "DonchianVolumeBreakout": ThesisType.BREAKOUT,     # Donchian 채널 돌파+vol
    "SessionRangeBreakout": ThesisType.BREAKOUT,       # 세션 레인지 경계 돌파
    "Scalp1m": ThesisType.BREAKOUT,                    # EMA9/21 교차 모멘텀
    "Scalp1mAlma": ThesisType.BREAKOUT,                # ALMA 돌파
    "VolatilityContraction": ThesisType.BREAKOUT,      # BB 스퀴즈 릴리스
    "LiquidityGap": ThesisType.BREAKOUT,               # 오더북 갭 관통
    "FundingFlow": ThesisType.BREAKOUT,                # EMA20 돌파 + OI 확장
    "CrowdedSqueeze": ThesisType.BREAKOUT,             # prior high/low 돌파 + positioning
    "Day5m": ThesisType.BREAKOUT,                      # C-5 해소: Supertrend flip(trend-CHANGE impulse,
                                                       #  day_5m_signal.py:207-220 flip+vol burst) = 새 추세로의
                                                       #  방향 commitment = BREAKOUT 계열(눌림/fade 아님). enum 에
                                                       #  trend-change 멤버 없음 → BREAKOUT 가 최근접. ⚠️단 flip 이
                                                       #  새 HTF 정의 → HTF-veto 면제 유지(signal_quality 참조).
    "TrendInitiation": ThesisType.BREAKOUT,            # P3-2(lead 판정 2026-07-07): 확정 CHoCH/BOS flip
                                                       #  (KIND_CONFIRMED, trend_initiation_signal.py:71-73)
                                                       #  = 구조 돌파 → 그 방향 지속 진입 = BREAKOUT 정합.
    # chart_patterns — 공유 base.py 트리거 = neckline/trigger-line 돌파(Explore 감사 전건 high)
    "AscendingTriangle": ThesisType.BREAKOUT,
    "DescendingTriangle": ThesisType.BREAKOUT,
    "SymmetricalTriangle": ThesisType.BREAKOUT,
    "RangeBreakout": ThesisType.BREAKOUT,
    "BullFlag": ThesisType.BREAKOUT,
    "BearFlag": ThesisType.BREAKOUT,
    "RisingWedge": ThesisType.BREAKOUT,
    "FallingWedge": ThesisType.BREAKOUT,
    "CupAndHandle": ThesisType.BREAKOUT,
    "DoubleBottom": ThesisType.BREAKOUT,
    "DoubleTop": ThesisType.BREAKOUT,
    "HeadAndShoulders": ThesisType.BREAKOUT,
    "InverseHeadAndShoulders": ThesisType.BREAKOUT,
    # ── SUPPORT_BOUNCE (지지/저항 밴드 반등) ──
    "VWAPReclaim": ThesisType.SUPPORT_BOUNCE,          # VWAP 동적지지 reclaim
    "Scalp3m": ThesisType.SUPPORT_BOUNCE,              # BB 하단 터치+거부
    "NakedPOCRevisit": ThesisType.SUPPORT_BOUNCE,      # 미체결 POC 반등
    "FVGSignal": ThesisType.SUPPORT_BOUNCE,            # FVG mid 반등
    "SupportDipLong": ThesisType.SUPPORT_BOUNCE,       # 주요 지지(strength≥4) 반등
    "TrendlineBounce": ThesisType.SUPPORT_BOUNCE,      # S7: 빗각(동적 지지/저항선) 터치 후 reclaim 반등·
                                                       #  거부(trendline_bounce_signal.py evaluate) = 지지/저항
                                                       #  밴드 반등 계열(VWAPReclaim 동적지지 reclaim 정합). resistance
                                                       #  미러 short 도 동일 밴드 거부. ⚠️ 순수 분류(주문 무영향).
    # ── LIQUIDITY_SWEEP (스톱헌트/스윕 후 반전) ──
    "AlBrooks2ndEntry": ThesisType.LIQUIDITY_SWEEP,    # 직전 스톱아웃 후 재진입(유동성 grab)
    "WyckoffSpring": ThesisType.LIQUIDITY_SWEEP,       # swing_low 스프링(거짓 하락돌파)
    "WyckoffUTAD": ThesisType.LIQUIDITY_SWEEP,         # swing_high upthrust
    "HTFSwingFailure": ThesisType.LIQUIDITY_SWEEP,     # 4h swing penetrate→reclaim
    "LiquidationRecover": ThesisType.LIQUIDITY_SWEEP,  # 청산 cascade 스윕+회복
    "Tier1LiquidationReentry": ThesisType.LIQUIDITY_SWEEP,  # 청산 60s 후 역방향
    # ── RANGE_REVERSAL (극단 fade → 평균회귀) ──
    "KeltnerRSI": ThesisType.RANGE_REVERSAL,           # Keltner 극단 + RSI 50-cross
    "VWAPBandReversion": ThesisType.RANGE_REVERSAL,    # VWAP ±2σ 레인지(ADX<20) fade
    "FundingContrarian": ThesisType.RANGE_REVERSAL,    # 펀딩 극단 fade
    "CrowdFade": ThesisType.RANGE_REVERSAL,            # 군중-스마트 divergence fade
    "LongShortRatioExtreme": ThesisType.RANGE_REVERSAL,  # LSR 극단 fade
    "LongShortRatioFlatFunding": ThesisType.RANGE_REVERSAL,  # LSR 극단 + funding_flat
    "FearGreedExtreme": ThesisType.RANGE_REVERSAL,     # F&G 센티먼트 극단 fade
    "GEXReversal": ThesisType.RANGE_REVERSAL,          # 딜러 GEX 만기 반전 fade(옵션 감마 소진 되돌림)
    "MaxPainPin": ThesisType.RANGE_REVERSAL,           # C-5 해소(LIQUIDITY_SWEEP→여기): max-pain 자석 fade =
                                                       #  극단거리 평균회귀(max_pain_pin_signal.py:89-104 pin
                                                       #  pressure+reversal candle). 스윕 wick-penetrate-reclaim
                                                       #  기하 없음=LIQUIDITY_SWEEP 오분류. RANGE_REVERSAL 의
                                                       #  scalp prior 도 엔진 declared scalp(:179)과 일치.
    "BasisExtremeFade": ThesisType.RANGE_REVERSAL,     # perp-spot basis 극단 fade
    "SpotPerpCVD": ThesisType.RANGE_REVERSAL,          # spot/perp CVD divergence fade
    "Tier1FundingCliff": ThesisType.RANGE_REVERSAL,    # 정산 직전 펀딩 극단 fade
    "Tier1OBIExtreme": ThesisType.RANGE_REVERSAL,      # 오더북 imbalance 극단 fade
    "RangeBundle": ThesisType.RANGE_REVERSAL,          # W2-S6: fade family(8엔진) 복합 z-알파 번들 —
                                                       #  레인지 ARM 게이트(ADX<20∧Hurst<0.45) + 중앙(VWAP)
                                                       #  회귀 fade = 극단 평균회귀 계열. 구성원 7/8 이
                                                       #  RANGE_REVERSAL, Scalp3m 만 SUPPORT_BOUNCE(위 :84) —
                                                       #  번들 순효과는 중앙회귀 fade 라 RANGE_REVERSAL 분류.
}


# thesis_type → 기본(suggested) owner style. ⚠️ **PRIOR/힌트일 뿐** — 실제 style 은 신호의
# declared trade_style(P2 owner)가 결정(3축 직교, thesis 가 style 을 강제하지 않음). 이 맵은
# S_TIER Projection/scenario 가 thesis 별 기본 horizon 을 잡을 때의 prior. TBD-data(P5 cohort
# 검증·교정). UNKNOWN → None.
THESIS_DEFAULT_STYLE: dict = {
    ThesisType.TREND_PULLBACK: "swing",   # 추세 지속 = 멀티데이 잠재
    ThesisType.BREAKOUT: "day",           # 돌파 follow-through = intraday~day (HTF 면 swing)
    ThesisType.SUPPORT_BOUNCE: "day",     # 반등 = intraday~day (4H 지지 → swing)
    ThesisType.LIQUIDITY_SWEEP: "day",    # 스윕 되돌림 = 빠른 day
    ThesisType.RANGE_REVERSAL: "scalp",   # 극단 fade = 짧은 평균회귀
}


def resolve_thesis_type(engine_name: Optional[str]) -> ThesisType:
    """engine_name → ThesisType. 미상/미등록 → UNKNOWN(추측 금지, 0-A)."""
    if not engine_name:
        return ThesisType.UNKNOWN
    return ENGINE_THESIS.get(str(engine_name), ThesisType.UNKNOWN)


def thesis_default_style(thesis: ThesisType) -> Optional[str]:
    """ThesisType → suggested owner style(prior, 신호 declared style 이 우선). UNKNOWN → None."""
    return THESIS_DEFAULT_STYLE.get(thesis)


__all__ = ["ThesisType", "ENGINE_THESIS", "THESIS_DEFAULT_STYLE",
           "resolve_thesis_type", "thesis_default_style"]
