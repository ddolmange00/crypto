"""Alternative.me daily Fear & Greed normalization and append-only artifact behavior."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json

import pytest

from crypto_etl import fear_greed as fng, options, slow_context_cli


def _day_s(day: str) -> int:
    return int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())


def test_build_rows_sets_availability_and_discards_future_timestamp():
    observed = _day_s("2026-10-03") * 1_000_000 + 5 * 60 * 1_000_000
    rows = fng.build_rows([
        {"timestamp": str(_day_s("2026-10-01")), "value": "67", "value_classification": "Greed"},
        {"timestamp": str(_day_s("2026-10-03")), "value": "70", "value_classification": "Greed"},
        {"timestamp": str(_day_s("2026-10-04")), "value": "72", "value_classification": "Greed"},
    ], observed_at_us=observed)
    assert [row["day"] for row in rows] == ["2026-10-01", "2026-10-03"]
    assert rows[0] == {
        "day": "2026-10-01", "at_us": _day_s("2026-10-01") * 1_000_000,
        "value": 67, "classification": "Greed",
        "available_at_us": (_day_s("2026-10-01") + fng.PUBLISH_LAG_S) * 1_000_000,
        "first_seen_us": observed,
    }
    assert rows[1]["available_at_us"] == (_day_s("2026-10-03") + fng.PUBLISH_LAG_S) * 1_000_000


def test_merge_is_append_only_and_counts_changed_revisions():
    observed = _day_s("2026-10-03") * 1_000_000
    old = fng.build_rows([{"timestamp": str(_day_s("2026-10-01")), "value": "67", "value_classification": "Greed"}],
                         observed_at_us=observed)[0]
    revised = dict(old, value=68, classification="Greed", first_seen_us=observed + 1)
    later = dict(old, day="2026-10-02", at_us=_day_s("2026-10-02") * 1_000_000)
    doc, new_count, revised_count = fng.merge_document({"schema": fng.SCHEMA, "rows": [old]}, [revised, later])
    assert doc["rows"] == [old, later]
    assert doc["attribution"] == fng.ATTRIBUTION
    assert (new_count, revised_count) == (1, 1)


@pytest.mark.parametrize("value,classification", [("101", "Greed"), ("50", ""), ("bad", "Fear")])
def test_invalid_values_and_classification_are_rejected(value, classification):
    with pytest.raises(ValueError):
        fng.build_rows([{"timestamp": str(_day_s("2026-10-01")), "value": value,
                         "value_classification": classification}], observed_at_us=_day_s("2026-10-03") * 1_000_000)


def test_canonical_json_is_reproducible_for_same_observation_instant(tmp_path):
    rows = fng.build_rows([{"timestamp": str(_day_s("2026-10-01")), "value": "42", "value_classification": "Fear"}],
                          observed_at_us=_day_s("2026-10-03") * 1_000_000)
    doc, _, _ = fng.merge_document(None, rows)
    _, sha_a = options.write_canonical_json(tmp_path / "a.json", doc)
    _, sha_b = options.write_canonical_json(tmp_path / "b.json", doc)
    assert sha_a == sha_b == hashlib.sha256((tmp_path / "a.json").read_bytes()).hexdigest()
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8")) == doc


def test_cli_runs_with_stubbed_fetch_and_writes_report(tmp_path, monkeypatch, capsys):
    now = _day_s("2026-10-03") * 1_000_000
    monkeypatch.setattr(slow_context_cli, "_now_us", lambda: now)
    monkeypatch.setattr(slow_context_cli.alternative_me, "fetch_fear_greed", lambda: [
        {"timestamp": str(_day_s("2026-10-01")), "value": "42", "value_classification": "Fear"}
    ])
    assert slow_context_cli.run_fear_greed(argparse.Namespace(lake_root=str(tmp_path))) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["new_rows"] == 1 and report["revised_rows"] == 0
    assert report["artifact"].replace("\\", "/").endswith("sentiment/fear_greed.v1.json")
