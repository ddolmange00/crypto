"""over_extension_gate enforce 판정기 (scripts/analyze_over_extension.py).

핀: (1) would_block cohort 의 net-R join 통계. (2) enforce_block_ready 게이트
   (n≥min_n + mean net-R<0 = 막는 게 +EV). (3) ext_score 버킷. (4) 빈 journal 안전.
"""
import json

from scripts import analyze_over_extension as az


def _write_journal(path, events):
    with path.open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps({"event_type": "over_extension_observe", "payload": e}) + "\n")


def test_ext_bucket():
    assert az._ext_bucket(0.05) == "0.0-0.2"
    assert az._ext_bucket(0.5) == "0.4-0.6"
    assert az._ext_bucket(0.95) == "0.8-1.0"
    assert az._ext_bucket("nan") == "?"


def test_stats_basic():
    s = az._stats([1.0, -1.0, 2.0])
    assert s["n"] == 3 and s["sum"] == 2.0 and s["win_rate"] == round(2 / 3, 3)
    assert az._stats([])["n"] == 0


def test_enforce_block_ready_when_block_negative(tmp_path, monkeypatch):
    # 40 would_block 진입, mean net-R<0 → 막는 게 +EV(손실 회피) → enforce-block ready.
    events = [{"would_action": "block", "decision_id": f"d{i}", "ext_score": 0.7} for i in range(40)]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": -0.5 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_action"]["block"]["n"] == 40
    assert res["net_r_by_action"]["block"]["mean"] == -0.5
    assert res["enforce_block_ready"] is True
    assert "ENFORCE-BLOCK +EV" in res["verdict"]


def test_block_positive_means_dont_enforce(tmp_path, monkeypatch):
    # would_block 진입이 +EV 면 막으면 손실 → enforce 비권장.
    events = [{"would_action": "block", "decision_id": f"d{i}", "ext_score": 0.7} for i in range(40)]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": 0.4 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_block_ready"] is False
    assert "비권장" in res["verdict"]


def test_insufficient_sample(tmp_path, monkeypatch):
    events = [{"would_action": "block", "decision_id": "d0", "ext_score": 0.7}]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"d0": -0.5})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_block_ready"] is False
    assert "INSUFFICIENT" in res["verdict"]


def test_empty_journal_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total_events"] == 0 and res["enforce_block_ready"] is False
