"""crypto_etl.kraken_ohlcvt (PLAN I21 C20-06): core-pair members, staging source, and the cross-validation report that
computes nothing inside a FINAL_LOCK window (locked rows are counted, never parsed; wholly locked lake files are never
opened). Synthetic archive and lake under tmp_path only."""

from __future__ import annotations

import hashlib
import json
import zipfile

import numpy as np
import pytest

from crypto_etl import kraken_ohlcvt as ko
from crypto_etl.__main__ import main
from crypto_etl.capability_matrix import build_excluded_series
from crypto_etl.holdout import utc_us
from crypto_etl.lake_read import collect_series_files
from lake_testkit import bar_columns, build_lake_root, build_series_entry, final_lock, write_lake_file, write_manifest

MINUTE, HOUR = 60_000_000, 3_600_000_000
T0 = utc_us(2018, 1, 1)
POISON = "poisoned-value"  # a price field that fails parsing: counted as invalid if a locked row were ever parsed


def _seconds(instant_us: int) -> int:
    return instant_us // 1_000_000


def _line(instant_us: int, close: str, volume: str = "1.0", trades: int = 2) -> str:
    return f"{_seconds(instant_us)},{close},{close},{close},{close},{volume},{trades}"


def _poison(instant_us: int) -> str:
    return f"{_seconds(instant_us)},{POISON},{POISON},{POISON},{POISON},{POISON},1"


def _archive(root, extra_members=None):
    minute_rows = [_line(T0, "100.00"), _line(T0 + MINUTE, "100.00"), _line(T0 + 2 * MINUTE, "100.00")]
    minute_rows += [_poison(T0 + HOUR), _poison(T0 + HOUR + MINUTE), _line(T0 + 2 * HOUR, "100.00", volume="1.0")]
    minute_rows += [_line(T0 + 4 * HOUR, "100.00", volume="1.123456789")]  # unlocked, refused by the e8 parser (9 decimals)
    minute_rows += [_poison(utc_us(2019, 3, 1)), _poison(utc_us(2019, 3, 1, 0, 1))]
    hour_rows = [
        f"{_seconds(T0)},100.00,100.00,100.00,100.00,3.0,6",  # = the 3 minutes of 00:00
        _poison(T0 + HOUR),
        f"{_seconds(T0 + 2 * HOUR)},100.00,100.00,100.00,100.00,9.0,2",  # volume differs from the 1 minute of 02:00
        f"{_seconds(T0 + 3 * HOUR)},100.00,100.00,100.00,100.00,1.0,1",  # no 1m rows in 03:00
        f"{_seconds(T0 + 4 * HOUR)},100.00,100.00,100.00,100.00,1.0,2",  # its only 1m row was refused → hour skipped
    ]
    path = root / "research/lab/k.zip"
    path.parent.mkdir(parents=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("master_q4/XBTUSD_1.csv", "\n".join(minute_rows) + "\n")
        archive.writestr("master_q4/XBTUSD_60.csv", "\n".join(hour_rows) + "\n")
        archive.writestr("__MACOSX/master_q4/._XBTUSD_1.csv", "junk")
        for name, text in (extra_members or {}).items():
            archive.writestr(name, text)
    return path


def _lake_root(tmp_path):
    locks = [final_lock("HF1-A", ("BTC",), T0 + HOUR, T0 + 2 * HOUR), final_lock("HF1-B", ("BTC",), utc_us(2019, 1, 1), utc_us(2020, 1, 1))]
    root = build_lake_root(tmp_path, locks)
    closes = [10_000_000_000, 10_001_000_000, 10_002_000_000]
    open_file = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([T0, T0 + MINUTE, T0 + 2 * MINUTE, T0 + 2 * HOUR], closes + [10_000_000_000]), seq=0)
    locked_file = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([T0 + HOUR, T0 + HOUR + MINUTE]), seq=1)
    locked_path = root / "data/lake" / locked_file["path"]
    locked_path.write_bytes(b"\0" * locked_path.stat().st_size)  # not Parquet: opening it would raise
    manifest = write_manifest(root, "binance_um", [build_series_entry(root, "BTC", "bars_1m", [open_file, locked_file])])
    return root, manifest


def test_members_ignore_macosx_and_need_exactly_one():
    names = ["master_q4/XBTUSD_1.csv", "__MACOSX/master_q4/._XBTUSD_1.csv", "master_q4/XBTUSDT_1.csv"]
    assert ko.find_member(names, "XBTUSD", 1) == "master_q4/XBTUSD_1.csv"
    with pytest.raises(ko.KrakenError):
        ko.find_member(names + ["other/XBTUSD_1.csv"], "XBTUSD", 1)
    with pytest.raises(ko.KrakenError):
        ko.find_member(names, "BNBUSD", 1)


def test_staging_source_pins_the_member_and_the_archive(tmp_path):
    root, _ = _lake_root(tmp_path)
    archive = _archive(root)
    source = ko.build_kraken_source(root, archive.relative_to(root), "BTC")
    assert source.uri == "research/lab/k.zip!master_q4/XBTUSD_1.csv" and source.member == "master_q4/XBTUSD_1.csv"
    assert source.source_revision == f"archive sha256 {hashlib.sha256(archive.read_bytes()).hexdigest()}" and source.csv_format == "kraken_ohlcvt"


def test_report_excludes_locked_windows_and_counts_agreement(tmp_path):
    root, manifest = _lake_root(tmp_path)
    archive = _archive(root)
    files = collect_series_files(root, [manifest], [])
    report = ko.build_kraken_report(root, archive, files, ["BTC"])
    closes = {row["year"]: row for row in report["close_agreement"]}
    first = closes[2018]
    assert (first["kraken_minutes"], first["binance_minutes"], first["matched_minutes"]) == (4, 4, 4)
    assert first["kraken_locked_rows"] == 2 and first["kraken_invalid_rows"] == 1  # only the 9-decimal row: poison rows were skipped unparsed
    assert first["binance_files_opened"] == 1  # the wholly locked (corrupt) file was never opened
    bps = np.array([0.0, 1e4 / 10_001, 2e4 / 10_002, 0.0])
    assert first["median_abs_bps"] == round(float(np.median(bps)), 4) and first["p99_abs_bps"] == round(float(np.percentile(bps, 99)), 4)
    locked_year = closes[2019]
    assert locked_year["year_fully_locked"] and locked_year["kraken_minutes"] == 0 and locked_year["median_abs_bps"] is None
    assert locked_year["kraken_locked_rows"] == 2 and locked_year["kraken_invalid_rows"] == 0
    hourly = next(row for row in report["native_1h_vs_1m"] if row["year"] == 2018)
    assert {key: hourly[key] for key in ("compared_hours", "equal", "ohlc_mismatch", "volume_mismatch", "trades_mismatch", "native_only", "aggregate_only")} == {
        "compared_hours": 2, "equal": 1, "ohlc_mismatch": 0, "volume_mismatch": 1, "trades_mismatch": 0, "native_only": 1, "aggregate_only": 0,
    }
    assert hourly["native_locked_hours"] == 1 and hourly["native_invalid_rows"] == 0 and hourly["hours_skipped_invalid_rows"] == 1
    assert report["decision_input"] is False and report["locks"]["BTC"] == [[T0 + HOUR, T0 + 2 * HOUR], [utc_us(2019, 1, 1), utc_us(2020, 1, 1)]]
    assert POISON not in json.dumps(report["close_agreement"])


def test_a_member_that_goes_back_in_time_is_reported_and_leaves_no_partial_rows(tmp_path):
    root, manifest = _lake_root(tmp_path)
    backwards = "\n".join([_line(T0, "10.0"), _line(T0 + MINUTE, "10.0"), _line(T0, "10.0")]) + "\n"
    archive = _archive(root, {"master_q4/ETHUSD_1.csv": backwards, "master_q4/ETHUSD_60.csv": _line(T0, "10.0") + "\n"})
    report = ko.build_kraken_report(root, archive, collect_series_files(root, [manifest], []), ["BTC", "ETH"])
    assert "not strictly increasing" in report["member_errors"]["ETH"] and list(report["member_errors"]) == ["ETH"]
    assert {row["symbol"] for row in report["close_agreement"] + report["native_1h_vs_1m"]} == {"BTC"}
    assert main(["kraken-report", "--out", str(tmp_path / "out"), "--archive", str(archive), "--symbols", "BTC", "ETH", "--root", str(root)]) == 1


def test_cli_writes_the_report_and_fails_closed_without_a_ledger(tmp_path):
    root, manifest = _lake_root(tmp_path)
    archive = _archive(root)
    out = tmp_path / "out"
    assert main(["kraken-report", "--out", str(out), "--archive", str(archive), "--binance-manifest", str(manifest), "--symbols", "BTC", "--root", str(root)]) == 0
    assert "never a decision input" in (out / "kraken_crosscheck.md").read_text(encoding="utf-8")
    (root / "config/v3/holdout_ledger.jsonl").unlink()
    assert main(["kraken-report", "--out", str(tmp_path / "again"), "--archive", str(archive), "--symbols", "BTC", "--root", str(root)]) == 2


def test_bnb_is_excluded_as_a_source_defect_from_staging_and_the_report(tmp_path, capsys):
    root, manifest = _lake_root(tmp_path)
    archive = _archive(root, {"master_q4/BNBUSD_1.csv": _line(T0, "10.0") + "\n", "master_q4/BNBUSD_60.csv": _line(T0, "10.0") + "\n"})
    with pytest.raises(ko.KrakenError, match="excluded: source defect"):
        ko.build_kraken_source(root, archive, "BNB")
    report = ko.build_kraken_report(root, archive, collect_series_files(root, [manifest], []), ["BTC", "BNB"])
    assert report["excluded"]["BNB"].startswith("excluded: source defect") and report["member_errors"] == {}
    assert {row["symbol"] for row in report["close_agreement"] + report["native_1h_vs_1m"]} == {"BTC"}
    assert "excluded: source defect" in ko.render_markdown(report)
    assert main(["lake", "stage", "--venue", "kraken", "--symbol", "BNB", "--archive", str(archive), "--root", str(root)]) == 2
    assert "excluded: source defect" in capsys.readouterr().err
    assert [(item["venue"], item["symbol"], item["status"]) for item in build_excluded_series()] == [("kraken", "BNB", "excluded: source defect")]  # coverage matrix
