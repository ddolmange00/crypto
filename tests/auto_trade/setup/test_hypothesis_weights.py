"""U6 — bounded log-score updating: lineage dedup, elapsed-time decay, TTL over hysteresis."""
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.market_data.market_view import build_market_evidence_state
from auto_trade.market_data.models import MarketEvidenceItem, Timeframe, timeframe_seconds
from auto_trade.setup.materializer import build_hypothesis_set, closed_setup_source_digest
from auto_trade.setup.models import (
    EvidenceContribution,
    EvidenceWindowGate,
    ScenarioHypothesis,
)
from auto_trade.setup.weights import (
    DECAY_HALF_LIFE_SECONDS,
    DEFAULT_HYPOTHESIS_WEIGHT_CONFIG,
    INDEPENDENT_EVIDENCE_LINEAGES,
    HypothesisWeightConfig,
    closed_setup_window_digest,
    evidence_lineage_violations,
    evidence_source_event_id,
    evidence_window_revision,
    reduce_terminal_hypotheses,
    snapshot_closed_bar_event_ids,
    update_hypothesis_weights,
)
from tests.auto_trade.market_data.test_market_evidence import NOW, snapshot
from tests.auto_trade.setup.test_hypothesis_set import market, opinions

CONFIG = DEFAULT_HYPOTHESIS_WEIGHT_CONFIG
#: A half-life long enough that decay is invisible over a test's minutes — lets a test pin an exact
#: log-score without re-deriving the production half-lives.
FROZEN_HALF_LIFE = 1e12


def built(decision_at=NOW):
    return build_hypothesis_set(market(), opinions(), previous=(), decision_at=decision_at)


def quiet():
    """A causal market state carrying no usable evidence — isolates the churn machine."""
    return replace(market(), items=())


def seeded(hypothesis, score, *, at=NOW):
    return replace(hypothesis, evidence_ledger=(EvidenceContribution(
        cluster_id="seed", source_event_id="seed", window_revision="seed@0",
        contribution=score, half_life_seconds=FROZEN_HALF_LIFE, at=at),))


def widened_snapshot():
    """The SAME recent bars with older history prepended — what a longer lookback later looks like."""
    snap = snapshot()
    candles = {}
    for timeframe, bars in snap.candles.items():
        step = timedelta(seconds=timeframe_seconds(timeframe))
        head = bars[0]
        older = replace(head, open_time=head.open_time - step, close_time=head.close_time - step)
        candles[timeframe] = (older,) + tuple(bars)
    return replace(snap, candles=candles)


# ---------------------------------------------------------------------------------------------
# only new information moves a score
# ---------------------------------------------------------------------------------------------


def test_repeating_an_identical_poll_changes_nothing_at_all():
    once = update_hypothesis_weights(built(), market(), now=NOW)
    twice = update_hypothesis_weights(once, market(), now=NOW)
    assert twice == once
    assert [len(item.evidence_ledger) for item in twice] == [len(item.evidence_ledger) for item in once]


def test_repolling_the_same_window_later_only_decays_and_never_re_confirms():
    first = update_hypothesis_weights(built(), market(), now=NOW)
    later = update_hypothesis_weights(first, market(), now=NOW + timedelta(seconds=45))
    assert [len(item.evidence_ledger) for item in later] == [len(item.evidence_ledger) for item in first]
    assert [item.evidence_ledger for item in later] == [item.evidence_ledger for item in first]
    # Same evidence, more elapsed time: every score moved strictly TOWARD zero.
    for before, after in zip(first, later):
        assert abs(after.log_score) < abs(before.log_score)


def test_two_derivations_of_one_source_event_contribute_once():
    state = market()
    flow = next(item for item in state.items if item.group == "perp_taker_flow")
    # A second reduction of the SAME taker prints over the SAME window (CVD next to taker ratio).
    twin = replace(flow, ref_id="cvd:15m:" + flow.raw_digest, group="cvd", strength=0.5)
    doubled = replace(state, items=state.items + (twin,))
    plain = update_hypothesis_weights(built(), state, now=NOW)
    both = update_hypothesis_weights(built(), doubled, now=NOW)
    assert [item.log_score for item in both] == [item.log_score for item in plain]
    assert [len(item.evidence_ledger) for item in both] == [len(item.evidence_ledger) for item in plain]
    clusters = {entry.cluster_id for item in both for entry in item.evidence_ledger}
    assert clusters == {"price_structure", "order_flow"}
    assert all(len([entry for entry in item.evidence_ledger if entry.cluster_id == "order_flow"]) == 1
               for item in both)
    # The cluster speaks ONCE with its strongest voice — it does not SUM its own re-expressions.
    louder = replace(twin, strength=1.0)
    with_both = update_hypothesis_weights(built(), replace(state, items=state.items + (louder,)), now=NOW)
    twin_only = replace(state, items=tuple(item for item in state.items
                                           if item.group != "perp_taker_flow") + (louder,))
    assert [item.log_score for item in with_both] == [
        item.log_score for item in update_hypothesis_weights(built(), twin_only, now=NOW)]


def test_evidence_in_a_different_cluster_is_not_deduped_away():
    state = market()
    structure = next(item for item in state.items if item.timeframe == "4h")
    extra = replace(structure, ref_id="positioning:4h:" + structure.raw_digest,
                    group="positioning_sentiment", strength=0.5)
    updated = update_hypothesis_weights(built(), replace(state, items=state.items + (extra,)), now=NOW)
    assert all("positioning_sentiment" in {entry.cluster_id for entry in item.evidence_ledger}
               for item in updated)


# ---------------------------------------------------------------------------------------------
# decay is elapsed time, never poll count
# ---------------------------------------------------------------------------------------------


def test_decay_depends_on_elapsed_time_not_on_how_often_we_polled():
    # TTL is a separate axis and would close every hypothesis at NOW+5m; hold it open so the only
    # thing moving across the two schedules is elapsed-time decay.
    open_ttl = tuple(replace(item, expires_at=NOW + timedelta(days=1)) for item in built())
    start = update_hypothesis_weights(open_ttl, market(), now=NOW)
    horizon = NOW + timedelta(hours=2)
    single = update_hypothesis_weights(start, quiet(), now=horizon)
    many = start
    for step in range(1, 9):
        many = update_hypothesis_weights(many, quiet(), now=NOW + timedelta(minutes=15 * step))
    assert [item.log_score for item in many] == [item.log_score for item in single]


def test_a_score_never_leaves_the_shared_scale():
    tiny = HypothesisWeightConfig(log_score_limit=0.05, per_window_cap=0.05, per_update_cap=0.05)
    updated = update_hypothesis_weights(built(), market(), now=NOW, config=tiny)
    assert all(abs(item.log_score) <= tiny.log_score_limit for item in updated)
    assert any(abs(item.log_score) == tiny.log_score_limit for item in updated)


def test_one_update_cannot_add_more_than_the_per_update_cap():
    capped = HypothesisWeightConfig(per_update_cap=0.2, per_window_cap=0.2)
    updated = update_hypothesis_weights(built(), market(), now=NOW, config=capped)
    for item in updated:
        added = sum(entry.contribution for entry in item.evidence_ledger)
        assert abs(added) <= capped.per_update_cap + 1e-9
    assert any(abs(sum(entry.contribution for entry in item.evidence_ledger)) == pytest.approx(0.2)
               for item in updated)


# ---------------------------------------------------------------------------------------------
# TTL / structure beat hysteresis
# ---------------------------------------------------------------------------------------------


def test_ttl_expiry_beats_a_high_score_and_a_long_dwell():
    settled = update_hypothesis_weights(built(), market(), now=NOW)
    settled = update_hypothesis_weights(settled, market(), now=NOW + timedelta(seconds=45))
    top = next(item for item in settled if item.status == "active")
    loud = tuple(seeded(item, 2.9) if item.hypothesis_id == top.hypothesis_id else item
                 for item in settled)
    expired_at = NOW + timedelta(minutes=6)  # every detection TTL is NOW + 5m
    after = update_hypothesis_weights(loud, replace(market(), as_of=expired_at), now=expired_at)
    assert {item.status for item in after} == {"expired"}
    assert all(item.closed_at == expired_at and item.last_change_reason == "ttl_expired"
               for item in after)
    assert all(item.evidence_share is None and item.top_hypothesis_id is None for item in after)


def test_structural_invalidation_closes_a_hypothesis_regardless_of_score():
    settled = update_hypothesis_weights(built(), market(), now=NOW)
    target = settled[0]
    struck = tuple(replace(seeded(item, 2.9), state="invalid") if item is target else item
                   for item in settled)
    after = update_hypothesis_weights(struck, market(), now=NOW + timedelta(seconds=45))
    closed = next(item for item in after if item.hypothesis_id == target.hypothesis_id)
    assert closed.status == "invalidated"
    assert closed.last_change_reason == "structurally_invalidated"
    assert closed.top_hypothesis_id is None


def test_a_closed_hypothesis_is_never_touched_again():
    expired_at = NOW + timedelta(minutes=6)
    closed = update_hypothesis_weights(update_hypothesis_weights(built(), market(), now=NOW),
                                       replace(market(), as_of=expired_at), now=expired_at)
    again = update_hypothesis_weights(closed, replace(market(), as_of=expired_at),
                                      now=expired_at + timedelta(minutes=30))
    assert again == closed


# ---------------------------------------------------------------------------------------------
# churn control
# ---------------------------------------------------------------------------------------------


def test_a_fresh_top_needs_a_second_confirming_cycle():
    first = update_hypothesis_weights(built(), market(), now=NOW)
    assert all(item.status == "candidate" for item in first)
    assert all(item.top_hypothesis_id is None for item in first)
    assert all(item.last_change_reason == "awaiting_confirmation" for item in first)
    second = update_hypothesis_weights(first, market(), now=NOW + timedelta(seconds=45))
    top = next(item for item in second if item.status == "active")
    assert all(item.top_hypothesis_id == top.hypothesis_id for item in second)


def test_incumbent_survives_a_small_challenger_and_yields_to_a_large_one_after_dwell():
    start = tuple(sorted(built(), key=lambda item: item.hypothesis_id))
    incumbent_id, challenger_id = start[0].hypothesis_id, start[1].hypothesis_id

    def scores(current, incumbent, challenger):
        return tuple(seeded(item, incumbent) if item.hypothesis_id == incumbent_id
                     else seeded(item, challenger) if item.hypothesis_id == challenger_id
                     else seeded(item, 0.0) for item in current)

    clock = NOW
    state = update_hypothesis_weights(scores(start, 0.60, 0.10), quiet(), now=clock)
    clock += timedelta(seconds=45)
    state = update_hypothesis_weights(state, quiet(), now=clock)
    assert state[0].top_hypothesis_id == incumbent_id

    # +0.10 is inside the 0.15 margin: the incumbent keeps the top and nothing enters transition.
    clock += timedelta(seconds=45)
    state = update_hypothesis_weights(scores(state, 0.60, 0.70), quiet(), now=clock)
    assert state[0].top_hypothesis_id == incumbent_id
    assert state[0].last_change_reason == "challenger_below_margin"
    assert {item.status for item in state} == {"active", "candidate"}

    # +0.20 clears the margin but cannot take the top on its first cycle.
    clock += timedelta(seconds=45)
    state = update_hypothesis_weights(scores(state, 0.60, 0.80), quiet(), now=clock)
    challenger = next(item for item in state if item.hypothesis_id == challenger_id)
    assert challenger.status == "transition" and challenger.dwell_cycles == 1
    assert state[0].top_hypothesis_id == incumbent_id
    assert state[0].last_change_reason == "challenger_awaiting_confirmation"

    # The second confirming cycle promotes it.
    clock += timedelta(seconds=45)
    state = update_hypothesis_weights(scores(state, 0.60, 0.80), quiet(), now=clock)
    assert state[0].top_hypothesis_id == challenger_id
    assert state[0].last_change_reason == "challenger_promoted"
    promoted = next(item for item in state if item.hypothesis_id == challenger_id)
    demoted = next(item for item in state if item.hypothesis_id == incumbent_id)
    assert (promoted.status, promoted.dwell_cycles) == ("active", 1)
    assert (demoted.status, demoted.dwell_cycles) == ("candidate", 1)


def test_only_one_hypothesis_can_hold_the_top():
    settled = update_hypothesis_weights(built(), market(), now=NOW)
    settled = update_hypothesis_weights(settled, market(), now=NOW + timedelta(seconds=45))
    assert len([item for item in settled if item.status == "active"]) == 1
    # A set that arrives claiming two tops (a legacy row, a hand-built set) is normalised.
    forged = tuple(replace(item, status="active") for item in settled)
    fixed = update_hypothesis_weights(forged, market(), now=NOW + timedelta(seconds=90))
    actives = [item for item in fixed if item.status == "active"]
    assert len(actives) == 1 and actives[0].hypothesis_id == fixed[0].top_hypothesis_id


def test_dwell_counts_decision_cycles_and_saturates():
    state = update_hypothesis_weights(built(), market(), now=NOW)
    assert {item.dwell_cycles for item in state} == {1}
    repeat = update_hypothesis_weights(state, market(), now=NOW)
    assert {item.dwell_cycles for item in repeat} == {1}
    clock = NOW
    for _ in range(5):
        clock += timedelta(seconds=45)
        state = update_hypothesis_weights(state, market(), now=clock)
    assert max(item.dwell_cycles for item in state) == CONFIG.dwell_cap


# ---------------------------------------------------------------------------------------------
# display contract
# ---------------------------------------------------------------------------------------------


def test_evidence_share_is_a_display_share_and_says_it_is_not_a_probability():
    updated = update_hypothesis_weights(built(), market(), now=NOW)
    assert all(item.not_probability is True for item in updated)
    shares = [item.evidence_share for item in updated if item.evidence_share is not None]
    assert shares and sum(shares) == pytest.approx(1)
    # A hypothesis the evidence argues AGAINST gets no share, yet is still carried and still has a
    # (negative) score — a probability simplex could not express that.
    negative = [item for item in updated if item.log_score < 0]
    assert negative and all(item.evidence_share == 0 for item in negative)
    assert all(-CONFIG.log_score_limit <= item.log_score <= CONFIG.log_score_limit for item in updated)


def test_the_set_payload_exposes_the_desk_keys():
    updated = update_hypothesis_weights(built(), market(), now=NOW)
    payload = updated[0].payload()
    assert {"log_score", "evidence_share", "not_probability", "top_hypothesis_id", "dwell_cycles",
            "status", "last_change_reason", "evidence_ledger", "last_update_at", "closed_at",
            "weight_policy_version"} <= set(payload)
    assert payload["weight_policy_version"] == CONFIG.policy_version
    assert {"cluster_id", "source_event_id", "window_revision", "contribution", "at"} <= set(
        payload["evidence_ledger"][0])
    assert ScenarioHypothesis.from_payload(payload) == updated[0]


def test_the_contract_ceiling_rejects_an_unbounded_score():
    sample = update_hypothesis_weights(built(), market(), now=NOW)[0]
    with pytest.raises(ValueError, match="log_score"):
        replace(sample, log_score=7.0)
    with pytest.raises(ValueError, match="never probabilities"):
        replace(sample, not_probability=False)
    with pytest.raises(ValueError, match="log_score_limit exceeds"):
        HypothesisWeightConfig(log_score_limit=99.0)


# ---------------------------------------------------------------------------------------------
# digest hygiene — widening the fetched window is not new information
# ---------------------------------------------------------------------------------------------


def test_widening_the_fetched_window_is_not_a_new_source_event():
    narrow = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    wide = build_market_evidence_state(widened_snapshot(), None, decision_at=NOW)
    # The hazard is real: every evidence ref_id is a hash of the WHOLE fetched window.
    assert {item.ref_id for item in narrow.items} != {item.ref_id for item in wide.items}
    assert closed_setup_source_digest(narrow, decision_at=NOW) != closed_setup_source_digest(
        wide, decision_at=NOW)
    # The window revision names only the terminal closed bar, so it is width-invariant.
    assert sorted(evidence_window_revision(item) for item in narrow.items) == sorted(
        evidence_window_revision(item) for item in wide.items)
    assert closed_setup_window_digest(narrow, decision_at=NOW) == closed_setup_window_digest(
        wide, decision_at=NOW)
    assert dict(snapshot_closed_bar_event_ids(snapshot())) == dict(
        snapshot_closed_bar_event_ids(widened_snapshot()))


def test_the_declared_bar_event_id_and_the_expiry_derived_one_agree():
    state = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    declared = snapshot_closed_bar_event_ids(snapshot())
    for item in state.items:
        assert evidence_window_revision(item) == evidence_window_revision(item, declared)


def test_widening_adds_no_evidence_and_regenerates_no_episode():
    narrow = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    wide = build_market_evidence_state(widened_snapshot(), None, decision_at=NOW)
    born = build_hypothesis_set(narrow, opinions(), previous=(), decision_at=NOW)
    scored = update_hypothesis_weights(born, narrow, now=NOW,
                                       closed_bar_event_ids=snapshot_closed_bar_event_ids(snapshot()))
    later = NOW + timedelta(seconds=45)
    rescored = update_hypothesis_weights(scored, wide, now=later,
                                         closed_bar_event_ids=snapshot_closed_bar_event_ids(widened_snapshot()))
    assert [item.evidence_ledger for item in rescored] == [item.evidence_ledger for item in scored]

    gone_at = NOW + timedelta(minutes=6)
    gone = build_hypothesis_set(narrow, opinions(), previous=born, decision_at=gone_at)
    assert {item.state for item in gone} == {"expired"}
    revived = build_hypothesis_set(replace(wide, as_of=gone_at), opinions(),
                                   previous=gone, decision_at=gone_at)
    assert {item.hypothesis_id for item in revived} == {item.hypothesis_id for item in gone}
    assert {item.state for item in revived} == {"expired"}


def test_a_reborn_hypothesis_gets_a_new_id_and_an_empty_ledger():
    born = update_hypothesis_weights(built(), market(), now=NOW)
    assert all(item.evidence_ledger for item in born)
    decision = NOW + timedelta(minutes=10)
    gone = build_hypothesis_set(replace(market(), as_of=decision), (), previous=born,
                                decision_at=decision)
    assert {item.state for item in gone} == {"expired"}
    fresh = tuple(replace(item, opinion_id=item.opinion_id + "-next", detections=tuple(
        replace(detection, observed_at=decision, expires_at=decision + timedelta(minutes=5))
        for detection in item.detections)) for item in opinions())
    # A genuinely new closed setup bar: the setup window's terminal bar advances by one bar.
    next_state = replace(market(), as_of=decision, items=tuple(
        replace(item, available_at=decision, expires_at=item.expires_at + timedelta(minutes=15),
                ref_id="trend:15m:next", raw_digest="next")
        if item.role == "setup" and item.group == "price_structure" else replace(item, available_at=decision)
        for item in market().items))
    reborn = build_hypothesis_set(next_state, fresh, previous=gone, decision_at=decision)
    assert not ({item.hypothesis_id for item in reborn} & {item.hypothesis_id for item in gone})
    assert all(item.evidence_ledger == () and item.log_score == 0.0 for item in reborn)
    assert {item.declaration_key for item in reborn} == {item.declaration_key for item in gone}


# ---------------------------------------------------------------------------------------------
# durability / PIT
# ---------------------------------------------------------------------------------------------


def test_log_score_state_round_trips_and_stays_invisible_before_its_cutoff(tmp_path):
    path = tmp_path / "scenario.db"
    visible_at = NOW + timedelta(seconds=1)
    clock = [visible_at]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    scored = update_hypothesis_weights(built(), market(), now=NOW,
                                       closed_bar_event_ids=snapshot_closed_bar_event_ids(snapshot()))
    assert store.record_hypotheses("BTCUSDT", scored, as_of=NOW)
    # Written at NOW but knowable only from `visible_at`: a decision AT NOW cannot see it.
    assert not store.read_hypotheses("BTCUSDT", as_of=NOW)
    store.close()

    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    restored = store.read_hypotheses("BTCUSDT", as_of=visible_at)
    assert restored == scored
    assert all(item.evidence_ledger and item.weight_policy_version == CONFIG.policy_version
               for item in restored)
    # Re-polling the same window after a restart is still not new information.
    assert update_hypothesis_weights(restored, market(), now=NOW) == restored
    assert not store.record_hypotheses("BTCUSDT", restored, as_of=visible_at, previous=restored)
    store.close()


def test_decay_alone_does_not_mint_a_durable_revision(tmp_path):
    """A belief that only aged is not a new belief — otherwise every 45 s tick writes a row."""
    path = tmp_path / "scenario.db"
    store = SqliteScenarioStore(path, knowledge_clock=lambda: NOW)
    # TTL is a separate axis here; hold it open so only decay and churn can move.
    state = update_hypothesis_weights(
        tuple(replace(item, expires_at=NOW + timedelta(days=1)) for item in built()),
        market(), now=NOW)
    assert store.record_hypotheses("BTCUSDT", state, as_of=NOW)
    clock = NOW
    # Settling the churn machine (confirming the top, saturating dwell) IS a real change.
    for _ in range(3):
        clock += timedelta(seconds=45)
        previous, state = state, update_hypothesis_weights(state, market(), now=clock)
        store.record_hypotheses("BTCUSDT", state, as_of=clock, previous=previous)
    with sqlite3.connect(path) as connection:
        settled = connection.execute("SELECT COUNT(*) FROM hypothesis_sets").fetchone()[0]

    for _ in range(8):
        clock += timedelta(seconds=45)
        previous, state = state, update_hypothesis_weights(state, market(), now=clock)
        assert abs(state[0].log_score) < abs(previous[0].log_score)  # it really did decay
        assert not store.record_hypotheses("BTCUSDT", state, as_of=clock, previous=previous)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM hypothesis_sets").fetchone()[0] == settled

    # New information still writes immediately.
    fresh = replace(market(), items=tuple(
        replace(item, expires_at=item.expires_at + timedelta(minutes=15),
                ref_id=item.ref_id + "-next", raw_digest=item.raw_digest + "-next")
        if item.timeframe == "15m" else item for item in market().items))
    previous, state = state, update_hypothesis_weights(state, fresh, now=clock)
    assert store.record_hypotheses("BTCUSDT", state, as_of=clock, previous=previous)
    store.close()


def test_a_legacy_row_without_log_score_state_reads_back_as_defaults():
    legacy = built()[0].payload()
    for key in ("log_score", "last_update_at", "evidence_ledger", "dwell_cycles", "status",
                "evidence_share", "not_probability", "top_hypothesis_id", "last_change_reason",
                "weight_policy_version", "closed_at"):
        legacy.pop(key)
    restored = ScenarioHypothesis.from_payload(legacy)
    assert (restored.log_score, restored.evidence_ledger, restored.status) == (0.0, (), "candidate")
    assert restored.last_update_at is None and restored.not_probability is True
    updated = update_hypothesis_weights((restored,), market(), now=NOW)
    assert updated[0].evidence_ledger and updated[0].last_update_at == NOW


def test_an_unknown_timeframe_still_decays_under_the_default_half_life():
    state = market()
    odd = MarketEvidenceItem("exotic:2h:abc", "cross_asset_macro", "2h", "context", 0.8, "abc",
                             NOW, NOW + timedelta(hours=2), "synthetic")
    updated = update_hypothesis_weights(built(), replace(state, items=state.items + (odd,)), now=NOW)
    entry = next(entry for item in updated for entry in item.evidence_ledger
                 if entry.cluster_id == "cross_asset_macro")
    assert entry.half_life_seconds == CONFIG.default_half_life_seconds
    assert entry.window_revision == "2h@expiry:" + odd.expires_at.isoformat()


# ---------------------------------------------------------------------------------------------
# the REAL scan path: build (membership) then update (belief) — astra review item 11
# ---------------------------------------------------------------------------------------------


def scan_cycle(previous, state, *, at, ids, views=None):
    """Exactly what ``app/scan`` does per tick: re-derive membership, then advance belief."""
    aged = replace(state, as_of=at)
    return update_hypothesis_weights(
        build_hypothesis_set(aged, opinions() if views is None else views,
                             previous=previous, decision_at=at),
        aged, now=at, closed_bar_event_ids=ids)


def test_two_real_scan_cycles_equal_one_continuous_run():
    """A rebuilt membership must not wipe the belief the updater built.

    ``build_hypothesis_set`` mints a FRESH object for an EXISTING episode id every 45 s. While that
    object also carried fresh U6 defaults, the durable ledger, dwell and churn state restarted on
    every tick: the same evidence "confirmed" again instead of decaying, dwell never left 1 and the
    top could never reach its confirming cycle.
    """
    ids = snapshot_closed_bar_event_ids(snapshot())
    later = NOW + timedelta(seconds=45)
    first = update_hypothesis_weights(built(), market(), now=NOW, closed_bar_event_ids=ids)
    through_scan = scan_cycle(first, market(), at=later, ids=ids)
    continuous = update_hypothesis_weights(first, replace(market(), as_of=later), now=later,
                                           closed_bar_event_ids=ids)
    assert through_scan == continuous

    # The three symptoms the review reproduced, pinned individually.
    # (1) Decay, not re-confirmation: the reviewer's 0.454554 was a restart, 0.444549 is one run.
    assert [item.evidence_ledger for item in through_scan] == [item.evidence_ledger for item in first]
    assert {abs(item.log_score) for item in through_scan} == {0.444549}
    assert all(abs(item.log_score) < abs(prior.log_score)
               for item, prior in zip(through_scan, first))
    # (2) Dwell counts cycles instead of sticking at 1.
    assert max(item.dwell_cycles for item in through_scan) == 2
    # (3) The top reaches its confirming cycle.
    top = next(item for item in through_scan if item.status == "active")
    assert all(item.top_hypothesis_id == top.hypothesis_id for item in through_scan)


def test_belief_survives_many_scan_cycles_and_the_top_keeps_holding():
    ids = snapshot_closed_bar_event_ids(snapshot())
    # TTL is the other axis and would close everything at NOW+5m; hold it open so only the
    # build/update pair can move the state.
    long_ttl = tuple(replace(item, detections=tuple(
        replace(detection, expires_at=NOW + timedelta(days=1)) for detection in item.detections))
        for item in opinions())
    state = update_hypothesis_weights(
        build_hypothesis_set(market(), long_ttl, previous=(), decision_at=NOW),
        market(), now=NOW, closed_bar_event_ids=ids)
    windows = len(state[0].evidence_ledger)
    assert windows
    clock = NOW
    for _ in range(5):
        clock += timedelta(seconds=45)
        state = scan_cycle(state, market(), at=clock, ids=ids, views=long_ttl)
    assert max(item.dwell_cycles for item in state) == CONFIG.dwell_cap
    assert len([item for item in state if item.status == "active"]) == 1
    # One entry per cluster window, ever — six scans of one closed bar are not six facts.
    assert all(len(item.evidence_ledger) == windows for item in state)
    assert all(entry.at == NOW for item in state for entry in item.evidence_ledger)


def test_the_rebuild_carries_every_field_the_updater_owns():
    """Field-by-field pin of the carry list (auditor M1/M2/M3).

    The equality test above proves the WHOLE set survives a rebuild, but it would not say WHICH
    field regressed. This one gives each carried field a distinctive value and names it, so a
    carry-list omission points at itself instead of at "the sets differ".
    """
    scored = update_hypothesis_weights(built(), market(), now=NOW)
    marked = tuple(replace(
        item, status="transition", dwell_cycles=2, last_update_at=NOW + timedelta(seconds=5),
        top_hypothesis_id=item.hypothesis_id, last_change_reason="marked",
        weight_policy_version="carry-probe", log_score=0.5, evidence_share=0.25,
    ) for item in scored)
    at = NOW + timedelta(seconds=10)
    rebuilt = build_hypothesis_set(replace(market(), as_of=at), opinions(),
                                   previous=marked, decision_at=at)
    priors = {item.hypothesis_id: item for item in marked}
    assert rebuilt and len(rebuilt) == len(marked)
    for item in rebuilt:
        prior = priors[item.hypothesis_id]
        for field in ("status", "dwell_cycles", "last_update_at", "evidence_ledger",
                      "evidence_gate", "top_hypothesis_id", "last_change_reason",
                      "weight_policy_version", "log_score", "evidence_share", "closed_at"):
            assert getattr(item, field) == getattr(prior, field), field
        assert item.evidence_gate and item.evidence_ledger  # not vacuously equal


def test_a_scan_rebuild_never_re_opens_a_closed_episode():
    """``status`` is subordinate to ``state``: a closed episode stays closed through the rebuild."""
    ids = snapshot_closed_bar_event_ids(snapshot())
    settled = update_hypothesis_weights(built(), market(), now=NOW, closed_bar_event_ids=ids)
    expired_at = NOW + timedelta(minutes=6)
    closed = update_hypothesis_weights(settled, replace(market(), as_of=expired_at), now=expired_at,
                                       closed_bar_event_ids=ids)
    assert {item.status for item in closed} == {"expired"}
    rebuilt = scan_cycle(closed, market(), at=expired_at + timedelta(seconds=45), ids=ids)
    assert {item.status for item in rebuilt} == {"expired"}
    assert all(item.closed_at == expired_at for item in rebuilt)
    assert all(item.state in {"expired", "invalid", "completed"} for item in rebuilt)


# ---------------------------------------------------------------------------------------------
# the dedup memory is not the score ledger — astra review item 16
# ---------------------------------------------------------------------------------------------


def crowd(count, *, at, expires):
    """``count`` DISTINCT clusters over ONE 4 h window — each legitimately contributes once."""
    return tuple(MarketEvidenceItem("c%03d:4h:d%03d" % (i, i), "c%03d" % i, "4h", "context",
                                    0.5, "d%03d" % i, at, expires, "synthetic")
                 for i in range(count))


def test_evicting_a_score_entry_does_not_forget_that_its_cluster_already_spoke():
    """The 64-entry cap is an arithmetic bound, never the dedup horizon.

    While the ledger WAS the dedup memory, overflowing it erased the record that the evicted
    cluster had already contributed — so it contributed again on the next poll and the score then
    depended on how many times we polled.
    """
    open_ttl = tuple(replace(item, expires_at=NOW + timedelta(days=1)) for item in built())
    overflow = CONFIG.max_ledger_entries + 1
    state = replace(market(), items=crowd(overflow, at=NOW, expires=NOW + timedelta(hours=4)))
    first = update_hypothesis_weights(open_ttl, state, now=NOW)
    assert all(len(item.evidence_ledger) == CONFIG.max_ledger_entries for item in first)
    # The ledger dropped the oldest; the gate remembers every window that spoke.
    assert all(len(item.evidence_gate) == overflow for item in first)
    assert all("c000" not in {entry.cluster_id for entry in item.evidence_ledger} for item in first)
    assert all("c000" in {entry.cluster_id for entry in item.evidence_gate} for item in first)

    later = NOW + timedelta(seconds=90)
    aged = replace(state, as_of=later)
    direct = update_hypothesis_weights(first, aged, now=later)
    assert not any(entry.at == later for item in direct for entry in item.evidence_ledger)

    # Poll-count independence across the eviction: an extra poll in between changes nothing.
    stepped = update_hypothesis_weights(first, replace(state, as_of=NOW + timedelta(seconds=45)),
                                        now=NOW + timedelta(seconds=45))
    stepped = update_hypothesis_weights(stepped, aged, now=later)
    assert [item.log_score for item in stepped] == [item.log_score for item in direct]


def test_the_dedup_memory_is_bounded_by_time_and_forgets_only_a_dead_window():
    """It must forget eventually (or it grows forever) but never while the window can return.

    ``observe/market_view`` keeps an item live for at most ONE bar past its close
    (``expires_at == last_close + one bar``); the retained span is many bars, so a forgotten window
    is one the producer can no longer deliver.
    """
    open_ttl = tuple(replace(item, expires_at=NOW + timedelta(days=365)) for item in built())
    expires = NOW + timedelta(hours=4)
    state = replace(market(), items=crowd(1, at=NOW, expires=expires))
    first = update_hypothesis_weights(open_ttl, state, now=NOW)
    entry, = first[0].evidence_gate
    horizon = CONFIG.ledger_retention_half_lives * entry.half_life_seconds
    assert horizon > 4 * 3600  # many 4 h bars, not one

    at_horizon = NOW + timedelta(seconds=horizon)
    inside = update_hypothesis_weights(first, replace(state, as_of=at_horizon), now=at_horizon)
    assert inside[0].evidence_gate == first[0].evidence_gate  # remembered, and NOT refreshed
    beyond = NOW + timedelta(seconds=horizon + 1)
    outside = update_hypothesis_weights(inside, replace(state, as_of=beyond), now=beyond)
    assert outside[0].evidence_gate == () and outside[0].evidence_ledger == ()


def live_window_count():
    """``(cluster, window)`` pairs the REAL producer keeps alive inside the retention horizon.

    One term per ``(cluster, timeframe)`` the producer emits, each worth retention / bar period
    windows. This is the number both the ledger cap and the gate have to live with.
    """
    return sum(
        CONFIG.ledger_retention_half_lives * DECAY_HALF_LIFE_SECONDS[item.timeframe]
        / timeframe_seconds(Timeframe(item.timeframe))
        for item in build_market_evidence_state(snapshot(), None, decision_at=NOW).items)


def test_the_ledger_cap_sits_above_the_live_window_count():
    """astra review item S2-1 — the cap must be a last resort, not a constant amputation.

    108 ``(cluster, window)`` pairs are alive at once under the real producer. With the cap at 64 it
    fired on every update and, evicting oldest-first, threw away the 4 h / 1 h readings — the ones
    with the most decay left to give — while keeping nearly-spent 5 m ones.
    """
    assert live_window_count() == 108
    assert CONFIG.max_ledger_entries > live_window_count()


def test_the_cap_evicts_what_dies_soonest_not_what_arrived_first():
    """When the cap DOES fire, the long-horizon evidence is what survives."""
    tiny = HypothesisWeightConfig(max_ledger_entries=2)
    slow = EvidenceContribution("slow", "slow", "4h@w", 0.2,
                                DECAY_HALF_LIFE_SECONDS["4h"], NOW)
    mid = EvidenceContribution("mid", "mid", "1h@w", 0.2,
                               DECAY_HALF_LIFE_SECONDS["1h"], NOW + timedelta(seconds=1))
    fast = EvidenceContribution("fast", "fast", "5m@w", 0.2,
                                DECAY_HALF_LIFE_SECONDS["5m"], NOW + timedelta(seconds=2))
    seeded_item = replace(built()[0], expires_at=NOW + timedelta(days=30),
                          evidence_ledger=(slow, mid, fast))
    kept = update_hypothesis_weights((seeded_item,), quiet(), now=NOW + timedelta(seconds=3),
                                     config=tiny)[0].evidence_ledger
    # The 5 m entry arrived LAST and dies FIRST — under the old oldest-first rule it was the
    # survivor and the 4 h reading was evicted.
    assert {entry.cluster_id for entry in kept} == {"slow", "mid"}
    # Poll-independence survives the cap: the surviving set does not depend on WHEN we pruned.
    later = update_hypothesis_weights((seeded_item,), quiet(), now=NOW + timedelta(hours=3),
                                      config=tiny)[0].evidence_ledger
    assert {entry.cluster_id for entry in later} == {entry.cluster_id for entry in kept}


def test_every_fixed_cadence_timeframe_has_a_half_life():
    """astra review item S2-3 — a missing entry silently decays at 45 minutes.

    ``1w`` was missing exactly that way. ``1M`` is the one permitted absence: a calendar month has
    no fixed second count, so ``timeframe_seconds`` raises and no half-life can be derived from the
    code rather than invented.
    """
    cadenced, uncadenced = [], []
    for timeframe in Timeframe:
        try:
            timeframe_seconds(timeframe)
        except ValueError:
            uncadenced.append(timeframe.value)
        else:
            cadenced.append(timeframe.value)
    assert uncadenced == ["1M"]
    assert set(cadenced) == set(DECAY_HALF_LIFE_SECONDS)
    assert all(DECAY_HALF_LIFE_SECONDS[tf] != CONFIG.default_half_life_seconds
               or tf == "15m" for tf in cadenced)


def test_the_gate_size_follows_from_the_half_lives():
    """The gate has NO length cap, so its bound is arithmetic — and arithmetic must be checked.

    Windows remembered per cluster = retention / bar period. The lower bound is correctness (a
    re-delivered bar must still find itself remembered, and the producer can re-deliver one for a
    whole bar past its close); the upper bound is payload size, since this rides in every stored
    hypothesis. A future half-life change that breaks either end fails here.
    """
    for timeframe, half_life in DECAY_HALF_LIFE_SECONDS.items():
        bar = timeframe_seconds(Timeframe(timeframe))
        windows = CONFIG.ledger_retention_half_lives * half_life / bar
        assert 2 <= windows <= CONFIG.max_ledger_entries, (timeframe, windows)


def test_a_row_written_before_the_gate_existed_is_still_gated_by_its_ledger():
    """Migration: the pre-gate ledger IS the only record of what already spoke."""
    scored = update_hypothesis_weights(built(), market(), now=NOW)
    legacy = tuple(replace(item, evidence_gate=()) for item in scored)
    assert all(item.evidence_ledger for item in legacy)
    later = NOW + timedelta(seconds=45)
    migrated = update_hypothesis_weights(legacy, replace(market(), as_of=later), now=later)
    assert [item.evidence_ledger for item in migrated] == [item.evidence_ledger for item in legacy]
    # Backfilled from the ledger, keeping each window's ORIGINAL clock (not refreshed to `later`).
    assert all(item.evidence_gate for item in migrated)
    assert all({entry.cluster_window for entry in item.evidence_gate}
               == {entry.cluster_window for entry in item.evidence_ledger} for item in migrated)
    assert all(entry.at == NOW for item in migrated for entry in item.evidence_gate)


def test_the_gate_is_outside_the_digest_yet_never_lost():
    """Why excluding ``evidence_gate`` from the digest costs no dedup guarantee.

    The guarantee rests on one fact, asserted here rather than argued: a gate ADDITION always
    co-occurs with a ledger addition, so the tick that gains a gate entry is already a new durable
    revision through the ledger. What the gate can do alone is SHRINK, and shrinking is re-derived
    from ``now`` on every update — a stale stored gate self-corrects on read. The payoff is that
    this additive field leaves every pre-existing stored digest valid.
    """
    empty = built()[0]
    scored = update_hypothesis_weights((empty,), market(), now=NOW)[0]
    assert scored.evidence_gate and scored.evidence_ledger
    # Gate-only difference => same digest (so gate aging alone mints no revision).
    assert replace(scored, evidence_gate=()).digest == scored.digest
    # ...and a ledger-only difference does NOT, so the co-occurring addition is always recorded.
    assert replace(scored, evidence_ledger=()).digest != scored.digest
    # The co-occurrence itself: every update that added a gate window also added its ledger entry.
    added_gate = {entry.cluster_window for entry in scored.evidence_gate} - {
        entry.cluster_window for entry in empty.evidence_gate}
    added_ledger = {entry.cluster_window for entry in scored.evidence_ledger} - {
        entry.cluster_window for entry in empty.evidence_ledger}
    assert added_gate and added_gate == added_ledger


def test_the_gate_round_trips_through_the_durable_payload():
    scored = update_hypothesis_weights(built(), market(), now=NOW)
    payload = scored[0].payload()
    assert {"cluster_id", "window_revision", "half_life_seconds", "at"} <= set(
        payload["evidence_gate"][0])
    assert ScenarioHypothesis.from_payload(payload) == scored[0]
    legacy = dict(payload)
    legacy.pop("evidence_gate")
    assert ScenarioHypothesis.from_payload(legacy).evidence_gate == ()


# ---------------------------------------------------------------------------------------------
# one terminal reducer for the healthy tick AND the outage sweep — astra review item 17
# ---------------------------------------------------------------------------------------------


def settled_set():
    """A set whose churn machine has confirmed a top — so there IS state to go stale."""
    state = update_hypothesis_weights(built(), market(), now=NOW)
    return update_hypothesis_weights(state, market(), now=NOW + timedelta(seconds=45))


def test_the_outage_reducer_closes_exactly_like_a_healthy_tick():
    settled = settled_set()
    assert any(item.status == "active" for item in settled)
    expired_at = NOW + timedelta(minutes=6)
    healthy = update_hypothesis_weights(settled, replace(market(), as_of=expired_at), now=expired_at)
    outage = reduce_terminal_hypotheses(settled, now=expired_at)
    assert outage == healthy
    for item in outage:
        assert item.status == "expired" and item.closed_at == expired_at
        assert item.evidence_share is None and item.top_hypothesis_id is None
        assert item.last_change_reason == "ttl_expired"


def test_the_outage_reducer_drops_a_closed_member_from_the_display_share():
    settled = settled_set()
    victim = next(item for item in settled if item.status != "active" and item.log_score > 0)
    survivors = {item.hypothesis_id for item in settled} - {victim.hypothesis_id}
    struck = tuple(replace(item, state="invalid") if item.hypothesis_id == victim.hypothesis_id
                   else item for item in settled)
    reduced = reduce_terminal_hypotheses(struck, now=NOW + timedelta(seconds=90))
    closed = next(item for item in reduced if item.hypothesis_id == victim.hypothesis_id)
    assert closed.status == "invalidated" and closed.evidence_share is None
    assert closed.closed_at == NOW + timedelta(seconds=90)
    live = [item for item in reduced if item.hypothesis_id in survivors]
    shares = [item.evidence_share for item in live if item.evidence_share is not None]
    assert shares and sum(shares) == pytest.approx(1)
    # The incumbent survived, so it keeps the top and nothing was promoted or demoted.
    assert {(item.hypothesis_id, item.status) for item in live} == {
        (item.hypothesis_id, item.status) for item in settled if item.hypothesis_id in survivors}
    assert all(item.top_hypothesis_id == settled[0].top_hypothesis_id for item in live)


def test_the_outage_reducer_clears_a_top_that_just_closed_and_promotes_nobody():
    settled = settled_set()
    incumbent = next(item for item in settled if item.status == "active")
    struck = tuple(replace(item, state="invalid") if item.hypothesis_id == incumbent.hypothesis_id
                   else item for item in settled)
    reduced = reduce_terminal_hypotheses(struck, now=NOW + timedelta(seconds=90))
    live = [item for item in reduced if item.status not in {"expired", "invalidated"}]
    assert live and all(item.top_hypothesis_id is None for item in live)
    assert all(item.status != "active" for item in live)
    assert all(item.last_change_reason == "incumbent_closed" for item in live)


def test_the_outage_reducer_leaves_a_live_set_and_a_closed_set_alone():
    settled = settled_set()
    assert reduce_terminal_hypotheses(settled, now=NOW + timedelta(seconds=45)) == settled
    closed = reduce_terminal_hypotheses(settled, now=NOW + timedelta(minutes=6))
    assert reduce_terminal_hypotheses(closed, now=NOW + timedelta(minutes=30)) == closed
    with pytest.raises(ValueError, match="aware decision clock"):
        reduce_terminal_hypotheses(settled, now=NOW.replace(tzinfo=None))


# ---------------------------------------------------------------------------------------------
# the producer's lineage contract — astra review item 18
# ---------------------------------------------------------------------------------------------


def test_the_producer_never_emits_one_source_under_two_timeframes():
    """Determined from the real producer, not assumed (astra review item 18, ``uncertain``).

    ``observe/market_view.build_market_evidence_state`` is the ONLY ``MarketEvidenceItem``
    producer, and every item it emits is measured on its OWN timeframe's bars
    (``snapshot.candles[tf]`` / ``snapshot.trend_facts[tf]``) with that timeframe written into the
    lineage id. So one physical source cannot arrive under two timeframe labels, two timeframes are
    genuinely two windows, and the ``(cluster, window_revision)`` key needs no source-lineage
    component. This pins that answer against the producer instead of leaving it a comment.
    """
    state = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    assert evidence_lineage_violations(state) == ()
    emitted = {evidence_source_event_id(item): item.timeframe for item in state.items}
    assert emitted == {"trend:4h": "4h", "trend:1h": "1h", "trend:15m": "15m", "trend:5m": "5m",
                       "flow:15m": "15m"}
    assert set(emitted) == set(INDEPENDENT_EVIDENCE_LINEAGES)
    # Each lineage carries its own timeframe — that is what makes the two windows independent.
    assert all(lineage.endswith(":" + timeframe) for lineage, timeframe in emitted.items())
    assert len({item.timeframe for item in state.items}) == 4


def test_a_producer_that_split_one_source_across_timeframes_is_reported_not_silently_doubled():
    """The hazard shape, demonstrated: it really would count twice, so the contract is load-bearing."""
    state = market()
    expires = NOW + timedelta(hours=1)
    twins = tuple(MarketEvidenceItem("macro:funding:%s:d%s" % (tf, tf), "macro_funding", tf,
                                     "context", 0.8, "d" + tf, NOW, expires, "synthetic")
                  for tf in ("15m", "1h"))
    forged = replace(state, items=state.items + twins)
    assert "lineage_spans_timeframes:macro:funding:15m|1h" in evidence_lineage_violations(forged)
    # And it is a genuine double count today — which is why the producer set is pinned above.
    updated = update_hypothesis_weights(built(), forged, now=NOW)
    doubled = [entry for entry in updated[0].evidence_ledger if entry.cluster_id == "macro_funding"]
    assert len(doubled) == 2 and {entry.source_event_id for entry in doubled} == {"macro:funding"}
    assert evidence_lineage_violations(market()) == ()


# ---------------------------------------------------------------------------------------------
# no evidence is used before it exists — astra A4 item 2 (S0)
# ---------------------------------------------------------------------------------------------


def future_seeded(hypothesis, *, ahead=timedelta(hours=1)):
    """A ledger entry stamped AFTER the decision clock that will read it."""
    return replace(hypothesis, evidence_ledger=(EvidenceContribution(
        cluster_id="ahead", source_event_id="ahead", window_revision="ahead@0",
        contribution=1.0, half_life_seconds=FROZEN_HALF_LIFE, at=NOW + ahead),))


def test_evidence_recorded_after_the_decision_clock_is_never_scored():
    """astra A4 item 2 — ``decayed()`` returned the FULL contribution for a future entry.

    ``elapsed <= 0`` meant "no decay yet", which is right at the instant of recording and a
    lookahead everywhere before it: a T+1h entry scored 1.0 at T. Point-in-time says evidence is
    worth nothing before it exists, and a durable store that can hold such a row must not be
    silently consumed by an earlier clock.
    """
    entry = EvidenceContribution("ahead", "ahead", "ahead@0", 1.0, FROZEN_HALF_LIFE,
                                 NOW + timedelta(hours=1))
    assert entry.decayed(at=NOW + timedelta(hours=1)) == 1.0  # at its own instant: full
    with pytest.raises(ValueError, match="before it was recorded"):
        entry.decayed(at=NOW)


def test_the_updater_and_the_reducer_refuse_a_set_carrying_future_state():
    """Both consume paths fail closed — no silent skip, no partial score."""
    ahead = future_seeded(built()[0])
    for call in (lambda item: update_hypothesis_weights((item,), market(), now=NOW),
                 lambda item: reduce_terminal_hypotheses((item,), now=NOW)):
        with pytest.raises(ValueError, match="future"):
            call(ahead)
        with pytest.raises(ValueError, match="future"):
            call(replace(built()[0], last_update_at=NOW + timedelta(hours=1)))
        with pytest.raises(ValueError, match="future"):
            call(replace(built()[0], evidence_gate=(EvidenceWindowGate(
                "ahead", "ahead@0", FROZEN_HALF_LIFE, NOW + timedelta(hours=1)),)))


def test_a_clock_that_runs_backwards_cannot_restate_undecayed_scores():
    """A backwards tick is a fault to surface, not a reason for every score to jump back up."""
    scored = update_hypothesis_weights(built(), market(), now=NOW + timedelta(seconds=45))
    assert all(item.evidence_ledger for item in scored)
    with pytest.raises(ValueError, match="future"):
        update_hypothesis_weights(scored, replace(market(), as_of=NOW), now=NOW)


def test_the_store_refuses_to_write_evidence_stamped_after_its_own_cutoff(tmp_path):
    """Write-time is the first of the three gates: such a row never reaches the store."""
    store = SqliteScenarioStore(tmp_path / "future.db", knowledge_clock=lambda: NOW)
    try:
        for bad in (future_seeded(built()[0]),
                    replace(built()[0], last_update_at=NOW + timedelta(hours=1)),
                    replace(built()[0], evidence_gate=(EvidenceWindowGate(
                        "ahead", "ahead@0", FROZEN_HALF_LIFE, NOW + timedelta(hours=1)),))):
            with pytest.raises(ValueError, match="after its cutoff"):
                store.record_hypotheses("BTCUSDT", (bad,), as_of=NOW)
        # The same set at a cutoff that DOES cover the evidence is accepted.
        assert store.record_hypotheses("BTCUSDT", (future_seeded(built()[0]),),
                                       as_of=NOW + timedelta(hours=1))
    finally:
        store.close()


# ---------------------------------------------------------------------------------------------
# the gate is durable even when the ledger cap hides it — astra A4 item 5 (S1)
# ---------------------------------------------------------------------------------------------


def test_a_gate_the_ledger_cannot_represent_still_mints_a_revision():
    """astra A4 item 5 — a capped ledger made a real state change invisible to the digest.

    At the cap the NEW entry is evicted (it dies soonest) while its gate window stays, so the gate
    carries dedup state the ledger no longer shows. With the gate wholly outside the digest that
    tick minted no revision, and a restart re-delivered the evicted window as fresh evidence: the
    restored run scored -0.25 where the continuous one scored 0.012183.
    """
    tiny = HypothesisWeightConfig(max_ledger_entries=1)
    slow = EvidenceContribution("slow", "slow", "15m@w", -0.25,
                                DECAY_HALF_LIFE_SECONDS["15m"], NOW)
    start = replace(built()[0], expires_at=NOW + timedelta(days=30), evidence_ledger=(slow,),
                    evidence_gate=(EvidenceWindowGate("slow", "15m@w",
                                                      DECAY_HALF_LIFE_SECONDS["15m"], NOW),))
    fast = MarketEvidenceItem("fast:5m:d", "fast", "5m", "context", 1.0, "d",
                              NOW, NOW + timedelta(hours=1), "synthetic")
    at = NOW + timedelta(seconds=1)
    grown = update_hypothesis_weights((start,), replace(market(), as_of=at, items=(fast,)),
                                      now=at, config=tiny)[0]
    # The cap hid it in the ledger but the gate remembers — exactly the state the digest missed.
    assert [entry.cluster_id for entry in grown.evidence_ledger] == ["slow"]
    assert {entry.cluster_id for entry in grown.evidence_gate} == {"slow", "fast"}
    # Isolate the GATE's effect: same object, minus only the window the ledger cannot show. Any
    # other digest difference (churn, policy version) is common to both sides and cancels.
    hidden = replace(grown, evidence_gate=tuple(entry for entry in grown.evidence_gate
                                                if entry.cluster_id != "fast"))
    assert grown.digest != hidden.digest
    # ...and the window the ledger DOES show still adds nothing, so this is a delta, not the gate.
    assert replace(grown, evidence_gate=()).digest == hidden.digest
    # An empty delta leaves the digest byte-identical to a row written before the gate existed, so
    # deploying this does not push every stored row through the CAS re-digest fallback.
    settled = update_hypothesis_weights(built(), market(), now=NOW)[0]
    pre_gate = settled.payload()
    pre_gate.pop("evidence_gate")
    assert ScenarioHypothesis.from_payload(pre_gate).digest == replace(
        settled, evidence_gate=()).digest == settled.digest


def test_a_quiet_tick_still_mints_no_revision():
    """The property the gate-delta must not cost: aging alone is not a new belief.

    TTL and the churn machine are the other two axes and both move on their own, so they are held
    still here — open TTL, and the top already settled — leaving decay and the gate as the only
    things that could mint a revision.
    """
    state = tuple(replace(item, expires_at=NOW + timedelta(days=1)) for item in built())
    clock = NOW
    state = update_hypothesis_weights(state, market(), now=clock)
    for _ in range(3):  # settle dwell/top so churn stops changing
        clock += timedelta(seconds=45)
        state = update_hypothesis_weights(state, replace(market(), as_of=clock), now=clock)
    settled = state
    assert all(item.evidence_gate and item.evidence_ledger for item in settled)
    # Every gate window is represented in the ledger, so the gate adds nothing to the digest.
    assert all(replace(item, evidence_gate=()).digest == item.digest for item in settled)
    # Re-polling the same evidence only decays: same digest, no durable revision.
    for _ in range(3):
        clock += timedelta(seconds=45)
        state = update_hypothesis_weights(state, replace(market(), as_of=clock), now=clock)
        assert [item.digest for item in state] == [item.digest for item in settled]
    assert abs(state[0].log_score) < abs(settled[0].log_score)  # it really did decay


# ---------------------------------------------------------------------------------------------
# stored-payload compatibility — astra A4 item 4 (S1)
# ---------------------------------------------------------------------------------------------


def test_an_unknown_stored_key_is_tolerated_loudly_not_silently(caplog):
    """Today's reader must survive TOMORROW's additive field — the only direction still fixable.

    A pre-F4 decoder meeting an F4 row raises ``TypeError: unexpected keyword argument
    'evidence_gate'``, and that decoder is already shipped and immutable: no edit here can rescue
    it (the deploy-together contract below is what covers it). What this DOES fix is the next
    occurrence — an additive field landing after this version must degrade today's reader to a
    warning, never an exception and never a silent drop.
    """
    payload = dict(update_hypothesis_weights(built(), market(), now=NOW)[0].payload(),
                   some_future_field=[1, 2, 3])
    with caplog.at_level("WARNING"):
        restored = ScenarioHypothesis.from_payload(payload)
    assert restored.evidence_ledger and restored.evidence_gate
    assert any("some_future_field" in record.getMessage() for record in caplog.records)


def test_tolerance_stops_at_the_cas_re_digest(tmp_path):
    """Reads may degrade; a write that could CLOBBER may not.

    The CAS path re-digests the stored row to decide whether a writer's ``previous`` is stale. If
    tolerance extended there, a newer writer's row would be re-digested WITHOUT the state it stored
    and a match would license overwriting it — so a schema downgrade stays the loud deployment
    fault (astra A3) even though general reads now warn instead (astra A4 item 4).
    """
    payload = dict(update_hypothesis_weights(built(), market(), now=NOW)[0].payload(),
                   field_from_a_future_schema=1)
    assert ScenarioHypothesis.from_payload(payload)  # tolerant by default
    with pytest.raises(ValueError, match="newer schema"):
        ScenarioHypothesis.from_payload(payload, strict=True)


def test_the_optional_stored_keys_are_pinned():
    """The deploy-together contract, written down: these keys may be absent from a stored row."""
    full = update_hypothesis_weights(built(), market(), now=NOW)[0]
    optional = {"declaration_key", "setup_source_digest", "log_score", "last_update_at",
                "evidence_ledger", "evidence_gate", "dwell_cycles", "status", "evidence_share",
                "not_probability", "top_hypothesis_id", "last_change_reason",
                "weight_policy_version", "closed_at"}
    payload = full.payload()
    assert optional < set(payload)
    stripped = {key: value for key, value in payload.items() if key not in optional}
    assert ScenarioHypothesis.from_payload(stripped).hypothesis_id == full.hypothesis_id
    # Every remaining key is REQUIRED — dropping any one of them is an error, not a default.
    for key in set(stripped) - {"side", "created_at", "expires_at"}:
        with pytest.raises(TypeError):
            ScenarioHypothesis.from_payload({k: v for k, v in stripped.items() if k != key})


def test_the_policy_version_moved_with_the_policy():
    """astra A4 — cap 64->128, retention-deadline eviction and a new 1w half-life changed the
    policy while the stored version said v1. A score's version must say which constants made it."""
    assert CONFIG.policy_version != "hypothesis-weights-v1"
    scored = update_hypothesis_weights(built(), market(), now=NOW)[0]
    assert scored.weight_policy_version == CONFIG.policy_version
    # The version rides in the durable digest, so a policy change is a new state, not a silent one.
    assert replace(scored, weight_policy_version="hypothesis-weights-v1").digest != scored.digest
