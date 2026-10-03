"""DefiLlama stablecoin history normalization and append-only artifact behavior."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json

from crypto_etl import options, stablecoin_liquidity as supply
from crypto_etl import slow_context_cli


def _day_s(day: str) -> int:
    return int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())


def test_build_rows_skips_today_and_missing_observations_and_sets_pit_delay():
    observed = _day_s("2026-10-03") * 1_000_000 + 20_000_000_000
    raw = [
        {"date": str(_day_s("2026-10-01")), "totalCirculatingUSD": {"peggedUSD": 10.12345678}},
        {"date": str(_day_s("2026-10-02")), "totalCirculatingUSD": {}},
        {"date": str(_day_s("2026-10-03")), "totalCirculatingUSD": {"peggedUSD": 99}},
    ]
    rows = supply.build_rows(raw, observed_at_us=observed)
    assert rows == [{
        "day": "2026-10-01", "at_us": _day_s("2026-10-01") * 1_000_000,
        "total_circulating_usd_e8": 1_012_345_678,
        "available_at_us": (_day_s("2026-10-02") + supply.PUBLISH_LAG_S) * 1_000_000,
        "first_seen_us": observed,
    }]


def test_merge_preserves_stored_revision_and_sorts():
    observed = _day_s("2026-10-03") * 1_000_000
    old = supply.build_rows([{"date": str(_day_s("2026-10-01")), "totalCirculatingUSD": {"peggedUSD": 10}}], observed_at_us=observed)[0]
    changed = dict(old, total_circulating_usd_e8=11 * supply.E8, first_seen_us=observed + 1)
    later = dict(old, day="2026-10-02", at_us=_day_s("2026-10-02") * 1_000_000)
    doc, new_count, revised_count = supply.merge_document({"schema": supply.SCHEMA, "rows": [old]}, [changed, later])
    assert doc["rows"] == [old, later]
    assert (new_count, revised_count) == (1, 1)


def test_canonical_json_is_reproducible_for_same_observation_instant(tmp_path):
    rows = supply.build_rows([{"date": str(_day_s("2026-10-01")), "totalCirculatingUSD": {"peggedUSD": 10.25}}],
                             observed_at_us=_day_s("2026-10-03") * 1_000_000)
    doc, _, _ = supply.merge_document(None, rows)
    _, sha_a = options.write_canonical_json(tmp_path / "a.json", doc)
    _, sha_b = options.write_canonical_json(tmp_path / "b.json", doc)
    assert sha_a == sha_b == hashlib.sha256((tmp_path / "a.json").read_bytes()).hexdigest()
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8")) == doc


def test_cli_runs_with_stubbed_fetch_and_writes_report(tmp_path, monkeypatch, capsys):
    now = _day_s("2026-10-03") * 1_000_000
    monkeypatch.setattr(slow_context_cli, "_now_us", lambda: now)
    monkeypatch.setattr(slow_context_cli.defillama, "fetch_stablecoin_charts", lambda: [
        {"date": str(_day_s("2026-10-01")), "totalCirculatingUSD": {"peggedUSD": 7}}
    ])
    assert slow_context_cli.run_stablecoin_supply(argparse.Namespace(lake_root=str(tmp_path))) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["new_rows"] == 1 and report["revised_rows"] == 0
    assert report["artifact"].replace("\\", "/").endswith("liquidity/stablecoin_supply.v1.json")
