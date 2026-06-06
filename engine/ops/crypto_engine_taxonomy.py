"""crypto_engine_taxonomy.py — 엔진 분류(taxonomy) 상수·헬퍼 (IMP-351 아키텍처 정리 Phase 2).

crypto_dashboard_state.py(2997줄)가 비대해져 분할하는 과정. 엔진 라벨/설명/클래스/스코프
매핑 상수와 순수 분류 헬퍼를 단일 모듈로 분리한다.

⚠️ behavior-preserving: 코드 이동(MOVE)만, 로직 변경 0. crypto_dashboard_state 는 본 모듈에서
re-export 하여 기존 `crypto_dashboard_state._CRYPTO_ENGINE_LABELS` / `._crypto_engine_label(...)`
참조와 테스트 직접 호출이 모두 동일 객체·동작을 유지한다(monkeypatch 표면 없음 = 순수 데이터/함수).
본 모듈은 crypto_dashboard_state 를 import 하지 않는다(no cycle).
"""
from __future__ import annotations

from typing import Optional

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
    "AlBrooksSecondEntryEngine": "AlBrooks2ndEntry",
    "KeltnerRSISignalEngine": "KeltnerRSI",
    "Scalp1mAlmaSignalEngine": "Scalp1mALMA",
    "LiquidityGapSignalEngine": "LiquidityGap",
    "CrowdedSqueezeSignalEngine": "CrowdedSqueeze",
    "DonchianVolumeBreakoutSignalEngine": "DonchianVolumeBreakout",
    "SessionRangeBreakoutSignalEngine": "SessionRangeBreakout",
    "LongShortRatioExtremeEngine": "LongShortRatioExtreme",
    "HTFSwingFailureEngine": "HTFSwingFailure",
    "FearGreedExtremeEngine": "FearGreedExtreme",
    "SupportDipLongEngine": "SupportDipLong",
    "VWAPBandReversionEngine": "VWAPBandReversion",
    "NakedPOCRevisitEngine": "NakedPOCRevisit",
    "BasisExtremeFadeEngine": "BasisExtremeFade",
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
    "AlBrooks2ndEntry": "손절 후 2차 진입",
    "KeltnerRSI": "Keltner + RSI 평균회귀",
    "Scalp1mALMA": "ALMA/Stoch 1분 단타",
    "LiquidityGap": "유동성 갭 회귀/돌파",
    "CrowdedSqueeze": "군중 쏠림 + 스퀴즈",
    "DonchianVolumeBreakout": "Donchian 돌파 + 거래량",
    "SessionRangeBreakout": "세션 범위 돌파",
    "LongShortRatioExtreme": "롱숏 비율 극단",
    "HTFSwingFailure": "상위TF 스윙 실패 반전",
    "FearGreedExtreme": "공포탐욕 극단 역추세",
    "SupportDipLong": "주요 지지선 역추세 dip-buy 롱",
    "VWAPBandReversion": "VWAP ±2σ range 평균회귀 fade",
    "NakedPOCRevisit": "미터치 POC 자석 회귀",
    "BasisExtremeFade": "perp-spot 베이시스 극단 군집 fade",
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
    "AlBrooksSecondEntryEngine",
)
_CRYPTO_OPTIONAL_ENGINE_FLAGS = (
    ("CRYPTO_KELTNER_RSI_ENABLED", "KeltnerRSISignalEngine"),
    ("CRYPTO_ALMA_STOCH_ENABLED", "Scalp1mAlmaSignalEngine"),
    ("CRYPTO_LIQUIDITY_GAP_ENABLED", "LiquidityGapSignalEngine"),
    ("CRYPTO_CROWDED_SQUEEZE_ENABLED", "CrowdedSqueezeSignalEngine"),
    ("CRYPTO_DONCHIAN_VOLUME_ENABLED", "DonchianVolumeBreakoutSignalEngine"),
    ("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "SessionRangeBreakoutSignalEngine"),
    ("CRYPTO_SUPPORT_DIP_LONG_ENABLED", "SupportDipLongEngine"),
    ("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "VWAPBandReversionEngine"),
    ("CRYPTO_NAKED_POC_ENABLED", "NakedPOCRevisitEngine"),
    ("CRYPTO_BASIS_EXTREME_FADE_ENABLED", "BasisExtremeFadeEngine"),
)
_CRYPTO_OPTIONAL_ENGINE_FLAG_BY_CLASS = {
    class_name: flag
    for flag, class_name in _CRYPTO_OPTIONAL_ENGINE_FLAGS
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
    + tuple(class_name for _, class_name in _CRYPTO_OPTIONAL_ENGINE_FLAGS)
    + _CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES
))
_CRYPTO_ENGINE_CLASS_BY_LABEL = {
    label: class_name
    for class_name, label in _CRYPTO_ENGINE_LABELS.items()
}
_CRYPTO_SCOPE_LABELS = {
    "runtime_core": "운영 후보",
    "runtime_optional": "옵션",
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
    if class_name in _CRYPTO_OPTIONAL_ENGINE_FLAG_BY_CLASS:
        return "runtime_optional"
    if class_name in _CRYPTO_RUNTIME_ENGINE_CLASSES:
        return "runtime_core"
    if class_name in _CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES:
        return "backtest_only"
    return "historical"
