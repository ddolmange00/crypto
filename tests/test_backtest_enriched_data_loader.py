from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.infra.backtest import enriched_data_loader as edl


def test_merge_enriched_rows_computes_oi_change_and_funding_at_or_before():
    t0 = int(datetime(2026, 5, 25, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    t1 = t0 + 15 * 60 * 1000

    points = edl.merge_enriched_rows(
        oi_rows=[
            {"timestamp": str(t0), "sumOpenInterest": "100.0", "sumOpenInterestValue": "1000"},
            {"timestamp": str(t1), "sumOpenInterest": "103.0", "sumOpenInterestValue": "1030"},
        ],
        lsr_rows=[
            {"timestamp": str(t0), "longShortRatio": "0.72", "longAccount": "0.42", "shortAccount": "0.58"},
            {"timestamp": str(t1), "longShortRatio": "1.35", "longAccount": "0.57", "shortAccount": "0.43"},
        ],
        funding_rows=[
            {"fundingTime": str(t0 - 8 * 3600 * 1000), "fundingRate": "-0.0005"},
            {"fundingTime": str(t1 + 1), "fundingRate": "0.0005"},
        ],
    )

    assert len(points) == 2
    assert points[0].funding_rate == -0.0005
    assert points[0].open_interest_change_pct is None
    assert points[0].long_short_ratio == 0.72
    assert points[1].funding_rate == -0.0005
    assert points[1].open_interest_change_pct == 3.0
    assert points[1].long_short_ratio == 1.35


def test_enriched_series_at_or_before_never_looks_ahead():
    base = datetime(2026, 5, 25, 0, 0, tzinfo=timezone.utc)
    series = edl.EnrichedSeries([
        edl.EnrichedPoint(base, funding_rate=-0.0005, open_interest_change_pct=2.0, long_short_ratio=0.7),
        edl.EnrichedPoint(base + timedelta(minutes=15), funding_rate=0.0005, open_interest_change_pct=3.0, long_short_ratio=1.3),
    ])

    point = series.at_or_before(base + timedelta(minutes=10))
    assert point is not None
    assert point.timestamp == base
    assert point.long_short_ratio == 0.7

    assert series.at_or_before(base - timedelta(seconds=1)) is None
    assert series.at_or_before(base + timedelta(minutes=45), max_age_ms=15 * 60 * 1000) is None


def test_save_and_load_cached_enriched_points(tmp_path, monkeypatch):
    monkeypatch.setattr(edl, "_CACHE_DIR", tmp_path)
    base = datetime(2026, 5, 25, 0, 0, tzinfo=timezone.utc)
    points = [
        edl.EnrichedPoint(
            base,
            funding_rate=-0.0005,
            open_interest=100.0,
            open_interest_change_pct=2.0,
            long_short_ratio=0.72,
        )
    ]

    path = edl.save_enriched_points("btcusdt", "15m", points)
    loaded = edl.load_cached_enriched_points("BTCUSDT", "15m")

    assert path == tmp_path / "BTCUSDT_15m.jsonl"
    assert len(loaded) == 1
    assert loaded.points[0].funding_rate == -0.0005
    assert loaded.points[0].open_interest_change_pct == 2.0
    assert loaded.points[0].long_short_ratio == 0.72
