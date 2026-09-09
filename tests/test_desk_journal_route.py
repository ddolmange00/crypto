"""Selected-position GET contract; no runtime stores or control actions."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from scripts.ops import crypto_desk as desk
from scripts.ops import desk_data


@pytest.fixture
def journal_server(monkeypatch):
    calls = []

    class Reader:
        def position_journal(self, position_id):
            calls.append(position_id)
            if position_id == "broken":
                raise ValueError("private path must not escape")
            return {"available": True, "position": {"position_id": position_id,
                    "exit_reason": "protective_stop"}, "events": [
                {"event_id": "fill-1", "kind": "exit", "reason": "protective_stop"},
                {"event_id": "decision-1", "kind": "manage", "action": "hold",
                 "situation": "healthy_pullback", "reason": "hold"},
            ]}

    monkeypatch.setattr(desk, "_reader", lambda: Reader())
    server = ThreadingHTTPServer(("127.0.0.1", 0), desk.DeskHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def get(base, suffix):
    try:
        response = urllib.request.urlopen(base + suffix, timeout=3)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, json.load(response)


def test_journal_quotes_exact_identity_and_does_not_relabel_a_hold_as_exit(journal_server):
    base, calls = journal_server
    status, payload = get(base, "/api/trade/journal?position_id=SOL%3Afirst")
    assert status == 200 and calls == ["SOL:first"]
    assert payload["position"]["position_id"] == "SOL:first"
    assert payload["position"]["exit_reason"] == "protective_stop"
    assert payload["position"]["exit_reason_label"] == "보호 스톱 도달"
    assert payload["events"][1]["action"] == "hold"
    assert payload["events"][1]["action_label"] == "보유 유지"
    assert payload["events"][1]["situation_label"] == "건강한 눌림"


@pytest.mark.parametrize("query", ["", "?position_id=", "?position_id=%00",
    "?position_id=a&position_id=b", "?position_id=" + "a" * 201])
def test_invalid_identity_never_calls_reader(journal_server, query):
    base, calls = journal_server
    status, payload = get(base, "/api/trade/journal" + query)
    assert status == 400 and payload["available"] is False
    assert calls == []


def test_journal_failure_is_explicit_and_does_not_expose_exception(journal_server):
    base, calls = journal_server
    status, payload = get(base, "/api/trade/journal?position_id=broken")
    assert status == 200 and calls == ["broken"]
    assert payload["available"] is False and payload["reason"]
    assert "private path" not in json.dumps(payload)


def test_journal_labels_preserve_unknowns_missing_and_original_payload():
    original = {"closed_positions": [{"position_id": "p", "exit_reason": None}],
                "events": [{"event_id": "e", "action": "new_action", "reason": "new_reason"}]}
    decorated = desk_data.trade_journal_labels(original)
    assert decorated["closed_positions"][0]["exit_reason_label"] is None
    assert decorated["events"][0]["action_label"] == "new_action"
    assert decorated["events"][0]["reason_label"] == "new_reason"
    assert "action_label" not in original["events"][0]
