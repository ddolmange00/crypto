"""Binance Vision context archives (PLAN I38-a · I38-b): plan, CHECKSUM-verified download and staging sources for
``fundingRate`` (monthly) → ``funding_1m``, ``metrics`` (daily) → ``positioning_1m`` and ``open_interest_hist_1m``
(the same daily files, two formats) and ``aggTrades`` (monthly + daily) → ``trades_1m``.

**Endpoints (public GET only)**: the bucket listing and objects of :mod:`crypto_etl.sources.binance_archive`
(``data/futures/um/<cadence>/<dir>/<PAIR>/<PAIR>-<dir>-<period>.zip`` + ``.CHECKSUM``, verified on the listing
2026-09-27). Downloads reuse :func:`crypto_etl.sources.binance_vision.execute_download_plan` (same cache directory
``data/lake/_staging/_download/binance_um``, same download manifest, same prune by the lake manifest sources, DP-9);
raw archives are transient: stage → ``crypto-runtime lake ingest`` → ``lake prune-downloads``.

**Plan**: the UTC days ``[first_day, through_day]``; a whole month inside the range is taken as its monthly file
when the stream publishes monthly files, the other days as daily files; ``fundingRate`` publishes monthly files
only (a month not yet published is reported unavailable, never filled).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from crypto_contracts.timeutil import DAY_US
from crypto_etl.lake_context_rows import funding_coverage
from crypto_etl.lake_staging import StagingSource
from crypto_etl.sources.binance_archive import OBJECT_URL, ArchiveClient, ArchiveError, ListedObject, fetch_listing
from crypto_etl.sources.binance_vision import DOWNLOAD_DIR, UM_PREFIX, load_download_manifest
from crypto_etl.sources.replay_inventory import CORE_PAIRS, format_day, period_end_us, period_start_us

#: stream → (archive directory, CSV format, cadences the archive publishes).
CONTEXT_STREAMS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "funding_1m": ("fundingRate", "binance_funding", ("monthly",)),
    "positioning_1m": ("metrics", "binance_metrics", ("daily",)),
    "open_interest_hist_1m": ("metrics", "binance_metrics_oi", ("daily",)),
    "trades_1m": ("aggTrades", "binance_aggtrades", ("monthly", "daily")),
}


def _pair(symbol: str) -> str:
    return next(pair for pair, code in CORE_PAIRS.items() if code == symbol)


def _list_series(client: ArchiveClient, symbol: str, stream: str, cadence: str, first_day: str) -> dict[str, tuple[ListedObject, ListedObject]]:
    directory = CONTEXT_STREAMS[stream][0]
    pair = _pair(symbol)
    prefix = f"{UM_PREFIX}/{cadence}/{directory}/{pair}/"
    start = first_day if cadence == "daily" else first_day[:7]
    listed = {item.key: item for item in fetch_listing(client, prefix, f"{prefix}{pair}-{directory}-{start}")}
    pattern = re.compile(rf"{re.escape(prefix)}{pair}-{directory}-(\d{{4}}-\d{{2}}(?:-\d{{2}})?)\.zip")
    found = {}
    for key, item in listed.items():
        match = pattern.fullmatch(key)
        if match and f"{key}.CHECKSUM" in listed:
            found[match.group(1)] = (item, listed[f"{key}.CHECKSUM"])
    return found


def _plan_item(symbol: str, stream: str, cadence: str, period: str, pair: tuple[ListedObject, ListedObject]) -> dict[str, Any]:
    item, checksum = pair
    return {
        "symbol": symbol, "stream": stream, "cadence": cadence, "period": period, "key": item.key, "size": item.size,
        "last_modified": item.last_modified, "url": f"{OBJECT_URL}/{item.key}", "checksum_url": f"{OBJECT_URL}/{checksum.key}",
        "checksum_size": checksum.size, "local_path": item.key[len(UM_PREFIX) + 1 :],
    }


def build_context_plan(client: ArchiveClient, symbol: str, stream: str, first_day: str, through_day: str) -> dict[str, Any]:
    """Objects covering ``[first_day, through_day]`` of (symbol, stream) and the days no object covers (module docs)."""
    cadences = CONTEXT_STREAMS[stream][2]
    listed = {cadence: _list_series(client, symbol, stream, cadence, first_day) for cadence in cadences}
    days = range(period_start_us(first_day) // DAY_US, period_start_us(through_day) // DAY_US + 1)
    by_month: dict[str, list[int]] = {}
    for day in days:
        by_month.setdefault(format_day(day)[:7], []).append(day)
    objects, unavailable = [], []
    for month, month_days in sorted(by_month.items()):
        whole = month_days == list(range(period_start_us(month) // DAY_US, period_end_us(month) // DAY_US))
        monthly = listed.get("monthly", {}).get(month)
        if monthly is not None and (whole or "daily" not in cadences):
            objects.append(_plan_item(symbol, stream, "monthly", month, monthly))
            continue
        for day in month_days:
            daily = listed.get("daily", {}).get(format_day(day))
            if daily is not None:
                objects.append(_plan_item(symbol, stream, "daily", format_day(day), daily))
            else:
                unavailable.append({"symbol": symbol, "stream": stream, "day": format_day(day)})
    return {
        "symbol": symbol, "stream": stream, "first_day": first_day, "through_day": through_day, "objects": objects,
        "unavailable_days": unavailable, "monthly_superseded": [], "planned_bytes": sum(item["size"] + item["checksum_size"] for item in objects),
    }


def build_context_source(root: Path, record: dict[str, Any]) -> StagingSource:
    """Staging source of one downloaded context object (funding coverage shifted one minute, ``lake_context_rows``)."""
    stream = record["stream"]
    if stream not in CONTEXT_STREAMS:
        raise ArchiveError(f"{record['url']}: {stream} is not a context stream")
    path = root / DOWNLOAD_DIR / record["local_path"]
    if not path.is_file():
        raise ArchiveError(f"{record['local_path']}: recorded download is gone (maintenance GC after 3 days?): download again")
    coverage = (period_start_us(record["period"]), period_end_us(record["period"]))
    if stream == "funding_1m":
        coverage = funding_coverage(*coverage)
    return StagingSource(
        uri=record["url"], path=path, csv_format=CONTEXT_STREAMS[stream][1],
        source_revision=f"CHECKSUM sha256 {record['checksum_sha256']}; Last-Modified {record['last_modified']}",
        coverage=coverage, retrieved_at_us=record["retrieved_at_us"], sha256=record["sha256"],
    )


def resolve_context_sources(root: Path, plan: dict[str, Any]) -> list[StagingSource]:
    """Staging sources of every object of ``plan`` (downloaded, not pruned), coverage order."""
    records = {record["url"]: record for record in load_download_manifest(root)["objects"] if record["pruned_at_us"] is None}
    missing = [item["url"] for item in plan["objects"] if item["url"] not in records]
    if missing:
        raise ArchiveError(f"{len(missing)} planned object(s) not downloaded, e.g. {missing[:2]}")
    # metrics 일별 파일 하나가 positioning_1m·open_interest_hist_1m 두 원천을 함께 담는다. 내려받기 기록의 stream은 그 URL을
    # 처음 받은 계획의 것이라, 형식은 지금 적재하는 계획의 stream으로 정한다(2026-10-22 "sources of one format" 거부 원인).
    sources = [build_context_source(root, {**records[item["url"]], "stream": plan["stream"]}) for item in plan["objects"]]
    return sorted(sources, key=lambda source: source.coverage)
