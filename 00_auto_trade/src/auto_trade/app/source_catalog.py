"""Native REST evidence capture and cutoff-aware metadata for the scan owner.

No fetching occurs here. The synchronous source hook records TransportResponse.body
as UTF-8 before decoding it. The public transport already decoded the wire bytes;
these are exact adapter-visible text bytes, not a claim of wire-byte preservation.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import math
import sqlite3
import threading
from typing import Callable, Iterable, Mapping
from uuid import uuid4

from auto_trade.storage.source_availability import (
    LANE_WRITE_BUDGET,
    SourceAvailabilityStore,
    SourceMetricRead,
    WriteDeadline,
    is_write_contention,
    source_revision_id,
)
from auto_trade.market_data.models import SourceAvailability, SourceMetricIdentity, Timeframe, timeframe_seconds
from auto_trade.market_data.source_fields import field_freshness_policy
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    AGG_TRADES_PATH, BOOK_TICKER_PATH, DEPTH_PATH, FUNDING_RATE_HISTORY_PATH,
    FUNDING_RATE_INFO_PATH, GLOBAL_LSR_PATH, KLINES_PATH, OPEN_INTEREST_HIST_PATH,
    OPEN_INTEREST_PATH, PREMIUM_INDEX_PATH, TAKER_RATIO_PATH, TOP_ACCOUNT_LSR_PATH,
    TOP_LSR_PATH, klines_to_candles,
)
from auto_trade.market_data.sources.provider_models import (
    MAX_PAYLOAD_BYTES, ParsedSourceMetric, ProviderPayloadError, _decode_payload,
    _digest, _number,
)

logger = logging.getLogger(__name__)
UTC = timezone.utc
_RATIOS = {
    GLOBAL_LSR_PATH: ("global_account_long_short_ratio", "longShortRatio", "all_positioned_accounts"),
    TOP_ACCOUNT_LSR_PATH: ("top_account_long_short_ratio", "longShortRatio", "top_margin_accounts"),
    TOP_LSR_PATH: ("top_position_long_short_ratio", "longShortRatio", "positions_of_top_margin_accounts"),
    TAKER_RATIO_PATH: ("taker_buy_sell_volume_ratio", "buySellRatio", "aggressor_base_volume"),
}
_METRICS = {
    PREMIUM_INDEX_PATH: ("mark_price", "index_price", "funding_rate_snapshot", "basis_fraction", "funding_schedule_snapshot"),
    OPEN_INTEREST_PATH: ("open_interest_quantity",),
    FUNDING_RATE_HISTORY_PATH: ("funding_settlement_history",),
    FUNDING_RATE_INFO_PATH: ("funding_interval_adjustment_snapshot",),
    KLINES_PATH: ("ohlcv_window",),
    BOOK_TICKER_PATH: ("book_ticker_snapshot",),
    DEPTH_PATH: ("depth_snapshot",),
    AGG_TRADES_PATH: ("aggregate_trades_window",),
    # U4: the venue's own OI history. Unlike the /futures/data RATIO endpoints below (whose
    # metric is the latest point) the whole returned WINDOW is the metric here — the value of
    # this endpoint over ``openInterest`` is precisely that it carries the past, and keeping
    # only its newest bucket would make it a more expensive duplicate of the point snapshot.
    OPEN_INTEREST_HIST_PATH: ("open_interest_history",),
    **{path: (definition[0],) for path, definition in _RATIOS.items()},
}
_PARAMS = {
    PREMIUM_INDEX_PATH: {"symbol"}, OPEN_INTEREST_PATH: {"symbol"},
    FUNDING_RATE_HISTORY_PATH: {"symbol", "limit", "startTime", "endTime"},
    FUNDING_RATE_INFO_PATH: set(),
    KLINES_PATH: {"symbol", "interval", "limit", "startTime", "endTime"},
    BOOK_TICKER_PATH: {"symbol"}, DEPTH_PATH: {"symbol", "limit"},
    AGG_TRADES_PATH: {"symbol", "limit", "fromId", "startTime", "endTime"},
    OPEN_INTEREST_HIST_PATH: {"symbol", "period", "limit", "startTime", "endTime"},
    **{path: {"symbol", "period", "limit", "startTime", "endTime"} for path in _RATIOS},
}
_PERIOD_SECONDS = {"5m": 300, "15m": 900, "30m": 1800, "1h": 3600,
                   "2h": 7200, "4h": 14400, "6h": 21600, "12h": 43200, "1d": 86400}


def _aware(stamp: datetime) -> datetime:
    if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("source catalog clock must be aware")
    return stamp.astimezone(UTC)


def _milliseconds(value: object) -> datetime:
    if type(value) is not int or value < 1_000_000_000_000:
        raise ProviderPayloadError("invalid_millisecond_timestamp")
    try:
        return datetime.fromtimestamp(value / 1000, UTC)
    except (ValueError, OverflowError, OSError):
        raise ProviderPayloadError("invalid_millisecond_timestamp") from None


def _ordered(stamps: list[datetime]) -> None:
    if any(right <= left for left, right in zip(stamps, stamps[1:])):
        raise ProviderPayloadError("duplicate_or_unsorted_event_time")


def _positive(value: object) -> float:
    number = _number(value, string=True)
    if number <= 0:
        raise ProviderPayloadError("nonpositive_price_or_ratio")
    return number


class BinanceSourceCatalog:
    """Synchronous sink; append-only store owns commit/seal and revision selection.

    ``availability_for(symbol, decision_at=snapshot.captured_at)`` is the scan seam.
    It never fetches, seals, or changes a cutoff. ``readings_for`` also exposes
    ambiguous revisions for diagnostics (their availability can be None).
    """

    def __init__(self, store: SourceAvailabilityStore | None, *, symbols: Iterable[str],
                 clock: Callable[[], datetime], snapshot_max_age_seconds: float = 60.0,
                 provenance: str = "native_rest") -> None:
        self.store = store
        self._symbols = tuple(sorted(set(symbols)))
        if not self._symbols or any(not symbol.isalnum() or not symbol.isupper()
                or not symbol.endswith(("USDT", "USDC")) for symbol in self._symbols):
            raise ValueError("source catalog requires explicit USD-M symbols")
        if (type(snapshot_max_age_seconds) not in (int, float)
                or not math.isfinite(snapshot_max_age_seconds) or snapshot_max_age_seconds <= 0):
            raise ValueError("invalid source snapshot expiry")
        if provenance not in {"native_rest", "injected_transport"}:
            raise ValueError("unknown transport provenance")
        self._clock = clock
        self._snapshot_age = float(snapshot_max_age_seconds)
        self._provenance = provenance
        # SHORT STATE LOCK — never held across SQLite (HF11b (b)). It used to wrap the whole of
        # ``_capture``, i.e. every append AND, in ``readings_for``, ~22 read connections per
        # symbol. That made one lane's capture wait on another lane's sqlite work through a lock
        # with no timeout, and HF11's longer write budget multiplied exactly that wait. Now it
        # guards only counter/identity mutation, which is microseconds, so the sole thing a lane
        # capture can queue behind is the store's own writer lock — which HAS a lane budget.
        self._lock = threading.RLock()
        self._counts: Counter[str] = Counter()
        self._endpoint_counts: Counter[str] = Counter()
        self._identities: dict[str, dict[str, SourceMetricIdentity]] = {s: {} for s in self._symbols}
        self._last_reason = "store_unavailable" if store is None else "no_response_captured"
        self._first_receipt: datetime | None = None
        self._last_receipt: datetime | None = None
        self._last_seal: datetime | None = None
        self._restore_identities()

    def _restore_identities(self) -> None:
        if self.store is None:
            return
        try:
            # Series definitions only; do not scan raw payloads or historical rows.
            with self.store.read_only_connection() as con:
                rows = con.execute("SELECT identity_json FROM source_series WHERE "
                    "json_extract(identity_json, '$.provider')='binance' AND "
                    "json_extract(identity_json, '$.method_version')=?",
                    (f"native_catalog_v1:{self._provenance}",)).fetchall()
            for row in rows:
                identity = SourceMetricIdentity(**json.loads(row[0]))
                for symbol in self._symbols:
                    if identity.population.endswith(f":{symbol}") and identity.metric != "rest_response":
                        self._identities[symbol][identity.digest] = identity
        except Exception as exc:
            self._counts["read_failures"] += 1  # __init__ only; no other thread exists yet
            self._last_reason = "catalog_restore_failed"
            logger.warning("native source catalog restore failed: %s", type(exc).__name__)

    def _identity(self, symbol: str, path: str, params: Mapping, metric: str) -> SourceMetricIdentity:
        period = str(params.get("interval", params.get("period", "snapshot")))
        population = _RATIOS[path][2] if path in _RATIOS else "binance_usdm_public_market"
        if metric == "funding_settlement_history":
            period, population = "venue_settlements", "venue_settled_funding_events"
        elif metric == "funding_rate_snapshot":
            population = "premium_index_rate_snapshots_not_cash_settlements"
        elif metric == "depth_snapshot":
            population = "returned_order_book_levels"
        unit = "structured"
        if metric in {"mark_price", "index_price"}:
            unit = symbol[-4:]
        elif metric == "open_interest_quantity":
            unit = symbol[:-4]
        elif metric in {"funding_rate_snapshot", "basis_fraction"}:
            unit = "fraction"
        elif path in _RATIOS and metric != "rest_response":
            unit = "ratio"
        elif metric == "funding_interval_adjustment_snapshot":
            unit = "hours_and_rate_limits"
        definition = {"path": path, "symbol": symbol, "period": period}
        # Level count changes the population; pagination does not define a series.
        if path == DEPTH_PATH:
            definition["limit"] = params.get("limit")
        return SourceMetricIdentity("binance", metric, symbol[:-4], None, "binance_usdm",
            f"{population}:{symbol}", "endpoint_schema_v1", period, _digest(definition), unit,
            f"native_catalog_v1:{self._provenance}")

    def _delivery(self, *, symbol: str, path: str, params: Mapping, metric: str,
                  response: TransportResponse, raw: bytes, receipt: str, value: object,
                  domain: dict, start: datetime | None = None, end: datetime | None = None,
                  status: str = "current", reason: str = "received_observation",
                  admissibility: str = "usable", expiry: datetime | None = None,
                  proxy: bool = False) -> ParsedSourceMetric:
        identity = self._identity(symbol, path, params, metric)
        raw_digest = hashlib.sha256(raw).hexdigest()
        if domain["transport_origin"] != "native_rest":
            admissibility, reason = "unusable", "non_native_transport_evidence"
        if end is None and metric != "rest_response" and status == "current":
            admissibility, reason = "unusable", "source_event_time_not_published"
        coordinates = {"start": None if start is None else start.isoformat(),
                       "end": None if end is None else end.isoformat()}
        if start is None and end is None:
            # Raw evidence keeps exact-response coordinates. An untimestamped
            # normalized point uses its meaning, so JSON formatting cannot refresh it.
            coordinates["response_digest" if metric == "rest_response" else "content_digest"] = (
                raw_digest if metric == "rest_response" else _digest([value, domain, status]))
        domain_digest = _digest(domain)
        metadata = SourceAvailability(
            identity=identity, observation_key=_digest([identity.digest, coordinates]),
            evidence_kind="proxy" if proxy else "observation",
            measurement_start=start, measurement_end=end, model_issued_at=None,
            forecast_target_start=None, forecast_target_end=None,
            computed_at=None, published_at=None, received_at=response.received_time,
            available_at=response.received_time,
            revision_id="semantic-content-pending",
            supersedes_revision_id=None, revision_order=None,
            receipt_id=_digest([receipt, identity.digest, coordinates]), raw_digest=raw_digest,
            status=status, coverage_basis=str(domain["basis"]), coverage_domain_digest=domain_digest,
            coverage_numerator=domain.get("observed_count"), coverage_denominator=domain.get("expected_count"),
            exhaustive=False, proxy_definition_digest=_digest({"formula": "(mark-index)/index"}) if proxy else None,
            computation_admissibility=admissibility, admissibility_reason=reason,
            expires_at=expiry, historical_visibility="received_only",
        )
        metadata = replace(metadata, revision_id=source_revision_id(metadata, value=value, coverage_domain=domain))
        return ParsedSourceMetric(metadata, value, raw, domain)

    def _append(self, parsed: ParsedSourceMetric, symbol: str, deadline: WriteDeadline) -> None:
        """One durable delivery. The sqlite call is made OUTSIDE the catalog's state lock."""
        sealed = self.store.append(**parsed.append_arguments(), deadline=deadline)
        with self._lock:
            self._last_seal = sealed.available_at
            self._counts["metric_receipts_sealed"] += 1
            if sealed.identity.metric != "rest_response":
                self._identities[symbol][sealed.identity.digest] = sealed.identity

    def capture_response(self, path: str, parameters: Mapping[str, object], response: TransportResponse) -> None:
        """Capture exactly this fetched response; failure is diagnostic, never a retry.

        Runs SYNCHRONOUSLY inside ``binance_rest._request``, which the reducer lanes share via
        ``book_source=source`` — so this method's worst case is added to an entry/exit/manage/kill
        tick. ONE deadline is built here and handed to every write of the capture, which is what
        stops a 6-metric endpoint from costing six budgets (HF11b (a)).
        """
        with self._lock:
            self._counts["responses_seen"] += 1
        try:
            self._capture(path, parameters, response, WriteDeadline(LANE_WRITE_BUDGET))
        except Exception as exc:
            with self._lock:
                self._counts["capture_failures"] += 1
                self._last_reason = "source_capture_failed"
            # The exception TYPE, never its message: a store/vendor error text can carry a path
            # or a payload fragment (locked by
            # ``test_store_failure_diagnostics_do_not_change_returned_fields_or_leak_errors``).
            # The type alone separates a lock refusal (OperationalError) from a schema refusal
            # (ValueError). WHICH lock lost, and how many metrics went with it, is counted —
            # by the store (``write_contention``) and by ``metric_writes_lost`` below.
            logger.warning("native source response capture failed: %s", type(exc).__name__)

    def _bump(self, name: str, amount: int = 1) -> None:
        """One guarded counter mutation — the lock is taken for this and nothing else."""
        with self._lock:
            self._counts[name] += amount

    def _note(self, reason: str) -> None:
        with self._lock:
            self._last_reason = reason

    def _append_bounded(self, parsed: ParsedSourceMetric, symbol: str, deadline: WriteDeadline,
                        *, counter: str) -> bool:
        """Append one delivery; a LOCK refusal costs this metric only, and is counted.

        HF11b (e). The capture used to abort on the first failing append, so one lost write took
        every later metric of the endpoint with it and the diagnostics counted ONE failure for
        what was up to six — ``metrics 3..N`` were never even attempted, yet nothing said so.
        Each metric now stands or falls on its own and every fall is a count.

        A spent deadline is NOT short-circuited here: the store still tries, with a 50 ms floor,
        because an uncontended write that costs 50 ms is worth more than a receipt thrown away
        for being 401 ms late. What a spent deadline removes is the WAITING, not the attempt.
        """
        try:
            self._append(parsed, symbol, deadline)
        except sqlite3.OperationalError as exc:
            if not is_write_contention(exc):
                # A broken store (no such table, disk I/O error) is not contention and must not
                # be filed as such — it aborts the capture and is reported as a capture failure.
                raise
            # Which lock lost is counted by the store itself (``write_contention`` → queue/db);
            # here we count the EVIDENCE lost, per metric, so the two can be reconciled.
            self._bump(counter)
            self._note("source_write_contention")
            return False
        return True

    def _capture(self, path: str, parameters: Mapping[str, object], response: TransportResponse,
                 deadline: WriteDeadline) -> None:
        if path not in _METRICS or not isinstance(response, TransportResponse):
            self._bump("unsupported_requests")
            self._note("unsupported_request")
            return
        params = dict(parameters)
        if set(params) - _PARAMS[path] or any(type(v) not in (str, int) for v in params.values()):
            raise ValueError("invalid public evidence parameters")
        symbols = self._symbols if path == FUNDING_RATE_INFO_PATH else (params.get("symbol"),)
        if any(symbol not in self._symbols for symbol in symbols):
            raise ValueError("source symbol is outside catalog")
        received = _aware(response.received_time)
        with self._lock:
            self._first_receipt = self._first_receipt or received
            self._last_receipt = received
            self._endpoint_counts[path] += 1
        if self.store is None:
            self._bump("store_unavailable")
            self._note("store_unavailable")
            return
        if not isinstance(response.body, str):
            raise ValueError("adapter response body must be text")
        raw = response.body.encode("utf-8")
        if len(raw) > MAX_PAYLOAD_BYTES:
            self._bump("oversized_responses")
            self._note("response_size_limit")
            return
        origin = self._provenance
        if any(name.lower().startswith("x-auto-trade-") for name, _ in response.headers):
            origin = "non_native_response"
        if origin != "native_rest":
            self._bump("non_native_responses")
        receipt = uuid4().hex
        base = {"basis": "response", "endpoint": path, "transport_origin": origin,
                "raw_encoding": "adapter_visible_text_utf8", "http_status": response.status_code,
                "quote_asset": symbols[0][-4:], "coverage_exhaustive": False}
        # First persist the exact text, including errors/empty/malformed JSON.
        for symbol in symbols:
            if self._append_bounded(self._delivery(symbol=symbol, path=path, params=params,
                metric="rest_response", response=response, raw=raw, receipt=receipt,
                value=None, domain={**base, "quote_asset": symbol[-4:], "request_parameters": params},
                reason="raw_response_evidence_only", admissibility="unusable"), symbol, deadline,
                counter="raw_writes_lost"):
                self._bump("raw_responses_sealed")
        status = ("current" if response.status_code == 200 else
                  "auth_required" if response.status_code in {401, 403} else
                  "rate_limited" if response.status_code in {418, 429} else "error")
        document = None
        if status == "current":
            if not raw.strip():
                status = "missing"
            else:
                try:
                    document = _decode_payload(raw)
                except ProviderPayloadError:
                    status = "invalid"
        metric_statuses = []
        for symbol in symbols:
            for metric in _METRICS[path]:
                try:
                    parsed = self._normalize(symbol, path, params, metric, response, raw, receipt, base, document, status)
                except (ValueError, TypeError, KeyError, OverflowError):
                    self._bump("parse_failures")
                    parsed = self._delivery(symbol=symbol, path=path, params=params, metric=metric,
                        response=response, raw=raw, receipt=receipt, value=None, domain=base,
                        status="invalid", reason="invalid_endpoint_payload", admissibility="unusable")
                if not self._append_bounded(parsed, symbol, deadline, counter="metric_writes_lost"):
                    continue
                metric_statuses.append(parsed.availability.status)
                self._bump(f"metrics_{parsed.availability.status}")
        self._bump(f"responses_{status}")
        if not metric_statuses:
            # Every metric of this endpoint was lost: saying "captured" would be a lie the next
            # reader has no way to detect.
            self._note("source_write_contention")
            return
        self._note("invalid_endpoint_payload" if set(metric_statuses) == {"invalid"} else
                   "partial_endpoint_payload" if "invalid" in metric_statuses else
                   "captured" if status == "current" else status)

    def _normalize(self, symbol, path, params, metric, response, raw, receipt, base, document, status):
        domain = {**base, "quote_asset": symbol[-4:]}
        value = None
        start = end = None
        reason, admissibility = "received_observation", "usable"
        expiry = None
        proxy = metric == "basis_fraction"
        if status != "current":
            return self._delivery(symbol=symbol, path=path, params=params, metric=metric,
                response=response, raw=raw, receipt=receipt, value=None, domain=domain,
                status=status, reason=status, admissibility="unusable", proxy=proxy)
        if path in {PREMIUM_INDEX_PATH, OPEN_INTEREST_PATH, BOOK_TICKER_PATH, DEPTH_PATH}:
            if not isinstance(document, dict) or document.get("symbol", symbol) != symbol:
                raise ProviderPayloadError("response_symbol_mismatch")
            stamp = document.get("T") if path == DEPTH_PATH else document.get("time")
            start = end = None if stamp is None else _milliseconds(stamp)
            domain.update(basis="point_snapshot", observed_count=1, expected_count=1)
            if metric in {"mark_price", "index_price"}:
                value = _positive(document["markPrice" if metric == "mark_price" else "indexPrice"])
            elif metric == "funding_rate_snapshot":
                value = _number(document["lastFundingRate"], nonnegative=False, string=True)
                domain["sampling_semantics"] = "premium_index_snapshot_even_when_sampled_on_8h_grid_not_settlement"
            elif metric == "basis_fraction":
                mark, index = _positive(document["markPrice"]), _positive(document["indexPrice"])
                value = (mark - index) / index
                domain["formula"] = "(mark-index)/index"
            elif metric == "funding_schedule_snapshot":
                target = _milliseconds(document["nextFundingTime"])
                value = {"next_funding_at": target.isoformat()}
                domain["time_semantics"] = "observed_schedule_target_not_realized_settlement"
            elif metric == "open_interest_quantity":
                value = _number(document["openInterest"], string=True)
                domain["notional_conversion"] = "none_base_quantity_not_usdt"
            elif metric == "book_ticker_snapshot":
                value = {key: (_positive(document[key]) if key.endswith("Price") else _number(document[key], string=True))
                         for key in ("bidPrice", "askPrice", "bidQty", "askQty")}
                if value["bidPrice"] > value["askPrice"]:
                    raise ProviderPayloadError("crossed_book")
            else:
                value = self._depth(document)
                domain.update(basis="returned_book_levels", observed_count=len(value["bids"]) + len(value["asks"]),
                              expected_count=None, level_limit=params.get("limit"), full_price_band_coverage="unknown")
            age = self._snapshot_age
            field = {"open_interest_quantity": "open_interest", "funding_rate_snapshot": "funding_rate"}.get(metric)
            if field:
                age = field_freshness_policy(field).max_event_age_seconds
            expiry = (end or response.received_time) + timedelta(seconds=age)
        elif path == FUNDING_RATE_INFO_PATH:
            if not isinstance(document, list) or any(not isinstance(row, dict) for row in document):
                raise ProviderPayloadError("funding_info_array_required")
            rows = [row for row in document if row.get("symbol") == symbol]
            if len(rows) > 1:
                raise ProviderPayloadError("duplicate_funding_info_symbol")
            if not rows:
                status, reason, admissibility = "missing", "no_adjustment_entry_no_inferred_8h", "unusable"
            else:
                row = rows[0]
                hours = row["fundingIntervalHours"]
                if type(hours) is not int or hours <= 0:
                    raise ProviderPayloadError("invalid_funding_interval")
                value = {"fundingIntervalHours": hours,
                         "adjustedFundingRateCap": _number(row["adjustedFundingRateCap"], nonnegative=False, string=True),
                         "adjustedFundingRateFloor": _number(row["adjustedFundingRateFloor"], nonnegative=False, string=True)}
            expiry = response.received_time + timedelta(seconds=300)
            domain["time_semantics"] = "received_only_untimestamped_adjustment_snapshot"
        else:
            value, start, end, extra = self._window(symbol, path, params, document, response.received_time)
            domain.update(extra)
            if value is None:
                status, reason, admissibility = "missing", "empty_observation_window", "unusable"
            if domain.get("missing_intervals"):
                reason, admissibility = "window_contains_gaps", "partial"
            if path == AGG_TRADES_PATH:
                reason, admissibility = "aggregate_trade_window_completeness_unproven", "partial"
            if end is not None and path != FUNDING_RATE_HISTORY_PATH:
                age = _PERIOD_SECONDS.get(str(params.get("period")), self._snapshot_age)
                if path == OPEN_INTEREST_HIST_PATH:
                    # Same aggregation lag allowance as the ratio windows: the venue publishes a
                    # bucket after it closes, so a freshness bound of exactly one period is
                    # unsatisfiable by construction (the identical argument the ratio branch makes).
                    age = max(age * 2 + 60, field_freshness_policy("open_interest").max_event_age_seconds)
                if path in _RATIOS:
                    age = max(age * 2 + 60, field_freshness_policy(
                        "taker_buy_sell_ratio" if path == TAKER_RATIO_PATH else "long_short_ratio").max_event_age_seconds)
                if path == KLINES_PATH:
                    age = timeframe_seconds(Timeframe(params["interval"])) * 2
                expiry = end + timedelta(seconds=age)
        return self._delivery(symbol=symbol, path=path, params=params, metric=metric,
            response=response, raw=raw, receipt=receipt, value=value, domain=domain, start=start, end=end,
            status=status, reason=reason, admissibility=admissibility, expiry=expiry, proxy=proxy)

    @staticmethod
    def _depth(document):
        value = {}
        update = document["lastUpdateId"]
        if type(update) is not int or update < 0:
            raise ProviderPayloadError("invalid_depth_update_id")
        value["lastUpdateId"] = update
        for side in ("bids", "asks"):
            rows = document[side]
            if not isinstance(rows, list) or not rows or len(rows) > 1000:
                raise ProviderPayloadError("invalid_depth_levels")
            levels = []
            for row in rows:
                if not isinstance(row, list) or len(row) != 2:
                    raise ProviderPayloadError("invalid_depth_level")
                levels.append([_positive(row[0]), _number(row[1], string=True)])
            prices = [row[0] for row in levels]
            if any((b >= a if side == "bids" else b <= a) for a, b in zip(prices, prices[1:])):
                raise ProviderPayloadError("unsorted_depth")
            value[side] = levels
        if value["bids"][0][0] >= value["asks"][0][0]:
            raise ProviderPayloadError("crossed_depth")
        return value

    @staticmethod
    def _window(symbol, path, params, document, received):
        if not isinstance(document, list) or len(document) > 5000:
            raise ProviderPayloadError("bounded_timeseries_array_required")
        domain = {"basis": "returned_observations", "observed_count": len(document), "expected_count": None}
        if not document:
            return None, None, None, domain
        if path == KLINES_PATH:
            timeframe = Timeframe(params["interval"])
            candles = klines_to_candles(document, timeframe=timeframe)
            closed = [bar for bar in candles if bar.close_time <= received]
            domain.update(basis="closed_bar_window", interval=timeframe.value,
                          forming_bars_excluded=len(candles) - len(closed))
            if not closed:
                domain["observed_count"] = 0
                return None, None, None, domain
            seconds = timeframe_seconds(timeframe)
            missing = []
            for a, b in zip(closed, closed[1:]):
                stamp = a.open_time + timedelta(seconds=seconds)
                while stamp < b.open_time:
                    if len(missing) >= 5000:
                        raise ProviderPayloadError("gap_domain_size_limit")
                    missing.append(stamp.isoformat())
                    stamp += timedelta(seconds=seconds)
            value = [{"open_time": bar.open_time.isoformat(), "close_time": bar.close_time.isoformat(),
                      "open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close,
                      "base_volume": bar.volume, "quote_volume": bar.quote_volume,
                      "trade_count": bar.trade_count, "taker_buy_base_volume": bar.taker_buy_volume,
                      "taker_buy_quote_volume": bar.taker_buy_quote_volume} for bar in closed]
            domain.update(observed_count=len(closed), expected_count=len(closed) + len(missing),
                          missing_intervals=missing, base_unit=symbol[:-4], quote_unit=symbol[-4:])
            return value, closed[0].open_time, closed[-1].close_time, domain
        rows, stamps = [], []
        for row in document:
            if not isinstance(row, dict) or row.get("symbol", symbol) != symbol:
                raise ProviderPayloadError("invalid_series_symbol_or_row")
            timestamp_key = "fundingTime" if path == FUNDING_RATE_HISTORY_PATH else "T" if path == AGG_TRADES_PATH else "timestamp"
            stamp = _milliseconds(row[timestamp_key])
            stamps.append(stamp)
            if path == FUNDING_RATE_HISTORY_PATH:
                rows.append({"fundingTime": row["fundingTime"],
                    "fundingRate": _number(row["fundingRate"], nonnegative=False, string=True),
                    "markPrice": _positive(row["markPrice"])})
                domain["time_semantics"] = "actual_venue_settlement_events_not_8h_snapshot_or_position_cash"
            elif path == AGG_TRADES_PATH:
                if type(row["a"]) is not int or row["a"] < 0 or type(row["m"]) is not bool:
                    raise ProviderPayloadError("invalid_aggregate_trade_id_or_side")
                rows.append({"aggregate_id": row["a"], "time": row["T"], "price": _positive(row["p"]),
                             "base_quantity": _number(row["q"], string=True), "buyer_is_maker": row["m"]})
            elif path == OPEN_INTEREST_HIST_PATH:
                rows.append({"timestamp": row["timestamp"],
                             "sum_open_interest": _positive(row["sumOpenInterest"]),
                             "sum_open_interest_value": _positive(row["sumOpenInterestValue"])})
                domain["notional_conversion"] = "base_quantity_and_quote_value_both_reported"
            else:
                rows.append({"timestamp": row["timestamp"], "value": _positive(row[_RATIOS[path][1]])})
        # Several aggregate trades can share an event millisecond; their proven ID orders them.
        if path == AGG_TRADES_PATH:
            if any(b < a for a, b in zip(stamps, stamps[1:])) or any(
                    b["aggregate_id"] <= a["aggregate_id"] for a, b in zip(rows, rows[1:])):
                raise ProviderPayloadError("unsorted_aggregate_trades")
        else:
            _ordered(stamps)
        if path == OPEN_INTEREST_HIST_PATH:
            period = str(params.get("period"))
            if period not in _PERIOD_SECONDS:
                raise ProviderPayloadError("unsupported_ratio_period")
            domain["period"] = period
            domain["sample_clock_semantics"] = "vendor_timestamp_period_bucket_boundaries_unproven"
            domain["basis"] = "returned_observations"
        if path in _RATIOS:
            period = str(params.get("period"))
            if period not in _PERIOD_SECONDS:
                raise ProviderPayloadError("unsupported_ratio_period")
            domain["period"] = period
            domain["sample_clock_semantics"] = "vendor_timestamp_period_bucket_boundaries_unproven"
            # Preserve latest point as the metric; earlier rows are raw evidence, not
            # an invented continuous integral or top-position/account conversion.
            domain["observed_count"] = 1
            domain["expected_count"] = 1
            domain["basis"] = "latest_returned_point"
            return rows[-1]["value"], stamps[-1], stamps[-1], domain
        return rows, stamps[0], stamps[-1], domain

    def readings_for(self, symbol: str, *, decision_at: datetime) -> tuple[SourceMetricRead, ...]:
        """Read durable visibility at the caller's cutoff; no latest-value cache override."""
        _aware(decision_at)
        if symbol not in self._identities:
            raise ValueError("source symbol is outside catalog")
        if self.store is None:
            return ()
        # SNAPSHOT under the lock, READ outside it (HF11b (b)). Holding the catalog lock across
        # the store read made every reducer lane's synchronous capture wait for the whole scan
        # lane's read. The snapshot is a list, so a concurrent capture adding a series cannot
        # mutate it mid-iteration either.
        with self._lock:
            identities = sorted(self._identities[symbol].values(), key=lambda item: item.digest)
        # ONE read connection for the whole symbol (I1). This used to open one read connection per
        # identity — 21~23 per symbol on the live store, ~110 open/close per scan tick against a
        # 2.5 GB database: 52~95 ms per symbol, against 8~10 ms for the same readings through
        # ``latest_many`` (실측 2026-09-14). One ``BEGIN`` also makes the symbol's readings one
        # consistent snapshot instead of 21 independent ones.
        readings = []
        try:
            readings = list(self.store.latest_many(identities, decision_at=decision_at))
        except Exception as exc:
            self._bump("read_failures")
            self._note("catalog_read_failed")
            logger.warning("native source catalog read failed: %s", type(exc).__name__)
            return ()
        self._bump("ambiguous_readings",
                   sum(read.status == "unknown" and read.availability is None for read in readings))
        return tuple(readings)

    def availability_for(self, symbol: str, *, decision_at: datetime) -> tuple[SourceAvailability, ...]:
        """Metadata for SymbolSnapshot.source_availability; never advances captured_at.

        Only sealed metadata visible at cutoff is returned. Stale/invalid/missing
        facts retain their original evidence; shared eligible_for_decision grades it.
        Ambiguous revisions have no selected availability: use readings_for/diagnostics.
        """
        return tuple(read.availability for read in self.readings_for(symbol, decision_at=decision_at)
                     if read.availability is not None and read.availability.available_at <= decision_at)

    def diagnostics(self) -> dict:
        """Bounded production diagnostics: no raw body, headers, URL or exception text."""
        with self._lock:
            return {"store_available": self.store is not None, "provenance": self._provenance,
                    "last_reason": self._last_reason, "counts": dict(self._counts),
                    "responses_by_endpoint": dict(self._endpoint_counts),
                    "series_by_symbol": {s: len(v) for s, v in self._identities.items()},
                    "first_received_at": self._first_receipt, "last_received_at": self._last_receipt,
                    "last_sealed_at": self._last_seal,
                    "scope": "native_rest_responses_only_ws_and_cash_not_captured"}
