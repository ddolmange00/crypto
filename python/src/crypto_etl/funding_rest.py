"""``crypto_etl funding-rest --symbol S``: the settled funding of the CURRENT month into the lake ``funding_1m`` stream
(2026-10-25 정민님 "연구할 때 사용되는 모든 데이터들이 완벽하게 수집").

Why: data.binance.vision publishes ``fundingRate`` as monthly files only, so the lake had no row after the last month end
and every as-of reader carried the previous month's last rate forward for up to 30 days. ``/fapi/v1/fundingRate`` (public
market data, :mod:`crypto_etl.sources.binance_public`) returns the same settled rows — measured 2026-10-25: BTC 2026-09-30
00:00 / 08:00 / 16:00:00.002 equal the archive rows to the millisecond and the e8 rate — so the rows are written as one
``binance_funding`` CSV (the archive's own header and columns) and staged through the normal lake path. When the monthly
archive later covers the same month its rows are already present (dedupe), nothing is overwritten.

Source object: a zip with one CSV member under ``data/lake/_staging/_download/binance_rest/funding/`` (the staging source
contract is "one CSV inside a zip"); the caller removes it after a successful ingest. Coverage ``[month start, now − 1 min)``
in settlement time (shifted one minute like the monthly file, ``lake_context_rows.funding_coverage``): a settlement not yet
visible over REST falls outside the claimed coverage.
Output: one JSON object with ``job_dir`` (``crypto-runtime lake ingest --job``) and ``zip``; exit 0 ok · 1 no new row · 2 error.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crypto_etl.lake_context_rows import funding_coverage
from crypto_etl.lake_staging import StagingError, StagingSource, create_staging_job
from crypto_etl.sources import binance_public
from crypto_etl.sources.binance_context import CONTEXT_STREAMS

DOWNLOAD_DIR = Path("data/lake/_staging/_download/binance_rest/funding")
HEADER = "calc_time,funding_interval_hours,last_funding_rate"
MINUTE_US = 60 * 10**6
DEFAULT_INTERVAL_H = 8


def month_start_us(now: datetime) -> int:
    return int(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() * 10**6)


def build_csv(rows: list[dict[str, Any]], interval_h: int) -> str:
    """Archive-shaped CSV of REST ``fundingRate`` rows (``calc_time`` = ``fundingTime`` ms, rate as published)."""
    lines = [HEADER] + [f"{int(r['fundingTime'])},{interval_h},{r['fundingRate']}" for r in sorted(rows, key=lambda r: int(r["fundingTime"]))]
    return "\n".join(lines) + "\n"


def write_zip(path: Path, member: str, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(member, text)
    tmp = path.with_suffix(".zip.tmp")
    tmp.write_bytes(buf.getvalue())
    tmp.replace(path)


def run(args: argparse.Namespace) -> int:
    root = Path(args.root)
    now = datetime.now(timezone.utc)
    now_us = int(now.timestamp() * 10**6)
    t0_us = month_start_us(now)
    t1_us = (now_us - MINUTE_US) // MINUTE_US * MINUTE_US
    pair = f"{args.symbol.upper()}USDT"
    try:
        rows = binance_public.fetch_funding_history(pair, t0_us // 1000, t1_us // 1000 - 1)
        interval_h = binance_public.fetch_funding_intervals().get(pair, DEFAULT_INTERVAL_H)
    except binance_public.BinancePublicError as error:
        sys.stderr.write(f"funding-rest: {error}\n")
        return 2
    rows = [r for r in rows if t0_us // 1000 <= int(r["fundingTime"]) < t1_us // 1000]
    if not rows:
        sys.stdout.write(json.dumps({"symbol": args.symbol.upper(), "rows": 0}) + "\n")
        return 1
    last_ms = max(int(r["fundingTime"]) for r in rows)
    name = f"{pair}-fundingRate-rest-{now.strftime('%Y-%m')}-{last_ms}"
    zpath = root / DOWNLOAD_DIR / f"{name}.zip"
    write_zip(zpath, f"{name}.csv", build_csv(rows, interval_h))
    source = StagingSource(
        # the lake accepts an archive URL or a repository-relative object; the REST request is the source revision
        uri=f"{(DOWNLOAD_DIR / f'{name}.zip').as_posix()}!{name}.csv", member=f"{name}.csv",
        path=zpath, csv_format=CONTEXT_STREAMS["funding_1m"][1],
        source_revision=(f"REST GET {binance_public.FUTURES_HOST}/fapi/v1/fundingRate symbol={pair} startTime={t0_us // 1000} "
                         f"endTime={t1_us // 1000 - 1} retrieved {now.isoformat()}; interval {interval_h}h (fundingInfo)"),
        coverage=funding_coverage(t0_us, t1_us), retrieved_at_us=now_us,
    )
    try:
        result = create_staging_job(root, "binance_um", args.symbol.upper(), "funding_1m", [source])
    except StagingError as error:
        sys.stderr.write(f"funding-rest: {error}\n")
        return 2
    sys.stdout.write(json.dumps({"symbol": args.symbol.upper(), "rows": len(rows), "last_funding_ms": last_ms,
                                 "job_dir": str(result.job_dir), "zip": str(zpath), "reused": result.reused}) + "\n")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("funding-rest", help="current-month settled funding (public REST) → lake funding_1m staging job")
    p.add_argument("--symbol", required=True)
    p.add_argument("--root", default=".", help="repository root (default: cwd)")
    p.set_defaults(func=run)
