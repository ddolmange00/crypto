"""crypto_engine_taxonomy.py — 엔진 분류(taxonomy) 상수·헬퍼 (IMP-351 아키텍처 정리 Phase 2).

crypto_dashboard_state.py(2997줄)가 비대해져 분할하는 과정. 엔진 라벨/설명/클래스/스코프
매핑 상수와 순수 분류 헬퍼를 단일 모듈로 분리한다.

⚠️ behavior-preserving: 코드 이동(MOVE)만, 로직 변경 0. crypto_dashboard_state 는 본 모듈에서
re-export 하여 기존 `crypto_dashboard_state._CRYPTO_ENGINE_LABELS` / `._crypto_engine_label(...)`
참조와 테스트 직접 호출이 모두 동일 객체·동작을 유지한다(monkeypatch 표면 없음 = 순수 데이터/함수).
본 모듈은 crypto_dashboard_state 를 import 하지 않는다(no cycle).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class EntryPluginSpec:
    flag: str
    class_name: str
    module_path: str
    enabled_func: Optional[str] = "is_enabled"
    fail_soft: bool = False
    default_enabled: bool = True   # C-5: folklore 패턴은 default-OFF(env 1 로 가역 재활성, weapon-toggle)


# ─── V2 engine-label 메타 (pnl_server 와 동일) ──────────────────────────────

_CRYPTO_ENGINE_LABELS = {
    "TrendPullbackSignalEngine": "TrendPullback",
    "BreakdownSignalEngine": "Breakdown",
    "VolatilityContractionSignalEngine": "Volatility",
    "LiquidationRecoverSignalEngine": "LiquidationRecover",
    "FundingFlowSignalEngine": "FundingFlow",
    "FibonacciPullbackSignalEngine": "FibonacciPullback",
    "MomentumBurstSignalEngine": "MomentumBurst",
    "ElliottWaveSignalEngine": "ElliottWave",
    "VWAPReclaimSignalEngine": "VWAPReclaim",
    "CVDDivergenceSignalEngine": "CVDDivergence",
    "FundingContrarianSignalEngine": "FundingContrarian",
    "WyckoffSpringEngine": "WyckoffSpring",
    "WyckoffUTADEngine": "WyckoffUTAD",
    "FVGSignalEngine": "FVG",
    "Scalp1mSignalEngine": "Scalp1m",
    "Scalp3mSignalEngine": "Scalp3m",
    "Day5mSignalEngine": "Day5m",
    "Day15mSignalEngine": "Day15m",
    "TrendInitiationSignalEngine": "TrendInitiation",
    "AlBrooksSecondEntryEngine": "AlBrooks2ndEntry",
    "KeltnerRSISignalEngine": "KeltnerRSI",
    "Scalp1mAlmaSignalEngine": "Scalp1mALMA",
    "LiquidityGapSignalEngine": "LiquidityGap",
    "CrowdedSqueezeSignalEngine": "CrowdedSqueeze",
    "DonchianVolumeBreakoutSignalEngine": "DonchianVolumeBreakout",
    "SessionRangeBreakoutSignalEngine": "SessionRangeBreakout",
    "LongShortRatioExtremeEngine": "LongShortRatioExtreme",
    "LongShortRatioFlatFundingEngine": "LongShortRatioFlatFunding",
    "HTFSwingFailureEngine": "HTFSwingFailure",
    "FearGreedExtremeEngine": "FearGreedExtreme",
    "SupportDipLongEngine": "SupportDipLong",
    "VWAPBandReversionEngine": "VWAPBandReversion",
    "NakedPOCRevisitEngine": "NakedPOCRevisit",
    "BasisExtremeFadeEngine": "BasisExtremeFade",
    "CrowdFadeEngine": "CrowdFade",
    "MaxPainPinEngine": "MaxPainPin",
    "SpotPerpCVDEngine": "SpotPerpCVD",
    "MTFConfluenceSwingSignal": "MTFConfluenceSwing",
    "DoubleBottomEngine": "DoubleBottom",
    "DoubleTopEngine": "DoubleTop",
    "HeadAndShouldersEngine": "HeadAndShoulders",
    "InverseHeadAndShouldersEngine": "InverseHeadAndShoulders",
    "AscendingTriangleEngine": "AscendingTriangle",
    "DescendingTriangleEngine": "DescendingTriangle",
    "SymmetricalTriangleEngine": "SymmetricalTriangle",
    "RangeBreakoutEngine": "RangeBreakout",
    "BullFlagEngine": "BullFlag",
    "BearFlagEngine": "BearFlag",
    "RisingWedgeEngine": "RisingWedge",
    "FallingWedgeEngine": "FallingWedge",
    "CupAndHandleEngine": "CupAndHandle",
    "TrendlineBounceSignalEngine": "TrendlineBounce",
}
_CRYPTO_ENGINE_DESCRIPTIONS = {
    "TrendPullback": "추세 눌림 진입",
    "Breakdown": "하락 이탈 숏",
    "Volatility": "BB 스퀴즈 돌파",
    "LiquidationRecover": "청산 후 회복 반등",
    "FundingFlow": "중립 펀딩 + OI 확장",
    "FibonacciPullback": "0.5~0.618 되돌림",
    "MomentumBurst": "MACD/Stoch/거래량 모멘텀",
    "ElliottWave": "1-2파 이후 3파 추세",
    "VWAPReclaim": "VWAP 회복/거부",
    "CVDDivergence": "CVD-가격 다이버전스",
    "FundingContrarian": "극단 펀딩 역추세",
    "WyckoffSpring": "스프링 반등",
    "WyckoffUTAD": "상단 거짓 돌파 숏",
    "FVG": "FVG 중간값 재방문",
    "Scalp1m": "1분 EMA/Stoch 단타",
    "Scalp3m": "3분 BB/RSI 평균회귀",
    "Day5m": "5분 추세 전환",
    "Day15m": "15분 HTF 정렬",
    "TrendInitiation": "추세 초입 확정전환 진입",
    "AlBrooks2ndEntry": "손절 후 2차 진입",
    "KeltnerRSI": "Keltner + RSI 평균회귀",
    "Scalp1mALMA": "ALMA/Stoch 1분 단타",
    "LiquidityGap": "유동성 갭 회귀/돌파",
    "CrowdedSqueeze": "군중 쏠림 + 스퀴즈",
    "DonchianVolumeBreakout": "Donchian 돌파 + 거래량",
    "SessionRangeBreakout": "세션 범위 돌파",
    "LongShortRatioExtreme": "롱숏 비율 극단",
    "LongShortRatioFlatFunding": "롱숏 극단 + funding flat 포켓",
    "HTFSwingFailure": "상위TF 스윙 실패 반전",
    "FearGreedExtreme": "공포탐욕 극단 역추세",
    "SupportDipLong": "주요 지지선 역추세 dip-buy 롱",
    "VWAPBandReversion": "VWAP ±2σ range 평균회귀 fade",
    "NakedPOCRevisit": "미터치 POC 자석 회귀",
    "BasisExtremeFade": "perp-spot 베이시스 극단 군집 fade",
    "CrowdFade": "군중·스마트머니 괴리 fade",
    "MaxPainPin": "옵션 max-pain 핀 fade",
    "SpotPerpCVD": "현물-선물 CVD 괴리 fade",
    "MTFConfluenceSwing": "4H/1H 정렬 + RS 스윙",
    "DoubleBottom": "차트패턴 double bottom",
    "DoubleTop": "차트패턴 double top",
    "HeadAndShoulders": "차트패턴 head and shoulders",
    "InverseHeadAndShoulders": "차트패턴 inverse head and shoulders",
    "AscendingTriangle": "차트패턴 ascending triangle",
    "DescendingTriangle": "차트패턴 descending triangle",
    "SymmetricalTriangle": "차트패턴 symmetrical triangle",
    "RangeBreakout": "차트패턴 range breakout",
    "BullFlag": "차트패턴 bull flag",
    "BearFlag": "차트패턴 bear flag",
    "RisingWedge": "차트패턴 rising wedge",
    "FallingWedge": "차트패턴 falling wedge",
    "CupAndHandle": "차트패턴 cup and handle",
    "TrendlineBounce": "빗각(사선) 추세선 터치 반등",
    "ADOPTED": "거래소 기존 포지션 입양 기록",
}
_CRYPTO_RUNTIME_ENGINE_CLASSES = (
    "LiquidationRecoverSignalEngine",
    "TrendPullbackSignalEngine",
    "BreakdownSignalEngine",
    "FibonacciPullbackSignalEngine",
    "MomentumBurstSignalEngine",
    "ElliottWaveSignalEngine",
    "VWAPReclaimSignalEngine",
    "CVDDivergenceSignalEngine",
    "FundingContrarianSignalEngine",
    "VolatilityContractionSignalEngine",
    "FundingFlowSignalEngine",
    "WyckoffSpringEngine",
    "WyckoffUTADEngine",
    "FVGSignalEngine",
    "Scalp1mSignalEngine",
    "Scalp3mSignalEngine",
    "Day5mSignalEngine",
    "Day15mSignalEngine",
    # P3-2 무결성 봉합(2026-07-07): S2-(b) 추세초입 엔진(default ON, trend_initiation_signal.is_enabled)
    # 로스터 등재. 표시/roster-only — 라이브 발주/사이징/catchall 귀속 무변경(소비처 = dashboard 2 + engine_roster).
    "TrendInitiationSignalEngine",
    "AlBrooksSecondEntryEngine",
)
_CRYPTO_ENTRY_PLUGIN_SPECS = (
    EntryPluginSpec("CRYPTO_KELTNER_RSI_ENABLED", "KeltnerRSISignalEngine", "engine.decide.signal.keltner_rsi_signal"),
    EntryPluginSpec("CRYPTO_ALMA_STOCH_ENABLED", "Scalp1mAlmaSignalEngine", "engine.decide.signal.multi_tf.scalp_1m_alma_signal"),
    EntryPluginSpec("CRYPTO_LIQUIDITY_GAP_ENABLED", "LiquidityGapSignalEngine", "engine.decide.signal.liquidity_gap_signal"),
    EntryPluginSpec("CRYPTO_CROWDED_SQUEEZE_ENABLED", "CrowdedSqueezeSignalEngine", "engine.decide.signal.crowded_squeeze_signal"),
    EntryPluginSpec("CRYPTO_DONCHIAN_VOLUME_ENABLED", "DonchianVolumeBreakoutSignalEngine", "engine.decide.signal.donchian_volume_breakout_signal"),
    EntryPluginSpec("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "SessionRangeBreakoutSignalEngine", "engine.decide.signal.session_range_breakout_signal"),
    EntryPluginSpec("CRYPTO_HTF_SWING_FAILURE_ENABLED", "HTFSwingFailureEngine", "engine.decide.signal.htf_swing_failure_signal", None),
    EntryPluginSpec("CRYPTO_LONG_SHORT_RATIO_ENABLED", "LongShortRatioExtremeEngine", "engine.decide.signal.long_short_ratio_signal", None),
    EntryPluginSpec("CRYPTO_LSR_FLAT_FUNDING_ENABLED", "LongShortRatioFlatFundingEngine", "engine.decide.signal.long_short_ratio_signal", None),
    # 2026-07-07 부검(대표님 승인 OFF): 통계확신 -EV(n51 meanR -0.267, CI[-0.45,-0.09] 0제외) —
    # 사인=HARD_SL 22건 -18.54R(극단공포 knife-catching 100% LONG) + swing논지×1.5ATR×scalp강등 구조모순.
    # default-OFF(weapon-toggle, env=1 가역). 부활은 capitulation 확증 재설계로만(reversal 엔진 흡수 권장).
    EntryPluginSpec("CRYPTO_FEAR_GREED_ENABLED", "FearGreedExtremeEngine", "engine.decide.signal.fear_greed_signal", None, False, False),
    EntryPluginSpec("CRYPTO_SUPPORT_DIP_LONG_ENABLED", "SupportDipLongEngine", "engine.decide.signal.support_dip_long_signal"),
    EntryPluginSpec("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "VWAPBandReversionEngine", "engine.decide.signal.vwap_band_reversion_signal"),
    EntryPluginSpec("CRYPTO_NAKED_POC_ENABLED", "NakedPOCRevisitEngine", "engine.decide.signal.naked_poc_revisit_signal"),
    EntryPluginSpec("CRYPTO_BASIS_EXTREME_FADE_ENABLED", "BasisExtremeFadeEngine", "engine.decide.signal.basis_extreme_fade_signal"),
    EntryPluginSpec("CRYPTO_CROWD_FADE_ENABLED", "CrowdFadeEngine", "engine.decide.signal.crowd_fade_signal"),
    EntryPluginSpec("CRYPTO_MAX_PAIN_PIN_ENABLED", "MaxPainPinEngine", "engine.decide.signal.max_pain_pin_signal"),
    EntryPluginSpec("CRYPTO_SPOT_PERP_CVD_ENABLED", "SpotPerpCVDEngine", "engine.decide.signal.spot_perp_cvd_signal"),
    EntryPluginSpec("CRYPTO_MTF_SWING_ENABLED", "MTFConfluenceSwingSignal", "engine.decide.signal.multi_tf.mtf_confluence_swing", None),
    EntryPluginSpec("CRYPTO_CHART_DOUBLE_BOTTOM_ENABLED", "DoubleBottomEngine", "engine.decide.signal.chart_patterns.double_pattern", None, True),
    EntryPluginSpec("CRYPTO_CHART_DOUBLE_TOP_ENABLED", "DoubleTopEngine", "engine.decide.signal.chart_patterns.double_pattern", None, True),
    EntryPluginSpec("CRYPTO_CHART_HNS_ENABLED", "HeadAndShouldersEngine", "engine.decide.signal.chart_patterns.head_shoulders", None, True),
    EntryPluginSpec("CRYPTO_CHART_INV_HNS_ENABLED", "InverseHeadAndShouldersEngine", "engine.decide.signal.chart_patterns.head_shoulders", None, True),
    EntryPluginSpec("CRYPTO_CHART_ASC_TRIANGLE_ENABLED", "AscendingTriangleEngine", "engine.decide.signal.chart_patterns.triangle", None, True),
    EntryPluginSpec("CRYPTO_CHART_DESC_TRIANGLE_ENABLED", "DescendingTriangleEngine", "engine.decide.signal.chart_patterns.triangle", None, True),
    # C-5 (2026-06-20): folklore(순수 geometry, 방향 edge 없음 — Lo 2000) = default-OFF 차단(weapon-toggle,
    # env=1 로 가역 재활성). pattern_reliability.FOLKLORE_ENGINES 와 정합.
    EntryPluginSpec("CRYPTO_CHART_SYM_TRIANGLE_ENABLED", "SymmetricalTriangleEngine", "engine.decide.signal.chart_patterns.triangle", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_RANGE_BREAKOUT_ENABLED", "RangeBreakoutEngine", "engine.decide.signal.chart_patterns.breakout_patterns", None, True),
    EntryPluginSpec("CRYPTO_CHART_BULL_FLAG_ENABLED", "BullFlagEngine", "engine.decide.signal.chart_patterns.breakout_patterns", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_BEAR_FLAG_ENABLED", "BearFlagEngine", "engine.decide.signal.chart_patterns.breakout_patterns", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_RISING_WEDGE_ENABLED", "RisingWedgeEngine", "engine.decide.signal.chart_patterns.wedge_cup", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_FALLING_WEDGE_ENABLED", "FallingWedgeEngine", "engine.decide.signal.chart_patterns.wedge_cup", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_CUP_HANDLE_ENABLED", "CupAndHandleEngine", "engine.decide.signal.chart_patterns.wedge_cup", None, True),
    # S7 trade-rebuild(2026-07-11, D10-ⓐ): 빗각 터치 반등 전략 엔진. default ON(페이퍼 섀도우 즉시
    # 배선, 결과 나쁘면 env=0 가역 OFF). enabled_func=None → 로더가 default_enabled=True 로 게이트.
    # ⚠️ 반드시 리스트 *끝*에 append — 앞 인덱스 삽입 시 test_b1_b2_b3 순서 핀 파손.
    EntryPluginSpec("CRYPTO_TRENDLINE_BOUNCE_ENABLED", "TrendlineBounceSignalEngine", "engine.decide.signal.trendline_bounce_signal", None),
)
_CRYPTO_ENTRY_PLUGIN_FLAGS = tuple(
    (spec.flag, spec.class_name)
    for spec in _CRYPTO_ENTRY_PLUGIN_SPECS
)
_CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS = {
    class_name: flag
    for flag, class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS
}
_CRYPTO_CANDIDATE_ENGINE_CLASSES = {
    "CrowdedSqueezeSignalEngine",
    "DonchianVolumeBreakoutSignalEngine",
    "SessionRangeBreakoutSignalEngine",
}
_CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES = (
    "LongShortRatioExtremeEngine",
    "HTFSwingFailureEngine",
    "FearGreedExtremeEngine",
)
_CRYPTO_IMPLEMENTED_ENGINE_CLASSES = tuple(dict.fromkeys(
    _CRYPTO_RUNTIME_ENGINE_CLASSES
    + tuple(class_name for _, class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS)
    + _CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES
))
_CRYPTO_ENGINE_CLASS_BY_LABEL = {
    label: class_name
    for class_name, label in _CRYPTO_ENGINE_LABELS.items()
}
_CRYPTO_SCOPE_LABELS = {
    "runtime_core": "운영 후보",
    "entry_plugin": "진입 플러그인",
    "candidate_lab": "후보/랩",
    "backtest_only": "백테스트",
    "historical": "기록",
}


def _crypto_engine_label(name: Optional[str]) -> str:
    raw = str(name or "").strip()
    if not raw:
        return "unknown"
    if raw in _CRYPTO_ENGINE_LABELS:
        return _CRYPTO_ENGINE_LABELS[raw]
    return raw.replace("SignalEngine", "").replace("Engine", "") or raw


def _crypto_engine_class_name(name: Optional[str]) -> str:
    raw = str(name or "").strip()
    if not raw:
        return ""
    if raw in _CRYPTO_ENGINE_LABELS:
        return raw
    return _CRYPTO_ENGINE_CLASS_BY_LABEL.get(raw, raw)


def _crypto_engine_scope(class_name: str) -> str:
    if class_name in _CRYPTO_CANDIDATE_ENGINE_CLASSES:
        return "candidate_lab"
    if class_name in _CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS:
        return "entry_plugin"
    if class_name in _CRYPTO_RUNTIME_ENGINE_CLASSES:
        return "runtime_core"
    if class_name in _CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES:
        return "backtest_only"
    return "historical"
