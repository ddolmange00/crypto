"""The 06 verdict plane CONTRACT: three verdicts, join keys, candidate map, replay identity.

This plane is the denominator every later sizing/threshold campaign will read (why did an ADD never
happen? which cap was empty?), so its contract is asserted directly, not only through the lanes:

1. All THREE verdicts are storable and readable — ``allowed`` / ``deny`` / ``no_inputs``. The third
   exists because a lane that stops short of 06 previously vanished entirely.
2. A row cannot lie about its verdict: an allowed row must carry its approval identity and quantity,
   a refused row must carry reasons and NO approval (the ``RiskDecision`` contract, mirrored).
3. The min-combine candidate map + winner survive the return, and a binding must be one of the
   recorded candidates.
4. Replay is keyed on WHOLE-row content: a byte-identical re-record is a no-op, any divergence stays
   visible as a second row instead of being silently dropped.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.risk_decisions import (
    RiskDecisionRecord,
    RiskLane,
    RiskVerdict,
    SqliteRiskDecisionStore,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureStatus,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


BASE = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


def _cell_key() -> CellKey:
    return CellKey(strategy_id="A_pullback_swing", regime="trend", side=Side.LONG, style="swing")


def _record(**overrides) -> RiskDecisionRecord:
    payload = dict(
        lane=RiskLane.ENTRY,
        verdict=RiskVerdict.DENY,
        symbol="BTCUSDT",
        side=Side.LONG,
        cell_key=_cell_key(),
        intent_id="intent-1",
        decision_id="decision-1",
        scenario_id="scenario-1",
        evaluated_at=BASE,
        available_at=BASE,
        reasons=("kill_entries",),
    )
    payload.update(overrides)
    return RiskDecisionRecord(**payload)


def _allowed(**overrides) -> RiskDecisionRecord:
    payload = dict(
        verdict=RiskVerdict.ALLOWED,
        reasons=(),
        approval_id="approval-1",
        reservation_id="reservation-1",
        arming_state="armed_tiered",
        policy_version="style-band-edge-gated-heat-budget-v4",
        sizing_outcome="resolved",
        sizing_candidates={"trade_risk": 1000.0, "symbol_notional": 2500.0},
        bindings=("trade_risk",),
        quantity=10.0,
        notional=1000.0,
        risk_cash=100.0,
        leverage=5.0,
        initial_margin=200.0,
    )
    payload.update(overrides)
    return _record(**payload)


def _store(tmp_path) -> SqliteRiskDecisionStore:
    return SqliteRiskDecisionStore(tmp_path / "risk_decisions.sqlite3")


def test_read_only_risk_source_preserves_database_and_cannot_record(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "risk source.sqlite3"
    writer = SqliteRiskDecisionStore(path)
    original = _allowed()
    writer.record(original)
    with sqlite3.connect(path) as connection:
        before = tuple(connection.iterdump())
    monkeypatch.setattr(SqliteRiskDecisionStore, "_initialize", lambda self: pytest.fail("read migrated source"))
    reader = SqliteRiskDecisionStore(path, read_only=True)
    assert reader.records() == [original] and reader.count() == 1
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        reader.record(_record(intent_id="another"))
    with sqlite3.connect(path) as connection:
        assert tuple(connection.iterdump()) == before


def test_read_only_risk_source_never_creates_missing_file_or_capture_writer(tmp_path):
    path = tmp_path / "missing.sqlite3"
    with pytest.raises(FileNotFoundError):
        SqliteRiskDecisionStore(path, read_only=True)
    assert not path.exists()
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    with pytest.raises(ValueError, match="capture writes"):
        SqliteRiskDecisionStore(path, read_only=True, capture_manifest=manifest)
    assert not path.exists()


def test_risk_source_receipts_distinguish_write_duplicate_and_logical_conflict(
    tmp_path,
) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    store = SqliteRiskDecisionStore(
        tmp_path / "risk_decisions.sqlite3",
        capture_manifest=manifest,
        capture_runtime_id="runtime-risk",
    )
    first = _record()
    assert store.record(first) is True
    assert store.record(first) is False
    assert store.record(_record(reasons=("portfolio_heat",))) is True

    results = manifest.results(
        as_of=BASE + timedelta(days=365),
        runtime_id="runtime-risk",
        worker="risk-decision",
    )
    assert [item.status for item in results] == [
        CaptureStatus.COMPLETE,
        CaptureStatus.COMPLETE,
        CaptureStatus.CONFLICT,
    ]
    assert [item.receipt.written for item in results] == [1, 0, 0]
    assert [item.receipt.duplicate for item in results] == [0, 1, 0]
    assert [item.receipt.conflict for item in results] == [0, 0, 1]


def test_pre_effect_capture_expectation_exposes_effect_to_risk_crash_gap(tmp_path) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    store = SqliteRiskDecisionStore(
        tmp_path / "risk_decisions.sqlite3",
        capture_manifest=manifest,
        capture_runtime_id="runtime-risk",
    )
    record = _allowed()

    expectation = store.begin_capture(record)
    assert expectation is not None
    # Simulated process death after effect prepare: no risk source transaction/receipt follows.
    result = manifest.result(
        expectation.attempt_id,
        as_of=BASE + timedelta(days=365),
    )

    assert result is not None
    assert result.status is CaptureStatus.GAP
    assert result.receipt is None


# ===================== verdict axis ==========================================


def test_all_three_verdicts_round_trip_through_the_plane(tmp_path) -> None:
    store = _store(tmp_path)

    assert store.record(_allowed())
    assert store.record(_record())
    assert store.record(
        _record(
            lane=RiskLane.ADD,
            verdict=RiskVerdict.NO_INPUTS,
            intent_id="manage-intent-1",
            reasons=("position_unprotected",),
            position_id="position-1",
        )
    )

    stored = store.records()
    assert [item.verdict for item in stored] == [
        RiskVerdict.ALLOWED,
        RiskVerdict.DENY,
        RiskVerdict.NO_INPUTS,
    ]
    assert store.count() == 3
    # A refusal carries the reason; an allowance carries the approval identity + sized quantity.
    assert stored[1].reasons == ("kill_entries",)
    assert stored[0].approval_id == "approval-1"
    assert stored[0].quantity == pytest.approx(10.0)
    assert stored[2].lane is RiskLane.ADD
    assert stored[2].position_id == "position-1"


def test_reads_filter_by_lane_verdict_and_intent(tmp_path) -> None:
    store = _store(tmp_path)
    store.record(_allowed())
    store.record(_record(lane=RiskLane.ADD, intent_id="manage-intent-1"))

    assert [item.intent_id for item in store.records(lane=RiskLane.ADD)] == [
        "manage-intent-1"
    ]
    assert [item.intent_id for item in store.records(verdict=RiskVerdict.ALLOWED)] == [
        "intent-1"
    ]
    assert [item.lane for item in store.records(intent_id="manage-intent-1")] == [
        RiskLane.ADD
    ]


# ===================== the row cannot lie ====================================


def test_allowed_verdict_without_its_approval_identity_is_refused() -> None:
    with pytest.raises(ValueError, match="approval identity"):
        _record(verdict=RiskVerdict.ALLOWED, reasons=())


def test_allowed_verdict_cannot_carry_denial_reasons() -> None:
    with pytest.raises(ValueError, match="cannot carry reasons"):
        _allowed(reasons=("kill_entries",))


def test_refused_verdict_requires_a_typed_reason_and_no_approval() -> None:
    with pytest.raises(ValueError, match="at least one typed reason"):
        _record(reasons=())
    with pytest.raises(ValueError, match="cannot carry an approval"):
        _record(approval_id="approval-1")


def test_no_input_verdict_never_carries_a_candidate_map() -> None:
    # "06 was never asked" and "sizing ran" are different facts; a candidate map on a no-input row
    # would claim the min-combine happened.
    with pytest.raises(ValueError, match="never reached sizing"):
        _record(
            verdict=RiskVerdict.NO_INPUTS,
            reasons=("depth_unavailable",),
            sizing_candidates={"trade_risk": 0.0},
        )


def test_side_must_agree_with_the_cell_key_and_clock_must_be_aware() -> None:
    with pytest.raises(ValueError, match="side mismatch"):
        _record(side=Side.SHORT)
    for name in ("evaluated_at", "available_at"):
        with pytest.raises(ValueError, match="timezone-aware"):
            _record(**{name: BASE.replace(tzinfo=None)})


def test_availability_may_follow_the_judgment_but_never_precede_it(tmp_path) -> None:
    # A verdict informed by a book RECEIVED after the tick clock is available only at that later
    # instant — legal, and the PIT axis a consumer must filter on.
    store = _store(tmp_path)
    later = BASE + timedelta(seconds=5)
    assert store.record(_record(available_at=later))
    assert store.records()[0].available_at == later
    assert store.records()[0].evaluated_at == BASE

    with pytest.raises(ValueError, match="must not precede"):
        _record(available_at=BASE - timedelta(seconds=1))


def test_availability_is_part_of_row_identity(tmp_path) -> None:
    # Two rows identical except for the availability clock are two different facts (one consumed a
    # later book), so the replay key must not collapse them.
    store = _store(tmp_path)
    assert store.record(_record())
    assert store.record(_record(available_at=BASE + timedelta(seconds=5)))
    assert store.count() == 2


# ===================== candidate map / winner ================================


def test_candidate_map_and_winner_survive_the_round_trip(tmp_path) -> None:
    store = _store(tmp_path)
    store.record(
        _record(
            lane=RiskLane.ADD,
            reasons=("no_addable_quantity",),
            sizing_outcome="no_addable_quantity",
            sizing_candidates={"trade_risk": 0.0, "symbol_notional": 500.0},
            bindings=("trade_risk",),
        )
    )

    stored = store.records()[0]
    assert stored.sizing_outcome == "no_addable_quantity"
    assert dict(stored.sizing_candidates) == {"trade_risk": 0.0, "symbol_notional": 500.0}
    assert stored.bindings == ("trade_risk",)


def test_a_binding_must_be_one_of_the_recorded_candidates() -> None:
    with pytest.raises(ValueError, match="not one of the recorded candidates"):
        _record(sizing_candidates={"trade_risk": 0.0}, bindings=("symbol_notional",))
    with pytest.raises(ValueError, match="require the candidate map"):
        _record(bindings=("trade_risk",))


def test_non_finite_candidate_is_refused_rather_than_laundered() -> None:
    with pytest.raises(ValueError, match="must be finite"):
        _record(sizing_candidates={"trade_risk": float("inf")})


# ===================== replay identity =======================================


def test_byte_identical_replay_is_a_no_op_and_divergence_stays_visible(tmp_path) -> None:
    store = _store(tmp_path)
    record = _record()

    assert store.record(record) is True
    assert store.record(_record()) is False  # same content = the same evaluation, re-recorded
    assert store.count() == 1

    # Same intent + same instant, DIFFERENT verdict content: a real anomaly, kept as a second row so
    # a consumer can see it (never an overwrite, never a silent drop).
    assert store.record(_record(reasons=("kill_entries", "drawdown_limit"))) is True
    assert store.count() == 2
    assert [item.reasons for item in store.records(intent_id="intent-1")] == [
        ("kill_entries",),
        ("kill_entries", "drawdown_limit"),
    ]


def test_the_plane_is_durable_across_reopen(tmp_path) -> None:
    path = tmp_path / "risk_decisions.sqlite3"
    SqliteRiskDecisionStore(path).record(_allowed())

    reopened = SqliteRiskDecisionStore(path)
    assert reopened.count() == 1
    stored = reopened.records()[0]
    assert stored.evaluated_at == BASE
    assert stored.cell_key == _cell_key()
    assert stored.policy_version == "style-band-edge-gated-heat-budget-v4"
    # A later evaluation of the same intent at a later clock is a NEW observation, not a replay.
    later = BASE + timedelta(seconds=30)
    assert reopened.record(_allowed(evaluated_at=later, available_at=later)) is True
    assert reopened.count() == 2


def test_store_rejects_a_foreign_payload(tmp_path) -> None:
    with pytest.raises(TypeError, match="RiskDecisionRecord"):
        _store(tmp_path).record({"verdict": "allowed"})


def test_the_add_1_dust_refusal_reasons_land_in_the_verdict_plane(tmp_path) -> None:
    """ADD-1: the two new refusal causes are readable back off the durable plane.

    The plane keeps reason codes as free-form typed strings (no allowlist), which is what lets a new
    gate become measurable the day it ships — but "no allowlist" is only useful if it is ASSERTED, so
    the next campaign can count ``below_venue_minimum`` / ``add_below_min_unit`` without a schema
    change. Both are ADD-lane refusals, so the lane label rides along.
    """
    store = SqliteRiskDecisionStore(tmp_path / "risk_decisions.sqlite3")
    for reason in ("below_venue_minimum", "add_below_min_unit"):
        assert store.record(
            _record(
                lane=RiskLane.ADD,
                intent_id=f"intent-{reason}",
                reasons=(reason,),
                sizing_outcome=reason,
                sizing_candidates={"proof_cushion": 0.16, "trade_risk": 8_900.0},
                bindings=("proof_cushion",),
            )
        )
    rows = store.records(lane=RiskLane.ADD)
    stored = {row.reasons[0] for row in rows}
    assert {"below_venue_minimum", "add_below_min_unit"} <= stored
    assert all(row.lane is RiskLane.ADD for row in rows)


# ── S03 검수 반영(항목 6): 캡 해제 census 의 durable 착지 ────────────────────────────────
#
# ``geometry.baseline.would_deny`` 를 계산만 하고 아무 데도 싣지 않으면 "옛 정책 대비 몇 건이
# 새로 통과했나"를 셀 수 없다 — 강등의 근거가 되는 그 census 가 생산되지 않는 것이다.


def _geometry_payload() -> str:
    import json

    from auto_trade.risk.economic_geometry import solve_economic_geometry
    from auto_trade.risk.economic_geometry import BaselineInputs, BaselineLane
    from auto_trade.risk.models import RiskLimits

    geometry = solve_economic_geometry(
        side=Side.LONG,
        entry_reference=100.0,
        band_low=99.0,
        band_high=101.0,
        invalidation_price=95.0,
        target_near_edge=106.0,
        execution_cost_tail_r=0.1,
        cost_r_denominator_quote=5.0,
        cost_rates=RiskLimits().cost_rates,
        baseline_inputs=BaselineInputs(lane=BaselineLane.ENTRY, risk_fraction=0.01),
    ).with_equity(10_000.0).with_sizing(
        quantity=10.0,
        notional_quote=1010.0,
        risk_cash_quote=60.0,
        leverage=5.0,
        initial_margin_quote=202.0,
        liquidation_price=81.0,
        blended_liquidation_price=83.0,
    )
    return json.dumps(geometry.as_payload(), sort_keys=True, separators=(",", ":"))


def test_the_economic_geometry_of_a_verdict_is_durable(tmp_path) -> None:
    """기하 요약이 행에 실려 나가고 그대로 돌아온다 — census 의 입력.

    거부 행에도 실린다: 분모는 "통과한 거래"가 아니라 "평가된 좌표 전부"다.
    """
    import json

    store = SqliteRiskDecisionStore(tmp_path / "risk.sqlite3")
    payload = _geometry_payload()
    store.record(_record(geometry_json=payload))
    store.record(
        _allowed(intent_id="intent-2", approval_id="approval-2", geometry_json=payload)
    )

    rows = store.records()
    assert [row.geometry_json for row in rows] == [payload, payload]
    decoded = json.loads(rows[0].geometry_json)
    # census 가 실제로 읽어야 하는 필드들이 살아 있는가 (스톱 폭·수량·명목·위험액·옛 정책 판정).
    assert decoded["stop_fraction"] == pytest.approx(abs(101.0 - 95.0) / 101.0)
    assert decoded["quantity"] == pytest.approx(10.0)
    assert decoded["notional_quote"] == pytest.approx(1010.0)
    assert decoded["risk_cash_quote"] == pytest.approx(60.0)
    assert decoded["baseline"]["lane"] == "entry"
    assert decoded["baseline"]["gates"]
    # census 완결성(교정 2차 7): 평가자산 W · 레버리지 · 증거금 · 청산 여유가 **같은 행**에 있다 —
    # 명목/W · 위험/W 정규화를 계좌 스냅샷 조인 없이 이 행 하나로 재현할 수 있어야 한다.
    assert decoded["equity_quote"] == pytest.approx(10_000.0)
    assert decoded["leverage"] == pytest.approx(5.0)
    assert decoded["initial_margin_quote"] == pytest.approx(202.0)
    assert decoded["liquidation_price"] == pytest.approx(81.0)
    assert decoded["liquidation_headroom_quote"] == pytest.approx(95.0 - 81.0)
    # 교정 3차 E: 레그 단독 여유와 **합산** 여유는 다른 값이고 둘 다 이름을 갖는다 — 합산이
    # 더 빡빡한데 이름 없이 하나만 실으면 원장이 레그 값을 포지션 값으로 읽는다.
    assert decoded["blended_liquidation_price"] == pytest.approx(83.0)
    assert decoded["blended_liquidation_headroom_quote"] == pytest.approx(95.0 - 83.0)
    assert (
        decoded["blended_liquidation_headroom_quote"]
        < decoded["liquidation_headroom_quote"]
    )
    # 기하가 행 정체성에 접힌다 — 같은 판정에 다른 기하가 실리면 조용히 덮이지 않는다.
    store.record(_record(geometry_json=json.dumps({"policy_version": "other"})))
    assert store.count() == 3


def test_geometry_column_is_added_to_a_pre_s03_plane(tmp_path) -> None:
    """additive migration — 기존 행은 NULL 로 남고 digest 도 그대로다(백필 없음).

    pre-S03 판정에는 기하가 **없었다**. 없는 것을 지어내면 census 증거가 위조된다.
    """
    import sqlite3

    path = tmp_path / "risk.sqlite3"
    store = SqliteRiskDecisionStore(path)
    store.record(_record())
    before = store.records()[0]
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE risk_decisions DROP COLUMN geometry_json")
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(risk_decisions)").fetchall()
        }
    assert "geometry_json" not in columns

    migrated = SqliteRiskDecisionStore(path)
    rows = migrated.records()
    assert len(rows) == 1
    assert rows[0].geometry_json is None
    assert rows[0].row_digest == before.row_digest
    # 같은 행을 다시 기록해도 중복이 생기지 않는다(digest 안정).
    assert migrated.record(_record()) is False


# ── S03 교정 2차(항목 5): 진짜 pre-S03 writer 형식의 행이 재기록에서 멱등한가 ────────────────
#
# 위 migration 테스트는 **새 writer 로 쓴 뒤 컬럼만 삭제**하므로 옛 해시 형식을 검증하지 않는다.
# 실제 pre-S03 writer 는 digest payload 에 ``geometry_json`` 키 자체가 없었다 — 새 payload 가
# ``"geometry_json": null`` 을 넣으면 같은 행의 digest 가 달라져 재기록이 행을 하나 더 만든다
# (Codex REFUTE R2 항목 5 실행 결과: 행 수 1 -> 2).


def _pre_s03_row_digest(record) -> str:
    """pre-S03 writer 의 digest payload를 **키 목록까지 그대로** 재현한다(구현 호출 아님)."""
    import hashlib
    import json

    payload = {
        "lane": record.lane.value,
        "verdict": record.verdict.value,
        "symbol": record.symbol,
        "side": record.side.value,
        "strategy_id": record.cell_key.strategy_id,
        "regime": record.cell_key.regime,
        "style": record.cell_key.style,
        "intent_id": record.intent_id,
        "decision_id": record.decision_id,
        "scenario_id": record.scenario_id,
        "evaluated_at": record.evaluated_at.timestamp(),
        "available_at": record.available_at.timestamp(),
        "reasons": list(record.reasons),
        "intent_payload_digest": record.intent_payload_digest,
        "position_id": record.position_id,
        "leg_id": record.leg_id,
        "planned_add_leg_id": record.planned_add_leg_id,
        "approval_id": record.approval_id,
        "reservation_id": record.reservation_id,
        "arming_state": record.arming_state,
        "policy_version": record.policy_version,
        "sizing_outcome": record.sizing_outcome,
        "sizing_candidates": dict(record.sizing_candidates),
        "bindings": list(record.bindings),
        "quantity": record.quantity,
        "notional": record.notional,
        "risk_cash": record.risk_cash,
        "leverage": record.leverage,
        "initial_margin": record.initial_margin,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def test_a_real_pre_s03_row_is_not_duplicated_when_re_recorded(tmp_path) -> None:
    """옛 writer 가 쓴 행 + migration + 같은 판정 재기록 -> 행 수 불변(1)."""
    import sqlite3

    path = tmp_path / "risk.sqlite3"
    record = _record()
    old_digest = _pre_s03_row_digest(record)

    # pre-S03 평면을 그대로 만든다: geometry_json 컬럼 없음 + 옛 형식 digest.
    SqliteRiskDecisionStore(path)
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE risk_decisions DROP COLUMN geometry_json")
        connection.execute(
            """
            INSERT INTO risk_decisions (
                lane, verdict, symbol, side, strategy_id, regime, style, intent_id,
                decision_id, scenario_id, evaluated_at, available_at, reasons_json, row_digest
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.lane.value,
                record.verdict.value,
                record.symbol,
                record.side.value,
                record.cell_key.strategy_id,
                record.cell_key.regime,
                record.cell_key.style,
                record.intent_id,
                record.decision_id,
                record.scenario_id,
                record.evaluated_at.timestamp(),
                record.available_at.timestamp(),
                '["kill_entries"]',
                old_digest,
            ),
        )

    migrated = SqliteRiskDecisionStore(path)  # additive migration
    assert migrated.count() == 1
    stored = migrated.records()[0]
    assert stored.geometry_json is None
    # 읽어온 객체의 digest 가 저장된 옛 digest 와 같아야 재기록이 no-op 이다.
    assert stored.row_digest == old_digest
    assert migrated.record(record) is False
    assert migrated.count() == 1

    # 기하가 **있는** 행은 종전대로 정체성에 접힌다(키 생략이 정보를 지우지 않는다).
    with_geometry = _record(intent_id="intent-geo", geometry_json='{"policy_version":"x"}')
    assert with_geometry.row_digest != _record(intent_id="intent-geo").row_digest
