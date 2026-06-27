"""B5 approach-character 분석기 (scripts/analyze_approach_character.py).

핀: B5 계측 필터 · §16 곱셈 gate(aligned×room+) · direction 단독신호(필요조건) vs multiplicative
   (충분쪽) 구분 · 빈 입력 안전.
"""
import json

from scripts.analysis import analyze_approach_character as az


def _write(path, rows):
    """rows = [(decision_id, thesis_aligned, room_sufficient, character)]."""
    with path.open("w", encoding="utf-8") as fh:
        for did, aligned, room_suff, char in rows:
            predicts = {"orderly": "hold", "panic": "break"}.get(char, "ambiguous")
            rec = {"decision_id": did, "side": "long",
                   "context": {"appr_character": char, "appr_predicts": predicts,
                               "appr_thesis_aligned": aligned, "appr_approaching": "support",
                               "eqr_room_sufficient": room_suff}}
            fh.write(json.dumps(rec) + "\n")


def test_filters_to_b5_instrumented(tmp_path, monkeypatch):
    jp = tmp_path / "ed.jsonl"
    with jp.open("w") as fh:
        fh.write(json.dumps({"decision_id": "d0", "context": {"appr_character": "orderly",
                 "appr_thesis_aligned": True, "appr_predicts": "hold"}}) + "\n")
        fh.write(json.dumps({"decision_id": "d1", "context": {}}) + "\n")   # B5 미계측 → 제외
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 1


def test_multiplicative_gate_ready(tmp_path, monkeypatch):
    # aligned×room+ (net-R>0) > misaligned×room+ (net-R<0) & > aligned×room- (net-R<0) → §16 enforce 후보.
    rows = ([(f"ap{i}", True, True, "orderly") for i in range(40)]      # aligned × room+
            + [(f"mp{i}", False, True, "panic") for i in range(40)]     # misaligned × room+
            + [(f"am{i}", True, False, "orderly") for i in range(40)])  # aligned × room-
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"ap{i}": 0.3 for i in range(40)}
    netr.update({f"mp{i}": -0.2 for i in range(40)})
    netr.update({f"am{i}": -0.1 for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["multiplicative_gate_ready"] is True
    assert res["direction_gate_ready"] is True          # 단독신호도 당연히 참
    assert "§16 곱셈 ENFORCE 후보" in res["verdict"]


def test_direction_signal_but_not_multiplicative(tmp_path, monkeypatch):
    # aligned 전체>0>misaligned 이나 aligned×room+ cell 부재(전부 room-) → 단독신호 O, 곱셈 X.
    rows = ([(f"am{i}", True, False, "orderly") for i in range(40)]     # aligned × room- (room 부족)
            + [(f"mp{i}", False, True, "panic") for i in range(40)])    # misaligned × room+
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"am{i}": 0.2 for i in range(40)}
    netr.update({f"mp{i}": -0.1 for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["direction_gate_ready"] is True
    assert res["multiplicative_gate_ready"] is False     # aligned×room+ n=0 → enforce 후보 아님
    assert "단독신호" in res["verdict"]


def test_multiplicative_not_ready_when_comparator_absent(tmp_path, monkeypatch):
    # aligned×room+ 강하지만 대조 cell(misaligned×room+, aligned×room-) 부재 → 곱셈 과대주장 차단(Codex S2).
    rows = [(f"ap{i}", True, True, "orderly") for i in range(40)]   # aligned×room+ 만 존재
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"ap{i}": 0.3 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["multiplicative_gate_ready"] is False     # 대조 부재 = vacuous pass 금지


def test_weak_signal_neither(tmp_path, monkeypatch):
    # aligned ≈ misaligned → 둘 다 False.
    rows = ([(f"ap{i}", True, True, "orderly") for i in range(40)]
            + [(f"mp{i}", False, True, "panic") for i in range(40)])
    jp = tmp_path / "ed.jsonl"
    _write(jp, rows)
    netr = {f"ap{i}": -0.10 for i in range(40)}
    netr.update({f"mp{i}": -0.09 for i in range(40)})   # aligned 가 오히려 약간 나쁨
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["direction_gate_ready"] is False
    assert res["multiplicative_gate_ready"] is False


def test_empty_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total"] == 0
    assert res["direction_gate_ready"] is False and res["multiplicative_gate_ready"] is False
