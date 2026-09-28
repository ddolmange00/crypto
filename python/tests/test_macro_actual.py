"""First-release actual value math (PLAN I38-f, ``crypto_etl.macro_actual``): MoM percent, level change, and the
CPI 2022-06 example (actual vs. reported, module docs ``crypto_etl.macro_actual``). Pure (no network)."""

from __future__ import annotations

from crypto_etl import macro_actual as actual


def test_mom_percent_matches_the_known_june_2022_cpi_print():
    # CPI-U SA index May 2022 292.296, June 2022 296.311 (BLS historical table, module docs).
    prior_e8, current_e8 = 292_296 * 1_000, 296_311 * 1_000  # keep 3 decimals of the index, scaled to E8 below
    prior_e8 *= actual.E8 // 1_000
    current_e8 *= actual.E8 // 1_000
    value = actual.mom_percent_e8(prior_e8, current_e8)
    assert 130_000_000 < value < 140_000_000  # ~1.3-1.4%, BLS headline was "1.3%"


def test_level_change_is_the_plain_e8_difference():
    assert actual.level_change_e8(200 * actual.E8, 250 * actual.E8) == 50 * actual.E8
    assert actual.level_change_e8(250 * actual.E8, 200 * actual.E8) == -50 * actual.E8


def test_build_actual_row_shapes_measured_and_unmeasured_rows():
    row = actual.build_actual_row("CPI", "2022-07-13", 1, "2022-06", 132_000_000, "FRED_FIRST_RELEASE")
    assert row["status"] == "MEASURED"
    assert row["unit"] == "PERCENT_E8"
    unmeasured = actual.build_actual_row(
        "NFP", "2024-01-10", 1, "", None, "FRED_FIRST_RELEASE", status="UNMEASURED", exclusion_reason="NO_FRED_FIRST_RELEASE_ON_DATE"
    )
    assert unmeasured["value_e8"] is None
    assert unmeasured["unit"] == "THOUSANDS_JOBS_E8"
