"""S9/S10 — PositionOutlook: composed pre-resolve; since S10 it IS the degree judge
(P2/P3 alternates · P3 fraction · P5 favorability). S9's instrumentation locks below still hold;
the S10 section locks the judge swap and its risk-increase conviction co-gate.

The S9 completion conditions, each asserted at the level a future edit would have to break on
purpose:

* the §6.2 axis arithmetic (clamps, present-only renormalization, the bell-tick approach demotion);
* replay determinism — identical inputs give byte-identical outlooks;
* 거동 diff 0 — the outlook is composed AFTER the decision and read by nothing (varying its
  exclusive inputs changes no election);
* the journal projection round-trips, is provenance (digest-stable), refuses impossible values;
* the durable trough is a monotone MIN (idempotent, never rewinds on recovery).
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from auto_trade.position.journal import (
    _PROVENANCE_KEYS,
    _SPARSE_KEYS,
    decision_record_digest,
    deserialize_decision_record,
    serialize_decision_record,
)
from auto_trade.position.outlook import (
    OUTLOOK_AXIS_WEIGHTS,
    PositionOutlook,
    compose_position_outlook,
)

_NO_AXES = dict(
    stage=None,
    signal_health=None,
    hold_full_health=None,
    favorable_r=None,
    max_favorable_r=None,
    proof_r=None,
    giveback_cap_r=None,
    birth_regime=None,
    current_regime=None,
    barrier_room_ok=False,
    barrier_room_unjudged=False,
    continuation_caution=False,
    forward_barrier=False,  # the fail-closed _NO_STRUCTURE shape = structure MISSING (axis drops)
    barrier_room_atr=None,
    min_room_atr=None,
    flow_alignment=None,
    approach_predicts=None,
    approach_thesis_aligned=None,
    bell_tick=False,
    prior_revision=None,
)


def _compose(**overrides) -> PositionOutlook:
    kwargs = dict(_NO_AXES)
    kwargs.update(overrides)
    return compose_position_outlook(**kwargs)


# ── §6.2 axis arithmetic ──────────────────────────────────────────────────────────────────────────


def test_a_fully_conforming_picture_scores_plus_one() -> None:
    outlook = _compose(
        stage="trend_alive",
        signal_health=0.9,
        hold_full_health=0.45,        # health/full = 2.0 -> c_thesis clamps to +1
        favorable_r=1.2,
        max_favorable_r=1.2,          # giveback 0 -> c_giveback +1
        proof_r=0.6,                  # peak/proof = 2 -> c_progress clamps to +1
        giveback_cap_r=0.5,
        birth_regime="trend",
        current_regime="trend",       # c_regime +1
        barrier_room_ok=True,
        barrier_room_unjudged=False,
        continuation_caution=False,   # c_structure +1
        flow_alignment=1.0,           # c_flow +1
        approach_predicts="hold",
        approach_thesis_aligned=True,  # c_approach +1
        bell_tick=True,
    )

    assert outlook.reason == "composed"
    assert outlook.conformance == pytest.approx(1.0)
    assert outlook.drift == pytest.approx(0.0)
    assert dict((n, c) for n, c, _ in outlook.axes) == {
        "thesis": 1.0, "giveback": 1.0, "approach": 1.0, "progress": 1.0,
        "structure": 1.0, "regime": 1.0, "flow": 1.0,
    }


def test_the_weighted_mean_renormalizes_over_present_axes_only() -> None:
    # Only giveback (1.0, fully spent -> -1) and structure (0.6, clear -> +1) present:
    # conformance = (-1·1.0 + 1·0.6) / 1.6 = -0.25. A 0-diluting implementation gives a
    # different number for every added missing axis — this pins the renormalization.
    outlook = _compose(
        favorable_r=0.0,
        max_favorable_r=0.5,
        giveback_cap_r=0.5,           # drift = 1.0 -> c_giveback = -1
        barrier_room_ok=True,
        barrier_room_unjudged=False,
    )

    assert outlook.conformance == pytest.approx((-1.0 + 0.6) / 1.6)
    assert {n for n, _, _ in outlook.axes} == {"giveback", "structure"}


def test_every_axis_missing_composes_no_evidence_zero() -> None:
    # The fail-closed _NO_STRUCTURE shape (flat/unusable book/no candle) is MISSINGNESS, not a
    # measured-tight verdict — a book outage must not poison conformance to -1 (자가캐치 lock).
    all_missing = _compose()
    assert all_missing.axes == ()
    assert all_missing.conformance == 0.0
    assert all_missing.reason == "no_evidence"

    unjudged = _compose(barrier_room_unjudged=True)
    assert unjudged.axes == (("structure", 0.0, OUTLOOK_AXIS_WEIGHTS["structure"]),)
    assert unjudged.reason == "composed"


def test_the_outlook_reports_how_many_axes_composed_it() -> None:
    """Evidence COVERAGE (conviction.n_groups 미러): +1.0 off ONE axis is not +1.0 off SEVEN.

    ``conformance`` is a present-only weighted mean, so the scalar alone cannot tell a
    seven-axis reading from a one-axis one. ``n_groups`` is that count, and it is validated to
    equal ``len(axes)`` so a hand-built outlook can never claim coverage it does not carry.
    """
    seven = _compose(
        signal_health=0.9, hold_full_health=0.45,
        favorable_r=1.2, max_favorable_r=1.2, proof_r=0.6, giveback_cap_r=0.5,
        birth_regime="trend", current_regime="trend",
        barrier_room_ok=True, flow_alignment=1.0,
        approach_predicts="hold", approach_thesis_aligned=True, bell_tick=True,
    )
    one = _compose(barrier_room_unjudged=True)
    none_present = _compose()

    assert seven.n_groups == len(seven.axes) == 7
    assert one.n_groups == 1
    assert none_present.n_groups == 0 and none_present.reason == "no_evidence"
    # Same conformance, different standing — the count is the only thing that separates them.
    assert seven.conformance == pytest.approx(1.0)
    assert _compose(
        barrier_room_ok=True, barrier_room_unjudged=False
    ).conformance == pytest.approx(1.0)

    with pytest.raises(ValueError, match="n_groups must equal"):
        dataclasses.replace(one, n_groups=5)
    with pytest.raises(ValueError, match="n_groups must be a non-negative integer"):
        PositionOutlook(
            stage=None, conformance=0.0, alignment=None, drift=None, room=None,
            revision=0, reason="no_evidence", axes=(), n_groups=-1,
        )


def test_the_approach_axis_uses_the_cohort_weight_only_on_a_bell_tick() -> None:
    # §6.2: the 69~82% discrimination was measured on LEVEL-TOUCH events. Off-bell ticks demote
    # the axis to 0.4 (측정 환경 밖에서 실측 가중을 쓰지 않는다, §3-G).
    on_bell = _compose(approach_predicts="break", approach_thesis_aligned=False,
                       bell_tick=True)
    off_bell = _compose(approach_predicts="break", approach_thesis_aligned=False,
                        bell_tick=False)

    assert dict((n, w) for n, _, w in on_bell.axes)["approach"] == 1.0
    assert dict((n, w) for n, _, w in off_bell.axes)["approach"] == 0.4
    assert dict((n, c) for n, c, _ in on_bell.axes)["approach"] == -1.0


def test_structure_axis_three_states() -> None:
    unjudged = _compose(barrier_room_unjudged=True)
    clear = _compose(barrier_room_ok=True)
    # producer invariant: caution = (forward barrier found ∧ NOT room_ok) — a room_ok+caution
    # combination is unreachable (수제 픽스처 착시 방지, 검수 S3).
    tight = _compose(forward_barrier=True, barrier_room_ok=False,
                     continuation_caution=True)

    assert dict((n, c) for n, c, _ in unjudged.axes)["structure"] == 0.0
    assert dict((n, c) for n, c, _ in clear.axes)["structure"] == 1.0
    assert dict((n, c) for n, c, _ in tight.axes)["structure"] == -1.0


def test_room_is_the_gates_own_numerator_over_its_floor() -> None:
    # room = barrier_room_atr / min_room_atr — the producer's OWN (mid − mark)/atr yardstick, so
    # room >= 1.0 <=> the boolean gate's room condition (검수 S2 봉합: an edge-based re-derivation
    # here was systematically tighter by the band half-width).
    assert _compose(barrier_room_atr=2.0, min_room_atr=1.0).room == pytest.approx(2.0)
    assert _compose(barrier_room_atr=0.5, min_room_atr=1.0).room == pytest.approx(0.5)
    assert _compose(barrier_room_atr=None, min_room_atr=1.0).room is None
    assert _compose(barrier_room_atr=2.0, min_room_atr=0.0).room is None


def test_replay_determinism_and_revision_monotone() -> None:
    kwargs = dict(
        signal_health=0.4, hold_full_health=0.6, favorable_r=0.3, max_favorable_r=0.8,
        proof_r=0.75, giveback_cap_r=0.5, birth_regime="trend", current_regime="transition",
        flow_alignment=-1.0, approach_predicts="hold", approach_thesis_aligned=False,
        bell_tick=True, prior_revision=6,
    )
    outlooks = {_compose(**kwargs) for _ in range(100)}

    assert len(outlooks) == 1  # frozen + hashable + identical: replay-deterministic
    only = next(iter(outlooks))
    assert only.revision == 7
    assert _compose(**{**kwargs, "prior_revision": None}).revision == 0


# ── journal projection ────────────────────────────────────────────────────────────────────────────


def _journal_record(outlook=None):
    from tests.auto_trade.position.test_signal_flow_census import _position, _record

    return _record(_position(), outlook=outlook) if outlook is not None else _record(_position())


def _outlook(**overrides) -> PositionOutlook:
    base = dict(stage="trend_alive", conformance=0.25, alignment=None, drift=0.1,
                room=None, revision=3, reason="composed")
    base.update(overrides)
    return PositionOutlook(**base)


def test_the_outlook_journals_three_provenance_keys_and_round_trips() -> None:
    for key in ("outlook_stage", "outlook_conformance", "outlook_revision"):
        assert key in _SPARSE_KEYS
        assert key in _PROVENANCE_KEYS

    entry = _journal_record(_outlook())
    payload = json.loads(serialize_decision_record(entry))

    assert payload["outlook_stage"] == "trend_alive"
    assert payload["outlook_conformance"] == 0.25
    assert payload["outlook_revision"] == 3
    assert deserialize_decision_record(serialize_decision_record(entry)) == entry
    assert decision_record_digest(entry) == decision_record_digest(_journal_record())


def test_impossible_outlook_journal_values_are_refused() -> None:
    entry = _journal_record(_outlook())

    with pytest.raises(ValueError, match="set together"):
        dataclasses.replace(entry, outlook_revision=None)
    with pytest.raises(ValueError, match="outlook_conformance"):
        dataclasses.replace(entry, outlook_conformance=1.5)
    with pytest.raises(ValueError, match="outlook_revision"):
        dataclasses.replace(entry, outlook_revision=-1)
    bare = _journal_record()
    with pytest.raises(ValueError, match="requires the composed outlook"):
        dataclasses.replace(bare, outlook_stage="trend_alive")


# ── durable trough ────────────────────────────────────────────────────────────────────────────────


def test_the_conformance_trough_is_a_monotone_min(tmp_path) -> None:
    from auto_trade.storage.effect_store import SqliteEffectStore

    store = SqliteEffectStore(tmp_path / "trough.sqlite3", shadow_fee_rate=0.0)
    connection = store._connect()
    try:
        connection.execute(
            """
            INSERT INTO shadow_account_positions
                (position_id, symbol, side, quantity, average_entry_price, position_version)
            VALUES ('p1', 'BTCUSDT', 'long', 1.0, 100.0, 1)
            """
        )
        connection.commit()
    finally:
        connection.close()

    def trough():
        connection = store._connect()
        try:
            row = connection.execute(
                "SELECT conformance_trough FROM shadow_account_positions WHERE position_id='p1'"
            ).fetchone()
            return row[0]
        finally:
            connection.close()

    assert trough() is None                       # NULL until the first fold
    store.note_conformance_trough("p1", 0.4)
    assert trough() == pytest.approx(0.4)         # seeds
    store.note_conformance_trough("p1", -0.3)
    assert trough() == pytest.approx(-0.3)        # deepens
    store.note_conformance_trough("p1", 0.9)
    assert trough() == pytest.approx(-0.3)        # recovery NEVER rewinds (§6.3)
    store.note_conformance_trough("p1", -0.3)
    assert trough() == pytest.approx(-0.3)        # idempotent
    with pytest.raises(ValueError):
        store.note_conformance_trough("p1", 1.5)


# ── 거동 diff 0 + charter gate (service level) ────────────────────────────────────────────────────


def _service_plan(*, charter, prior_revision):
    from datetime import datetime, timezone

    from auto_trade.position.service import run_manage_tick
    from tests.auto_trade.app.test_manage_signal_flow import _charter, _frame
    from tests.auto_trade.position.test_service import _CONFIG, _NEUTRAL, _TTL, _level_book

    frame = _frame(charter=_charter() if charter else None)
    return run_manage_tick(
        frame,
        candles=(),
        level_book=_level_book(),
        conviction=_NEUTRAL,
        config=_CONFIG,
        now=datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc),
        directive_ttl_sec=_TTL,
        favorable_r=0.2,
        max_favorable_r=0.5,
        has_unknown_orders=False,
        outlook_prior_revision=prior_revision,
    )


def test_the_outlook_shapes_no_decision_and_requires_a_charter() -> None:
    # 거동 diff 0 lock: the outlook's EXCLUSIVE input (prior_revision) varies; every decision
    # surface must be identical — only the outlook itself differs. And no charter -> no outlook
    # (conformance is charter-relative, ②가 ③의 선행조건).
    a = _service_plan(charter=True, prior_revision=None)
    b = _service_plan(charter=True, prior_revision=41)

    assert a.outlook is not None and b.outlook is not None
    assert (a.outlook.revision, b.outlook.revision) == (0, 42)
    assert a.decision.decision_id == b.decision.decision_id
    assert a.decision.situation == b.decision.situation
    assert a.decision.action == b.decision.action
    assert a.directive == b.directive
    assert a.add_intent == b.add_intent
    assert a.reason == b.reason
    assert a.outlook.reason == "composed"

    bare = _service_plan(charter=False, prior_revision=None)
    assert bare.outlook is None
    assert bare.decision.situation == a.decision.situation


def test_the_producer_room_numerator_is_the_gates_own() -> None:
    # barrier_room_atr must be the SAME (mid − mark)/atr yardstick the boolean gate divides by its
    # floor — one SSOT (검수 S2: an edge-based re-derivation was systematically tighter by the band
    # half-width, and inverted inside the band). Lock: ratio >= floor <=> barrier_room_ok.
    from tests.auto_trade.position.test_barrier_facts import (
        CFG,
        _bar,
        _book,
        _flat,
        _hvn_resistance,
        _long_frame,
    )
    from auto_trade.position.barrier_facts import pyramid_structure_reads

    book = _book(
        resistances=(
            _hvn_resistance(110.0, 112.0, 114.0),
            _hvn_resistance(116.0, 118.0, 120.0),
        )
    )
    candles = _flat(15) + (_bar(low=108.0, high=114.0, close=113.0),)

    reads = pyramid_structure_reads(_long_frame(113.0), book, candles, config=CFG)

    from auto_trade.market_data.indicators import wilder_atr

    assert reads.forward_barrier is True
    assert reads.barrier_room_atr is not None
    # The numerator is the gate's own: (next barrier MID − mark) / the SAME wilder ATR — recomputed
    # here from the identical SSOT, not a hand constant (mid 118, mark 113).
    atr = wilder_atr(candles, CFG.atr_period)
    assert reads.barrier_room_atr == pytest.approx((118.0 - 113.0) / atr)
    assert (reads.barrier_room_atr >= CFG.continuation_min_room_atr) == reads.barrier_room_ok


# ── S10 — the degree judge ────────────────────────────────────────────────────────────────────────


def test_s10_degree_judgment_swaps_the_judge_only_where_a_picture_exists() -> None:
    from auto_trade.position.service import _degree_judgment

    composed = _outlook(conformance=0.3)
    negative = _outlook(conformance=-0.3)
    breakeven = _outlook(conformance=0.0)
    no_evidence = _outlook(conformance=0.0, reason="no_evidence")

    # A composed picture judges — regardless of what conviction would have said.
    assert _degree_judgment(composed, False) == (0.3, True)
    assert _degree_judgment(negative, True) == (-0.3, False)
    # conformance >= 0.0 mirrors the boolean it replaced (is_alive = delta >= 0).
    assert _degree_judgment(breakeven, False) == (0.0, True)
    # No picture -> the conviction boolean fallback, degree None (fraction falls back to delta).
    assert _degree_judgment(no_evidence, True) == (None, True)
    assert _degree_judgment(no_evidence, False) == (None, False)
    assert _degree_judgment(None, True) == (None, True)
    assert _degree_judgment(None, False) == (None, False)


def test_s10_p0_p1_elections_never_read_the_degree() -> None:
    # P0/P1 무영향 lock (§6.4 — "outlook·signalflow·charter 는 입력조차 되지 않는다"): a kill-exit
    # tick elects the same P0 flatten under a deeply NEGATIVE composed picture as under none —
    # the degree can soften P2/P3 alternates only, never a hard band.
    from datetime import datetime, timezone

    from auto_trade.position.service import run_manage_tick
    from tests.auto_trade.app.test_manage_signal_flow import _charter, _frame
    from tests.auto_trade.position.test_service import _CONFIG, _NEUTRAL, _TTL, _level_book

    def plan(charter):
        frame = _frame(charter=_charter() if charter else None)
        frame = type(frame)(**{**frame.__dict__, "kill_exit_required": True})
        return run_manage_tick(
            frame,
            candles=(),
            level_book=_level_book(),
            conviction=_NEUTRAL,
            config=_CONFIG,
            now=datetime(2026, 7, 27, 12, 0, tzinfo=timezone.utc),
            directive_ttl_sec=_TTL,
            favorable_r=-0.9,       # a deep loser -> conformance well below 0
            max_favorable_r=-0.9,
            has_unknown_orders=False,
        )

    chartered, bare = plan(True), plan(False)
    assert chartered.decision.situation == bare.decision.situation
    assert chartered.decision.action == bare.decision.action
    assert chartered.decision.action.value == "protect_or_exit"  # the P0 kill-exit election


def test_s10_wiring_is_source_locked() -> None:
    # 검수 H (뮤테이션 실효): deleting the conformance/fraction wiring must fail loudly — the
    # same source-lock pattern as test_the_write_half_never_runs_before_execution.
    import inspect

    from auto_trade.position import service

    body = inspect.getsource(service.run_manage_tick)
    assert "conformance=manage_degree" in body                      # P5 blend input
    assert "manage_degree if manage_degree is not None else conviction.delta" in body  # P3 fraction
    assert "risk_increase_conviction_permits=conviction_permits" in body  # ADD co-judge


def test_s10_conformance_never_makes_an_unevaluable_composite_evaluable() -> None:
    # 검수 D (fail-closed 보존): all four DIRECT reads missing -> None (add fail-closes) even with
    # a perfect picture; with any direct read present, conformance joins the blend as a modifier.
    from auto_trade.position.adds import AddConfig, add_favorability

    cfg = AddConfig()
    assert add_favorability(None, None, None, cfg, conformance=1.0) is None
    with_direct = add_favorability(-0.2, None, None, cfg, conformance=1.0)
    assert with_direct == pytest.approx((-0.2 * 1.0 + 1.0 * 0.3) / 1.3)
    # conformance None -> the pre-S10 blend, byte-identical.
    assert add_favorability(-0.2, None, None, cfg) == pytest.approx(-0.2)
