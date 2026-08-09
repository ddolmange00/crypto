from __future__ import annotations

import json
from pathlib import Path

from auto_trade.replay import batch
from auto_trade.replay.driver import ReplayStoreExists


def test_existing_report_reuse_does_not_parse_platform_path_separators(
    tmp_path: Path, monkeypatch
) -> None:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "manifest.json").write_text(
        json.dumps(
            {
                "dataset_id": "dataset-1",
                "digest": "d" * 64,
                "symbol": "BTCUSDT",
                "start_date": "2026-01-01",
                "end_date": "2026-01-02",
            }
        ),
        encoding="utf-8",
    )
    runs = tmp_path / "runs"
    existing = runs / "replay-windows-path"
    existing.mkdir(parents=True)
    (existing / "report.json").write_text(
        json.dumps(
            {
                "run_id": existing.name,
                "dataset": {"digest": "d" * 64},
                "bundle": {"effect": "strategy_filter"},
                "fidelity": {},
                "funnel": {"scan_candidates": 1, "entry_fills": 0},
                "economics": {"closes": 0, "seed_equity": 10000.0},
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(batch, "_empty_bundle", lambda _strategy_id: object())
    monkeypatch.setattr(
        batch,
        "run_replay",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ReplayStoreExists(existing)),
    )
    monkeypatch.setattr(batch, "build_quant_report", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(batch, "_strategy_source_snapshot", lambda *_args, **_kwargs: None)

    output = batch.run_batch(
        dataset,
        strategy_ids=["strategy-a"],
        runs_root=runs,
        batches_root=tmp_path / "batches",
    )
    row = json.loads(output.read_text(encoding="utf-8"))["rows"][0]

    assert row["run_id"] == existing.name
    assert row["reused"] is True
    assert "error" not in row
