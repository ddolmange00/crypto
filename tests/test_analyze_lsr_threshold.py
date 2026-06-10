"""LSR 임계 enforce 판정기 (scripts/analyze_lsr_threshold.py).

핀: (1) would_fire_relative=False(절대극단이나 자기분포 baseline) cohort net-R join.
   (2) enforce_percentile_ready 게이트 (False cohort n≥min_n + mean net-R<0 = 거르는 게 +EV).
   (3) lsr_pct 버킷. (4) 발화 카운트(false≫true = 과발화 가시화). (5) 빈 journal 안전.
"""
import json

from scripts import analyze_lsr_threshold as az


def _write_journal(path, events):
    with path.open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps({"event_type": "lsr_extreme_observe", "payload": e}) + "\n")


def test_pct_bucket():
    assert az._pct_bucket(10) == "<50"
    assert az._pct_bucket(60) == "50-70"
    assert az._pct_bucket(80) == "70-90"
    assert az._pct_bucket(95) == ">=90"
    assert az._pct_bucket(None) == "?"
    assert az._pct_bucket("nan") == "?"


def test_stats_basic():
    s = az._stats([1.0, -1.0, 2.0])
    assert s["n"] == 3 and s["sum"] == 2.0 and s["win_rate"] == round(2 / 3, 3)
    assert az._stats([])["n"] == 0


def test_enforce_percentile_ready_when_baseline_negative(tmp_path, monkeypatch):
    # 40 baseline 발화(would_relative=False), mean net-R<0 → 거르는 게 +EV → percentile-enforce ready.
    events = [{"would_fire_relative": False, "decision_id": f"d{i}",
               "lsr_pct": 60.0, "side": "short"} for i in range(40)]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": -0.5 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_relative"]["false"]["n"] == 40
    assert res["net_r_by_relative"]["false"]["mean"] == -0.5
    assert res["enforce_percentile_ready"] is True
    assert "PERCENTILE-ENFORCE +EV" in res["verdict"]
    assert res["fire_counts"]["false"] == 40


def test_baseline_positive_means_dont_enforce(tmp_path, monkeypatch):
    # baseline 발화가 +EV 면 거르면 손실 → percentile-enforce 비권장.
    events = [{"would_fire_relative": False, "decision_id": f"d{i}",
               "lsr_pct": 60.0, "side": "short"} for i in range(40)]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": 0.4 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_percentile_ready"] is False
    assert "비권장" in res["verdict"]


def test_insufficient_sample(tmp_path, monkeypatch):
    events = [{"would_fire_relative": False, "decision_id": "d0", "lsr_pct": 60.0, "side": "short"}]
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"d0": -0.5})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_percentile_ready"] is False
    assert "INSUFFICIENT" in res["verdict"]


def test_fire_counts_track_overfiring(tmp_path, monkeypatch):
    # join 무관하게 발화 분포 카운트(false≫true → 절대임계 baseline 과발화 가시화).
    events = ([{"would_fire_relative": False, "decision_id": "", "lsr_pct": 55.0, "side": "short"}] * 30
              + [{"would_fire_relative": True, "decision_id": "", "lsr_pct": 95.0, "side": "short"}] * 3)
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["fire_counts"]["false"] == 30 and res["fire_counts"]["true"] == 3


def test_empty_journal_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total_events"] == 0 and res["enforce_percentile_ready"] is False
