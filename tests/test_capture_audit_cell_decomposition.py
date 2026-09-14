"""P2-D0-c 소비 측: 포획률 리포트의 귀속(전략·셀) 분해 + 소급 복원 계획 (scripts/analysis).

생산자만 만들고 끝내지 않는다 — 청산 리뷰에 박힌 귀속 축이 실제로 리포트에 분해되어 나오고,
없는 구 행은 **불변 진입 주문 사실**에서 같은 규칙으로 재구성되는지 핀으로 고정한다.

핀: ①봇이 기록한 축을 그대로 인용 ②구 행은 entry 주문 사실로 재구성 ③불완전·불일치 진입은 귀속 포기
(추정 금지) ④ADD 주문은 귀속을 바꾸지 못한다 ⑤복원 계획은 4축만 추가하고 판정 내용은 손대지 않는다.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from scripts.analysis import capture_audit as ca
from scripts.analysis import backfill_exit_review_cell_key as bf


def _learning_db(tmp_path, reviews):
    path = tmp_path / "learning.sqlite3"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE exit_reviews (position_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL);
        CREATE TABLE manage_decisions (position_id TEXT, record_json TEXT);
        """
    )
    for position_id, payload in reviews:
        con.execute(
            "INSERT INTO exit_reviews VALUES (?, ?)",
            (position_id, json.dumps(payload, sort_keys=True)),
        )
    con.commit()
    con.close()
    return path


def _runtime_db(tmp_path, orders):
    """orders = [(client_order_id, action, scenario_id, leg, symbol, side, strategy, regime, style)]"""
    path = tmp_path / "runtime.sqlite3"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE execution_order_facts (
            client_order_id TEXT, scenario_id TEXT, leg_id TEXT, symbol TEXT,
            position_side TEXT, strategy_id TEXT, regime TEXT, style TEXT);
        CREATE TABLE effect_outbox (client_order_id TEXT, action TEXT);
        """
    )
    for coid, action, scenario, leg, symbol, side, strategy, regime, style in orders:
        con.execute(
            "INSERT INTO execution_order_facts VALUES (?,?,?,?,?,?,?,?)",
            (coid, scenario, leg, symbol, side, strategy, regime, style),
        )
        con.execute("INSERT INTO effect_outbox VALUES (?,?)", (coid, action))
    con.commit()
    con.close()
    return path


def _review(position_id, **extra):
    payload = dict(
        position_id=position_id,
        symbol="BTCUSDT",
        side="long",
        realized_net_r=-0.5,
        peak_favorable_r=0.2,
        capture_ratio=None,
        terminal_situation="structural_invalidation",
        regret_kind="correct_invalidation",
        exit_channel="protect",
    )
    payload.update(extra)
    return position_id, payload


PID = "scn-1:leg1:BTCUSDT:long"
_ENTRY = (
    "coid-e1",
    "entry",
    "scn-1",
    "leg1",
    "BTCUSDT",
    "long",
    "A5_htf_day_pullback",
    "transition",
    "day",
)


# ------------------------------------------------------------------ 귀속 해석


def test_a_recorded_cell_is_quoted_verbatim(tmp_path):
    db = _learning_db(
        tmp_path,
        [
            _review(
                PID,
                cell_strategy_id="A6_breakdown_short_swing",
                cell_regime="trend",
                cell_side="short",
                cell_style="swing",
            )
        ],
    )
    # 진입 주문 사실이 다른 전략을 말해도 봇이 스스로 박은 축이 이긴다(기록 > 재구성).
    cells = ca.entry_cells(ca._connect(_runtime_db(tmp_path, [_ENTRY])))
    rows = ca._load(ca._connect(db), cells)
    assert rows[0]["strategy"] == "A6_breakdown_short_swing"
    assert rows[0]["cell_recorded"] is True
    assert rows[0]["cell"] == "A6_breakdown_short_swing|trend|short|swing"


def test_a_legacy_row_is_reconstructed_from_the_immutable_entry_facts(tmp_path):
    db = _learning_db(tmp_path, [_review(PID)])
    cells = ca.entry_cells(ca._connect(_runtime_db(tmp_path, [_ENTRY])))
    rows = ca._load(ca._connect(db), cells)
    assert rows[0]["strategy"] == "A5_htf_day_pullback"
    assert rows[0]["cell"] == "A5_htf_day_pullback|transition|long|day"
    assert rows[0]["cell_recorded"] is False  # 재구성분임을 리포트가 구분해 센다


def test_an_add_order_cannot_relabel_the_birth_cell(tmp_path):
    add = list(_ENTRY)
    add[0], add[1], add[6], add[7] = "coid-a1", "add", "RF3_crowd_fade_scalp", "range"
    cells = ca.entry_cells(ca._connect(_runtime_db(tmp_path, [_ENTRY, tuple(add)])))
    assert cells[PID] == ("A5_htf_day_pullback", "transition", "long", "day")


def test_conflicting_entry_fragments_are_not_attributed(tmp_path):
    other = list(_ENTRY)
    other[0], other[6] = "coid-e2", "A6_breakdown_short_swing"
    cells = ca.entry_cells(ca._connect(_runtime_db(tmp_path, [_ENTRY, tuple(other)])))
    assert PID not in cells


def test_an_incomplete_entry_fact_is_not_attributed(tmp_path):
    incomplete = list(_ENTRY)
    incomplete[7] = None  # regime 미기록
    cells = ca.entry_cells(ca._connect(_runtime_db(tmp_path, [tuple(incomplete)])))
    assert PID not in cells


def test_an_unattributed_row_stays_missing_rather_than_guessed(tmp_path):
    db = _learning_db(tmp_path, [_review(PID)])
    rows = ca._load(ca._connect(db), {})  # 진입 사실 없음
    assert rows[0]["strategy"] is None
    assert rows[0]["cell"] is None
    assert ca._bucket_name(rows[0]["strategy"]) == "(미기록)"


def test_the_report_runs_end_to_end_and_prints_the_strategy_table(tmp_path, capsys):
    db = _learning_db(
        tmp_path, [_review(f"scn-{i}:leg1:BTCUSDT:long") for i in range(3)]
    )
    orders = []
    for i in range(3):
        order = list(_ENTRY)
        order[0], order[2] = f"coid-{i}", f"scn-{i}"
        orders.append(tuple(order))
    assert (
        ca.main(["--db", str(db), "--runtime-db", str(_runtime_db(tmp_path, orders))])
        == 0
    )
    out = capsys.readouterr().out
    assert "귀속 가능 3/3건" in out
    assert "전략별" in out and "A5_htf_day_pullback" in out
    assert "청산 사유 × 전략" in out


# ------------------------------------------------------------------ 소급 복원 계획


def test_backfill_plan_adds_only_the_cell_axes(tmp_path):
    _, payload = _review(PID)
    cells = {PID: ("A5_htf_day_pullback", "transition", "long", "day")}
    updates, stats = bf.plan_backfill([(PID, json.dumps(payload))], cells)
    assert stats == {"total": 1, "already": 0, "resolved": 1, "unresolvable": 0}
    written = json.loads(updates[0][1])
    assert written["cell_strategy_id"] == "A5_htf_day_pullback"
    assert {k: v for k, v in written.items() if not k.startswith("cell_")} == payload


def test_backfill_skips_already_attributed_and_unresolvable_rows(tmp_path):
    _, legacy = _review("scn-legacy:leg1:BTCUSDT:long")
    _, done = _review(PID, cell_strategy_id="A6", cell_regime="trend",
                      cell_side="short", cell_style="swing")
    updates, stats = bf.plan_backfill(
        [(PID, json.dumps(done)), ("scn-legacy:leg1:BTCUSDT:long", json.dumps(legacy))],
        {},
    )
    assert updates == []
    assert stats == {"total": 2, "already": 1, "resolved": 0, "unresolvable": 1}


# ------------------------------------------------------------------ capture provenance


@pytest.mark.parametrize("recorded_peak", [None, 1.5])
def test_null_capture_is_not_recreated_from_either_peak_source(tmp_path, recorded_peak):
    db = _learning_db(tmp_path, [_review(
        PID, realized_net_r=0.375, peak_favorable_r=recorded_peak,
    )])
    with sqlite3.connect(db) as con:
        con.execute("INSERT INTO manage_decisions VALUES (?, ?)",
                    (PID, json.dumps({"max_favorable_r": 1.5})))
    before = db.read_bytes()
    con = ca._connect(db)
    try:
        row = ca._load(con, {PID: ("A5", "trend", "long", "day")})[0]
    finally:
        con.close()
    assert row["ratio"] is None
    assert row["capture_ratio"] is None
    assert row["peak"] == 1.5
    assert row["recorded"] is (recorded_peak is not None)
    assert row["cell"] == "A5|trend|long|day"
    assert db.read_bytes() == before


def test_unversioned_recorded_ratio_is_preserved_only_as_legacy(tmp_path):
    db = _learning_db(tmp_path, [_review(PID, capture_ratio=0.25)])
    con = ca._connect(db)
    try:
        row = ca._load(con)[0]
    finally:
        con.close()
    assert row["ratio"] is None
    assert row["legacy_ratio"] == 0.25
    assert row["capture_ratio"] == 0.25


def test_legacy_report_does_not_infer_cash_giveback(tmp_path, capsys):
    db = _learning_db(tmp_path, [
        _review("winner", realized_net_r=0.375, peak_favorable_r=1.5, capture_ratio=0.25),
        _review("loser", realized_net_r=-0.5, peak_favorable_r=1.5),
    ])
    assert ca.main(["--db", str(db), "--runtime-db", str(tmp_path / "absent"),
                    "--min-n", "1"]) == 0
    output = capsys.readouterr().out
    assert "승자 포획률: 중앙" not in output
    assert "반납량" not in output
    assert "테이블에 두고 나온" not in output
    assert "반납 +" not in output
    assert "legacy" in output
    assert "유효/승" in output


def _cash_review(position_id, **changes):
    # Actual producer dataclass: this fixture changes when the shared contract changes.
    from dataclasses import asdict
    from auto_trade.research.learn.attribution import CashCapture

    evidence = CashCapture(reason="liquidatable_cash_path_not_recorded",
                           terminal_net_pnl=7.5, coverage="terminal_only")
    fields = {"capture_" + key: value for key, value in asdict(evidence).items()}
    fields.update(changes)
    return _review(position_id, **fields)


def test_terminal_only_cash_preserves_reason_without_reconstructing_ratio(tmp_path):
    db = _learning_db(tmp_path, [_cash_review(PID)])
    con = ca._connect(db)
    try:
        row = ca._load(con)[0]
    finally:
        con.close()
    assert row["ratio"] is None
    assert row["legacy_ratio"] is None
    assert row["capture_classification"] == "unavailable"
    assert row["capture_metric_version"] == "cash_capture.v1"
    assert row["capture_reason"] == "liquidatable_cash_path_not_recorded"
    assert row["capture_terminal_net_pnl"] == 7.5


@pytest.mark.parametrize("changes, classification", [
    ({"capture_metric_version": "cash_capture.v999"}, "unsupported_version"),
    ({"capture_status": "available", "capture_ratio": 0.5}, "invalid_contract"),
    ({"capture_basis": "mixed_r"}, "invalid_contract"),
    ({"capture_coverage": "complete"}, "invalid_contract"),
    ({"capture_reason": None}, "invalid_contract"),
    ({"capture_ratio": float("inf")}, "invalid_contract"),
    ({"capture_terminal_net_pnl": True}, "invalid_contract"),
    ({"capture_terminal_net_pnl": float("nan")}, "invalid_contract"),
])
def test_unverified_cash_contract_cannot_enter_statistics(tmp_path, changes, classification):
    db = _learning_db(tmp_path, [_cash_review(PID, **changes)])
    con = ca._connect(db)
    try:
        row = ca._load(con)[0]
    finally:
        con.close()
    assert row["capture_classification"] == classification
    assert row["ratio"] is None
    assert row["legacy_ratio"] is None


def test_cash_coverage_includes_rows_without_r_and_keeps_legacy_separate(tmp_path, capsys):
    db = _learning_db(tmp_path, [
        _review("legacy", realized_net_r=0.375, capture_ratio=0.25),
        _cash_review("cash", realized_net_r=None),
    ])
    assert ca.main(["--db", str(db), "--runtime-db", str(tmp_path / "absent"),
                    "--min-n", "1"]) == 0
    output = capsys.readouterr().out
    assert "청산 2건" in output
    assert "R 유효 1/2건" in output
    assert "검증된 포획률 0/2건" in output
    assert "legacy 기록 비율 1건" in output
    assert "cash_capture.v1" in output
    assert "terminal_only" in output
    assert "liquidatable_cash_path_not_recorded" in output
    assert "legacy_unversioned" in output
