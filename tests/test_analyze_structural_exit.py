"""B4 structural-exit 분석기 (scripts/analyze_structural_exit.py).

핀: _classify(reached/invalidated/premature_cut/other, BREAKEVEN/peak-None/TRAILING 경계) ·
   _join_positions id-bridge(opener_id→decision_id, final_close_id→exit_reason) · analyze() 게이트 ·
   빈 입력 안전.
"""
import json
import types

from scripts.analysis import analyze_structural_exit as az


# ── _classify (순수) ─────────────────────────────────────────────────────────
def test_classify_reached_structure():
    assert az._classify(1.0, 1.5, "TIME_STOP", 0.4) == "reached_structure"


def test_classify_invalidated_hard_sl():
    assert az._classify(2.0, 0.3, "HARD_SL_HIT", -1.0) == "invalidated"


def test_classify_invalidated_by_net():
    # net <= -0.95 → 구조붕괴(TIME_STOP 라도 우선).
    assert az._classify(2.0, 0.5, "TIME_STOP", -1.0) == "invalidated"


def test_classify_premature_cut_time_stop():
    assert az._classify(2.0, 0.8, "TIME_STOP", 0.3) == "premature_cut"


def test_classify_premature_cut_trailing_not_invalidated():
    # TRAILING_SL_HIT 는 'SL' 포함하나 트레일(timeout 계열) → premature_cut (Codex S1).
    assert az._classify(2.0, 1.0, "TRAILING_SL_HIT", 0.5) == "premature_cut"


def test_classify_breakeven_not_invalidated():
    # BREAKEVEN_SL_HIT 는 'SL_HIT' 포함하나 BE 익절보호(붕괴 아님) → other (Codex S2).
    assert az._classify(2.0, 0.8, "BREAKEVEN_SL_HIT", 0.0) == "other"


def test_classify_peak_none_not_premature():
    # peak None(MFE 미계측)은 peak<room 증거 아님 → other(premature false-positive 차단, Codex S1).
    assert az._classify(2.0, None, "TIME_STOP", 0.1) == "other"


def test_classify_other_partial_tp():
    assert az._classify(2.0, 0.8, "TP1_HIT", 0.4) == "other"


# ── _join_positions id-bridge (Codex S1-1 lock) ─────────────────────────────
def test_join_positions_bridges_ids(monkeypatch):
    # decision_id 는 open row, exit_reason 은 close row → reconstructor opener_id/final_close_id 로 bridge.
    from engine.learn.review import position_reconstructor as pr
    fake = [types.SimpleNamespace(opener_id="O1", final_close_id="C1", r_multiple_net=0.3)]
    monkeypatch.setattr(pr, "build_learning_positions",
                        lambda trades, venue, apply_fill_guard: fake)
    trades = [
        {"id": "O1", "decision_id": "D1"},                       # open: id→decision_id (pair_id 없음)
        {"id": "C1", "exit_reason": "TIME_STOP", "pair_id": "p"},  # close: id→exit_reason (decision_id 없음)
    ]
    out = az._join_positions("paper", trades)
    assert out == [{"decision_id": "D1", "net_r": 0.3, "exit_reason": "TIME_STOP"}]


# ── analyze() 조인 + 게이트 ───────────────────────────────────────────────────
def _write_entry(path, rows):
    """rows = [(decision_id, room_fav_r)]."""
    with path.open("w", encoding="utf-8") as fh:
        for did, room in rows:
            fh.write(json.dumps({"decision_id": did, "side": "long",
                                 "context": {"eqr_room_fav_r": room, "eqr_room_sufficient": True}}) + "\n")


def _write_mfe(path, rows):
    """rows = [(decision_id, peak_r)]."""
    with path.open("w", encoding="utf-8") as fh:
        for did, pk in rows:
            fh.write(json.dumps({"decision_id": did, "current_r": pk, "time_stop_due": True}) + "\n")


def _stub_join(rows):
    """rows = [(decision_id, net_r, exit_reason)] → _join_positions 대체."""
    return lambda v, t: [{"decision_id": d, "net_r": nr, "exit_reason": er} for d, nr, er in rows]


def test_structural_gate_ready(tmp_path, monkeypatch):
    # premature_cut 40(net+0.1, room2.0 peak0.5=room남김1.5) vs reached 40(net+0.8, peak1.2≥room1.0).
    ep, mp, tl = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl", tmp_path / "tl.json"
    _write_entry(ep, [(f"p{i}", 2.0) for i in range(40)] + [(f"r{i}", 1.0) for i in range(40)])
    _write_mfe(mp, [(f"p{i}", 0.5) for i in range(40)] + [(f"r{i}", 1.2) for i in range(40)])
    tl.write_text("{}")
    join_rows = ([(f"p{i}", 0.1, "TIME_STOP") for i in range(40)]
                 + [(f"r{i}", 0.8, "TP2_HIT") for i in range(40)])
    monkeypatch.setattr(az, "_join_positions", _stub_join(join_rows))
    res = az.analyze(venue="paper", min_n=30, entry_path=ep, mfe_path=mp, trade_log=tl)
    cls = res["net_r_by_structural_class"]
    assert cls["premature_cut"]["n"] == 40 and cls["reached_structure"]["n"] == 40
    assert res["room_remaining_by_class"]["premature_cut"]["median"] == 1.5
    assert res["premature_cut_giveback"]["median"] == 0.4    # peak0.5 − net0.1
    assert res["structural_exit_gate_ready"] is True
    assert "구조청산 레버 확인" in res["verdict"]


def test_not_ready_when_premature_not_worse(tmp_path, monkeypatch):
    # premature_cut net-R 가 reached 보다 낮지 않음(조기절단 손해 미입증) → not ready.
    ep, mp, tl = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl", tmp_path / "tl.json"
    _write_entry(ep, [(f"p{i}", 2.0) for i in range(40)] + [(f"r{i}", 1.0) for i in range(40)])
    _write_mfe(mp, [(f"p{i}", 0.5) for i in range(40)] + [(f"r{i}", 1.2) for i in range(40)])
    tl.write_text("{}")
    join_rows = ([(f"p{i}", 0.5, "TIME_STOP") for i in range(40)]    # premature 가 reached(0.4)보다 나음
                 + [(f"r{i}", 0.4, "TP2_HIT") for i in range(40)])
    monkeypatch.setattr(az, "_join_positions", _stub_join(join_rows))
    res = az.analyze(venue="paper", min_n=30, entry_path=ep, mfe_path=mp, trade_log=tl)
    assert res["structural_exit_gate_ready"] is False


def test_empty_safe(tmp_path, monkeypatch):
    ep, mp, tl = tmp_path / "ed.jsonl", tmp_path / "mfe.jsonl", tmp_path / "tl.json"
    ep.write_text(""); mp.write_text(""); tl.write_text("{}")
    monkeypatch.setattr(az, "_join_positions", _stub_join([]))
    res = az.analyze(venue="paper", min_n=30, entry_path=ep, mfe_path=mp, trade_log=tl)
    assert res["joined"] == 0 and res["structural_exit_gate_ready"] is False
