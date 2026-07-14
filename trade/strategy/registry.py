"""trade/strategy/registry.py — 엔진 taxonomy + plug-in registry + 라이브 roster 통합 SSOT.

W2-S2 이주(2026-07-11): 아래 3모듈을 한 파일의 3섹션으로 **물리 병합**(함수·상수 byte-identical,
시그니처 무변경). 로직 변경 0 — import 경로만 `trade.strategy.registry` 로 수렴.
  - 섹션 1 = 구 engine/infra/ops/crypto_engine_taxonomy.py (엔진 분류 상수·헬퍼)
  - 섹션 2 = 구 engine/decide/signal/engine_registry.py (plug-in registry: active_subset/partition_shadow/
             resolve_logical_name/safe_evaluate + EngineRegistry)
  - 섹션 3 = 구 engine/decide/signal/engine_roster.py (두 풀 union 라이브 엔진 NAME roster)

W2-S4 이주(2026-07-11): 엔진 클래스 파일(구 engine/decide/signal/*.py) + 엔진 전용 공용 모듈
(``base``·``engine_lifecycle``·``setup_primitives``·``multi_tf/_common``·``chart_patterns/base``)
을 `trade/strategy/engines/` 로 물리 이주 — 상향 의존(strategy → engine) 해소, 본 모듈은
이제 동일 패키지 하위(`trade.strategy.engines`)만 소비한다(로직 변경 0). 조립층 모듈
(`engine_profile`·`entry_evidence`·`thesis_builder`·`grade`·`threshold_resolver` 등)은
`engine/decide/signal/` 에 그대로 남는다(executor/risk/gate_policy 공유 소비 — 이주 대상 아님).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from trade.strategy.engines import engine_lifecycle as _lc
from trade.strategy.engines.base import engine_logical_name


# ═══════════════════════════════════════════════════════════════════════════
# 섹션 1 — 엔진 분류(taxonomy) 상수·헬퍼 (구 crypto_engine_taxonomy.py, IMP-351 Phase 2)
# ═══════════════════════════════════════════════════════════════════════════
# crypto_dashboard_state 는 본 섹션에서 re-export 하여 기존 `_CRYPTO_ENGINE_LABELS` /
# `_crypto_engine_label(...)` 참조와 테스트 직접 호출이 모두 동일 객체·동작을 유지한다
# (monkeypatch 표면 없음 = 순수 데이터/함수).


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
    "GEXReversalEngine": "GEXReversal",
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
    "RangeBundleSignalEngine": "RangeBundle",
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
    "GEXReversal": "옵션 딜러감마(GEX) 만기 반전 fade",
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
    "RangeBundle": "레인지 fade family 복합 z-알파 번들(ARM/KILL + 펀딩 틸트)",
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
    EntryPluginSpec("CRYPTO_KELTNER_RSI_ENABLED", "KeltnerRSISignalEngine", "trade.strategy.engines.keltner_rsi_signal"),
    EntryPluginSpec("CRYPTO_ALMA_STOCH_ENABLED", "Scalp1mAlmaSignalEngine", "trade.strategy.engines.multi_tf.scalp_1m_alma_signal", default_enabled=False),  # 폐기 2026-07-13(게이트 −1.12R)
    EntryPluginSpec("CRYPTO_LIQUIDITY_GAP_ENABLED", "LiquidityGapSignalEngine", "trade.strategy.engines.liquidity_gap_signal"),
    EntryPluginSpec("CRYPTO_CROWDED_SQUEEZE_ENABLED", "CrowdedSqueezeSignalEngine", "trade.strategy.engines.crowded_squeeze_signal"),
    EntryPluginSpec("CRYPTO_DONCHIAN_VOLUME_ENABLED", "DonchianVolumeBreakoutSignalEngine", "trade.strategy.engines.donchian_volume_breakout_signal"),
    EntryPluginSpec("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "SessionRangeBreakoutSignalEngine", "trade.strategy.engines.session_range_breakout_signal"),
    EntryPluginSpec("CRYPTO_HTF_SWING_FAILURE_ENABLED", "HTFSwingFailureEngine", "trade.strategy.engines.htf_swing_failure_signal", None),
    EntryPluginSpec("CRYPTO_LONG_SHORT_RATIO_ENABLED", "LongShortRatioExtremeEngine", "trade.strategy.engines.long_short_ratio_signal", None),
    EntryPluginSpec("CRYPTO_LSR_FLAT_FUNDING_ENABLED", "LongShortRatioFlatFundingEngine", "trade.strategy.engines.long_short_ratio_signal", None),
    # 2026-07-07 부검(대표님 승인 OFF): 통계확신 -EV(n51 meanR -0.267, CI[-0.45,-0.09] 0제외) —
    # 사인=HARD_SL 22건 -18.54R(극단공포 knife-catching 100% LONG) + swing논지×1.5ATR×scalp강등 구조모순.
    # default-OFF(weapon-toggle, env=1 가역). 부활은 capitulation 확증 재설계로만(reversal 엔진 흡수 권장).
    EntryPluginSpec("CRYPTO_FEAR_GREED_ENABLED", "FearGreedExtremeEngine", "trade.strategy.engines.fear_greed_signal", None, False, False),
    EntryPluginSpec("CRYPTO_SUPPORT_DIP_LONG_ENABLED", "SupportDipLongEngine", "trade.strategy.engines.support_dip_long_signal"),
    EntryPluginSpec("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "VWAPBandReversionEngine", "trade.strategy.engines.vwap_band_reversion_signal"),
    EntryPluginSpec("CRYPTO_NAKED_POC_ENABLED", "NakedPOCRevisitEngine", "trade.strategy.engines.naked_poc_revisit_signal"),
    EntryPluginSpec("CRYPTO_BASIS_EXTREME_FADE_ENABLED", "BasisExtremeFadeEngine", "trade.strategy.engines.basis_extreme_fade_signal"),
    EntryPluginSpec("CRYPTO_CROWD_FADE_ENABLED", "CrowdFadeEngine", "trade.strategy.engines.crowd_fade_signal"),
    EntryPluginSpec("CRYPTO_MAX_PAIN_PIN_ENABLED", "MaxPainPinEngine", "trade.strategy.engines.max_pain_pin_signal"),
    EntryPluginSpec("CRYPTO_SPOT_PERP_CVD_ENABLED", "SpotPerpCVDEngine", "trade.strategy.engines.spot_perp_cvd_signal"),
    EntryPluginSpec("CRYPTO_MTF_SWING_ENABLED", "MTFConfluenceSwingSignal", "trade.strategy.engines.multi_tf.mtf_confluence_swing", None),
    EntryPluginSpec("CRYPTO_CHART_DOUBLE_BOTTOM_ENABLED", "DoubleBottomEngine", "trade.strategy.engines.chart_patterns.double_pattern", None, True),
    EntryPluginSpec("CRYPTO_CHART_DOUBLE_TOP_ENABLED", "DoubleTopEngine", "trade.strategy.engines.chart_patterns.double_pattern", None, True),
    EntryPluginSpec("CRYPTO_CHART_HNS_ENABLED", "HeadAndShouldersEngine", "trade.strategy.engines.chart_patterns.head_shoulders", None, True),
    EntryPluginSpec("CRYPTO_CHART_INV_HNS_ENABLED", "InverseHeadAndShouldersEngine", "trade.strategy.engines.chart_patterns.head_shoulders", None, True),
    EntryPluginSpec("CRYPTO_CHART_ASC_TRIANGLE_ENABLED", "AscendingTriangleEngine", "trade.strategy.engines.chart_patterns.triangle", None, True),
    EntryPluginSpec("CRYPTO_CHART_DESC_TRIANGLE_ENABLED", "DescendingTriangleEngine", "trade.strategy.engines.chart_patterns.triangle", None, True),
    # C-5 (2026-06-20): folklore(순수 geometry, 방향 edge 없음 — Lo 2000) = default-OFF 차단(weapon-toggle,
    # env=1 로 가역 재활성). pattern_reliability.FOLKLORE_ENGINES 와 정합.
    EntryPluginSpec("CRYPTO_CHART_SYM_TRIANGLE_ENABLED", "SymmetricalTriangleEngine", "trade.strategy.engines.chart_patterns.triangle", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_RANGE_BREAKOUT_ENABLED", "RangeBreakoutEngine", "trade.strategy.engines.chart_patterns.breakout_patterns", None, True),
    EntryPluginSpec("CRYPTO_CHART_BULL_FLAG_ENABLED", "BullFlagEngine", "trade.strategy.engines.chart_patterns.breakout_patterns", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_BEAR_FLAG_ENABLED", "BearFlagEngine", "trade.strategy.engines.chart_patterns.breakout_patterns", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_RISING_WEDGE_ENABLED", "RisingWedgeEngine", "trade.strategy.engines.chart_patterns.wedge_cup", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_FALLING_WEDGE_ENABLED", "FallingWedgeEngine", "trade.strategy.engines.chart_patterns.wedge_cup", None, True, False),
    EntryPluginSpec("CRYPTO_CHART_CUP_HANDLE_ENABLED", "CupAndHandleEngine", "trade.strategy.engines.chart_patterns.wedge_cup", None, True),
    # S7 trade-rebuild(2026-07-11, D10-ⓐ): 빗각 터치 반등 전략 엔진. default ON(페이퍼 섀도우 즉시
    # 배선, 결과 나쁘면 env=0 가역 OFF). enabled_func=None → 로더가 default_enabled=True 로 게이트.
    # ⚠️ 반드시 리스트 *끝*에 append — 앞 인덱스 삽입 시 test_b1_b2_b3 순서 핀 파손.
    EntryPluginSpec("CRYPTO_TRENDLINE_BOUNCE_ENABLED", "TrendlineBounceSignalEngine", "trade.strategy.engines.trendline_bounce_signal", None),
    # W2-S6 trade-rebuild(2026-07-11, 수익 레버 #4): 레인지 fade family 복합 z-알파 번들(개별 8 fade
    # 엔진 무변경 — 추가 논리엔진). default ON(페이퍼 섀도우 즉시 배선, 결과 나쁘면 env=0 가역 OFF).
    # enabled_func=None → 로더가 default_enabled=True 로 게이트. ⚠️ 리스트 *끝* append 유지.
    EntryPluginSpec("CRYPTO_RANGE_BUNDLE_ENABLED", "RangeBundleSignalEngine", "trade.strategy.engines.range_bundle_signal", None),
    # 알파 팩토리(2026-07-13): Deribit 딜러 GEX 만기 반전 fade(cycle1 net-new 알파, taker-flow 유동부호).
    # is_enabled() default ON. ⚠️리스트 *끝* append(순서핀). 알파 양론 → 전략 R_gex_reversal 이 scout 캡.
    EntryPluginSpec("CRYPTO_GEX_REVERSAL_ENABLED", "GEXReversalEngine", "trade.strategy.engines.gex_reversal_signal"),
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


# ═══════════════════════════════════════════════════════════════════════════
# 섹션 2 — 엔진 plug-in registry (구 engine_registry.py, Phase 2 2026-06-13 재설계)
# ═══════════════════════════════════════════════════════════════════════════
# 라이브-인 부분 = 모듈 free function(active_subset/partition_shadow/resolve_logical_name,
# bot.py+main.py 공유). EngineRegistry *클래스*는 test-only(프로덕션 미인스턴스화). 라이브 엔진
# NAME roster SSOT = 섹션 3(두 풀 union, C-6). 의미맵 coverage = test_engine_roster.

_STRIP_SUFFIXES = ("SignalEngine", "Engine", "Signal")

# suffix-strip 이 signal 의 실제 engine_name 과 불일치하는 irregular 엔진(전수 조사 2026-06-13).
# 이 맵이 없으면 해당 엔진을 논리명으로 정비OFF 해도 매칭 실패(Codex S2). class명 → 실제 논리명.
_CLASS_LOGICAL_OVERRIDES = {
    "FVGSignalEngine": "FVGSignal",              # strip→"FVG" ≠ "FVGSignal"
    "AlBrooksSecondEntryEngine": "AlBrooks2ndEntry",  # strip→"AlBrooksSecondEntry" ≠ "AlBrooks2ndEntry"
}


def active_subset(
    engines: List[Any], *, env_flag: str = "CRYPTO_ENGINE_LIFECYCLE_FILTER_ENABLED"
) -> Tuple[List[Any], List[str]]:
    """정비중(DISABLED_MAINTENANCE) 엔진을 제외한 평가 대상 + 제외된 논리명 목록.

    bot.py(라이브 스캔) + main.py(--once) 공용 — 엔진 정비 on/off 가 두 경로 모두 일관 적용.
    기본 lifecycle(전부 ACTIVE) → 제외 0 = parity. ``env_flag`` OFF → 원본 그대로.
    어떤 예외도 원본 반환(fail-safe — 매매/스캔 흐름 우선). 순서 보존.
    """
    if os.getenv(env_flag, "1").strip().lower() in ("0", "false", "no", "off"):
        return list(engines), []
    try:
        kept: List[Any] = []
        excluded: List[str] = []
        for e in engines:
            name = resolve_logical_name(e)
            if _lc.is_excluded_from_eval(name):
                excluded.append(name)
            else:
                kept.append(e)
        return kept, excluded
    except Exception:  # noqa: BLE001 — 필터 실패 시 원본 그대로(매매 우선)
        return list(engines), []


def partition_shadow(candidates: List[Any]) -> Tuple[List[Any], List[Any]]:
    """후보 신호를 (executable, shadow_only)로 분리 — engine_name lifecycle is_shadow_only 기준.

    shadow_only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 신호는 *평가는 됐지만 실발주 금지* → executable
    에서 제외. bot.py(라이브) + main.py(--once) 공용 = 두 실행 경로 일관 차단. 순서 보존, 순수
    (로깅 없음 — 호출부가 shadow 기록 결정). 기본 lifecycle(전부 ACTIVE)=shadow 빈 리스트(parity)."""
    executable: List[Any] = []
    shadow: List[Any] = []
    for s in candidates:
        if _lc.is_shadow_only(getattr(s, "engine_name", "") or ""):
            shadow.append(s)
        else:
            executable.append(s)
    return executable, shadow


def resolve_logical_name(instance: Any) -> str:
    """엔진 인스턴스 → 논리명. engine_name 속성 → override map → 클래스명 suffix-strip."""
    raw = engine_logical_name(instance)          # 보통 클래스명(속성 없을 때)
    cls = type(instance).__name__
    if raw != cls:
        return raw                                # 명시 engine_name 속성 보유 → 그대로
    if cls in _CLASS_LOGICAL_OVERRIDES:
        return _CLASS_LOGICAL_OVERRIDES[cls]      # irregular(FVG/AlBrooks) 교정
    name = cls
    for suf in _STRIP_SUFFIXES:
        if name.endswith(suf) and len(name) > len(suf):
            return name[: -len(suf)]
    return name


class EngineRegistry:
    """엔진 인스턴스 + lifecycle 상태 SSOT. bot.py 가 1개 인스턴스를 보유."""

    def __init__(self) -> None:
        self._engines: Dict[str, Any] = {}   # logical_name -> instance
        self._order: List[str] = []           # 등록 순서 보존(평가 순서 안정성)

    def register(self, instance: Any, *, logical_name: Optional[str] = None) -> str:
        """엔진 등록(중복 논리명은 최신 인스턴스로 덮어쓰되 순서 보존). 논리명 반환."""
        name = logical_name or resolve_logical_name(instance)
        if name not in self._engines:
            self._order.append(name)
        self._engines[name] = instance
        return name

    def register_all(self, instances: List[Any]) -> List[str]:
        return [self.register(e) for e in instances]

    def get(self, name: str) -> Optional[Any]:
        return self._engines.get(name)

    def all_names(self) -> List[str]:
        return list(self._order)

    def all_instances(self) -> List[Any]:
        return [self._engines[n] for n in self._order]

    def active_instances(self) -> List[Any]:
        """평가 제외(DISABLED_MAINTENANCE) 안 된 엔진만. 기본 lifecycle=전부 → parity."""
        return [self._engines[n] for n in self._order if not _lc.is_excluded_from_eval(n)]

    def shadow_only_names(self) -> List[str]:
        """평가하되 실발주 막힌(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진 논리명."""
        return [n for n in self._order if _lc.is_shadow_only(n)]

    def state_of(self, name: str) -> str:
        return _lc.get_state(name)

    def states_summary(self) -> Dict[str, str]:
        """{논리명: lifecycle 상태} — 대시보드/운영 표시용."""
        return {n: _lc.get_state(n) for n in self._order}

    @staticmethod
    def safe_evaluate(
        instance: Any, snapshot: Any, *, logger: Optional[logging.Logger] = None
    ) -> Optional[Any]:
        """data_requirements 체크(있으면) + try/except→None. 한 엔진 예외가 스캔을 안 깨게.

        data_requirements(frozenset[str]): snapshot 의 필수 속성명. 하나라도 None/빈 시퀀스면
        평가 skip(None). 아직 어떤 엔진도 이 속성을 안 가지므로(신규 계약) 현 엔진엔 무영향.
        """
        try:
            reqs = getattr(instance, "data_requirements", None)
            if reqs:
                for attr in reqs:
                    val = getattr(snapshot, attr, None)
                    if val is None or (hasattr(val, "__len__") and len(val) == 0):
                        return None
            return instance.evaluate(snapshot)
        except Exception as exc:  # noqa: BLE001 — 엔진 예외 격리(스캔 흐름 보호)
            if logger is not None:
                logger.warning("engine evaluate fail %s: %s", type(instance).__name__, exc)
            return None


# ═══════════════════════════════════════════════════════════════════════════
# 섹션 3 — 라이브 엔진 roster SSOT (구 engine_roster.py, C-6 2026-06-20)
# ═══════════════════════════════════════════════════════════════════════════
# 두 풀(main scan taxonomy[섹션 1] + WS fast-path) union 한 라이브 엔진 NAME roster 단일 SSOT.
# 의미맵 coverage 테스트가 이걸 기준으로 드리프트(엔진 추가했는데 thesis/group/sl_basis 누락)를
# 강제 검출. *NAME 통합만* — 풀 조립방식·발화·order 경로 불변(behavioral 변경 0, byte-identical).
# class_name↔logical_name 두 키공간은 섹션 2의 suffix-strip + overrides 재사용(재구현 0).

# WS fast-path 엔진(fast_path_runner.py:38-47, IMP-246) — main-scan taxonomy 밖 별도 풀.
# ⚠️ SSOT 주의: 이 튜플이 fast_path_runner 가 인스턴스화하는 Tier1 클래스와 일치해야 함
#   (test_engine_roster 가 교차검증). 신규 WS 엔진 추가 시 여기 + fast_path_runner 동시 갱신.
WS_FAST_PATH_ENGINE_CLASSES: Tuple[str, ...] = (
    "Tier1OBIExtremeSignal",
    "Tier1FundingCliffSignal",
    "Tier1LiquidationReentrySignal",
)

# 라이브 엔진 클래스명 union SSOT (main scan + WS fast-path). dedup, 순서 보존.
ALL_LIVE_ENGINE_CLASSES: Tuple[str, ...] = tuple(dict.fromkeys(
    tuple(_CRYPTO_IMPLEMENTED_ENGINE_CLASSES) + WS_FAST_PATH_ENGINE_CLASSES
))


def class_to_logical(class_name: str) -> str:
    """클래스명 → 논리명(문자열 경로 — 인스턴스 불요). resolve_logical_name(섹션 2)의 *문자열*
    버전: override map(irregular FVG/AlBrooks) → suffix-strip(SignalEngine/Engine/Signal). 동일 규칙 재사용.
    """
    c = str(class_name or "")
    if c in _CLASS_LOGICAL_OVERRIDES:
        return _CLASS_LOGICAL_OVERRIDES[c]
    for suf in _STRIP_SUFFIXES:
        if c.endswith(suf) and len(c) > len(suf):
            return c[: -len(suf)]
    return c


def live_engine_logical_names() -> FrozenSet[str]:
    """라이브 엔진 논리명 단일 roster(두 풀 union). 의미맵 coverage 테스트의 기준 SSOT.

    ⚠️ "라이브" = *구현·등록된* 엔진 coverage 집합(=의미맵이 커버해야 할 대상)이지, **현재 env 로 켜진
    active subset 이 아님**(Codex 표현주의). 즉 C-5 folklore(default_enabled=False)도 포함 — "구현됐으니
    thesis/sl_basis 매핑은 있어야 한다"가 coverage lock 의 취지. 현재 활성 엔진 수와 혼동 금지.
    """
    return frozenset(class_to_logical(c) for c in ALL_LIVE_ENGINE_CLASSES)
