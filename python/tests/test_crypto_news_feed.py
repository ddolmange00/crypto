"""scripts/ops/crypto_news_feed.py raw↔outbox → news.json mapping (no network, no model)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from crypto_semantic import outbox

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "crypto_news_feed.py"
_spec = importlib.util.spec_from_file_location("crypto_news_feed", _SCRIPT)
feed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(feed)

NOW = 1_800_000_000.0
US = 1_000_000


def _raw(event_id: str, age_s: float, *, received_age_s: float = 0.0, symbols=("BTC",)) -> dict:
    return {
        "event_id": event_id, "source_id": "coindesk", "market": "CRYPTO",
        "headline": f"Headline {event_id}", "summary": f"Summary {event_id}", "url": f"https://x/{event_id}",
        "published_at_us": int((NOW - age_s) * US), "received_at_us": int((NOW - received_age_s) * US),
        "instrument_ids": list(symbols),
    }


def _hash(row: dict) -> str:
    return outbox.compute_input_hash(row["source_id"], row["event_id"], f"{row['headline']}. {row['summary']}".strip())


def test_hash_matches_classifier_contract():
    row = _raw("a", 10)
    assert feed.compute_input_hash(row) == _hash(row)


def test_mapping_valid_fallback_and_unclassified():
    valid, fallback, pending = _raw("v", 100), _raw("f", 200), _raw("p", 300, symbols=())
    cls = {"evidence_quotes": [], "reasoning": "", "event_kind": "ETF_FLOW", "direction": "NEGATIVE",
           "magnitude": 2, "risk": "HIGH", "horizon": "DAYS", "affected": ["ETH"], "confidence": 0.75,
           "policy_tone": "NOT_STATED"}
    rows = [
        {"schema": outbox.SCHEMA, "instrument_ids": ["BTC"], "envelope": outbox.build_valid_envelope(
            classification=cls, model="m", prompt_version="p", input_hash=_hash(valid), generated_at_us=1)},
        {"schema": outbox.SCHEMA, "instrument_ids": ["BTC"], "envelope": outbox.build_fallback_envelope(
            reason="TIMEOUT", model="m", prompt_version="p", input_hash=_hash(fallback), generated_at_us=1)},
    ]
    news = feed.build_news([pending, fallback, valid], rows, NOW)
    assert news["at"] == int(NOW)
    v, f, p = news["items"]  # newest first
    assert (v["id"], v["direction"], v["risk"], v["magnitude"], v["horizon"], v["confidence"]) == (
        "v", "short", "HIGH", 2, "DAYS", 0.75)
    assert v["symbols"] == ["ETH"] and v["status"] == "VALID" and v["title_ko"] is None
    assert v["at"] == int(NOW - 100) and v["url"] == "https://x/v" and v["title"] == "Headline v"
    assert f["direction"] is None and f["status"] == "FALLBACK" and f["symbols"] == ["BTC"]
    assert p["direction"] is None and p["status"] is None and p["symbols"] == []


def test_window_and_cap():
    raws = [_raw(f"e{i}", i * 60) for i in range(80)] + [_raw("old", 49 * 3600)]
    items = feed.build_news(raws, [], NOW)["items"]
    assert len(items) == feed.MAX_ITEMS
    assert [i["at"] for i in items] == sorted((i["at"] for i in items), reverse=True)
    assert "old" not in {i["id"] for i in items}


def test_prune_raw_keeps_30_days_by_received():
    doc = {"schema": feed.RAW_SCHEMA, "events": [_raw("new", 0, received_age_s=29 * 86400),
                                                 _raw("gone", 0, received_age_s=31 * 86400)]}
    pruned, dropped = feed.prune_raw(doc, NOW)
    assert dropped == 1 and [r["event_id"] for r in pruned["events"]] == ["new"]
