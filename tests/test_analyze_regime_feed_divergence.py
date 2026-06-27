"""R4-① regime feed divergence 분석기 (scripts/analyze_regime_feed_divergence.py).

핀: agree-rate 산출 · disagree 방향(macro|grade 쌍) · net-R by agree/disagree · 통합 시사 게이트 ·
   빈 journal 안전.
"""
import json

from scripts.analysis import analyze_regime_feed_divergence as az


def _write(path, events):
    with path.open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps({"event_type": "regime_feed_observe", "payload": e}) + "\n")


def test_agree_rate_and_pairs(tmp_path, monkeypatch):
    events = (
        [{"decision_id": f"a{i}", "macro_regime": "neutral", "grade_regime": "neutral",
          "agree": True} for i in range(7)]
        + [{"decision_id": f"d{i}", "macro_regime": "off", "grade_regime": "neutral",
           "agree": False} for i in range(3)]
    )
    jp = tmp_path / "j.jsonl"
    _write(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 10 and res["n_agree"] == 7 and res["n_disagree"] == 3
    assert res["agree_rate"] == 0.7
    assert res["disagree_pairs"]["macro=off|grade=neutral"] == 3


def test_unify_signal_when_disagree_worse(tmp_path, monkeypatch):
    # 40 disagree(net-R 음수) vs 40 agree(net-R 양수) → 통합 시사.
    events = (
        [{"decision_id": f"a{i}", "macro_regime": "neutral", "grade_regime": "neutral",
          "agree": True} for i in range(40)]
        + [{"decision_id": f"d{i}", "macro_regime": "off", "grade_regime": "neutral",
           "agree": False} for i in range(40)]
    )
    jp = tmp_path / "j.jsonl"
    _write(jp, events)
    netr = {f"a{i}": 0.3 for i in range(40)}
    netr.update({f"d{i}": -0.4 for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_feed_agree"]["disagree"]["n"] == 40
    assert res["unify_signal"] is True
    assert "통합 시사" in res["verdict"]


def test_no_unify_when_disagree_not_worse(tmp_path, monkeypatch):
    events = (
        [{"decision_id": f"a{i}", "macro_regime": "neutral", "grade_regime": "neutral",
          "agree": True} for i in range(40)]
        + [{"decision_id": f"d{i}", "macro_regime": "off", "grade_regime": "neutral",
           "agree": False} for i in range(40)]
    )
    jp = tmp_path / "j.jsonl"
    _write(jp, events)
    netr = {f"a{i}": -0.1 for i in range(40)}
    netr.update({f"d{i}": 0.2 for i in range(40)})   # disagree 더 좋음
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["unify_signal"] is False
    assert "비권장" in res["verdict"]


def test_insufficient_sample(tmp_path, monkeypatch):
    events = [{"decision_id": "d0", "macro_regime": "off", "grade_regime": "neutral", "agree": False}]
    jp = tmp_path / "j.jsonl"
    _write(jp, events)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"d0": -0.5})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["unify_signal"] is False and "INSUFFICIENT" in res["verdict"]


def test_empty_journal_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 0 and res["agree_rate"] is None
