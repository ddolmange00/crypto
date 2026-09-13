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

import auto_trade.learn.calibration as calibration
from auto_trade.execute.models import OrderAction
from auto_trade.infra.effect_store import ShadowFillRecord
from auto_trade.scenario.edge import CellKey
from auto_trade.strategy.models import Side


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


def test_a_row_recorded_before_its_relation_existed_stays_position_grain_until_completion(
    tmp_path,
):
    """The one ordering the fold-time gate cannot retract, pinned so it is explicit.

    A position folded BEFORE any campaign claimed it is already a recorded point-in-time fact. If
    the relation then arrives while a sibling is still open, that row stays in the sample at
    POSITION grain — un-recording it would be defect #1 in reverse (a later fact rewriting an
    earlier answer), and it is honestly labelled rather than silently presented as campaign grain.
    The window is narrow in production: ``infra/trade_campaign_ledger.bind_campaign_order`` writes
    the layer at order binding, i.e. before the fill this fold reads, so the relation is normally
    visible no later than the leg it describes. When the sibling finally closes, the campaign
    folds whole and the supplement merges the two (see the completion test above).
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

    t2 = NOW + timedelta(hours=1)
    store.refresh_from_shadow_fills(
        Reader(
            closed_early + _open(sibling, opened_at=NOW, risk_cash=10.0),
            (_campaign("camp-late-relation", early, sibling),),
        ),
        as_of=t2,
    )

    rows = _rows(store, t2)
    (episode,) = store._episodes(rows)
    assert episode.grain == "position"
    assert episode.net_r == pytest.approx(1.0)
    stats = store._statistics(rows)
    assert stats is not None and stats.grain == "position"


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
