"""CFTC CME TFF positioning -> positioning/cftc_tff_<btc|eth>.v1.json (I47 B2).

Schema crypto.v3.cftc_tff.v1; one row per (as_of, market_code), ascending.
Counts are nonnegative integer contracts; *_base_e8 is coin quantity times 1e8.
contract_units is parsed using crypto_contracts.num's exact decimal conversion.
Five groups: dealer, asset_mgr, lev_money, other_rept, nonrept (long/short).
No standard/micro symbol total is materialized (ARCH N5).

The four current API unit strings were checked by one four-row GET 2026-10-03:
(5 Bitcoins), (Bitcoin X $0.10), (50 Index Points), (0.1 Index Points).
The latter forms express the dollar-per-price-point multiplier. In these CME
coin/USD contracts that multiplier is the coin quantity, confirmed against:
https://www.cmegroup.com/notices/market-regulation/2021/09/MSN09-30-21.pdf
https://www.cmegroup.com/content/dam/cmegroup/market-regulation/rule-filings/2023/5/23-068_6.pdf
The number always comes from the row text; no market-code size fallback exists.

Publication evidence/coverage are in cot_release_calendar (verified 2026-10-03).
release_at_us includes the instructed 30-minute margin after 15:30 ET (a
date-only revision uses next ET midnight + margin; see the calendar). Rows
first seen within seven days of release are A_OBSERVED: available_at_us is
max(release_at_us, first_seen_us). Older backfill is B_RECONSTRUCTED with
available_at_us = release_at_us. first_seen_us is the completed page-receipt
time, NOT a pre-request clock. Unverified release dates and malformed/missing
counts/units are omitted and returned as explicit exclusions, never zero-filled.

Existing rows (including their timing/provenance) always win on append. A
re-fetch differing only in observation metadata is not a source revision;
changed_rows counts distinct keys whose actual data differs. This does not
recover original vintages of historical CFTC revisions: the API exposes only
its current historical values, which remains a B_RECONSTRUCTED limitation.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from crypto_contracts.num import I64_MAX, parse_decimal_e8_i64
from crypto_etl import cot_release_calendar as calendar
from crypto_etl.sources.cftc import MARKET_CODES

SCHEMA = "crypto.v3.cftc_tff.v1"
PARTICIPANT_FIELDS = {
    "dealer": ("dealer_positions_long_all", "dealer_positions_short_all"),
    "asset_mgr": ("asset_mgr_positions_long", "asset_mgr_positions_short"),
    "lev_money": ("lev_money_positions_long", "lev_money_positions_short"),
    "other_rept": ("other_rept_positions_long", "other_rept_positions_short"),
    "nonrept": ("nonrept_positions_long_all", "nonrept_positions_short_all"),
}
TIME_FIELDS = frozenset(("release_at_us", "available_at_us", "first_seen_us", "provenance"))
BASE_COUNT_FIELDS = ("open_interest",) + tuple(
    f"{group}_{side}" for group in PARTICIPANT_FIELDS for side in ("long", "short")
)
ROW_FIELDS = frozenset(("as_of", "market_code", "contract_units_base_e8")) | TIME_FIELDS | frozenset(
    f"{field}_{unit}" for field in BASE_COUNT_FIELDS for unit in ("contracts", "base_e8")
)
UNIT_NAMES = {"BTC": frozenset(("bitcoin", "bitcoins", "btc")), "ETH": frozenset(("ether", "ethers", "eth"))}


def build_artifact_path(symbol: str) -> Path:
    validate_symbol(symbol)
    return Path("positioning") / f"cftc_tff_{symbol.lower()}.v1.json"


def validate_symbol(symbol: str) -> None:
    if symbol not in MARKET_CODES:
        raise ValueError("symbol must be BTC or ETH")


def read_contract_units_base_e8(value: Any, symbol: str) -> int:
    """Parse response sizes such as '(5 Bitcoins)'/'0.10 BITCOIN' exactly."""
    validate_symbol(symbol)
    if not isinstance(value, str):
        raise ValueError("contract_units missing or not text")
    text = value.strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    numeric = r"([0-9]+(?:\.[0-9]+)?)"
    direct = re.fullmatch(numeric + r"\s+([A-Za-z]+)", text)
    multiplier = re.fullmatch(r"(?:Bitcoin|Bitcoins)\s+X\s+\$" + numeric, text, re.I) if symbol == "BTC" else None
    points = re.fullmatch(numeric + r"\s+Index\s+Points?", text, re.I) if symbol == "ETH" else None
    number = None
    if direct is not None and direct.group(2).lower() in UNIT_NAMES[symbol]:
        number = direct.group(1)
    elif multiplier is not None or points is not None:
        number = (multiplier or points).group(1)
    if number is None:
        raise ValueError("contract_units cannot be parsed for the requested coin")
    units = parse_decimal_e8_i64(number)
    if units <= 0:
        raise ValueError("contract_units must be positive")
    return units


def read_contract_count(value: Any, field: str) -> int:
    if type(value) is int:
        result = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        result = int(value)
    else:
        raise ValueError(f"{field}: missing or invalid integer contract count")
    if not 0 <= result <= I64_MAX:
        raise ValueError(f"{field}: contract count outside nonnegative i64")
    return result


def read_as_of(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T00:00:00(?:\.0+)?Z?)?", value):
        raise ValueError("report date must be a day or midnight timestamp")
    as_of = value[:10]
    calendar.validate_day(as_of)
    return as_of


def calculate_base_e8(contracts: int, units_base_e8: int) -> int:
    result = contracts * units_base_e8
    if not 0 <= result <= I64_MAX:
        raise ValueError("coin quantity outside nonnegative i64")
    return result


def build_positioning_row(symbol: str, raw: dict[str, Any], *, first_seen_us: int) -> dict[str, Any]:
    validate_symbol(symbol)
    code = raw.get("cftc_contract_market_code")
    if code not in MARKET_CODES[symbol]:
        raise ValueError("market code is outside the requested CME markets")
    exchange = raw.get("cftc_market_code")
    if not isinstance(exchange, str) or exchange.strip() != "CME" or raw.get("futonly_or_combined") != "FutOnly":
        raise ValueError("row is not CME Futures Only")
    as_of = read_as_of(raw.get("report_date_as_yyyy_mm_dd"))
    release = calendar.calculate_release_at_us(as_of)
    if type(first_seen_us) is not int or not 0 <= first_seen_us <= I64_MAX:
        raise ValueError("first_seen_us must be a nonnegative integer UTC microsecond clock")
    units = read_contract_units_base_e8(raw.get("contract_units"), symbol)
    observed = first_seen_us <= release + calendar.OBSERVATION_WINDOW_US
    row = {
        "as_of": as_of, "market_code": code, "contract_units_base_e8": units,
        "release_at_us": release, "available_at_us": max(release, first_seen_us) if observed else release,
        "first_seen_us": first_seen_us, "provenance": "A_OBSERVED" if observed else "B_RECONSTRUCTED",
    }
    counts = {"open_interest": read_contract_count(raw.get("open_interest_all"), "open_interest_all")}
    for group, source_fields in PARTICIPANT_FIELDS.items():
        for side, field in zip(("long", "short"), source_fields, strict=True):
            counts[f"{group}_{side}"] = read_contract_count(raw.get(field), field)
    for field, count in counts.items():
        if count > counts["open_interest"]:
            raise ValueError(f"{field}: position exceeds open interest")
        row[f"{field}_contracts"] = count
        row[f"{field}_base_e8"] = calculate_base_e8(count, units)
    return row


def build_positioning_rows(
    symbol: str, raw_rows: list[dict[str, Any]], *, first_seen_us: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    validate_symbol(symbol)
    rows, excluded = [], []
    for raw in raw_rows:
        try:
            rows.append(build_positioning_row(symbol, raw, first_seen_us=first_seen_us))
        except ValueError as error:
            try:
                as_of = read_as_of(raw.get("report_date_as_yyyy_mm_dd"))
            except ValueError:
                as_of = None
            excluded.append({"as_of": as_of, "market_code": raw.get("cftc_contract_market_code"), "reason": str(error)})
    return rows, excluded


def validate_positioning_document(document: dict[str, Any], symbol: str) -> None:
    validate_symbol(symbol)
    if not isinstance(document, dict) or document.get("schema") != SCHEMA or document.get("symbol") != symbol:
        raise ValueError("CFTC document schema/symbol mismatch")
    if not isinstance(document.get("rows"), list):
        raise ValueError("CFTC document rows must be a list")
    keys = set()
    for row in document["rows"]:
        if not isinstance(row, dict) or set(row) != ROW_FIELDS:
            raise ValueError("CFTC row fields do not match v1")
        as_of = read_as_of(row["as_of"])
        if row["as_of"] != as_of or row["market_code"] not in MARKET_CODES[symbol]:
            raise ValueError("CFTC row key invalid")
        key = (as_of, row["market_code"])
        if key in keys:
            raise ValueError("duplicate CFTC row key")
        keys.add(key)
        for field in ROW_FIELDS - {"as_of", "market_code", "provenance"}:
            if type(row[field]) is not int:
                raise ValueError(f"{field}: normalized value must be an integer")
            read_contract_count(row[field], field)
        if row["release_at_us"] < calendar.calculate_release_at_us(as_of):
            raise ValueError("CFTC stored availability predates the verified release")
        units = row["contract_units_base_e8"]
        if units <= 0:
            raise ValueError("nonpositive CFTC contract size")
        for field in BASE_COUNT_FIELDS:
            if row[f"{field}_contracts"] > row["open_interest_contracts"]:
                raise ValueError("CFTC position exceeds open interest")
            if row[f"{field}_base_e8"] != calculate_base_e8(row[f"{field}_contracts"], units):
                raise ValueError("CFTC base quantity disagrees with contract count/size")
        observed = row["first_seen_us"] <= row["release_at_us"] + calendar.OBSERVATION_WINDOW_US
        expected = max(row["release_at_us"], row["first_seen_us"]) if observed else row["release_at_us"]
        if row["provenance"] != ("A_OBSERVED" if observed else "B_RECONSTRUCTED") or row["available_at_us"] != expected:
            raise ValueError("CFTC PIT/provenance fields disagree")


def build_positioning_document(symbol: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    document = {"schema": SCHEMA, "symbol": symbol, "rows": sorted(rows, key=lambda row: (row["as_of"], row["market_code"]))}
    validate_positioning_document(document, symbol)
    return document


def merge_positioning_documents(
    existing: dict[str, Any] | None, incoming: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, int]]:
    """Preserve every existing row verbatim; report distinct new/revised keys."""
    symbol = incoming["symbol"]
    validate_positioning_document(incoming, symbol)
    by_key = {}
    if existing is not None:
        validate_positioning_document(existing, symbol)
        by_key = {(row["as_of"], row["market_code"]): row for row in existing["rows"]}
    new_rows, changed_rows = 0, 0
    for row in incoming["rows"]:
        key = (row["as_of"], row["market_code"])
        if key not in by_key:
            by_key[key] = row
            new_rows += 1
        elif any(by_key[key][field] != row[field] for field in ROW_FIELDS - TIME_FIELDS):
            changed_rows += 1
    return build_positioning_document(symbol, list(by_key.values())), {"new_rows": new_rows, "changed_rows": changed_rows}
