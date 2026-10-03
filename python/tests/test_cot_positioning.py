"""I47 B2 PIT, source-unit parsing, append-only artifacts and CLI; no network."""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import socket

import pytest

from crypto_contracts.num import E8, I64_MAX
from crypto_contracts.timeutil import DAY_US, MINUTE_US
from crypto_etl import cot_cli, cot_positioning as cot, cot_release_calendar as cal, options
from crypto_etl.sources import cftc


@pytest.fixture(autouse=True)
def refuse_network(monkeypatch):
    def fail_network(*args, **kwargs):
        raise AssertionError("test attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", fail_network)
    monkeypatch.setattr(socket, "create_connection", fail_network)


def build_raw_row(as_of="2026-09-29", code="133741", units="(5 Bitcoins)"):
    return {
        "report_date_as_yyyy_mm_dd": as_of + "T00:00:00",
        "cftc_contract_market_code": code, "cftc_market_code": "CME ", "futonly_or_combined": "FutOnly",
        "contract_units": units, "open_interest_all": "19596",
        "dealer_positions_long_all": "6892", "dealer_positions_short_all": "4212",
        "asset_mgr_positions_long": "5069", "asset_mgr_positions_short": "1483",
        "lev_money_positions_long": "4980", "lev_money_positions_short": "11836",
        "other_rept_positions_long": "285", "other_rept_positions_short": "0",
        "nonrept_positions_long_all": "1109", "nonrept_positions_short_all": "804",
    }


def read_utc_us(value):
    instant = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return int(instant.timestamp()) * 1_000_000


@pytest.mark.parametrize("as_of,expected", [
    ("2026-01-06", "2026-01-09T21:00:00Z"),  # EST: 15:30 + 30min = 21:00 UTC.
    ("2026-07-07", "2026-07-10T20:00:00Z"),  # EDT.
    ("2026-03-03", "2026-03-06T21:00:00Z"),
    ("2026-03-10", "2026-03-13T20:00:00Z"),
    ("2026-10-27", "2026-10-30T20:00:00Z"),
    ("2026-11-03", "2026-11-06T21:00:00Z"),
    ("2026-06-16", "2026-06-22T20:00:00Z"),  # Friday Juneteenth -> Monday.
    ("2026-06-30", "2026-07-06T20:00:00Z"),  # Friday observed July 4.
    ("2025-12-30", "2026-01-05T21:00:00Z"),  # Thursday New Year processing closure.
    ("2026-11-10", "2026-11-16T21:00:00Z"),  # Wednesday Veterans Day.
    ("2026-11-24", "2026-11-30T21:00:00Z"),  # Thanksgiving.
    ("2026-12-22", "2026-12-28T21:00:00Z"),
    ("2021-06-15", "2021-06-21T20:00:00Z"),
    ("2020-12-21", "2020-12-28T21:00:00Z"),  # Official Monday as-of preserved.
    ("2025-01-07", "2025-01-13T21:00:00Z"),  # Carter mourning.
])
def test_regular_dst_and_verified_holiday_releases(as_of, expected):
    assert cal.calculate_release_at_us(as_of) == read_utc_us(expected)


@pytest.mark.parametrize("as_of,expected", [
    ("2018-12-24", "2019-02-01T21:00:00Z"),
    ("2023-01-31", "2023-02-24T21:00:00Z"),
    ("2023-02-14", "2023-03-08T21:00:00Z"),
    ("2023-02-28", "2023-03-14T20:00:00Z"),
    ("2023-03-14", "2023-03-21T20:00:00Z"),
    ("2025-09-30", "2025-11-19T21:00:00Z"),
    ("2025-11-10", "2025-12-10T21:00:00Z"),
    ("2025-11-18", "2025-12-12T21:00:00Z"),  # Revised, not Nov 18's Dec 16 plan.
    ("2025-12-16", "2025-12-23T21:00:00Z"),
    ("2025-12-23", "2026-01-01T05:30:00Z"),  # Dec 31 date-only version -> midnight + buffer.
    ("2019-03-12", "2019-03-15T20:00:00Z"),  # Verified boundary after shutdown catch-up.
])
def test_verified_delays_override_the_normal_friday(as_of, expected):
    assert cal.calculate_release_at_us(as_of) == read_utc_us(expected)


@pytest.mark.parametrize("as_of", ["2018-12-31", "2019-01-08", "2019-03-05", "2025-11-11", "2024-11-26"])
def test_unverified_delay_or_holiday_is_omitted_and_reported(as_of):
    rows, excluded = cot.build_positioning_rows("BTC", [build_raw_row(as_of)], first_seen_us=read_utc_us("2026-10-03T00:00:00Z"))
    assert rows == []
    assert excluded[0]["as_of"] == as_of
    assert "unverified" in excluded[0]["reason"]


@pytest.mark.parametrize("as_of", ["2016-12-27", "2026-12-29", "2027-01-05", "2026-10-01"])
def test_dates_outside_verified_coverage_or_report_days_are_refused(as_of):
    with pytest.raises(cal.UnverifiedReleaseError):
        cal.calculate_release_at_us(as_of)


@pytest.mark.parametrize("delta,provenance", [
    (-MINUTE_US, "A_OBSERVED"), (0, "A_OBSERVED"), (3 * DAY_US, "A_OBSERVED"),
    (7 * DAY_US, "A_OBSERVED"), (7 * DAY_US + 1, "B_RECONSTRUCTED"), (200 * DAY_US, "B_RECONSTRUCTED"),
])
def test_forward_and_backfill_provenance_and_availability(delta, provenance):
    release = cal.calculate_release_at_us("2026-09-29")
    row = cot.build_positioning_row("BTC", build_raw_row(), first_seen_us=release + delta)
    assert row["provenance"] == provenance
    assert row["release_at_us"] == release
    assert row["first_seen_us"] == release + delta
    assert row["available_at_us"] == (max(release, release + delta) if provenance == "A_OBSERVED" else release)


def test_observation_window_uses_actual_delayed_release():
    release = read_utc_us("2025-11-19T21:00:00Z")
    row = cot.build_positioning_row("BTC", build_raw_row("2025-09-30"), first_seen_us=release + DAY_US)
    assert row["provenance"] == "A_OBSERVED"
    assert row["available_at_us"] == release + DAY_US


@pytest.mark.parametrize("symbol,text,expected", [
    ("BTC", "5 BITCOIN", 5 * E8), ("BTC", " (5 Bitcoins) ", 5 * E8),
    ("BTC", "0.10 Bitcoins", 10_000_000), ("BTC", "(Bitcoin X $0.10)", 10_000_000),
    ("BTC", "(Bitcoin X $0.25)", 25_000_000),  # Size read from text, never a fixed 0.1 fallback.
    ("ETH", "50 ETHER", 50 * E8), ("ETH", "(50 Index Points)", 50 * E8),
    ("ETH", "(0.1 Index Points)", 10_000_000), ("ETH", "(0.00000001 Ether)", 1),
])
def test_contract_units_are_exact_response_numbers(symbol, text, expected):
    assert cot.read_contract_units_base_e8(text, symbol) == expected


@pytest.mark.parametrize("text", [None, "", "5", "5 USD", "50 Index Points", "5 ETHER", "0 BITCOIN", "NaN BITCOIN", "-5 Bitcoins", "0.000000001 Bitcoins", "(5 Bitcoins", "(Bitcoin X $NaN)"])
def test_unparseable_units_reject_the_row_without_a_size_fallback(text):
    rows, excluded = cot.build_positioning_rows("BTC", [build_raw_row(units=text)], first_seen_us=read_utc_us("2026-10-03T00:00:00Z"))
    assert rows == []
    assert excluded[0]["as_of"] == "2026-09-29"


@pytest.mark.parametrize("symbol,code,units,size", [
    ("BTC", "133741", "(5 Bitcoins)", 5 * E8),
    ("BTC", "133742", "(Bitcoin X $0.10)", 10_000_000),
    ("ETH", "146021", "(50 Index Points)", 50 * E8),
    ("ETH", "146022", "(0.1 Index Points)", 10_000_000),
])
def test_all_four_markets_convert_each_position_and_oi_without_symbol_totals(symbol, code, units, size):
    row = cot.build_positioning_row(symbol, build_raw_row(code=code, units=units), first_seen_us=cal.calculate_release_at_us("2026-09-29"))
    assert row["contract_units_base_e8"] == size
    assert row["open_interest_base_e8"] == 19596 * size
    assert row["dealer_long_base_e8"] == 6892 * size
    assert row["asset_mgr_short_base_e8"] == 1483 * size
    assert row["lev_money_short_base_e8"] == 11836 * size
    assert row["other_rept_short_contracts"] == row["other_rept_short_base_e8"] == 0
    assert row["nonrept_long_base_e8"] == 1109 * size
    assert set(row) == cot.ROW_FIELDS
    assert set(cot.build_positioning_document(symbol, [row])) == {"schema", "symbol", "rows"}


@pytest.mark.parametrize("field,value", [
    ("dealer_positions_long_all", None), ("asset_mgr_positions_short", "NaN"),
    ("lev_money_positions_short", "-1"), ("open_interest_all", 1.5),
    ("nonrept_positions_short_all", True), ("cftc_contract_market_code", "133LM4"),
    ("cftc_market_code", None), ("futonly_or_combined", "Combined"),
    ("report_date_as_yyyy_mm_dd", "2026-09-29T12:00:00"),
    ("dealer_positions_long_all", "19597"), ("open_interest_all", str(I64_MAX)),
])
def test_missing_or_invalid_values_are_exclusions_not_zeros(field, value):
    raw = build_raw_row()
    raw[field] = value
    rows, excluded = cot.build_positioning_rows("BTC", [raw], first_seen_us=cal.calculate_release_at_us("2026-09-29"))
    assert rows == []
    assert len(excluded) == 1


def test_append_only_keeps_existing_source_and_all_observation_metadata(tmp_path):
    release = cal.calculate_release_at_us("2026-09-29")
    original_row = cot.build_positioning_row("BTC", build_raw_row(), first_seen_us=release + MINUTE_US)
    original = cot.build_positioning_document("BTC", [original_row])
    preserved = copy.deepcopy(original)
    changed_raw = build_raw_row()
    changed_raw["dealer_positions_long_all"] = "6893"
    changed = cot.build_positioning_row("BTC", changed_raw, first_seen_us=release + 50 * DAY_US)
    new = cot.build_positioning_row("BTC", build_raw_row(code="133742", units="(Bitcoin X $0.10)"), first_seen_us=release + MINUTE_US)
    merged, report = cot.merge_positioning_documents(original, cot.build_positioning_document("BTC", [new, changed]))
    assert original == preserved
    assert merged["rows"][0] == original_row
    assert report == {"new_rows": 1, "changed_rows": 1}
    path, sha = options.write_canonical_json(tmp_path / cot.build_artifact_path("BTC"), merged)
    assert options.read_document(tmp_path, cot.build_artifact_path("BTC")) == merged
    content = path.read_bytes()
    assert sha == hashlib.sha256(content).hexdigest()
    assert content == (json.dumps(merged, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    assert not path.with_suffix(".json.tmp").exists()


def test_refetch_with_only_a_later_observation_clock_is_byte_identical(tmp_path):
    release = cal.calculate_release_at_us("2026-09-29")
    row = cot.build_positioning_row("BTC", build_raw_row(), first_seen_us=release + MINUTE_US)
    old = cot.build_positioning_document("BTC", [row])
    incoming = cot.build_positioning_document("BTC", [cot.build_positioning_row("BTC", build_raw_row(), first_seen_us=release + 100 * DAY_US)])
    merged, report = cot.merge_positioning_documents(old, incoming)
    path, before_sha = options.write_canonical_json(tmp_path / "artifact.json", old)
    before = path.read_bytes()
    _, after_sha = options.write_canonical_json(path, merged)
    assert path.read_bytes() == before
    assert after_sha == before_sha
    assert report == {"new_rows": 0, "changed_rows": 0}


def test_canonical_rows_are_sorted_independently_of_fetch_order(tmp_path):
    seen = read_utc_us("2026-10-03T00:00:00Z")
    rows = [cot.build_positioning_row("BTC", build_raw_row(day, code, units), first_seen_us=seen) for day, code, units in [
        ("2026-09-29", "133742", "(Bitcoin X $0.10)"),
        ("2026-09-22", "133741", "(5 Bitcoins)"),
        ("2026-09-29", "133741", "(5 Bitcoins)"),
    ]]
    first = cot.build_positioning_document("BTC", rows)
    second = cot.build_positioning_document("BTC", list(reversed(rows)))
    assert [(row["as_of"], row["market_code"]) for row in first["rows"]] == [
        ("2026-09-22", "133741"), ("2026-09-29", "133741"), ("2026-09-29", "133742"),
    ]
    assert options.write_canonical_json(tmp_path / "first.json", first)[1] == options.write_canonical_json(tmp_path / "second.json", second)[1]


def test_wrong_existing_schema_symbol_and_duplicate_keys_are_refused():
    row = cot.build_positioning_row("BTC", build_raw_row(), first_seen_us=cal.calculate_release_at_us("2026-09-29"))
    incoming = cot.build_positioning_document("BTC", [row])
    for existing in [{**incoming, "schema": "other"}, {**incoming, "symbol": "ETH"}, {**incoming, "rows": [row, row]}]:
        with pytest.raises(ValueError):
            cot.merge_positioning_documents(existing, incoming)


def test_stored_backfill_cannot_bypass_a_verified_delayed_release():
    row = cot.build_positioning_row("BTC", build_raw_row("2025-09-30"), first_seen_us=read_utc_us("2026-10-03T00:00:00Z"))
    row["release_at_us"] = row["available_at_us"] = read_utc_us("2025-10-03T20:00:00Z")
    with pytest.raises(ValueError, match="predates"):
        cot.build_positioning_document("BTC", [row])


def test_socrata_pagination_filters_only_requested_markets_and_validated_day(monkeypatch):
    monkeypatch.setattr(cftc, "PAGE_SIZE", 2)
    captured = []
    fixtures = [[build_raw_row(), build_raw_row(code="133742")], [build_raw_row("2026-09-22")]]

    def fetch_json(path, params):
        captured.append(params)
        return fixtures[len(captured) - 1]

    monkeypatch.setattr(cftc, "fetch_json", fetch_json)
    assert list(cftc.fetch_tff_pages("BTC", from_day="2026-01-01")) == fixtures
    assert [query["$offset"] for query in captured] == [0, 2]
    assert all(query["$limit"] == 2 for query in captured)
    assert "'133741','133742'" in captured[0]["$where"]
    assert "146021" not in captured[0]["$where"]
    assert "report_date_as_yyyy_mm_dd >= '2026-01-01T00:00:00'" in captured[0]["$where"]
    assert "futonly_or_combined = 'FutOnly'" in captured[0]["$where"]
    with pytest.raises(ValueError):
        cftc.fetch_tff_page("BTC", from_day="2026-01-01' OR 1=1", limit=2)


def test_pagination_ceiling_refuses_partial_history(monkeypatch):
    monkeypatch.setattr(cftc, "PAGE_SIZE", 1)
    monkeypatch.setattr(cftc, "MAX_PAGES", 2)
    monkeypatch.setattr(cftc, "fetch_tff_page", lambda *args, **kwargs: [build_raw_row()])
    with pytest.raises(cftc.CftcError, match="ceiling"):
        list(cftc.fetch_tff_pages("BTC"))


def build_cli_parser():
    parser = argparse.ArgumentParser()
    cot_cli.register(parser.add_subparsers(required=True))
    return parser


def test_cli_schema_reporting_registration_and_post_receipt_clock(tmp_path, monkeypatch, capsys):
    parser = build_cli_parser()
    args = parser.parse_args(["cftc-tff", "--lake-root", str(tmp_path), "--symbol", "BTC"])
    assert args.from_day is None
    release = cal.calculate_release_at_us("2026-09-29")
    clock = [release - DAY_US]

    def fetch_pages(symbol, *, from_day):
        assert (symbol, from_day) == ("BTC", None)
        clock[0] = release + MINUTE_US  # Advance during the request.
        yield [build_raw_row(), build_raw_row("2019-01-08")]

    monkeypatch.setattr(cftc, "fetch_tff_pages", fetch_pages)
    monkeypatch.setattr(cot_cli.time, "time_ns", lambda: clock[0] * 1000)
    assert args.func(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rows"] == report["new_rows"] == 1
    assert report["changed_rows"] == 0
    assert report["excluded_as_of"] == ["2019-01-08"]
    assert "unverified" in report["excluded_rows"][0]["reason"]
    stored = options.read_document(tmp_path, cot.build_artifact_path("BTC"))
    assert stored["rows"][0]["first_seen_us"] == release + MINUTE_US
    assert stored["rows"][0]["available_at_us"] == release + MINUTE_US
    before = report["sha256"]
    assert args.func(args) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["sha256"] == before
    assert again["new_rows"] == again["changed_rows"] == 0


def test_cli_failed_later_page_keeps_existing_artifact(tmp_path, monkeypatch, capsys):
    row = cot.build_positioning_row("BTC", build_raw_row(), first_seen_us=cal.calculate_release_at_us("2026-09-29"))
    path, _ = options.write_canonical_json(tmp_path / cot.build_artifact_path("BTC"), cot.build_positioning_document("BTC", [row]))
    before = path.read_bytes()

    def fetch_pages(symbol, *, from_day):
        yield [build_raw_row("2026-09-22")]
        raise cftc.CftcError("fixture timeout")

    monkeypatch.setattr(cftc, "fetch_tff_pages", fetch_pages)
    args = build_cli_parser().parse_args(["cftc-tff", "--lake-root", str(tmp_path), "--symbol", "BTC", "--from", "2026-01-01"])
    assert args.func(args) == 2
    assert "timeout" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_cli_rejects_invalid_from_before_any_fetch():
    with pytest.raises(SystemExit) as refused:
        build_cli_parser().parse_args(["cftc-tff", "--lake-root", "unused", "--symbol", "ETH", "--from", "20260101"])
    assert refused.value.code == 2
