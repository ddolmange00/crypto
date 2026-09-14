"""U2 measurement contracts the astra A2 review reproduced counter-examples against.

Three separate defects, each with the reviewer's own counter-example made executable:

* **#1 (S0) a later campaign relation rewrote earlier statistics.** The relation/denominator
  backfill was a ``COALESCE`` UPDATE on the observation row, which keeps the row's original
  ``available_at`` — so learning the relation at T2 changed what a T1 query returned (2 samples ·
  0R became 1 sample · 0.8R). A supplement is knowledge that arrived at T2 and must be stamped and
  read as such.
* **#2 (S0) the campaign sample grain was conditional.** Without a relation the fold silently
  degraded to position rows, and closure was checked per parent — so one closed leg of a still-open
  campaign entered the sample on its own (the legs that close first are not a random sample of the
  campaign's legs).
* **#10 (S1) a committed-v1 store had no way forward.** Bricking on the v2 code digest is correct
  protection for evidence bound to superseded math, but a store holding real proofs then cannot
  boot at all. The brick stays; a verified migration is added beside it.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

import auto_trade.research.learn.calibration as calibration
from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


NOW = datetime(2026, 9, 13, 10, tzinfo=timezone.utc)
KEY = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")


def _config():
    return calibration.CalibrationConfig(
        prior_net_r=0.0,
        shrinkage_k=1.0,
        minimum_cell_n_eff=1.0,
        band_a_min=0.20,
        band_b_min=0.10,
        band_c_min=0.0,
        model_version="test-calibration-v1",
    )


@dataclass
class Reader:
    """Fill reader with an OPTIONAL campaign relation — exactly the effect store's shape."""

    fills: tuple[ShadowFillRecord, ...]
    campaigns: tuple[dict, ...] = ()

    def read_shadow_fills(self, *, as_of: datetime):
        return self.fills

    def read_trade_campaigns(self, *, as_of: datetime):
        return self.campaigns


@dataclass
class ReaderWithoutCampaignTables:
    """A reader whose runtime never installed the campaign tables (no relation capability)."""

    fills: tuple[ShadowFillRecord, ...]

    def read_shadow_fills(self, *, as_of: datetime):
        return self.fills


def _fill(
    event_id: str,
    action: OrderAction,
    quantity: float,
    observed_at: datetime,
    *,
    position_id: str,
    net_r: float | None,
    initial_risk_cash: float = 100.0,
    fee_quote: float = 0.0,
    close_reason: str | None = None,
    correlation_cluster: str | None = "btc-beta",
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=position_id,
        action=action,
        side=Side.LONG if action is OrderAction.ENTRY else Side.SHORT,
        strategy_id="A_pullback_swing",
        regime="trend",
        position_side=Side.LONG,
        style="swing",
        correlation_cluster=correlation_cluster,
        quantity=quantity,
        price=100.0,
        realized_pnl=0.0,
        fee_quote=fee_quote,
        initial_risk_cash=initial_risk_cash,
        allocated_entry_fee_quote=0.0,
        net_pnl=None if net_r is None else net_r * initial_risk_cash,
        net_r=net_r,
        observed_at=observed_at,
        available_at=observed_at,
        funding_complete=True,
        close_reason=close_reason,
    )


def _closed(
    position_id: str,
    *,
    opened_at: datetime,
    closed_at: datetime,
    net_r: float,
    risk_cash: float,
    cost_r: float = 0.02,
    close_reason: str | None = None,
) -> tuple[ShadowFillRecord, ...]:
    return (
        _fill(
            f"{position_id}-entry",
            OrderAction.ENTRY,
            1.0,
            opened_at,
            position_id=position_id,
            net_r=None,
            initial_risk_cash=risk_cash,
        ),
        _fill(
            f"{position_id}-exit",
            OrderAction.REDUCE,
            1.0,
            closed_at,
            position_id=position_id,
            net_r=net_r,
            initial_risk_cash=risk_cash,
            fee_quote=cost_r * risk_cash,
            close_reason=close_reason,
        ),
    )


def _open(
    position_id: str, *, opened_at: datetime, risk_cash: float
) -> tuple[ShadowFillRecord, ...]:
    """An ENTRY with no exit — the position is still running at every cut in this file."""
    return (
        _fill(
            f"{position_id}-entry",
            OrderAction.ENTRY,
            1.0,
            opened_at,
            position_id=position_id,
            net_r=None,
            initial_risk_cash=risk_cash,
        ),
    )


def _campaign(campaign_id: str, *parents: str) -> dict:
    return {
        "trade_campaign_id": campaign_id,
        "layers": [{"parent_position_id": parent} for parent in parents],
    }


def _store(tmp_path, name):
    return calibration.SqliteCalibrationStore(
        tmp_path / f"{name}.sqlite3", config=_config()
    )


def _rows(store, cut):
    with store._connect() as connection:
        return store._observations(connection, KEY, cut)


# ── #1 · a supplement learned at T2 must not rewrite a T1 query ────────────────────────────


def _relation_supplement_fixture(tmp_path, name):
    """Two independent positions at T1; at T2 the same two are linked into one campaign.

    Reviewer counter-example: ``+90 cash on 90 risk`` and ``-10 cash on 10 risk`` are +1R and -1R
    as separate samples (mean 0R), and 0.8R as one campaign episode (80 cash over 100 risk).
    """
    winner = _closed(
        "winner:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=90.0,
    )
    loser = _closed(
        "loser:leg2:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=-1.0,
        risk_cash=10.0,
    )
    store = _store(tmp_path, name)
    fills = winner + loser
    store.refresh_from_shadow_fills(Reader(fills), as_of=NOW)
    return store, fills


def _lookup(store, now):
    return store.lookup(
        KEY,
        now,
        scenario_id="scenario-live-1",
        liquidity_state="normal",
        expires_at=now + timedelta(hours=1),
        capacity_notional=50_000.0,
    )


def test_a_campaign_relation_learned_later_cannot_move_an_earlier_query(tmp_path):
    """The T1 answer is a fact about what was known at T1 — the T2 backfill must not touch it."""
    store, fills = _relation_supplement_fixture(tmp_path, "supplement")
    t2 = NOW + timedelta(hours=1)

    before_rows = _rows(store, NOW)
    before = store._statistics(before_rows)
    before_digest = store._data_digest(before_rows)
    before_edge = _lookup(store, NOW)
    assert before is not None
    assert len(store._episodes(before_rows)) == 2
    assert before.raw_net_r == pytest.approx(0.0)

    store.refresh_from_shadow_fills(
        Reader(fills, (_campaign("camp-C", *(f.position_id for f in fills)),)),
        as_of=t2,
    )

    after_rows = _rows(store, NOW)
    after = store._statistics(after_rows)
    assert len(store._episodes(after_rows)) == 2
    assert after == before
    assert store._data_digest(after_rows) == before_digest
    # End to end through the production consumer, not just the internal fold.
    assert _lookup(store, NOW) == before_edge


def test_the_relation_supplement_is_visible_from_the_cut_it_arrived_at(tmp_path):
    """Stamping the supplement is not hiding it: at T2 the two rows ARE one 0.8R episode."""
    store, fills = _relation_supplement_fixture(tmp_path, "supplement-visible")
    t2 = NOW + timedelta(hours=1)
    store.refresh_from_shadow_fills(
        Reader(fills, (_campaign("camp-C", *(f.position_id for f in fills)),)),
        as_of=t2,
    )

    rows = _rows(store, t2)
    (episode,) = store._episodes(rows)
    assert episode.episode_id == "camp-C"
    assert episode.net_r == pytest.approx(0.8)
    assert episode.grain == "campaign"
    stats = store._statistics(rows)
    assert stats is not None
    assert stats.raw_net_r == pytest.approx(0.8)
    assert stats.grain == "campaign"


# ── #2 · campaign-level closure, coverage, and an honest grain label ───────────────────────


def _split_campaign(campaign_id: str, *, legs: int, opened_at, closed_at, risk_cash=100.0):
    """One winning campaign legged into ``legs`` equal-R positions over the same interval."""
    span = (closed_at - opened_at) / legs
    fills: list[ShadowFillRecord] = []
    parents: list[str] = []
    for index in range(legs):
        position_id = f"{campaign_id}-{index:03d}:leg1:BTCUSDT:LONG"
        parents.append(position_id)
        leg_open = opened_at + span * index
        fills.extend(
            _closed(
                position_id,
                opened_at=leg_open,
                closed_at=leg_open + span,
                net_r=1.0,
                risk_cash=risk_cash / legs,
            )
        )
    return tuple(fills), _campaign(campaign_id, *parents)


def _losers():
    return _closed(
        "lossA:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=9),
        closed_at=NOW - timedelta(hours=8),
        net_r=-1.0,
        risk_cash=100.0,
    ) + _closed(
        "lossB:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=7),
        closed_at=NOW - timedelta(hours=6),
        net_r=-1.0,
        risk_cash=100.0,
    )


def _folded(tmp_path, name, fills, campaigns=()):
    store = _store(tmp_path, name)
    store.refresh_from_shadow_fills(Reader(tuple(fills), tuple(campaigns)), as_of=NOW)
    return store, _rows(store, NOW)


@pytest.mark.parametrize("legs", [2, 100])
def test_split_invariance_holds_with_the_campaign_tables(tmp_path, legs):
    """Same cash, 2 legs or 100: the cell statistic and the grain label are identical."""
    opened_at, closed_at = NOW - timedelta(hours=5), NOW - timedelta(hours=4)
    whole = _closed(
        "camp-win-000:leg1:BTCUSDT:LONG",
        opened_at=opened_at,
        closed_at=closed_at,
        net_r=1.0,
        risk_cash=100.0,
    )
    split, campaign = _split_campaign(
        "camp-win", legs=legs, opened_at=opened_at, closed_at=closed_at
    )

    unsplit_store, unsplit_rows = _folded(
        tmp_path, f"unsplit-{legs}", _losers() + whole, (_campaign("camp-win", whole[0].position_id),)
    )
    split_store, split_rows = _folded(
        tmp_path, f"split-{legs}", _losers() + split, (campaign,)
    )

    assert len(split_rows) == 2 + legs
    unsplit_stats = unsplit_store._statistics(unsplit_rows)
    split_stats = split_store._statistics(split_rows)
    assert unsplit_stats is not None and split_stats is not None
    assert unsplit_stats.raw_net_r == pytest.approx(-1.0 / 3.0)
    assert split_stats.raw_net_r == pytest.approx(unsplit_stats.raw_net_r)
    assert split_stats.n_eff == pytest.approx(unsplit_stats.n_eff)
    assert split_stats.shrunk_lcb == pytest.approx(unsplit_stats.shrunk_lcb)
    # The losers carry no campaign relation, so the cell is honestly MIXED either way.
    assert split_stats.grain == unsplit_stats.grain == "mixed"
    assert split_stats.episode_count == unsplit_stats.episode_count == 3


@pytest.mark.parametrize("legs", [2, 100])
def test_without_the_campaign_tables_the_cell_is_labelled_position_grain(tmp_path, legs):
    """No relation -> no grouping is possible, so the number must not CLAIM campaign grain.

    This is the honest half of the contract: the fold does not relax (the rows are still folded,
    at position grain, exactly as before the slice), and it does not pretend either — the grain
    label says ``position`` so a consumer knows the statistic is not split-invariant.
    """
    opened_at, closed_at = NOW - timedelta(hours=5), NOW - timedelta(hours=4)
    split, _campaign_relation = _split_campaign(
        "camp-win", legs=legs, opened_at=opened_at, closed_at=closed_at
    )
    store = _store(tmp_path, f"no-tables-{legs}")
    store.refresh_from_shadow_fills(
        ReaderWithoutCampaignTables(_losers() + split), as_of=NOW
    )

    rows = _rows(store, NOW)
    stats = store._statistics(rows)
    assert stats is not None
    assert stats.grain == "position"
    assert stats.episode_count == 2 + legs
    assert all(episode.grain == "position" for episode in store._episodes(rows))


def test_an_open_parent_keeps_the_whole_campaign_out_of_the_sample(tmp_path):
    """P1 closed, P2 still running: neither is a sample of the campaign's outcome."""
    closed_parent = _closed(
        "camp-open-000:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=50.0,
    )
    open_parent = _open(
        "camp-open-001:leg1:BTCUSDT:LONG", opened_at=NOW - timedelta(hours=5), risk_cash=50.0
    )
    campaign = _campaign(
        "camp-open", "camp-open-000:leg1:BTCUSDT:LONG", "camp-open-001:leg1:BTCUSDT:LONG"
    )

    store, rows = _folded(
        tmp_path, "open-parent", closed_parent + open_parent, (campaign,)
    )

    assert rows == ()
    assert store._statistics(rows) is None


def test_the_campaign_enters_the_sample_once_its_last_parent_closes(tmp_path):
    """The exclusion is a WAIT, not a drop: the whole campaign folds at the completing cut."""
    parent_a = "camp-late-000:leg1:BTCUSDT:LONG"
    parent_b = "camp-late-001:leg1:BTCUSDT:LONG"
    early = _closed(
        parent_a,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=90.0,
    )
    still_open = _open(parent_b, opened_at=NOW - timedelta(hours=5), risk_cash=10.0)
    campaign = (_campaign("camp-late", parent_a, parent_b),)

    store = _store(tmp_path, "late-close")
    store.refresh_from_shadow_fills(Reader(early + still_open, campaign), as_of=NOW)
    assert _rows(store, NOW) == ()

    later = NOW + timedelta(hours=1)
    completed = early + _closed(
        parent_b,
        opened_at=NOW - timedelta(hours=5),
        closed_at=later - timedelta(minutes=5),
        net_r=-1.0,
        risk_cash=10.0,
    )
    store.refresh_from_shadow_fills(Reader(completed, campaign), as_of=later)

    rows = _rows(store, later)
    assert len(rows) == 2
    (episode,) = store._episodes(rows)
    assert episode.episode_id == "camp-late"
    assert episode.grain == "campaign"
    assert episode.net_r == pytest.approx(0.8)


def test_a_parent_excluded_by_policy_excludes_its_whole_campaign(tmp_path):
    """Coverage, not closure: a kill-flattened parent means the campaign is never fully measured.

    Folding the surviving parent alone would report a campaign outcome that is missing the leg an
    operational trigger closed — a mix inside one campaign, which is exactly what is forbidden.
    """
    parent_a = "camp-cover-000:leg1:BTCUSDT:LONG"
    parent_b = "camp-cover-001:leg1:BTCUSDT:LONG"
    fills = _closed(
        parent_a,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=50.0,
    ) + _closed(
        parent_b,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=-1.0,
        risk_cash=50.0,
        close_reason="kill_flatten",
    )

    store, rows = _folded(
        tmp_path, "coverage", fills, (_campaign("camp-cover", parent_a, parent_b),)
    )

    assert rows == ()


def test_an_unattributed_position_is_unaffected_by_a_neighbouring_broken_campaign(tmp_path):
    """The gate is campaign-scoped: a position no campaign claims still folds at position grain."""
    parent_a = "camp-mix-000:leg1:BTCUSDT:LONG"
    parent_b = "camp-mix-001:leg1:BTCUSDT:LONG"
    solo = "solo:leg1:BTCUSDT:LONG"
    fills = (
        _closed(
            parent_a,
            opened_at=NOW - timedelta(hours=5),
            closed_at=NOW - timedelta(hours=4),
            net_r=1.0,
            risk_cash=50.0,
        )
        + _open(parent_b, opened_at=NOW - timedelta(hours=5), risk_cash=50.0)
        + _closed(
            solo,
            opened_at=NOW - timedelta(hours=3),
            closed_at=NOW - timedelta(hours=2),
            net_r=0.5,
            risk_cash=100.0,
        )
    )

    store, rows = _folded(
        tmp_path, "neighbour", fills, (_campaign("camp-mix", parent_a, parent_b),)
    )

    assert [row["position_id"] for row in rows] == [solo]
    stats = store._statistics(rows)
    assert stats is not None
    assert stats.grain == "position"


def test_a_row_recorded_before_its_relation_existed_is_withdrawn_from_the_current_cut(
    tmp_path,
):
    """A relation arriving after the fact changes the PRESENT sample without rewriting the past.

    A position folded BEFORE any campaign claimed it is a recorded point-in-time fact: at the cut
    it was written, it really was an independent sample, and that answer must survive verbatim
    (rewriting it is A2 #1). But once the relation says it is one leg of a campaign whose sibling
    is still open, it is no longer a valid sample GOING FORWARD — so it is withdrawn from cuts at
    and after that knowledge, not deleted (astra A5 #4).
    """
    early = "camp-late-relation-000:leg1:BTCUSDT:LONG"
    sibling = "camp-late-relation-001:leg1:BTCUSDT:LONG"
    closed_early = _closed(
        early,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=90.0,
    )

    store = _store(tmp_path, "late-relation")
    store.refresh_from_shadow_fills(Reader(closed_early), as_of=NOW)
    assert [row["position_id"] for row in _rows(store, NOW)] == [early]
    at_t1 = store._statistics(_rows(store, NOW))
    t1_digest = store._data_digest(_rows(store, NOW))

    t2 = NOW + timedelta(hours=1)
    store.refresh_from_shadow_fills(
        Reader(
            closed_early + _open(sibling, opened_at=NOW, risk_cash=10.0),
            (_campaign("camp-late-relation", early, sibling),),
        ),
        as_of=t2,
    )

    # The T1 answer is untouched — it was true then and stays true.
    assert store._statistics(_rows(store, NOW)) == at_t1
    assert store._data_digest(_rows(store, NOW)) == t1_digest
    # The current cut no longer samples a campaign it cannot measure in full.
    assert _rows(store, t2) == ()


def test_a_parent_the_relation_reports_no_fill_for_does_not_hold_the_campaign_open(tmp_path):
    """A bound-but-never-filled leg has no exposure to close, so it is not an unresolved leg.

    Without this the campaign would be blocked forever by a layer that will never produce a fill
    (a cancelled leg), and its measured outcome would never enter any cell. The evidence is the
    ledger's own per-layer ``fill_ids``, not an inference from absence.
    """
    filled = "camp-unfilled-000:leg1:BTCUSDT:LONG"
    never_filled = "camp-unfilled-001:leg1:BTCUSDT:LONG"
    campaign = {
        "trade_campaign_id": "camp-unfilled",
        "layers": [
            {"parent_position_id": filled, "fill_ids": ["e1", "x1"]},
            {"parent_position_id": never_filled, "fill_ids": []},
        ],
    }
    fills = _closed(
        filled,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=0.6,
        risk_cash=100.0,
    )

    store, rows = _folded(tmp_path, "unfilled-leg", fills, (campaign,))

    assert [row["position_id"] for row in rows] == [filled]
    (episode,) = store._episodes(rows)
    assert episode.grain == "campaign"


def test_a_layer_shape_that_reports_no_fill_evidence_stays_fail_closed(tmp_path):
    """Absent evidence is not evidence of absence: an unknown layer shape still blocks."""
    filled = "camp-unknown-000:leg1:BTCUSDT:LONG"
    unknown = "camp-unknown-001:leg1:BTCUSDT:LONG"
    fills = _closed(
        filled,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=0.6,
        risk_cash=100.0,
    )

    _store_, rows = _folded(
        tmp_path, "unknown-shape", fills, (_campaign("camp-unknown", filled, unknown),)
    )

    assert rows == ()


def test_a_position_claimed_by_two_campaigns_is_excluded_not_demoted_to_position_grain(tmp_path):
    """Corruption of the physical relation must not publish a campaign leg as its own sample."""
    disputed = "disputed:leg1:BTCUSDT:LONG"
    fills = _closed(
        disputed,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=100.0,
    )

    _store_, rows = _folded(
        tmp_path,
        "disputed",
        fills,
        (_campaign("camp-A", disputed), _campaign("camp-B", disputed)),
    )

    assert rows == ()


def test_a_disputed_parent_also_costs_its_siblings_their_coverage(tmp_path):
    """The sibling legs are a campaign MISSING a leg — the same partial-campaign defect."""
    disputed = "disputed:leg1:BTCUSDT:LONG"
    sibling = "sibling:leg2:BTCUSDT:LONG"
    fills = _closed(
        disputed,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=100.0,
    ) + _closed(
        sibling,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=-0.5,
        risk_cash=100.0,
    )

    _store_, rows = _folded(
        tmp_path,
        "disputed-sibling",
        fills,
        (_campaign("camp-A", disputed, sibling), _campaign("camp-B", disputed)),
    )

    assert rows == ()


# ── #10 · a committed-v1 store must have a verified way forward ────────────────────────────


def _v1_data_digest(rows) -> str:
    """The v1 payload, re-implemented here independently of the production helper.

    A migration that verified itself against its own current code would prove nothing; this is the
    pre-episode payload as it stood at ``77c8f00c^``.
    """
    payload = [
        {
            "closed_at": row["observed_at"],
            "cluster": row["correlation_cluster"],
            "cost_r": float(row["cost_r"]),
            "net_r": float(row["net_r"]),
            "opened_at": row["opened_at"],
            "position_id": row["position_id"],
            "source_event_ids": json.loads(row["source_event_ids"]),
        }
        for row in rows
    ]
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def _armed_v1_store(tmp_path, name, *, proofs: int):
    """Build a store, then rewrite it into what a genuine v1 runtime would have left behind."""
    store = _store(tmp_path, name)
    fills = _closed(
        "v1-pos:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=0.5,
        risk_cash=100.0,
    )
    store.refresh_from_shadow_fills(Reader(fills), as_of=NOW)
    path = str(tmp_path / f"{name}.sqlite3")
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("DELETE FROM calibration_monotonicity")
        connection.execute("DELETE FROM calibration_transitions")
        # A v1 store predates the episode grain entirely.
        connection.execute(
            "UPDATE calibration_observations SET risk_cash = NULL, episode_id = NULL"
        )
        connection.execute("DELETE FROM calibration_observation_supplements_v1")
        connection.execute(
            "UPDATE calibration_metadata SET value = 'calibration-model-v1' "
            "WHERE key = 'calibration_code_digest'"
        )
        if proofs:
            rows = connection.execute(
                "SELECT * FROM calibration_observations ORDER BY position_id"
            ).fetchall()
            digest = _v1_data_digest(rows)
            cut = NOW.astimezone(timezone.utc).isoformat()
            connection.execute(
                "INSERT INTO calibration_monotonicity (strategy_id, regime, side, style, "
                "verified, data_as_of, data_digest, observed_at, evidence_digest, code_digest) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, ?, 'v1-evidence', 'calibration-model-v1')",
                ("A_pullback_swing", "trend", "long", "swing", cut, digest, cut),
            )
            connection.execute(
                "INSERT INTO calibration_transitions (strategy_id, regime, side, style, state, "
                "observed_at, evidence_digest, code_digest, data_digest, config_digest) "
                "VALUES (?, ?, ?, ?, 'armed_tiered', ?, 'v1-evidence', 'calibration-model-v1', "
                "?, ?)",
                (
                    "A_pullback_swing",
                    "trend",
                    "long",
                    "swing",
                    cut,
                    digest,
                    calibration._config_digest(_config()),
                ),
            )
        connection.commit()
    return path


def _receipts(path):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            "SELECT * FROM calibration_code_migrations_v1 ORDER BY migrated_at"
        ).fetchall()


def test_a_v1_store_with_no_committed_proof_still_just_rebinds(tmp_path):
    """Unchanged path: nothing was committed under v1, so the digest attests to nothing."""
    path = _armed_v1_store(tmp_path, "v1-empty", proofs=0)

    reopened = calibration.SqliteCalibrationStore(path, config=_config())

    with reopened._connect() as connection:
        stored = dict(
            connection.execute(
                "SELECT key, value FROM calibration_metadata"
            ).fetchall()
        )
    assert stored["calibration_code_digest"] == calibration._CODE_DIGEST
    assert _receipts(path) == []


def test_a_v1_store_with_a_committed_proof_migrates_instead_of_bricking(tmp_path):
    """v1 evidence is preserved read-only, v2 evidence is re-derived, and a receipt says so."""
    path = _armed_v1_store(tmp_path, "v1-proof", proofs=1)
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        before = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM calibration_monotonicity ORDER BY id"
            )
        ]

    reopened = calibration.SqliteCalibrationStore(path, config=_config())

    with reopened._connect() as connection:
        connection.row_factory = sqlite3.Row
        stored = dict(connection.execute("SELECT key, value FROM calibration_metadata"))
        preserved = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM calibration_monotonicity "
                "WHERE code_digest = 'calibration-model-v1' ORDER BY id"
            )
        ]
        derived = connection.execute(
            "SELECT * FROM calibration_monotonicity WHERE code_digest = ? ORDER BY id",
            (calibration._CODE_DIGEST,),
        ).fetchall()
        latest = reopened._latest_monotonicity(connection, KEY, NOW)
    assert stored["calibration_code_digest"] == calibration._CODE_DIGEST
    assert preserved == before  # byte-identical, never mutated
    assert len(derived) == 1
    assert derived[0]["data_digest"] != before[0]["data_digest"]
    # v2 reads see the derived namespace, never the superseded proof.
    assert latest is not None and latest["code_digest"] == calibration._CODE_DIGEST

    (receipt,) = _receipts(path)
    assert receipt["from_code_digest"] == "calibration-model-v1"
    assert receipt["to_code_digest"] == calibration._CODE_DIGEST
    assert receipt["proofs_verified"] == 1
    assert receipt["proofs_derived"] == 1
    assert receipt["transitions_verified"] == 1


def test_the_migration_re_judges_the_sample_the_legacy_proof_was_about(tmp_path):
    """A proof recorded LATER than the sample it judged keeps both of its clocks.

    ``data_as_of`` is the cut whose rows the proof judged; ``observed_at`` is when it was written.
    Re-deriving at ``observed_at`` would silently judge a later — possibly larger — sample than the
    evidence being carried forward was ever about, which is a quiet lookahead inside the upgrade.
    """
    name = "v1-two-clocks"
    store = _store(tmp_path, name)
    early = _closed(
        "v1-early:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=9),
        closed_at=NOW - timedelta(hours=8),
        net_r=0.5,
        risk_cash=100.0,
    )
    store.refresh_from_shadow_fills(Reader(early), as_of=NOW - timedelta(hours=7))
    late = _closed(
        "v1-late:leg1:BTCUSDT:LONG",
        opened_at=NOW - timedelta(hours=3),
        closed_at=NOW - timedelta(hours=2),
        net_r=-2.0,
        risk_cash=100.0,
    )
    store.refresh_from_shadow_fills(Reader(early + late), as_of=NOW)

    path = str(tmp_path / f"{name}.sqlite3")
    data_as_of = (NOW - timedelta(hours=7)).astimezone(timezone.utc).isoformat()
    recorded_at = NOW.astimezone(timezone.utc).isoformat()
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("DELETE FROM calibration_monotonicity")
        connection.execute("DELETE FROM calibration_transitions")
        connection.execute(
            "UPDATE calibration_observations SET risk_cash = NULL, episode_id = NULL"
        )
        connection.execute("DELETE FROM calibration_observation_supplements_v1")
        connection.execute(
            "UPDATE calibration_metadata SET value = 'calibration-model-v1' "
            "WHERE key = 'calibration_code_digest'"
        )
        early_rows = connection.execute(
            "SELECT * FROM calibration_observations WHERE observed_at <= ? "
            "ORDER BY position_id",
            (data_as_of,),
        ).fetchall()
        assert len(early_rows) == 1  # the late loss is NOT in the sample the proof judged
        connection.execute(
            "INSERT INTO calibration_monotonicity (strategy_id, regime, side, style, "
            "verified, data_as_of, data_digest, observed_at, evidence_digest, code_digest) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?, 'v1-evidence', 'calibration-model-v1')",
            (
                "A_pullback_swing",
                "trend",
                "long",
                "swing",
                data_as_of,
                _v1_data_digest(early_rows),
                recorded_at,
            ),
        )
        connection.commit()

    reopened = calibration.SqliteCalibrationStore(path, config=_config())

    with reopened._connect() as connection:
        connection.row_factory = sqlite3.Row
        (derived,) = connection.execute(
            "SELECT * FROM calibration_monotonicity WHERE code_digest = ?",
            (calibration._CODE_DIGEST,),
        ).fetchall()
        at_proof_cut = reopened._observations(
            connection, KEY, datetime.fromisoformat(data_as_of)
        )
    assert derived["data_as_of"] == data_as_of
    assert derived["observed_at"] == recorded_at
    # The re-judged digest is the one-row early sample, not the two-row sample at ``observed_at``.
    assert derived["data_digest"] == reopened._data_digest(at_proof_cut)


def test_a_v1_proof_whose_inputs_cannot_be_reproduced_is_refused_by_name(tmp_path):
    """No silent re-derivation: an unreproducible proof names the input that no longer matches."""
    path = _armed_v1_store(tmp_path, "v1-broken", proofs=1)
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM calibration_observations")
        connection.commit()

    with pytest.raises(ValueError) as excinfo:
        calibration.SqliteCalibrationStore(path, config=_config())

    message = str(excinfo.value)
    assert "A_pullback_swing" in message
    assert "calibration-model-v1" in message
    assert "observation" in message
    # Refusal means NO rebind: the store still declares the contract its evidence was written under.
    with sqlite3.connect(path) as connection:
        stored = dict(connection.execute("SELECT key, value FROM calibration_metadata"))
    assert stored["calibration_code_digest"] == "calibration-model-v1"


def test_an_unknown_legacy_digest_still_bricks(tmp_path):
    """The migration is a NAMED path, not a general amnesty for any stored digest."""
    path = _armed_v1_store(tmp_path, "v1-unknown", proofs=1)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE calibration_metadata SET value = 'calibration-model-v0' "
            "WHERE key = 'calibration_code_digest'"
        )
        connection.commit()

    with pytest.raises(ValueError, match="calibration code digest mismatch"):
        calibration.SqliteCalibrationStore(path, config=_config())


# ── A5 #2 (S0) · the walk-forward proof must read the relation AS OF each prefix cut ───────


def _production_config():
    """The LIVE floor — the reviewer reproduced the promotion here, not at a test floor."""
    return calibration.CalibrationConfig(
        prior_net_r=0.0,
        shrinkage_k=1.0,
        minimum_cell_n_eff=100.0,
        band_a_min=0.20,
        band_b_min=0.10,
        band_c_min=0.0,
        model_version="test-calibration-v1",
    )


def _hundred_pairs():
    """100 independent campaigns, each a ``+90/90`` winner and a ``-10/10`` loser.

    Ungrouped these are 200 samples averaging exactly 0R; grouped per campaign they are 100
    episodes of ``80/100 = +0.8R``. The relation is the ONLY thing that moves 0.0 to 0.8.
    """
    fills: list[ShadowFillRecord] = []
    campaigns: list[dict] = []
    for index in range(100):
        winner = f"pair{index:03d}-win:leg1:BTCUSDT:LONG"
        loser = f"pair{index:03d}-loss:leg2:BTCUSDT:LONG"
        opened = NOW - timedelta(hours=9) + timedelta(minutes=index)
        fills.extend(
            _closed(
                winner,
                opened_at=opened,
                closed_at=opened + timedelta(seconds=30),
                net_r=1.0,
                risk_cash=90.0,
            )
            + _closed(
                loser,
                opened_at=opened,
                closed_at=opened + timedelta(seconds=30),
                net_r=-1.0,
                risk_cash=10.0,
            )
        )
        campaigns.append(_campaign(f"pair{index:03d}", winner, loser))
    return tuple(fills), tuple(campaigns)


def test_a_relation_learned_at_t2_cannot_make_the_past_walk_forward_proof_hold(tmp_path):
    """The reviewer's production-floor counter-example (``minimum_cell_n_eff=100``).

    ``walk_forward`` claims "at EVERY past qualifying cut the edge was sustained". Each of those
    cuts is a PAST point-in-time question, so each prefix must see the relation known AT THAT CUT —
    not one learned later. Before the fix the prefix rows carried the OUTER cut's supplements, so a
    cell that was honestly 0R and unproven at T1 read as +0.8R "sustained since T1" and became
    eligible to be ARMED on evidence that did not exist then.
    """
    fills, campaigns = _hundred_pairs()
    store = calibration.SqliteCalibrationStore(
        tmp_path / "walk-forward-pit.sqlite3", config=_production_config()
    )
    store.refresh_from_shadow_fills(Reader(fills), as_of=NOW)

    with store._connect() as connection:
        before = store._observations(connection, KEY, NOW)
        before_stats = store._statistics(before)
        before_walk = store._walk_forward_monotonic(connection, KEY, before)
    assert len(before) == 200
    assert before_stats is not None
    assert before_stats.raw_net_r == pytest.approx(0.0)
    assert before_walk is False

    t2 = NOW + timedelta(hours=1)
    store.refresh_from_shadow_fills(Reader(fills, campaigns), as_of=t2)

    with store._connect() as connection:
        at_t1 = store._observations(connection, KEY, NOW)
        at_t1_walk = store._walk_forward_monotonic(connection, KEY, at_t1)
        at_t2 = store._observations(connection, KEY, t2)
        at_t2_stats = store._statistics(at_t2)
        at_t2_walk = store._walk_forward_monotonic(connection, KEY, at_t2)

    # The T1 query itself was already correct (A2 #1) and stays so.
    assert store._statistics(at_t1) == before_stats
    assert at_t1_walk is False
    # At T2 the relation IS known, so the T2 sample is honestly 0.8R — but "the edge was SUSTAINED"
    # cannot hold, because at every earlier cut that relation did not exist.
    assert at_t2_stats is not None
    assert at_t2_stats.raw_net_r == pytest.approx(0.8)
    assert at_t2_walk is False

    armed = [
        candidate
        for candidate in store.evaluate_graduation_candidates(as_of=t2)
        if candidate.proposed_state == calibration.GraduationState.ARMED_TIERED.value
    ]
    assert armed == []


def test_a_relation_present_from_the_start_still_proves_a_sustained_edge(tmp_path):
    """The guard must not break the honest case: same cash, relation known at every cut."""
    fills, campaigns = _hundred_pairs()
    store = calibration.SqliteCalibrationStore(
        tmp_path / "walk-forward-honest.sqlite3", config=_production_config()
    )
    store.refresh_from_shadow_fills(Reader(fills, campaigns), as_of=NOW)

    with store._connect() as connection:
        rows = store._observations(connection, KEY, NOW)
        stats = store._statistics(rows)
        assert stats is not None
        assert stats.raw_net_r == pytest.approx(0.8)
        assert store._walk_forward_monotonic(connection, KEY, rows) is True


# ── A5 #4 (S1) · pending order coverage, and an admission history for recorded rows ────────


def test_a_pending_sibling_order_keeps_the_campaign_out_even_when_every_fill_is_closed(tmp_path):
    """``fill_ids`` alone cannot tell a CANCELLED empty leg from one whose order is still live.

    The producer already answers it (``order_coverage_complete`` / ``pending_order_ids``,
    ``infra/trade_campaign_ledger._campaign_order_coverage``). Reading only the fills recorded P as
    a complete campaign sample while Q's entry order was still working.
    """
    closed_parent = "camp-pending-000:leg1:BTCUSDT:LONG"
    pending_parent = "camp-pending-001:leg1:BTCUSDT:LONG"
    campaign = {
        "trade_campaign_id": "camp-pending",
        "layers": [
            {"parent_position_id": closed_parent, "fill_ids": ["e1", "x1"]},
            {"parent_position_id": pending_parent, "fill_ids": []},
        ],
        "order_coverage_complete": False,
        "pending_order_ids": ["entry-q"],
    }
    fills = _closed(
        closed_parent,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=100.0,
    )

    _store_, rows = _folded(tmp_path, "pending-order", fills, (campaign,))

    assert rows == ()


def test_a_covered_campaign_with_a_cancelled_empty_leg_still_folds(tmp_path):
    """The other half of the same contract: covered + nothing pending = a complete sample."""
    closed_parent = "camp-cancelled-000:leg1:BTCUSDT:LONG"
    cancelled_parent = "camp-cancelled-001:leg1:BTCUSDT:LONG"
    campaign = {
        "trade_campaign_id": "camp-cancelled",
        "layers": [
            {"parent_position_id": closed_parent, "fill_ids": ["e1", "x1"]},
            {"parent_position_id": cancelled_parent, "fill_ids": []},
        ],
        "order_coverage_complete": True,
        "pending_order_ids": [],
    }
    fills = _closed(
        closed_parent,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=0.6,
        risk_cash=100.0,
    )

    store, rows = _folded(tmp_path, "cancelled-leg", fills, (campaign,))

    assert [row["position_id"] for row in rows] == [closed_parent]
    (episode,) = store._episodes(rows)
    assert episode.grain == "campaign"


def test_a_pending_order_blocks_even_when_the_producer_reports_coverage_complete(tmp_path):
    """``order_coverage_complete=True`` with a live order still means "not finished yet"."""
    parent = "camp-live-000:leg1:BTCUSDT:LONG"
    campaign = {
        "trade_campaign_id": "camp-live",
        "layers": [{"parent_position_id": parent, "fill_ids": ["e1", "x1"]}],
        "order_coverage_complete": True,
        "pending_order_ids": ["resting-add"],
    }
    fills = _closed(
        parent,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=0.6,
        risk_cash=100.0,
    )

    _store_, rows = _folded(tmp_path, "live-order", fills, (campaign,))

    assert rows == ()


def test_a_projection_without_the_coverage_keys_keeps_the_previous_fill_rule(tmp_path):
    """An older projection shape says nothing about orders, so the fills rule still decides."""
    parent = "camp-oldshape-000:leg1:BTCUSDT:LONG"
    fills = _closed(
        parent,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=0.6,
        risk_cash=100.0,
    )

    store, rows = _folded(
        tmp_path, "old-shape", fills, (_campaign("camp-oldshape", parent),)
    )

    assert [row["position_id"] for row in rows] == [parent]
    (episode,) = store._episodes(rows)
    assert episode.grain == "campaign"


def test_a_late_open_sibling_withdraws_an_already_recorded_row_from_current_statistics(tmp_path):
    """A relation change after the fact must move CURRENT eligibility without rewriting the past.

    P was recorded at T1 as a one-parent campaign. At T2 an open sibling Q joins that campaign, so
    the campaign is no longer a complete sample — P must leave the CURRENT cell statistics. The T1
    answer stays exactly what it was (that is A2 #1), so the two facts coexist as an admission
    history rather than one overwriting the other.
    """
    parent = "camp-late-open-000:leg1:BTCUSDT:LONG"
    sibling = "camp-late-open-001:leg1:BTCUSDT:LONG"
    fills = _closed(
        parent,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=100.0,
    )

    store = _store(tmp_path, "late-open-sibling")
    store.refresh_from_shadow_fills(
        Reader(fills, (_campaign("camp-late-open", parent),)), as_of=NOW
    )
    at_t1 = _rows(store, NOW)
    t1_stats = store._statistics(at_t1)
    assert t1_stats is not None and t1_stats.episode_count == 1
    t1_digest = store._data_digest(at_t1)

    t2 = NOW + timedelta(hours=1)
    store.refresh_from_shadow_fills(
        Reader(
            fills + _open(sibling, opened_at=NOW, risk_cash=100.0),
            (_campaign("camp-late-open", parent, sibling),),
        ),
        as_of=t2,
    )

    # Past: untouched.
    assert store._statistics(_rows(store, NOW)) == t1_stats
    assert store._data_digest(_rows(store, NOW)) == t1_digest
    # Present: the campaign is incomplete, so it contributes nothing.
    assert _rows(store, t2) == ()
    assert store._statistics(_rows(store, t2)) is None


def test_a_withdrawn_row_returns_when_its_campaign_completes(tmp_path):
    """Withdrawal is a WAIT, not a drop — the campaign folds whole once the sibling closes."""
    parent = "camp-return-000:leg1:BTCUSDT:LONG"
    sibling = "camp-return-001:leg1:BTCUSDT:LONG"
    relation = (_campaign("camp-return", parent, sibling),)
    first = _closed(
        parent,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=90.0,
    )

    store = _store(tmp_path, "withdraw-return")
    store.refresh_from_shadow_fills(
        Reader(first, (_campaign("camp-return", parent),)), as_of=NOW
    )
    assert len(_rows(store, NOW)) == 1

    t2 = NOW + timedelta(hours=1)
    store.refresh_from_shadow_fills(
        Reader(first + _open(sibling, opened_at=NOW, risk_cash=10.0), relation), as_of=t2
    )
    assert _rows(store, t2) == ()

    t3 = NOW + timedelta(hours=2)
    store.refresh_from_shadow_fills(
        Reader(
            first
            + _closed(
                sibling,
                opened_at=NOW,
                closed_at=t3 - timedelta(minutes=5),
                net_r=-1.0,
                risk_cash=10.0,
            ),
            relation,
        ),
        as_of=t3,
    )

    rows = _rows(store, t3)
    assert len(rows) == 2
    (episode,) = store._episodes(rows)
    assert episode.episode_id == "camp-return"
    assert episode.grain == "campaign"
    assert episode.net_r == pytest.approx(0.8)


def test_a_conflicting_owner_arriving_later_also_withdraws_the_recorded_row(tmp_path):
    """The same admission history covers ownership corruption, not only an open sibling."""
    parent = "disputed-late:leg1:BTCUSDT:LONG"
    fills = _closed(
        parent,
        opened_at=NOW - timedelta(hours=5),
        closed_at=NOW - timedelta(hours=4),
        net_r=1.0,
        risk_cash=100.0,
    )

    store = _store(tmp_path, "late-conflict")
    store.refresh_from_shadow_fills(
        Reader(fills, (_campaign("camp-A", parent),)), as_of=NOW
    )
    assert len(_rows(store, NOW)) == 1

    t2 = NOW + timedelta(hours=1)
    store.refresh_from_shadow_fills(
        Reader(fills, (_campaign("camp-A", parent), _campaign("camp-B", parent))),
        as_of=t2,
    )

    assert len(_rows(store, NOW)) == 1  # the past is a fact
    assert _rows(store, t2) == ()


# ── A5 #5 · #6 (S1) · the migration's latest-state rule and its re-judgement clock ─────────


def _v1_store_with_transition_history(tmp_path, name, history):
    """A v1 store whose transitions were INSERTED in a different order than they were observed.

    ``history`` = ``[(state, observed_at)]`` in INSERTION order. Nothing else differs from
    ``_armed_v1_store``; the point is only that ``id`` order and ``observed_at`` order disagree.
    """
    path = _armed_v1_store(tmp_path, name, proofs=1)
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("DELETE FROM calibration_transitions")
        for state, observed_at in history:
            cut = observed_at.astimezone(timezone.utc).isoformat()
            # The v1 digest of the sample visible AT that transition's own cut — the migration
            # verifies exactly this, so the fixture has to be as point-in-time as the code is.
            digest = _v1_data_digest(
                connection.execute(
                    "SELECT * FROM calibration_observations "
                    "WHERE observed_at <= ? AND COALESCE(available_at, observed_at) <= ? "
                    "ORDER BY COALESCE(available_at, observed_at), observed_at, position_id",
                    (cut, cut),
                ).fetchall()
            )
            connection.execute(
                "INSERT INTO calibration_transitions (strategy_id, regime, side, style, state, "
                "observed_at, evidence_digest, code_digest, data_digest, config_digest) "
                "VALUES (?, ?, ?, ?, ?, ?, 'v1-evidence', 'calibration-model-v1', ?, ?)",
                (
                    "A_pullback_swing",
                    "trend",
                    "long",
                    "swing",
                    state,
                    cut,
                    digest,
                    calibration._config_digest(_config()),
                ),
            )
        connection.commit()
    return path


def test_the_migration_carries_the_time_latest_state_not_the_last_inserted_row(tmp_path):
    """Reviewer counter-example: ``ARMED@10:00 → DEMOTED@10:01 → late insert ARMED@10:00:30``.

    The true latest state is the 10:01 DEMOTION. Reading the legacy transitions by ``id`` made the
    late-inserted, earlier-observed ARMED win, resurrecting an armed cell with no new approval. The
    migration's latest-state rule must be the normal reader's (``observed_at DESC, id DESC``).
    """
    armed_at = NOW + timedelta(hours=1)
    path = _v1_store_with_transition_history(
        tmp_path,
        "v1-out-of-order",
        [
            ("armed_tiered", armed_at),
            ("demoted", armed_at + timedelta(minutes=1)),
            ("armed_tiered", armed_at + timedelta(seconds=30)),
        ],
    )

    reopened = calibration.SqliteCalibrationStore(
        path, config=_config(), knowledge_clock=lambda: NOW + timedelta(hours=5)
    )

    with reopened._connect() as connection:
        connection.row_factory = sqlite3.Row
        derived = connection.execute(
            "SELECT state, migrated_from_observed_at FROM calibration_transitions "
            "WHERE code_digest = ? ORDER BY id",
            (calibration._CODE_DIGEST,),
        ).fetchall()
    # The cell's gates DO pass on this sample, so a wrongly chosen ARMED would survive the
    # re-judgement — the only thing keeping it demoted is picking the time-latest legacy row.
    assert [row["state"] for row in derived] == ["demoted"]
    assert derived[0]["migrated_from_observed_at"] == (
        armed_at + timedelta(minutes=1)
    ).astimezone(timezone.utc).isoformat()


def test_the_migration_records_its_re_judgement_at_migration_time_with_v1_lineage(tmp_path):
    """A decision made at 12:00 must not be readable as if it had been made at 10:00.

    The v1 ARMED stays exactly where it is (read-only, its own namespace). The v2 re-judgement is a
    NEW event stamped when it was actually made, carrying lineage back to the v1 row it re-judges —
    so a historical v2 read before the migration returns no v2 decision, which is the truth.
    """
    decided_at = NOW + timedelta(hours=1)
    migrated_at = NOW + timedelta(hours=5)
    path = _v1_store_with_transition_history(
        tmp_path, "v1-rejudge-clock", [("armed_tiered", decided_at)]
    )

    reopened = calibration.SqliteCalibrationStore(
        path, config=_config(), knowledge_clock=lambda: migrated_at
    )

    with reopened._connect() as connection:
        connection.row_factory = sqlite3.Row
        (derived,) = connection.execute(
            "SELECT * FROM calibration_transitions WHERE code_digest = ?",
            (calibration._CODE_DIGEST,),
        ).fetchall()
        (legacy,) = connection.execute(
            "SELECT * FROM calibration_transitions WHERE code_digest = 'calibration-model-v1'"
        ).fetchall()
        before = reopened._latest_transition(
            connection, KEY, decided_at + timedelta(minutes=1), inclusive=True
        )
        after = reopened._latest_transition(
            connection, KEY, migrated_at + timedelta(minutes=1), inclusive=True
        )
    # The v1 row is untouched at its own time.
    assert legacy["observed_at"] == decided_at.astimezone(timezone.utc).isoformat()
    # The re-judgement is its own event, at the time it was made, with lineage to the v1 decision.
    assert derived["observed_at"] == migrated_at.astimezone(timezone.utc).isoformat()
    assert derived["migrated_from_code_digest"] == "calibration-model-v1"
    assert derived["migrated_from_observed_at"] == decided_at.astimezone(
        timezone.utc
    ).isoformat()
    # A v2 read BEFORE the migration sees no v2 decision; after it, it sees the re-judgement.
    assert before is None
    assert after is not None and after["state"] == derived["state"]
