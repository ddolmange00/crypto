"""정량 입력 수집기 (IMP-201 §2-B).

역할:
- 봇 메인 루프에서 이미 수집된 데이터(MarketSnapshot 목록 + macro_bias dict 등)를
  받아서 LLM 입력용 표준 dict로 정규화.
- 자체 fetch X — 호출자(bot.py)가 데이터 공급 (이중 호출 방지).

표준 출력 스키마 (LLM 입력으로 직접 사용):
    {
      "btc": {"mark_price": float, "funding": float, "oi_change_pct": float,
              "atr_pct_15m": float, "dom_pct": float?},
      "majors": {symbol: {price, funding, oi_change_pct, vol_z_5m}, ...},
      "macro": {"risk_regime": str, "vix_level": float?, "dxy_change_pct": float?,
                "yield_5d_pct": float?},
      "session": {"name": str, "permission": str, "liquidity_score": float?},
      "ts": ISO8601 KST,
    }
"""
from __future__ import annotations

import logging
import math
import statistics
from typing import Any, Iterable, Optional

from trade.infra.common.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.ai_native.quant_collector")


# ── 알트 분류 (간단 list — 정밀 tier 분류는 engine/decide/signal/tier_classifier.py) ─
_MAJOR_ALT_SYMBOLS = {"ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT"}


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(value)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _atr_pct_from_candles(candles: list, period: int = 14) -> Optional[float]:
    """ATR% = ATR / close × 100. 단순 SMA 기반."""
    if not candles or len(candles) < period + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        prev = candles[i - 1]
        cur = candles[i]
        # 호환: Candle dataclass(close/high/low) or dict
        prev_close = getattr(prev, "close", None) or (prev.get("close") if isinstance(prev, dict) else None)
        cur_high = getattr(cur, "high", None) or (cur.get("high") if isinstance(cur, dict) else None)
        cur_low = getattr(cur, "low", None) or (cur.get("low") if isinstance(cur, dict) else None)
        if prev_close is None or cur_high is None or cur_low is None:
            continue
        tr = max(cur_high - cur_low, abs(cur_high - prev_close), abs(cur_low - prev_close))
        trs.append(tr)
    if len(trs) < period:
        return None
    atr = sum(trs[-period:]) / period
    last_close = getattr(candles[-1], "close", None) or (
        candles[-1].get("close") if isinstance(candles[-1], dict) else None
    )
    if not last_close:
        return None
    return round((atr / last_close) * 100.0, 3)


def _vol_z_from_candles(candles: list, lookback: int = 20) -> Optional[float]:
    """최근 캔들 거래량 z-score (이전 lookback 봉 대비)."""
    if not candles or len(candles) < lookback + 1:
        return None
    vols = []
    for c in candles[-(lookback + 1):]:
        v = getattr(c, "volume", None) or (c.get("volume") if isinstance(c, dict) else None)
        if v is None:
            continue
        vols.append(float(v))
    if len(vols) < lookback + 1:
        return None
    history = vols[:-1]
    last = vols[-1]
    mean = statistics.mean(history)
    stdev = statistics.pstdev(history)
    if stdev == 0:
        return 0.0
    return round((last - mean) / stdev, 3)


def _snapshot_to_dict(snap: Any) -> dict[str, Any]:
    """MarketSnapshot → flat dict (필드 누락 시 None)."""
    candles_15m = getattr(snap, "candles_15m", None) or []
    micro = getattr(snap, "microstructure", None) or {}
    micro_funding = None
    micro_oi = None
    if isinstance(micro, dict):
        funding_obj = micro.get("funding") or {}
        # 키 정합 수정 (2026-06-07 brain-design sweep): producer 는 'open_interest'.delta_5m_pct.
        # 과거 'oi'.change_5m_pct 미스로 oi_change_pct 가 영구 None(LLM quant 입력 누락).
        oi_obj = micro.get("open_interest") or {}
        if isinstance(funding_obj, dict):
            micro_funding = _safe_float(funding_obj.get("rate"))
        if isinstance(oi_obj, dict):
            micro_oi = _safe_float(oi_obj.get("delta_5m_pct"))

    return {
        "price": _safe_float(getattr(snap, "mark_price", None)),
        "funding": _safe_float(getattr(snap, "funding_rate", None)) or micro_funding,
        "oi_change_pct": micro_oi,
        "atr_pct_15m": _atr_pct_from_candles(list(candles_15m)),
        "vol_z_15m": _vol_z_from_candles(list(candles_15m)),
    }


def collect_inputs(
    snapshots: Iterable[Any],
    *,
    macro: Optional[dict] = None,
    session: Optional[dict] = None,
) -> dict[str, Any]:
    """LLM 입력용 표준 dict 생성.

    Args:
        snapshots: MarketSnapshot iterable (LiveMarketDataClient.scan 결과)
        macro: macro_bias.compute_macro_bias() 출력 dict (risk_regime 등)
        session: session_risk_schedule 출력 dict (선택)

    Returns:
        표준화 dict — 위 모듈 docstring 참조.
    """
    btc: dict[str, Any] = {}
    majors: dict[str, dict[str, Any]] = {}

    for snap in snapshots:
        symbol = getattr(snap, "symbol", "")
        if not symbol:
            continue
        symbol_u = symbol.upper()
        flat = _snapshot_to_dict(snap)
        if symbol_u == "BTCUSDT":
            btc = flat
        elif symbol_u in _MAJOR_ALT_SYMBOLS:
            majors[symbol_u] = flat

    # macro 정규화
    macro_norm: dict[str, Any] = {}
    if isinstance(macro, dict):
        macro_norm = {
            "risk_regime": str(macro.get("risk_regime", "neutral")),
            "vix_level": _safe_float(macro.get("vix_level")),
            "dxy_change_pct": _safe_float(macro.get("dxy_change_pct")),
            "yield_5d_pct": _safe_float(macro.get("yield_5d_pct")),
            "btc_dominance_pct": _safe_float(macro.get("btc_dominance_pct")),
            "options_skew_btc": _safe_float(macro.get("options_skew_btc")),
        }

    session_norm: dict[str, Any] = {}
    if isinstance(session, dict):
        session_norm = {
            "name": str(session.get("session", "unknown")),
            "permission": str(session.get("entry_permission", "ALLOWED")),
            "liquidity_score": _safe_float(session.get("liquidity_score")),
        }

    return {
        "btc": btc,
        "majors": majors,
        "macro": macro_norm,
        "session": session_norm,
        "ts": iso_now_kst(),
    }
