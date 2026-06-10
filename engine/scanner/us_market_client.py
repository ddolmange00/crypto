"""US market data client: NDX, SPX, VIX, DXY, 10Y yield.

Uses yfinance (Yahoo Finance) which is free and requires no API key.
Falls back gracefully if yfinance is not installed or network is unavailable.

Install: pip install yfinance
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


_YFINANCE_AVAILABLE = False
try:
    import yfinance as yf  # type: ignore
    _YFINANCE_AVAILABLE = True
    # yfinance 는 네트워크 다운로드 실패를 자체 ERROR 로 시끄럽게 로깅한다(Errno 8/54 일시
    # 장애 시 "[ERROR] yfinance: N Failed downloads" 스팸). 우리 코드는 try/except 로 graceful
    # degradation(None 반환)하므로 라이브러리 내부 로그만 CRITICAL 로 억제 — 실 동작 무영향.
    import logging as _logging
    _logging.getLogger("yfinance").setLevel(_logging.CRITICAL)
except ImportError:
    pass

# Yahoo Finance tickers
_TICKERS = {
    "nasdaq": "^NDX",    # Nasdaq 100
    "sp500": "^GSPC",    # S&P 500
    "vix": "^VIX",       # Volatility index
    "dxy": "DX-Y.NYB",  # US Dollar index
    "yield_10y": "^TNX", # 10-year Treasury yield
}

# US market hours.
# NYSE regular session in *local* (America/New_York) time: 09:30 – 16:00.
# Computed via zoneinfo so DST is handled automatically (EDT summer = 13:30–20:00 UTC,
# EST winter = 14:30–21:00 UTC). The UTC constants below are an EST-winter fallback used
# only when zoneinfo/tzdata is unavailable (F-2 fix, 2026-06-11).
_NYSE_OPEN_LOCAL_H = 9
_NYSE_OPEN_LOCAL_M = 30
_NYSE_CLOSE_LOCAL_H = 16
_NYSE_CLOSE_LOCAL_M = 0
# Fallback (EST winter, UTC) — kept for environments without tz database.
_NYSE_OPEN_UTC_H = 14
_NYSE_OPEN_UTC_M = 30
_NYSE_CLOSE_UTC_H = 21
_NYSE_CLOSE_UTC_M = 0

try:
    from zoneinfo import ZoneInfo as _ZoneInfo
    _NY_TZ: Optional["_ZoneInfo"] = _ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - missing tzdata
    _NY_TZ = None


def _classify_session(now: datetime, local: bool) -> str:
    """Pure session classifier. ``now`` is America/New_York-local when ``local`` else UTC.

    Window semantics preserved from the original: regular 09:30–16:00 plus a 4-hour
    pre-market and 4-hour after-hours band; weekends are closed.
    """
    total_minutes = now.hour * 60 + now.minute
    weekday = now.weekday()  # 0=Mon, 6=Sun
    if local:
        open_min = _NYSE_OPEN_LOCAL_H * 60 + _NYSE_OPEN_LOCAL_M     # 570
        close_min = _NYSE_CLOSE_LOCAL_H * 60 + _NYSE_CLOSE_LOCAL_M  # 960
    else:
        open_min = _NYSE_OPEN_UTC_H * 60 + _NYSE_OPEN_UTC_M    # 870
        close_min = _NYSE_CLOSE_UTC_H * 60 + _NYSE_CLOSE_UTC_M  # 1260
    pre_open = open_min - 240    # 4 hours before open = premarket start
    after_end = close_min + 240  # 4 hours after close = after-hours end
    if weekday >= 5:
        return "closed"
    if open_min <= total_minutes < close_min:
        return "regular"
    if pre_open <= total_minutes < open_min:
        return "pre_market"
    if close_min <= total_minutes < after_end:
        return "after_hours"
    return "closed"


class USMarketClient:
    """Fetches US equity index and macro market data via Yahoo Finance.

    Results are cached for cache_ttl_seconds (default 5 minutes) because
    Yahoo Finance has light rate-limiting and indices update every minute.
    """

    def __init__(self, cache_ttl_seconds: int = 300) -> None:
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[str, Tuple[float, Any]] = {}

    def get_indices(self) -> Optional[Dict[str, float]]:
        """Return a dict compatible with MarketSnapshot.us_indices.

        Keys:
            nasdaq_change_pct       — NDX % change from prior close
            sp500_change_pct        — SPX % change from prior close
            vix_change_pct          — VIX % change from prior close
            dollar_index_change_pct — DXY % change from prior close
            ten_year_yield_change_bps — 10Y yield change in basis points
            nasdaq_price            — current NDX price
            sp500_price             — current SPX price
            vix_level               — current VIX level
            market_session          — pre_market | regular | after_hours | closed
        """
        key = "us_indices"
        cached = self._get_cache(key)
        if cached is not None:
            return cached

        if not _YFINANCE_AVAILABLE:
            return None

        result: Dict[str, float] = {}
        try:
            tickers_str = " ".join(_TICKERS.values())
            data = yf.download(
                tickers_str,
                period="2d",
                interval="1d",
                progress=False,
                auto_adjust=True,
            )
            closes = data["Close"] if "Close" in data.columns else data.xs("Close", axis=1, level=0)

            def pct_change(ticker_key: str) -> Optional[float]:
                col = _TICKERS[ticker_key]
                if col not in closes.columns:
                    return None
                series = closes[col].dropna()
                if len(series) < 2:
                    return None
                prev, curr = float(series.iloc[-2]), float(series.iloc[-1])
                if prev == 0:
                    return None
                return (curr - prev) / prev * 100

            def yield_change_bps(ticker_key: str) -> Optional[float]:
                """^TNX is already in percent units (4.50 = 4.50%).
                BPS = (curr - prev) * 100  — direct difference, not pct_change."""
                col = _TICKERS[ticker_key]
                if col not in closes.columns:
                    return None
                series = closes[col].dropna()
                if len(series) < 2:
                    return None
                prev, curr = float(series.iloc[-2]), float(series.iloc[-1])
                return round((curr - prev) * 100, 2)

            def last_price(ticker_key: str) -> Optional[float]:
                col = _TICKERS[ticker_key]
                if col not in closes.columns:
                    return None
                series = closes[col].dropna()
                return float(series.iloc[-1]) if len(series) >= 1 else None

            nasdaq_chg = pct_change("nasdaq")
            sp500_chg = pct_change("sp500")
            vix_chg = pct_change("vix")
            dxy_chg = pct_change("dxy")
            yield_bps = yield_change_bps("yield_10y")
            vix_level = last_price("vix")
            nasdaq_price = last_price("nasdaq")
            sp500_price = last_price("sp500")

            if nasdaq_chg is not None:
                result["nasdaq_change_pct"] = round(nasdaq_chg, 4)
            if sp500_chg is not None:
                result["sp500_change_pct"] = round(sp500_chg, 4)
            if vix_chg is not None:
                result["vix_change_pct"] = round(vix_chg, 4)
            if dxy_chg is not None:
                result["dollar_index_change_pct"] = round(dxy_chg, 4)
            if yield_bps is not None:
                # ^TNX unit: percent (4.50 = 4.50%). BPS = (curr - prev) * 100
                result["ten_year_yield_change_bps"] = yield_bps
            if vix_level is not None:
                result["vix_level"] = round(vix_level, 2)
            if nasdaq_price is not None:
                result["nasdaq_price"] = round(nasdaq_price, 2)
            if sp500_price is not None:
                result["sp500_price"] = round(sp500_price, 2)

            result["market_session"] = self._current_session()

        except Exception:  # noqa: BLE001
            return None

        if not result:
            return None

        self._set_cache(key, result)
        return result

    def get_intraday(self) -> Optional[Dict[str, float]]:
        """Intraday snapshot using 1-minute bars — more current than daily.

        Falls back to get_indices() format. Use during US market hours.
        """
        key = "us_intraday"
        cached = self._get_cache(key)
        if cached is not None:
            return cached

        if not _YFINANCE_AVAILABLE:
            return self.get_indices()

        result: Dict[str, float] = {}
        try:
            tickers_str = " ".join(_TICKERS.values())
            data = yf.download(
                tickers_str,
                period="1d",
                interval="5m",
                progress=False,
                auto_adjust=True,
            )
            closes = data["Close"] if "Close" in data.columns else data.xs("Close", axis=1, level=0)

            def intraday_change(ticker_key: str) -> Optional[float]:
                col = _TICKERS[ticker_key]
                if col not in closes.columns:
                    return None
                series = closes[col].dropna()
                if len(series) < 2:
                    return None
                open_price = float(series.iloc[0])
                curr_price = float(series.iloc[-1])
                if open_price == 0:
                    return None
                return (curr_price - open_price) / open_price * 100

            for key_name in ("nasdaq", "sp500", "vix", "dxy"):
                chg = intraday_change(key_name)
                if chg is not None:
                    field = {
                        "nasdaq": "nasdaq_change_pct",
                        "sp500": "sp500_change_pct",
                        "vix": "vix_change_pct",
                        "dxy": "dollar_index_change_pct",
                    }[key_name]
                    result[field] = round(chg, 4)

            col_10y = _TICKERS["yield_10y"]
            if col_10y in closes.columns:
                s10y = closes[col_10y].dropna()
                if len(s10y) >= 2:
                    # ^TNX unit: percent (4.50 = 4.50%). BPS = (curr - prev) * 100
                    intraday_yield_bps = round(
                        (float(s10y.iloc[-1]) - float(s10y.iloc[0])) * 100, 2
                    )
                    result["ten_year_yield_change_bps"] = intraday_yield_bps

            result["market_session"] = self._current_session()

        except Exception:  # noqa: BLE001
            return self.get_indices()

        if not result:
            return self.get_indices()

        self._set_cache("us_intraday", result)
        return result

    def get_live_snapshot(self) -> Optional[Dict[str, float]]:
        """Use intraday during market hours, daily otherwise."""
        session = self._current_session()
        if session == "regular":
            return self.get_intraday()
        return self.get_indices()

    # ------------------------------------------------------------------
    # Historical daily indices — task #9 / IMP-237 (2/2) backtest parity
    # ------------------------------------------------------------------
    def get_historical_daily(
        self,
        start: str,
        end: str,
        *,
        cache_dir: Optional[Path] = None,
    ) -> Dict[str, Dict[str, float]]:
        """Return ``{YYYY-MM-DD: us_indices-dict}`` for US trading days in [start, end).

        Each value matches the :meth:`get_indices` schema keys consumed by
        ``generate_daily_bias`` §1 — ``nasdaq_change_pct`` / ``sp500_change_pct`` /
        ``vix_change_pct`` / ``vix_level``. Changes are day-over-day (close vs prior
        trading day close), mirroring the live daily ``pct_change`` computation.

        No API key (yfinance, free). Results are disk-cached as JSON keyed by the
        requested ``start_end`` window so backtest re-runs do not refetch.

        ``start`` / ``end`` are ``YYYY-MM-DD`` strings (UTC trading dates). Returns an
        empty dict if yfinance is unavailable or the network fails (graceful — the
        simulator then falls back to neutral regime, exactly like live degradation).
        """
        base = cache_dir or Path("data/us_indices_cache")
        cache_path = base / f"{start}_{end}.json"
        cached = self._read_disk_cache(cache_path)
        if cached is not None:
            return cached

        if not _YFINANCE_AVAILABLE:
            return {}

        # Fetch a small buffer before ``start`` so the first in-range day has a prior
        # close for its pct_change. 10 calendar days covers weekends/holidays.
        try:
            fetch_start = (
                datetime.fromisoformat(start) - timedelta(days=10)
            ).date().isoformat()
        except ValueError:
            fetch_start = start

        result: Dict[str, Dict[str, float]] = {}
        try:
            tickers_str = " ".join(_TICKERS.values())
            data = yf.download(
                tickers_str,
                start=fetch_start,
                end=end,
                interval="1d",
                progress=False,
                auto_adjust=True,
            )
            if data is None or len(data) == 0:
                return {}
            closes = (
                data["Close"]
                if "Close" in data.columns
                else data.xs("Close", axis=1, level=0)
            )

            def _series(ticker_key: str):
                col = _TICKERS[ticker_key]
                if col not in closes.columns:
                    return None
                return closes[col]

            ndx = _series("nasdaq")
            spx = _series("sp500")
            vix = _series("vix")
            dxy = _series("dxy")

            # Iterate chronologically; for each date compute change vs prior valid close.
            index = list(closes.index)
            for pos, ts in enumerate(index):
                date_str = str(ts)[:10]
                if date_str < start:
                    continue

                def _pct(series, p: int) -> Optional[float]:
                    if series is None or p < 1:
                        return None
                    try:
                        curr = float(series.iloc[p])
                        prev = float(series.iloc[p - 1])
                    except (TypeError, ValueError, IndexError):
                        return None
                    if curr != curr or prev != prev or prev == 0:  # NaN/zero guard
                        return None
                    return round((curr - prev) / prev * 100.0, 4)

                def _level(series, p: int) -> Optional[float]:
                    if series is None:
                        return None
                    try:
                        v = float(series.iloc[p])
                    except (TypeError, ValueError, IndexError):
                        return None
                    return round(v, 2) if v == v else None

                day: Dict[str, float] = {}
                v = _pct(ndx, pos)
                if v is not None:
                    day["nasdaq_change_pct"] = v
                v = _pct(spx, pos)
                if v is not None:
                    day["sp500_change_pct"] = v
                v = _pct(vix, pos)
                if v is not None:
                    day["vix_change_pct"] = v
                v = _pct(dxy, pos)
                if v is not None:
                    day["dollar_index_change_pct"] = v
                v = _level(vix, pos)
                if v is not None:
                    day["vix_level"] = v
                v = _level(ndx, pos)
                if v is not None:
                    day["nasdaq_price"] = v
                v = _level(spx, pos)
                if v is not None:
                    day["sp500_price"] = v

                if day:
                    result[date_str] = day

        except Exception:  # noqa: BLE001 — network/parse failure → empty (graceful)
            return {}

        if result:
            self._write_disk_cache(cache_path, result)
        return result

    @staticmethod
    def _read_disk_cache(path: Path) -> Optional[Dict[str, Dict[str, float]]]:
        try:
            if not path.exists():
                return None
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    @staticmethod
    def _write_disk_cache(path: Path, value: Dict[str, Dict[str, float]]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", encoding="utf-8") as f:
                json.dump(value, f)
        except OSError:
            pass

    @staticmethod
    def _current_session() -> str:
        """Classify the current US market session, DST-correct.

        Uses America/New_York local time via zoneinfo (handles EDT/EST automatically).
        Falls back to fixed EST-winter UTC offsets only if the tz database is missing.
        """
        if _NY_TZ is not None:
            return _classify_session(datetime.now(_NY_TZ), local=True)
        return _classify_session(datetime.now(timezone.utc), local=False)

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
