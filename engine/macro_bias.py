"""Macro bias computation for crypto scalping (Tier 1).

Combines two free data sources:

* yfinance via :class:`engine.observe.scanner.us_market_client.USMarketClient`
  for SPX / NDX / VIX / DXY / 10Y intraday levels and % changes.
* FRED public REST API for daily macro series (DGS10) used to confirm
  multi-day yield pressure that cannot be derived from a single
  intraday yfinance reading.

Result schema (returned by :func:`compute_macro_bias`)::

    {
        "risk_regime": "ON" | "OFF" | "NEUTRAL",
        "dxy_pressure": "STRONG_DOLLAR" | "WEAK_DOLLAR" | "NEUTRAL",
        "yield_pressure": "RISING" | "FALLING" | "NEUTRAL",
        "yield_5d_change_pct": float | None,    # DGS10 5-business-day % change
        "vix_level": float | None,
        "spx_change_pct": float | None,
        "dxy_change_pct": float | None,
        "reasons": (str, ...),                  # short tags for logging
        "source": "live" | "cache" | "degraded",
    }

The function is **safe to call every 5 minutes** — yfinance fetches are
cached for 5 minutes (via USMarketClient) and FRED is cached for 1 hour
inside this module (DGS10 publishes once per business day).

Designed to be hooked into ``CryptoAnalysisReport.market_bias`` as an
*additional* macro input. The existing ``MarketBiasReport`` schema
(score / posture / preferred_side / block_long / block_short) is left
untouched — callers consume the dict returned here separately.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

from engine.observe.scanner.us_market_client import USMarketClient


_FRED_BASE = "https://api.fred.stlouisfed.org/series/observations"
_FRED_CACHE_TTL = 3600  # 1 hour — DGS10 daily series
_DEFAULT_TIMEOUT = 8

# Risk-regime thresholds.
_VIX_RISK_OFF = 25.0
_VIX_RISK_ON = 16.0
_SPX_RISK_OFF_PCT = -1.0
_SPX_RISK_ON_PCT = 0.5

# Dollar pressure thresholds (intraday % change of DXY).
_DXY_STRONG_PCT = 0.4
_DXY_WEAK_PCT = -0.4

# Yield pressure thresholds (5-day % change of DGS10 absolute level).
_YIELD_RISING_PCT = 5.0   # >+5% over 5 trading days
_YIELD_FALLING_PCT = -5.0


class _FredClient:
    """Minimal FRED REST helper with in-memory caching."""

    def __init__(self, api_key: Optional[str] = None, cache_ttl_seconds: int = _FRED_CACHE_TTL) -> None:
        self._api_key = api_key or os.getenv("FRED_API_KEY")
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[str, Tuple[float, Any]] = {}

    @property
    def available(self) -> bool:
        return bool(self._api_key)

    def latest_series_pct_change(
        self, series_id: str, lookback: int = 6
    ) -> Optional[float]:
        """Return % change between the most recent and the value ``lookback-1``
        observations earlier. Returns ``None`` if data unavailable.
        """
        if not self._api_key:
            return None
        key = f"fred:{series_id}:{lookback}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached

        observations = self._fetch_observations(series_id, limit=lookback)
        if not observations or len(observations) < 2:
            return None

        values = []
        for obs in observations:
            try:
                v = obs.get("value")
                if v in (None, ".", ""):
                    continue
                values.append(float(v))
            except (TypeError, ValueError):
                continue
        if len(values) < 2:
            return None

        oldest = values[0]
        newest = values[-1]
        if oldest == 0:
            return None
        pct = (newest - oldest) / abs(oldest) * 100.0
        self._set_cache(key, pct)
        return pct

    def _fetch_observations(self, series_id: str, limit: int) -> Optional[list]:
        url = (
            f"{_FRED_BASE}"
            f"?series_id={series_id}"
            f"&api_key={self._api_key}"
            f"&file_type=json"
            f"&limit={limit}"
            f"&sort_order=desc"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "CryptoProject/1.0"})
            with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT) as resp:
                data = json.loads(resp.read().decode())
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError):
            return None
        observations = data.get("observations") if isinstance(data, dict) else None
        if not observations:
            return None
        # API returns newest-first when sort_order=desc; reverse for chronological order.
        return list(reversed(observations))

    def _get_cache(self, key: str) -> Optional[Any]:
        entry = self._cache.get(key)
        if entry is None:
            return None
        ts, value = entry
        if time.monotonic() - ts > self._cache_ttl:
            del self._cache[key]
            return None
        return value

    def _set_cache(self, key: str, value: Any) -> None:
        self._cache[key] = (time.monotonic(), value)


def _classify_risk_regime(
    vix_level: Optional[float],
    spx_change_pct: Optional[float],
    dxy_change_pct: Optional[float],
) -> Tuple[str, list]:
    reasons: list = []
    # Strong risk-OFF takes priority: high VIX OR deep SPX drop.
    if vix_level is not None and vix_level >= _VIX_RISK_OFF:
        reasons.append(f"VIX {vix_level:.1f}>=25")
        return "OFF", reasons
    if spx_change_pct is not None and spx_change_pct <= _SPX_RISK_OFF_PCT:
        reasons.append(f"SPX {spx_change_pct:+.2f}%<=-1%")
        return "OFF", reasons

    # Strong risk-ON requires both SPX up and VIX subdued.
    spx_up = spx_change_pct is not None and spx_change_pct >= _SPX_RISK_ON_PCT
    vix_low = vix_level is not None and vix_level <= _VIX_RISK_ON
    if spx_up and vix_low:
        reasons.append(f"SPX +{spx_change_pct:.2f}% & VIX {vix_level:.1f}")
        # Strong USD also dampens risk-on for crypto specifically.
        if dxy_change_pct is not None and dxy_change_pct >= _DXY_STRONG_PCT:
            reasons.append(f"DXY +{dxy_change_pct:.2f}% headwind")
            return "NEUTRAL", reasons
        return "ON", reasons

    return "NEUTRAL", reasons


def _classify_dxy_pressure(dxy_change_pct: Optional[float]) -> Tuple[str, Optional[str]]:
    if dxy_change_pct is None:
        return "NEUTRAL", None
    if dxy_change_pct >= _DXY_STRONG_PCT:
        return "STRONG_DOLLAR", f"DXY +{dxy_change_pct:.2f}%"
    if dxy_change_pct <= _DXY_WEAK_PCT:
        return "WEAK_DOLLAR", f"DXY {dxy_change_pct:+.2f}%"
    return "NEUTRAL", None


def _classify_yield_pressure(yield_5d_pct: Optional[float]) -> Tuple[str, Optional[str]]:
    if yield_5d_pct is None:
        return "NEUTRAL", None
    if yield_5d_pct >= _YIELD_RISING_PCT:
        return "RISING", f"DGS10 5d +{yield_5d_pct:.1f}%"
    if yield_5d_pct <= _YIELD_FALLING_PCT:
        return "FALLING", f"DGS10 5d {yield_5d_pct:+.1f}%"
    return "NEUTRAL", None


def compute_macro_bias(
    *,
    now: Optional[datetime] = None,
    us_client: Optional[USMarketClient] = None,
    fred_client: Optional[_FredClient] = None,
    indices_override: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute the consolidated macro bias snapshot.

    Parameters
    ----------
    now:
        Optional reference timestamp (UTC). Currently unused for routing but
        accepted for API symmetry with other scanners and to enable future
        session-aware logic without a signature break.
    us_client:
        Optional pre-built :class:`USMarketClient`. Fresh instance otherwise.
    fred_client:
        Optional pre-built FRED helper. Fresh instance otherwise.
    indices_override:
        Optional mapping in the same schema as ``USMarketClient.get_live_snapshot``
        — when provided, the yfinance fetch is bypassed (used for tests).
    """
    _ = now  # reserved
    if indices_override is not None:
        indices: Optional[Mapping[str, Any]] = indices_override
        source = "live"
    else:
        client = us_client or USMarketClient()
        indices = client.get_live_snapshot()
        source = "live" if indices else "degraded"

    if indices is None:
        indices = {}

    vix_level = _coerce_float(indices.get("vix_level"))
    spx_change_pct = _coerce_float(indices.get("sp500_change_pct"))
    dxy_change_pct = _coerce_float(indices.get("dollar_index_change_pct"))

    risk_regime, regime_reasons = _classify_risk_regime(vix_level, spx_change_pct, dxy_change_pct)
    dxy_pressure, dxy_reason = _classify_dxy_pressure(dxy_change_pct)

    fred = fred_client or _FredClient()
    yield_5d_pct = fred.latest_series_pct_change("DGS10", lookback=6)
    yield_pressure, yield_reason = _classify_yield_pressure(yield_5d_pct)

    reasons = []
    reasons.extend(regime_reasons)
    if dxy_reason:
        reasons.append(dxy_reason)
    if yield_reason:
        reasons.append(yield_reason)

    # IMP-054: Deribit 25δ 옵션 스큐 (graceful degradation)
    options_skew_btc = None
    options_skew_sentiment = None
    try:
        # 싱글톤 사용(Codex S2): 매번 새 client 면 negative 캐시가 호출 간 미유지 →
        # 네트워크 실패 시 재fetch·로그 스팸. bot.py 신호경로와 동일 싱글톤으로 캐시 공유.
        from engine.observe.scanner.deribit_skew_client import get_default_client
        _skew = get_default_client().get_skew("BTC")
        if _skew is not None:
            options_skew_btc = _skew.skew_25d
            options_skew_sentiment = _skew.sentiment
            # 극단 공포(>15) → OFF 레짐 보정 (VIX 미달시에도 경고)
            if _skew.skew_25d > 15 and risk_regime == "ON":
                risk_regime = "NEUTRAL"
                reasons.append(f"options_extreme_fear(skew={_skew.skew_25d:.1f}) → regime↓ON→NEUTRAL")
            elif _skew.skew_25d > 10 and risk_regime == "NEUTRAL":
                reasons.append(f"options_fearful(skew={_skew.skew_25d:.1f})")
    except Exception as _skew_exc:  # noqa: BLE001
        import logging as _log
        _log.getLogger(__name__).debug("[macro_bias] deribit skew failed: %s", _skew_exc)

    return {
        "risk_regime": risk_regime,
        "dxy_pressure": dxy_pressure,
        "yield_pressure": yield_pressure,
        "yield_5d_change_pct": (round(yield_5d_pct, 3) if yield_5d_pct is not None else None),
        "vix_level": vix_level,
        "spx_change_pct": spx_change_pct,
        "dxy_change_pct": dxy_change_pct,
        "options_skew_btc": options_skew_btc,
        "options_skew_sentiment": options_skew_sentiment,
        "reasons": tuple(reasons),
        "source": source,
    }


def _coerce_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    # Reject NaN / inf which can leak from yfinance edge cases.
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


__all__ = ("compute_macro_bias",)
