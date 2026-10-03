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

I47 B3 v2 keeps v1 builders/artifacts unchanged. Bybit linear history is BOTH_SIDES:
https://bybit-exchange.github.io/docs/v5/market/open-interest documents the sum of
both sides. Public BTCUSDT tickers measured 2026-10-03T06:54:21.7364361Z (server
1791010461571 ms): openInterest=56044.008, singleOpenInterest=28022.004, ratio=2.0.
The v2 raw quantity is retained and divided by two, half-even on the e8 grid.

OKX https://app.okx.com/docs-v5/en/#public-data-rest-api-get-open-interest says
oiCcy is "Open interest in number of coin"; it does not specify sides. Its Learn
article https://www.okx.com/en-eu/learn/what-is-open-interest describes adding
longs and shorts without tying that formula to oiCcy. Hence UNVERIFIED, excluded
from single-side sums. OKX settled funding uses realizedRate, not fundingRate
(predicted); missing actual rates are omitted.

v2 available_at_us=max(event, response receipt), UTC microseconds. Publication
latency for Bybit/OKX history has not been measured; receipt is a conservative
observed upper bound, including for backfills, rather than an invented delay.
Consumers must gate on available_at_us, not at_us. v2 source decimals are exact
e8 where representable; higher precision statistics use stat_to_hash_e8.
"""

from __future__ import annotations

from typing import Any

from crypto_contracts.num import NumError, parse_decimal_e8_i64, stat_to_hash_e8

OI_FUNDING_SCHEMA = "crypto.v3.cross_venue_oi_funding.v1"
OI_FUNDING_SCHEMA_V2 = "crypto.v3.cross_venue_oi_funding.v2"
SIDE_CONVENTIONS = ("BOTH_SIDES", "SINGLE_SIDE", "UNVERIFIED")
OKX_SIDE_CONVENTION = "UNVERIFIED"
OI_FUNDING_KEY = ("venue", "symbol", "kind", "at_us")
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


def compute_decimal_e8(value: str) -> int:
    """Exact source decimals; statistical precision beyond e8 is half-even."""
    try:
        return parse_decimal_e8_i64(value)
    except NumError as error:
        if error.kind != "precision_loss":
            raise
        return stat_to_hash_e8(float(value))


def compute_ratio_half_even(numerator: int, denominator: int) -> int:
    """Integer rational → integer, nearest with ties to even (including negatives)."""
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    quotient, remainder = divmod(abs(numerator), denominator)
    if remainder * 2 > denominator or remainder * 2 == denominator and quotient % 2:
        quotient += 1
    return -quotient if numerator < 0 else quotient


def _build_oi_row_v2(
    venue: str, symbol: str, at_us: int, raw_e8: int, side: str, received_at_us: int,
    usd_e8: int | None = None,
) -> dict[str, Any]:
    if side not in SIDE_CONVENTIONS or raw_e8 < 0:
        raise ValueError("invalid OI side convention or negative quantity")
    single = None if side == "UNVERIFIED" else compute_ratio_half_even(raw_e8, 2 if side == "BOTH_SIDES" else 1)
    return {
        "venue": venue, "symbol": symbol, "kind": "OI", "at_us": at_us,
        "available_at_us": max(at_us, received_at_us), "raw_open_interest_e8": raw_e8,
        "side_convention": side, "open_interest_single_base_e8": single,
        "open_interest_usd_e8": usd_e8,
    }


def build_bybit_oi_rows_v2(
    symbol: str, raw_rows: list[dict[str, Any]], *, received_at_us: int,
) -> list[dict[str, Any]]:
    """Linear Bybit BOTH_SIDES base quantity → single-side coin e8."""
    return [
        _build_oi_row_v2("bybit", symbol, int(row["timestamp"]) * 1000,
                         compute_decimal_e8(row["openInterest"]), "BOTH_SIDES", received_at_us)
        for row in raw_rows if row.get("openInterest") not in (None, "")
    ]


def build_okx_oi_row_v2(
    symbol: str, raw_row: dict[str, Any] | None, *, received_at_us: int,
) -> dict[str, Any] | None:
    """Retain oiCcy unchanged; single-side amount stays null until verified."""
    if raw_row is None or raw_row.get("oiCcy") in (None, ""):
        return None
    usd = raw_row.get("oiUsd")
    return _build_oi_row_v2(
        "okx", symbol, int(raw_row["ts"]) * 1000, compute_decimal_e8(raw_row["oiCcy"]),
        OKX_SIDE_CONVENTION, received_at_us, None if usd in (None, "") else compute_decimal_e8(usd),
    )


def _build_funding_rows_v2(
    venue: str, symbol: str, rows: list[dict[str, Any]], time_field: str, rate_field: str, received_at_us: int,
) -> list[dict[str, Any]]:
    return [
        {"venue": venue, "symbol": symbol, "kind": "FUNDING", "at_us": int(row[time_field]) * 1000,
         "available_at_us": max(int(row[time_field]) * 1000, received_at_us),
         "funding_rate_e8": compute_decimal_e8(row[rate_field])}
        for row in rows if row.get(rate_field) not in (None, "") and int(row[time_field]) * 1000 <= received_at_us
    ]


def build_bybit_funding_rows_v2(
    symbol: str, raw_rows: list[dict[str, Any]], *, received_at_us: int,
) -> list[dict[str, Any]]:
    return _build_funding_rows_v2("bybit", symbol, raw_rows, "fundingRateTimestamp", "fundingRate", received_at_us)


def build_okx_funding_rows_v2(
    symbol: str, raw_rows: list[dict[str, Any]], *, received_at_us: int,
) -> list[dict[str, Any]]:
    return _build_funding_rows_v2("okx", symbol, raw_rows, "fundingTime", "realizedRate", received_at_us)


def build_append_only_document(
    existing: dict[str, Any] | None, incoming: dict[str, Any], *, schema: str, key_fields: tuple[str, ...],
) -> tuple[dict[str, Any], int]:
    """First persisted row wins. Count differing source values, ignoring receipt-only changes."""
    if incoming.get("schema") != schema or existing is not None and existing.get("schema") != schema:
        raise ValueError(f"expected document schema {schema}")
    key = lambda row: tuple(row[field] for field in key_fields)
    by_key: dict[tuple, dict[str, Any]] = {}
    for row in (existing or {}).get("rows", []):
        row_key = key(row)
        if row_key in by_key:
            raise ValueError(f"duplicate persisted row key {row_key}")
        by_key[row_key] = row
    incoming_by_key: dict[tuple, dict[str, Any]] = {}
    for row in incoming["rows"]:
        row_key = key(row)
        if row_key in incoming_by_key and incoming_by_key[row_key] != row:
            raise ValueError(f"conflicting incoming rows for {row_key}")
        incoming_by_key[row_key] = row
    changed = 0
    for row_key, row in incoming_by_key.items():
        if row_key in by_key:
            old = {k: v for k, v in by_key[row_key].items() if k != "available_at_us"}
            new = {k: v for k, v in row.items() if k != "available_at_us"}
            changed += old != new
        else:
            by_key[row_key] = row
    return {"schema": schema, "rows": [by_key[k] for k in sorted(by_key)]}, changed


def build_oi_funding_document_v2(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """v2 requires PIT availability and explicit OI units; no implicit v1 migration."""
    for row in rows:
        if type(row.get("at_us")) is not int or type(row.get("available_at_us")) is not int or row["available_at_us"] < row["at_us"]:
            raise ValueError("available_at_us must be an integer at or after the source event")
        if row["kind"] == "OI":
            raw = row["raw_open_interest_e8"]
            if row["side_convention"] not in SIDE_CONVENTIONS or type(raw) is not int or raw < 0:
                raise ValueError("invalid OI convention/quantity")
            side = row["side_convention"]
            expected = None if side == "UNVERIFIED" else compute_ratio_half_even(raw, 2 if side == "BOTH_SIDES" else 1)
            if row["open_interest_single_base_e8"] != expected:
                raise ValueError("OI single-side quantity disagrees with raw quantity/convention")
        elif row["kind"] != "FUNDING" or type(row.get("funding_rate_e8")) is not int:
            raise ValueError("unknown kind or invalid settled funding rate")
    document, _ = build_append_only_document(
        None, {"schema": OI_FUNDING_SCHEMA_V2, "rows": rows}, schema=OI_FUNDING_SCHEMA_V2, key_fields=OI_FUNDING_KEY,
    )
    return document


def merge_oi_funding_documents_v2(
    existing: dict[str, Any] | None, incoming: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    return build_append_only_document(existing, incoming, schema=OI_FUNDING_SCHEMA_V2, key_fields=OI_FUNDING_KEY)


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
