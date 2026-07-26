"""P2-D0-c 소비 측: 포획률 리포트의 귀속(전략·셀) 분해 + 소급 복원 계획 (scripts/analysis).

생산자만 만들고 끝내지 않는다 — 청산 리뷰에 박힌 귀속 축이 실제로 리포트에 분해되어 나오고,
없는 구 행은 **불변 진입 주문 사실**에서 같은 규칙으로 재구성되는지 핀으로 고정한다.

핀: ①봇이 기록한 축을 그대로 인용 ②구 행은 entry 주문 사실로 재구성 ③불완전·불일치 진입은 귀속 포기
(추정 금지) ④ADD 주문은 귀속을 바꾸지 못한다 ⑤복원 계획은 4축만 추가하고 판정 내용은 손대지 않는다.
"""

from __future__ import annotations

import json
import sqlite3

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
