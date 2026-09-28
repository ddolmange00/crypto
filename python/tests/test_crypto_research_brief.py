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
