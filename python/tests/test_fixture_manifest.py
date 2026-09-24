"""crypto_etl fixture-manifest (PLAN I21 C20-05): FX-0918-A pins BTC bars_1m + mark_1m lake files of [2026-09-18, 2026-09-20)
UTC with sha256 verified from disk, rows in window and absent minutes; an absent bars_1m minute means T42. Synthetic lake only."""

from __future__ import annotations

import json

import pytest

from crypto_etl import fixture_manifest as fm
from crypto_etl.__main__ import main
from crypto_etl.holdout import utc_us
from lake_testkit import bar_columns, build_lake_root, build_series_entry, burned, final_lock, mark_columns, write_lake_file, write_manifest

MINUTE = 60_000_000
WINDOW_MINUTES = [fm.WINDOW[0] + index * MINUTE for index in range(2880)]


def _root(tmp_path, bars_minutes, locks=None):
    root = build_lake_root(tmp_path, locks or [burned("B06", ("BTC",), utc_us(2026, 9, 17, 15), utc_us(2026, 9, 20))])
    before = [fm.WINDOW[0] - MINUTE]  # a row outside the window in the same file
    bars = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns(before + bars_minutes))
    mark = write_lake_file(root, "binance_um", "BTC", "mark_1m", mark_columns(before + WINDOW_MINUTES))
    manifest = write_manifest(root, "binance_um", [build_series_entry(root, "BTC", "bars_1m", [bars]), build_series_entry(root, "BTC", "mark_1m", [mark])])
    return root, manifest


def test_an_absent_bars_minute_pins_the_t42_expectation(tmp_path):
    root, manifest = _root(tmp_path, [value for value in WINDOW_MINUTES if value != fm.WINDOW[0] + 2 * MINUTE])
    document = fm.build_fixture_manifest(root, manifest)
    bars, mark = document["streams"]["bars_1m"], document["streams"]["mark_1m"]
    assert (bars["rows_in_window"], bars["absent_minutes"], bars["absent_ranges"]) == (2879, 1, [["2026-09-18T00:02:00Z", "2026-09-18T00:03:00Z"]])
    assert (mark["rows_in_window"], mark["absent_minutes"]) == (2880, 0)
    assert document["expected_degradation"] == "T42" and "T42" in document["expected_degradation_basis"]
    assert bars["files"][0]["rows"] == 2880 and bars["files"][0]["sha256"] and bars["files"][0]["content_hash"] == "c" * 64
    assert document["lake_manifest"]["path"] == "data/lake/_manifests/binance_um.json" and document["holdout_rows"] == ["B06"]


def test_a_complete_window_has_no_degradation_and_the_file_is_byte_stable(tmp_path):
    root, manifest = _root(tmp_path, WINDOW_MINUTES)
    assert main(["fixture-manifest", "--manifest", str(manifest), "--root", str(root)]) == 0
    written = root / fm.FIXTURE_PATH
    first = written.read_bytes()
    assert json.loads(first)["expected_degradation"] is None
    assert main(["fixture-manifest", "--manifest", str(manifest), "--root", str(root)]) == 0
    assert written.read_bytes() == first


def test_a_changed_lake_file_or_a_final_lock_over_the_window_stops_it(tmp_path):
    root, manifest = _root(tmp_path / "a", WINDOW_MINUTES)
    lake_file = next((root / "data/lake/binance_um/BTC/bars_1m").rglob("*.parquet"))
    data = bytearray(lake_file.read_bytes())
    data[-20] ^= 0xFF
    lake_file.write_bytes(bytes(data))
    with pytest.raises(fm.FixtureError, match="sha256"):
        fm.build_fixture_manifest(root, manifest)
    locked_root, locked_manifest = _root(tmp_path / "b", WINDOW_MINUTES, [final_lock("HF1-X", ("BTC",), utc_us(2026, 9, 19), utc_us(2026, 9, 21))])
    with pytest.raises(fm.FixtureError, match="FINAL_LOCK"):
        fm.build_fixture_manifest(locked_root, locked_manifest)
