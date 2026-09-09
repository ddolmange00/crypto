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
        def trade_journal_page(self, *, page=0, page_size=10, as_of=None):
            from datetime import datetime, timezone
            calls.append((page, page_size, as_of))
            if page > 0 and as_of is None:
                raise ValueError("page requires as_of")
            if as_of is not None and (as_of.tzinfo is None or as_of > datetime.now(timezone.utc)):
                raise ValueError("invalid as_of")
            if page_size < 1 or page_size > 100:
                raise ValueError("invalid size")
            return {"available": True, "closed_positions": [{"position_id": "p", "exit_reason": "protective_stop"}],
                    "page": page, "page_size": page_size, "has_next": True,
                    "as_of": as_of.isoformat() if as_of else "2026-09-09T00:00:00+00:00"}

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


def test_paged_journal_replays_exact_clock_and_decorates_rows(journal_server):
    from datetime import datetime, timezone
    base, calls = journal_server
    status, payload = get(base, "/api/trade/journal?page=1&page_size=10&as_of=2026-09-09T00%3A00%3A00Z")
    assert status == 200
    assert calls == [(1, 10, datetime(2026, 9, 9, tzinfo=timezone.utc))]
    assert payload["closed_positions"][0]["exit_reason_label"] == "보호 스톱 도달"
    assert payload["has_next"] is True


@pytest.mark.parametrize("query", ["page=-1", "page=1.5", "page=", "page=0&page=1",
    "page=1", "page=0&page_size=0", "page=0&page_size=101", "page=0&as_of=bad",
    "page=0&as_of=2026-09-09", "page=0&as_of=2999-01-01T00%3A00%3A00Z",
    "page=0&position_id=p", "page=0&unexpected=x"])
def test_invalid_page_contract_returns_400(journal_server, query):
    status, payload = get(journal_server[0], "/api/trade/journal?"+query)
    assert status == 400 and payload["available"] is False
