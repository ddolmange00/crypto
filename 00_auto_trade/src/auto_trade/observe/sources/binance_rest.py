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

Requests are built exclusively through the allowlist SSOT
(:class:`auto_trade.infra.market_data.PublicMarketDataRequestBuilder`) and
executed by an injected transport — this module performs no network I/O.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from typing import List, Mapping, Optional, Tuple

from auto_trade.infra.market_data import PublicMarketDataRequestBuilder
from auto_trade.observe.health import FUTURE_SKEW_TOLERANCE_SECONDS
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed
from auto_trade.observe.sources.base import (
    COOLDOWN_STATUS_CODES,
    CooldownRequired,
    PublicRestTransport,
    TransportResponse,
    parse_retry_after,
)


SOURCE_NAME = "binance_usdm_public_rest"

PREMIUM_INDEX_PATH = "/fapi/v1/premiumIndex"
OPEN_INTEREST_PATH = "/fapi/v1/openInterest"
GLOBAL_LSR_PATH = "/futures/data/globalLongShortAccountRatio"
TAKER_RATIO_PATH = "/futures/data/takerlongshortRatio"

CORE_FIELD_NAMES = (
    "mark_price",
    "funding_rate",
    "long_short_ratio",
    "taker_buy_sell_ratio",
    "open_interest",
)

_PREMIUM_FIELD_KEYS = (
    ("mark_price", "markPrice"),
    ("funding_rate", "lastFundingRate"),
)
# Legacy default sampling window for both positioning-ratio endpoints
# (binance_live_client.py:504,632).
_DEFAULT_RATIO_PERIOD = "5m"
# Mirrors the public-stream symbol shape enforced by the allowlist SSOT
# (auto_trade/infra/market_data.py:39 ``_SYMBOL``) so malformed symbols fail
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
    "open_interest": (0.0, True),
    "long_short_ratio": (0.0, False),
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
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc), ()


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
    ) -> None:
        self._transport = transport
        self._builder = request_builder or PublicMarketDataRequestBuilder.binance_usdm()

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
        response = self._request(
            path, {"symbol": symbol, "period": period, "limit": 1}
        )
        payload, failure = self._decode(response, list)
        if failure is not None:
            return {field_name: failure}
        if any(not isinstance(row, dict) for row in payload):
            return {
                field_name: self._failure(
                    response, FieldQuality.INVALID, "malformed_row"
                )
            }
        # Never trust wire ordering: select the newest row by source timestamp
        # (ascending, descending and single-row payloads all resolve identically).
        timed_rows: List[Tuple[datetime, Mapping[str, object]]] = []
        for candidate in payload:
            row_time, _ = _parse_epoch_ms(candidate.get("timestamp"))
            if row_time is not None:
                timed_rows.append((row_time, candidate))
        if timed_rows:
            row = max(timed_rows, key=lambda item: item[0])[1]
        elif len(payload) == 1:
            # Trivially the latest; ``_field`` grades the failed timestamp below.
            row = payload[0]
        else:
            return {
                field_name: self._failure(
                    response, FieldQuality.INVALID, "indeterminate_latest_row"
                )
            }
        return {
            field_name: self._field(
                row, response, name=field_name, value_key=value_key, ts_key="timestamp"
            )
        }

    def _request(self, path: str, parameters: Mapping[str, object]) -> TransportResponse:
        request = self._builder.rest(path, parameters)
        response = self._transport.fetch(request)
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
        self, response: TransportResponse, expected_type: type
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
        if not payload:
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
            return self._failure(
                response, FieldQuality.INVALID, "future_source_timestamp"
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
            ),
        )

    def _failure(
        self, response: TransportResponse, quality: FieldQuality, reason: str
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
            ),
        )


__all__ = [
    "CORE_FIELD_NAMES",
    "GLOBAL_LSR_PATH",
    "OPEN_INTEREST_PATH",
    "PREMIUM_INDEX_PATH",
    "SOURCE_NAME",
    "TAKER_RATIO_PATH",
    "BinancePublicRestSource",
]
