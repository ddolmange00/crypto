"""§16-3 exit_depth 분석기 (scripts/analyze_exit_depth.py).

핀: tp_vs_structure 계측 필터 · MR×beyond < MR×at 게이트 · MR/추세 분류(is_tp_extend_denied) · 빈 안전.
"""
import json

from scripts.analysis import analyze_exit_depth as az


def _write(path, rows):
    """rows = [(decision_id, engine, tp_vs_structure)]."""
    with path.open("w", encoding="utf-8") as fh:
        for did, eng, fit in rows:
            fh.write(json.dumps({"decision_id": did, "chosen_engine": eng,
                                 "context": {"tp_vs_structure": fit, "tp_room_ratio": 1.0}}) + "\n")


def test_filters_to_instrumented(tmp_path, monkeypatch):
    jp = tmp_path / "ed.jsonl"
    with jp.open("w") as fh:
        fh.write(json.dumps({"decision_id": "d0", "chosen_engine": "FundingContrarian",
                 "context": {"tp_vs_structure": "beyond_structure"}}) + "\n")
        fh.write(json.dumps({"decision_id": "d1", "context": {}}) + "\n")   # 미계측 → 제외
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 1


def test_mr_engine_classification():
    # FundingContrarian/LongShortRatioExtreme 등 = MR(deny). Breakdown = trend.
    assert az._is_mr("FundingContrarian") is True
    assert az._is_mr("LongShortRatioExtreme") is True
    assert az._is_mr("Breakdown") is False


def test_exit_depth_gate_ready(tmp_path, monkeypatch):
    # MR×beyond(net<0) < MR×at(net>0) → 처방 +EV.
    rows = ([(f"b{i}", "FundingContrarian", "beyond_structure") for i in range(40)]
            + [(f"a{i}", "FundingContrarian", "at_structure") for i in range(40)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"b{i}": -0.3 for i in range(40)}
    netr.update({f"a{i}": 0.4 for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_mr_x_fit"]["mr×beyond_structure"]["n"] == 40
    assert res["exit_depth_gate_ready"] is True
    assert "MR TP@구조 처방 +EV" in res["verdict"]


def test_not_ready_when_beyond_not_worse(tmp_path, monkeypatch):
    rows = ([(f"b{i}", "FundingContrarian", "beyond_structure") for i in range(40)]
            + [(f"a{i}", "FundingContrarian", "at_structure") for i in range(40)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"b{i}": 0.3 for i in range(40)}      # beyond 가 오히려 나음
    netr.update({f"a{i}": 0.1 for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["exit_depth_gate_ready"] is False


def test_empty_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 0 and res["exit_depth_gate_ready"] is False
