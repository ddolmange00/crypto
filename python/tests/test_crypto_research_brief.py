"""crypto_research.brief (PLAN I38-d C90-21): the regime rule restatement, upcoming windows and latest surprise
extraction, on synthetic fixtures (no network, no real lake read)."""

from __future__ import annotations

import json
from pathlib import Path

from crypto_research import brief

DAY_US = 86_400_000_000
E8 = 100_000_000


def _series(series_id: str, values: list[float], start_day_us: int) -> dict:
    return {
        "id": series_id,
        "observations": [
            [f"day-{i}", round(v * E8), start_day_us + i * DAY_US + DAY_US, None]
            for i, v in enumerate(values)
        ],
    }


def _daily_doc(*, vix: float, sp500_trend: list[float], dollar: list[float], rates: list[float]) -> dict:
    start = 0
    return {
        "series": [
            _series("VIXCLS", [vix] * 201, start),
            _series("SP500", sp500_trend, start),
            _series("DTWEXBGS", dollar, start),
            _series("DGS10", rates, start),
        ]
    }


def test_risk_on_when_calm_vix_above_trend_no_stress() -> None:
    # 201 flat SP500 observations at 100, so the 200-obs mean == the latest close (at trend), then nudge up.
    sp = [100.0] * 200 + [105.0]
    dollar = [100.0] * 21  # flat, 0% change
    rates = [4.0] * 21  # flat, 0bp change
    doc = _daily_doc(vix=15.0, sp500_trend=sp, dollar=dollar, rates=rates)
    at_us = 201 * DAY_US
    regime = brief.evaluate_regime(doc, at_us)
    assert regime["risk"] == "RISK_ON"
    assert regime["vix"] == 15.0
    assert regime["above_trend"] is True
    assert not regime["dollar_stress"]
    assert not regime["rates_stress"]


def test_risk_off_on_high_vix_alone() -> None:
    sp = [100.0] * 201
    dollar = [100.0] * 21
    rates = [4.0] * 21
    doc = _daily_doc(vix=35.0, sp500_trend=sp, dollar=dollar, rates=rates)
    regime = brief.evaluate_regime(doc, 201 * DAY_US)
    assert regime["risk"] == "RISK_OFF"


def test_rates_stress_uses_absolute_basis_points_not_percent_change() -> None:
    # 4.00 -> 4.60 over 20 observations = +60bp (>= 50bp threshold) even though the *percent* change (+15%)
    # would also cross an unrelated threshold -- this test pins the correct unit (bp = absolute * 100).
    sp = [100.0] * 201
    dollar = [100.0] * 21
    rates = [4.0] * 20 + [4.60]
    doc = _daily_doc(vix=15.0, sp500_trend=sp, dollar=dollar, rates=rates)
    regime = brief.evaluate_regime(doc, 201 * DAY_US)
    assert abs(regime["rates_change_bp_20d"] - 60.0) < 1e-6
    assert regime["rates_stress"] is True


def test_dollar_stress_is_a_relative_percent_change() -> None:
    sp = [100.0] * 201
    dollar = [100.0] * 20 + [103.0]  # +3% over 20 obs, past the 2% threshold
    rates = [4.0] * 21
    doc = _daily_doc(vix=15.0, sp500_trend=sp, dollar=dollar, rates=rates)
    regime = brief.evaluate_regime(doc, 201 * DAY_US)
    assert round(regime["dollar_change_pct_20d"], 2) == 3.0
    assert regime["dollar_stress"] is True


def test_series_values_are_e8_scaled_on_read() -> None:
    doc = _daily_doc(vix=22.5, sp500_trend=[100.0] * 201, dollar=[100.0] * 21, rates=[4.0] * 21)
    series = brief._load_series(doc, "VIXCLS", 201 * DAY_US)
    assert series.latest()[1] == 22.5


def test_upcoming_windows_filters_by_horizon(tmp_path: Path) -> None:
    at_us = 10 * DAY_US
    calendar = {"events": [
        {"kind": "CPI", "release_at_us": at_us + 5 * DAY_US, "date_et": "2026-10-13"},
        {"kind": "FOMC", "release_at_us": at_us + 40 * DAY_US, "date_et": "2026-11-20"},
    ]}
    windows = brief.upcoming_windows(calendar, at_us, horizon_days=14)
    assert [w["kind"] for w in windows] == ["CPI"]


def test_latest_surprise_within_post_release_horizon_only() -> None:
    doc = {"rows": [
        {"kind": "CPI", "status": "MEASURED", "release_at_us": 0, "direction": "SUPPORTS_SHORT", "z_e8": 150_000_000},
        {"kind": "NFP", "status": "UNMEASURED", "release_at_us": 100, "direction": None, "z_e8": None},
    ]}
    inside = brief.latest_surprise(doc, at_us=1_000_000)
    assert inside is not None and inside["kind"] == "CPI"
    outside = brief.latest_surprise(doc, at_us=brief.SURPRISE_POST_RELEASE_HORIZON_US + 1)
    assert outside is None


def test_build_briefing_korean_end_to_end_on_synthetic_lake(tmp_path: Path) -> None:
    lake_root = tmp_path / "lake" / "macro"
    lake_root.mkdir(parents=True)
    daily = _daily_doc(vix=15.0, sp500_trend=[100.0] * 200 + [105.0], dollar=[100.0] * 21, rates=[4.0] * 21)
    (lake_root / "us_macro_daily.v1.json").write_text(json.dumps(daily), encoding="utf-8")
    (lake_root / "macro_calendar.v1.json").write_text(json.dumps({"events": []}), encoding="utf-8")
    (lake_root / "macro_surprise.v1.json").write_text(json.dumps({"rows": []}), encoding="utf-8")
    text = brief.build_briefing_korean(tmp_path / "lake", 201 * DAY_US)
    assert "RISK_ON" in text
    assert "예정 발표" in text
    assert "최근 서프라이즈" in text
    assert "제한:" in text
    assert "수집된 스냅샷 없음" in text  # PLAN I38-e: no options/cross_venue artifacts in this synthetic lake


# -- PLAN I38-e options + multi-venue sections --------------------------------------------------


def test_latest_gamma_and_dvol_pick_the_row_at_or_before_at_us(tmp_path: Path) -> None:
    options_dir = tmp_path / "options"
    options_dir.mkdir()
    gamma_doc = {"rows": [
        {"currency": "BTC", "snapshot_at_us": 100, "gex_total": 1.0, "gamma_notional_total": 1.0,
         "sign_convention": "dealer_long_call_short_put", "gamma_flip_level": 90.0, "max_pain": 100.0,
         "call_wall": 110.0, "put_wall": 90.0},
        {"currency": "BTC", "snapshot_at_us": 200, "gex_total": -2.0, "gamma_notional_total": 2.0,
         "sign_convention": "dealer_long_call_short_put", "gamma_flip_level": None, "max_pain": None,
         "call_wall": None, "put_wall": None},
        {"currency": "ETH", "snapshot_at_us": 150, "gex_total": 5.0, "gamma_notional_total": 5.0,
         "sign_convention": "dealer_long_call_short_put", "gamma_flip_level": None, "max_pain": None,
         "call_wall": None, "put_wall": None},
    ]}
    (options_dir / "gamma_btc.v1.json").write_text(json.dumps(gamma_doc), encoding="utf-8")
    dvol_doc = {"currency": "BTC", "rows": [{"at_us": 100, "open": 30, "high": 31, "low": 29, "close": 30.5}]}
    (options_dir / "dvol_btc.v1.json").write_text(json.dumps(dvol_doc), encoding="utf-8")

    assert brief.latest_gamma(tmp_path, "BTC", 150)["snapshot_at_us"] == 100  # 200 is after at_us
    assert brief.latest_gamma(tmp_path, "BTC", 200)["gex_total"] == -2.0
    assert brief.latest_gamma(tmp_path, "BTC", 50) is None  # before first collection
    assert brief.latest_gamma(tmp_path, "ETH", 200) is None  # ETH artifact file was never written
    assert brief.latest_dvol(tmp_path, "BTC", 150)["close"] == 30.5
    assert brief.latest_dvol(tmp_path, "ETH", 150) is None


def test_latest_premium_excludes_other_symbols_and_missing_artifact(tmp_path: Path) -> None:
    cross_venue_dir = tmp_path / "cross_venue"
    cross_venue_dir.mkdir()
    doc = {"rows": [{"symbol": "BTC", "at_us": 100, "premium_vs_spot_pct": 0.1, "premium_vs_perp_pct": 0.2}]}
    (cross_venue_dir / "premium_btc.v1.json").write_text(json.dumps(doc), encoding="utf-8")
    assert brief.latest_premium(tmp_path, "BTC", 200)["premium_vs_spot_pct"] == 0.1
    assert brief.latest_premium(tmp_path, "BTC", 50) is None
    assert brief.latest_premium(tmp_path, "BNB", 200) is None  # no Coinbase spot listing -> no artifact


def test_latest_oi_funding_splits_by_venue_and_kind(tmp_path: Path) -> None:
    cross_venue_dir = tmp_path / "cross_venue"
    cross_venue_dir.mkdir()
    doc = {"rows": [
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 100, "open_interest_base": 1000.0, "open_interest_usd": None},
        {"venue": "okx", "symbol": "BTC", "kind": "OI", "at_us": 100, "open_interest_base": 500.0, "open_interest_usd": None},
        {"venue": "bybit", "symbol": "BTC", "kind": "FUNDING", "at_us": 100, "funding_rate": 0.0001},
    ]}
    (cross_venue_dir / "oi_funding_btc.v1.json").write_text(json.dumps(doc), encoding="utf-8")
    result = brief.latest_oi_funding(tmp_path, "BTC", 200)
    assert result["bybit_oi"]["open_interest_base"] == 1000.0
    assert result["okx_oi"]["open_interest_base"] == 500.0
    assert result["bybit_funding"]["funding_rate"] == 0.0001
    assert result["okx_funding"] is None
    empty = brief.latest_oi_funding(tmp_path, "ETH", 200)
    assert empty == {"bybit_oi": None, "bybit_funding": None, "okx_oi": None, "okx_funding": None}


def test_build_options_cross_venue_lines_reports_measured_facts(tmp_path: Path) -> None:
    (tmp_path / "options").mkdir()
    (tmp_path / "cross_venue").mkdir()
    gamma_doc = {"rows": [{
        "currency": "BTC", "snapshot_at_us": 100, "gex_total": -12345.0, "gamma_notional_total": 12345.0,
        "sign_convention": "dealer_long_call_short_put", "gamma_flip_level": 71000.0, "max_pain": 84000.0,
        "call_wall": 90000.0, "put_wall": 60000.0,
    }]}
    (tmp_path / "options" / "gamma_btc.v1.json").write_text(json.dumps(gamma_doc), encoding="utf-8")
    oi_doc = {"rows": [
        {"venue": "bybit", "symbol": "BTC", "kind": "OI", "at_us": 100, "open_interest_base": 56311.0, "open_interest_usd": None},
    ]}
    (tmp_path / "cross_venue" / "oi_funding_btc.v1.json").write_text(json.dumps(oi_doc), encoding="utf-8")
    lines = brief.build_options_cross_venue_lines(tmp_path, "BTC", 200)
    assert any("음(풋 우위)" in line and "84,000" in line for line in lines)
    assert any("Bybit OI 56,311" in line for line in lines)


def test_build_options_cross_venue_lines_states_unmeasured_without_artifacts(tmp_path: Path) -> None:
    lines = brief.build_options_cross_venue_lines(tmp_path, "ETH", 200)
    assert any("수집된 스냅샷 없음" in line for line in lines)
    assert any("수집된 값 없음" in line for line in lines)
