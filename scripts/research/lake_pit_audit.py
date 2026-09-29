#!/usr/bin/env python3
"""C90-01 ① 자료 무결·PIT 감사 (PLAN I33, STRATEGY EVID-00 ①) — 레이크 H1 스트림 행마다 `available_at`이 그 행을
실제로 알 수 있었던 가장 이른 시각보다 이르지 않은지(룩어헤드 0), `revision = 0`, `open_time` 중복 0을 DuckDB로
전수 검사한다. 읽기 전용. FINAL_LOCK 창은 파일째 건너뛰고(월 파티션이 잠금 창 안이면 열지 않음) 걸친 월은 행 술어로
뺀다(`crypto_etl.catalog.build_lock_predicate`, 카탈로그와 같은 규칙).

알 수 있는 가장 이른 시각(`knowable_at`):
  bars_1m · mark_1m · trades_1m  = open_time + 1분(봉 마감)
  open_interest_hist_1m · positioning_1m = open_time(스냅숏 시각; Binance 5분 통계는 창 끝 시각에 찍힘)
  funding_1m = funding_time(정산 시각)

실행: ``python/.venv/Scripts/python.exe scripts/research/lake_pit_audit.py --root . --venue binance_um --out <report.json>``
exit 0 = 위반 0 · 1 = 위반 > 0 · 2 = 입력 오류.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from crypto_etl.catalog import build_lock_predicate
from crypto_etl.lake_locks import is_span_inside, load_lock_windows, merge_windows, select_windows

KNOWABLE = {
    "bars_1m": "open_time + INTERVAL 1 MINUTE",
    "mark_1m": "open_time + INTERVAL 1 MINUTE",
    "trades_1m": "open_time + INTERVAL 1 MINUTE",
    "open_interest_hist_1m": "open_time",
    "positioning_1m": "open_time",
    "funding_1m": "funding_time",
}


def month_span_us(year: int, month: int) -> tuple[int, int]:
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)
    return int(start.timestamp() * 1_000_000), int(end.timestamp() * 1_000_000)


def list_readable_files(stream_dir: Path, merged: list[tuple[int, int | None]]) -> tuple[list[str], int]:
    """Parquet files of `stream_dir` whose month is not wholly inside a FINAL_LOCK window, and the skipped count."""
    files: list[str] = []
    skipped = 0
    for path in sorted(stream_dir.glob("year=*/month=*/*.parquet")):
        year = int(path.parent.parent.name.split("=")[1])
        month = int(path.parent.name.split("=")[1])
        t0, t1 = month_span_us(year, month)
        if merged and is_span_inside(t0, t1, merged):
            skipped += 1
            continue
        files.append(path.as_posix())
    return files, skipped


def audit_series(con: duckdb.DuckDBPyConnection, files: list[str], stream: str, predicate: str) -> dict:
    knowable = KNOWABLE[stream]
    source = f"read_parquet({files!r}, hive_partitioning = false)"
    row = con.execute(
        f"""
        SELECT count(*) AS rows,
               count(*) FILTER (WHERE revision <> 0) AS revision_nonzero,
               count(*) - count(DISTINCT open_time) AS duplicate_open_time,
               count(*) FILTER (WHERE available_at < {knowable}) AS pit_violations,
               min(epoch_ms(available_at) - epoch_ms({knowable})) AS min_lag_ms,
               quantile_cont(epoch_ms(available_at) - epoch_ms({knowable}), 0.5) AS median_lag_ms,
               min(open_time)::VARCHAR AS first_open_time,
               max(open_time)::VARCHAR AS last_open_time
        FROM {source}
        WHERE {predicate}
        """
    ).fetchone()
    keys = ("rows", "revision_nonzero", "duplicate_open_time", "pit_violations", "min_lag_ms", "median_lag_ms",
            "first_open_time", "last_open_time")
    return dict(zip(keys, row))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--venue", default="binance_um")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    lake = args.root / "data" / "lake" / args.venue
    if not lake.is_dir():
        print(f"lake_pit_audit: no lake directory {lake}", file=sys.stderr)
        return 2
    windows = load_lock_windows(args.root)
    con = duckdb.connect()
    results = []
    for symbol_dir in sorted(p for p in lake.iterdir() if p.is_dir() and not p.name.startswith("_")):
        merged = merge_windows(select_windows(windows, symbol_dir.name, args.venue))
        predicate = build_lock_predicate(merged)
        for stream_dir in sorted(p for p in symbol_dir.iterdir() if p.is_dir()):
            if stream_dir.name not in KNOWABLE:
                continue
            files, skipped = list_readable_files(stream_dir, merged)
            entry = {"symbol": symbol_dir.name, "stream": stream_dir.name, "files": len(files),
                     "files_skipped_locked": skipped}
            if files:
                entry.update(audit_series(con, files, stream_dir.name, predicate))
            results.append(entry)
            print(
                f"lake_pit_audit {args.venue} {entry['symbol']} {entry['stream']} rows={entry.get('rows', 0)} "
                f"pit_violations={entry.get('pit_violations', 0)} revision_nonzero={entry.get('revision_nonzero', 0)} "
                f"duplicates={entry.get('duplicate_open_time', 0)} min_lag_ms={entry.get('min_lag_ms')} "
                f"locked_files_skipped={skipped}"
            )
    bad = sum((r.get("pit_violations") or 0) + (r.get("revision_nonzero") or 0) + (r.get("duplicate_open_time") or 0)
              for r in results)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"venue": args.venue, "series": results, "violations": bad}, indent=1,
                                   default=str) + "\n", encoding="utf-8")
    print(f"lake_pit_audit total series={len(results)} violations={bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
