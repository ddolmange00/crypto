"""Overhaul P2 — scenario cohort analyzer (scripts/analyze_scenario_cohort.py).

핀: terminal-state precedence(ABORT/MANAGE terminal · reached_enter=ENTER 봤고 terminal 없음 ·
   enqueue-only=open) · room/density 코호트 stratify · 고아 transition skip · 빈 journal=INSUFFICIENT.
"""
import importlib
import json
from pathlib import Path

a = importlib.import_module("scripts.analysis.analyze_scenario_cohort")


def _write(tmp_path, records):
    p = tmp_path / "scenario_transitions.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return p


def test_outcome_classification(tmp_path):
    recs = [
        # s1: enqueue → ENTER_1 → MANAGE  (managed, reached)
        {"event": "enqueue", "scenario_id": "s1", "decision_id": "d1", "symbol": "BTCUSDT",
         "side": "long", "engine": "TrendPullback", "density": 3, "room_sufficient": True, "room_fav_r": 2.1},
        {"event": "transition", "scenario_id": "s1", "from": "WATCH", "to": "ENTER_1", "reason": None},
        {"event": "transition", "scenario_id": "s1", "from": "ENTER_1", "to": "MANAGE", "reason": None},
        # s2: enqueue → ABORT invalidated
        {"event": "enqueue", "scenario_id": "s2", "decision_id": "d2", "symbol": "ETHUSDT",
         "side": "short", "engine": "Breakdown", "density": 2, "room_sufficient": False, "room_fav_r": 0.8},
        {"event": "transition", "scenario_id": "s2", "from": "WATCH", "to": "ABORT", "reason": "invalidated"},
        # s3: enqueue → ABORT runaway
        {"event": "enqueue", "scenario_id": "s3", "decision_id": "d3", "symbol": "SOLUSDT",
         "side": "long", "engine": "TrendPullback", "density": 1, "room_sufficient": True, "room_fav_r": 1.5},
        {"event": "transition", "scenario_id": "s3", "from": "APPROACH_CONFIRM", "to": "ABORT", "reason": "runaway"},
        # s4: enqueue only → open
        {"event": "enqueue", "scenario_id": "s4", "decision_id": "d4", "symbol": "XRPUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": False, "room_fav_r": 0.5},
        # orphan transition (no enqueue) → skip
        {"event": "transition", "scenario_id": "orphan", "from": "WATCH", "to": "ENTER_1", "reason": None},
    ]
    res = a.analyze(_write(tmp_path, recs), venue="paper", min_n=1)
    c = res["overall_counts"]
    assert c.get("managed") == 1
    assert c.get("aborted_invalidated") == 1
    assert c.get("aborted_runaway") == 1
    assert c.get("open") == 1
    assert res["n_scenarios"] == 4          # orphan skipped
    assert res["n_terminal"] == 3
    # reach_rate = reached(managed+reached_enter) / terminal = 1/3
    assert abs(res["overall_reach_rate"] - round(1 / 3, 3)) < 1e-9
    # cohort stratify
    assert res["by_room"]["suff"]["counts"].get("managed") == 1
    assert res["by_density"]["3+"]["counts"].get("managed") == 1


def test_reached_enter_without_terminal(tmp_path):
    # ENTER_1 도달했지만 terminal(MANAGE/ABORT) 없음 → reached_enter (open 아님)
    recs = [
        {"event": "enqueue", "scenario_id": "s1", "decision_id": "d1", "symbol": "BTCUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": True, "room_fav_r": 1.0},
        {"event": "transition", "scenario_id": "s1", "from": "WATCH", "to": "ENTER_1", "reason": None},
    ]
    res = a.analyze(_write(tmp_path, recs), venue="paper", min_n=1)
    assert res["overall_counts"].get("reached_enter") == 1
    assert res["overall_counts"].get("open", 0) == 0


def test_reached_then_abort_counts_as_reached(tmp_path):
    # deep-review S2: ENTER_1 도달(zone 터치) 후 ABORT invalidated = post-entry stop-out.
    # reached 패밀리(reached_then_invalidated)로 분류 — aborted 버킷으로 새 reach_rate deflate 차단.
    recs = [
        {"event": "enqueue", "scenario_id": "s1", "decision_id": "d1", "symbol": "BTCUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": True, "room_fav_r": 1.0},
        {"event": "transition", "scenario_id": "s1", "from": "WATCH", "to": "APPROACH_CONFIRM", "reason": None},
        {"event": "transition", "scenario_id": "s1", "from": "APPROACH_CONFIRM", "to": "ENTER_1", "reason": None},
        {"event": "transition", "scenario_id": "s1", "from": "ENTER_1", "to": "ABORT", "reason": "invalidated"},
        # s2: pre-entry abort (WATCH→ABORT) — 터치 못 함, aborted 유지
        {"event": "enqueue", "scenario_id": "s2", "decision_id": "d2", "symbol": "ETHUSDT",
         "side": "short", "engine": "X", "density": 2, "room_sufficient": False, "room_fav_r": 0.5},
        {"event": "transition", "scenario_id": "s2", "from": "WATCH", "to": "ABORT", "reason": "invalidated"},
    ]
    res = a.analyze(_write(tmp_path, recs), venue="paper", min_n=1)
    c = res["overall_counts"]
    assert c.get("reached_then_invalidated") == 1   # s1: ENTER 후 stop-out
    assert c.get("aborted_invalidated") == 1        # s2: pre-entry abort
    assert res["n_terminal"] == 2
    # reach_rate = reached(reached_then_invalidated) / terminal = 1/2 (deflation 차단됨)
    assert abs(res["overall_reach_rate"] - 0.5) < 1e-9


def test_real_enqueue_journal_roundtrip(tmp_path, monkeypatch):
    # deep-review S3: enqueue→journal 직렬화가 density/room_sufficient/room_fav_r 를 실제로 쓰는지
    # 합성 dict 가 아닌 *실 enqueue_scenario* 경로로 검증(필드명 계약 lock).
    import importlib
    sq = importlib.import_module("trade.strategy.scenario.queue")
    jpath = tmp_path / "scenario_transitions.jsonl"
    spath = tmp_path / "scenario_queue.json"
    monkeypatch.setattr(sq, "_JOURNAL_PATH", jpath)
    monkeypatch.setattr(sq, "_STATE_PATH", spath)
    scn = sq.ZoneScenario(
        symbol="BTCUSDT", side="long", engine="TrendPullback", enqueue_ts="",
        target_lo=98.0, target_hi=100.0, atr=2.0, enter1=100.0, structural_sl=92.5, tp=109.0,
        enter2=95.0, density=3, room_sufficient=True, room_fav_r=2.1, decision_id="d1",
        trade_style="day",  # B1: 빈 style → enqueue None (fail-closed)
    )
    out = sq.enqueue_scenario(scn)
    assert out is not None
    line = json.loads(jpath.read_text(encoding="utf-8").splitlines()[0])
    assert line["event"] == "enqueue"
    assert line["density"] == 3
    assert line["room_sufficient"] is True
    assert line["room_fav_r"] == 2.1


def test_corrupt_reason_own_bucket(tmp_path):
    # deep-review S2/S3: ABORT reason='corrupt'(워처 data-integrity artifact)는 aborted_corrupt
    # 자체 버킷 — aborted_expired(TTL=neither, 의미있는 매매 outcome)로 오분류 금지.
    recs = [
        {"event": "enqueue", "scenario_id": "s1", "decision_id": "d1", "symbol": "BTCUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": True, "room_fav_r": 1.0},
        {"event": "transition", "scenario_id": "s1", "from": "WATCH", "to": "ABORT", "reason": "corrupt"},
    ]
    res = a.analyze(_write(tmp_path, recs), venue="paper", min_n=1)
    assert res["overall_counts"].get("aborted_corrupt") == 1
    assert res["overall_counts"].get("aborted_expired", 0) == 0


def test_by_approach_stratify(tmp_path):
    # P4-observe: APPROACH 전이의 approach_thesis_aligned → aligned/misaligned/unknown 코호트.
    recs = [
        # s1: aligned approach → managed
        {"event": "enqueue", "scenario_id": "s1", "decision_id": "d1", "symbol": "BTCUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": True, "room_fav_r": 1.0},
        {"event": "transition", "scenario_id": "s1", "from": "WATCH", "to": "APPROACH_CONFIRM",
         "reason": None, "approach_character": "orderly", "approach_thesis_aligned": True},
        {"event": "transition", "scenario_id": "s1", "from": "APPROACH_CONFIRM", "to": "ENTER_1", "reason": None},
        {"event": "transition", "scenario_id": "s1", "from": "ENTER_1", "to": "MANAGE", "reason": None},
        # s2: misaligned approach → aborted
        {"event": "enqueue", "scenario_id": "s2", "decision_id": "d2", "symbol": "ETHUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": False, "room_fav_r": 0.5},
        {"event": "transition", "scenario_id": "s2", "from": "WATCH", "to": "APPROACH_CONFIRM",
         "reason": None, "approach_character": "panic", "approach_thesis_aligned": False},
        {"event": "transition", "scenario_id": "s2", "from": "APPROACH_CONFIRM", "to": "ABORT", "reason": "invalidated"},
        # s3: no approach data → unknown
        {"event": "enqueue", "scenario_id": "s3", "decision_id": "d3", "symbol": "SOLUSDT",
         "side": "long", "engine": "X", "density": 1, "room_sufficient": True, "room_fav_r": 1.5},
        {"event": "transition", "scenario_id": "s3", "from": "WATCH", "to": "ABORT", "reason": "expired"},
    ]
    res = a.analyze(_write(tmp_path, recs), venue="paper", min_n=1)
    ba = res["by_approach"]
    assert ba["aligned"]["counts"].get("managed") == 1
    assert ba["misaligned"]["counts"].get("aborted_invalidated") == 1
    assert ba["unknown"]["counts"].get("aborted_expired") == 1
    # aligned reach_rate=1.0(managed), misaligned=0.0(aborted)
    assert ba["aligned"]["reach_rate"] == 1.0
    assert ba["misaligned"]["reach_rate"] == 0.0


def test_runaway_breakdown_born_vs_drift(tmp_path):
    # 진단: runaway 가 enqueue 후 <2분(born=도달불가) vs >=2분(drift=달아남) 분류.
    recs = [
        {"event": "enqueue", "scenario_id": "b1", "decision_id": "d1", "symbol": "BTCUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": True, "room_fav_r": 1.0},
        {"event": "transition", "scenario_id": "b1", "from": "WATCH", "to": "ABORT",
         "reason": "runaway", "elapsed_min": 0.3},   # born
        {"event": "enqueue", "scenario_id": "d2", "decision_id": "d2", "symbol": "ETHUSDT",
         "side": "long", "engine": "X", "density": 2, "room_sufficient": True, "room_fav_r": 1.0},
        {"event": "transition", "scenario_id": "d2", "from": "WATCH", "to": "ABORT",
         "reason": "runaway", "elapsed_min": 15.0},   # drift
    ]
    res = a.analyze(_write(tmp_path, recs), venue="paper", min_n=1)
    rb = res["runaway_breakdown"]
    assert rb["born"] == 1 and rb["drift"] == 1
    assert rb["born_pct"] == 0.5


def test_empty_journal_insufficient(tmp_path):
    p = tmp_path / "empty.jsonl"
    p.write_text("", encoding="utf-8")
    res = a.analyze(p, venue="paper", min_n=30)
    assert res["n_scenarios"] == 0
    assert res["enforce_ready"] is False
    assert "INSUFFICIENT" in res["verdict"]
