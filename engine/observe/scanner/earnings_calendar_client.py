"""Earnings calendar client for mega-cap tech stocks.

Uses yfinance (free, no key required) to fetch upcoming and recent earnings
for the mega-cap stocks most likely to move crypto markets:
NVDA, AAPL, MSFT, META, GOOGL, AMZN, TSLA

Returns events in the format expected by engine.observe.analysis.market_bias.earnings_bias:
    {
        "ticker": str,
        "tier": "mega_tech",
        "direction": "risk_on" | "risk_off" | "",
        "sentiment": float,        # -1.0 to 1.0
        "minutes_to_release": float,
        "timestamp": str,          # ISO-8601
        "surprise_pct": float,     # EPS surprise %
        "ttl_minutes": int,
    }
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

_YFINANCE_AVAILABLE = False
try:
    import yfinance as yf  # type: ignore
    _YFINANCE_AVAILABLE = True
except ImportError:
    pass

MEGA_TECH_TICKERS = ["NVDA", "AAPL", "MSFT", "META", "GOOGL", "AMZN", "TSLA"]

# Estimated standard trading day open (13:30 UTC = 9:30 AM ET)
_EARNINGS_RELEASE_HOUR_UTC = 13  # approximate for BMO releases
_AFTER_CLOSE_HOUR_UTC = 20       # 4:00 PM ET = after close releases


class EarningsCalendarClient:
    """Fetches upcoming and recent earnings events via Yahoo Finance.

    Cache TTL is 1 hour since earnings dates rarely change intraday.
    """

    def __init__(self, cache_ttl_seconds: int = 3600) -> None:
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[str, Tuple[float, Any]] = {}

    def get_earnings_events(
        self,
        tickers: Optional[List[str]] = None,
        lookahead_days: int = 3,
    ) -> List[Dict[str, Any]]:
        """Return upcoming and recent earnings events.

        Args:
            tickers: list of tickers to check. Defaults to MEGA_TECH_TICKERS.
            lookahead_days: how many days ahead to look.
        """
        if not _YFINANCE_AVAILABLE:
            return []

        watch_list = tickers or MEGA_TECH_TICKERS
        key = f"earnings:{','.join(watch_list)}:{lookahead_days}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached

        events: List[Dict[str, Any]] = []
        now = datetime.now(timezone.utc)

        for ticker in watch_list:
            try:
                event = self._fetch_ticker_earnings(ticker, now, lookahead_days)
                if event:
                    events.append(event)
            except Exception:  # noqa: BLE001
                continue

        self._set_cache(key, events)
        return events

    # ------------------------------------------------------------------
    # Per-ticker
    # ------------------------------------------------------------------

    def _fetch_ticker_earnings(
        self, ticker: str, now: datetime, lookahead_days: int
    ) -> Optional[Dict[str, Any]]:
        stock = yf.Ticker(ticker)
        calendar = stock.calendar
        if not calendar:
            return None

        # calendar is a dict with "Earnings Date" key (list of datetimes or similar)
        earnings_dates = calendar.get("Earnings Date") or []
        if not earnings_dates:
            return None

        # Take the first (nearest) upcoming date
        earnings_dt = _parse_earnings_date(earnings_dates[0])
        if earnings_dt is None:
            return None

        delta_minutes = (earnings_dt - now).total_seconds() / 60
        window = lookahead_days * 24 * 60
        # Include if within lookahead OR released in last 24h
        if not (-24 * 60 <= delta_minutes <= window):
            return None

        # Try to get EPS surprise from financials
        surprise_pct, direction, sentiment = self._get_eps_surprise(stock, delta_minutes)

        return {
            "ticker": ticker,
            "tier": "mega_tech",
            "direction": direction,
            "sentiment": sentiment,
            "minutes_to_release": round(delta_minutes, 1),
            "timestamp": earnings_dt.isoformat(),
            "surprise_pct": surprise_pct,
            "ttl_minutes": 24 * 60 if ticker == "NVDA" else 12 * 60,
        }

    def _get_eps_surprise(
        self, stock: Any, minutes_to_release: float
    ) -> Tuple[float, str, float]:
        """Return (surprise_pct, direction, sentiment).

        If earnings haven't happened yet, returns neutral.
        If earnings just happened (negative minutes), tries to compute surprise.
        """
        if minutes_to_release > -30:
            # Pre-release: no surprise yet, mark as pending
            return 0.0, "", 0.0

        try:
            financials = stock.earnings_history
            if financials is None or len(financials) == 0:
                return 0.0, "", 0.0
            latest = financials.iloc[0]
            eps_estimate = float(latest.get("epsEstimate") or 0)
            eps_actual = float(latest.get("epsActual") or 0)
            if eps_estimate == 0:
                return 0.0, "", 0.0
            surprise_pct = (eps_actual - eps_estimate) / abs(eps_estimate) * 100
            if surprise_pct >= 5:
                return round(surprise_pct, 2), "risk_on", min(1.0, surprise_pct / 20)
            elif surprise_pct <= -5:
                return round(surprise_pct, 2), "risk_off", max(-1.0, surprise_pct / 20)
            return round(surprise_pct, 2), "", surprise_pct / 20
        except Exception:  # noqa: BLE001
            return 0.0, "", 0.0

    # ------------------------------------------------------------------
    # Cache
    # ------------------------------------------------------------------

    def _get_cache(self, key: str) -> Any:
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


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _parse_earnings_date(raw: Any) -> Optional[datetime]:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    try:
        import pandas as pd  # type: ignore
        if hasattr(raw, "to_pydatetime"):
            dt = raw.to_pydatetime()
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        if pd.isna(raw):
            return None
    except ImportError:
        pass
    if isinstance(raw, str):
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None
