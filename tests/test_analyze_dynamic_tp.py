"""동적 TP 보정 분석기 (scripts/analyze_dynamic_tp.py).

핀: rvol 버킷 · peak_r 분위수 · SL-out 제외 · dry/surge 깊이차 게이트 · 빈 안전.
"""
import json

from scripts.analysis import analyze_dynamic_tp as az


def test_rvol_bucket():
    assert az._rvol_bucket(0.7) == "dry(<1.0)"
    assert az._rvol_bucket(1.5) == "normal(1-2)"
    assert az._rvol_bucket(2.5) == "surge(>=2.0)"
    assert az._rvol_bucket(None) is None


def test_pctl():
    assert az._pctl([1, 2, 3, 4, 5], 0.5) == 3
    assert az._pctl([], 0.5) is None


def _write_entry(path, rows):
    """rows = [(decision_id, rvol)]."""
    with path.open("w", encoding="utf-8") as fh:
        for did, rvol in rows:
            fh.write(json.dumps({"decision_id": did,
                                 "context": {"rvol_15m": rvol, "eqr_room_fav_r": 2.0}}) + "\n")


def _write_mfe(path, rows):
    """rows = [(decision_id, peak_r)]."""
    with path.open("w", encoding="utf-8") as fh:
        for did, pk in rows:
            fh.write(json.dumps({"decision_id": did, "current_r": pk}) + "\n")


def test_gate_ready_when_depth_differs(tmp_path, monkeypatch):
    # dry 버킷 도달깊이 ~0.5R, surge ~2.5R → 차 2R ≥0.5 → 동적 TP 정당.
    ep, mp = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl"
    _write_entry(ep, [(f"d{i}", 0.7) for i in range(30)] + [(f"s{i}", 2.5) for i in range(30)])
    _write_mfe(mp, [(f"d{i}", 0.5) for i in range(30)] + [(f"s{i}", 2.5) for i in range(30)])
    netr = {f"d{i}": 0.1 for i in range(30)}
    netr.update({f"s{i}": 0.3 for i in range(30)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(venue="paper", min_n=20, entry_path=ep, mfe_path=mp)
    assert res["achievable_depth_by_rvol_bucket"]["dry(<1.0)"]["peak_r_p50"] == 0.5
    assert res["achievable_depth_by_rvol_bucket"]["surge(>=2.0)"]["peak_r_p50"] == 2.5
    assert res["dynamic_tp_gate_ready"] is True
    assert "동적 TP 정당" in res["verdict"]
    assert "survivorship" in res["verdict"]   # SL-out 조건부 편향 경고 회귀 핀(Codex)


def test_not_ready_when_flat(tmp_path, monkeypatch):
    # 두 버킷 깊이 비슷(차<0.5R) → 고정 TP 충분.
    ep, mp = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl"
    _write_entry(ep, [(f"d{i}", 0.7) for i in range(30)] + [(f"s{i}", 2.5) for i in range(30)])
    _write_mfe(mp, [(f"d{i}", 1.0) for i in range(30)] + [(f"s{i}", 1.2) for i in range(30)])
    netr = {f"d{i}": 0.1 for i in range(30)}
    netr.update({f"s{i}": 0.1 for i in range(30)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(venue="paper", min_n=20, entry_path=ep, mfe_path=mp)
    assert res["dynamic_tp_gate_ready"] is False


def test_sl_out_excluded(tmp_path, monkeypatch):
    # net≤-0.95(SL-out)은 도달깊이 무의미 → 제외.
    ep, mp = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl"
    _write_entry(ep, [(f"d{i}", 0.7) for i in range(5)])
    _write_mfe(mp, [(f"d{i}", 0.5) for i in range(5)])
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": -1.0 for i in range(5)})
    res = az.analyze(venue="paper", min_n=20, entry_path=ep, mfe_path=mp)
    assert res["joined"] == 0


def test_empty_safe(tmp_path, monkeypatch):
    ep, mp = tmp_path / "e.jsonl", tmp_path / "m.jsonl"
    ep.write_text(""); mp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(venue="paper", min_n=20, entry_path=ep, mfe_path=mp)
    assert res["joined"] == 0 and res["dynamic_tp_gate_ready"] is False


def test_peak_none_skipped(tmp_path, monkeypatch):
    # mfe_path 미기록(peak None) decision 은 join 제외.
    ep, mp = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl"
    _write_entry(ep, [("d0", 0.7)])
    mp.write_text("")                      # peak 없음
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"d0": 0.1})
    res = az.analyze(venue="paper", min_n=20, entry_path=ep, mfe_path=mp)
    assert res["joined"] == 0


def test_sl_out_boundary(tmp_path, monkeypatch):
    # net=-0.95 제외(sl_out_excluded 카운트), net=-0.94 포함.
    ep, mp = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl"
    _write_entry(ep, [("a", 0.7), ("b", 0.7)])
    _write_mfe(mp, [("a", 0.5), ("b", 0.5)])
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {"a": -0.95, "b": -0.94})
    res = az.analyze(venue="paper", min_n=20, entry_path=ep, mfe_path=mp)
    assert res["joined"] == 1                                   # b 만 포함
    assert res["sl_out_excluded_by_bucket"].get("dry(<1.0)") == 1   # a 제외 카운트


def test_netr_importerror_safe(monkeypatch):
    # reconstructor ImportError → {} (빈 cohort, 안전).
    import builtins
    real_import = builtins.__import__

    def _fake_import(name, *a, **k):
        if name == "engine.learn.review.position_reconstructor":
            raise ImportError("boom")
        return real_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", _fake_import)
    assert az._netr_by_decision("paper") == {}
