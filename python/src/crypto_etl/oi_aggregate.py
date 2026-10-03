"""Hourly single-side coin OI and OI-weighted settled funding (I47 B3), no network.

Binance evidence checked 2026-10-03:
https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics
labels sumOpenInterest as total OI. Binance's official definition/example at
https://www.binance.com/en/academy/articles/what-is-open-interest says:
"One trader buys 10 new contracts and another sells 10 new contracts. Open interest rises to 10."
Thus Binance counts matched contracts once (SINGLE_SIDE). The archive coin
quantity is in open_interest_hist_1m, not positioning_1m in this repository.
No USD conversion, private endpoint, or operational lake write occurs here.

At hourly grid T, select the latest OI in (T-1h, T], without forward-fill across
a missing hour. Binance is reduced columnwise to that grid before Python rows
are materialized. Unverified/missing OI is null, including the sum if all absent.
Settled funding is carried from the last settlement <=T for strictly less than
the observed preceding settlement interval. The first settlement has no known
interval and no hourly rate. No next-settlement lookup and no assumed 8h period.
Settlement gaps are measured elapsed intervals; missing intermediate events
cannot be distinguished from a longer interval without more source evidence.

available_at_us is the max of all contributing OI rows and both funding rows
needed to infer each rate's interval. A later source event never labels an
earlier grid. Consumers must wait for available_at_us, which may exceed T.
Binance source availability is preserved exactly; Bybit/OKX use receipt time
as explained in cross_venue. Append-only rows keyed by T retain first publication.

Only closed grids are emitted: the last grid is the latest hour boundary at or
before every expected venue's newest usable OI reading. A grid whose hour is
still open for some venue would otherwise be frozen by the append-only merge
with a reading that is not the latest in (T-1h, T] (lead review 2026-10-04).
The CLI aggregates the venues whose coin side convention is verified
(``SIDE_VERIFIED_VENUES``); OKX stays out of the sum until its ``oiCcy`` side
convention is confirmed (I47 B3 report), so its rows never block completeness.
"""

from __future__ import annotations

from bisect import bisect_right
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pyarrow as pa

from crypto_contracts.num import parse_decimal_e8
from crypto_etl import cross_venue as cv, lake_read, options
from crypto_etl.lake_locks import LockMask, load_lock_windows, select_windows

OI_AGGREGATE_SCHEMA = "crypto.v3.cross_venue_oi_aggregate.v1"
EXPECTED_VENUES = ("binance", "bybit", "okx")
SIDE_VERIFIED_VENUES = ("binance", "bybit")
USABLE_SIDE_CONVENTIONS = ("SINGLE_SIDE", "BOTH_SIDES")
HOUR_US = 3_600_000_000
BINANCE_OI_STREAM = "open_interest_hist_1m"
BINANCE_FUNDING_STREAM = "funding_1m"
_REPO_ROOT = Path(__file__).resolve().parents[3]


def _read_integer_column(table: pa.Table, name: str) -> np.ndarray:
    if table[name].null_count:
        raise ValueError(f"null in required lake column {name}")
    return table[name].cast(pa.int64()).to_numpy()


def _build_first_publications(table: pa.Table, time_field: str) -> pa.Table:
    """Earliest revision per event; never substitute a later historical correction."""
    times = _read_integer_column(table, time_field)
    revisions = _read_integer_column(table, "revision")
    availability = _read_integer_column(table, "available_at")
    order = np.lexsort((availability, revisions, times))
    _, first = np.unique(times[order], return_index=True)
    return table.take(pa.array(order[first]))


def _build_hourly_oi_table(table: pa.Table) -> pa.Table:
    table = _build_first_publications(table, "open_time")
    times = _read_integer_column(table, "open_time")
    grid = ((times + HOUR_US - 1) // HOUR_US) * HOUR_US
    _, first_reversed = np.unique(grid[::-1], return_index=True)
    selected = np.sort(len(grid) - 1 - first_reversed)
    return table.take(pa.array(selected))


def read_binance_lake_rows(
    lake_root: Path, symbol: str, *, repo_root: Path = _REPO_ROOT,
) -> list[dict[str, Any]]:
    """Manifest-listed projected Parquet columns only; missing manifest means missing venue.

    Invalid manifests/files/holdout ledgers raise. FINAL_LOCK events are excluded.
    The optional repo_root supplies contracts/ledger for isolated fixture roots.
    """
    manifest_path = lake_root / "_manifests/binance_um.json"
    if not manifest_path.exists():
        return []
    manifest = lake_read.load_lake_manifest(repo_root, manifest_path)
    selected = {**manifest, "series": [
        s for s in manifest["series"] if s["symbol"] == symbol
        and s["stream"] in (BINANCE_OI_STREAM, BINANCE_FUNDING_STREAM)
    ]}
    files = lake_read.list_manifest_files(repo_root, selected, lake_root=lake_root)
    mask = LockMask(select_windows(load_lock_windows(repo_root), symbol, "binance_um"))
    groups: dict[str, list[pa.Table]] = {BINANCE_OI_STREAM: [], BINANCE_FUNDING_STREAM: []}
    for file in files:
        time_field = "open_time" if file.stream == BINANCE_OI_STREAM else "funding_time"
        value_field = "sum_open_interest_e8" if file.stream == BINANCE_OI_STREAM else "funding_rate_e8"
        table = lake_read.read_columns(file, [time_field, "revision", "available_at", value_field])
        instants = _read_integer_column(table, time_field)
        table = table.filter(pa.array(~mask.compute_locked(instants)))
        if table.num_rows:
            groups[file.stream].append(
                _build_hourly_oi_table(table) if file.stream == BINANCE_OI_STREAM else table
            )
    rows = []
    for stream, tables in groups.items():
        if not tables:
            continue
        table = pa.concat_tables(tables)
        table = _build_hourly_oi_table(table) if stream == BINANCE_OI_STREAM else _build_first_publications(table, "funding_time")
        table = pa.table({field.name: table[field.name].cast(pa.int64()) if pa.types.is_timestamp(field.type)
                          else table[field.name] for field in table.schema})
        for source in table.to_pylist():
            at_us = source["open_time" if stream == BINANCE_OI_STREAM else "funding_time"]
            available_us = source["available_at"]
            row = {"venue": "binance", "symbol": symbol, "at_us": at_us, "available_at_us": available_us}
            if stream == BINANCE_OI_STREAM:
                quantity = parse_decimal_e8(str(source["sum_open_interest_e8"]))
                row.update(kind="OI", raw_open_interest_e8=quantity, side_convention="SINGLE_SIDE",
                           open_interest_single_base_e8=quantity)
            else:
                row.update(kind="FUNDING", funding_rate_e8=source["funding_rate_e8"])
            rows.append(row)
    return rows


def read_oi_aggregate_sources(lake_root: Path, symbol: str) -> list[dict[str, Any]]:
    document = options.read_document(lake_root, Path("cross_venue") / f"oi_funding_{symbol.lower()}.v2.json")
    rows = []
    if document is not None:
        if document.get("schema") != cv.OI_FUNDING_SCHEMA_V2:
            raise ValueError("OI aggregate requires cross_venue_oi_funding.v2; v1 units are ambiguous")
        rows = cv.build_oi_funding_document_v2(document["rows"])["rows"]
    return rows + read_binance_lake_rows(lake_root, symbol)


def _build_source_groups(
    symbol: str, rows: Sequence[dict[str, Any]], venues: tuple[str, ...],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    groups: dict[tuple[str, str], dict[int, dict[str, Any]]] = {}
    for row in rows:
        if row["symbol"] != symbol or row["venue"] not in venues:
            continue
        if type(row.get("at_us")) is not int or type(row.get("available_at_us")) is not int:
            raise ValueError("source event and availability must be integer microseconds")
        if row["available_at_us"] < row["at_us"]:
            raise ValueError("source availability precedes event")
        if row["kind"] == "OI":
            quantity = row.get("open_interest_single_base_e8")
            if quantity is not None and (type(quantity) is not int or quantity < 0):
                raise ValueError("single-side OI must be nonnegative integer e8 or null")
        elif row["kind"] == "FUNDING":
            if type(row.get("funding_rate_e8")) is not int:
                raise ValueError("settled funding must be integer e8")
        else:
            raise ValueError("unknown OI/funding source kind")
        series = groups.setdefault((row["venue"], row["kind"]), {})
        if row["at_us"] in series and series[row["at_us"]] != row:
            raise ValueError("conflicting source events")
        series[row["at_us"]] = row
    return {key: [series[t] for t in sorted(series)] for key, series in groups.items()}


def build_funding_per_hour_rows(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Previous/current settlement times only; include availability of both dependencies."""
    hourly = []
    for previous, current in zip(rows, rows[1:]):
        interval_us = current["at_us"] - previous["at_us"]
        if interval_us <= 0:
            raise ValueError("settlements must be strictly ascending")
        hourly.append({
            "at_us": current["at_us"], "interval_us": interval_us,
            "available_at_us": max(previous["available_at_us"], current["available_at_us"]),
            "funding_per_hour_e8": cv.compute_ratio_half_even(current["funding_rate_e8"] * HOUR_US, interval_us),
        })
    return hourly


def _build_hour_row(
    at_us: int, groups: dict[tuple[str, str], list[dict[str, Any]]],
    timestamps: dict[tuple[str, str], list[int]], venues: tuple[str, ...],
) -> dict[str, Any]:
    quantities: dict[str, int | None] = dict.fromkeys(venues)
    rates: dict[str, int | None] = dict.fromkeys(venues)
    availability = []
    for venue in venues:
        for kind, maximum_age in (("OI", HOUR_US), ("HOURLY_FUNDING", None)):
            key = (venue, kind)
            index = bisect_right(timestamps.get(key, []), at_us) - 1
            if index < 0:
                continue
            source = groups[key][index]
            age_limit = maximum_age if maximum_age is not None else source["interval_us"]
            if at_us - source["at_us"] >= age_limit:
                continue
            if kind == "OI":
                if source.get("side_convention") not in ("SINGLE_SIDE", "BOTH_SIDES"):
                    continue
                quantity = source.get("open_interest_single_base_e8")
                if quantity is None:
                    continue
                quantities[venue] = quantity
            else:
                rates[venue] = source["funding_per_hour_e8"]
            availability.append(source["available_at_us"])
    present = [venue for venue in venues if quantities[venue] is not None]
    weighted_venues = [venue for venue in present if quantities[venue] > 0 and rates[venue] is not None]
    denominator = sum(quantities[venue] for venue in weighted_venues)
    weighted = None if not denominator else cv.compute_ratio_half_even(
        sum(quantities[venue] * rates[venue] for venue in weighted_venues), denominator,
    )
    return {
        "at_us": at_us, "venues": quantities, "venues_present": present, "venues_expected": list(venues),
        "aggregate_single_base_e8": sum(quantities[v] for v in present) if present else None,
        "complete": len(present) == len(venues), "available_at_us": max([at_us, *availability]),
        "funding_per_hour_e8": rates, "weighted_funding_per_hour_e8": weighted,
        "weighted_funding_venues": weighted_venues,
    }


def build_oi_aggregate_document(
    symbol: str, rows: Sequence[dict[str, Any]], *, venues_expected: tuple[str, ...] = EXPECTED_VENUES,
) -> dict[str, Any]:
    if not venues_expected or len(set(venues_expected)) != len(venues_expected):
        raise ValueError("expected venues must be nonempty and unique")
    venues = tuple(sorted(venues_expected))
    groups = _build_source_groups(symbol, rows, venues)
    oi_times = [row["at_us"] for (venue, kind), series in groups.items() if kind == "OI" for row in series]
    for venue in venues:
        groups[(venue, "HOURLY_FUNDING")] = build_funding_per_hour_rows(groups.get((venue, "FUNDING"), []))
    timestamps = {key: [row["at_us"] for row in series] for key, series in groups.items()}
    newest_usable: dict[str, int] = {}
    for (venue, kind), series in groups.items():
        usable = [
            row["at_us"] for row in series
            if kind == "OI" and row.get("side_convention") in USABLE_SIDE_CONVENTIONS
            and row.get("open_interest_single_base_e8") is not None
        ]
        if usable:
            newest_usable[venue] = max(usable)
    aggregate = []
    if oi_times and newest_usable:
        first = (min(oi_times) + HOUR_US - 1) // HOUR_US * HOUR_US
        last = min(newest_usable.values()) // HOUR_US * HOUR_US
        aggregate = [_build_hour_row(at_us, groups, timestamps, venues) for at_us in range(first, last + 1, HOUR_US)]
    return {"schema": OI_AGGREGATE_SCHEMA, "symbol": symbol, "rows": aggregate}


def merge_oi_aggregate_documents(
    existing: dict[str, Any] | None, incoming: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    if existing is not None and existing.get("symbol") != incoming["symbol"]:
        raise ValueError("cannot merge aggregate documents for different symbols")
    merged, changed = cv.build_append_only_document(
        existing, incoming, schema=OI_AGGREGATE_SCHEMA, key_fields=("at_us",),
    )
    return {**merged, "symbol": incoming["symbol"]}, changed
