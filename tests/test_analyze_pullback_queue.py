"""R3-② enforce 선결 — pullback_queue EV 분석기 (scripts/analyze_pullback_queue.py).

핀: (1) geometry 변환(reached 의 target-진입 R 산출) 정확. (2) EV delta = enforce_R−baseline_R
   (reached) / −baseline_R (invalidated·runaway·expired). (3) enforce_ready 게이트(n≥min_n +
   join coverage≥0.5 + EV≠0). (4) 빈 journal 안전.
"""
import json

from scripts.analysis import analyze_pullback_queue as az


def test_enforce_r_geometry_long():
    # long entry100 stop90 target95, baseline +2R → exit=120 → enforce_r=(120-95)/5=5.
    assert az._enforce_r_from_baseline("long", 100, 90, 95, 2.0) == 5.0
    # stopped out (-1R) → enforce also -1R (loss normalized to target risk).
    assert az._enforce_r_from_baseline("long", 100, 90, 95, -1.0) == -1.0


def test_enforce_r_geometry_short():
    # short entry100 stop110 target105, baseline +2R → exit=80 → enforce_r=(105-80)/5=5.
    assert az._enforce_r_from_baseline("short", 100, 110, 105, 2.0) == 5.0


def _write_journal(path, events):
    with path.open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps({"event_type": "pullback_queue_observe", "payload": e}) + "\n")


def test_analyze_ev_delta_with_forward_join(tmp_path, monkeypatch):
    # 3 signals: reached(win), invalidated(baseline loss avoided), runaway(baseline win missed).
    events = [
        {"engine": "E", "side": "long", "outcome": "reached", "decision_id": "d1",
         "fire_price": 100, "stop_loss": 90, "target_level": 95},
        {"engine": "E", "side": "long", "outcome": "invalidated", "decision_id": "d2",
         "fire_price": 100, "stop_loss": 90, "target_level": 95},
        {"engine": "E", "side": "long", "outcome": "runaway", "decision_id": "d3",
         "fire_price": 100, "stop_loss": 90, "target_level": 95},
    ]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    # baseline net-R: d1 won +2R, d2 stopped -1R, d3 won +3R.
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"d1": 2.0, "d2": -1.0, "d3": 3.0})
    res = az.analyze(jp, venue="paper", min_n=3)
    fj = res["forward_join"]
    # reached delta = enforce_r(5.0) - baseline(2.0) = +3.0
    # invalidated delta = 0 - (-1.0) = +1.0 (avoided loss)
    # runaway delta = 0 - 3.0 = -3.0 (missed win)
    # total = +1.0
    assert fj["joined"] == 3
    assert abs(fj["ev_delta_total_R"] - 1.0) < 1e-6
    assert res["enforce_ready"] is True
    assert "ENFORCE_READY" in res["verdict"]


def test_insufficient_sample_not_ready(tmp_path, monkeypatch):
    events = [{"engine": "E", "side": "long", "outcome": "reached", "decision_id": "d1",
               "fire_price": 100, "stop_loss": 90, "target_level": 95}]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"d1": 2.0})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_ready"] is False
    assert "INSUFFICIENT" in res["verdict"]


def test_empty_journal_safe(tmp_path, monkeypatch):
    jp = tmp_path / "empty.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 0 and res["enforce_ready"] is False
