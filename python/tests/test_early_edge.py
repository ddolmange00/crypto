"""crypto_research.early_edge (PLAN I26 C50-14): cell shares with Wilson intervals, OPEN left out of n, and the
pre-registered continuation condition over WITH ∧ PRIMARY (PASS / FAIL / INSUFFICIENT) on synthetic replay lines."""

from __future__ import annotations

import json

import pytest

from crypto_research import early_edge as ee

DAY_US = 86_400_000_000
FROM_US = 1_700_000_000_000_000


def _outcome(outcome: str, alignment: str = "WITH", rank: str = "PRIMARY", net: float = 1.0, symbol: str = "BTC") -> dict:
    return {
        "schema": ee.OUTCOME_SCHEMA,
        "symbol": symbol,
        "stf": "H1",
        "alignment": alignment,
        "rank": rank,
        "net_room_r_e8": round(net * 1e8),
        "outcome": outcome,
        "created_at_us": FROM_US,
    }


def _summary(days: float = 365.2425) -> dict:
    window = {"symbol": "BTC", "from_us": FROM_US, "to_us": FROM_US + round(days * DAY_US)}
    return {"schema": ee.SUMMARY_SCHEMA, "manifest_hash": "m", "config_hash": "c", "windows": [window]}


def test_cell_counts_open_apart_and_reports_wilson_and_cards_per_month():
    lines = [_outcome("T1")] * 6 + [_outcome("E")] * 3 + [_outcome("TIMEOUT"), _outcome("OPEN"), _outcome("NOT_TRIGGERED")]
    outcomes, summary = ee.load_replay([*lines, _summary()])
    (cell,) = ee.build_cells(outcomes, summary)
    assert (cell.cards, cell.triggered, cell.n, cell.t1, cell.e, cell.timeout, cell.open) == (12, 11, 10, 6, 3, 1, 1)
    assert cell.p_hat == pytest.approx(0.6) and cell.e_rate == pytest.approx(0.3)
    # Wilson 95 % of 6/10 (textbook value 0.3127 … 0.8318).
    assert (round(cell.wilson_low, 4), round(cell.wilson_high, 4)) == (0.3127, 0.8318)
    assert cell.cards_per_month == pytest.approx(1.0)


def test_continuation_pass_fail_and_insufficient_over_with_primary():
    # W̃ = 1.0 → threshold 1/(1+1) − 0.05 = 0.45.
    passing = [_outcome("T1")] * 14 + [_outcome("E")] * 16
    assert ee.evaluate_continuation(ee.load_replay([*passing, _summary()])[0]).verdict == "PASS"  # p̂ = 0.467
    failing = [_outcome("T1")] * 13 + [_outcome("E")] * 17
    verdict = ee.evaluate_continuation(ee.load_replay([*failing, _summary()])[0])
    assert (verdict.verdict, verdict.n, round(verdict.threshold, 2)) == ("FAIL", 30, 0.45)  # p̂ = 0.433
    # NEUTRAL / SECONDARY and OPEN cards do not enter the pool: 29 decided WITH ∧ PRIMARY.
    short = [_outcome("T1")] * 29 + [_outcome("OPEN"), _outcome("T1", alignment="NEUTRAL"), _outcome("T1", rank="SECONDARY")]
    assert ee.evaluate_continuation(ee.load_replay([*short, _summary()])[0]).verdict == "INSUFFICIENT"


def test_a_file_without_summary_is_refused(tmp_path):
    path = tmp_path / "replay.jsonl"
    path.write_text(json.dumps(_outcome("T1")) + "\n", encoding="utf-8")
    assert ee.main([str(path)]) == 2
