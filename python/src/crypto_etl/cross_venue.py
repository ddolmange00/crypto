"""Multi-venue OI/funding + Coinbase premium lake artifacts under ``data/lake/cross_venue/`` (PLAN I38-e C90-22;
STRATEGY §21 컨텍스트 축, D-19 — record-only, never sizing). Pure document builders and premium math, no network
(see :mod:`crypto_etl.cross_venue_fetch` for the Bybit/OKX/Coinbase/Binance calls).

- ``oi_funding.v1.json`` (``crypto_etl cross-venue oi-funding``): Bybit + OKX open interest and settled funding for
  the 5 core symbols, one row per (venue, symbol, kind, timestamp). Bybit OI/funding: backfillable via
  ``startTime``/``endTime`` windowing (measured back to at least 2021-01-01). OKX OI: forward-only (current
  snapshot only, no history parameter on the public endpoint). OKX funding: paginated but measured to answer only
  the last ~3 months regardless of ``before`` (undocumented server retention) — older rows are `UNMEASURED`.
- ``premium.v1.json`` (``crypto_etl cross-venue premium``): Coinbase spot vs Binance spot/perp reference,
  ``premium_pct = (coinbase - binance) / binance * 100``. Forward-only (no free historical Coinbase order book
  needed here — spot candles ARE backfillable, but the premium needs a Binance reference at the SAME instant,
  and Binance's own free historical klines would need a separate archive join not built this slice — see the
  session report's 남은 위험). BNB has no Coinbase spot listing (module docs of
  :mod:`crypto_etl.sources.coinbase`): its premium row is never produced, not zero.

**Numeric contract** (ARCHITECTURE §5-1 · §5-2, ``crypto_contracts.num``): every price/rate/notional field is
written as an e8 fixed-point integer (``*_e8`` suffix), never a JSON float. Bybit, OKX, Coinbase and Binance all
answer with numeric JSON *strings*, so :func:`crypto_contracts.num.stat_to_hash_e8` (a `float()` cast then round
half to even) is applied the same way the rest of this PLAN item's Deribit floats are — the Rust loader
(`crypto-runtime/src/replay/context/cross_venue_ctx.rs`) reads only e8 integers.
"""

from __future__ import annotations

from typing import Any

from crypto_contracts.num import stat_to_hash_e8

OI_FUNDING_SCHEMA = "crypto.v3.cross_venue_oi_funding.v1"
PREMIUM_SCHEMA = "crypto.v3.cross_venue_premium.v1"
_E8 = 100_000_000


def build_bybit_oi_rows(symbol: str, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bybit ``open-interest`` list rows → normalized OI rows (module docs)."""
    return [
        {
            "venue": "bybit", "symbol": symbol, "kind": "OI", "at_us": int(row["timestamp"]) * 1000,
            "open_interest_base_e8": stat_to_hash_e8(float(row["openInterest"])), "open_interest_usd_e8": None,
        }
        for row in raw_rows
    ]


def build_bybit_funding_rows(symbol: str, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bybit ``funding/history`` list rows → normalized funding rows (module docs)."""
    return [
        {
            "venue": "bybit", "symbol": symbol, "kind": "FUNDING",
            "at_us": int(row["fundingRateTimestamp"]) * 1000,
            "funding_rate_e8": stat_to_hash_e8(float(row["fundingRate"])),
        }
        for row in raw_rows
    ]


def build_okx_oi_row(symbol: str, raw_row: dict[str, Any] | None) -> dict[str, Any] | None:
    """OKX ``open-interest`` current snapshot → one normalized OI row, or ``None`` (module docs)."""
    if raw_row is None:
        return None
    return {
        "venue": "okx", "symbol": symbol, "kind": "OI", "at_us": int(raw_row["ts"]) * 1000,
        "open_interest_base_e8": stat_to_hash_e8(float(raw_row["oiCcy"])),
        "open_interest_usd_e8": stat_to_hash_e8(float(raw_row["oiUsd"])),
    }


def build_okx_funding_rows(symbol: str, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OKX ``funding-rate-history`` rows → normalized funding rows (module docs)."""
    return [
        {
            "venue": "okx", "symbol": symbol, "kind": "FUNDING",
            "at_us": int(row["fundingTime"]) * 1000,
            "funding_rate_e8": stat_to_hash_e8(float(row["fundingRate"])),
        }
        for row in raw_rows
    ]


def build_oi_funding_document(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Deduplicated (venue, symbol, kind, at_us) rows, ascending (module docs)."""
    by_key = {(r["venue"], r["symbol"], r["kind"], r["at_us"]): r for r in rows}
    ordered = sorted(by_key.values(), key=lambda r: (r["venue"], r["symbol"], r["kind"], r["at_us"]))
    return {"schema": OI_FUNDING_SCHEMA, "rows": ordered}


def merge_oi_funding_documents(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    if existing is None:
        return incoming
    if existing.get("schema") != OI_FUNDING_SCHEMA:
        raise ValueError(f"oi_funding document schema {existing.get('schema')!r}")
    return build_oi_funding_document(list(existing.get("rows", [])) + list(incoming.get("rows", [])))


def compute_premium_pct_e8(reference_e8: int, comparison_e8: int) -> int:
    """``(comparison - reference) / reference * 100`` in e8 fixed point (module docs "Numeric contract"; the same
    floor-division shape as :func:`crypto_etl.macro_actual.mom_percent_e8`); positive = ``comparison`` trades at a
    premium."""
    if reference_e8 <= 0:
        raise ValueError("reference_e8 must be positive")
    return (comparison_e8 - reference_e8) * 100 * _E8 // reference_e8


def build_premium_row(
    symbol: str, at_us: int, *, coinbase_price: float, binance_spot_price: float, binance_perp_price: float
) -> dict[str, Any]:
    coinbase_e8 = stat_to_hash_e8(coinbase_price)
    binance_spot_e8 = stat_to_hash_e8(binance_spot_price)
    binance_perp_e8 = stat_to_hash_e8(binance_perp_price)
    return {
        "symbol": symbol, "at_us": at_us, "coinbase_price_e8": coinbase_e8,
        "binance_spot_price_e8": binance_spot_e8, "binance_perp_price_e8": binance_perp_e8,
        "premium_vs_spot_pct_e8": compute_premium_pct_e8(binance_spot_e8, coinbase_e8),
        "premium_vs_perp_pct_e8": compute_premium_pct_e8(binance_perp_e8, coinbase_e8),
    }


def append_premium_row(existing: dict[str, Any] | None, row: dict[str, Any]) -> dict[str, Any]:
    """Appends ``row`` (forward-only stream, module docs), deduplicated by ``(symbol, at_us)``."""
    by_key: dict[tuple[str, int], dict[str, Any]] = {}
    if existing is not None:
        if existing.get("schema") != PREMIUM_SCHEMA:
            raise ValueError(f"premium document schema {existing.get('schema')!r}")
        for existing_row in existing.get("rows", []):
            by_key[(existing_row["symbol"], existing_row["at_us"])] = existing_row
    by_key[(row["symbol"], row["at_us"])] = row
    ordered = sorted(by_key.values(), key=lambda r: (r["symbol"], r["at_us"]))
    return {"schema": PREMIUM_SCHEMA, "rows": ordered}


CANDLE_SCHEMA = "crypto.v3.cross_venue_candles.v1"


def build_candle_rows(symbol: str, raw_rows: list[list[float]]) -> list[dict[str, Any]]:
    """Coinbase ``candles`` rows ``[time_s, low, high, open, close, volume]`` (native JSON floats, module docs
    "Numeric contract") -> normalized daily OHLCV rows, e8-scaled. Backfillable (spot candles, unlike the current
    ticker `premium.v1.json` — module docs "premium.v1.json"); not yet joined against a same-instant Binance
    reference, so this artifact alone does not give a historical premium (session report 남은 위험)."""
    return [
        {
            "symbol": symbol, "at_us": int(row[0]) * 1_000_000,
            "low_e8": stat_to_hash_e8(row[1]), "high_e8": stat_to_hash_e8(row[2]),
            "open_e8": stat_to_hash_e8(row[3]), "close_e8": stat_to_hash_e8(row[4]),
            "volume_e8": stat_to_hash_e8(row[5]),
        }
        for row in raw_rows
    ]


def build_candle_document(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Deduplicated (symbol, at_us) rows, ascending (module docs)."""
    by_key = {(r["symbol"], r["at_us"]): r for r in rows}
    ordered = sorted(by_key.values(), key=lambda r: (r["symbol"], r["at_us"]))
    return {"schema": CANDLE_SCHEMA, "rows": ordered}


def merge_candle_documents(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    if existing is None:
        return incoming
    if existing.get("schema") != CANDLE_SCHEMA:
        raise ValueError(f"candle document schema {existing.get('schema')!r}")
    return build_candle_document(list(existing.get("rows", [])) + list(incoming.get("rows", [])))
