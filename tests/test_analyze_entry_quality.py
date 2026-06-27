"""B3 entry-quality 분석기 (scripts/analyze_entry_quality.py)."""
import json

from scripts.analysis import analyze_entry_quality as az


def _write(path, rows):
    with path.open("w", encoding="utf-8") as fh:
        for did, room_fav, suff in rows:
            rec = {"decision_id": did, "side": "short",
                   "context": {"eqr_room_fav_r": room_fav, "eqr_room_sufficient": suff,
                               "eqr_fee_r": 0.04, "zone_support_density": 2}}
            fh.write(json.dumps(rec) + "\n")


def test_filters_to_b3_instrumented(tmp_path, monkeypatch):
    jp = tmp_path / "ed.jsonl"
    with jp.open("w") as fh:
        fh.write(json.dumps({"decision_id": "d0", "context": {"eqr_room_fav_r": 2.0,
                 "eqr_room_sufficient": True}}) + "\n")
        fh.write(json.dumps({"decision_id": "d1", "context": {}}) + "\n")   # B3 미계측 → 제외
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 1


def test_room_gate_ready_when_insufficient_negative(tmp_path, monkeypatch):
    # 40 room부족(net-R<0) + 40 room충분(net-R>0) → room 게이트 +EV.
    rows = ([(f"i{i}", 0.3, False) for i in range(40)]
            + [(f"s{i}", 3.0, True) for i in range(40)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"i{i}": -0.4 for i in range(40)}
    netr.update({f"s{i}": 0.2 for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_room_sufficient"]["insufficient"]["n"] == 40
    assert res["room_gate_ready"] is True and "ROOM-GATE +EV" in res["verdict"]


def test_room_flat_means_need_approach(tmp_path, monkeypatch):
    # 부족/충분 net-R 비슷 → room 단독 약함(M1 재확인) verdict.
    rows = ([(f"i{i}", 0.3, False) for i in range(40)]
            + [(f"s{i}", 3.0, True) for i in range(40)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"i{i}": -0.1 for i in range(40)}
    netr.update({f"s{i}": -0.12 for i in range(40)})   # 충분이 오히려 약간 나쁨
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["room_gate_ready"] is False and "approach character" in res["verdict"]


def test_not_ready_when_no_sufficient_cohort(tmp_path, monkeypatch):
    # insufficient 만 40건(net-R<0), sufficient 0건 → 비교 불가 → not ready (Codex S2).
    rows = [(f"i{i}", 0.3, False) for i in range(40)]
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"i{i}": -0.4 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_room_sufficient"]["sufficient"]["n"] == 0
    assert res["room_gate_ready"] is False   # suff 없으면 ROOM-GATE 과대판정 안 함


def test_empty_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 0 and res["room_gate_ready"] is False
