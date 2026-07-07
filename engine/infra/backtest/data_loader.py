"""Binance Futures OHLCV downloader with local JSONL cache.

Public API: load_candles(symbol, interval, years=5) -> List[Candle]

Cache path: data/backtest_cache/{symbol}_{interval}.jsonl
Each line is a JSON object representing one Candle.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from engine.observe.scanner.market_data import Candle
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical

logger = logging.getLogger(__name__)

_BASE_URL = "https://fapi.binance.com/fapi/v1/klines"
_CACHE_DIR = PROJECT_ROOT / "data" / "backtest_cache"
_LIMIT = 1500
_RETRY_COUNT = 3
_RETRY_DELAY = 2.0  # seconds

_VALID_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d", "1w"}

# Interval → milliseconds per candle
_INTERVAL_MS: dict[str, int] = {
    "1m":   60_000,
    "3m":   180_000,
    "5m":   300_000,
    "15m":  900_000,
    "30m":  1_800_000,
    "1h":   3_600_000,
    "2h":   7_200_000,
    "4h":   14_400_000,
    "1d":   86_400_000,
    "1w":   604_800_000,
}


def _env_truthy(name: str) -> bool:
    return str(os.getenv(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def _cache_path(symbol: str, interval: str) -> Path:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return _CACHE_DIR / f"{symbol}_{interval}.jsonl"


def _candle_from_json(obj: dict) -> Candle:
    ts_ms = obj["t"]
    ts = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
    return Candle(
        timestamp=ts,
        open=float(obj["o"]),
        high=float(obj["h"]),
        low=float(obj["l"]),
        close=float(obj["c"]),
        volume=float(obj["v"]),
    )


def _candle_to_json(candle: Candle) -> dict:
    return {
        "t": int(candle.timestamp.timestamp() * 1000),
        "o": candle.open,
        "h": candle.high,
        "l": candle.low,
        "c": candle.close,
        "v": candle.volume,
    }


def _fetch_klines(
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
) -> list:
    """Fetch one page of klines from Binance. Returns raw list-of-lists."""
    params = {
        "symbol": symbol,
        "interval": interval,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": _LIMIT,
    }
    url = _BASE_URL + "?" + urllib.parse.urlencode(params)

    for attempt in range(1, _RETRY_COUNT + 1):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = json.loads(resp.read().decode())
                return data
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
            logger.warning("Binance klines fetch failed (attempt %d/%d): %s", attempt, _RETRY_COUNT, exc)
            if attempt < _RETRY_COUNT:
                time.sleep(_RETRY_DELAY)
    raise RuntimeError(
        f"Failed to fetch klines for {symbol}/{interval} after {_RETRY_COUNT} retries"
    )


def _download_candles(symbol: str, interval: str, start_ms: int, end_ms: int) -> List[Candle]:
    """Download all candles via paginated Binance API calls."""
    interval_ms = _INTERVAL_MS[interval]
    all_candles: List[Candle] = []
    cursor = start_ms

    logger.info("Downloading %s/%s from %s to %s", symbol, interval,
                datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d"),
                datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d"))

    while cursor < end_ms:
        page_end = min(cursor + _LIMIT * interval_ms - 1, end_ms)
        raw = _fetch_klines(symbol, interval, cursor, page_end)
        if not raw:
            break

        for row in raw:
            # Binance kline row: [open_time, open, high, low, close, volume, close_time, ...]
            open_time_ms = int(row[0])
            ts = datetime.fromtimestamp(open_time_ms / 1000.0, tz=timezone.utc)
            candle = Candle(
                timestamp=ts,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
            all_candles.append(candle)

        last_open_time_ms = int(raw[-1][0])
        cursor = last_open_time_ms + interval_ms

        if len(raw) < _LIMIT:
            break

        logger.debug("Downloaded %d candles so far (cursor=%s)", len(all_candles),
                     datetime.fromtimestamp(cursor / 1000, tz=timezone.utc).strftime("%Y-%m-%d"))

    logger.info("Download complete: %d candles for %s/%s", len(all_candles), symbol, interval)
    return all_candles


def _save_cache(path: Path, candles: List[Candle]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for candle in candles:
            f.write(json.dumps(_candle_to_json(candle)) + "\n")
    logger.info("Saved %d candles to cache: %s", len(candles), path)


def _load_cache(path: Path) -> List[Candle]:
    candles: List[Candle] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            candles.append(_candle_from_json(obj))
    logger.info("Loaded %d candles from cache: %s", len(candles), path)
    return candles


def _cache_is_valid(path: Path, required_start_ms: int) -> bool:
    """Cache is valid if it exists and its first candle covers required_start_ms."""
    if not path.exists() or path.stat().st_size == 0:
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            first_line = f.readline().strip()
        if not first_line:
            return False
        obj = json.loads(first_line)
        first_ts_ms = int(obj["t"])
        return first_ts_ms <= required_start_ms
    except (json.JSONDecodeError, KeyError, OSError):
        return False


def _drop_forming_tail(candles: List[Candle], interval: str) -> List[Candle]:
    """IMP-250 parity: 마지막 미완성(forming) 봉 제거 — 라이브 scanner(`_closed_candles`)와 동일.

    Binance klines 는 endTime=now 시 진행 중(미마감) 봉을 마지막 원소로 반환한다. 그 봉의
    close 는 비확정인데 백테가 candles[-1] 을 확정봉처럼 소비하면 비확정 종가 lookahead 가
    되고(§6: 학습루프 param_optimizer→engine_params→live 오염 경계), 라이브(forming drop, IMP-250)
    와도 parity 가 깨진다. open_time + interval > now → 아직 닫히지 않은 봉 → drop.
    """
    if not candles:
        return candles
    interval_ms = _INTERVAL_MS[interval]
    now_ms = int(time.time() * 1000)
    last_open_ms = int(candles[-1].timestamp.timestamp() * 1000)
    if last_open_ms + interval_ms > now_ms:
        return candles[:-1]
    return candles


def load_candles(symbol: str, interval: str, years: int = 5) -> List[Candle]:
    """Load OHLCV candles for the given symbol and interval.

    Uses local JSONL cache when available and sufficient; otherwise downloads
    from Binance Futures public API with pagination and 3-retry logic.

    Args:
        symbol:   e.g. "BTCUSDT"
        interval: one of 1m, 5m, 15m, 30m, 1h, 4h, 1d
        years:    how many years of history to fetch (default 5)

    Returns:
        Sorted list of Candle objects.
    """
    symbol = symbol.upper()
    if interval not in _INTERVAL_MS:
        raise ValueError(f"Unsupported interval '{interval}'. Valid: {sorted(_INTERVAL_MS)}")

    now_ms = int(time.time() * 1000)
    start_ms = now_ms - years * 365 * 24 * 3600 * 1000
    end_ms = now_ms

    path = _cache_path(symbol, interval)

    if _cache_is_valid(path, start_ms):
        logger.info("Cache hit: %s — loading from disk", path)
        candles = _load_cache(path)
        # Filter to the requested window (cache might cover more data)
        candles = [c for c in candles if int(c.timestamp.timestamp() * 1000) >= start_ms]
        # legacy 캐시에 forming tail 이 저장돼 있을 수 있어 load 시에도 방어(IMP-250 parity)
        return _drop_forming_tail(sorted(candles, key=lambda c: c.timestamp), interval)

    if _env_truthy("CRYPTO_BACKTEST_LOCAL_CACHE_ONLY"):
        raise RuntimeError(
            "Backtest local-cache-only mode blocked Binance kline fetch for "
            f"{symbol}/{interval}; missing or stale cache: {path}"
        )

    logger.info("Cache miss or stale: downloading %s/%s (%d years)", symbol, interval, years)
    candles = _download_candles(symbol, interval, start_ms, end_ms)
    # forming(미완성) tail 제거 후 저장 → 캐시에 비확정봉이 들어가지 않게(IMP-250 parity, §6)
    candles = _drop_forming_tail(sorted(candles, key=lambda c: c.timestamp), interval)

    if candles:
        _save_cache(path, candles)

    return candles
