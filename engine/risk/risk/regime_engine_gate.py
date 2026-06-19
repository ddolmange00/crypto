"""AB-0031 / IMP-377 §3 — Regime-conditional 엔진 스위칭 (ADX×vol-state 2D 그리드).

주인님 "100/100 손절 방지" — 현재 local regime 에 부적합한 엔진 진입을 억제.

연구: trend/breakout 시스템은 range(저 ADX)에서 fakeout 으로 죽고, mean-reversion 은
strong trend(고 ADX)에서 깔려 죽는다. per-symbol **ADX(추세강도) × vol_state(변동성)** 2D
그리드로 엔진 분류별 부적합 진입을 차단한다.

그리드:
  - TREND 엔진 + ADX ≤ _ADX_RANGE_MAX(range)         → 억제 (추세엔진 chop 사망).
  - MR 엔진   + ADX ≥ _ADX_TREND_MIN(strong trend)   → 억제 (MR 추세에 깔림).
  - MR 엔진   + ADX ≤ range & vol high(choppy expansion) → 억제 (양쪽 위험).
  - NEUTRAL 엔진(FVG/Tier1/Elliott 등) / ADX 20~25 중립  → 미억제.

순수 판정 모듈 — 차단 실행은 caller(executor). mode off(기본)/observe/enforce.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from engine.observe.analysis.indicators import adx
from engine.observe.analysis.technical import candle_values

# Codex S3: private execution 상수 import 제거 — 본 모듈에 명시 정의(계층 결합 회피).
# Codex S2: 1m/3m scalp 엔진(Scalp1m/Scalp1mAlma/Scalp3m)은 **1h ADX 로 판정하면 과억제** →
# 본 게이트 분류에서 제외(neutral=미억제). 1h regime 과 TF 정합하는 엔진만 분류.
# TREND/breakout 분류 (추세지속·돌파).
_TREND_ENGINES = frozenset({
    "TrendPullback", "Breakdown", "MomentumBurst", "Day5m", "Day15m",
    "DonchianVolumeBreakout", "SessionRangeBreakout",
    "VolatilityContraction", "MTFConfluenceSwing", "FibonacciPullback",
    "VWAPReclaim", "FundingFlow",
})
# MR/reversal/contrarian 분류.
_MR_ENGINES = frozenset({
    "CrowdedSqueeze", "KeltnerRSI", "FundingContrarian", "LongShortRatioExtreme",
    "LongShortRatioFlatFunding",  # Phase 4 포켓 — 원본 LSR 동일 MR 분류(Codex S2)
    "FearGreedExtreme", "VWAPBandReversion", "SupportDipLong",
    "NakedPOCRevisit", "WyckoffSpring", "WyckoffUTAD", "HTFSwingFailure",
    "LiquidationRecover", "CVDDivergence", "BasisExtremeFade",
    # 신규 fade(MR) 엔진 3종 — 누락 시 observe regime-fit 이 'neutral' 로 오분류(야간 감사 2026-06-09).
    "CrowdFade", "MaxPainPin", "SpotPerpCVD",
})
# 저TF(1m/3m) 엔진 — 1h ADX 부적합 → 항상 neutral(미억제).
_TF_EXEMPT = frozenset({"Scalp1m", "Scalp1mAlma", "Scalp3m"})


def _adx_thresholds() -> tuple:
    """(range_max, trend_min) — Codex S2: finite·[0,100]·range<trend 검증. 위반 시 기본(20,25)."""
    try:
        trend = float(os.environ.get("CRYPTO_REGIME_GATE_ADX_TREND", "25"))
        rng = float(os.environ.get("CRYPTO_REGIME_GATE_ADX_RANGE", "20"))
    except (TypeError, ValueError):
        return 20.0, 25.0
    for v in (trend, rng):
        if v != v or v in (float("inf"), float("-inf")):  # NaN/inf
            return 20.0, 25.0
    trend = max(0.0, min(100.0, trend))
    rng = max(0.0, min(100.0, rng))
    if rng >= trend:  # 순서 위반 → 기본값
        return 20.0, 25.0
    return rng, trend


def regime_engine_gate_mode() -> str:
    """off | observe | enforce. default observe."""
    raw = os.environ.get("CRYPTO_REGIME_ENGINE_GATE_MODE", "observe").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "off"


def _classify(engine_name: str) -> str:
    eng = str(engine_name or "")
    if eng in _TF_EXEMPT:        # 1m/3m scalp — 1h ADX 부적합
        return "neutral"
    if eng in _TREND_ENGINES:
        return "trend"
    if eng in _MR_ENGINES:
        return "mr"
    return "neutral"


def _adx_value(candles_1h) -> Optional[float]:
    if not candles_1h or len(candles_1h) < 30:
        return None
    av = adx(
        candle_values(candles_1h, "high"),
        candle_values(candles_1h, "low"),
        candle_values(candles_1h, "close"),
        period=14,
    )
    return av.adx if av is not None else None


@dataclass(frozen=True)
class RegimeFitDecision:
    suppress: bool
    mode: str
    reason: str
    engine_class: str = "neutral"
    adx_value: Optional[float] = None   # Codex S2: observe 튜닝용
    vol_state: str = "unknown"

    @property
    def should_block(self) -> bool:
        return self.mode == "enforce" and self.suppress


def evaluate_regime_fit(snapshot, engine_name) -> RegimeFitDecision:
    """현재 local regime(ADX×vol_state)에 엔진 분류가 부적합하면 suppress 판정.

    off 모드/데이터 부족/neutral 엔진 → no-suppress (거래기회 보존).
    """
    mode = regime_engine_gate_mode()
    cls = _classify(engine_name)
    if mode == "off" or cls == "neutral":
        return RegimeFitDecision(False, mode, "off" if mode == "off" else "neutral_engine", cls)

    adx_v = _adx_value(getattr(snapshot, "candles_1h", None))
    vol_state = str(getattr(snapshot, "vol_state", "unknown") or "unknown").lower()
    if adx_v is None:
        return RegimeFitDecision(False, mode, "adx_insufficient", cls, None, vol_state)

    high_vol = vol_state in ("elevated", "panic")
    range_max, trend_min = _adx_thresholds()
    is_range = adx_v <= range_max
    is_trend = adx_v >= trend_min
    adx_r = round(adx_v, 1)

    if cls == "trend" and is_range:
        return RegimeFitDecision(True, mode, "trend_in_range", cls, adx_r, vol_state)
    if cls == "mr":
        if is_trend:
            return RegimeFitDecision(True, mode, "mr_in_trend", cls, adx_r, vol_state)
        if is_range and high_vol:
            return RegimeFitDecision(True, mode, "mr_in_choppy_expansion", cls, adx_r, vol_state)
    return RegimeFitDecision(False, mode, "regime_fit_ok", cls, adx_r, vol_state)
