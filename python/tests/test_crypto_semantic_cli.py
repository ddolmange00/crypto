"""``python -m crypto_semantic classify`` wiring (PLAN I38-d): argparse -> manifest read -> classify_event ->
outbox append, and the idempotent skip of already-classified `input_hash`es. `classify_event` itself is
monkeypatched (no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from crypto_semantic import __main__ as cli
from crypto_semantic import classify as classify_mod
from crypto_semantic import outbox


def _fake_outcome(text: str, instrument_ids: list[str], *, source_id: str, event_id: str) -> classify_mod.ClassifyOutcome:
    input_hash = outbox.compute_input_hash(source_id, event_id, text)
    envelope = outbox.build_valid_envelope(
        classification={
            "evidence_quotes": [], "reasoning": "", "event_kind": "OTHER", "direction": "UNCLEAR",
            "magnitude": 0, "risk": "UNKNOWN", "horizon": "UNKNOWN", "affected": [],
            "confidence": 0.9, "policy_tone": "NOT_STATED",
        },
        model="fake", prompt_version="test", input_hash=input_hash, generated_at_us=1_000,
    )
    return classify_mod.ClassifyOutcome(instrument_ids, envelope, escalated=False, laya=None)


def test_classify_cli_processes_new_rows_and_skips_known(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = []

    def fake_classify_event(text, instrument_ids, *, source_id, event_id, **_kw):
        calls.append(event_id)
        return _fake_outcome(text, instrument_ids, source_id=source_id, event_id=event_id)

    monkeypatch.setattr(classify_mod, "classify_event", fake_classify_event)

    manifest = tmp_path / "raw_events.v1.json"
    manifest.write_text(json.dumps({"events": [
        {"event_id": "e1", "source_id": "s", "headline": "a", "summary": "", "instrument_ids": ["BTC"]},
        {"event_id": "e2", "source_id": "s", "headline": "b", "summary": "", "instrument_ids": []},
    ]}), encoding="utf-8")

    outbox_dir = tmp_path / "exchange_v3" / "semantic" / "outbox"
    rc = cli.main(["classify", "--input", str(manifest), "--out", str(outbox_dir)])
    assert rc == 0
    assert calls == ["e1", "e2"]
    assert len(outbox.read_rows(outbox_dir)) == 2
    # One line per row in the UTC month file of `available_at` (1_000 us = 1970-01), never a whole-file rewrite.
    assert len((outbox_dir / "1970-01.jsonl").read_text(encoding="utf-8").splitlines()) == 2

    # Re-run: both rows already classified, no new calls, outbox unchanged.
    calls.clear()
    rc2 = cli.main(["classify", "--input", str(manifest), "--out", str(outbox_dir)])
    assert rc2 == 0
    assert calls == []
    assert len(outbox.read_rows(outbox_dir)) == 2
