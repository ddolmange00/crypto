"""P2-D0/DC1 decision context: exact-input codec and atomic parent/child durability."""

from __future__ import annotations

import json
import sqlite3
import zlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.decision_journal import (
    DecisionContextConflict,
    compact_serialized_context,
    expand_serialized_context,
    DecisionJournalCorruption,
    SqliteDecisionJournal,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    CapturePlane,
    CaptureStatus,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.position.conviction import Conviction, ConvictionGroup, GroupEvidence
from auto_trade.position.flow_facts import (
    AdverseFlowConfig,
    FlowMetricEvidence,
    FlowReads,
    evaluate_flow_factors,
)
from auto_trade.position.evaluations import (
    PredicateEvaluationV1,
    PredicateState,
    ProducerEvaluationBatchV1,
    ResolverReplayInputsV1,
)
from auto_trade.position.journal import (
    ManageDecisionRecord,
    build_decision_context_snapshot,
    decision_context_digest,
    deserialize_decision_context,
    serialize_decision_context,
)
from auto_trade.position.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.strategies.models import Side


T0 = datetime(2026, 8, 9, 6, 0, tzinfo=timezone.utc)


def _frame() -> ManageFrame:
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
    )
    return ManageFrame(
        frame_id="frame-1",
        observed_at=T0,
        mark_price=99.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )


def _bundle():
    frame = _frame()
    fact = SituationFact(
        situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
        observed_at=T0,
        evidence_refs=("frame:frame-1", "oi_unwind:z=-3,dprice=-0.01", "taker_flip:run=-4,z=-2"),
    )
    decision = ManageDecision(
        decision_id="manage-dc1",
        position_id="pos-1",
        frame_id="frame-1",
        position_version=1,
        situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
        action=ManageAction.PARTIAL_EXIT,
        priority=Priority.P2_FORCED_REDUCE,
        evidence_refs=fact.evidence_refs,
        suppressed_situations=(),
        required_downstream_route=DownstreamRoute.RISK_REDUCE,
        policy_version="manage:resolve:v2",
    )
    record = ManageDecisionRecord(
        decision_id=decision.decision_id,
        position_id=decision.position_id,
        frame_id=decision.frame_id,
        observed_at=T0,
        available_at=T0,
        position_version=1,
        situation=decision.situation.value,
        action=decision.action.value,
        route=decision.required_downstream_route.value,
        reason="accepted",
        suppressed_situations=(),
        favorable_r=-0.2,
        max_favorable_r=0.1,
    )
    values = {
        "oi_delta_z": -3.0,
        "price_change_frac": -0.01,
        "taker_ratio_z": -2.0,
        "taker_ratio_run_signed": -4,
        "funding_pct_rank": None,
    }
    evidence = tuple(
        FlowMetricEvidence(
            metric_id=metric_id,
            status="measured" if value is not None else "unevaluable",
            value=value,
            sample_n=20,
            baseline_n=19,
            minimum_n=10,
            window_seconds=3600.0,
            window_start_epoch=(T0 - timedelta(hours=1)).timestamp(),
            window_end_epoch=T0.timestamp(),
            support_start_epoch=(T0 - timedelta(hours=2)).timestamp(),
            support_end_epoch=T0.timestamp(),
            available_at_epoch=T0.timestamp(),
            sample_digest=f"sample:{metric_id}",
            missing_reason=None if value is not None else "missing_current",
        )
        for metric_id, value in values.items()
    )
    reads = FlowReads(
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
        taker_ratio_z=-2.0,
        taker_ratio_run_signed=-4,
        funding_pct_rank=None,
        evidence=evidence,
        source_status="measured",
    )
    flow_config = AdverseFlowConfig()
    evaluations = evaluate_flow_factors(frame, reads, flow_config)
    group_evidence = {
        ConvictionGroup.MOMENTUM: GroupEvidence(
            value=-0.5, age_sec=10.0, half_life_sec=60.0
        )
    }
    conviction = Conviction(
        delta=-0.5,
        n_groups=1,
        contributions={ConvictionGroup.MOMENTUM.value: -0.5},
        reason="measured",
    )
    context = build_decision_context_snapshot(
        record=record,
        decision=decision,
        evaluated_at=T0,
        available_at=T0 + timedelta(seconds=2),
        runtime_config_digest="config-sha256",
        frame=frame,
        adverse_flow_config=flow_config,
        firing_facts=(fact,),
        flow_reads=reads,
        flow_factor_evaluations=evaluations,
        group_evidence=group_evidence,
        conviction=conviction,
    )
    return record, context


def test_context_codec_is_byte_stable_and_preserves_three_state_inputs() -> None:
    _, context = _bundle()
    encoded = serialize_decision_context(context)
    decoded = deserialize_decision_context(encoded)
    assert decoded == context
    assert serialize_decision_context(decoded) == encoded
    assert decision_context_digest(decoded) == decision_context_digest(context)
    assert {item.factor_id: item.state.value for item in decoded.flow_factor_evaluations} == {
        "oi_unwind": "fired",
        "taker_flip": "fired",
        "funding_crowding": "unevaluable",
    }


def test_context_builder_rejects_missing_elected_fact() -> None:
    record, context = _bundle()
    with pytest.raises(ValueError, match="closed by firing_facts"):
        build_decision_context_snapshot(
            record=record,
            decision=ManageDecision(
                decision_id=record.decision_id,
                position_id=record.position_id,
                frame_id=record.frame_id,
                position_version=1,
                situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
                action=ManageAction.PARTIAL_EXIT,
                priority=Priority.P2_FORCED_REDUCE,
                evidence_refs=context.elected_evidence_refs,
                suppressed_situations=(),
                required_downstream_route=DownstreamRoute.RISK_REDUCE,
                policy_version=context.policy_version,
            ),
            evaluated_at=context.evaluated_at,
            available_at=context.available_at,
            runtime_config_digest=context.runtime_config_digest,
            frame=_frame(),
            adverse_flow_config=AdverseFlowConfig(),
            firing_facts=(),
            flow_reads=context.flow_reads,
            flow_factor_evaluations=context.flow_factor_evaluations,
            group_evidence={},
            conviction=Conviction(delta=0.0, n_groups=0),
        )


def test_parent_and_context_commit_atomically_and_reopen(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    assert journal.record_bundle(record, context) is True
    assert journal.record_bundle(record, context) is False
    reopened = SqliteDecisionJournal(path)
    assert reopened.read(record.decision_id) == record
    assert reopened.read_context(record.decision_id) == context


def test_decision_bundle_receipt_distinguishes_full_context_from_parent_only(
    tmp_path,
) -> None:
    record, context = _bundle()
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    coordinator = CaptureCoordinator(
        manifest, runtime_id="runtime-manage", worker="manage-decision"
    )

    full = coordinator.begin(
        tick_id=record.decision_id,
        plane=CapturePlane.MANAGE_DECISION,
        source_store=journal.capture_source_store,
        scope_key=record.decision_id,
        expected=2,
        expected_digest=record.decision_id,
        opened_at=record.available_at,
        settle_after=record.available_at + timedelta(seconds=30),
    )
    journal.record_bundle(record, context, capture_expectation=full.receipt_intent)
    coordinator.reconcile(journal.capture_receipt(full.attempt_id))

    parent_only_record = replace(
        record, decision_id="manage-parent-only", reason="context_build_failed"
    )
    partial = coordinator.begin(
        tick_id=parent_only_record.decision_id,
        plane=CapturePlane.MANAGE_DECISION,
        source_store=journal.capture_source_store,
        scope_key=parent_only_record.decision_id,
        expected=2,
        expected_digest=parent_only_record.decision_id,
        opened_at=parent_only_record.available_at,
        settle_after=parent_only_record.available_at + timedelta(seconds=30),
    )
    journal.record(
        parent_only_record, capture_expectation=partial.receipt_intent
    )
    coordinator.reconcile(journal.capture_receipt(partial.attempt_id))

    results = manifest.results(
        as_of=T0 + timedelta(days=365),
        runtime_id="runtime-manage",
        worker="manage-decision",
    )
    assert [item.status for item in results] == [
        CaptureStatus.COMPLETE,
        CaptureStatus.ERROR,
    ]
    assert results[1].written == 1 and results[1].error == 1


def test_context_insert_fault_rolls_back_parent(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TRIGGER force_context_failure
            BEFORE INSERT ON decision_contexts
            BEGIN SELECT RAISE(ABORT, 'forced context failure'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="forced context failure"):
        journal.record_bundle(record, context)
    assert journal.read(record.decision_id) is None
    assert journal.read_context(record.decision_id) is None


def test_context_is_never_backfilled_onto_legacy_parent(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    assert journal.record(record) is True
    with pytest.raises(DecisionContextConflict, match="without an atomic context"):
        journal.record_bundle(record, context)
    assert journal.read_context(record.decision_id) is None


def test_context_tamper_fails_closed(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE decision_contexts SET context_json = replace(context_json, ?, ?)",
            ("config-sha256", "forged-config"),
        )
    # 2026-09-03: 바이트 대조가 객체 재직렬화 대조보다 **앞서** 걸린다(더 강하고 더 이른 탐지).
    # 변조가 fail-closed 라는 계약은 그대로고, 어느 가드가 먼저 잡는지만 바뀌었다.
    with pytest.raises(DecisionJournalCorruption, match="bytes differ from their digest"):
        journal.read_context(record.decision_id)


def test_context_read_rejects_tampered_parent(tmp_path) -> None:
    record, context = _bundle()
    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE manage_decisions SET record_json = replace(record_json, ?, ?)",
            ('"reason":"accepted"', '"reason":"forged"'),
        )
    with pytest.raises(DecisionJournalCorruption, match="digest mismatch"):
        journal.read_context(record.decision_id)


def test_different_context_under_same_decision_is_explicit_conflict(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    journal.record_bundle(record, context)
    changed = replace(context, runtime_config_digest="other-config")
    with pytest.raises(DecisionContextConflict, match="different context"):
        journal.record_bundle(record, changed)


def test_later_recapture_of_same_context_preserves_earliest_availability(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    assert journal.record_bundle(record, context) is True
    later = replace(context, available_at=context.available_at + timedelta(seconds=30))
    assert journal.record_bundle(record, later) is False
    assert journal.read_context(record.decision_id) == context


def test_retry_cannot_silently_omit_an_existing_context(tmp_path) -> None:
    record, context = _bundle()
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    assert journal.record_bundle(record, context) is True
    with pytest.raises(DecisionContextConflict, match="omitted"):
        journal.record(record)
    assert journal.read_context(record.decision_id) == context


def test_context_rejects_future_fact_and_mismatched_factor_binding() -> None:
    _, context = _bundle()
    future_fact = replace(
        context.firing_facts[0], observed_at=context.evaluated_at + timedelta(seconds=1)
    )
    with pytest.raises(ValueError, match="evaluated_at frame"):
        replace(context, firing_facts=(future_fact,))

    mismatched = replace(context.flow_factor_evaluations[0], input_digest="f" * 64)
    with pytest.raises(ValueError, match="common input digest"):
        replace(
            context,
            flow_factor_evaluations=(mismatched, *context.flow_factor_evaluations[1:]),
        )


def test_bundle_rejects_context_clock_before_parent(tmp_path) -> None:
    record, context = _bundle()
    later_parent = replace(record, available_at=context.available_at + timedelta(seconds=1))
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    with pytest.raises(ValueError, match="precedes parent"):
        journal.record_bundle(later_parent, context)
    assert journal.read(record.decision_id) is None


# ──────────────────────────────────────────────────────────────────────────────
# 저장층 내용주소화 (2026-09-03) — 결정마다 그 틱의 시장 원본이 통째로 다시 저장됐다.
# 실측: 612행 220.3MB 중 ``htf_candles`` 112.7MB 가 고유본 19개(32.2x 중복) — 1h/4h 봉은
# 시간당 한 번 바뀌는데 5초 틱마다 181KB 를 새로 썼다. 여기서 잠그는 계약은 **저장 바이트만
# 바뀌고 의미는 한 글자도 바뀌지 않는다** 이다.
# ──────────────────────────────────────────────────────────────────────────────

_BIG_HTF = [{"o": 1.0 + i, "h": 2.0 + i, "l": 0.5 + i, "c": 1.5 + i} for i in range(400)]


def _replay_payload(marker: str) -> str:
    """실제 인코더가 내는 모양(``$mapping``)의 페이로드 — 큰 값 1개 + 작은 값들."""

    return json.dumps(
        {
            "$mapping": [
                ["candles", {"$list": [{"c": 1.0}]}],
                ["htf_candles", {"$list": _BIG_HTF}],
                ["marker", marker],
            ]
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _v3_bundle(decision_id: str = "manage-dc1", marker: str = "a"):
    """v3(전체 semantic replay 페이로드) 컨텍스트 — 220MB 를 만든 실제 스키마 판이다."""

    record, context = _bundle()
    record = replace(record, decision_id=decision_id)
    producers = (
        ProducerEvaluationBatchV1(
            producer_id="test-producer",
            producer_version="v1",
            input_digest="d" * 64,
            evaluations=(
                # v2+ 는 producer 평가가 firing_facts 격자를 **닫아야** 한다 —
                # ``_bundle`` 의 elected fact 와 같은 (situation, observed_at, evidence_refs).
                PredicateEvaluationV1(
                    producer_id="test-producer",
                    producer_version="v1",
                    predicate_id="adverse-liquidity-shift",
                    situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
                    state=PredicateState.FIRED,
                    observed_at=T0,
                    input_digest="d" * 64,
                    reason="test",
                    evidence_refs=context.firing_facts[0].evidence_refs,
                ),
            ),
            facts=(
                SituationFact(
                    situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
                    observed_at=T0,
                    evidence_refs=context.firing_facts[0].evidence_refs,
                ),
            ),
        ),
    )
    resolver_inputs = ResolverReplayInputsV1(
        degree_permits_alternate=False,
        risk_increase_conviction_permits=False,
        time_axis_hold_permitted=False,
        realized_reduce_soften_permitted=False,
        p1_full_exit_overrides_protection_debt=False,
        manual_kill_overrides_degraded=False,
        proposed_geometry=None,
        lifecycle_before=None,
        lifecycle_after=None,
    )
    context = replace(
        context,
        decision_id=decision_id,
        schema_version=3,
        producer_evaluations=producers,
        resolver_replay_inputs=resolver_inputs,
        semantic_replay_input_json=_replay_payload(marker),
        semantic_replay_code_digest="c" * 64,
        semantic_plan_digest="p" * 64,
        semantic_replay_overlay_kind="none",
    )
    return record, context


def test_context_compaction_round_trips_byte_identically() -> None:
    """복원이 원문과 **바이트 동일**하지 않으면 원장이 조용히 오염된다."""

    _, context = _v3_bundle()
    encoded = serialize_decision_context(context)
    skeleton, blobs = compact_serialized_context(encoded)
    assert blobs, "큰 값이 blob 으로 빠져야 한다"
    assert expand_serialized_context(skeleton, blobs.__getitem__) == encoded
    assert len(skeleton) < len(encoded) / 2


def test_compaction_refuses_to_lose_bytes_and_falls_back_to_plain(monkeypatch) -> None:
    """왕복이 어긋나면 압축을 **포기**한다 — 절약보다 원문 보존이 위다."""

    import auto_trade.storage.decision_journal as journal_module

    _, context = _v3_bundle()
    encoded = serialize_decision_context(context)
    monkeypatch.setattr(
        journal_module,
        "_expand_mapping_text",
        lambda text, resolve: '{"$mapping":[]}',  # 고의로 어긋난 복원
    )
    skeleton, blobs = compact_serialized_context(encoded)
    assert (skeleton, blobs) == (encoded, {})


def test_identical_market_payloads_are_stored_once(tmp_path) -> None:
    """같은 봉을 두 결정이 실으면 blob 은 1행 — 이 티켓의 존재 이유다."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    for index in range(2):
        record, context = _v3_bundle(f"manage-dedupe-{index}", marker=str(index))
        assert journal.record_bundle(record, context) is True
    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT COUNT(*) FROM decision_context_blobs"
        ).fetchone()[0]
        stored = connection.execute(
            "SELECT SUM(LENGTH(context_skeleton)) FROM decision_contexts"
        ).fetchone()[0]
    assert rows == 1, "동일한 htf_candles 는 한 번만 저장돼야 한다"
    assert stored < len(serialize_decision_context(_v3_bundle()[1]))


def test_compacted_context_reads_back_as_the_same_object(tmp_path) -> None:
    """저장 표현이 바뀌어도 읽는 쪽(재생·귀인)은 같은 객체를 본다."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    record, context = _v3_bundle()
    journal.record_bundle(record, context)
    assert SqliteDecisionJournal(path).read_context(record.decision_id) == context
    # 재기록은 여전히 멱등이다(저장 표현을 복원해 비교하므로 거짓 충돌이 나지 않는다).
    assert journal.record_bundle(record, context) is False


def test_legacy_plain_rows_stay_readable_after_the_migration(tmp_path) -> None:
    """구 행 220MB 는 재작성 없이 그대로 읽힌다(무손상 · 삭제 0)."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    record, context = _v3_bundle("manage-legacy")
    journal.record_bundle(record, context)
    encoded = serialize_decision_context(context)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE decision_contexts SET context_json = ?, context_encoding = NULL, "
            "context_skeleton = NULL WHERE decision_id = ?",
            (encoded, record.decision_id),
        )
        connection.execute("DELETE FROM decision_context_blobs")
    assert SqliteDecisionJournal(path).read_context(record.decision_id) == context


def test_a_missing_blob_is_loud_corruption_not_a_silent_gap(tmp_path) -> None:
    """참조가 끊기면 빈 값으로 때우지 않고 터진다(§3-O② 조용한 폴백 금지)."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    record, context = _v3_bundle("manage-broken")
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM decision_context_blobs")
    with pytest.raises(DecisionJournalCorruption):
        SqliteDecisionJournal(path).read_context(record.decision_id)


def test_legacy_rows_can_be_compacted_losslessly_in_bounded_batches(tmp_path) -> None:
    """이미 쌓인 222MB 는 새 인코딩이 저절로 회수하지 않는다 — 무손실 재인코딩으로 회수한다."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    records = []
    for index in range(3):
        record, context = _v3_bundle(f"manage-old-{index}", marker=str(index))
        journal.record_bundle(record, context)
        records.append((record, context))
    # 구 상태(plain)로 되돌려 놓고 회수 경로를 태운다.
    with sqlite3.connect(path) as connection:
        for record, context in records:
            connection.execute(
                "UPDATE decision_contexts SET context_json = ?, context_encoding = NULL, "
                "context_skeleton = NULL WHERE decision_id = ?",
                (serialize_decision_context(context), record.decision_id),
            )
        connection.execute("DELETE FROM decision_context_blobs")

    rewritten, remaining, cursor = journal.compact_stored_contexts(limit=2)
    assert (rewritten, remaining) == (2, 1)          # 배치 경계가 지켜진다
    rewritten, remaining, cursor = journal.compact_stored_contexts(
        limit=200, after_rowid=cursor
    )
    assert (rewritten, remaining) == (1, 0)
    assert journal.compact_stored_contexts(limit=200)[:2] == (0, 0)   # 멱등

    reopened = SqliteDecisionJournal(path)
    for record, context in records:                  # 의미는 그대로다
        assert reopened.read_context(record.decision_id) == context


def test_round_trip_survives_adversarial_payload_content() -> None:
    """직렬화 옵션이 한 군데라도 어긋나면 여기서 깨진다.

    바깥 컨텍스트는 ``ensure_ascii`` 기본값(True)으로, 안쪽 replay 페이로드는 생산자
    (``replay_payload_json``)를 따라 ``ensure_ascii=False`` 로 덤프된다 — 두 층의 옵션이
    다르므로 비ASCII·부동소수 표기·큰 정수를 실제로 태워 확인한다.
    """

    hostile = {
        "$mapping": [
            ["big_unicode", {"$list": [{"이유": "관리 결정 — 한글 사유", "emoji": "📉"}] * 200}],
            ["floats", {"$list": [1e-07, -0.0, 3.141592653589793, 1e308]}],
            ["ints", {"$list": [2**62, -(2**62)]}],
            ["small", "x"],
        ]
    }
    _, context = _v3_bundle()
    context = replace(
        context,
        semantic_replay_input_json=json.dumps(
            hostile, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ),
    )
    encoded = serialize_decision_context(context)
    skeleton, blobs = compact_serialized_context(encoded)
    assert blobs
    assert expand_serialized_context(skeleton, blobs.__getitem__) == encoded


def test_a_payload_without_a_mapping_is_left_alone() -> None:
    """``$mapping`` 이 아닌 모양은 손대지 않는다 — 모르는 구조를 추측해 재작성하지 않는다."""

    _, context = _v3_bundle()
    context = replace(context, semantic_replay_input_json='{"$list":[1,2,3]}')
    encoded = serialize_decision_context(context)
    assert compact_serialized_context(encoded) == (encoded, {})


def test_compaction_paging_is_not_wedged_by_permanently_plain_rows(tmp_path) -> None:
    """압축 대상이 없는 행이 앞에 몰려도 뒤쪽 행이 회수된다 (safety REFUTE A5)."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    # 앞의 2행은 replay 페이로드가 없어(=v1 컨텍스트) 영구히 plain 이다.
    for index in range(2):
        record, context = _bundle()
        journal.record_bundle(replace(record, decision_id=f"manage-plain-{index}"),
                              replace(context, decision_id=f"manage-plain-{index}"))
    record, context = _v3_bundle("manage-compactable")
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE decision_contexts SET context_json = ?, context_encoding = NULL, "
            "context_skeleton = NULL WHERE decision_id = ?",
            (serialize_decision_context(context), record.decision_id),
        )
        connection.execute("DELETE FROM decision_context_blobs")

    cursor = 0
    rewritten_total = 0
    for _ in range(10):          # 무한 루프 방어 — 종료 계약이 깨지면 여기서 드러난다
        rewritten, remaining, cursor = journal.compact_stored_contexts(
            limit=1, after_rowid=cursor
        )
        rewritten_total += rewritten
        if cursor is None or remaining == 0:
            break
    else:
        raise AssertionError("compaction paging did not terminate")
    assert rewritten_total == 1, "영구 plain 행 뒤의 압축 가능한 행이 회수돼야 한다"
    assert SqliteDecisionJournal(path).read_context(record.decision_id) == context


def test_a_tampered_blob_payload_is_caught(tmp_path) -> None:
    """압축 행의 변조 탐지 — 구 테스트는 plain 행만 태워 이 인코딩을 검증하지 못했다(A11)."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    record, context = _v3_bundle("manage-blobtamper")
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        digest, payload = connection.execute(
            "SELECT blob_digest, payload FROM decision_context_blobs"
        ).fetchone()
        forged = zlib.compress(
            zlib.decompress(payload).replace(b'"o":1.0', b'"o":9.9', 1), 6
        )
        connection.execute(
            "UPDATE decision_context_blobs SET payload = ? WHERE blob_digest = ?",
            (forged, digest),
        )
    with pytest.raises(DecisionJournalCorruption, match="blob digest mismatch"):
        SqliteDecisionJournal(path).read_context(record.decision_id)


def test_an_unknown_storage_encoding_is_loud(tmp_path) -> None:
    """모르는 인코딩을 plain 으로 강등하면 빈 값이 통과한다 — 터뜨린다(A8)."""

    path = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(path)
    record, context = _v3_bundle("manage-futureenc")
    journal.record_bundle(record, context)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE decision_contexts SET context_encoding = 'blob-zlib-v99'"
        )
    with pytest.raises(DecisionJournalCorruption, match="unknown decision context encoding"):
        SqliteDecisionJournal(path).read_context(record.decision_id)
