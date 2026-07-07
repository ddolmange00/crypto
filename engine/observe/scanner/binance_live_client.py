"""Binance USD-M Futures public REST client for live market data.

Uses only unauthenticated public endpoints — no API key required.
Implements a 60-second per-symbol/per-endpoint TTL cache to avoid
hammering Binance rate limits during multi-symbol scans.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from engine.observe.scanner.market_data import Candle

logger = logging.getLogger(__name__)

BINANCE_FAPI_BASE = "https://fapi.binance.com"


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


# Stale 임계 (코인은 24/7 → 본장 가드 없이 순수 시간차):
#  - WARN: 5분 (API 폴링 stalled 의심)
#  - BLOCK: 15분 (호출자가 차단/거부 권장)
# 환경변수 override 가능 — `CRYPTO_STALE_PRICE_WARN_SEC` / `CRYPTO_STALE_PRICE_BLOCK_SEC`
def _stale_warn_sec() -> int:
    return _env_int("CRYPTO_STALE_PRICE_WARN_SEC", 300)


def _stale_block_sec() -> int:
    return _env_int("CRYPTO_STALE_PRICE_BLOCK_SEC", 900)


# In-memory response cache LRU cap (entries). The cache key for
# ``get_klines_range`` embeds drifting startTime/endTime, so callers that sweep
# changing windows (rvol_tod_provider D3, post-exit price reconstruction) write
# a stream of distinct keys that are never re-read → never evicted by the
# TTL-on-read path. An LRU cap bounds memory regardless of key churn, while the
# stable-key methods (mark price / candles / funding / OI) keep being refreshed
# on read so they stay resident. Override via ``CRYPTO_LIVE_CACHE_MAX_ENTRIES``.
def _cache_max_entries() -> int:
    return _env_int("CRYPTO_LIVE_CACHE_MAX_ENTRIES", 256)


def ticker_price_v2_enabled() -> bool:
    """Symbol Price Ticker V2 사용 여부(codex S2 2026-06-04). V1(/fapi/v1/ticker/price)은
    Binance deprecated. 실측: /fapi/v2/ticker/price 응답 schema 동일({symbol,price,time}),
    testnet/mainnet 둘 다 200. CRYPTO_TICKER_PRICE_V2=0 으로 V1 즉시 롤백."""
    raw = os.getenv("CRYPTO_TICKER_PRICE_V2", "1")
    return raw.strip().lower() not in ("0", "", "false", "no", "off")


def compute_staleness_meta(
    response_time_ms: Optional[int],
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """API 응답 timestamp (ms) → stale 메타 dict.

    Returns
    -------
    dict with keys:
      - as_of_utc: ISO8601 응답 시각 (없으면 None)
      - now_utc: ISO8601 현재 시각
      - age_seconds: float (응답 ↔ 현재 차이)
      - is_stale: bool (warn 초과)
      - is_blocked: bool (block 초과)
      - warn_threshold_sec / block_threshold_sec
    """
    now = now_utc or datetime.now(timezone.utc)
    age: Optional[float] = None
    as_of: Optional[str] = None
    if response_time_ms is not None:
        try:
            t = float(response_time_ms) / 1000.0
            as_of_dt = datetime.fromtimestamp(t, tz=timezone.utc)
            as_of = as_of_dt.isoformat()
            age = (now - as_of_dt).total_seconds()
        except (TypeError, ValueError, OSError):
            pass
    warn = _stale_warn_sec()
    block = _stale_block_sec()
    # 응답에 timestamp 없으면 stale 판정 불가 → False (호출자 책임)
    is_stale = age is not None and age >= warn
    is_blocked = age is not None and age >= block
    return {
        "as_of_utc": as_of,
        "now_utc": now.isoformat(),
        "age_seconds": age,
        "is_stale": is_stale,
        "is_blocked": is_blocked,
        "warn_threshold_sec": warn,
        "block_threshold_sec": block,
    }

_INTERVAL_MINUTES: Dict[str, int] = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
    "1h": 60, "2h": 120, "4h": 240, "6h": 360, "8h": 480,
    "12h": 720, "1d": 1440, "3d": 4320, "1w": 10080,
}

_DEFAULT_TIMEOUT = 10


# ----------------------------------------------------------------------
# Shared rate-limit governor (F6 — SYSTEM_FLOW_MAP)
# ----------------------------------------------------------------------
# One process runs a parallel scan ThreadPool (market_data.get_snapshots_parallel)
# over 10+ symbols; every worker shares the *same* Binance IP rate budget. On a
# 429 (rate limit) / 418 (IP auto-ban) the exchange escalates to a hard ban if
# clients keep hammering. A single client-scoped cooldown wouldn't help sibling
# workers, so the cooldown lives at *module* scope and is shared by all workers.
#
# Behaviour (kept deliberately simple — no per-request weight budget model):
#   - Before each _get, if a cooldown window is open, sleep until it expires
#     (capped per-call so a worker never blocks indefinitely) then proceed.
#   - On 429/418: honour Retry-After if present, else exponential backoff
#     (base → ×2, capped), open a shared cooldown, WARN once per window.
#   - The 429/418 response itself still returns via the normal failure path
#     (None) — no retry loop here; the caller degrades and retries next tick.
_GOVERNOR_MAX_WAIT_SEC = 10.0        # per-call sleep cap (no infinite wait)
_GOVERNOR_BACKOFF_BASE_SEC = 2.0     # first no-Retry-After cooldown
_GOVERNOR_BACKOFF_CAP_SEC = 60.0     # exponential backoff ceiling

_governor_lock = threading.Lock()
_governor_cooldown_until = 0.0       # time.monotonic() deadline (0 = idle)
_governor_backoff_sec = 0.0          # current no-header backoff level (0 = reset)


def _rate_governor_enabled() -> bool:
    raw = os.getenv("CRYPTO_RATE_GOVERNOR_ENABLED", "1")
    return raw.strip().lower() not in ("0", "", "false", "no", "off")


def _governor_wait() -> None:
    """Block until any open cooldown window expires (per-call cap applied)."""
    with _governor_lock:
        until = _governor_cooldown_until
    remaining = until - time.monotonic()
    if remaining > 0:
        time.sleep(min(remaining, _GOVERNOR_MAX_WAIT_SEC))


def _governor_parse_retry_after(exc: urllib.error.HTTPError) -> Optional[float]:
    """Retry-After header → seconds (float), or None if absent/unparseable.

    Binance sends an integer seconds value. HTTP-date form (RFC 7231) is not
    parsed — it falls back to exponential backoff (None)."""
    headers = getattr(exc, "headers", None)
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    return val


def _governor_note_rate_limit(code: int, retry_after: Optional[float]) -> None:
    """Open (or leave) a shared cooldown after a 429/418. WARN once per window."""
    global _governor_cooldown_until, _governor_backoff_sec
    with _governor_lock:
        now = time.monotonic()
        if _governor_cooldown_until > now:
            # A sibling worker already opened this cooldown window for the same
            # rate-limit burst → don't escalate backoff or re-log (spam guard).
            return
        if retry_after is not None:
            duration = retry_after
        else:
            prev = _governor_backoff_sec
            duration = (
                _GOVERNOR_BACKOFF_BASE_SEC
                if prev <= 0
                else min(prev * 2.0, _GOVERNOR_BACKOFF_CAP_SEC)
            )
            _governor_backoff_sec = duration
        _governor_cooldown_until = now + duration
    logger.warning(
        "Binance rate limit (HTTP %s) — opening shared governor cooldown %.1fs",
        code,
        duration,
    )


def _governor_note_success() -> None:
    """Reset the exponential backoff level after a clean response."""
    global _governor_backoff_sec
    if _governor_backoff_sec:
        with _governor_lock:
            _governor_backoff_sec = 0.0


class BinanceLiveClient:
    """Unauthenticated Binance Futures public data client.

    All methods return empty/None gracefully on network failure so that the
    rest of the pipeline can degrade rather than crash.
    """

    _filter_cache: Dict[str, Dict[str, float]] = {}

    def __init__(
        self,
        cache_ttl_seconds: int = 60,
        cache_max_entries: Optional[int] = None,
    ) -> None:
        self._cache_ttl = cache_ttl_seconds
        if cache_max_entries is None:
            cache_max_entries = _cache_max_entries()
        # Floor at 1 so a stray non-positive override can't disable caching.
        self._cache_max_entries = max(1, int(cache_max_entries))
        self._cache: "OrderedDict[str, Tuple[float, Any]]" = OrderedDict()
        # One client instance is shared across the parallel scan ThreadPool
        # (market_data.get_snapshots_parallel). Guard the compound cache ops
        # (get→move_to_end, set→move_to_end→popitem) so a concurrent eviction
        # can't KeyError between two steps. Network _get() stays OUTSIDE the lock.
        self._cache_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_candles(
        self, symbol: str, interval: str, limit: int = 100
    ) -> List[Candle]:
        key = f"klines:{symbol}:{interval}:{limit}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        params = f"symbol={symbol}&interval={interval}&limit={limit}"
        raw = self._get(f"/fapi/v1/klines?{params}")
        if raw is None:
            return []
        candles = [self._parse_kline(row) for row in raw]
        self._set_cache(key, candles)
        return candles

    def get_klines_range(
        self,
        symbol: str,
        interval: str,
        start_time: int,
        end_time: int,
        limit: int = 500,
    ) -> Optional[List[Candle]]:
        """Historical klines for an explicit ``[start_time, end_time]`` window (epoch ms).

        Unlike :meth:`get_candles` (most-recent ``limit`` only), this passes
        Binance's ``startTime``/``endTime`` params so callers can fetch klines
        for a *past* window — required to reconstruct post-exit price action on
        trades that closed beyond the recent-candle horizon.

        ⚠️ **Raw range fetcher — forming(미완료) 봉을 드롭하지 않는다(의도적).** ``end_time`` 이
        현재봉 openTime 이후면 Binance 가 *진행중 봉*을 마지막 원소로 포함하며, 그 high/low/close 는
        provisional(봉 마감 전까지 변동)이다. **측정/학습 소비자는 forming 봉을 직접 가드해야 한다**
        — 예: ``rvol_tod_provider`` 는 ``candles[-2]``(마지막 closed) 사용, ``analyze_early_exit``
        ``_postexit_drift`` 는 horizon end≤now now-게이팅 + 윈도우를 ``openTime<=ex+H`` 로 바운드.
        (검증 2026-06-10: 현 소비자 전부 가드됨 — 오염 없음.)

        Returns
        -------
        list[Candle] | None
            Parsed candles whose openTime falls inside the window (ascending
            from ``start_time``). Returns ``None`` on a network/HTTP failure so
            the caller can tell a *fetch failure* apart from an *empty range*
            (which returns ``[]``). Does not cache ``None`` (failures).
        """
        st, et, lim = int(start_time), int(end_time), int(limit)
        key = f"klines_range:{symbol}:{interval}:{st}:{et}:{lim}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        params = (
            f"symbol={symbol}&interval={interval}"
            f"&startTime={st}&endTime={et}&limit={lim}"
        )
        raw = self._get(f"/fapi/v1/klines?{params}")
        if not isinstance(raw, list):
            return None  # network/HTTP failure — caller distinguishes from empty []
        candles = [self._parse_kline(row) for row in raw]
        self._set_cache(key, candles)
        return candles

    def get_mark_price(self, symbol: str) -> Optional[float]:
        raw = self._get_premium_index(symbol)
        if raw is None:
            return None
        return float(raw.get("markPrice", 0) or 0)

    def get_last_price(self, symbol: str) -> Optional[float]:
        """최근 체결가 (/fapi/v2/ticker/price, V1 deprecated) — 차트 lastPrice. TP/SL 트리거용.

        testnet markPrice(premiumIndex)가 유동성 얇아 lastPrice 와 괴리/튐 → 차트
        기준가(체결가)로 발화하기 위함(IMP 2026-06-01, 주인님 결정).
        엔드포인트 버전: V2 기본(ticker_price_v2_enabled). 응답 schema 는 V1/V2 동일.
        """
        # codex S3: 캐시 키에 endpoint version 포함 — 플래그 런타임 flip(v2↔v1) 시
        # 직전 버전 캐시값이 TTL 동안 반환되는 롤백 경로 혼선 방지.
        ver = "v2" if ticker_price_v2_enabled() else "v1"
        key = f"lastprice:{ver}:{symbol}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        raw = self._get(f"/fapi/{ver}/ticker/price?symbol={symbol}")
        if raw is None:
            return None
        try:
            price = float(raw.get("price", 0) or 0)
        except (TypeError, ValueError):
            return None
        # codex S1(방어): NaN/Inf(API 가 'NaN'/'Infinity' 문자열 반환 시 float() 통과) 차단 —
        # price<=0 가드는 NaN<=0==False 로 NaN 을 못 거름(0-C NaN 검증 의무).
        if not math.isfinite(price) or price <= 0:
            return None
        self._set_cache(key, price)
        return price

    def get_mark_price_with_meta(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Mark price + stale 메타 (Phase C — 운영 안전성).

        Returns
        -------
        dict with `value`, `is_stale`, `is_blocked`, `as_of_utc`, `age_seconds`
        등. 호출 실패 시 None.

        호출자는 `is_blocked=True` 시 진입 차단 권장.
        코인은 24/7 라 본장 가드 X — 시간 차이만 검증.
        """
        raw = self._get_premium_index(symbol)
        if raw is None:
            return None
        value = float(raw.get("markPrice", 0) or 0)
        ts_ms = raw.get("time")
        meta = compute_staleness_meta(ts_ms)
        return {
            "value": value,
            "symbol": symbol,
            **meta,
        }

    def get_premium_index_with_meta(self, symbol: str) -> Optional[Dict[str, Any]]:
        """premiumIndex 전체 페이로드 + stale 메타.

        funding_rate / markPrice 둘 다 stale 검증 필요 시 사용.
        """
        raw = self._get_premium_index(symbol)
        if raw is None:
            return None
        ts_ms = raw.get("time")
        meta = compute_staleness_meta(ts_ms)
        return {
            "data": raw,
            "symbol": symbol,
            **meta,
        }

    def get_funding_rate(self, symbol: str) -> Optional[float]:
        raw = self._get_premium_index(symbol)
        if raw is None:
            return None
        return float(raw.get("lastFundingRate", 0) or 0)

    def get_basis_pct(self, symbol: str) -> Optional[float]:
        """Perp-spot basis (%) — (markPrice - indexPrice) / indexPrice * 100.

        추가 fetch 0: get_mark_price / get_funding_rate 와 동일한 캐시된
        premiumIndex 페이로드를 재사용한다. ``indexPrice`` = Binance 공식 spot
        index(가중). 단위는 ``basis_monitor.compute_basis`` (``/spot*100``) 및
        ``events.score_crypto_event_risk`` (``>=1.5`` = 1.5%) 와 동일한 percent.
        index 누락/0 또는 페이로드 없음 → None (소비처는 None=중립 처리).
        """
        raw = self._get_premium_index(symbol)
        if raw is None:
            return None
        try:
            mark = float(raw.get("markPrice", 0) or 0)
            index = float(raw.get("indexPrice", 0) or 0)
        except (TypeError, ValueError):
            return None
        # Codex S2: NaN 은 ``index <= 0`` 을 통과(NaN 비교는 모두 False) → 소비 gate 오염.
        # get_last_price(line 205) 와 동일하게 finite 명시 검증.
        if not (math.isfinite(mark) and math.isfinite(index)):
            return None
        if index <= 0:
            return None
        return (mark - index) / index * 100.0

    def _get_premium_index(self, symbol: str) -> Optional[dict]:
        """Fetch /fapi/v1/premiumIndex with single shared cache key.

        codex S2 점검(2026-06-04): /fapi/v2/premiumIndex 는 미존재(실측 HTTP 404) → V1 유지.
        get_mark_price/get_funding_rate 모두 이 경로 공유(markPrice/lastFundingRate).
        """
        key = f"premium:{symbol}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        raw = self._get(f"/fapi/v1/premiumIndex?symbol={symbol}")
        if raw is None:
            return None
        self._set_cache(key, raw)
        return raw

    def get_open_interest(self, symbol: str) -> Optional[float]:
        """Current open interest in coin units."""
        key = f"oi:{symbol}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        raw = self._get(f"/fapi/v1/openInterest?symbol={symbol}")
        if raw is None:
            return None
        oi = float(raw.get("openInterest", 0) or 0)
        self._set_cache(key, oi)
        return oi

    def get_24h_quote_volume(self, symbol: str) -> Optional[float]:
        """24h quote volume (USDT) — ``/fapi/v1/ticker/24hr`` quoteVolume.

        universe_builder 볼륨 필터용. client 캐시·재시도(_get)를 재사용 → universe_builder 의
        직접 urllib fallback 대비 transient fetch 실패(예: 네트워크 블립 중 1심볼 드롭) 감소.
        공개·무인증 GET (마켓데이터 읽기 — CLAUDE.md §2 허용).
        """
        key = f"qv24:{symbol}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        raw = self._get(f"/fapi/v1/ticker/24hr?symbol={symbol}")
        if raw is None:
            return None
        qv = raw.get("quoteVolume")
        if qv is None:
            return None
        try:
            qv = float(qv)
        except (TypeError, ValueError):
            return None
        self._set_cache(key, qv)
        return qv

    def get_open_interest_change_pct(
        self, symbol: str, period: str = "1h"
    ) -> Optional[float]:
        """% change in OI over the specified period from history endpoint.

        Parameters
        ----------
        symbol:
            Trading pair, e.g. ``"BTCUSDT"``.
        period:
            Binance openInterestHist period string.
            Supported: ``5m``, ``15m``, ``30m``, ``1h``, ``2h``, ``4h``,
            ``6h``, ``12h``, ``1d``.  Defaults to ``"1h"``.

        Returns
        -------
        float | None
            % change between the two most recent OI data points for the given
            period, or ``None`` if data is unavailable.
        """
        key = f"oi_chg:{symbol}:{period}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        params = f"symbol={symbol}&period={period}&limit=2"
        raw = self._get(f"/futures/data/openInterestHist?{params}")
        if not raw or len(raw) < 2:
            return None
        prev_oi = float(raw[0].get("sumOpenInterest", 0) or 0)
        curr_oi = float(raw[1].get("sumOpenInterest", 0) or 0)
        if prev_oi == 0:
            return None
        change_pct = (curr_oi - prev_oi) / prev_oi * 100
        self._set_cache(key, change_pct)
        return change_pct

    def get_long_short_ratio(self, symbol: str) -> Optional[float]:
        key = f"lsr:{symbol}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        params = f"symbol={symbol}&period=5m&limit=1"
        raw = self._get(f"/futures/data/globalLongShortAccountRatio?{params}")
        if not raw:
            return None
        ratio = float(raw[0].get("longShortRatio", 0) or 0)
        self._set_cache(key, ratio)
        return ratio

    def get_long_short_ratio_percentile(
        self, symbol: str, current: Optional[float],
        period: str = "5m", limit: int = 288,
    ) -> Optional[float]:
        """현재 globalLongShortAccountRatio 가 *해당 심볼 자신의* 최근 분포에서 몇 percentile(0~100)인지.

        절대 임계(LongShortRatioExtreme 의 2.5/0.4)는 심볼·레짐 blind 라, 군중 LSR 의 baseline 이
        BTC≈1.7 ~ SOL≈3.4 로 크게 다른데도 동일 상수로 '극단'을 판정한다. 실측(2026-06-11):
        BTC 는 max 2.31<2.5 라 영구 미발화, SOL 은 p10>2.5 라 매스캔 발화 → '극단'이 사실상
        '이 심볼이 알트인가'를 잰다(8,032 과발화의 기전). self-relative percentile 은 그 baseline 을
        제거해 '자기 분포 대비 진짜 극단'만 잡기 위한 observe 입력이다.

        limit=288 × period=5m = 최근 24h 롤링 윈도. 표본<30 또는 current 비유한 → None.
        반환: current 이하인 표본 비율 ×100 (높을수록 군중 롱 극단, 낮을수록 군중 숏 극단).
        """
        if current is None or not math.isfinite(current):
            return None
        key = f"lsr_hist:{symbol}:{period}:{limit}"
        cached = self._get_cache(key)
        if cached is not None:
            hist = cached
        else:
            params = f"symbol={symbol}&period={period}&limit={limit}"
            raw = self._get(f"/futures/data/globalLongShortAccountRatio?{params}")
            # fail-soft: 빈 응답·에러 dict(truthy)·malformed row 가 scan path 로 예외 전파 못 하게
            # (Codex S2 2026-06-11). non-list → None, row 파싱 실패 → 해당 row skip.
            if not isinstance(raw, list):
                return None
            hist = []
            for r in raw:
                try:
                    v = float(r.get("longShortRatio", 0) or 0)
                except (AttributeError, TypeError, ValueError):
                    continue
                if math.isfinite(v) and v > 0:
                    hist.append(v)
            self._set_cache(key, hist)
        if len(hist) < 30:
            return None
        below = sum(1 for h in hist if h <= current)
        return round(100.0 * below / len(hist), 1)

    def get_funding_rate_percentile(
        self, symbol: str, current: Optional[float], limit: int = 90,
    ) -> Optional[float]:
        """현재 funding 이 *해당 심볼 자신의* 최근 분포에서 몇 percentile(0~100)인지 (슬라이스 E-3).

        절대 임계(EXTREME 0.3%/8h)는 심볼·레짐 blind(LSR 과 동일 한계, 설계 §6). funding 은 8h마다
        realized → limit=90 ≈ 최근 30일 분포. self-relative percentile = '자기 분포 대비 진짜 극단'.
        공개 무키 GET(/fapi/v1/fundingRate) — 정책 허용(마켓데이터 읽기). fail-soft: non-list/malformed
        → None/skip(scan path 예외전파 차단, LSR percentile 과 동형). funding 은 음수 가능 → v>0 필터 없음.
        표본<30 또는 current 비유한 → None. 반환: current 이하 표본 비율×100(높을수록 자기-극단 양funding=crowded long).
        """
        if current is None or not math.isfinite(current):
            return None
        key = f"funding_hist:{symbol}:{limit}"
        cached = self._get_cache(key)
        if cached is not None:
            hist = cached
        else:
            raw = self._get(f"/fapi/v1/fundingRate?symbol={symbol}&limit={limit}")
            if not isinstance(raw, list):
                return None
            hist = []
            for r in raw:
                # fundingRate 누락/빈값은 *skip*(0 으로 안 넣음 — funding 은 v>0 필터 없어 0 이 분포 오염, Codex S3).
                raw_fr = r.get("fundingRate") if isinstance(r, dict) else None
                if raw_fr in (None, ""):
                    continue
                try:
                    v = float(raw_fr)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(v):
                    hist.append(v)
            self._set_cache(key, hist)
        if len(hist) < 30:
            return None
        below = sum(1 for h in hist if h <= current)
        return round(100.0 * below / len(hist), 1)

    def get_top_trader_long_short_ratio(
        self, symbol: str, period: str = "5m"
    ) -> Optional[float]:
        """A5: **top-trader position** long/short ratio (`topLongShortPositionRatio`).

        globalLongShortAccountRatio(get_long_short_ratio) 는 전체 계정수 기준 — 소액 군중.
        topLongShortPositionRatio 는 **상위 트레이더의 포지션 규모** 기준 = "스마트머니" 노출.
        둘의 괴리(군중 long ↔ 상위 short)가 crowded-positioning/squeeze 셋업의 핵심 신호.

        반환: longShortRatio (>1 = 상위 트레이더 net-long). 데이터 없음/비유한 → None.
        """
        key = f"top_lsr:{symbol}:{period}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        params = f"symbol={symbol}&period={period}&limit=1"
        raw = self._get(f"/futures/data/topLongShortPositionRatio?{params}")
        if not raw:
            return None
        ratio = float(raw[0].get("longShortRatio", 0) or 0)
        if not math.isfinite(ratio) or ratio <= 0:
            return None
        self._set_cache(key, ratio)
        return ratio

    def get_taker_buy_sell_ratio(
        self, symbol: str, period: str = "5m"
    ) -> Optional[float]:
        """A5: 공격적 taker buy/sell 비율 (`takerlongshortRatio`) — CVD proxy.

        buySellRatio = takerBuyVol / takerSellVol. >1 = 능동 매수(시장가 buy) 우세,
        <1 = 능동 매도 우세. 가짜돌파(숏커버 vs 신규매수) 구분·진입 타이밍 컨텍스트.

        반환: buySellRatio (없으면 buyVol/sellVol 로 폴백 산출). 비유한/0분모 → None.
        """
        key = f"taker_bsr:{symbol}:{period}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        params = f"symbol={symbol}&period={period}&limit=1"
        raw = self._get(f"/futures/data/takerlongshortRatio?{params}")
        if not raw:
            return None
        row = raw[0]
        ratio = float(row.get("buySellRatio", 0) or 0)
        if not math.isfinite(ratio) or ratio <= 0:
            # 폴백: buyVol/sellVol 직접 산출(필드명 변동/0 방어).
            buy = float(row.get("buyVol", 0) or 0)
            sell = float(row.get("sellVol", 0) or 0)
            if not math.isfinite(buy) or not math.isfinite(sell) or sell <= 0:
                return None
            ratio = buy / sell
        self._set_cache(key, ratio)
        return ratio

    def get_symbol_filters(self, symbol: str) -> Dict[str, float]:
        """Binance Futures exchangeInfo에서 symbol 필터를 반환한다.

        Returns
        -------
        dict with keys:
            ``step_size``    — LOT_SIZE stepSize (0.0 if unavailable)
            ``min_qty``      — LOT_SIZE minQty   (0.0 if unavailable)
            ``tick_size``    — PRICE_FILTER tickSize (0.0 if unavailable)
            ``min_notional`` — MIN_NOTIONAL notional (0.0 if unavailable)

        결과는 클래스 변수 ``_filter_cache``에 영구 캐싱된다
        (exchangeInfo는 거의 변경되지 않으므로 세션 내 1회 조회로 충분).
        """
        if symbol in BinanceLiveClient._filter_cache:
            return BinanceLiveClient._filter_cache[symbol]

        raw = self._get("/fapi/v1/exchangeInfo")
        result: Dict[str, float] = {
            "step_size": 0.0,
            "min_qty": 0.0,
            "tick_size": 0.0,
            "min_notional": 0.0,
        }
        if not isinstance(raw, dict):
            return result

        symbols_info = raw.get("symbols", [])
        target = next(
            (s for s in symbols_info if s.get("symbol") == symbol),
            None,
        )
        if target is None:
            return result

        for f in target.get("filters", []):
            ft = f.get("filterType", "")
            if ft == "LOT_SIZE":
                try:
                    result["step_size"] = float(f.get("stepSize", 0) or 0)
                    result["min_qty"] = float(f.get("minQty", 0) or 0)
                except (TypeError, ValueError):
                    pass
            elif ft == "PRICE_FILTER":
                try:
                    result["tick_size"] = float(f.get("tickSize", 0) or 0)
                except (TypeError, ValueError):
                    pass
            elif ft == "MIN_NOTIONAL":
                try:
                    result["min_notional"] = float(f.get("notional", 0) or 0)
                except (TypeError, ValueError):
                    pass

        BinanceLiveClient._filter_cache[symbol] = result
        return result

    def get_orderbook(self, symbol: str, limit: int = 20) -> Optional[dict]:
        key = f"book:{symbol}:{limit}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        raw = self._get(f"/fapi/v1/depth?symbol={symbol}&limit={limit}")
        if raw is None:
            return None
        try:
            asks = raw.get("asks", [])
            bids = raw.get("bids", [])
            # Preserve up to `limit` levels (10+ supported) so OBI consumers
            # can configure depth_level independent of legacy [:10] truncation.
            book = {
                "ticker": symbol,
                "ask_prices": [float(row[0]) for row in asks[:limit]],
                "ask_volumes": [float(row[1]) for row in asks[:limit]],
                "bid_prices": [float(row[0]) for row in bids[:limit]],
                "bid_volumes": [float(row[1]) for row in bids[:limit]],
            }
            self._set_cache(key, book)
            return book
        except (IndexError, TypeError, ValueError):
            return None

    def get_recent_trades(
        self, symbol: str, limit: int = 100
    ) -> Optional[List[Dict[str, Any]]]:
        """Return recent public futures trades (key-less).

        Hits ``/fapi/v1/trades?symbol=...&limit=...``. Each trade dict carries
        Binance's ``isBuyerMaker`` flag — when ``False`` the **taker** was the
        buyer (aggressive buy), when ``True`` the taker was the seller
        (aggressive sell). That mapping is what lets us compute the Trade
        Flow Imbalance (TFI).

        Returns ``None`` on network/parse failure so callers can degrade.
        """
        key = f"trades:{symbol}:{limit}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached
        raw = self._get(f"/fapi/v1/trades?symbol={symbol}&limit={limit}")
        if raw is None or not isinstance(raw, list):
            return None
        try:
            trades: List[Dict[str, Any]] = []
            for row in raw:
                trades.append({
                    "price": float(row["price"]),
                    "qty": float(row["qty"]),
                    "quote_qty": float(row.get("quoteQty", 0.0) or 0.0),
                    "time": int(row.get("time", 0) or 0),
                    "is_buyer_maker": bool(row.get("isBuyerMaker", False)),
                })
            self._set_cache(key, trades)
            return trades
        except (KeyError, TypeError, ValueError):
            return None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _parse_kline(self, row: list) -> Candle:
        ts_ms = int(row[0])
        return Candle(
            timestamp=datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc),
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
        )

    def _get(self, path: str) -> Any:
        url = f"{BINANCE_FAPI_BASE}{path}"
        governor = _rate_governor_enabled()
        if governor:
            _governor_wait()
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "CryptoProject/1.0"},
            )
            with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT) as resp:
                data = json.loads(resp.read().decode())
            if governor:
                _governor_note_success()
            return data
        except urllib.error.HTTPError as exc:
            # HTTPError is a subclass of URLError → must precede it. 429 (rate
            # limit) / 418 (IP ban) open the shared cooldown; every other HTTP
            # status keeps the legacy behaviour (return None, caller degrades).
            if governor and exc.code in (429, 418):
                _governor_note_rate_limit(exc.code, _governor_parse_retry_after(exc))
            return None
        except (urllib.error.URLError, json.JSONDecodeError, OSError):
            return None

    def _get_cache(self, key: str) -> Any:
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            ts, value = entry
            if time.monotonic() - ts > self._cache_ttl:
                del self._cache[key]
                return None
            # LRU: a hit is "recently used" → move to the end so frequently-read
            # stable keys aren't evicted by a churn of one-shot klines_range keys.
            self._cache.move_to_end(key)
            return value

    def _set_cache(self, key: str, value: Any) -> None:
        with self._cache_lock:
            self._cache[key] = (time.monotonic(), value)
            # On an update of an existing key OrderedDict keeps its old slot —
            # force the just-written entry to the most-recent end before evicting.
            self._cache.move_to_end(key)
            # LRU cap: drop the oldest (front) entries until within the bound.
            while len(self._cache) > self._cache_max_entries:
                self._cache.popitem(last=False)
