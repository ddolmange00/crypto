"""Pure CoinGlass model1 decoding; modeled cells are never liquidation prints.

Official schema: https://docs.coinglass.com/reference/liquidation-heatmap
No network, credentials, clock reads or persistence occurs in this module.
"""
from __future__ import annotations

from datetime import datetime
from typing import Mapping
from auto_trade.market_data.models import SourceMetricIdentity
from auto_trade.market_data.sources.provider_models import (
    ParsedSourceMetric, ProviderPayloadError, _decode_payload, _digest, _epoch, _number, _result,
)

MAX_MODEL_CELLS = 1_000_000
HEATMAP_PATH = "/api/futures/liquidation/heatmap/model1"
HEATMAP_RANGES = frozenset({"12h", "24h", "3d", "7d", "30d", "90d", "180d", "1y"})


def coinglass_identity(*, asset: str, symbol: str, exchange: str, range: str,
                       period: str) -> SourceMetricIdentity:
    if range not in HEATMAP_RANGES:
        raise ValueError("unsupported_heatmap_range")
    if not symbol or not exchange:
        raise ValueError("pair_and_exchange_required")
    return SourceMetricIdentity(
        provider="coinglass", metric="liquidation_heatmap_model1", asset=asset, chain=None,
        venue=exchange, population="vendor_leverage_model", population_version="undisclosed",
        period=period, query_definition_digest=_digest({"path": HEATMAP_PATH, "symbol": symbol,
                                                       "exchange": exchange, "range": range}),
        # The reference specifies USD for candle volume, not a verified unit for heatmap cells.
        unit="vendor_liquidation_leverage", method_version="model1",
    )


def normalize_coinglass_heatmap(raw_payload: bytes, *, identity: SourceMetricIdentity,
                               request_parameters: Mapping[str, str],
                               received_at: datetime, available_at: datetime,
                               receipt_id: str) -> ParsedSourceMetric:
    """Decode exact model1 sparse [x-index, y-index, amount] geometry.

    Missing cells stay None. The endpoint publishes no model issue/publication
    clock; even a complete grid remains received_only and unusable for decisions.
    Price-candle timestamps must not masquerade as model issuance or input clocks.
    Pass the exact AnalyticsRequest.params to bind pair/range/exchange to identity.
    """
    if (not isinstance(request_parameters, Mapping)
            or set(request_parameters) != {"symbol", "exchange", "range"}
            or any(type(v) is not str for v in request_parameters.values())):
        raise ProviderPayloadError("heatmap_request_definition_required")
    expected = coinglass_identity(asset=identity.asset, period=identity.period,
                                  **dict(request_parameters))
    if identity != expected:
        raise ProviderPayloadError("wrong_heatmap_metric_definition")
    document = _decode_payload(raw_payload)
    if not isinstance(document, dict) or document.get("code") != "0":
        raise ProviderPayloadError("coinglass_unsuccessful_response")
    data = document.get("data")
    if not isinstance(data, dict) or not all(isinstance(data.get(k), list) for k in
            ("y_axis", "liquidation_leverage_data", "price_candlesticks")):
        raise ProviderPayloadError("missing_model1_arrays")
    prices = [_number(v) for v in data["y_axis"]]
    if any(v <= 0 for v in prices) or any(b <= a for a, b in zip(prices, prices[1:])):
        raise ProviderPayloadError("invalid_price_axis")
    candles = []
    for row in data["price_candlesticks"]:
        if not isinstance(row, list) or len(row) != 6:
            raise ProviderPayloadError("invalid_price_candlestick")
        _epoch(row[0])
        op, hi, lo, close, volume = [_number(v, string=True) for v in row[1:]]
        if lo <= 0 or not lo <= op <= hi or not lo <= close <= hi:
            raise ProviderPayloadError("invalid_ohlc_geometry")
        candles.append([row[0], op, hi, lo, close, volume])
    times = [row[0] for row in candles]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ProviderPayloadError("duplicate_or_unsorted_time")
    size = len(times) * len(prices)
    if size > MAX_MODEL_CELLS:
        raise ProviderPayloadError("model_grid_size_limit")
    matrix = [[None] * len(prices) for _ in times]
    seen = set()
    for row in data["liquidation_leverage_data"]:
        if not isinstance(row, list) or len(row) != 3:
            raise ProviderPayloadError("invalid_sparse_cell")
        x, y, amount = row
        if type(x) is not int or type(y) is not int or not (0 <= x < len(times) and 0 <= y < len(prices)):
            raise ProviderPayloadError("sparse_index_out_of_range")
        if (x, y) in seen:
            raise ProviderPayloadError("duplicate_sparse_cell")
        seen.add((x, y))
        matrix[x][y] = _number(amount)
    missing = [[x, y] for x in range(len(times)) for y in range(len(prices)) if (x, y) not in seen]
    domain = {"basis": "model_cells", "x_axis_seconds": times, "y_axis_price": prices,
              "missing_cells": missing, "outside_axis_coverage": "unobserved",
              "model_input_window": "undisclosed", "cell_unit": identity.unit,
              "candle_volume_unit": "USD"}
    value = {"x_axis": times, "y_axis": prices, "amounts": matrix,
             "price_candlesticks": candles}
    return _result(identity=identity, raw_payload=raw_payload, received_at=received_at,
                   available_at=available_at, receipt_id=receipt_id,
                   coordinates={"time_axis": times, "price_axis": prices}, revision_data=value,
                   domain=domain, value=value, evidence_kind="model",
                   status="current" if size and seen else "missing",
                   reason="model_issue_publication_and_input_window_undisclosed",
                   numerator=len(seen), denominator=size)
