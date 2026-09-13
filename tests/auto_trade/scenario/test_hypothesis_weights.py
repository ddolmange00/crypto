"""U6 — bounded log-score updating: lineage dedup, elapsed-time decay, TTL over hysteresis."""
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.observe.market_view import build_market_evidence_state
from auto_trade.observe.models import MarketEvidenceItem, timeframe_seconds
from auto_trade.scenario.materializer import build_hypothesis_set, closed_setup_source_digest
from auto_trade.scenario.models import EvidenceContribution, ScenarioHypothesis
from auto_trade.scenario.weights import (
    DEFAULT_HYPOTHESIS_WEIGHT_CONFIG,
    HypothesisWeightConfig,
    closed_setup_window_digest,
    evidence_window_revision,
    snapshot_closed_bar_event_ids,
    update_hypothesis_weights,
)
from tests.auto_trade.observe.test_market_evidence import NOW, snapshot
from tests.auto_trade.scenario.test_hypothesis_set import market, opinions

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
    tiny = HypothesisWeightConfig(log_score_limit=0.05, per_cluster_cap=0.05, per_update_cap=0.05)
    updated = update_hypothesis_weights(built(), market(), now=NOW, config=tiny)
    assert all(abs(item.log_score) <= tiny.log_score_limit for item in updated)
    assert any(abs(item.log_score) == tiny.log_score_limit for item in updated)


def test_one_update_cannot_add_more_than_the_per_update_cap():
    capped = HypothesisWeightConfig(per_update_cap=0.2, per_cluster_cap=0.2)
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
