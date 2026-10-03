"""I47 B3 aggregate contracts: small fixed fixtures, no network or operational lake writes."""

from __future__ import annotations

import argparse
import json
import shutil

import pytest

from crypto_etl import cross_venue as cv, cross_venue_cli as cli, oi_aggregate as oa, options
from crypto_etl.lake_read import LakeReadError
from crypto_etl.lake_schema import SCHEMA_DIR
from lake_testkit import REPO, build_lake_root, build_series_entry, final_lock, write_lake_file, write_manifest

E8 = 100_000_000
H = oa.HOUR_US
T0 = 1_785_542_400_000_000  # 2026-08-01 00:00Z, hourly grid


def _build_oi(venue, hour, quantity, *, delay=1, side="SINGLE_SIDE"):
    return {"venue": venue, "symbol": "BTC", "kind": "OI", "at_us": T0 + hour * H,
            "available_at_us": T0 + hour * H + delay, "raw_open_interest_e8": quantity * E8,
            "side_convention": side, "open_interest_single_base_e8": quantity * E8}


def _build_funding(venue, hour, rate, *, delay=2):
    return {"venue": venue, "symbol": "BTC", "kind": "FUNDING", "at_us": T0 + hour * H,
            "available_at_us": T0 + hour * H + delay, "funding_rate_e8": rate}


def test_missing_and_unverified_venues_are_null_not_zero():
    document = oa.build_oi_aggregate_document("BTC", [
        _build_oi("bybit", 0, 100), _build_oi("okx", 0, 9000, side="UNVERIFIED"),
    ])
    row = document["rows"][0]
    assert document["schema"] == "crypto.v3.cross_venue_oi_aggregate.v1"
    assert row["venues"] == {"binance": None, "bybit": 100 * E8, "okx": None}
    assert row["venues_present"] == ["bybit"]
    assert row["venues_expected"] == ["binance", "bybit", "okx"]
    assert row["aggregate_single_base_e8"] == 100 * E8
    assert row["complete"] is False


def test_sum_uses_coin_quantity_and_ignores_different_usd_valuations():
    rows = [_build_oi(venue, 0, quantity) for venue, quantity in (("binance", 2), ("bybit", 3), ("okx", 4))]
    for row, usd in zip(rows, (1000, 99999999, 1)):
        row["open_interest_usd_e8"] = usd * E8
    aggregate = oa.build_oi_aggregate_document("BTC", rows)["rows"][0]
    assert aggregate["aggregate_single_base_e8"] == 9 * E8
    assert aggregate["complete"] is True


def test_mixed_intervals_weighted_venues_and_max_dependency_availability():
    rows = [
        _build_oi("bybit", 8, 100, delay=5), _build_oi("binance", 8, 300, delay=6),
        _build_oi("okx", 8, 9000, side="UNVERIFIED"),
        _build_funding("bybit", 0, 7000, delay=8 * H + 40),
        _build_funding("bybit", 8, 8000, delay=10),
        _build_funding("binance", 0, 10000), _build_funding("binance", 4, 11000),
        _build_funding("binance", 8, 12000, delay=20),
        _build_funding("binance", 12, 99999999, delay=100000),
    ]
    row = oa.build_oi_aggregate_document("BTC", rows)["rows"][0]
    assert row["funding_per_hour_e8"] == {"binance": 3000, "bybit": 1000, "okx": None}
    assert row["weighted_funding_per_hour_e8"] == 2500
    assert row["weighted_funding_venues"] == ["binance", "bybit"]
    assert row["available_at_us"] == T0 + 8 * H + 40


def test_funding_first_row_does_not_use_a_future_settlement_interval():
    rows = [_build_oi("bybit", 1, 10), _build_funding("bybit", 0, 8000), _build_funding("bybit", 8, 8000)]
    row = oa.build_oi_aggregate_document("BTC", rows)["rows"][0]
    assert row["funding_per_hour_e8"]["bybit"] is None
    assert row["weighted_funding_per_hour_e8"] is None
    assert row["weighted_funding_venues"] == []
    assert row["available_at_us"] == T0 + H + 1


def test_missing_hour_has_null_sum_and_oi_is_not_carried_across_a_gap():
    rows = oa.build_oi_aggregate_document("BTC", [_build_oi("bybit", 0, 10), _build_oi("bybit", 2, 30)])["rows"]
    assert [row["at_us"] for row in rows] == [T0, T0 + H, T0 + 2 * H]
    assert rows[1]["venues"]["bybit"] is None
    assert rows[1]["aggregate_single_base_e8"] is None
    assert rows[1]["venues_present"] == []
    assert rows[1]["complete"] is False


def test_intra_hour_oi_labels_next_grid_and_future_oi_never_labels_previous_grid():
    early = _build_oi("binance", 0, 10)
    late = _build_oi("binance", 1, 99)
    late["at_us"] += H // 2
    late["available_at_us"] += H // 2
    closer = _build_oi("binance", 2, 7)
    closer["at_us"] += 60_000_000
    closer["available_at_us"] += 60_000_000
    rows = oa.build_oi_aggregate_document("BTC", [early, late, closer])["rows"]
    assert rows[1]["venues"]["binance"] is None
    assert rows[2]["venues"]["binance"] == 99 * E8
    assert rows[2]["available_at_us"] == T0 + 2 * H
    assert len(rows) == 3


def test_open_hour_is_not_emitted_so_append_only_keeps_the_closed_value():
    early = _build_oi("bybit", 0, 1)
    mid = _build_oi("bybit", 0, 10)
    mid["at_us"] += 40 * 60_000_000
    mid["available_at_us"] += 40 * 60_000_000
    first = oa.build_oi_aggregate_document("BTC", [early, mid], venues_expected=("bybit",))
    assert [row["at_us"] for row in first["rows"]] == [T0]
    late = _build_oi("bybit", 0, 12)
    late["at_us"] += 55 * 60_000_000
    late["available_at_us"] += 55 * 60_000_000
    closer = _build_oi("bybit", 1, 13)
    second = oa.build_oi_aggregate_document("BTC", [early, mid, late, closer], venues_expected=("bybit",))
    merged, changed = oa.merge_oi_aggregate_documents(first, second)
    assert changed == 0
    assert [row["at_us"] for row in merged["rows"]] == [T0, T0 + H]
    assert merged["rows"][1]["venues"]["bybit"] == 13 * E8


def test_a_lagging_expected_venue_holds_back_the_last_grid():
    rows = [_build_oi("binance", 0, 1), _build_oi("binance", 1, 2), _build_oi("binance", 3, 4),
            _build_oi("bybit", 0, 2), _build_oi("bybit", 1, 3)]
    document = oa.build_oi_aggregate_document("BTC", rows, venues_expected=("binance", "bybit"))
    assert [row["at_us"] for row in document["rows"]] == [T0, T0 + H]
    assert all(row["complete"] for row in document["rows"])


def test_observed_interval_can_change_without_a_fixed_eight_hour_assumption():
    rows = [_build_funding("bybit", 0, 8000), _build_funding("bybit", 8, 8000), _build_funding("bybit", 12, -8000)]
    per_hour = oa.build_funding_per_hour_rows(rows)
    assert [row["interval_us"] for row in per_hour] == [8 * H, 4 * H]
    assert [row["funding_per_hour_e8"] for row in per_hour] == [1000, -2000]


def test_expired_funding_and_zero_oi_do_not_enter_weighted_denominator():
    rows = [_build_oi("bybit", 16, 10), _build_oi("binance", 16, 0),
            _build_funding("bybit", 0, 8000), _build_funding("bybit", 8, 8000),
            _build_funding("binance", 8, 8000), _build_funding("binance", 16, 8000)]
    row = oa.build_oi_aggregate_document("BTC", rows)["rows"][0]
    assert row["funding_per_hour_e8"] == {"binance": 1000, "bybit": None, "okx": None}
    assert row["venues_present"] == ["binance", "bybit"]
    assert row["weighted_funding_per_hour_e8"] is None
    assert row["weighted_funding_venues"] == []


def test_negative_half_even_rate_and_weighted_average_rounding():
    rows = [_build_oi("bybit", 8, 1), _build_funding("bybit", 0, 0), _build_funding("bybit", 8, -12)]
    row = oa.build_oi_aggregate_document("BTC", rows)["rows"][0]
    assert row["funding_per_hour_e8"]["bybit"] == -2
    assert row["weighted_funding_per_hour_e8"] == -2


def test_append_only_and_canonical_reproducibility(tmp_path):
    rows = [_build_oi("binance", 0, 12), _build_oi("bybit", 0, 8)]
    first = oa.build_oi_aggregate_document("BTC", rows)
    reordered = oa.build_oi_aggregate_document("BTC", list(reversed(rows)))
    path, first_sha = options.write_canonical_json(tmp_path / "oi_aggregate_btc.v1.json", first)
    original = path.read_bytes()
    assert options.write_canonical_json(path, reordered)[1] == first_sha
    incoming = oa.build_oi_aggregate_document("BTC", [_build_oi("bybit", 0, 80), _build_oi("bybit", 1, 9)])
    merged, changed = oa.merge_oi_aggregate_documents(options.read_document(tmp_path, path.name), incoming)
    assert changed == 1
    assert merged["rows"][0] == first["rows"][0]
    assert merged["rows"][1]["aggregate_single_base_e8"] == 9 * E8
    assert len(merged["rows"]) == 2
    assert original == (json.dumps(first, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _build_binance_lake(tmp_path):
    root = build_lake_root(tmp_path, [final_lock("ELSEWHERE", ("BTC",), T0 + 10 * H, T0 + 11 * H)])
    for name in ("open_interest_hist.v1.json", "funding_rate.v1.json"):
        shutil.copyfile(REPO / SCHEMA_DIR / name, root / SCHEMA_DIR / name)
    oi = write_lake_file(root, "binance_um", "BTC", oa.BINANCE_OI_STREAM, {
        "open_time": [T0, T0 + H // 2, T0 + H, T0 + H, T0 + 8 * H],
        "revision": [0, 0, 0, 1, 0],
        "available_at": [T0 + 300_000_000, T0 + H // 2 + 7, T0 + H + 5, T0 + 9 * H, T0 + 8 * H + 7],
        "sum_open_interest_e8": [2 * E8, 3 * E8, 4 * E8, 99 * E8, 5 * E8],
    })
    funding = write_lake_file(root, "binance_um", "BTC", oa.BINANCE_FUNDING_STREAM, {
        "open_time": [T0 - 60_000_000, T0 + 4 * H - 60_000_000, T0 + 8 * H - 60_000_000],
        "revision": [0, 0, 0], "available_at": [T0 + 3_000_000, T0 + 4 * H + 3, T0 + 8 * H + 3],
        "funding_time": [T0, T0 + 4 * H, T0 + 8 * H], "funding_interval_hours": [4, 4, 4],
        "funding_rate_e8": [4000, 8000, 12000],
    })
    write_manifest(root, "binance_um", [build_series_entry(root, "BTC", oa.BINANCE_OI_STREAM, [oi]),
                                         build_series_entry(root, "BTC", oa.BINANCE_FUNDING_STREAM, [funding])])
    return root


def test_real_parquet_reader_projects_coin_e8_and_preserves_microseconds_and_first_revision(tmp_path):
    root = _build_binance_lake(tmp_path)
    lake_root = root / "data/lake"
    before = {path: path.read_bytes() for path in lake_root.rglob("*") if path.is_file()}
    rows = oa.read_binance_lake_rows(lake_root, "BTC", repo_root=root)
    oi = [row for row in rows if row["kind"] == "OI"]
    assert [row["open_interest_single_base_e8"] for row in oi] == [2 * E8, 4 * E8, 5 * E8]
    assert [row["available_at_us"] for row in oi] == [T0 + 300_000_000, T0 + H + 5, T0 + 8 * H + 7]
    hourly = oa.build_oi_aggregate_document("BTC", rows)["rows"]
    assert hourly[-1]["funding_per_hour_e8"]["binance"] == 3000
    assert hourly[-1]["available_at_us"] == T0 + 8 * H + 7
    assert all(path.read_bytes() == content for path, content in before.items())


def test_manifest_guard_and_holdout_mask_remain_fail_closed(tmp_path):
    root = _build_binance_lake(tmp_path)
    lake_root = root / "data/lake"
    from lake_testkit import write_ledger
    write_ledger(root, [final_lock("LOCKED", ("BTC",), T0 + H, T0 + 2 * H)])
    rows = oa.read_binance_lake_rows(lake_root, "BTC", repo_root=root)
    assert not any(row["at_us"] == T0 + H for row in rows)
    manifest_path = lake_root / "_manifests/binance_um.json"
    document = json.loads(manifest_path.read_text())
    document["series"][0]["files"][0]["path"] = "../outside.parquet"
    manifest_path.write_text(json.dumps(document))
    with pytest.raises(LakeReadError):
        oa.read_binance_lake_rows(lake_root, "BTC", repo_root=root)


def test_offline_cli_reads_v2_and_binance_fixture_without_network_or_source_writes(tmp_path, monkeypatch, capsys):
    import urllib.request
    from crypto_etl.__main__ import build_parser

    root = _build_binance_lake(tmp_path)
    lake_root = root / "data/lake"
    bybit = cv.build_bybit_oi_rows_v2("BTC", [{"timestamp": str((T0 + 8 * H) // 1000), "openInterest": "20"}],
                                    received_at_us=T0 + 8 * H + 9)
    options.write_canonical_json(lake_root / "cross_venue/oi_funding_btc.v2.json", cv.build_oi_funding_document_v2(bybit))
    before = {path: path.read_bytes() for path in lake_root.rglob("*") if path.is_file()}
    original_reader = oa.read_binance_lake_rows
    monkeypatch.setattr(oa, "read_binance_lake_rows", lambda lake, symbol: original_reader(lake, symbol, repo_root=root))

    def refuse_network(*args, **kwargs):
        raise AssertionError("oi-aggregate must be offline")

    monkeypatch.setattr(urllib.request, "urlopen", refuse_network)
    args = build_parser().parse_args(["cross-venue", "oi-aggregate", "--lake-root", str(lake_root), "--symbol", "BTC"])
    assert args.func(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["changed_rows"] == 0
    path = lake_root / "cross_venue/oi_aggregate_btc.v1.json"
    first_bytes = path.read_bytes()
    document = options.read_document(lake_root, "cross_venue/oi_aggregate_btc.v1.json")
    assert document["rows"][-1]["aggregate_single_base_e8"] == 15 * E8
    assert args.func(args) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == report["sha256"]
    assert path.read_bytes() == first_bytes
    assert all(path.read_bytes() == content for path, content in before.items())


def test_reader_refuses_v1_schema_and_cli_preserves_output_on_source_failure(tmp_path, capsys):
    options.write_canonical_json(tmp_path / "cross_venue/oi_funding_btc.v2.json", cv.build_oi_funding_document([]))
    output = tmp_path / "cross_venue/oi_aggregate_btc.v1.json"
    options.write_canonical_json(output, oa.build_oi_aggregate_document("BTC", [_build_oi("bybit", 0, 2)]))
    previous = output.read_bytes()
    assert cli.build_oi_aggregate_artifact(argparse.Namespace(lake_root=str(tmp_path), symbol="BTC")) == 2
    assert "v2" in capsys.readouterr().err
    assert output.read_bytes() == previous


def test_sources_with_premature_availability_are_refused():
    row = _build_oi("bybit", 0, 10, delay=-1)
    with pytest.raises(ValueError, match="availability"):
        oa.build_oi_aggregate_document("BTC", [row])
