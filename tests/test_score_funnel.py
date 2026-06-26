"""score_funnel 토대(S4a) 회귀 — ENTRY_GATE_ARCHITECTURE_REDESIGN.md §갈아엎기 설계.

ScorePenaltyLedger(감점 누적) + funnel 텔레메트리(append-only JSONL, fail-soft) + 집계.
순수 누적/기록이라 데이터 불요 — 항등식 + 경계 위생(음수/비유한/손상라인/멀티스레드) 핀.
"""
from __future__ import annotations

import json

import pytest

from engine.decide.signal.score_funnel import (
    PenaltyContribution,
    ScorePenaltyLedger,
    aggregate_funnel,
    record_funnel,
)


# ── ScorePenaltyLedger ──────────────────────────────────────────────────────

def test_ledger_accumulates_positive_penalties():
    led = ScorePenaltyLedger()
    assert led.add("alt_gate.rvol", 5.0, "rvol 0.6<1.2") is True
    assert led.add("micro.obi", 3.5, "obi reverse") is True
    assert led.total() == pytest.approx(8.5)
    assert led.gates() == ["alt_gate.rvol", "micro.obi"]
    assert len(led) == 2
    assert bool(led) is True


def test_ledger_rejects_nonpositive_and_nonfinite():
    led = ScorePenaltyLedger()
    assert led.add("g", 0.0) is False        # 0 = no-op
    assert led.add("g", -2.0) is False       # 음수(가산점) 금지 — 안전
    assert led.add("g", float("nan")) is False
    assert led.add("g", float("inf")) is False
    assert led.add("g", "abc") is False      # 비수치
    assert led.total() == 0.0
    assert len(led) == 0
    assert bool(led) is False


def test_ledger_breakdown_preserves_contributions():
    led = ScorePenaltyLedger()
    led.add("regime", 4.0, "engine-fit miss")
    bd = led.breakdown()
    assert len(bd) == 1
    assert isinstance(bd[0], PenaltyContribution)
    assert bd[0].gate == "regime" and bd[0].points == 4.0 and bd[0].reason == "engine-fit miss"


# ── funnel 텔레메트리 ────────────────────────────────────────────────────────

def test_record_funnel_appends_jsonl(tmp_path):
    log = tmp_path / "funnel.jsonl"
    assert record_funnel("alt_gate.rvol", "block", symbol="BTCUSDT", side="long",
                         reason="rvol low", path="main", log_path=log, ts="2026-06-26T00:00:00+00:00") is True
    assert record_funnel("grade", "pass", score=70, cutoff=58, log_path=log,
                         ts="2026-06-26T00:00:01+00:00") is True
    lines = log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    r0 = json.loads(lines[0])
    assert r0["gate"] == "alt_gate.rvol" and r0["outcome"] == "block" and r0["symbol"] == "BTCUSDT"
    assert r0["path"] == "main" and r0["ts"] == "2026-06-26T00:00:00+00:00"
    r1 = json.loads(lines[1])
    assert r1["outcome"] == "pass" and r1["score"] == 70.0 and r1["cutoff"] == 58.0


def test_record_funnel_invalid_outcome_is_noop(tmp_path):
    log = tmp_path / "funnel.jsonl"
    assert record_funnel("g", "explode", log_path=log) is False
    assert not log.exists()  # 잘못된 outcome = 기록 안 함


def test_record_funnel_failsoft_on_bad_path():
    # 디렉토리로 못 만드는 경로여도 예외 없이 False (주문경로 보호)
    assert record_funnel("g", "block", log_path="/dev/null/cannot/exist.jsonl") is False


# ── 집계 ────────────────────────────────────────────────────────────────────

def test_aggregate_counts_block_pass_penalty(tmp_path):
    log = tmp_path / "funnel.jsonl"
    record_funnel("alt_gate.rvol", "block", log_path=log)
    record_funnel("alt_gate.rvol", "block", log_path=log)
    record_funnel("alt_gate.rvol", "pass", log_path=log)
    record_funnel("micro.obi", "penalty", penalty=3.0, log_path=log)
    record_funnel("micro.obi", "penalty", penalty=2.5, log_path=log)
    agg = aggregate_funnel(log_path=log)
    assert agg["alt_gate.rvol"]["block"] == 2.0
    assert agg["alt_gate.rvol"]["pass"] == 1.0
    assert agg["micro.obi"]["penalty"] == 2.0
    assert agg["micro.obi"]["penalty_sum"] == pytest.approx(5.5)


def test_aggregate_skips_corrupt_lines_and_missing_file(tmp_path):
    missing = tmp_path / "nope.jsonl"
    assert aggregate_funnel(log_path=missing) == {}
    log = tmp_path / "funnel.jsonl"
    log.write_text('{"gate":"g","outcome":"block"}\nNOT JSON\n{"gate":"g","outcome":"weird"}\n', encoding="utf-8")
    agg = aggregate_funnel(log_path=log)
    assert agg["g"]["block"] == 1.0  # 손상라인·미지 outcome skip


def test_record_then_aggregate_roundtrip_concurrent_style(tmp_path):
    # 멀티 호출(스레드 시뮬레이션) 누적 유실 없음 — append 단위 원자성
    log = tmp_path / "funnel.jsonl"
    for _ in range(50):
        record_funnel("g", "block", path="main", log_path=log)
        record_funnel("g", "block", path="fastpath", log_path=log)
    agg = aggregate_funnel(log_path=log)
    assert agg["g"]["block"] == 100.0
