"""레짐 verdict cohort 분석기 (scripts/analyze_regime_ev.py).

핀: raw context 에서 verdict 재유도(observe 키 비의존) · block/allow/neutral 분포 · gate(block<allow,
   둘 다 n≥min_n) · 비교군 표본바닥 vacuous true 차단 · block_reason 세분 · 빈 입력 안전.
"""
import json

from scripts.analysis import analyze_regime_ev as az


def _block_ctx():
    # up_chop 라벨 단독 → block(up_chop). 다른 필드 미상.
    return {"regime": "up_chop"}


def _allow_ctx():
    # trend_aligned ∩ OI_up ∩ high_rvol, funding flat, down_trend(비-block) → allow.
    return {"regime": "down_trend", "trend_1h": "bearish", "trend_4h": "bearish",
            "rvol_15m": 2.0, "funding_rate": 0.0, "oi_change_pct": 1.0}


def _neutral_ctx():
    # aligned 이나 OI flat → allow 미충족, block 없음 → neutral.
    return {"regime": "down_trend", "trend_1h": "bullish", "trend_4h": "bullish",
            "rvol_15m": 0.5, "funding_rate": 0.0, "oi_change_pct": 0.0}


def _write(path, rows):
    """rows = [(decision_id, ctx_dict)]."""
    with path.open("w", encoding="utf-8") as fh:
        for did, ctx in rows:
            fh.write(json.dumps({"decision_id": did, "side": "long", "context": ctx}) + "\n")


def test_verdict_derived_from_raw_fields(tmp_path, monkeypatch):
    jp = tmp_path / "ed.jsonl"
    _write(jp, [("b0", _block_ctx()), ("a0", _allow_ctx()), ("n0", _neutral_ctx())])
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"b0": -0.4, "a0": 0.1, "n0": -0.1})
    res = az.analyze(jp, venue="paper", min_n=8)
    assert res["net_r_by_verdict"]["block"]["n"] == 1
    assert res["net_r_by_verdict"]["allow"]["n"] == 1
    assert res["net_r_by_verdict"]["neutral"]["n"] == 1


def test_gate_ready_when_block_worse_than_allow(tmp_path, monkeypatch):
    rows = ([(f"b{i}", _block_ctx()) for i in range(10)]
            + [(f"a{i}", _allow_ctx()) for i in range(10)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"b{i}": -0.4 for i in range(10)}
    netr.update({f"a{i}": 0.1 for i in range(10)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=8)
    assert res["regime_gate_ready"] is True
    assert "손실절감" in res["verdict"]
    assert res["net_r_by_verdict"]["block"]["mean"] < res["net_r_by_verdict"]["allow"]["mean"]


def test_insufficient_when_allow_thin(tmp_path, monkeypatch):
    # allow n=3 < min_n=8 → INSUFFICIENT(allow 는 좁은 셀).
    rows = ([(f"b{i}", _block_ctx()) for i in range(10)]
            + [(f"a{i}", _allow_ctx()) for i in range(3)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"b{i}": -0.4 for i in range(10)}
    netr.update({f"a{i}": 0.1 for i in range(3)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=8)
    assert res["regime_gate_ready"] is False
    assert "INSUFFICIENT" in res["verdict"]


def test_weak_discrimination(tmp_path, monkeypatch):
    # block ≈ allow → gate False, '변별 약함'.
    rows = ([(f"b{i}", _block_ctx()) for i in range(10)]
            + [(f"a{i}", _allow_ctx()) for i in range(10)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"b{i}": -0.10 for i in range(10)}
    netr.update({f"a{i}": -0.11 for i in range(10)})   # block 이 오히려 약간 나음
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=8)
    assert res["regime_gate_ready"] is False
    assert "변별 약함" in res["verdict"]


def test_block_reason_breakdown(tmp_path, monkeypatch):
    # funding_neg 트리거 행 → by_block_reason['funding_neg'] 집계.
    ctx_fneg = {"regime": "down_trend", "funding_rate": -0.0003}
    rows = [(f"f{i}", ctx_fneg) for i in range(5)]
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"f{i}": -0.5 for i in range(5)})
    res = az.analyze(jp, venue="paper", min_n=8)
    assert res["net_r_by_block_reason"]["funding_neg"]["n"] == 5
    assert res["net_r_by_verdict"]["block"]["n"] == 5


def test_unjoined_rows_skipped(tmp_path, monkeypatch):
    # netr 에 없는 decision_id 는 join 제외(joined 카운트만).
    _write(tmp_path / "ed.jsonl", [("b0", _block_ctx()), ("orphan", _allow_ctx())])
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"b0": -0.4})
    res = az.analyze(tmp_path / "ed.jsonl", venue="paper", min_n=8)
    assert res["joined"] == 1
    assert res["n_total"] == 2


def test_empty_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=8)
    assert res["n_total"] == 0
    assert res["regime_gate_ready"] is False
    assert "데이터 없음" in res["verdict"]


def test_rows_without_regime_fields_excluded(tmp_path, monkeypatch):
    # context 가 regime 신호 전무 → classify_regime None → 제외.
    _write(tmp_path / "ed.jsonl", [("b0", _block_ctx()), ("empty", {})])
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"b0": -0.4})
    res = az.analyze(tmp_path / "ed.jsonl", venue="paper", min_n=8)
    assert res["n_total"] == 1     # empty 행 제외(raw 필드 전무 → None)
