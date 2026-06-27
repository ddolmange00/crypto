"""D2 역추세 숏 enforce 판정기 (scripts/analyze_counter_trend_short.py)."""
import json

from scripts.analysis import analyze_counter_trend_short as az


def _write(path, events):
    with path.open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps({"event_type": "counter_trend_short_observe", "payload": e}) + "\n")


def test_enforce_ready_when_negative(tmp_path, monkeypatch):
    events = ([{"decision_id": f"a{i}", "regime": "up_trend"} for i in range(20)]
              + [{"decision_id": f"b{i}", "regime": "up_chop"} for i in range(20)])
    jp = tmp_path / "j.jsonl"
    _write(jp, events)
    netr = {f"a{i}": -0.2 for i in range(20)}
    netr.update({f"b{i}": -0.5 for i in range(20)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["overall"]["n"] == 40 and res["enforce_ready"] is True
    assert "ENFORCE-BLOCK +EV" in res["verdict"]
    assert res["by_regime"]["up_chop"]["mean"] == -0.5
    assert res["by_regime"]["up_trend"]["mean"] == -0.2


def test_not_ready_when_positive(tmp_path, monkeypatch):
    events = [{"decision_id": f"a{i}", "regime": "up_trend"} for i in range(40)]
    jp = tmp_path / "j.jsonl"
    _write(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"a{i}": 0.3 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_ready"] is False and "비권장" in res["verdict"]


def test_insufficient(tmp_path, monkeypatch):
    events = [{"decision_id": "a0", "regime": "up_chop"}]
    jp = tmp_path / "j.jsonl"
    _write(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"a0": -0.5})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_ready"] is False and "INSUFFICIENT" in res["verdict"]


def test_empty_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total_events"] == 0 and res["enforce_ready"] is False
