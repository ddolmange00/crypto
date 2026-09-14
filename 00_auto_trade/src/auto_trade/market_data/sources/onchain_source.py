"""Definition-bound Glassnode / CryptoQuant scalar series, without network I/O.

History downloaded now never gains past local availability. PIT computed_at is
retained as computation provenance, not substituted for publication or receipt.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType

from auto_trade.market_data.models import SourceMetricIdentity
from auto_trade.market_data.sources.provider_models import (
    ParsedSourceMetric, ProviderPayloadError, _decode_payload, _digest, _epoch,
    _number, _result,
)

# Each row is a definition, not an interchangeable vendor alias.
# path, native response field, population, unit class, negative values allowed
_DEFINITIONS = MappingProxyType({
    ("glassnode", "exchange_netflow"): (
        "/v1/metrics/transactions/transfers_volume_exchanges_net", "v",
        "labeled_exchange_addresses_inflow_minus_outflow", "coin", True),
    ("glassnode", "exchange_reserve"): (
        "/v1/metrics/distribution/balance_exchanges", "v",
        "labeled_exchange_address_balances", "coin", False),
    ("glassnode", "whale_entity_count"): (
        "/v1/metrics/entities/min_1k_count", "v",
        "clustered_entities_holding_at_least_1000_coins", "entities", False),
    ("glassnode", "circulating_supply"): (
        "/v1/metrics/supply/current", "v", "coins_created_or_issued", "coin", False),
    ("cryptoquant", "exchange_netflow"): (
        "/v1/btc/exchange-flows/netflow", "netflow_total",
        "labeled_exchange_addresses_inflow_minus_outflow", "coin", True),
    ("cryptoquant", "exchange_reserve"): (
        "/v1/btc/exchange-flows/reserve", "reserve",
        "labeled_exchange_address_balances", "coin", False),
    ("cryptoquant", "exchange_whale_ratio"): (
        "/v1/btc/flow-indicator/exchange-whale-ratio", "exchange_whale_ratio",
        "top10_exchange_inflow_transactions_over_all_inflows", "ratio", False),
    ("cryptoquant", "total_supply"): (
        "/v1/btc/network-data/supply", "supply_total", "btc_issued_coinbase_rewards", "coin", False),
    ("cryptoquant", "new_supply"): (
        "/v1/btc/network-data/supply", "supply_new", "btc_new_coinbase_rewards_in_window", "coin", False),
})
_PERIODS = {"10m": 600, "1h": 3600, "24h": 86400, "1d": 86400,
            "1w": 604800, "hour": 3600, "day": 86400}


class UnsupportedSourceMetric(ValueError):
    """No documented parser definition for this provider/asset/period/unit."""


def onchain_identity(*, provider: str, metric: str, asset: str, chain: str,
                     population_version: str, period: str, venue: str | None = None,
                     currency: str = "native", pit: bool = False) -> SourceMetricIdentity:
    """Build series identity without inferring chain, labels, currency or entitlement.

    For stablecoins a specific chain is mandatory. No cross-chain/bridge sum is
    constructed. Supporting a scalar schema is not proof an asset is licensed.
    """
    definition = _DEFINITIONS.get((provider, metric))
    if definition is None or type(pit) is not bool or currency not in {"native", "usd"}:
        raise UnsupportedSourceMetric("unsupported_metric_definition")
    path, _, population, unit_type, _ = definition
    if not chain or chain.lower() in {"all", "aggregated", "unknown", "undisclosed"}:
        raise UnsupportedSourceMetric("explicit_single_chain_required")
    if provider == "cryptoquant":
        if asset != "BTC" or chain != "bitcoin" or pit or period not in {"day", "hour"}:
            raise UnsupportedSourceMetric("cryptoquant_definition_not_supported")
        if currency != "native" and metric != "exchange_reserve":
            raise UnsupportedSourceMetric("cryptoquant_metric_unit_not_supported")
    elif period not in {"10m", "1h", "24h", "1d", "1w"}:
        raise UnsupportedSourceMetric("glassnode_resolution_not_supported")
    if provider == "glassnode" and period == "1w" and metric != "circulating_supply":
        raise UnsupportedSourceMetric("metric_resolution_not_supported")
    if unit_type != "coin" and currency != "native":
        raise UnsupportedSourceMetric("count_or_ratio_is_not_currency")
    if ("exchange" in metric) and not venue:
        raise UnsupportedSourceMetric("exchange_population_required")
    if "exchange" not in metric and venue is not None:
        raise UnsupportedSourceMetric("venue_changes_metric_definition")
    if asset == "BTC" and chain != "bitcoin":
        raise UnsupportedSourceMetric("btc_chain_mismatch")
    if pit:
        path += "_pit"
    unit = (asset if currency == "native" else "USD") if unit_type == "coin" else unit_type
    query = {"path": path, "asset": asset, "chain": chain, "venue": venue,
             "period": period, "currency": currency}
    return SourceMetricIdentity(provider, metric, asset, chain, venue, population,
                                population_version, period, _digest(query), unit,
                                f"{provider}:{path}")


def _definition(identity: SourceMetricIdentity):
    spec = _DEFINITIONS.get((identity.provider, identity.metric))
    if spec is None:
        raise UnsupportedSourceMetric("unsupported_metric_definition")
    pit = identity.method_version.endswith("_pit")
    expected = onchain_identity(provider=identity.provider, metric=identity.metric,
        asset=identity.asset, chain=identity.chain, population_version=identity.population_version,
        period=identity.period, venue=identity.venue,
        currency="usd" if identity.unit == "USD" else "native", pit=pit)
    if expected != identity:
        raise ProviderPayloadError("metric_identity_definition_mismatch")
    return spec, pit


def _cq_time(row: dict, period: str) -> datetime:
    name, fmt = ("date", "%Y-%m-%d") if period == "day" else ("datetime", "%Y-%m-%d %H:%M:%S")
    value = row.get(name)
    if not isinstance(value, str):
        raise ProviderPayloadError("missing_cryptoquant_window_timestamp")
    try:
        parsed = datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
    except ValueError:
        raise ProviderPayloadError("invalid_cryptoquant_window_timestamp") from None
    if parsed.strftime(fmt) != value:
        raise ProviderPayloadError("noncanonical_cryptoquant_timestamp")
    return parsed


def normalize_onchain_metric(raw_payload: bytes, *, identity: SourceMetricIdentity,
                            received_at: datetime, available_at: datetime, receipt_id: str,
                            expected_timestamps: tuple[datetime, ...] | None = None
                            ) -> tuple[ParsedSourceMetric, ...]:
    """Return one result per expected interval, retaining gaps as None.

    ``expected_timestamps`` are interval starts, required to certify the requested
    window's completeness. Without that domain the values remain display-only.
    Unsupported definitions raise explicitly; empty successful data is missing.
    Missing publication is never filled from computed_at, interval time, or now.
    """
    (path, key, population, unit_type, signed), pit = _definition(identity)
    document = _decode_payload(raw_payload)
    if identity.provider == "glassnode":
        if not isinstance(document, list):
            raise ProviderPayloadError("glassnode_timeseries_array_required")
        rows = document
    else:
        if not isinstance(document, dict) or not isinstance(document.get("status"), dict):
            raise ProviderPayloadError("cryptoquant_status_required")
        if type(document["status"].get("code")) is not int or document["status"]["code"] != 200:
            raise ProviderPayloadError("cryptoquant_unsuccessful_response")
        result = document.get("result")
        if not isinstance(result, dict) or result.get("window") != identity.period or not isinstance(result.get("data"), list):
            raise ProviderPayloadError("cryptoquant_window_data_mismatch")
        rows = result["data"]
        if identity.metric == "exchange_reserve" and identity.unit == "USD":
            key = "reserve_usd"
    duration = timedelta(seconds=_PERIODS[identity.period])
    points = {}
    previous = None
    for row in rows:
        if not isinstance(row, dict):
            raise ProviderPayloadError("timeseries_row_must_be_object")
        start = _epoch(row.get("t")) if identity.provider == "glassnode" else _cq_time(row, identity.period)
        if previous is not None and start <= previous:
            raise ProviderPayloadError("duplicate_or_unsorted_time")
        # Interval starts must be on the declared fixed-resolution grid.
        if int(start.timestamp()) % _PERIODS[identity.period] and identity.period != "1w":
            raise ProviderPayloadError("timestamp_resolution_mismatch")
        if identity.period == "1w" and (start.weekday() != 0 or start.hour or start.minute or start.second):
            raise ProviderPayloadError("weekly_timestamp_not_monday_utc")
        previous = start
        if key not in row:
            raise ProviderPayloadError("defined_metric_field_missing")
        value = None if row[key] is None else _number(row[key], nonnegative=not signed, string=identity.provider == "cryptoquant")
        if value is not None and unit_type == "ratio" and value > 1:
            raise ProviderPayloadError("ratio_outside_unit_interval")
        if value is not None and unit_type == "entities" and not value.is_integer():
            raise ProviderPayloadError("fractional_entity_count")
        computed = _epoch(row["computed_at"]) if pit and "computed_at" in row else None
        points[start] = (value, computed)
    if expected_timestamps is not None:
        if not isinstance(expected_timestamps, tuple) or len(expected_timestamps) > 100_000:
            raise ValueError("expected_timestamps_must_be_bounded_tuple")
        for stamp in expected_timestamps:
            if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("expected_timestamps_must_be_aware")
        expected_timestamps = tuple(stamp.astimezone(timezone.utc) for stamp in expected_timestamps)
        if any(b <= a for a, b in zip(expected_timestamps, expected_timestamps[1:])):
            raise ValueError("expected_timestamps_must_be_strictly_ordered")
        if any(b - a != duration for a, b in zip(expected_timestamps, expected_timestamps[1:])):
            raise ValueError("expected_timestamps_must_cover_continuous_window")
        if set(points) - set(expected_timestamps):
            raise ProviderPayloadError("response_outside_expected_domain")
        axis = expected_timestamps
    else:
        axis = tuple(points)
    observed = [t.isoformat() for t, (value, _) in points.items() if value is not None]
    missing = [t.isoformat() for t in axis if t not in points or points[t][0] is None]
    domain = {"basis": "expected_intervals", "provider": identity.provider,
              "chain": identity.chain, "population": population,
              "population_version": identity.population_version,
              "period": identity.period, "unit": identity.unit,
              "expected_interval_starts": None if expected_timestamps is None else [t.isoformat() for t in axis],
              "observed_interval_starts": observed, "missing_interval_starts": missing,
              "pit_endpoint": pit, "publication_clock": "not_supplied",
              "historical_clustering_mutable": not pit,
              "cross_chain_aggregation": False}
    if not axis:
        return (_result(identity=identity, raw_payload=raw_payload, receipt_id=receipt_id,
            received_at=received_at, available_at=available_at, coordinates={"empty": True},
            revision_data=None, domain=domain, value=None, status="missing", reason="empty_series",
            numerator=0, denominator=None if expected_timestamps is None else 0),)
    normalized = []
    for start in axis:
        value, computed = points.get(start, (None, None))
        end = start + duration
        admissibility, reason = "usable", "complete_received_observation"
        if value is None:
            admissibility, reason = "unusable", "unobserved_interval"
        elif expected_timestamps is None:
            admissibility, reason = "unknown", "expected_domain_not_supplied"
        elif missing:
            admissibility, reason = "partial", "window_contains_unobserved_intervals"
        elif identity.population_version.lower() in {"unknown", "undisclosed", "unversioned"}:
            admissibility, reason = "unusable", "population_version_unproven"
        elif computed is not None and computed < end:
            admissibility, reason = "unusable", "computation_precedes_closed_interval"
        is_proxy = unit_type in {"ratio", "entities"}
        normalized.append(_result(
            identity=identity, raw_payload=raw_payload,
            receipt_id=receipt_id,
            received_at=received_at, available_at=available_at, coordinates=start.isoformat(),
            revision_data={"value": value, "computed_at": None if computed is None else computed.isoformat()},
            domain=domain, value=value, status="missing" if value is None else "current",
            evidence_kind="proxy" if is_proxy else "observation",
            proxy_definition=_digest({"path": path, "population": population}) if is_proxy else None,
            reason=reason, measurement_start=start, measurement_end=end, computed_at=computed,
            visibility="pit_archive" if pit and computed is not None else "received_only",
            admissibility=admissibility, numerator=len(observed),
            denominator=None if expected_timestamps is None else len(axis),
            # A refetch of old intervals never renews metric knowledge freshness.
            expires_at=end + duration,
        ))
    return tuple(normalized)
