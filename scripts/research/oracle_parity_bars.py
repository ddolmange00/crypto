#!/usr/bin/env python3
"""C30-04 독립 오라클 parity 리포트 (PLAN I23) — ``crypto-runtime bars dump`` D1·W1·MO1 ↔ Binance 원본 1d·1w·1mo 봉,
``map dump --members`` 기간 레벨(PDH/PDL·PWH/PWL/PWC·PMH/PML/PMC) ↔ DuckDB SQL(레이크 1m, UTC 일·주·월).

실행(``python/.venv``, 읽기 전용):
  ``python/.venv/Scripts/python.exe scripts/research/oracle_parity_bars.py --root . --bars <bars.jsonl> … --map <map_members.jsonl> … --out <report.md> [--json <report.json>]``
출력: 계열마다 ``oracle_parity bars symbol=… tf=… compared=… mismatch=…`` · ``oracle_parity period symbol=… tf=… source=…
compared=… mismatch=…`` + ``oracle_parity total mismatch=<n> …``. exit 0 = mismatch 0 · 1 = mismatch > 0 · 2 = 입력·원장·
오라클 캐시·카탈로그 오류(리포트 없음).

분류·규칙 = :mod:`crypto_research.oracle_parity` 문서. 오라클 = :mod:`crypto_etl.sources.binance_oracle` 다운로드 캐시
(``python -m crypto_etl.sources.binance_oracle plan`` → ``crypto_etl lake download --plan``). FINAL_LOCK: 원장을 먼저 검증하고
잠금 창에 닿는 기간은 비교·SQL 집계 모두에서 뺀다(dump 쪽 오류 줄은 세기만 한다).
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import duckdb

from crypto_etl import holdout
from crypto_etl.catalog import CatalogError, connect_catalog
from crypto_etl.lake_locks import load_lock_windows, select_windows
from crypto_etl.sources.binance_archive import ArchiveError
from crypto_etl.sources.binance_oracle import OracleBar, read_oracle_bars
from crypto_research import oracle_parity as op
from crypto_research.dumps import DumpBar, DumpError, MapLine, iter_map_dump, read_bars_dump

VENUE = "binance_um"


def _read_file_facts(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(8 << 20), b""):
            digest.update(chunk)
    return {"path": path.as_posix(), "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def _read_git_head(root: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _read_bars(paths: Sequence[Path]) -> tuple[dict[tuple[str, str], list[DumpBar]], list[dict[str, Any]], list[dict[str, Any]]]:
    series: dict[tuple[str, str], list[DumpBar]] = {}
    errors, summaries = [], []
    for path in paths:
        bars, file_errors, file_summaries = read_bars_dump(path)
        for bar in bars:
            if bar.venue != VENUE or bar.tf not in op.TF_STREAMS or bar.symbol not in holdout.CORE_SYMBOLS:
                raise DumpError(f"{path}: {bar.venue} {bar.symbol} {bar.tf} is not a {VENUE} core-symbol D1/W1/MO1 bar")
            series.setdefault((bar.symbol, bar.tf), []).append(bar)
        errors.extend(file_errors)
        summaries.extend({"file": path.name, **summary} for summary in file_summaries)
    return series, errors, summaries


def _load_oracle(root: Path, symbol: str, stream: str, cache: dict[tuple[str, str], Any]) -> tuple[dict[int, OracleBar], dict[str, int]]:
    if (symbol, stream) not in cache:
        bars, provenance = read_oracle_bars(root, symbol, stream)
        usable, counts = op.build_oracle_index(bars)
        cache[(symbol, stream)] = (usable, counts, provenance)
    usable, counts, _ = cache[(symbol, stream)]
    return usable, counts


def compare_bars(root: Path, series: dict[tuple[str, str], list[DumpBar]], locks: dict[str, Any], cache: dict[tuple[str, str], Any]) -> list[op.SeriesResult]:
    results = []
    for (symbol, tf), bars in sorted(series.items(), key=lambda item: (symbol_rank(item[0][0]), list(op.TF_STREAMS).index(item[0][1]))):
        native, counts = _load_oracle(root, symbol, op.TF_STREAMS[tf], cache)
        days = native if tf == "D1" else _load_oracle(root, symbol, "oracle_1d", cache)[0]
        result = op.compare_bar_series(symbol, tf, bars, native, days, locks[symbol])
        result.counts.update({f"cache_{name}": value for name, value in counts.items() if value})
        results.append(result)
    return results


def symbol_rank(symbol: str) -> int:
    return holdout.CORE_SYMBOLS.index(symbol) if symbol in holdout.CORE_SYMBOLS else len(holdout.CORE_SYMBOLS)


def compare_periods(root: Path, paths: Sequence[Path], locks: dict[str, Any]) -> tuple[list[op.SeriesResult], dict[str, Any]]:
    members: dict[tuple[str, str, str, int], op.PeriodMember] = {}
    facts: dict[str, Any] = {"lines": 0, "error_lines": 0, "errors_by_text": {}, "summaries": []}
    for path in paths:
        for item in iter_map_dump(path):
            if not isinstance(item, MapLine):
                facts["summaries"].append({"file": path.name, **item})
                continue
            facts["lines"] += 1
            if item.error is not None:
                facts["error_lines"] += 1
                facts["errors_by_text"][item.error[:160]] = facts["errors_by_text"].get(item.error[:160], 0) + 1
            elif item.members is None:
                raise DumpError(f"{path}: map dump line without members — run `crypto-runtime map dump … --members`")
            else:
                op.collect_period_members(item.symbol, item.members, members)
    connection = connect_catalog(root)
    try:
        results = op.compare_period_members(connection, members, locks)
    finally:
        connection.close()
    return [results[key] for key in sorted(results, key=lambda key: (symbol_rank(key[0]), key[1], key[2]))], facts


def _build_summary_line(kind: str, result: op.SeriesResult, series: str, mismatch: int) -> str:
    counts = " ".join(f"{name}={value}" for name, value in sorted(result.counts.items()) if name != "mismatch")
    return f"oracle_parity {kind} symbol={result.symbol} {series} mismatch={mismatch} {counts}"


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# C30-04 독립 오라클 parity 리포트", "",
        f"- 생성: {report['generated_at']} · git HEAD `{report['git_head']}` · 원장 `{report['ledger']}`",
        f"- **total mismatch = {report['total_mismatch']}** (bars {report['bars_mismatch']} · period {report['period_mismatch']})", "",
        "## 입력", "", "| 파일 | bytes | sha256 |", "|---|---|---|",
        *[f"| {item['path']} | {item['bytes']} | `{item['sha256'][:16]}…` |" for item in report["inputs"]], "",
        "## FINAL_LOCK 창(심볼별 병합, binance_um)", "",
        *[f"- {symbol}: {windows}" for symbol, windows in report["locks"].items()], "",
        "## 오라클 캐시 출처", "", "| symbol | stream | objects | bytes | Last-Modified 범위 | retrieved_at_us 범위 |", "|---|---|---|---|---|---|",
        *[f"| {row['symbol']} | {row['stream']} | {row['objects']} | {row['bytes']} | {row['last_modified']} | {row['retrieved']} |" for row in report["oracle_provenance"]], "",
        "## 봉 계열 (bars dump ↔ 원본 봉)", "", "| symbol | tf | 분류별 개수 | mismatch |", "|---|---|---|---|",
        *[f"| {row['symbol']} | {row['tf']} | {row['counts']} | **{row['mismatch']}** |" for row in report["bars"]], "",
        "## 기간 레벨 (map dump members ↔ DuckDB SQL)", "", "| symbol | tf · source | 분류별 개수 | mismatch |", "|---|---|---|---|",
        *[f"| {row['symbol']} | {row['tf']} | {row['counts']} | **{row['mismatch']}** |" for row in report["periods"]], "",
        f"- map dump 줄 {report['map_facts'].get('lines', 0)} · 오류 줄 {report['map_facts'].get('error_lines', 0)} (잠금 창 등, 세기만 함)",
        f"- bars dump 오류 줄 {len(report['bars_errors'])}", "", "## 예시(계열마다 최대 20건)", "",
    ]
    for row in report["bars"] + report["periods"]:
        for example in row["examples"]:
            lines.append(f"- {row['symbol']} {row['tf']}: `{json.dumps(example, ensure_ascii=False, sort_keys=True)}`")
    lines += ["", "## dump 요약 줄", "", *[f"- `{json.dumps(item, ensure_ascii=False, sort_keys=True)}`" for item in report["summaries"]]]
    return "\n".join(lines) + "\n"


def _build_provenance_rows(cache: dict[tuple[str, str], Any]) -> list[dict[str, Any]]:
    rows = []
    for (symbol, stream), (_, _, provenance) in sorted(cache.items(), key=lambda item: (symbol_rank(item[0][0]), item[0][1])):
        parsed = [email.utils.parsedate_to_datetime(item["last_modified"]) for item in provenance if item["last_modified"]]
        modified = [moment.strftime("%Y-%m-%dT%H:%MZ") for moment in sorted(parsed)]
        missing = sum(1 for item in provenance if not item["last_modified"])
        retrieved = sorted(int(item["retrieved_at_us"]) for item in provenance if item["retrieved_at_us"] is not None)
        rows.append({
            "symbol": symbol, "stream": stream, "objects": len(provenance), "bytes": sum(int(item["bytes"]) for item in provenance),
            "last_modified": (f"{modified[0]} … {modified[-1]}" if modified else "—") + (f" (없음 {missing})" if missing else ""), "retrieved": f"{retrieved[0]} … {retrieved[-1]}" if retrieved else "—",
        })
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root")
    parser.add_argument("--bars", type=Path, nargs="*", default=[], help="crypto-runtime bars dump JSONL (D1·W1·MO1)")
    parser.add_argument("--map", type=Path, nargs="*", default=[], help="crypto-runtime map dump --members JSONL (period levels)")
    parser.add_argument("--out", type=Path, required=True, help="markdown report")
    parser.add_argument("--json", type=Path, help="optional JSON report")
    args = parser.parse_args(argv)
    if not args.bars and not args.map:
        parser.error("give --bars and/or --map")
    try:
        ledger = holdout.verify_ledger(args.root / holdout.LEDGER_PATH).status_line()
        windows = load_lock_windows(args.root)
        locks = {symbol: select_windows(windows, symbol, VENUE) for symbol in holdout.CORE_SYMBOLS}
        series, bars_errors, summaries = _read_bars(args.bars)
        cache: dict[tuple[str, str], Any] = {}
        bars = compare_bars(args.root, series, locks, cache)
        periods, map_facts = compare_periods(args.root, args.map, locks) if args.map else ([], {})
        inputs = [_read_file_facts(path) for path in [*args.bars, *args.map]]
        head = _read_git_head(args.root)
    except (holdout.HoldoutError, DumpError, ArchiveError, CatalogError, duckdb.Error, OSError, subprocess.CalledProcessError) as error:
        sys.stderr.write(f"oracle_parity: {error}\n")
        return 2
    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "git_head": head, "ledger": ledger, "inputs": inputs,
        "locks": {symbol: [[op.format_utc(t0), None if t1 is None else op.format_utc(t1)] for t0, t1 in value] for symbol, value in locks.items()},
        "oracle_provenance": _build_provenance_rows(cache), "bars_errors": bars_errors, "map_facts": map_facts,
        "summaries": summaries + map_facts.get("summaries", []),
        "bars": [{"symbol": r.symbol, "tf": r.tf, "counts": dict(sorted(r.counts.items())), "mismatch": r.mismatch, "examples": r.examples} for r in bars],
        "periods": [{"symbol": r.symbol, "tf": r.tf, "counts": dict(sorted(r.counts.items())), "mismatch": r.counts.get("mismatch", 0), "examples": r.examples} for r in periods],
    }
    report["bars_mismatch"] = sum(row["mismatch"] for row in report["bars"])
    report["period_mismatch"] = sum(row["mismatch"] for row in report["periods"])
    report["total_mismatch"] = op.compute_total_mismatch(bars, periods)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_markdown(report), encoding="utf-8", newline="\n")
    if args.json is not None:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    for result in bars:
        print(_build_summary_line("bars", result, f"tf={result.tf}", result.mismatch))
    for result in periods:
        print(_build_summary_line("period", result, f"tf={result.tf.replace(' ', ' source=')}", result.counts.get("mismatch", 0)))
    print(f"oracle_parity total mismatch={report['total_mismatch']} bars_series={len(bars)} period_series={len(periods)} bars_errors={len(bars_errors)} map_error_lines={map_facts.get('error_lines', 0)} out={args.out.as_posix()}")
    return 0 if report["total_mismatch"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
