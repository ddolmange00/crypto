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
"""

from __future__ import annotations

from typing import Any

OI_FUNDING_SCHEMA = "crypto.v3.cross_venue_oi_funding.v1"
PREMIUM_SCHEMA = "crypto.v3.cross_venue_premium.v1"


def build_bybit_oi_rows(symbol: str, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bybit ``open-interest`` list rows → normalized OI rows (module docs)."""
    return [
        {
            "venue": "bybit", "symbol": symbol, "kind": "OI", "at_us": int(row["timestamp"]) * 1000,
            "open_interest_base": float(row["openInterest"]), "open_interest_usd": None,
        }
        for row in raw_rows
    ]


def build_bybit_funding_rows(symbol: str, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bybit ``funding/history`` list rows → normalized funding rows (module docs)."""
    return [
        {
            "venue": "bybit", "symbol": symbol, "kind": "FUNDING",
            "at_us": int(row["fundingRateTimestamp"]) * 1000, "funding_rate": float(row["fundingRate"]),
        }
        for row in raw_rows
    ]


def build_okx_oi_row(symbol: str, raw_row: dict[str, Any] | None) -> dict[str, Any] | None:
    """OKX ``open-interest`` current snapshot → one normalized OI row, or ``None`` (module docs)."""
    if raw_row is None:
        return None
    return {
        "venue": "okx", "symbol": symbol, "kind": "OI", "at_us": int(raw_row["ts"]) * 1000,
        "open_interest_base": float(raw_row["oiCcy"]), "open_interest_usd": float(raw_row["oiUsd"]),
    }


def build_okx_funding_rows(symbol: str, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OKX ``funding-rate-history`` rows → normalized funding rows (module docs)."""
    return [
        {
            "venue": "okx", "symbol": symbol, "kind": "FUNDING",
            "at_us": int(row["fundingTime"]) * 1000, "funding_rate": float(row["fundingRate"]),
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


def compute_premium_pct(reference_price: float, comparison_price: float) -> float:
    """``(comparison - reference) / reference * 100``; positive = ``comparison`` trades at a premium."""
    if reference_price <= 0:
        raise ValueError("reference_price must be positive")
    return (comparison_price - reference_price) / reference_price * 100.0


def build_premium_row(
    symbol: str, at_us: int, *, coinbase_price: float, binance_spot_price: float, binance_perp_price: float
) -> dict[str, Any]:
    return {
        "symbol": symbol, "at_us": at_us, "coinbase_price": coinbase_price,
        "binance_spot_price": binance_spot_price, "binance_perp_price": binance_perp_price,
        "premium_vs_spot_pct": compute_premium_pct(binance_spot_price, coinbase_price),
        "premium_vs_perp_pct": compute_premium_pct(binance_perp_price, coinbase_price),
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
