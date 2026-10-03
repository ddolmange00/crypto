"""Bybit / OKX / Coinbase / Binance network orchestration for the cross-venue context layer (PLAN I38-e C90-22).
See :mod:`crypto_etl.cross_venue` for the pure document builders.
"""

from __future__ import annotations

import datetime as dt
import time

from crypto_etl.cross_venue import (
    build_bybit_funding_rows,
    build_bybit_oi_rows,
    build_candle_rows,
    build_okx_funding_rows,
    build_okx_oi_row,
    build_premium_row,
)
from crypto_etl.sources import binance_public, bybit, coinbase, okx
from crypto_etl import cross_venue

#: Core symbols (STRATEGY CORE_SYMBOLS via storage/config.py) and their venue instrument ids.
CORE_SYMBOLS = ("BTC", "ETH", "SOL", "XRP", "BNB")
BYBIT_SYMBOL = {s: f"{s}USDT" for s in CORE_SYMBOLS}
OKX_INST_ID = {s: f"{s}-USDT-SWAP" for s in CORE_SYMBOLS}
BINANCE_SYMBOL = {s: f"{s}USDT" for s in CORE_SYMBOLS}


def fetch_bybit_oi_funding(
    symbol: str, *, interval: str = "1h", start_ms: int | None = None, end_ms: int | None = None,
    schema_version: int = 1,
) -> tuple[list, list]:
    """``(oi_rows, funding_rows)`` normalized rows for ``symbol`` from Bybit (module docs)."""
    if schema_version not in (1, 2):
        raise ValueError("OI/funding schema version must be 1 or 2")
    inst = BYBIT_SYMBOL[symbol]
    oi_raw = bybit.fetch_open_interest(inst, interval=interval, start_ms=start_ms, end_ms=end_ms)
    oi_received_us = time.time_ns() // 1000
    funding_raw = bybit.fetch_funding_history(inst, start_ms=start_ms, end_ms=end_ms)
    funding_received_us = time.time_ns() // 1000
    if schema_version == 2:
        return (
            cross_venue.build_bybit_oi_rows_v2(symbol, oi_raw, received_at_us=oi_received_us),
            cross_venue.build_bybit_funding_rows_v2(symbol, funding_raw, received_at_us=funding_received_us),
        )
    return build_bybit_oi_rows(symbol, oi_raw), build_bybit_funding_rows(symbol, funding_raw)


def fetch_okx_oi_funding(
    symbol: str, *, before_ms: int | None = None, schema_version: int = 1,
) -> tuple[dict | None, list]:
    """``(oi_row_or_none, funding_rows)`` normalized rows for ``symbol`` from OKX (module docs)."""
    if schema_version not in (1, 2):
        raise ValueError("OI/funding schema version must be 1 or 2")
    inst = OKX_INST_ID[symbol]
    oi_raw = okx.fetch_open_interest(inst)
    oi_received_us = time.time_ns() // 1000
    funding_raw = okx.fetch_funding_rate_history(inst, before_ms=before_ms)
    funding_received_us = time.time_ns() // 1000
    if schema_version == 2:
        return (
            cross_venue.build_okx_oi_row_v2(symbol, oi_raw, received_at_us=oi_received_us),
            cross_venue.build_okx_funding_rows_v2(symbol, funding_raw, received_at_us=funding_received_us),
        )
    return build_okx_oi_row(symbol, oi_raw), build_okx_funding_rows(symbol, funding_raw)


def fetch_premium(symbol: str) -> dict | None:
    """One current premium row of ``symbol``, or ``None`` when Coinbase lists no spot market (BNB, module docs of
    :mod:`crypto_etl.cross_venue`)."""
    product = coinbase.CORE_PRODUCTS.get(symbol)
    if product is None:
        return None
    ticker = coinbase.fetch_ticker(product)
    coinbase_price = float(ticker["price"])
    pair = BINANCE_SYMBOL[symbol]
    binance_spot = binance_public.fetch_spot_price(pair)
    binance_perp = binance_public.fetch_perp_mark_price(pair)
    at_us = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1_000_000)
    return build_premium_row(
        symbol, at_us, coinbase_price=coinbase_price, binance_spot_price=binance_spot, binance_perp_price=binance_perp
    )


def fetch_candles(symbol: str, *, granularity: int = 86400, start_iso: str | None = None, end_iso: str | None = None) -> list[dict]:
    """One page of Coinbase spot candles of ``symbol`` -> normalized rows (module docs of
    :func:`crypto_etl.cross_venue.build_candle_rows`); ``[]`` for BNB (no Coinbase spot listing)."""
    product = coinbase.CORE_PRODUCTS.get(symbol)
    if product is None:
        return []
    raw = coinbase.fetch_candles(product, granularity=granularity, start=start_iso, end=end_iso)
    return build_candle_rows(symbol, raw)
