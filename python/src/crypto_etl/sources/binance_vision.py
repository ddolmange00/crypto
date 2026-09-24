"""Binance Vision public archive: download plan, CHECKSUM-verified download, source selection, prune (PLAN I21 C20-01).

**Endpoints (public GET only)**: objects at ``https://data.binance.vision/<key>`` and the public
bucket listing the site itself reads (``BUCKET_URL`` of https://data.binance.vision/index.html =
``https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix=…``). Keys verified on
that listing (2026-09-24): ``data/futures/um/{monthly,daily}/{klines,markPriceKlines}/<PAIR>/1m/<PAIR>-1m-
<YYYY-MM | YYYY-MM-DD>.zip`` each with ``.zip.CHECKSUM`` (``<sha256>  <file name>``). Any other host or
scheme is refused before a request is built; no account, order or signed endpoint exists here.
HTTP = stdlib urllib, sequential, retry with exponential backoff on 429/5xx and transport errors, a
descriptive User-Agent.

**Plan**: BNB (``--full``) = the whole listed range; the other symbols = days from ``--gap-from``
(2026-07-31) through the last complete UTC day that no local replay dataset holds. A complete month
whose every day is wanted is taken as the monthly file, the rest as daily files, except a monthly file
superseded by later-published daily files that cover its month (:func:`_choose_objects`,
``monthly_superseded``); wanted days no listed object covers are reported as unavailable (never
filled). The StorageBudget (zone Z7 cap + free ≥ max(10GB, 1.5 × planned)) must pass before any byte
is fetched.

**Download**: ``data/lake/_staging/_download/binance_um/<key after data/futures/um/>``; each zip is streamed
to ``.part``, its sha256 compared with the ``.CHECKSUM`` value and the listed size, then renamed.
``download_manifest.json`` (same directory) records url, sha256, bytes, CHECKSUM value, Last-Modified,
ETag and retrieved_at_us per object and is rewritten atomically after every object. After a complete
run, monthly downloads the executed plan superseded are deleted; their records stay with
``pruned_at_us`` and ``pruned_reason``.

**Prune** (DP-9): a downloaded zip is deleted only when its sha256 (re-hashed from disk) is one of the
``sources[].sha256`` of the given lake manifest, i.e. it was ingested; ``--dry-run`` lists only.

**Cache semantics**: the runtime maintenance removes ``data/lake/_staging/_download/`` files (the zips and
``download_manifest.json`` alike) 3 days after their mtime. Nothing here assumes a file still exists: a
missing manifest reads as an empty cache, a planned object missing on disk is downloaded again (same URL,
same CHECKSUM check), and staging refuses a recorded download that is gone instead of staging around it.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib.metadata
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, TypeVar

from crypto_contracts.timeutil import DAY_US
from crypto_etl import legacy_export
from crypto_etl.lake_read import load_lake_manifest
from crypto_etl.lake_staging import StagingSource, now_us
from crypto_etl.sources.replay_inventory import (
    CORE_PAIRS, REPLAY_DATASETS, ReplayFile, format_day, list_replay_files, load_dataset_manifest, period_end_us, period_start_us,
)

OBJECT_URL = "https://data.binance.vision"
LISTING_URL = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ALLOWED_HOSTS = frozenset({"data.binance.vision", "s3-ap-northeast-1.amazonaws.com"})
UM_PREFIX = "data/futures/um"
STREAM_DIRS = {"bars_1m": "klines", "mark_1m": "markPriceKlines"}
STREAM_FORMATS = {"bars_1m": "binance_kline", "mark_1m": "binance_mark"}
DOWNLOAD_DIR = Path("data/lake/_staging/_download/binance_um")
DOWNLOAD_MANIFEST = DOWNLOAD_DIR / "download_manifest.json"
DOWNLOAD_SCHEMA = "crypto.v3.etl.binance_vision_downloads.v1"
PRUNED_INGESTED = "ingested: sha256 listed in the lake manifest sources (DP-9)"
PRUNED_SUPERSEDED = "superseded: the month was taken as daily files published after this monthly file"
GAP_FROM = "2026-07-31"  # PLAN C20-01: local datasets end 2026-07-30; the gap starts the next day
USER_AGENT = f"crypto_etl/{importlib.metadata.version('crypto-python')} (CRYPTO_PROJECT v3 H1 lake; public archive GET only)"
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
_S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_CHECKSUM = re.compile(r"([0-9a-f]{64})\s+(\S+)\s*")
_CHUNK = 1 << 20
T = TypeVar("T")


class ArchiveError(Exception):
    """A request, listing, checksum or manifest problem; the command stops (exit 2)."""


class ArchiveClient:
    """Sequential GET of public archive objects with retry/backoff (``open_url`` is injectable for tests)."""

    def __init__(
        self,
        open_url: Callable[..., Any] = urllib.request.urlopen,
        *,
        retries: int = 4,
        backoff_s: float = 2.0,
        timeout_s: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._open_url, self._retries, self._backoff_s, self._timeout_s, self._sleep = open_url, retries, backoff_s, timeout_s, sleep

    def fetch_bytes(self, url: str) -> tuple[bytes, dict[str, str]]:
        return self._with_retries(url, lambda response: (response.read(), dict(response.headers)))

    def fetch_to_file(self, url: str, path: Path) -> tuple[str, int, dict[str, str]]:
        """Streams the object into ``path``; returns (sha256, bytes, headers)."""

        def copy(response: Any) -> tuple[str, int, dict[str, str]]:
            digest, size = hashlib.sha256(), 0
            with open(path, "wb") as target:
                for chunk in iter(lambda: response.read(_CHUNK), b""):
                    digest.update(chunk)
                    target.write(chunk)
                    size += len(chunk)
                target.flush()
                os.fsync(target.fileno())
            return digest.hexdigest(), size, dict(response.headers)

        return self._with_retries(url, copy)

    def _with_retries(self, url: str, action: Callable[[Any], T]) -> T:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
            raise ArchiveError(f"{url}: only https GET of {sorted(ALLOWED_HOSTS)} is allowed")
        request = urllib.request.Request(url, method="GET", headers={"User-Agent": USER_AGENT})
        for attempt in range(self._retries + 1):
            try:
                with self._open_url(request, timeout=self._timeout_s) as response:
                    return action(response)
            except urllib.error.HTTPError as error:
                if error.code not in RETRY_STATUS or attempt == self._retries:
                    raise ArchiveError(f"{url}: HTTP {error.code}") from error
            except (OSError, http.client.HTTPException) as error:  # URLError, timeouts, resets, incomplete reads
                if attempt == self._retries:
                    raise ArchiveError(f"{url}: {error}") from error
            self._sleep(self._backoff_s * 2**attempt)
        raise ArchiveError(f"{url}: retries exhausted")


@dataclass(frozen=True)
class ListedObject:
    key: str
    size: int
    last_modified: str


def fetch_listing(client: ArchiveClient, prefix: str, marker: str | None = None) -> list[ListedObject]:
    """Every key under ``prefix`` (after ``marker``) from the public bucket listing, following truncation."""
    objects: list[ListedObject] = []
    while True:
        query = {"delimiter": "/", "prefix": prefix} | ({} if marker is None else {"marker": marker})
        body, _ = client.fetch_bytes(f"{LISTING_URL}?{urllib.parse.urlencode(query)}")
        tree, page = _read_listing_page(prefix, body)
        objects.extend(page)
        if tree.findtext(f"{_S3}IsTruncated") != "true":
            return objects
        if not page:
            raise ArchiveError(f"listing {prefix}: truncated page without keys")
        marker = tree.findtext(f"{_S3}NextMarker") or page[-1].key


def _read_listing_page(prefix: str, body: bytes) -> tuple[ET.Element, list[ListedObject]]:
    try:
        tree = ET.fromstring(body)
        page = [
            ListedObject(item.findtext(f"{_S3}Key"), int(item.findtext(f"{_S3}Size")), item.findtext(f"{_S3}LastModified"))
            for item in tree.iter(f"{_S3}Contents")
        ]
    except (ET.ParseError, TypeError, ValueError) as error:
        raise ArchiveError(f"listing {prefix}: not an S3 ListBucketResult ({error})") from error
    if any(not item.key or not item.last_modified for item in page):
        raise ArchiveError(f"listing {prefix}: an entry without Key or LastModified")
    return tree, page


# ---------------------------------------------------------------- plan


def build_series_prefix(cadence: str, stream: str, symbol: str) -> str:
    pair = next(pair for pair, code in CORE_PAIRS.items() if code == symbol)
    return f"{UM_PREFIX}/{cadence}/{STREAM_DIRS[stream]}/{pair}/1m/"


def fetch_series_objects(client: ArchiveClient, symbol: str, stream: str, daily_from: str | None) -> dict[str, dict[str, tuple[ListedObject, ListedObject]]]:
    """{cadence: {period: (zip object, its .CHECKSUM object)}}; daily keys from ``daily_from`` on when given."""
    found: dict[str, dict[str, tuple[ListedObject, ListedObject]]] = {}
    for cadence in ("monthly", "daily"):
        prefix = build_series_prefix(cadence, stream, symbol)
        pair = prefix.split("/")[-3]
        marker = f"{prefix}{pair}-1m-{daily_from}" if cadence == "daily" and daily_from is not None else None
        listed = {item.key: item for item in fetch_listing(client, prefix, marker)}
        pattern = re.compile(rf"{re.escape(prefix)}{pair}-1m-(\d{{4}}-\d{{2}}(?:-\d{{2}})?)\.zip")
        found[cadence] = {match.group(1): (item, listed[f"{key}.CHECKSUM"]) for key, item in listed.items() if (match := pattern.fullmatch(key)) and f"{key}.CHECKSUM" in listed}
    return found


def _compute_wanted_days(objects: dict[str, dict[str, Any]], local_days: set[str], full: bool, gap_from: str, through_day: str) -> list[int]:
    end = period_start_us(through_day) // DAY_US
    if full:
        starts = [period_start_us(period) // DAY_US for cadence in objects.values() for period in cadence]
        if not starts:
            return []
        return list(range(min(starts), end + 1))
    return [day for day in range(period_start_us(gap_from) // DAY_US, end + 1) if format_day(day) not in local_days]


def _choose_objects(objects: dict[str, dict[str, Any]], wanted: list[int], through_day: str) -> tuple[list[tuple[str, str, Any]], list[dict[str, str]], list[dict[str, Any]]]:
    """(cadence, period, object) per chosen object, wanted days no chosen object covers, and superseded monthly files.

    A complete, wholly wanted month is taken as its monthly file unless a daily file of that month was listed
    (re)published after the monthly file (listing LastModified) **and** daily files exist for every day of the
    month from the series' first listed daily file on: then the monthly may predate a correction or a late day
    (seen 2026-09-24: BNBUSDT markPriceKlines 2026-06 monthly of 2026-07-02 lacks 2026-06-29, whose daily file is of
    2026-07-23) and the month is taken as its daily files. When daily files do not cover the month the monthly
    is kept (BNBUSDT markPriceKlines 2021-01…06 monthlies hold full days that have no daily file); both cases are
    reported in ``monthly_superseded`` with ``taken``.
    """
    by_month: dict[str, list[int]] = {}
    for day in wanted:
        by_month.setdefault(format_day(day)[:7], []).append(day)
    chosen, unavailable, superseded = [], [], []
    through_end, first_daily = period_end_us(through_day), min(objects["daily"], default=None)
    for month, days in sorted(by_month.items()):
        monthly = objects["monthly"].get(month)
        dailies = {period: pair for period, pair in objects["daily"].items() if period[:7] == month}
        month_days = list(range(period_start_us(month) // DAY_US, period_end_us(month) // DAY_US))
        if monthly is not None and period_end_us(month) <= through_end and days == month_days:
            newer = [period for period, (item, _) in dailies.items() if item.last_modified > monthly[0].last_modified]
            uncovered = [day for day in month_days if first_daily is not None and format_day(day) >= first_daily and format_day(day) not in dailies]
            if newer:
                taken = "monthly" if uncovered else "daily"
                superseded.append({"month": month, "monthly_last_modified": monthly[0].last_modified, "newer_daily_files": len(newer), "days_without_daily_file": len(uncovered), "taken": taken})
            if not newer or uncovered:
                chosen.append(("monthly", month, monthly))
                continue
        for day in days:
            label = format_day(day)
            if label in dailies:
                chosen.append(("daily", label, dailies[label]))
            else:
                reason = "before the first listed daily file" if first_daily is None or label < first_daily else "no listed object"
                unavailable.append({"day": label, "reason": reason})
    return chosen, unavailable, superseded


def build_download_plan(
    root: Path,
    client: ArchiveClient,
    through_day: str,
    *,
    full_symbols: tuple[str, ...] = ("BNB",),
    gap_from: str = GAP_FROM,
    symbols: tuple[str, ...] = tuple(CORE_PAIRS.values()),
    streams: tuple[str, ...] = tuple(STREAM_DIRS),
) -> dict[str, Any]:
    """Objects to fetch for symbols × streams (default: every core symbol, both H1 streams), with planned bytes."""
    items, unavailable, superseded = [], [], []
    for symbol in symbols:
        for stream in streams:
            full = symbol in full_symbols
            local_days = set() if full else _read_local_days(root, symbol, stream)
            objects = fetch_series_objects(client, symbol, stream, None if full else gap_from)
            chosen, missing, stale = _choose_objects(objects, _compute_wanted_days(objects, local_days, full, gap_from, through_day), through_day)
            items.extend(_build_plan_item(symbol, stream, cadence, period, item) for cadence, period, item in chosen)
            unavailable.extend({"symbol": symbol, "stream": stream, **entry} for entry in missing)
            superseded.extend({"symbol": symbol, "stream": stream, **entry} for entry in stale)
    return {
        "through_day": through_day,
        "gap_from": gap_from,
        "full_symbols": list(full_symbols),
        "objects": items,
        "unavailable_days": unavailable,
        "monthly_superseded": superseded,
        "planned_bytes": sum(item["size"] + item["checksum_size"] for item in items),
    }


def _read_local_days(root: Path, symbol: str, stream: str) -> set[str]:
    days: set[str] = set()
    for file in list_replay_files(root, symbol, STREAM_DIRS[stream]):
        start, end = period_start_us(file.period) // DAY_US, period_end_us(file.period) // DAY_US
        days.update(format_day(day) for day in range(start, end))
    return days


def _build_plan_item(symbol: str, stream: str, cadence: str, period: str, pair: tuple[ListedObject, ListedObject]) -> dict[str, Any]:
    item, checksum = pair
    return {
        "symbol": symbol, "stream": stream, "cadence": cadence, "period": period, "key": item.key, "size": item.size,
        "last_modified": item.last_modified, "url": f"{OBJECT_URL}/{item.key}", "checksum_url": f"{OBJECT_URL}/{checksum.key}",
        "checksum_size": checksum.size, "local_path": item.key[len(UM_PREFIX) + 1 :],
    }


# ---------------------------------------------------------------- download manifest · download · prune


def load_download_manifest(root: Path) -> dict[str, Any]:
    path = root / DOWNLOAD_MANIFEST
    if not path.exists():
        return {"schema": DOWNLOAD_SCHEMA, "objects": []}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ArchiveError(f"{path}: {error}") from error
    if not isinstance(document, dict) or document.get("schema") != DOWNLOAD_SCHEMA or not isinstance(document.get("objects"), list):
        raise ArchiveError(f"{path}: not a {DOWNLOAD_SCHEMA} document")
    return document


def _write_download_manifest(root: Path, records: dict[str, dict[str, Any]]) -> None:
    path = root / DOWNLOAD_MANIFEST
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    document = {"schema": DOWNLOAD_SCHEMA, "objects": [records[url] for url in sorted(records)]}
    with open(temporary, "w", encoding="utf-8", newline="\n") as target:
        target.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
        target.flush()
        os.fsync(target.fileno())
    os.replace(temporary, path)


def execute_download_plan(root: Path, client: ArchiveClient, plan: dict[str, Any]) -> dict[str, int]:
    """Downloads every planned object not already present with its recorded sha256 (stops at the first failure),
    then retires downloaded monthly files the plan superseded by daily files (:func:`_retire_superseded_monthlies`)."""
    records = {record["url"]: record for record in load_download_manifest(root)["objects"]}
    counts = {"planned": len(plan["objects"]), "downloaded": 0, "already_present": 0, "already_ingested": 0, "downloaded_bytes": 0}
    for item in plan["objects"]:
        target = root / DOWNLOAD_DIR / item["local_path"]
        known = records.get(item["url"])
        if known is not None and known.get("pruned_reason") == PRUNED_INGESTED:
            counts["already_ingested"] += 1
            continue
        if known is not None and known["pruned_at_us"] is None and target.is_file() and legacy_export.compute_file_sha256(target) == known["sha256"]:
            counts["already_present"] += 1
            continue
        records[item["url"]] = _download_object(client, item, target)
        _write_download_manifest(root, records)
        counts["downloaded"] += 1
        counts["downloaded_bytes"] += records[item["url"]]["bytes"]
    counts["retired_superseded_monthly"] = _retire_superseded_monthlies(root, plan, records)
    return counts


def _retire_superseded_monthlies(root: Path, plan: dict[str, Any], records: dict[str, dict[str, Any]]) -> int:
    """Deletes a downloaded monthly zip whose month the executed plan took as daily files (all of them now present,
    the loop above having completed); its record keeps the provenance with ``pruned_at_us`` and ``pruned_reason``."""
    months = {(entry["symbol"], entry["stream"], entry["month"]) for entry in plan.get("monthly_superseded", []) if entry["taken"] == "daily"}
    retired = 0
    for record in records.values():
        if record["cadence"] != "monthly" or record["pruned_at_us"] is not None or (record["symbol"], record["stream"], record["period"]) not in months:
            continue
        (root / DOWNLOAD_DIR / record["local_path"]).unlink(missing_ok=True)
        record["pruned_at_us"], record["pruned_reason"] = now_us(), PRUNED_SUPERSEDED
        retired += 1
    if retired:
        _write_download_manifest(root, records)
    return retired


def _download_object(client: ArchiveClient, item: dict[str, Any], target: Path) -> dict[str, Any]:
    checksum_body, _ = client.fetch_bytes(item["checksum_url"])
    match = _CHECKSUM.fullmatch(checksum_body.decode("ascii", errors="replace"))
    if match is None or match.group(2) != Path(item["key"]).name:
        raise ArchiveError(f"{item['checksum_url']}: not '<sha256>  {Path(item['key']).name}'")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    retrieved_at_us = now_us()
    try:
        sha256, size, headers = client.fetch_to_file(item["url"], partial)
    except ArchiveError:
        partial.unlink(missing_ok=True)
        raise
    if sha256 != match.group(1) or size != item["size"]:
        partial.unlink()
        raise ArchiveError(f"{item['url']}: sha256 {sha256} / {size} B differ from CHECKSUM {match.group(1)} / listed {item['size']} B")
    os.replace(partial, target)
    return {
        "url": item["url"], "key": item["key"], "local_path": item["local_path"], "symbol": item["symbol"], "stream": item["stream"],
        "cadence": item["cadence"], "period": item["period"], "sha256": sha256, "bytes": size, "checksum_sha256": match.group(1),
        "checksum_url": item["checksum_url"], "last_modified": headers.get("Last-Modified"), "etag": headers.get("ETag"),
        "retrieved_at_us": retrieved_at_us, "pruned_at_us": None,
    }


def prune_downloads(root: Path, lake_manifest_path: Path, *, dry_run: bool) -> dict[str, Any]:
    """Deletes downloaded zips whose sha256 the lake manifest lists as an ingested source (module docs)."""
    manifest = load_lake_manifest(root, lake_manifest_path)
    if manifest["venue"] != "binance_um":
        raise ArchiveError(f"{lake_manifest_path}: venue {manifest['venue']} is not binance_um")
    ingested = {source["sha256"] for series in manifest["series"] for source in series["sources"]}
    records = {record["url"]: record for record in load_download_manifest(root)["objects"]}
    result: dict[str, Any] = {"dry_run": dry_run, "deleted": [], "kept_not_ingested": 0, "sha256_mismatch": [], "already_pruned": 0, "missing_on_disk": 0}
    for url in sorted(records):
        record = records[url]
        target = root / DOWNLOAD_DIR / record["local_path"]
        if not target.exists():
            result["already_pruned" if record["pruned_at_us"] is not None else "missing_on_disk"] += 1
            continue
        if record["sha256"] not in ingested:
            result["kept_not_ingested"] += 1
            continue
        if legacy_export.compute_file_sha256(target) != record["sha256"]:
            result["sha256_mismatch"].append(record["local_path"])
            continue
        result["deleted"].append(record["local_path"])
        if not dry_run:
            target.unlink()
            record["pruned_at_us"], record["pruned_reason"] = now_us(), PRUNED_INGESTED
    if not dry_run:
        _write_download_manifest(root, records)
    return result


# ---------------------------------------------------------------- staging sources


def resolve_binance_sources(root: Path, symbol: str, stream: str, first_month: str, last_month: str) -> list[StagingSource]:
    """Sources of (symbol, stream) for the months ``first_month``..``last_month``.

    A month with any downloaded daily file is staged from daily files (the plan took it daily: incomplete, or
    its monthly file superseded by later daily files); otherwise a downloaded monthly file covers its month.
    Each daily day uses its downloaded file, else the local replay dataset file. Hard-linked copies of one
    dataset path collapse to one source (a copy in a dataset whose manifest.json lists it is preferred);
    copies of one path with different contents are refused.
    """
    window = (period_start_us(first_month), period_end_us(last_month))
    downloads = [
        record
        for record in load_download_manifest(root)["objects"]
        if record["symbol"] == symbol and record["stream"] == stream and record["pruned_at_us"] is None and window[0] <= period_start_us(record["period"]) < window[1]
    ]
    missing = [record["local_path"] for record in downloads if not (root / DOWNLOAD_DIR / record["local_path"]).is_file()]
    if missing:
        raise ArchiveError(f"{len(missing)} recorded download(s) are gone (maintenance GC after 3 days?), e.g. {missing[:3]}: run lake download --plan again")
    daily_months = {record["period"][:7] for record in downloads if record["cadence"] == "daily"}
    monthly = {record["period"] for record in downloads if record["cadence"] == "monthly" and record["period"] not in daily_months}
    chosen = {record["period"]: _build_download_source(root, record, stream) for record in downloads if record["cadence"] == "daily" or record["period"] in monthly}
    candidates: dict[str, list[ReplayFile]] = {}
    for file in list_replay_files(root, symbol, STREAM_DIRS[stream]):
        if window[0] <= period_start_us(file.period) < window[1] and file.period not in chosen and file.period[:7] not in monthly:
            candidates.setdefault(file.period, []).append(file)
    entries: dict[str, dict[str, dict[str, Any]]] = {}
    for period, files in candidates.items():
        chosen[period] = _build_local_source(_select_local_copy(root, files, entries), stream, entries)
    return [chosen[period] for period in sorted(chosen)]


def compute_source_month_range(root: Path, symbol: str, stream: str) -> tuple[str, str] | None:
    """(first, last) UTC month that any local replay file or live download of (symbol, stream) covers; None when none."""
    months = [file.period[:7] for file in list_replay_files(root, symbol, STREAM_DIRS[stream])]
    months += [record["period"][:7] for record in load_download_manifest(root)["objects"] if record["symbol"] == symbol and record["stream"] == stream and record["pruned_at_us"] is None]
    return (min(months), max(months)) if months else None


def _read_manifest_entry(root: Path, file: ReplayFile, entries: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any] | None:
    if file.dataset_id not in entries:
        manifest = load_dataset_manifest(root / REPLAY_DATASETS / file.dataset_id)
        entries[file.dataset_id] = {} if manifest is None else {item["relative_path"]: {**item, "digest": manifest.get("digest")} for item in manifest.get("files", [])}
    entry = entries[file.dataset_id].get(file.relative)
    return entry if entry is not None and entry.get("status") == "present" else None


def _select_local_copy(root: Path, files: list[ReplayFile], entries: dict[str, dict[str, dict[str, Any]]]) -> ReplayFile:
    distinct: dict[tuple[int, int], ReplayFile] = {}
    for file in files:
        stat = os.stat(file.path)
        distinct.setdefault((stat.st_dev, stat.st_ino), file)
    if len(distinct) > 1 and len({legacy_export.compute_file_sha256(file.path) for file in distinct.values()}) > 1:
        raise ArchiveError(f"{files[0].relative}: local copies differ in content across {sorted(file.dataset_id for file in files)}")
    ordered = sorted(files, key=lambda file: file.dataset_id)
    return next((file for file in ordered if _read_manifest_entry(root, file, entries) is not None), ordered[0])


def _build_download_source(root: Path, record: dict[str, Any], stream: str) -> StagingSource:
    return StagingSource(
        uri=record["url"],
        path=root / DOWNLOAD_DIR / record["local_path"],
        csv_format=STREAM_FORMATS[stream],
        source_revision=f"CHECKSUM sha256 {record['checksum_sha256']}; Last-Modified {record['last_modified']}",
        coverage=(period_start_us(record["period"]), period_end_us(record["period"])),
        retrieved_at_us=record["retrieved_at_us"],
        sha256=record["sha256"],
    )


def _build_local_source(file: ReplayFile, stream: str, entries: dict[str, dict[str, dict[str, Any]]]) -> StagingSource:
    entry = entries.get(file.dataset_id, {}).get(file.relative)
    listed = entry is not None and entry.get("status") == "present"
    revision = (
        f"replay dataset {file.dataset_id} manifest.json digest {entry['digest']} lists sha256 {entry['sha256']}"
        if listed
        else f"replay dataset {file.dataset_id} (no manifest.json entry; the file sha256 is the only pin)"
    )
    return StagingSource(
        uri=(REPLAY_DATASETS / file.dataset_id / file.relative).as_posix(),
        path=file.path,
        csv_format=STREAM_FORMATS[stream],
        source_revision=revision,
        coverage=(period_start_us(file.period), period_end_us(file.period)),
        sha256=entry["sha256"] if listed else None,
    )
