"""IMP-208 Sprint 2-A — multi_tf / micro snapshot 빌더.

MarketSnapshot → LLMReviewer 입력용 TFState dict + MicroSnapshot 변환.

기존 모듈 재활용:
- `engine.observe.analysis.multi_timeframe.analyze_timeframe` — EMA/RSI/trend
- `engine.learn.ai_native.quant_collector._vol_z_from_candles` — 거래량 z-score
- `snapshot.microstructure` (이미 LiveMarketDataClient 가 채움)

원칙:
- 부족한 입력은 None 또는 0.0 default (frozen dataclass 채움)
- 예외 발생 시 빈 dict / 보수 MicroSnapshot 반환 — fail-soft
"""
from __future__ import annotations

import logging
import math
import os
import statistics
from typing import Any, Optional

from engine.learn.ai_native.quant_collector import _vol_z_from_candles
from engine.learn.ai_native.schemas import MicroSnapshot, TFState

logger = logging.getLogger("crypto.engine.learn.ai_native.snapshot_builders")


# ── ema_align 매핑 ──────────────────────────────────────────────────────────


def _trend_to_align(trend: str) -> str:
    """`analyze_timeframe` trend → TFState.ema_align."""
    t = (trend or "").lower()
    if t in ("bullish", "bull"):
        return "bull"
    if t in ("bearish", "bear"):
        return "bear"
    return "mixed"


# ── ADX 계산 (간단 Wilder) ──────────────────────────────────────────────────


def _atr_wilder(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    trs = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    return sum(trs[-period:]) / period


def _compute_adx(candles: list, period: int = 14) -> Optional[float]:
    """단순 ADX 근사 (Welles Wilder). period=14."""
    if not candles or len(candles) < period * 2:
        return None
    highs, lows, closes = [], [], []
    for c in candles:
        h = getattr(c, "high", None) or (c.get("high") if isinstance(c, dict) else None)
        l = getattr(c, "low", None) or (c.get("low") if isinstance(c, dict) else None)
        cl = getattr(c, "close", None) or (c.get("close") if isinstance(c, dict) else None)
        if h is None or l is None or cl is None:
            return None
        highs.append(float(h)); lows.append(float(l)); closes.append(float(cl))

    plus_dm, minus_dm, trs = [], [], []
    for i in range(1, len(closes)):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        trs.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        ))

    if len(trs) < period:
        return None
    atr = sum(trs[-period:]) / period
    if atr <= 0:
        return 0.0
    pdi = 100.0 * (sum(plus_dm[-period:]) / period) / atr
    mdi = 100.0 * (sum(minus_dm[-period:]) / period) / atr
    dx = abs(pdi - mdi) / (pdi + mdi) * 100.0 if (pdi + mdi) > 0 else 0.0
    return round(dx, 2)


def _canonical_adx_enabled() -> bool:
    """R4-7 (2026-06-13): LLM 컨텍스트 ADX 를 게이트와 동일한 정본(indicators.adx)으로 산출.
    default ON(정합성 수정 — LLM 이 게이트와 다른 값 보던 갭). =0 이면 기존 _compute_adx 근사."""
    return os.getenv("CRYPTO_AINC_CANONICAL_ADX", "1") not in ("0", "false", "False", "")


def _canonical_adx(candles: list, period: int = 14) -> Optional[float]:
    """R4-7: 게이트(regime_engine_gate 등)와 동일한 indicators.adx(Wilder smoothing) 산출.

    기존 _compute_adx 는 *단일 DX 근사*(trailing mean 1회, smoothing 없음 — 'ADX' 라벨이나
    실제 DX)라 게이트의 정본 ADX 와 LLM 이 다른 값을 봤다. 본 함수로 일원화. 캔들 부족
    (정본은 2*period+1 필요)·추출 실패 시 None(호출측 0.0 폴백 = _compute_adx 와 동일 계약).
    """
    if not candles or len(candles) < 2 * period + 1:
        return None
    # 추출(float 변환 포함)·산출 전체를 fail-soft 로 감싼다(Codex S3: non-numeric 캔들의
    # float() 실패도 None 반환 — 호출측 0.0 폴백, 매매 무영향).
    try:
        highs: list[float] = []
        lows: list[float] = []
        closes: list[float] = []
        for c in candles:
            h = getattr(c, "high", None)
            h = h if h is not None else (c.get("high") if isinstance(c, dict) else None)
            l = getattr(c, "low", None)
            l = l if l is not None else (c.get("low") if isinstance(c, dict) else None)
            cl = getattr(c, "close", None)
            cl = cl if cl is not None else (c.get("close") if isinstance(c, dict) else None)
            if h is None or l is None or cl is None:
                return None
            highs.append(float(h)); lows.append(float(l)); closes.append(float(cl))
        from engine.observe.analysis.indicators import adx as _indicators_adx
        res = _indicators_adx(highs, lows, closes, period=period)
        return float(res.adx) if res is not None else None
    except Exception:  # noqa: BLE001 — 추출/정본 산출 실패는 None(0.0 폴백), 매매 무영향
        return None


# ── EMA / RSI (multi_timeframe 재활용) ─────────────────────────────────────


def _build_tf_state(candles: list, timeframe: str) -> TFState:
    """단일 TF — TFState 생성."""
    if not candles or len(candles) < 5:
        return TFState(ema_align="mixed", rsi=50.0, adx=0.0, vol_z=0.0)

    # multi_timeframe.analyze_timeframe 활용
    try:
        from engine.observe.analysis.multi_timeframe import analyze_timeframe
        report = analyze_timeframe(candles, timeframe)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[snapshot_builders] analyze_timeframe fail %s: %s", timeframe, exc)
        report = None

    ema_align = "mixed"
    rsi_v = 50.0
    if report is not None and getattr(report, "valid", False):
        ema_align = _trend_to_align(getattr(report, "trend", "neutral"))
        rsi_attr = getattr(report, "rsi14", None)
        if rsi_attr is not None:
            rsi_v = float(rsi_attr)

    # R4-7: 게이트와 동일한 정본 ADX(default) — LLM 이 게이트와 다른 ADX 보던 갭 봉합.
    adx_v = (_canonical_adx(list(candles), period=14) if _canonical_adx_enabled()
             else _compute_adx(list(candles), period=14))
    if adx_v is None:
        adx_v = 0.0

    vol_z = _vol_z_from_candles(list(candles), lookback=20)
    if vol_z is None or math.isnan(vol_z) or math.isinf(vol_z):
        vol_z = 0.0

    return TFState(
        ema_align=ema_align,
        rsi=round(rsi_v, 2),
        adx=float(adx_v),
        vol_z=round(float(vol_z), 3),
    )


def build_multi_tf_state(snapshot: Any) -> dict[str, TFState]:
    """MarketSnapshot → {"1m", "3m", "5m", "15m", "1h", "4h"} 일부.

    snapshot 에 해당 TF 가 없거나 빈 tuple 이면 그 키는 생략.
    """
    out: dict[str, TFState] = {}
    if snapshot is None:
        return out

    tf_attr_map = (
        ("1m", "candles_1m"),
        ("3m", "candles_3m"),
        ("5m", "candles_5m"),
        ("15m", "candles_15m"),
        ("1h", "candles_1h"),
        ("4h", "candles_4h"),
    )
    for tf_name, attr in tf_attr_map:
        candles = getattr(snapshot, attr, None)
        if not candles:
            continue
        try:
            out[tf_name] = _build_tf_state(list(candles), tf_name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[snapshot_builders] build TF %s fail: %s", tf_name, exc)
            continue

    return out


# ── MicroSnapshot ──────────────────────────────────────────────────────────


def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def build_micro_snapshot(snapshot: Any) -> MicroSnapshot:
    """MarketSnapshot.microstructure → MicroSnapshot.

    producer fetch_all (microstructure_signal.py:532-541) 실 top-level 키:
        "obi": {"value": float}              # OBI
        "funding": {"rate": float}
        "open_interest": {"delta_5m_pct": float}
        "liquidations": {"cascade_direction": str, "strength": float, ...}
    청산 USD 는 MarketSnapshot.liquidation_usdt(부호=방향, market_data.py:381) 를 쓴다.
    Missing 시 0.0.
    """
    if snapshot is None:
        return MicroSnapshot(0.0, 0.0, 0.0, 0.0, 0.0)
    micro = getattr(snapshot, "microstructure", None)
    if not isinstance(micro, dict):
        micro = {}

    # 키 정합 수정 (2026-06-07 brain-design sweep, S1 실확인): producer fetch_all
    # (microstructure_signal.py:532-541) 실스키마와 일치. 과거 top-key 'orderbook'/'oi'/'liquidation'
    # (단수) + inner 'obi'/'change_5m_pct'/'long_usd' 가 전부 미스 → LLM(AI Native)이 받는
    # OBI/OI변화/청산이 영구 0.0(order-flow 에 눈감음). producer 는 'obi'.value / 'open_interest'.
    # delta_5m_pct / 'liquidations'.cascade_direction+strength 를 emit.
    obi = 0.0
    ob_data = micro.get("obi") or {}
    if isinstance(ob_data, dict):
        obi = _safe_float(ob_data.get("value"))

    funding = 0.0
    f_data = micro.get("funding") or {}
    if isinstance(f_data, dict):
        funding = _safe_float(f_data.get("rate"))
    if funding == 0.0:
        funding = _safe_float(getattr(snapshot, "funding_rate", None))

    oi_change = 0.0
    oi_data = micro.get("open_interest") or {}
    if isinstance(oi_data, dict):
        oi_change = _safe_float(oi_data.get("delta_5m_pct"))

    # 청산: MarketSnapshot.liquidation_usdt(market_data.py:381) 가 부호있는 USD 추정 SSOT
    # (양수=long청산·음수=short청산; vol×close×strength, alt_gate 부호정책 동일). 필드명(usd)·
    # large_liquidation 500k 트리거(event_collector.py:63)와 정합하도록 0~1 strength 대신 이 USD
    # 추정을 방향분리해 쓴다(Codex S2 보강). micro['liquidations'] 자체엔 USD 없음.
    liq_long = 0.0
    liq_short = 0.0
    _liq_usd = _safe_float(getattr(snapshot, "liquidation_usdt", None))
    if _liq_usd > 0:
        liq_long = _liq_usd
    elif _liq_usd < 0:
        liq_short = -_liq_usd

    return MicroSnapshot(
        obi=obi,
        funding=funding,
        oi_change_5m_pct=oi_change,
        recent_liq_long_usd=liq_long,
        recent_liq_short_usd=liq_short,
    )


# ── ATR / volume 히스토리 (event_collector 입력용) ─────────────────────────


def atr_history_from_15m(snapshot: Any, period: int = 14, window: int = 20) -> tuple[list[float], Optional[float]]:
    """15m 캔들 → (ATR history list, 최근 ATR).

    Returns:
        (history, last_atr) — 둘 다 None/[] 가능.
    """
    candles = getattr(snapshot, "candles_15m", None)
    if not candles:
        return [], None
    candles = list(candles)
    if len(candles) < period + 2:
        return [], None

    highs = [float(getattr(c, "high", 0) or c.get("high", 0)) for c in candles]
    lows = [float(getattr(c, "low", 0) or c.get("low", 0)) for c in candles]
    closes = [float(getattr(c, "close", 0) or c.get("close", 0)) for c in candles]

    trs = []
    for i in range(1, len(closes)):
        trs.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        ))
    # rolling ATR (단순 SMA)
    history = []
    for end in range(period, len(trs) + 1):
        history.append(sum(trs[end - period:end]) / period)

    history = history[-(window + 1):]
    last_atr = history[-1] if history else None
    return history[:-1] if last_atr is not None else history, last_atr


def volume_history_from_15m(snapshot: Any, window: int = 20) -> tuple[list[float], Optional[float]]:
    """15m 거래량 히스토리. (history, last)."""
    candles = getattr(snapshot, "candles_15m", None)
    if not candles:
        return [], None
    vols = [float(getattr(c, "volume", 0) or c.get("volume", 0)) for c in list(candles)]
    if len(vols) < 2:
        return [], None
    last = vols[-1]
    history = vols[-(window + 1):-1]
    return history, last
