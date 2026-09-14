"""Pure parsing adapter: Binance USD-M public GET payloads -> Observed core fields.

Response schemas verified against the legacy parser and a live public probe
(2026-07-18, unauthenticated GET — allowed market-data read):

- ``/fapi/v1/premiumIndex`` -> object with ``markPrice``/``lastFundingRate``/
  ``time`` ms (trade/observe/scanner/binance_live_client.py:310,383,355).
- ``/fapi/v1/openInterest`` -> object with ``openInterest``/``time`` ms
  (binance_live_client.py:435; ``time`` key confirmed by probe).
- ``/futures/data/globalLongShortAccountRatio`` -> ascending array, rows carry
  ``longShortRatio``/``timestamp`` ms (binance_live_client.py:491-492,508;
  trade/observe/analysis/baseline_warmstart.py:48-49).
- ``/futures/data/takerlongshortRatio`` -> ascending array, rows carry
  ``buySellRatio``/``timestamp`` ms (binance_live_client.py:633-644;
  tests/test_binance_positioning_data.py:5,17-18).
- ``/futures/data/topLongShortAccountRatio`` remains a parser/replay identifier
  for historical archives. The live ``positioning_fields`` request plan does
  not issue this separate leg.

Requests are built exclusively through the allowlist SSOT
(:class:`auto_trade.storage.market_data.PublicMarketDataRequestBuilder`) and
executed by an injected transport — this module performs no network I/O.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Callable, List, Mapping, Optional, Sequence, Tuple

from auto_trade.storage.market_data import PublicMarketDataRequestBuilder
from auto_trade.market_data.health import FUTURE_SKEW_TOLERANCE_SECONDS
from auto_trade.market_data.models import (
    BookLevel,
    CandleBar,
    FundingSettlementFact,
    FundingScheduleFact,
    OrderBookSnapshot,
    PublicAggregateTrade,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed, ReceptionStatus
from auto_trade.market_data.robust_stats import (
    robust_zscore as _robust_zscore,
)
from auto_trade.market_data.sources.base import (
    COOLDOWN_STATUS_CODES,
    CooldownRequired,
    PublicRestTransport,
    TransportResponse,
    parse_retry_after,
)


# Source/field-name constants live in the transport-free ``observe/source_fields.py`` (2026-08-01
# 분리 — weapon manifests가 transport 모듈을 import하지 않고 이름 상수를 쓰기 위함). Re-imported
# here so every producer-side reference below stays byte-identical.
from auto_trade.market_data.source_fields import (  # noqa: F401 — re-export for compat
    CORE_FIELD_NAMES,
    CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
    CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    PRODUCER_TO_SNAPSHOT_FIELD,
    SOURCE_NAME,
    TOP_LONG_SHORT_RATIO_FIELD,
)

logger = logging.getLogger(__name__)

PREMIUM_INDEX_PATH = "/fapi/v1/premiumIndex"
FUNDING_RATE_HISTORY_PATH = "/fapi/v1/fundingRate"
FUNDING_RATE_INFO_PATH = "/fapi/v1/fundingInfo"
OPEN_INTEREST_PATH = "/fapi/v1/openInterest"
KLINES_PATH = "/fapi/v1/klines"
BOOK_TICKER_PATH = "/fapi/v1/ticker/bookTicker"
DEPTH_PATH = "/fapi/v1/depth"
AGG_TRADES_PATH = "/fapi/v1/aggTrades"
#: Binance 공식 상한(기본 500) — collector 는 backlog 시 다음 poll 에서 pagination 을 잇는다.
AGG_TRADES_MAX_LIMIT = 1000
GLOBAL_LSR_PATH = "/futures/data/globalLongShortAccountRatio"
TOP_LSR_PATH = "/futures/data/topLongShortPositionRatio"
# Top-trader ACCOUNT ratio: same wire shape as the two paths above, different unit
# (accounts, not notional). It is the leg that makes the divergence unit-coherent with
# the crowd account ratio (D-3) — see ``positioning_fields``.
# Historical archive/replay identifier only. ``positioning_fields`` deliberately does
# not request this separate live leg; replay transport still needs the stable path key.
#: Historical open-interest series (period buckets). Already on the public allowlist
#: (``infra/market_data.py``); this is the BOT-side producer for it — the desk had been
#: fetching it directly, so the bot could not see its own OI history at all.
OPEN_INTEREST_HIST_PATH = "/futures/data/openInterestHist"
TOP_ACCOUNT_LSR_PATH = "/futures/data/topLongShortAccountRatio"
TAKER_RATIO_PATH = "/futures/data/takerlongshortRatio"

# ── LSR-type non-registration contract (lock: tests/auto_trade/market_data/
# test_lsr_requirement_contract.py) ──────────────────────────────────────────
# These positioning ratios (and the derived divergence pair) are point-in-time
# 5-minute-bucket snapshots: their event_time lags the capture clock by up to one
# bucket (~5m). The builder derives the coherent watermark from the *required*
# fields' event_times (builder.py:91-98) and truncates every candle newer than that
# watermark (builder.py:99-102). Registering any of these as a required builder
# ``FieldRequirement`` would therefore (1) drag the watermark back to the stale
# bucket time, (2) evict every fresher candle from the snapshot, and (3) under a
# realistic transport-age contract grade the field STALE -> UNUSABLE
# (health.py:93-116), blocking *every* weapon on one laggy ratio. Even an optional
# (required=False) registration still propagates a stale bucket into
# DataHealthState.PARTIAL. Freshness for these fields is instead owned by the
# consuming weapon's StrategyFieldRequirement (strategy/requirements.py:48-66) —
# they must never be builder requirements.
#
# Deferred (slice-30 safety review, accepted): an *assembly-time* assert that the
# weapon-owned set is never wired as a builder FieldRequirement is an I-2 call-site
# obligation (the requirement wiring lives there, not in this producer). This
# documented constant plus its lock regression test
# (tests/auto_trade/market_data/test_lsr_requirement_contract.py) are the valid anchor
# for the contract until that call site exists.
WEAPON_OWNED_FRESHNESS_FIELDS = (
    "long_short_ratio",
    "taker_buy_sell_ratio",
    TOP_LONG_SHORT_RATIO_FIELD,
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
)

# Binance USD-M kline row layout (index -> field). Indices 0..5 are the required core;
# the wire closeTime (index 6 = openTime + interval - 1ms) is intentionally NOT trusted
# (see klines_to_candles); indices 7..10 are the per-bar order-flow aggregates the same
# response already carries (verified against a live public GET probe, BTCUSDT 1m
# 2026-07-26: quote volume = volume * price and taker buy quote = taker buy base *
# price); index 11 is documented "ignore".
# https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Kline-Candlestick-Data
_KLINE_OPEN_TIME = 0
_KLINE_OPEN = 1
_KLINE_HIGH = 2
_KLINE_LOW = 3
_KLINE_CLOSE = 4
_KLINE_VOLUME = 5
_KLINE_MIN_FIELDS = 6
_KLINE_QUOTE_VOLUME = 7
_KLINE_TRADE_COUNT = 8
_KLINE_TAKER_BUY_VOLUME = 9
_KLINE_TAKER_BUY_QUOTE_VOLUME = 10
_KLINE_PRICE_FIELDS = (
    ("open", _KLINE_OPEN),
    ("high", _KLINE_HIGH),
    ("low", _KLINE_LOW),
    ("close", _KLINE_CLOSE),
)

_PREMIUM_FIELD_KEYS = (
    ("mark_price", "markPrice"),
    ("funding_rate", "lastFundingRate"),
    # basis 축(2026-08-02 대표님 방향 데이터 확장): 같은 응답이 이미 싣고 오는 현물 지수가를
    # 그대로 필드로 승격 — 추가 요청 0. basis = (mark − index) / index 는 소비자가 계산한다
    # (콘탱고=과열 롱 크라우딩 / 백워데이션=공포). 리플레이 transport 는 이 키의 역사 소스가
    # 없어 생략하는데(transport.py:542 주석), 필드 게이트가 부재를 자연 처리한다(요건 미선언).
    ("index_price", "indexPrice"),
)
# Top-of-book wire keys for /fapi/v1/ticker/bookTicker (single-symbol object):
# string bidPrice/bidQty/askPrice/askQty plus a ms ``time`` (Binance USD-M docs).
_BOOK_TICKER_FIELD_KEYS = (
    ("bid_price", "bidPrice"),
    ("bid_quantity", "bidQty"),
    ("ask_price", "askPrice"),
    ("ask_quantity", "askQty"),
)
# Legacy default sampling window for both positioning-ratio endpoints
# (binance_live_client.py:504,632).
_DEFAULT_RATIO_PERIOD = "5m"
# The robust z-score / median helpers (``_robust_zscore`` / ``_median_sorted`` / ``_MAD_TO_SIGMA``)
# now live in ``observe/robust_stats.py`` (the single z SSOT, shared with the 42i-h flow reader) and
# are imported above under their historical private names so the parity test keeps importing them.
# Divergence rolling window: 288 buckets x ~5m ~= 24h, the legacy rolling baseline
# maxlen (trade/observe/analysis/divergence_baseline.py:42-44). A single GET with
# limit=288 fetches the whole window (30-day retention, 500-limit headroom).
_DIVERGENCE_HISTORY_LIMIT = 288
# Historical kline RANGE fetch bounds (``klines_range``). Structural constants, not tuning dials:
# 1000 is the venue's documented max rows per klines response, and 5 pages caps ONE range read at
# 5000 bars (M3 ≈ 10 days) so a pathological request can never fan out into an unbounded request
# storm against the public endpoint. A range wider than the cap fails closed (see the method) —
# never a silently truncated series, which a caller would read as "the market printed nothing there".
_KLINES_RANGE_PAGE_LIMIT = 1000
_KLINES_RANGE_MAX_PAGES = 5
# fundingInfo is a parameterless, all-symbol response. A valid snapshot is shared for five
# minutes; failures are retried after fifteen seconds so an outage is not amplified by the
# concurrent symbol fan-out but recovery is not hidden for a full success window.
_FUNDING_INFO_SUCCESS_TTL_SECONDS = 300.0
_FUNDING_INFO_FAILURE_TTL_SECONDS = 15.0
_FUNDING_INFO_SOURCE_HEADER = "x-auto-trade-funding-info-source"
AGG_TRADES_SOURCE_HEADER = "x-auto-trade-agg-trades-source"
# Minimum finite baseline sample size before a robust z is trustworthy — the
# legacy divergence_zscore default (positioning.py:115). Below it the pair drops.
_DIVERGENCE_MIN_SAMPLES = 20
# Mirrors the public-stream symbol shape enforced by the allowlist SSOT
# (auto_trade/storage/market_data.py:39 ``_SYMBOL``) so malformed symbols fail
# loudly here instead of travelling to the wire as a query parameter.
_SYMBOL_FORMAT = re.compile(r"^[A-Z0-9]{5,20}$")
# Documented sampling-window vocabulary for the /futures/data/* ratio endpoints
# (Binance USD-M "Long/Short Ratio" / "Taker Buy/Sell Volume" docs).
_RATIO_PERIODS = frozenset({"5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"})
# A real Binance ms epoch is >= exchange launch (2017 ≈ 1.5e12 ms). Any value
# below 1e12 (2001-09-09 as ms) cannot be a legitimate ms timestamp — it is a
# seconds-scale epoch (< 1e11 until year ~5138) or garbage. Trusting it as ms
# would decode to ~1970 and masquerade downstream as STALE instead of INVALID.
_EPOCH_MS_LOWER_BOUND = 1_000_000_000_000.0
# Domain lower bounds (O2 review, lead-approved): non-positive price/ratio and
# negative open interest are physically impossible payloads -> INVALID at the
# producer. ``funding_rate`` is intentionally absent — negative funding is a
# normal market state (finiteness is already enforced by ``_parse_finite``).
# Value = (minimum, inclusive): inclusive=True allows the bound itself (>=).
_FIELD_DOMAIN_MIN: Mapping[str, Tuple[float, bool]] = {
    "mark_price": (0.0, False),
    "index_price": (0.0, False),
    "open_interest": (0.0, True),
    "long_short_ratio": (0.0, False),
    "top_long_short_ratio": (0.0, False),
    "taker_buy_sell_ratio": (0.0, False),
}


def _parse_epoch_ms(raw: object) -> Tuple[Optional[datetime], Tuple[str, ...]]:
    """Millisecond epoch -> aware UTC datetime; failures yield (None, reason)."""
    if raw is None:
        return None, ("missing_source_timestamp",)
    if isinstance(raw, bool):
        return None, ("invalid_source_timestamp",)
    try:
        ms = float(raw)
    except (TypeError, ValueError):
        return None, ("invalid_source_timestamp",)
    if not math.isfinite(ms) or ms <= 0:
        return None, ("invalid_source_timestamp",)
    if ms < _EPOCH_MS_LOWER_BOUND:
        return None, ("non_millisecond_source_timestamp",)
    try:
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc), ()
    except (OverflowError, OSError, ValueError):
        # A finite but absurd ms (e.g. 1.78e18 -> year ~5.6e7) overflows the
        # platform's time conversion. Grade it INVALID (fail-closed) instead of
        # letting an unhandled OverflowError/OSError escape the grading contract;
        # klines_to_candles then normalizes the (None, reason) to its ValueError
        # fail-closed contract, so no unmarshalled overflow leaks out of either path.
        return None, ("invalid_source_timestamp",)


def _violates_domain(name: str, value: float) -> bool:
    bound = _FIELD_DOMAIN_MIN.get(name)
    if bound is None:
        return False
    minimum, inclusive = bound
    return value < minimum if inclusive else value <= minimum


def _validate_symbol(symbol: str) -> None:
    if not _SYMBOL_FORMAT.fullmatch(symbol):
        raise ValueError(f"invalid symbol format: {symbol!r}")


def _validate_period(period: str) -> None:
    if period not in _RATIO_PERIODS:
        raise ValueError(f"invalid ratio period: {period!r}")


def _parse_finite(raw: object) -> Optional[float]:
    """Numeric string/number -> finite float; NaN/Inf/garbage -> None (never 0.0)."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


def _log_divergence(crowd: Optional[float], top: Optional[float]) -> Optional[float]:
    """Crowd<->smart-money log divergence = ln(crowd/top); None on non-finite or
    non-positive inputs. Verbatim port of positioning.py:33-48 compute_divergence
    (ln(a)-ln(b) form avoids dividing before the log — no overflow/underflow)."""
    if crowd is None or top is None:
        return None
    if not (math.isfinite(crowd) and math.isfinite(top)):
        return None
    if crowd <= 0.0 or top <= 0.0:
        return None
    return math.log(crowd) - math.log(top)


def _aligned_divergences(
    crowd_rows: Sequence[Tuple[datetime, float]],
    top_rows: Sequence[Tuple[datetime, float]],
) -> List[Tuple[datetime, float]]:
    """Timestamp-aligned ln(crowd/top) series, ascending by bucket time.

    Matches the legacy warmstart alignment (baseline_warmstart.py:56-79): join the
    crowd and top ratio series on the exact bucket timestamp and take the
    ln-divergence per common bucket. Wire order is untrusted, so the result is
    sorted by timestamp — ``rows[-1]`` is the newest bucket (current) and
    ``rows[:-1]`` is the strictly-past baseline (legacy "z-score before record"
    lookahead ordering reproduced statelessly).
    """
    crowd_by_time = dict(crowd_rows)
    top_by_time = dict(top_rows)
    aligned: List[Tuple[datetime, float]] = []
    for event_time in crowd_by_time.keys() & top_by_time.keys():
        divergence = _log_divergence(crowd_by_time[event_time], top_by_time[event_time])
        if divergence is not None:
            aligned.append((event_time, divergence))
    aligned.sort(key=lambda item: item[0])
    return aligned


def _optional_non_negative(row: Sequence[object], index: int) -> Optional[float]:
    """Row cell -> finite non-negative float, or ``None`` when absent/unusable.

    Used only for the additive flow block: a short row (index absent), a non-finite
    or non-numeric cell, or a negative aggregate yields explicit absence for that one
    field instead of a raise. The required core fields keep their fail-closed contract.
    """
    if index >= len(row):
        return None
    value = _parse_finite(row[index])
    if value is None or value < 0:
        return None
    return value


def _kline_flow_fields(row: Sequence[object], *, volume: float) -> dict[str, object]:
    """Additive per-bar order-flow kwargs (wire indices 7..10) for :class:`CandleBar`.

    Non-fatal by design (the six core OHLCV fields own the fail-closed contract): a
    legacy/short row or an unusable cell degrades that single field to ``None`` —
    explicit absence, never a fabricated 0.0 — and the bar survives intact.

    ``trade_count`` is a count, so a non-integral or negative value is not a count at
    all and drops. A taker buy aggregate above the bar's total on the same axis is
    physically impossible (taker buys are a subset), so it drops here rather than
    tripping the ``CandleBar`` coherence guard and discarding the whole bar.
    """
    quote_volume = _optional_non_negative(row, _KLINE_QUOTE_VOLUME)
    taker_buy_volume = _optional_non_negative(row, _KLINE_TAKER_BUY_VOLUME)
    taker_buy_quote_volume = _optional_non_negative(row, _KLINE_TAKER_BUY_QUOTE_VOLUME)
    raw_count = _optional_non_negative(row, _KLINE_TRADE_COUNT)
    trade_count = int(raw_count) if raw_count is not None and raw_count.is_integer() else None
    if taker_buy_volume is not None and taker_buy_volume > volume:
        taker_buy_volume = None
    if (
        taker_buy_quote_volume is not None
        and quote_volume is not None
        and taker_buy_quote_volume > quote_volume
    ):
        taker_buy_quote_volume = None
    return {
        "quote_volume": quote_volume,
        "trade_count": trade_count,
        "taker_buy_volume": taker_buy_volume,
        "taker_buy_quote_volume": taker_buy_quote_volume,
    }


# Deferred (slice-30 safety review, accepted): this is the pure klines *converter*
# only. The klines producer *fetch* method — the one that calls the transport for
# ``KLINES_PATH`` and hands the rows to this converter — is an I-2 responsibility
# (scheduler/assembly), not this slice; it is intentionally not implemented here.
def klines_to_candles(
    rows: Sequence[Sequence[object]], *, timeframe: Timeframe
) -> Tuple[CandleBar, ...]:
    """Convert ``/fapi/v1/klines`` rows into closed :class:`CandleBar` bars.

    closeTime normalization (the reason this converter exists): Binance stamps
    ``closeTime = openTime + interval - 1ms``. Mapping that wire value straight onto
    ``CandleBar.close_time`` makes each bar one millisecond short of a full interval
    *and* one millisecond apart from the next bar's open — tripping BOTH
    ``wrong_duration`` and ``gapped`` in the cadence contract (models.py:134-139).
    So ``close_time = open_time + interval`` is derived from the requested timeframe
    (the SSOT ``timeframe_seconds``), never the wire closeTime. The converter is
    timeframe-agnostic — it works for any timeframe with a fixed cadence length.

    Fail-closed on any anomaly: a short/non-array row, an invalid or seconds-scale
    open timestamp, a non-finite/non-positive OHLC price, or a non-strictly-
    increasing open_time all raise ``ValueError`` rather than emit a corrupt series.
    OHLC coherence, aware-tz, and positivity are enforced by ``CandleBar.__post_init__``.

    Every row is returned, including the last (possibly still-forming) bar — pruning
    unclosed bars is the builder's job against the coherent watermark
    (builder.py:99-102), not the converter's.

    The additive order-flow block (indices 7..10 -> ``quote_volume``/``trade_count``/
    ``taker_buy_volume``/``taker_buy_quote_volume``) rides the SAME response, so it costs
    no extra request. It is parsed non-fatally (``_kline_flow_fields``): a legacy six-field
    row or an unusable cell leaves that one field ``None`` (explicit absence) and never
    discards a bar whose required fields are sound.
    """
    interval = timedelta(seconds=timeframe_seconds(timeframe))
    candles: List[CandleBar] = []
    previous_open: Optional[datetime] = None
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < _KLINE_MIN_FIELDS:
            raise ValueError("malformed kline row: expected an array of >= 6 fields")
        open_time, ts_errors = _parse_epoch_ms(row[_KLINE_OPEN_TIME])
        if open_time is None:
            raise ValueError(f"invalid kline open time: {ts_errors[0]}")
        prices = {}
        for label, index in _KLINE_PRICE_FIELDS:
            value = _parse_finite(row[index])
            if value is None:
                raise ValueError(f"invalid kline {label} price")
            prices[label] = value
        volume = _parse_finite(row[_KLINE_VOLUME])
        if volume is None:
            raise ValueError("invalid kline volume")
        candle = CandleBar(
            open_time=open_time,
            close_time=open_time + interval,
            open=prices["open"],
            high=prices["high"],
            low=prices["low"],
            close=prices["close"],
            volume=volume,
            **_kline_flow_fields(row, volume=volume),
        )
        if previous_open is not None and open_time <= previous_open:
            raise ValueError("kline open_time must be strictly increasing")
        previous_open = open_time
        candles.append(candle)
    return tuple(candles)


@dataclass(frozen=True)
class BookTickerQuote:
    """Parsed top-of-book quote from ``/fapi/v1/ticker/bookTicker`` (public GET).

    Fail-closed like the candle converter: a non-finite/non-positive price, a
    negative size, or a crossed book is a corrupt quote, not a tradable touch —
    ``__post_init__`` raises rather than let it reach the feasibility producer.
    """

    symbol: str
    bid_price: float
    bid_quantity: float
    ask_price: float
    ask_quantity: float
    event_time: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if not self.symbol:
            raise ValueError("book ticker symbol must be non-empty")
        for name in ("bid_price", "ask_price"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"book ticker {name} must be finite and positive")
        for name in ("bid_quantity", "ask_quantity"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"book ticker {name} must be finite and non-negative")
        if self.bid_price >= self.ask_price:
            raise ValueError("book ticker is crossed (bid >= ask)")
        if self.event_time.tzinfo is None or self.event_time.utcoffset() is None:
            raise ValueError("book ticker event_time must be timezone-aware")


def book_ticker_from_payload(payload: Mapping[str, object]) -> BookTickerQuote:
    """Convert a single-symbol bookTicker object into a :class:`BookTickerQuote`.

    Every missing key, non-finite value, or invalid/seconds-scale timestamp raises
    ``ValueError`` — the same fail-closed stance as ``klines_to_candles``.
    """
    symbol = payload.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("book ticker payload missing symbol")
    values = {}
    for name, key in _BOOK_TICKER_FIELD_KEYS:
        if key not in payload:
            raise ValueError(f"book ticker payload missing {key}")
        parsed = _parse_finite(payload[key])
        if parsed is None:
            raise ValueError(f"book ticker {key} is non-finite")
        values[name] = parsed
    event_time, ts_errors = _parse_epoch_ms(payload.get("time"))
    if event_time is None:
        raise ValueError(f"book ticker timestamp invalid: {ts_errors[0]}")
    return BookTickerQuote(symbol=symbol, event_time=event_time, **values)


def _depth_levels(rows: object, side_name: str) -> Tuple[BookLevel, ...]:
    """Convert raw ``[price, qty]`` depth rows into ordered :class:`BookLevel`s.

    Zero/negative sizes are skipped (REST snapshots return only positive aggregated
    levels; the diff-stream delete-on-zero semantics do not apply here — mirrors
    LocalOrderBook.apply_snapshot). Malformed rows or non-finite numbers fail closed.
    """
    if not isinstance(rows, list):
        raise ValueError(f"depth {side_name} must be an array")
    levels: List[BookLevel] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            raise ValueError(f"malformed depth {side_name} row")
        price = _parse_finite(row[0])
        quantity = _parse_finite(row[1])
        if price is None or quantity is None:
            raise ValueError(f"non-finite depth {side_name} level")
        if quantity <= 0:
            continue
        levels.append(BookLevel(price=price, quantity=quantity))
    return tuple(levels)


def depth_to_book(
    payload: Mapping[str, object], *, received_at: datetime
) -> OrderBookSnapshot:
    """Convert a ``/fapi/v1/depth`` object into a closed :class:`OrderBookSnapshot`.

    ``OrderBookSnapshot.__post_init__`` enforces strictly monotone, non-crossed
    levels, so a corrupt or crossed wire book raises rather than parsing into a
    tradable structure. ``lastUpdateId`` must be a non-negative integer.

    ``received_at`` is the transport's real receive wall-clock (``TransportResponse.
    received_time``); it is stamped onto the book so a downstream shadow fill anchors
    its acceptance and lookahead guard to the true receive instant (never a re-labelled
    tick clock) — the honest-timestamp contract (no timestamp laundering).
    """
    last_update_id = payload.get("lastUpdateId")
    if (
        not isinstance(last_update_id, int)
        or isinstance(last_update_id, bool)
        or last_update_id < 0
    ):
        raise ValueError("depth payload missing a valid lastUpdateId")
    return OrderBookSnapshot(
        last_update_id=last_update_id,
        bids=_depth_levels(payload.get("bids"), "bids"),
        asks=_depth_levels(payload.get("asks"), "asks"),
        received_at=received_at,
    )


def parse_aggregate_trades(
    payload: object, *, symbol: str
) -> Tuple[PublicAggregateTrade, ...]:
    """``/fapi/v1/aggTrades`` 배열 → 검증된 :class:`PublicAggregateTrade` 튜플 (pure).

    fail-closed 계약(maker 캠페인 슬라이스 A — 설계 SSOT §②): 필드 누락·형식 불량·ms 아닌
    타임스탬프·비단조 aggregate_id 전부 ValueError. **배열 내부 연속성(a == prev_a+1)까지
    여기서 검증** — X7 큐 모델의 contiguous 불변식은 "빈 구간에 체결이 없었다"는 증명을
    요구하므로, 구멍 난 tape 를 정상 파싱해 내보내는 순간 그 증명이 무너진다. 페이지 경계
    연속성은 collector(호출측 cursor)가 같은 규칙으로 잇는다.
    """
    if not isinstance(payload, list):
        raise ValueError("aggTrades payload must be a list")
    normalized_symbol = symbol.strip().upper()
    trades: list[PublicAggregateTrade] = []
    previous_id: int | None = None
    for row in payload:
        if not isinstance(row, dict):
            raise ValueError("aggTrades row must be an object")
        try:
            aggregate_id = row["a"]
            first_trade_id = row["f"]
            last_trade_id = row["l"]
            price = float(row["p"])
            quantity = float(row["q"])
            if "nq" in row and (row["nq"] is None or isinstance(row["nq"], bool)):
                raise ValueError("nq must be numeric when provided")
            normal_quantity = float(row["nq"]) if "nq" in row else None
            event_ms = row["T"]
            buyer_is_maker = row["m"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"malformed aggTrades row: {exc}") from exc
        if (
            isinstance(event_ms, bool)
            or not isinstance(event_ms, int)
            or event_ms < 1_000_000_000_000  # ms 스케일 하한 — 초 단위 오배선 차단
        ):
            raise ValueError("aggTrades T must be a millisecond epoch integer")
        if previous_id is not None and aggregate_id != previous_id + 1:
            raise ValueError(
                f"aggTrades stream is not contiguous: {previous_id} -> {aggregate_id}"
            )
        previous_id = aggregate_id if isinstance(aggregate_id, int) else None
        trades.append(
            PublicAggregateTrade(
                symbol=normalized_symbol,
                aggregate_id=aggregate_id,
                first_trade_id=first_trade_id,
                last_trade_id=last_trade_id,
                price=price,
                quantity=quantity,
                event_time=datetime.fromtimestamp(event_ms / 1000.0, tz=timezone.utc),
                buyer_is_maker=buyer_is_maker,
                normal_quantity=normal_quantity,
            )
        )
    return tuple(trades)


@dataclass(frozen=True)
class _FundingInfoRead:
    """One source-wide fundingInfo outcome, including an explicit negative result."""

    rows: Optional[Tuple[object, ...]]
    received_time: Optional[datetime]
    source: str
    cached_at_monotonic: float
    ttl_seconds: float
    reason: str = ""


def _funding_info_source(response: TransportResponse) -> str:
    for name, value in response.headers:
        if name.strip().lower() == _FUNDING_INFO_SOURCE_HEADER:
            normalized = value.strip()
            if normalized:
                return normalized
    return "binance_usdm_funding_info"


def _parse_funding_info_response(
    response: TransportResponse, *, cached_at_monotonic: float
) -> _FundingInfoRead:
    reason = ""
    payload: object = None
    if response.status_code != 200:
        reason = f"http_status:{response.status_code}"
    elif not response.body.strip():
        reason = "empty_response"
    else:
        try:
            payload = json.loads(response.body)
        except ValueError:
            reason = "malformed_json"
        if not reason and not isinstance(payload, list):
            reason = f"unexpected_payload_type:{type(payload).__name__}"
    if reason:
        return _FundingInfoRead(
            rows=None,
            received_time=response.received_time,
            source="binance_usdm_funding_info",
            cached_at_monotonic=cached_at_monotonic,
            ttl_seconds=_FUNDING_INFO_FAILURE_TTL_SECONDS,
            reason=reason,
        )
    return _FundingInfoRead(
        rows=tuple(payload),
        received_time=response.received_time,
        source=_funding_info_source(response),
        cached_at_monotonic=cached_at_monotonic,
        ttl_seconds=_FUNDING_INFO_SUCCESS_TTL_SECONDS,
    )


class BinancePublicRestSource:
    """Assemble ``Observed[float]`` core fields from injected public GET responses.

    Grading contract (quality gate is never bypassed downstream):
    - transport-level HTTP failure -> ``UNAVAILABLE``
    - empty payload/body -> ``MISSING`` (0.0 substitution is forbidden)
    - malformed JSON / NaN / missing value key -> ``INVALID``
    - missing source timestamp -> ``UNKNOWN_TIME``; malformed/seconds-scale/
      future-beyond-skew timestamps -> ``INVALID`` — the value never survives a
      failed timestamp (fail-closed at the producer, not only at the builder)
    - domain lower bounds: mark_price/long_short_ratio/taker_buy_sell_ratio > 0,
      open_interest >= 0; funding_rate is finite-only (negative is normal)
    - ratio rows are selected by max source timestamp (wire order is untrusted)
    - HTTP 429/418 -> raises :class:`CooldownRequired` (shared cooldown event)
    - both the source response timestamp (``event_time``) and the local receive
      clocks (``received_time``/``received_monotonic``) are preserved.
    """

    def __init__(
        self,
        transport: PublicRestTransport,
        request_builder: Optional[PublicMarketDataRequestBuilder] = None,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        response_sink: Optional[Callable[[str, Mapping[str, object], TransportResponse], None]] = None,
    ) -> None:
        if response_sink is not None and not callable(response_sink):
            raise TypeError("response sink must be callable")
        self._transport = transport
        self._builder = request_builder or PublicMarketDataRequestBuilder.binance_usdm()
        self._monotonic = monotonic
        self._response_sink = response_sink
        self._funding_info_lock = threading.Lock()
        self._funding_info_cache: Optional[_FundingInfoRead] = None
        self._observed_depth_lock = threading.Lock()
        self._observed_depths: dict[str, OrderBookSnapshot] = {}

    def set_response_sink(
        self, sink: Callable[[str, Mapping[str, object], TransportResponse], None],
    ) -> None:
        """Bind the optional evidence sink during bootstrap, before requests begin."""
        if not callable(sink):
            raise TypeError("response sink must be callable")
        if self._response_sink is not None:
            raise ValueError("response sink is already bound")
        self._response_sink = sink

    # -- public field producers ---------------------------------------------

    def premium_index_fields(self, symbol: str) -> Mapping[str, Observed[float]]:
        _validate_symbol(symbol)
        response = self._request(PREMIUM_INDEX_PATH, {"symbol": symbol})
        payload, failure = self._decode(response, dict)
        if failure is not None:
            return {name: failure for name, _ in _PREMIUM_FIELD_KEYS}
        return {
            name: self._field(payload, response, name=name, value_key=key, ts_key="time")
            for name, key in _PREMIUM_FIELD_KEYS
        }

    def funding_rate_history(
        self, symbol: str, *, limit: int = 100
    ) -> Tuple[FundingSettlementFact, ...]:
        """Return exact venue-settled funding facts in ascending event-time order.

        The public funding-history response binds each ``fundingRate`` to its exact
        ``fundingTime`` and charge ``markPrice``.  A malformed row rejects the whole
        optional batch: accounting may defer, but must not silently mix trustworthy and
        fabricated settlement economics.
        """
        _validate_symbol(symbol)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("funding history limit must be in [1, 1000]")
        response = self._request(
            FUNDING_RATE_HISTORY_PATH,
            {"symbol": symbol, "limit": limit},
        )
        payload, failure = self._decode(response, list)
        if failure is not None or payload is None:
            return ()
        facts: list[FundingSettlementFact] = []
        seen: set[datetime] = set()
        for index, raw in enumerate(payload):
            if not isinstance(raw, Mapping):
                raise ValueError(f"funding history row {index} must be an object")
            settlement_at, errors = _parse_epoch_ms(raw.get("fundingTime"))
            rate = _parse_finite(raw.get("fundingRate"))
            mark = _parse_finite(raw.get("markPrice"))
            if settlement_at is None:
                raise ValueError(f"funding history row {index}: {errors[0]}")
            if rate is None:
                raise ValueError(f"funding history row {index}: invalid fundingRate")
            if mark is None or mark <= 0:
                raise ValueError(f"funding history row {index}: invalid markPrice")
            if (
                settlement_at - response.received_time
            ).total_seconds() > FUTURE_SKEW_TOLERANCE_SECONDS:
                raise ValueError(f"funding history row {index}: future fundingTime")
            if settlement_at in seen:
                raise ValueError(f"funding history row {index}: duplicate fundingTime")
            seen.add(settlement_at)
            facts.append(
                FundingSettlementFact(
                    settlement_at=settlement_at,
                    funding_rate=rate,
                    mark_price=mark,
                    available_at=response.received_time,
                    source=str(
                        raw.get("_markPriceSource", "binance_usdm_funding_history")
                    ),
                )
            )
        return tuple(sorted(facts, key=lambda item: item.settlement_at))

    def funding_schedule(
        self,
        symbol: str,
        settlements: Sequence[FundingSettlementFact],
    ) -> Optional[FundingScheduleFact]:
        """Return the current cadence anchored to exact settlement history.

        Binance returns only symbols whose cap/floor/interval was adjusted.  A successful response
        with no matching row therefore means the venue default 8-hour interval; a failed response
        is unavailable and never silently coerced to that default.
        """
        _validate_symbol(symbol)
        normalized = tuple(settlements)
        if not normalized:
            return None
        read = self._funding_info_read()
        # Unlike ratio/history endpoints, an empty list is a successful and meaningful response:
        # fundingInfo only lists symbols whose default funding parameters were adjusted.
        if read.rows is None:
            return None
        interval = 8
        matches = []
        for index, raw in enumerate(read.rows):
            if not isinstance(raw, Mapping):
                raise ValueError(f"funding info row {index} must be an object")
            if str(raw.get("symbol", "")).strip().upper() != symbol.strip().upper():
                continue
            matches.append(raw)
        if len(matches) > 1:
            raise ValueError("funding info contains duplicate symbol rows")
        if matches:
            raw_interval = matches[0].get("fundingIntervalHours")
            if isinstance(raw_interval, bool):
                raise ValueError("fundingIntervalHours must be an integer")
            try:
                interval = int(raw_interval)
            except (TypeError, ValueError) as exc:
                raise ValueError("fundingIntervalHours must be an integer") from exc
            if str(interval) != str(raw_interval).strip() or not 1 <= interval <= 24:
                raise ValueError("fundingIntervalHours must be an integer in [1, 24]")
        anchor = max(normalized, key=lambda item: item.settlement_at)
        if read.received_time is None:  # rows are present only for a real response
            raise RuntimeError("fundingInfo cache invariant: successful rows need receive time")
        available_at = max(read.received_time, anchor.available_at)
        return FundingScheduleFact(
            interval_hours=interval,
            anchor_settlement_at=anchor.settlement_at,
            available_at=available_at,
            historical_settlements=tuple(item.settlement_at for item in normalized),
            source=read.source,
        )

    def _funding_info_read(self) -> _FundingInfoRead:
        """Return the all-symbol fundingInfo snapshot with lock-backed single-flight."""

        now = float(self._monotonic())
        if not math.isfinite(now) or now < 0:
            raise ValueError("monotonic clock must be finite and non-negative")
        with self._funding_info_lock:
            cached = self._funding_info_cache
            if cached is not None:
                age = now - cached.cached_at_monotonic
                if 0.0 <= age < cached.ttl_seconds:
                    return cached
            try:
                response = self._request(FUNDING_RATE_INFO_PATH, {})
            except CooldownRequired:
                raise
            except Exception as exc:  # optional fact: cache the explicit unavailable outcome
                read = _FundingInfoRead(
                    rows=None,
                    received_time=None,
                    source="binance_usdm_funding_info",
                    cached_at_monotonic=now,
                    ttl_seconds=_FUNDING_INFO_FAILURE_TTL_SECONDS,
                    reason=f"transport_error:{type(exc).__name__}",
                )
                logger.warning("fundingInfo unavailable: %s", read.reason)
            else:
                read = _parse_funding_info_response(
                    response, cached_at_monotonic=now
                )
                if read.rows is None:
                    logger.warning("fundingInfo unavailable: %s", read.reason)
            self._funding_info_cache = read
            return read

    def open_interest_field(self, symbol: str) -> Mapping[str, Observed[float]]:
        _validate_symbol(symbol)
        response = self._request(OPEN_INTEREST_PATH, {"symbol": symbol})
        payload, failure = self._decode(response, dict)
        if failure is not None:
            return {"open_interest": failure}
        return {
            "open_interest": self._field(
                payload,
                response,
                name="open_interest",
                value_key="openInterest",
                ts_key="time",
            )
        }

    def long_short_ratio_field(
        self, symbol: str, period: str = _DEFAULT_RATIO_PERIOD
    ) -> Mapping[str, Observed[float]]:
        return self._latest_row_field(
            GLOBAL_LSR_PATH, symbol, period, "long_short_ratio", "longShortRatio"
        )

    def taker_buy_sell_ratio_field(
        self, symbol: str, period: str = _DEFAULT_RATIO_PERIOD
    ) -> Mapping[str, Observed[float]]:
        return self._latest_row_field(
            TAKER_RATIO_PATH, symbol, period, "taker_buy_sell_ratio", "buySellRatio"
        )

    def top_long_short_ratio_field(
        self, symbol: str, period: str = _DEFAULT_RATIO_PERIOD
    ) -> Mapping[str, Observed[float]]:
        # Top-trader position ratio ("smart money"), same wire shape and grading
        # contract as the global crowd LSR — value key ``longShortRatio``
        # (binance_live_client.py:604-616).
        return self._latest_row_field(
            TOP_LSR_PATH, symbol, period, TOP_LONG_SHORT_RATIO_FIELD, "longShortRatio"
        )

    def positioning_divergence_fields(
        self, symbol: str, period: str = _DEFAULT_RATIO_PERIOD
    ) -> Mapping[str, Observed[float]]:
        """Derived crowd<->smart-money divergence scalar pair.

        Produces two ``Observed[float]`` fields from the aligned global (crowd)
        and top-trader (smart-money) LSR histories:
        - ``crowd_top_divergence`` = ln(crowd/top) at the newest common bucket
        - ``crowd_top_divergence_z`` = robust z of that value against the strictly
          prior aligned buckets (baseline)

        The pair is atomic: it grades VALID only when a newest common bucket exists
        AND the robust z is computable (>= ``_DIVERGENCE_MIN_SAMPLES`` finite
        baseline buckets with non-zero MAD). Any shortfall — fetch/decode failure,
        no common bucket, insufficient baseline, or zero MAD — drops both fields
        fail-closed (value discarded alongside the label, slice-19 discipline), so
        the strategy requirement gate abstains rather than reads a partial signal.

        Lookahead discipline: baseline = ``rows[:-1]``, current = ``rows[-1]`` of
        the timestamp-sorted aligned series, reproducing the legacy "z-score before
        record" ordering (divergence_baseline.py:14,106-108) statelessly — the
        current bucket never enters its own baseline. ``event_time`` is the newest
        common bucket timestamp (R6 watermark consistency).

        Unclosed-bucket note: /futures/data ratio rows are point-in-time snapshots,
        not OHLC bars, so ``current`` = the newest observation graded against the
        strictly-prior baseline — matching the legacy runtime (z-score before record)
        and the O2 field-layer contract; the closed-bar candle discipline does not
        apply to these ratio buckets.

        Distribution note (verdict 3): unlike the legacy runtime baseline, which
        deduped consecutive equal divergences to counter 15s-scan bucket repetition
        (divergence_baseline.py:82-94), the 5m-bucket series carries one distinct
        value per bucket, so no dedup is applied and the raw distribution is more
        faithful. Absent dedup can shrink the MAD relative to the legacy deduped
        baseline (biasing |z| upward); the 2.0 detector threshold is inherited
        as-is and recalibration is deferred to paper measurement.
        """
        _validate_symbol(symbol)
        _validate_period(period)
        crowd_payload, crowd_response, crowd_failure = self._ratio_window(
            GLOBAL_LSR_PATH, symbol, period, limit=_DIVERGENCE_HISTORY_LIMIT
        )
        if crowd_failure is not None:
            return self._divergence_failure_pair(crowd_failure)
        top_payload, top_response, top_failure = self._ratio_window(
            TOP_LSR_PATH, symbol, period, limit=_DIVERGENCE_HISTORY_LIMIT
        )
        if top_failure is not None:
            return self._divergence_failure_pair(top_failure)
        return self._divergence_pair(
            self._ratio_rows(crowd_payload),
            crowd_response,
            self._ratio_rows(top_payload),
            top_response,
        )

    def positioning_fields(
        self, symbol: str, period: str = _DEFAULT_RATIO_PERIOD
    ) -> Mapping[str, Observed[float]]:
        """Crowd LSR + crowd/top-position divergence from one GET per live endpoint.

        S02 contract: the live request plan is locked to ``globalLongShortAccountRatio`` and
        ``topLongShortPositionRatio``; it does not request ``topLongShortAccountRatio``.

        The graded fields only — :meth:`positioning_fields_with_windows` performs the identical
        fetch and additionally returns the rolling windows those same responses carried. This
        method is the historical signature every existing caller uses; both are ONE derivation, so
        the two can never disagree about what was requested or how it was graded.
        """
        fields, _windows = self.positioning_fields_with_windows(symbol, period)
        return fields

    def positioning_fields_with_windows(
        self, symbol: str, period: str = _DEFAULT_RATIO_PERIOD
    ) -> Tuple[
        Mapping[str, Observed[float]],
        Mapping[str, Tuple[Tuple[datetime, float], ...]],
    ]:
        """Crowd LSR + crowd/top-position divergence from one GET per live endpoint.

        Also returns the two 288-row WINDOWS the same responses already carried, keyed by the
        kinetics series names (``global_lsr`` / ``top_position_lsr``). They cost ZERO extra
        requests — the rolling windows are fetched for the divergence z and were being parsed and
        thrown away, while the change-rate organ downstream had no positioning history at all. A
        leg that failed contributes no window (absent, never an empty series claiming "flat").

        S02 contract: the live request plan is locked to ``globalLongShortAccountRatio`` and
        ``topLongShortPositionRatio``; it does not request ``topLongShortAccountRatio``.

        The capture seam needs both ``long_short_ratio`` (the newest crowd bucket) and the
        ``crowd_top_divergence`` pair (the rolling window) in the SAME tick. Asking for them
        through :meth:`long_short_ratio_field` and :meth:`positioning_divergence_fields` issued
        the crowd endpoint TWICE per symbol per tick — once at ``limit=1`` and once at
        ``limit=288`` — for values that are by construction the same bucket, because the
        ``limit=1`` row IS ``rows[-1]`` of the 288-row window. This method fetches each endpoint
        once and derives both, so six symbols stop spending six redundant weighted GETs a tick.

        Semantics are unchanged, not merely similar: ``long_short_ratio`` is graded by the SAME
        :meth:`_latest_row_observed` -> ``_field`` path on the SAME newest-by-timestamp row, and
        the divergence pair by the same :meth:`_divergence_pair`. The one narrow difference is a
        pathological payload in which EVERY row carries an unusable timestamp: at ``limit=1`` that
        was a single row graded ``UNKNOWN_TIME`` by ``_field``, while a 288-row window grades
        ``indeterminate_latest_row`` (INVALID). Both are non-VALID and fail closed identically at
        every consumer; the window form is the stricter of the two.

        A top-leg failure does NOT poison the crowd field: the crowd value is graded from its own
        response before the divergence pair is attempted, so the atomic drop stays scoped to the
        derived pair (which genuinely needs both legs) exactly as before.

        """
        _validate_symbol(symbol)
        _validate_period(period)
        windows: dict = {}
        crowd_payload, crowd_response, crowd_failure = self._ratio_window(
            GLOBAL_LSR_PATH, symbol, period, limit=_DIVERGENCE_HISTORY_LIMIT
        )
        if crowd_failure is not None:
            # One whole-response failure grades every field that reads this endpoint — both
            # derived pairs included, since each needs the crowd leg.
            fields = {"long_short_ratio": crowd_failure}
            fields.update(self._divergence_failure_pair(crowd_failure))
            return fields, windows
        crowd_latest = self._latest_row_observed(
            crowd_payload,
            crowd_response,
            field_name="long_short_ratio",
            value_key="longShortRatio",
        )
        # Parsed once and shared by both pairs: ``_ratio_rows`` is pure, so this is the same
        # series either derivation would have built for itself.
        crowd_rows = self._ratio_rows(crowd_payload)
        windows["global_lsr"] = tuple(sorted(crowd_rows))
        fields = {"long_short_ratio": crowd_latest}
        top_payload, top_response, top_failure = self._ratio_window(
            TOP_LSR_PATH, symbol, period, limit=_DIVERGENCE_HISTORY_LIMIT
        )
        if top_failure is not None:
            fields.update(self._divergence_failure_pair(top_failure))
        else:
            top_rows = self._ratio_rows(top_payload)
            windows["top_position_lsr"] = tuple(sorted(top_rows))
            fields.update(
                self._divergence_pair(
                    crowd_rows,
                    crowd_response,
                    top_rows,
                    top_response,
                )
            )
        return fields, windows

    def open_interest_history(
        self,
        symbol: str,
        period: str = _DEFAULT_RATIO_PERIOD,
        *,
        limit: int = _DIVERGENCE_HISTORY_LIMIT,
    ) -> Tuple[Tuple[datetime, float], ...]:
        """``(event_time, sumOpenInterest)`` buckets from ``/futures/data/openInterestHist``.

        The bot's own OI HISTORY producer. Until now the tree observed open interest one point per
        scan tick (:meth:`open_interest_field`) and could only reconstruct history from its own
        stored ticks — so a restart, a degraded tick or a fresh deployment left the change-rate
        organ blind exactly when it mattered. One GET returns ``limit`` completed period buckets
        (288 x 5m = 24h, the same window the two LSR legs already use), making the history
        venue-sourced rather than self-accumulated.

        Rows with an unusable timestamp or a non-finite/non-positive value are SKIPPED rather than
        zero-filled (an unknown bucket carries no information, and a fabricated 0 would claim the
        market's whole open interest vanished). Ascending by event time; empty on a failed or
        malformed response — the caller then falls back to its own tick samples.

        A row echoing a DIFFERENT symbol voids the whole response (A3 #8). The source catalog
        already grades that payload ``response_symbol_mismatch``, so returning another instrument's
        open interest here would have let the raw consumer read a number the evidence plane refuses
        — two gradings of one response. A response answering about something else is a fault, not a
        partly usable reading; the absent echo stays acceptable (the catalog's own
        ``row.get("symbol", symbol)`` default treats it the same way).
        """
        _validate_symbol(symbol)
        _validate_period(period)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 0 < limit <= 500:
            raise ValueError("open interest history limit must be an integer in (0, 500]")
        payload, _response, failure = self._ratio_window(
            OPEN_INTEREST_HIST_PATH, symbol, period, limit=limit
        )
        if failure is not None:
            return ()
        rows: List[Tuple[datetime, float]] = []
        for candidate in payload:
            if candidate.get("symbol", symbol) != symbol:
                logger.warning(
                    "open interest history answered for another symbol requested=%s", symbol
                )
                return ()
            event_time, _ = _parse_epoch_ms(candidate.get("timestamp"))
            value = _parse_finite(candidate.get("sumOpenInterest"))
            if event_time is None or value is None or value <= 0.0:
                continue
            rows.append((event_time, value))
        return tuple(sorted(rows))

    def _divergence_pair(
        self,
        crowd_rows: Sequence[Tuple[datetime, float]],
        crowd_response: TransportResponse,
        top_rows: Sequence[Tuple[datetime, float]],
        top_response: TransportResponse,
        *,
        divergence_field: str = CROWD_TOP_DIVERGENCE_FIELD,
        z_field: str = CROWD_TOP_DIVERGENCE_Z_FIELD,
    ) -> Mapping[str, Observed[float]]:
        """Derive the atomic divergence pair from two already-fetched aligned ratio windows.

        ``divergence_field``/``z_field`` select which pair is being labelled: the historical
        crowd-account vs top-POSITION pair (default) or the D-3 crowd-account vs top-ACCOUNT
        pair. Everything else — alignment, baseline, robust z, the conservative receive clock
        and the skew guard — is one shared derivation, so the two pairs cannot diverge in
        anything except which top leg they were fed.
        """
        # The derived pair fuses two independent fetches, so its receive freshness is
        # bounded by the *earlier*-received leg — never the top leg alone. Emitting
        # the earlier receive clock keeps both the downstream receive-age gate
        # (strategy/requirements.py:62 — age = evaluated_at - received_time) and the
        # skew guard below conservative: a laggard crowd fetch cannot masquerade as
        # fresh behind a newer top fetch.
        receive_response = (
            crowd_response
            if crowd_response.received_time <= top_response.received_time
            else top_response
        )
        available_at = max(crowd_response.received_time, top_response.received_time)
        aligned = _aligned_divergences(crowd_rows, top_rows)
        if not aligned:
            return self._divergence_failure_pair(
                self._failure(
                    receive_response,
                    FieldQuality.MISSING,
                    "no_aligned_divergence_bucket",
                    available_at=available_at,
                ),
                divergence_field=divergence_field,
                z_field=z_field,
            )
        event_time, current = aligned[-1]
        baseline = [divergence for _, divergence in aligned[:-1]]
        z_score = _robust_zscore(current, baseline, min_samples=_DIVERGENCE_MIN_SAMPLES)
        if z_score is None:
            return self._divergence_failure_pair(
                self._failure(
                    receive_response,
                    FieldQuality.MISSING,
                    "insufficient_divergence_baseline",
                    available_at=available_at,
                ),
                divergence_field=divergence_field,
                z_field=z_field,
            )
        if (
            (event_time - receive_response.received_time).total_seconds()
            > FUTURE_SKEW_TOLERANCE_SECONDS
        ):
            # Defence-in-depth: the newest common bucket must not lead the clock —
            # a VALID lookahead observation is never emitted (same tolerance as the
            # quality contract, no dual standard). The earlier receive clock makes
            # this guard the stricter of the two legs.
            return self._divergence_failure_pair(
                self._failure(
                    receive_response,
                    FieldQuality.INVALID,
                    "future_source_timestamp",
                    available_at=available_at,
                ),
                divergence_field=divergence_field,
                z_field=z_field,
            )
        return {
            divergence_field: self._valid_observed(
                divergence_field,
                current,
                receive_response,
                event_time,
                available_at=available_at,
            ),
            z_field: self._valid_observed(
                z_field,
                z_score,
                receive_response,
                event_time,
                available_at=available_at,
            ),
        }

    def klines(
        self, symbol: str, timeframe: Timeframe, limit: int
    ) -> Tuple[CandleBar, ...]:
        """Fetch the newest ``limit`` USD-M klines for ``timeframe`` -> closed bars.

        Thin wrapper over :meth:`klines_with_received_time` that drops the receive clock (kept for
        callers that only need the bars). See that method for the full fetch/fail-closed contract.
        """
        return self.klines_with_received_time(symbol, timeframe, limit)[0]

    def klines_with_received_time(
        self, symbol: str, timeframe: Timeframe, limit: int
    ) -> Tuple[Tuple[CandleBar, ...], datetime]:
        """Fetch the newest ``limit`` USD-M klines -> (closed bars, transport receive wall-clock).

        The pure ``klines_to_candles`` converter (this module) owns closeTime
        normalization and per-row fail-closed grading; this method owns only the
        allowlisted GET + fail-closed handling of a whole-response failure. HTTP
        429/418 raises :class:`CooldownRequired` (shared cooldown) before any parsing;
        a non-200/empty payload raises ``ValueError`` (same fail-closed stance as the
        converter) rather than emitting an empty or partial series. The last row may
        still be forming — pruning it against the coherent watermark is the builder's
        job (builder.py), not this producer's. The response ``received_time`` is returned
        alongside so the capture seam can forbid promoting a bar that was still forming at
        *receive* time (before the later, single capture clock) to a closed bar — the
        stale-prefix repaint guard.
        """
        _validate_symbol(symbol)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("klines limit must be a positive integer")
        response = self._request(
            KLINES_PATH,
            {"symbol": symbol, "interval": timeframe.value, "limit": limit},
        )
        payload, failure = self._decode(response, list)
        if failure is not None:
            reason = failure.meta.errors[0] if failure.meta.errors else "unavailable"
            raise ValueError(
                f"klines fetch failed for {symbol} {timeframe.value}: {reason}"
            )
        return klines_to_candles(payload, timeframe=timeframe), response.received_time

    def klines_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_open_time: datetime,
        end_open_time_exclusive: datetime,
    ) -> Tuple[CandleBar, ...]:
        """Fetch every CLOSED bar of ``timeframe`` in ``[start, end)`` -> ascending closed bars.

        The newest-``limit`` sibling above answers "what is the market doing now"; this one answers
        "what did the market print between two past instants" — the exit lane's back-fill of an
        observation gap longer than a snapshot's bounded kline window (2026-07-27 gap-through fix).
        Same allowlisted public GET, same pure converter: only the ``startTime``/``endTime`` window
        parameters and the paging loop are new (no credential, no signing, no private path).

        Bounded + fail-closed, both load-bearing for the caller (which replays these bars against an
        ARMED protective bracket):
          * paging advances strictly by the last returned bar's ``close_time`` (so opens increase
            strictly ACROSS pages, as the converter already guarantees within one). A whole-response
            failure on ANY page — or a range that needs more than ``_KLINES_RANGE_MAX_PAGES`` pages
            — raises ``ValueError`` instead of handing back the pages that did arrive: a truncated
            series reads as "the market printed nothing there", which is the very defect being fixed.
          * only bars fully inside the window survive (``open_time >= start`` and
            ``close_time <= end``), so a still-forming last bar and the venue's habit of returning
            the bar that CONTAINS ``startTime`` are both dropped here rather than downstream. When
            the venue simply has no further bars in the window the series ends there (a market fact,
            not a failure) — the caller owns the coverage predicate and fails closed on a hole.
        """
        _validate_symbol(symbol)
        for name, value in (
            ("start_open_time", start_open_time),
            ("end_open_time_exclusive", end_open_time_exclusive),
        ):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")
        if end_open_time_exclusive <= start_open_time:
            raise ValueError("klines range end must follow its start")
        end_ms = int(end_open_time_exclusive.timestamp() * 1000)
        collected: List[CandleBar] = []
        cursor = start_open_time
        for _page in range(_KLINES_RANGE_MAX_PAGES):
            response = self._request(
                KLINES_PATH,
                {
                    "symbol": symbol,
                    "interval": timeframe.value,
                    "startTime": int(cursor.timestamp() * 1000),
                    # endTime is inclusive on the venue side; the exclusive window bound is one
                    # millisecond past the last open we accept.
                    "endTime": end_ms - 1,
                    "limit": _KLINES_RANGE_PAGE_LIMIT,
                },
            )
            payload, failure = self._decode(response, list)
            if failure is not None:
                reason = failure.meta.errors[0] if failure.meta.errors else "unavailable"
                raise ValueError(
                    f"klines range fetch failed for {symbol} {timeframe.value}: {reason}"
                )
            page = tuple(
                candle
                for candle in klines_to_candles(payload, timeframe=timeframe)
                if candle.open_time >= cursor
                and candle.close_time <= end_open_time_exclusive
            )
            if not page:
                return tuple(collected)
            collected.extend(page)
            cursor = page[-1].close_time
            if cursor >= end_open_time_exclusive:
                return tuple(collected)
        raise ValueError(
            f"klines range for {symbol} {timeframe.value} exceeds "
            f"{_KLINES_RANGE_MAX_PAGES} pages"
        )

    def book_ticker(self, symbol: str) -> BookTickerQuote:
        """Fetch the public top-of-book quote for ``symbol`` -> BookTickerQuote.

        The pure ``book_ticker_from_payload`` converter owns per-field fail-closed
        grading; this method owns the allowlisted GET + whole-response failure. HTTP
        429/418 raises :class:`CooldownRequired` before parsing; a non-200/empty
        payload raises ``ValueError`` (same fail-closed stance as ``klines``).
        """
        _validate_symbol(symbol)
        response = self._request(BOOK_TICKER_PATH, {"symbol": symbol})
        payload, failure = self._decode(response, dict)
        if failure is not None:
            reason = failure.meta.errors[0] if failure.meta.errors else "unavailable"
            raise ValueError(f"book ticker fetch failed for {symbol}: {reason}")
        return book_ticker_from_payload(payload)

    def depth(self, symbol: str, limit: int) -> OrderBookSnapshot:
        """Fetch the public order-book depth for ``symbol`` -> OrderBookSnapshot.

        The pure ``depth_to_book`` converter owns level parsing and the closed-book
        invariants; this method owns only the allowlisted GET + fail-closed handling
        of a whole-response failure. HTTP 429/418 raises :class:`CooldownRequired`
        before any parsing.
        """
        _validate_symbol(symbol)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("depth limit must be a positive integer")
        response = self._request(DEPTH_PATH, {"symbol": symbol, "limit": limit})
        payload, failure = self._decode(response, dict)
        if failure is not None:
            reason = failure.meta.errors[0] if failure.meta.errors else "unavailable"
            raise ValueError(f"depth fetch failed for {symbol}: {reason}")
        book = depth_to_book(payload, received_at=response.received_time)
        # Parsing must succeed before publishing. A slower earlier response must not
        # rewind the passive observation, while this caller still gets its own response.
        with self._observed_depth_lock:
            previous = self._observed_depths.get(symbol)
            if previous is None or book.received_at >= previous.received_at:
                self._observed_depths[symbol] = book
        return book

    def observed_depth(self, symbol: str) -> Optional[OrderBookSnapshot]:
        """Latest validated depth response already read for this symbol; never fetch.

        The immutable book retains its original receipt and levels. This accessor
        neither promises freshness nor restamps evidence: consumers must check their
        own observation cutoff, sampling window, and economic-state vintage.
        Execution ``depth()`` continues to fetch on every call.
        """
        _validate_symbol(symbol)
        with self._observed_depth_lock:
            return self._observed_depths.get(symbol)

    def agg_trades(
        self,
        symbol: str,
        *,
        from_id: Optional[int] = None,
        start_time: Optional[datetime] = None,
        limit: int = AGG_TRADES_MAX_LIMIT,
    ) -> Tuple[PublicAggregateTrade, ...]:
        """공개 압축체결 tape 한 페이지 → 검증된 :class:`PublicAggregateTrade` 튜플.

        maker 캠페인 슬라이스 A (설계 SSOT §② pagination 계약): 첫 페이지는
        ``start_time``(accept 시각), 이후 페이지는 ``from_id=last_aggregate_id+1`` —
        정확히 하나만 지정한다(동시 지정·무지정 전부 ValueError; 모호한 겹침 창을 만들지
        않는다). 페이지 내부 연속성은 :func:`parse_aggregate_trades` 가, 페이지 경계
        연속성은 호출측 cursor 가 같은 규칙(a == prev_a+1)으로 검증한다. HTTP 429/418 은
        :class:`CooldownRequired`, 그 외 whole-response 실패는 ValueError(fail-closed —
        불완전 tape 를 정상 빈 데이터로 둔갑시키지 않는다).
        """
        _validate_symbol(symbol)
        if (from_id is None) == (start_time is None):
            raise ValueError("exactly one of from_id / start_time must be given")
        if isinstance(limit, bool) or not isinstance(limit, int) or not (
            1 <= limit <= AGG_TRADES_MAX_LIMIT
        ):
            raise ValueError("agg trades limit must be in [1, 1000]")
        parameters: dict[str, object] = {"symbol": symbol, "limit": limit}
        if from_id is not None:
            if isinstance(from_id, bool) or not isinstance(from_id, int) or from_id < 0:
                raise ValueError("from_id must be a non-negative integer")
            parameters["fromId"] = from_id
        else:
            if start_time.tzinfo is None or start_time.utcoffset() is None:
                raise ValueError("start_time must be timezone-aware")
            # Binance accepts millisecond epochs. Flooring a transport receive instant with
            # sub-ms precision requests the preceding millisecond and can return an aggregate
            # that truthfully predates order acceptance; the reducer then freezes the order.
            # Ceil instead: the first requested millisecond is wholly at/after acceptance.
            start_utc = start_time.astimezone(timezone.utc)
            start_ms = int(start_utc.timestamp()) * 1000 + start_utc.microsecond // 1000
            if start_utc.microsecond % 1000:
                start_ms += 1
            parameters["startTime"] = start_ms
        response = self._request(AGG_TRADES_PATH, parameters)
        # A successful empty page is a valid no-new-trades tail. Empty HTTP bodies,
        # bad JSON and non-200 responses still carry no coverage evidence.
        payload, failure = self._decode(response, list, allow_empty=True)
        if failure is not None:
            reason = failure.meta.errors[0] if failure.meta.errors else "unavailable"
            raise ValueError(f"agg trades fetch failed for {symbol}: {reason}")
        evidence_source = dict(response.headers).get(AGG_TRADES_SOURCE_HEADER)
        if evidence_source not in (None, "eventtime_assumed"):
            raise ValueError("unsupported aggregate replay source")
        return tuple(
            replace(trade, available_at=response.received_time,
                    reception_basis=("archive_event_time_assumed" if evidence_source
                                     else "request_response"))
            for trade in parse_aggregate_trades(payload, symbol=symbol)
        )

    # -- internals -----------------------------------------------------------

    def _latest_row_field(
        self,
        path: str,
        symbol: str,
        period: str,
        field_name: str,
        value_key: str,
    ) -> Mapping[str, Observed[float]]:
        _validate_symbol(symbol)
        _validate_period(period)
        payload, response, failure = self._ratio_window(path, symbol, period, limit=1)
        if failure is not None:
            return {field_name: failure}
        return {
            field_name: self._latest_row_observed(
                payload, response, field_name=field_name, value_key=value_key
            )
        }

    def _ratio_window(
        self, path: str, symbol: str, period: str, *, limit: int
    ) -> Tuple[List[Mapping[str, object]], TransportResponse, Optional[Observed[float]]]:
        """ONE ``/futures/data`` ratio GET -> (raw rows, response, whole-response failure).

        The shared fetch+decode seam for every ratio consumer (the single-latest field, the
        rolling divergence window, and the combined :meth:`positioning_fields`), so no caller
        can grade a ratio payload by a private set of rules. Callers pass their own ``limit``;
        everything after the wire is derived from the returned rows.
        """
        response = self._request(
            path, {"symbol": symbol, "period": period, "limit": limit}
        )
        payload, failure = self._decode(response, list)
        if failure is not None:
            return [], response, failure
        if any(not isinstance(row, dict) for row in payload):
            return (
                [],
                response,
                self._failure(response, FieldQuality.INVALID, "malformed_row"),
            )
        return list(payload), response, None

    def _latest_row_observed(
        self,
        payload: Sequence[Mapping[str, object]],
        response: TransportResponse,
        *,
        field_name: str,
        value_key: str,
    ) -> Observed[float]:
        """Grade the NEWEST row of an already-fetched ratio payload.

        Never trust wire ordering: select the newest row by source timestamp (ascending,
        descending and single-row payloads all resolve identically). A payload whose rows all
        carry unusable timestamps is ``indeterminate_latest_row`` unless it holds exactly one row,
        which is trivially the latest and whose failed timestamp ``_field`` then grades.
        """
        timed_rows: List[Tuple[datetime, Mapping[str, object]]] = []
        for candidate in payload:
            row_time, _ = _parse_epoch_ms(candidate.get("timestamp"))
            if row_time is not None:
                timed_rows.append((row_time, candidate))
        if timed_rows:
            row = max(timed_rows, key=lambda item: item[0])[1]
        elif len(payload) == 1:
            row = payload[0]
        else:
            return self._failure(
                response, FieldQuality.INVALID, "indeterminate_latest_row"
            )
        return self._field(
            row, response, name=field_name, value_key=value_key, ts_key="timestamp"
        )

    @staticmethod
    def _ratio_rows(
        payload: Sequence[Mapping[str, object]],
    ) -> Tuple[Tuple[datetime, float], ...]:
        """``(event_time, ratio)`` pairs for rows with a valid ms timestamp and a finite
        positive ``longShortRatio`` (unordered — wire order is untrusted)."""
        rows: List[Tuple[datetime, float]] = []
        for candidate in payload:
            event_time, _ = _parse_epoch_ms(candidate.get("timestamp"))
            ratio = _parse_finite(candidate.get("longShortRatio"))
            if event_time is None or ratio is None or ratio <= 0.0:
                continue
            rows.append((event_time, ratio))
        return tuple(rows)

    def _ratio_history(
        self, path: str, symbol: str, period: str
    ) -> Tuple[Tuple[Tuple[datetime, float], ...], TransportResponse, Optional[Observed[float]]]:
        """Fetch a full ratio window; returns (rows, response, failure).

        ``rows`` = ``(event_time, ratio)`` pairs for rows carrying a valid ms
        timestamp and a finite positive ``longShortRatio`` (unordered — wire order
        is untrusted). ``failure`` is a graded ``Observed[float]`` when the
        fetch/decode fails, else None. ``response`` is always the live transport
        response (429/418 raise a shared cooldown before returning).
        """
        payload, response, failure = self._ratio_window(
            path, symbol, period, limit=_DIVERGENCE_HISTORY_LIMIT
        )
        if failure is not None:
            return (), response, failure
        return self._ratio_rows(payload), response, None

    def _divergence_failure_pair(
        self,
        failure: Observed[float],
        *,
        divergence_field: str = CROWD_TOP_DIVERGENCE_FIELD,
        z_field: str = CROWD_TOP_DIVERGENCE_Z_FIELD,
    ) -> Mapping[str, Observed[float]]:
        # Atomic pair: a single shortfall drops both derived fields fail-closed. The field
        # names are parameters (defaulting to the position-ratio pair) because D-3 produces a
        # second, unit-matched pair from the same derivation — one code path, two labellings,
        # so neither pair can drift into a private set of grading rules.
        return {
            divergence_field: failure,
            z_field: failure,
        }

    def _valid_observed(
        self,
        name: str,
        value: float,
        response: TransportResponse,
        event_time: datetime,
        *,
        available_at: Optional[datetime] = None,
    ) -> Observed[float]:
        if name not in PRODUCER_TO_SNAPSHOT_FIELD:
            raise RuntimeError(f"produced field has no freshness policy: {name}")
        return Observed(
            value,
            FieldMeta(
                source=SOURCE_NAME,
                event_time=event_time,
                received_time=response.received_time,
                received_monotonic=response.received_monotonic,
                sequence=None,
                quality=FieldQuality.VALID,
                errors=(),
                available_at=available_at or response.received_time,
                reception_status=ReceptionStatus.DELIVERED,
                coverage=(
                    "rolling_288x5m"
                    if "divergence" in name
                    else "point"
                ),
                calculation_version=(
                    "log_divergence_robust_z_v1"
                    if "divergence" in name
                    else "raw_v1"
                ),
            ),
        )

    def _request(self, path: str, parameters: Mapping[str, object]) -> TransportResponse:
        request = self._builder.rest(path, parameters)
        response = self._transport.fetch(request)
        if self._response_sink is not None:
            try:
                # Synchronous capture seals before the frame reads captured_at.
                # The sink gets immutable params and the identical response; no GET.
                self._response_sink(path, MappingProxyType(dict(parameters)), response)
            except Exception:  # optional evidence must preserve parsing/cooldown semantics
                logger.warning("public response evidence sink failed")
        if response.status_code in COOLDOWN_STATUS_CODES:
            raise CooldownRequired(
                status_code=response.status_code,
                retry_after_seconds=parse_retry_after(
                    response.headers, received_time=response.received_time
                ),
                path=path,
                received_time=response.received_time,
            )
        return response

    def _decode(
        self, response: TransportResponse, expected_type: type, *, allow_empty: bool = False
    ) -> Tuple[Optional[object], Optional[Observed[float]]]:
        if response.status_code != 200:
            return None, self._failure(
                response,
                FieldQuality.UNAVAILABLE,
                f"http_status:{response.status_code}",
            )
        text = response.body.strip()
        if not text:
            return None, self._failure(
                response, FieldQuality.MISSING, "empty_response"
            )
        try:
            payload = json.loads(text)
        except ValueError:
            return None, self._failure(
                response, FieldQuality.INVALID, "malformed_json"
            )
        if not isinstance(payload, expected_type):
            return None, self._failure(
                response,
                FieldQuality.INVALID,
                f"unexpected_payload_type:{type(payload).__name__}",
            )
        if not payload and not allow_empty:
            return None, self._failure(
                response, FieldQuality.MISSING, "empty_response"
            )
        return payload, None

    def _field(
        self,
        row: Mapping[str, object],
        response: TransportResponse,
        *,
        name: str,
        value_key: str,
        ts_key: str,
    ) -> Observed[float]:
        if name not in PRODUCER_TO_SNAPSHOT_FIELD:
            raise RuntimeError(f"produced field has no freshness policy: {name}")
        if value_key not in row:
            return self._failure(
                response, FieldQuality.INVALID, f"missing_key:{value_key}"
            )
        value = _parse_finite(row[value_key])
        if value is None:
            return self._failure(
                response, FieldQuality.INVALID, f"non_finite_value:{value_key}"
            )
        if _violates_domain(name, value):
            return self._failure(
                response, FieldQuality.INVALID, f"domain_violation:{name}"
            )
        event_time, ts_errors = _parse_epoch_ms(row.get(ts_key))
        if event_time is None:
            # A value without a verifiable source time must never grade VALID —
            # fail-closed at the producer, value dropped alongside the label.
            quality = (
                FieldQuality.UNKNOWN_TIME
                if "missing_source_timestamp" in ts_errors
                else FieldQuality.INVALID
            )
            return self._failure(response, quality, ts_errors[0])
        if (
            (event_time - response.received_time).total_seconds()
            > FUTURE_SKEW_TOLERANCE_SECONDS
        ):
            # Defence-in-depth: the builder guard also rejects future event_times,
            # but the producer must not emit a VALID lookahead observation. Same
            # tolerance as the quality contract — no dual standard.
            #
            # PRESERVE THE VALUE (2026-07-21 kill-flap root fix). The value already passed
            # every value-domain check above (finite, positive, in-domain) — the ONLY defect
            # is that its exchange ``event_time`` leads our receive clock by >1s, which for a
            # public exchange price is a CLIENT-CLOCK ARTIFACT (the exchange never sends a
            # future price), not a bad value. The grade stays INVALID (the lookahead contract
            # is untouched) and every VALID-gating consumer still rejects it exactly as before
            # (entry trigger/watcher, level book, strategy requirement, manage evidence, and
            # ``assess_quality`` itself all short-circuit on ``quality is not VALID`` and never
            # read the value of a non-VALID field). Keeping the value + event_time alongside the
            # INVALID grade lets the ONE consumer that KNOWS this is a clock artifact — the
            # real-time risk reducer marking an OPEN position (risk/portfolio_reducer.py::_mark,
            # bounded by the max plausible host-clock offset) — recover the freshest server mark
            # instead of fail-closing the kill on a drifting client clock. Dropping it (the old
            # ``_failure`` behaviour) flapped ``kill_entries`` every time the host clock stepped.
            return Observed(
                value,
                FieldMeta(
                    source=SOURCE_NAME,
                    event_time=event_time,
                    received_time=response.received_time,
                    received_monotonic=response.received_monotonic,
                    sequence=None,
                    quality=FieldQuality.INVALID,
                    errors=("future_source_timestamp",),
                    available_at=response.received_time,
                    reception_status=ReceptionStatus.DELIVERED,
                    coverage="5m_bucket" if "ratio" in name or "divergence" in name else "point",
                    calculation_version="raw_v1",
                ),
            )
        return Observed(
            value,
            FieldMeta(
                source=SOURCE_NAME,
                event_time=event_time,
                received_time=response.received_time,
                received_monotonic=response.received_monotonic,
                sequence=None,
                quality=FieldQuality.VALID,
                errors=(),
                available_at=response.received_time,
                reception_status=ReceptionStatus.DELIVERED,
                coverage="5m_bucket" if "ratio" in name or "divergence" in name else "point",
                calculation_version="raw_v1",
            ),
        )

    def _failure(
        self,
        response: TransportResponse,
        quality: FieldQuality,
        reason: str,
        *,
        available_at: Optional[datetime] = None,
    ) -> Observed[float]:
        return Observed(
            None,
            FieldMeta(
                source=SOURCE_NAME,
                event_time=None,
                received_time=response.received_time,
                received_monotonic=response.received_monotonic,
                sequence=None,
                quality=quality,
                errors=(reason,),
                available_at=available_at or response.received_time,
                reception_status=ReceptionStatus.MISSING,
                coverage="response",
                calculation_version="raw_v1",
            ),
        )


__all__ = [
    "BOOK_TICKER_PATH",
    "CORE_FIELD_NAMES",
    "CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD",
    "CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD",
    "CROWD_TOP_DIVERGENCE_FIELD",
    "CROWD_TOP_DIVERGENCE_Z_FIELD",
    "DEPTH_PATH",
    "GLOBAL_LSR_PATH",
    "FUNDING_RATE_HISTORY_PATH",
    "KLINES_PATH",
    "OPEN_INTEREST_PATH",
    "PREMIUM_INDEX_PATH",
    "SOURCE_NAME",
    "TAKER_RATIO_PATH",
    "TOP_ACCOUNT_LSR_PATH",
    "TOP_LONG_SHORT_RATIO_FIELD",
    "TOP_LSR_PATH",
    "WEAPON_OWNED_FRESHNESS_FIELDS",
    "BinancePublicRestSource",
    "BookTickerQuote",
    "book_ticker_from_payload",
    "depth_to_book",
    "klines_to_candles",
]
