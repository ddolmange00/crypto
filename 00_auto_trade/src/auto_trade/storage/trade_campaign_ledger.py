"""Campaign relationships inside the existing effect transaction.

Physical fills and cash remain owned by effect_store; immutable shares allocate
that same economics. The management journal owns only source snapshots and sealed
decision receipts in the same database, with no order execution capability.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields, is_dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from auto_trade.position.intent import ManageIntent
    from auto_trade.position.lifecycle import LifecycleState
    from auto_trade.position.models import ManageDecision, SituationFact, TradeCampaignState, TradeCampaignView
    from auto_trade.position.models import CampaignAddOriginRef
    from auto_trade.risk.models import CampaignExposureTarget, PortfolioRiskSnapshot, VenueBracket

from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.models import OrderAction, OrderKind, CampaignDispatchRef
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.storage.visibility_clock import clock_trails_evidence, stamp_after_cutoff
from auto_trade.setup.models import InventoryLayerRef, TradeCampaignSpec
from auto_trade.execution_costs import RoundTripCostRates
from auto_trade.risk.models import CampaignRiskCapacity
from auto_trade.risk.joint_allocation import (
    entry_stop_risk_cash, campaign_unpaid_cost_per_unit, campaign_remaining_risk_cash,
)
from auto_trade.strategies.models import Side


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def campaign_identity(thesis_root_id: str, scenario_id: str) -> str:
    """Stable ID shared by allocation and the existing first-approval binding."""
    if not thesis_root_id or not scenario_id:
        raise ValueError("campaign requires its declared root and scenario")
    return "campaign-" + _digest(thesis_root_id, scenario_id)


def install_campaign_schema(connection: sqlite3.Connection) -> None:
    for sql in (
        """CREATE TABLE IF NOT EXISTS trade_campaigns_v1 (
            trade_campaign_id TEXT PRIMARY KEY, thesis_root_id TEXT NOT NULL UNIQUE,
            scenario_id TEXT NOT NULL UNIQUE, symbol TEXT NOT NULL, opened_at REAL NOT NULL,
            initial_risk_budget_cash REAL NOT NULL CHECK(initial_risk_budget_cash > 0),
            budget_policy_version TEXT NOT NULL, source_state_digest TEXT,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS inventory_layers_v1 (
            layer_id TEXT PRIMARY KEY, trade_campaign_id TEXT NOT NULL,
            planned_leg_id TEXT NOT NULL, parent_position_id TEXT NOT NULL,
            entry_role TEXT NOT NULL, evidence_digest TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL,
            UNIQUE(trade_campaign_id, parent_position_id, planned_leg_id))""",
        """CREATE TABLE IF NOT EXISTS campaign_order_bindings_v1 (
            client_order_id TEXT PRIMARY KEY, trade_campaign_id TEXT NOT NULL,
            layer_id TEXT NOT NULL, binding_digest TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS layer_fill_attributions_v1 (
            event_id TEXT NOT NULL, layer_id TEXT NOT NULL, parent_position_id TEXT NOT NULL,
            signed_quantity REAL NOT NULL, share REAL NOT NULL CHECK(share > 0 AND share <= 1),
            source_economics_digest TEXT NOT NULL, written_at REAL NOT NULL, visible_at REAL,
            PRIMARY KEY(event_id, layer_id))""",
        """CREATE TABLE IF NOT EXISTS layer_close_selections_v1 (
            client_order_id TEXT PRIMARY KEY, parent_position_id TEXT NOT NULL,
            selected_layer_id TEXT, payload_digest TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS campaign_cash_events_v1 (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT NOT NULL UNIQUE,
            trade_campaign_id TEXT NOT NULL, parent_position_id TEXT NOT NULL,
            realized_pnl_cash REAL NOT NULL, paid_fee_cash REAL NOT NULL,
            signed_funding_cash REAL NOT NULL, cumulative_net_cash REAL NOT NULL,
            loss_high_water_cash REAL NOT NULL CHECK(loss_high_water_cash >= 0),
            source_digest TEXT NOT NULL, available_at REAL NOT NULL,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS campaign_order_costs_v1 (
            client_order_id TEXT PRIMARY KEY, rates_json TEXT NOT NULL,
            unpaid_entry_book_quote REAL NOT NULL CHECK(unpaid_entry_book_quote >= 0),
            cost_digest TEXT NOT NULL, written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS campaign_scenario_aliases_v1 (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT, scenario_id TEXT NOT NULL UNIQUE,
            trade_campaign_id TEXT NOT NULL, owner_digest TEXT NOT NULL,
            declared_thesis_id TEXT NOT NULL, candidate_json TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS campaign_root_successions_v1 (
            predecessor_id TEXT PRIMARY KEY, successor_id TEXT NOT NULL UNIQUE,
            proof_json TEXT NOT NULL, proof_digest TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS campaign_episode_archives_v1 (
            scenario_id TEXT PRIMARY KEY, runtimes_json TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS campaign_management_decisions_v1 (
            trade_campaign_id TEXT NOT NULL, revision INTEGER NOT NULL,
            thesis_root_id TEXT NOT NULL, input_digest TEXT NOT NULL,
            source_cutoff REAL NOT NULL, snapshot_json TEXT NOT NULL,
            decisions_json TEXT NOT NULL, state_after TEXT NOT NULL,
            last_evidence_digest TEXT NOT NULL, last_target_digest TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL, selection_digest TEXT,
            PRIMARY KEY(trade_campaign_id, revision),
            UNIQUE(trade_campaign_id, input_digest))""",
        """CREATE TABLE IF NOT EXISTS campaign_lifecycle_observations_v1 (
            trade_campaign_id TEXT NOT NULL, revision INTEGER NOT NULL,
            thesis_root_id TEXT NOT NULL, physical_digest TEXT NOT NULL,
            source_cutoff REAL NOT NULL, observation_json TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL,
            PRIMARY KEY(trade_campaign_id, revision),
            UNIQUE(trade_campaign_id, physical_digest))""",
        """CREATE TABLE IF NOT EXISTS campaign_add_dispositions_v1 (
            trade_campaign_id TEXT NOT NULL, campaign_revision INTEGER NOT NULL, decision_id TEXT NOT NULL,
            dispatch_ref_json TEXT NOT NULL, origin_ref_json TEXT NOT NULL,
            reason TEXT NOT NULL, target_revision INTEGER NOT NULL, binding_digest TEXT NOT NULL,
            source_cutoff REAL NOT NULL, written_at REAL NOT NULL, visible_at REAL,
            PRIMARY KEY(trade_campaign_id,campaign_revision,decision_id))""",
        "CREATE INDEX IF NOT EXISTS idx_inventory_parent ON inventory_layers_v1(parent_position_id)",
        "CREATE INDEX IF NOT EXISTS idx_layer_fill_parent ON layer_fill_attributions_v1(parent_position_id)",
        "CREATE INDEX IF NOT EXISTS idx_campaign_cash_sequence ON campaign_cash_events_v1(trade_campaign_id, sequence)",
        "CREATE INDEX IF NOT EXISTS idx_campaign_alias_owner ON campaign_scenario_aliases_v1(owner_digest, sequence)",
    ):
        connection.execute(sql)
    if "selection_digest" not in {row[1] for row in connection.execute("PRAGMA table_info(campaign_management_decisions_v1)")}:
        connection.execute("ALTER TABLE campaign_management_decisions_v1 ADD COLUMN selection_digest TEXT")


#: Append-only relations every physical-lifecycle read observes. Row count, sealed count
#: and the max write/seal stamps move on any insert, seal or retention removal, which is
#: the whole vocabulary of change these ledgers have.
_FLAT_KEY_SEALED_RELATIONS = (
    "trade_campaigns_v1", "inventory_layers_v1", "layer_fill_attributions_v1",
    "campaign_order_bindings_v1", "campaign_lifecycle_observations_v1",
    "campaign_scenario_aliases_v1", "campaign_root_successions_v1",
)

#: Current projections ``_flat_source`` joins. These rows are mutated in place, so the key
#: aggregates the exact columns it reads (effect state, execution status/fill/sequence,
#: passive working/version, inventory quantity) instead of only counting rows.
_FLAT_KEY_CURRENT_SQL = (
    "SELECT COUNT(*) FROM execution_order_facts",
    "SELECT COUNT(*),COALESCE(GROUP_CONCAT(state||':'||tally,char(10)),'') FROM "
    "(SELECT state,COUNT(*) AS tally FROM effect_outbox GROUP BY state ORDER BY state)",
    "SELECT COUNT(*),COALESCE(GROUP_CONCAT(status||':'||tally||':'||filled||':'||sequence,char(10)),'') FROM "
    "(SELECT status,COUNT(*) AS tally,SUM(cumulative_filled_quantity) AS filled,"
    "SUM(last_source_sequence) AS sequence FROM execution_projections GROUP BY status ORDER BY status)",
    "SELECT COUNT(*),COALESCE(SUM(version),0),COALESCE(SUM(working),0) FROM passive_order_projections",
    "SELECT COUNT(*),COALESCE(SUM(position_version),0),"
    "COALESCE(GROUP_CONCAT(position_id||'|'||quantity||'|'||side,char(10)),'') "
    "FROM (SELECT * FROM shadow_account_positions ORDER BY position_id)",
)

#: Every relation the key must be able to read before it may claim a settled view.
_FLAT_KEY_RELATIONS = frozenset(_FLAT_KEY_SEALED_RELATIONS) | {
    "effect_transitions_v1", "shadow_account_fills", "shadow_account_positions",
    "execution_order_facts", "effect_outbox", "execution_projections", "passive_order_projections",
}


def seal_campaign_visibility(connection: sqlite3.Connection, visible_at: datetime) -> None:
    for table in ("trade_campaigns_v1", "inventory_layers_v1", "campaign_order_bindings_v1",
                  "layer_fill_attributions_v1", "layer_close_selections_v1", "campaign_cash_events_v1",
                  "campaign_order_costs_v1", "campaign_scenario_aliases_v1", "campaign_root_successions_v1"):
        connection.execute(f"UPDATE {table} SET visible_at = MAX(?, written_at) WHERE visible_at IS NULL",
                           (visible_at.timestamp(),))


@dataclass(frozen=True)
class CampaignIdentity:
    campaign_id: str
    thesis_root_id: str
    origin_scenario_id: str
    source_thesis_id: str
    predecessor_id: str | None = None
    succession_proof_json: str | None = None


class CampaignIdentityUnavailable(ApprovalConflict):
    """No causal proof of a new or inherited budget; no zero/newness fallback."""


def _candidate_owner(candidate: dict) -> str:
    # Runtime permits one active setup for this owner. Geometry and blueprint
    # revisions can refine it, but cannot replenish a trading loss budget.
    return _digest(*(candidate[name] for name in
                     ("symbol", "strategy_id", "side", "style", "blueprint_id")))


def _candidate_record(connection, scenario_id):
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name='scenarios'").fetchone() is None:
        return None
    row = connection.execute("SELECT candidate_json FROM scenarios WHERE scenario_id=?", (scenario_id,)).fetchone()
    if row is None:
        row = connection.execute("SELECT candidate_json FROM campaign_scenario_aliases_v1 WHERE scenario_id=?",
                                 (scenario_id,)).fetchone()
    if row is None and connection.execute("SELECT 1 FROM sqlite_master WHERE name='scenario_candidate_receipts_v1'").fetchone():
        row = connection.execute("SELECT candidate_json FROM scenario_candidate_receipts_v1 WHERE scenario_id=?",
                                 (scenario_id,)).fetchone()
    if row is None and connection.execute("SELECT 1 FROM sqlite_master WHERE name='entry_evidence'").fetchone():
        row = connection.execute("SELECT candidate_json FROM entry_evidence WHERE scenario_id=? ORDER BY recorded_at_us LIMIT 1",
                                 (scenario_id,)).fetchone()
    return None if row is None else json.loads(row[0])


def _candidate_is_known(connection, candidate, *, cutoff):
    scenario_id = candidate["scenario_id"]
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name='scenario_candidate_receipts_v1'").fetchone():
        receipt = connection.execute("SELECT * FROM scenario_candidate_receipts_v1 WHERE scenario_id=?", (scenario_id,)).fetchone()
        if receipt is not None:
            return (receipt["visible_at"] is not None and max(receipt["written_at"], receipt["visible_at"]) <= cutoff
                    and json.loads(receipt["candidate_json"]) == candidate)
    # Exact already-sealed evidence may prove a legacy declaration. It is never
    # manufactured from candidate.created_at or from the current read clock.
    alias = connection.execute("SELECT * FROM campaign_scenario_aliases_v1 WHERE scenario_id=?", (scenario_id,)).fetchone()
    if alias is not None:
        return (alias["visible_at"] is not None and max(alias["written_at"], alias["visible_at"]) <= cutoff
                and json.loads(alias["candidate_json"]) == candidate)
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name='entry_evidence'").fetchone():
        return any(row["visible_at_us"] is not None
            and max(row["recorded_at_us"], row["visible_at_us"]) / 1e6 <= cutoff
            and json.loads(row["candidate_json"]) == candidate for row in connection.execute(
                "SELECT candidate_json,recorded_at_us,visible_at_us FROM entry_evidence WHERE scenario_id=?", (scenario_id,)))
    return False


def archive_campaign_episodes(connection, scenario_ids, *, clock):
    """Keep the exact pruned lifecycle, in the scenario cleanup transaction."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name='campaign_episode_archives_v1'").fetchone() is None:
        return False
    from auto_trade.storage.visibility_clock import attest_visibility_clock
    changed = False
    for scenario_id in scenario_ids:
        alias = connection.execute("SELECT 1 FROM campaign_scenario_aliases_v1 WHERE scenario_id=?", (scenario_id,)).fetchone()
        if alias is None:
            continue
        rows = connection.execute("SELECT leg_id,runtime_json FROM scenario_legs WHERE scenario_id=? ORDER BY leg_id",
                                  (scenario_id,)).fetchall()
        if not rows:
            continue
        encoded = json.dumps([tuple(row) for row in rows], separators=(",", ":"), allow_nan=False)
        prior = connection.execute("SELECT runtimes_json,visible_at FROM campaign_episode_archives_v1 WHERE scenario_id=?",
                                   (scenario_id,)).fetchone()
        if prior is not None:
            if prior[0] != encoded:
                raise ApprovalConflict("campaign archived lifecycle changed")
            changed = changed or prior[1] is None
            continue
        actual = clock()
        if actual.tzinfo is None or actual.utcoffset() is None:
            raise ValueError("campaign episode clock must be aware")
        attest_visibility_clock(connection, "campaign_episodes", actual.timestamp())
        connection.execute("INSERT INTO campaign_episode_archives_v1 VALUES (?,?,?,NULL)",
                           (scenario_id, encoded, actual.timestamp()))
        changed = True
    return changed


def _completed_root_proof(connection, campaign_id, *, cutoff):
    """Prove the physical episode is settled; an empty display is not this proof."""
    from auto_trade.storage.exposure_targets import _assert_runtime_visible
    try:
        _assert_runtime_visible(connection, datetime.fromtimestamp(cutoff, timezone.utc))
    except ApprovalConflict:
        return None
    aliases = connection.execute("SELECT * FROM campaign_scenario_aliases_v1 WHERE trade_campaign_id=? ORDER BY sequence",
                                 (campaign_id,)).fetchall()
    if not aliases:
        return None
    runtimes, orders, terminal_facts, funding_proofs, closed_at = [], [], [], [], 0.0
    for alias in aliases:
        if alias["visible_at"] is None or max(alias["written_at"], alias["visible_at"]) > cutoff:
            return None
        payload = json.loads(alias["candidate_json"])
        rows = connection.execute("SELECT leg_id,runtime_json FROM scenario_legs WHERE scenario_id=? ORDER BY leg_id",
                                  (alias["scenario_id"],)).fetchall()
        if not rows:
            archived = connection.execute("SELECT * FROM campaign_episode_archives_v1 WHERE scenario_id=?",
                                          (alias["scenario_id"],)).fetchone()
            if archived is None or archived["visible_at"] is None or max(archived["written_at"], archived["visible_at"]) > cutoff:
                return None
            rows = json.loads(archived["runtimes_json"])
        entry_ids = {leg["leg_id"] for leg in payload["legs"] if leg["role"] != "add"}
        states = {row[0]: json.loads(row[1]) for row in rows if row[0] in entry_ids}
        # A deleted or incomplete lifecycle is unknown, not a new-root grant.
        if not entry_ids or set(states) != entry_ids:
            return None
        for leg_id, state in states.items():
            if state["state"] not in {"filled", "invalidated", "expired", "risk_denied"}:
                return None
            at = datetime.fromisoformat(state["last_occurred_at"]).timestamp()
            if at > cutoff:
                return None
            closed_at = max(closed_at, at)
            runtimes.append((alias["scenario_id"], leg_id, state))
        rows = connection.execute("SELECT o.client_order_id,o.state,p.status,p.last_observed_at,p.cumulative_filled_quantity,"
            "pp.client_order_id AS passive_id "
            "FROM effect_outbox o JOIN execution_order_facts f USING(client_order_id) "
            "LEFT JOIN execution_projections p USING(client_order_id) LEFT JOIN passive_order_projections pp USING(client_order_id) "
            "WHERE f.scenario_id=? ORDER BY o.client_order_id",
            (alias["scenario_id"],)).fetchall()
        for row in rows:
            denied_zero = (row["state"] == "denied" and row["cumulative_filled_quantity"] == 0 and row["passive_id"] is None)
            if not denied_zero and row["status"] not in {"filled", "canceled", "rejected", "expired"}:
                return None
            terminals = connection.execute("SELECT entity_kind,to_state,available_at,written_at,visible_at "
                "FROM effect_transitions_v1 WHERE client_order_id=? "
                "AND to_state IN ('filled','canceled','rejected','expired','denied','released','consumed') "
                "ORDER BY available_at,transition_id", (row["client_order_id"],)).fetchall()
            if not terminals:
                return None
            for fact in terminals:
                if fact["visible_at"] is None or max(fact["available_at"], fact["written_at"], fact["visible_at"]) > cutoff:
                    return None
                closed_at = max(closed_at, fact["available_at"], fact["written_at"], fact["visible_at"])
                terminal_facts.append((row["client_order_id"],) + tuple(fact))
            orders.append(tuple(row))
    parents = connection.execute("SELECT DISTINCT parent_position_id FROM inventory_layers_v1 WHERE trade_campaign_id=?",
                                 (campaign_id,)).fetchall()
    physical_ids = set()
    for parent in parents:
        row = connection.execute("SELECT quantity FROM shadow_account_positions WHERE position_id=?", (parent[0],)).fetchone()
        if row is not None and row[0] != 0:
            return None
        if connection.execute("SELECT 1 FROM shadow_account_fills WHERE position_id=? "
                "AND action IN ('reduce','protect') AND funding_complete<>1 LIMIT 1", (parent[0],)).fetchone():
            return None
        closing_fills = connection.execute("SELECT event_id,base_funding_complete,available_at,visible_at "
            "FROM shadow_account_fills WHERE position_id=? AND action IN ('reduce','protect')", (parent[0],)).fetchall()
        for fill in closing_fills:
            # A no-cash coverage completion still changes when the root became
            # fully settled. The current funding_complete flag is not a receipt.
            revisions = connection.execute("SELECT * FROM shadow_fill_economics_revisions_v1 WHERE event_id=?",
                                           (fill["event_id"],)).fetchall()
            if revisions:
                completed = []
                for revision in revisions:
                    if revision["visible_at"] is None:
                        return None
                    at = max(datetime.fromisoformat(revision["available_at"]).timestamp(),
                             datetime.fromisoformat(revision["written_at"]).timestamp(), revision["visible_at"])
                    if at > cutoff:
                        return None
                    completed.append((at, revision))
                latest_at = max(at for at, _ in completed)
                latest = [revision for at, revision in completed if at == latest_at]
                if any(revision["funding_complete"] != 1 for revision in latest):
                    return None
                closed_at = max(closed_at, latest_at)
                funding_proofs.extend(dict(revision) for revision in sorted(latest, key=lambda r: r["revision_id"]))
            else:
                if fill["base_funding_complete"] != 1 or fill["available_at"] is None or fill["visible_at"] is None:
                    return None
                at = max(datetime.fromisoformat(fill["available_at"]).timestamp(), fill["visible_at"])
                if at > cutoff:
                    return None
                closed_at = max(closed_at, at)
                funding_proofs.append(dict(fill))
        physical_ids.update("fill:" + row[0] for row in connection.execute(
            "SELECT event_id FROM shadow_account_fills WHERE position_id=?", (parent[0],)))
    if connection.execute("SELECT 1 FROM risk_reservations r JOIN effect_approvals a USING(reservation_id) "
        "JOIN campaign_order_bindings_v1 b USING(client_order_id) WHERE b.trade_campaign_id=? "
        "AND r.state NOT IN ('released','consumed') LIMIT 1", (campaign_id,)).fetchone():
        return None
    cash = connection.execute("SELECT event_key,available_at,written_at,visible_at,source_digest FROM campaign_cash_events_v1 "
                              "WHERE trade_campaign_id=? ORDER BY sequence", (campaign_id,)).fetchall()
    if physical_ids != {row["event_key"] for row in cash if row["event_key"].startswith("fill:")}:
        return None
    for row in cash:
        if row["visible_at"] is None or max(row["available_at"], row["written_at"], row["visible_at"]) > cutoff:
            return None
        closed_at = max(closed_at, row["available_at"], row["written_at"], row["visible_at"])
    return {"predecessor_id": campaign_id, "closed_at": closed_at, "runtimes": runtimes,
            "orders": orders, "terminal_facts": terminal_facts, "funding_proofs": funding_proofs,
            "cash": [tuple(row) for row in cash]}


def resolve_campaign_identity(connection: sqlite3.Connection, *, scenario_id: str,
        symbol: str, side: Side, as_of: datetime, preparing: bool = False) -> CampaignIdentity | None:
    """Read the canonical root and its immutable declaration alias in one snapshot.

    A fresh closed setup can follow a fully settled episode. Every geometry refresh,
    partial close, cancel race and re-add inside an episode retains its original B/L.
    Approval prepare re-runs this same resolver before binding the alias atomically.
    """
    if not connection.in_transaction:
        raise RuntimeError("campaign identity requires a coherent caller transaction")
    if as_of.tzinfo is None or as_of.utcoffset() is None or not isinstance(side, Side):
        raise ValueError("campaign identity requires typed side and aware cutoff")
    cutoff = as_of.timestamp()
    candidate = _candidate_record(connection, scenario_id)
    direct = connection.execute("SELECT c.* FROM trade_campaigns_v1 c LEFT JOIN campaign_scenario_aliases_v1 a "
        "USING(trade_campaign_id) WHERE c.scenario_id=? OR a.scenario_id=? LIMIT 1", (scenario_id, scenario_id)).fetchone()
    if candidate is not None and (candidate["symbol"], candidate["side"]) != (symbol, side.value):
        raise ApprovalConflict("campaign candidate identity mismatch")
    if candidate is not None and datetime.fromisoformat(candidate["created_at"]).timestamp() > cutoff:
        raise CampaignIdentityUnavailable("campaign candidate is from the future")
    if candidate is not None and not _candidate_is_known(connection, candidate, cutoff=cutoff):
        raise CampaignIdentityUnavailable("campaign candidate receipt is unavailable")
    if direct is not None:
        if direct["symbol"] != symbol:
            raise ApprovalConflict("campaign symbol mismatch")
        source = direct["thesis_root_id"] if candidate is None else candidate["thesis_plan"]["thesis_id"]
        return CampaignIdentity(direct["trade_campaign_id"], direct["thesis_root_id"], direct["scenario_id"], source)
    if candidate is None:
        return None
    root = candidate["thesis_plan"]["thesis_id"]
    fresh = CampaignIdentity(campaign_identity(root, scenario_id), root, scenario_id, root)
    latest = connection.execute("SELECT a.*,c.thesis_root_id,c.scenario_id AS origin_scenario_id "
        "FROM campaign_scenario_aliases_v1 a JOIN trade_campaigns_v1 c USING(trade_campaign_id) "
        "WHERE a.owner_digest=? ORDER BY a.sequence DESC LIMIT 1", (_candidate_owner(candidate),)).fetchone()
    if latest is None:
        legacy = connection.execute("SELECT c.* FROM trade_campaigns_v1 c WHERE c.symbol=? "
            "AND NOT EXISTS (SELECT 1 FROM campaign_scenario_aliases_v1 a WHERE a.trade_campaign_id=c.trade_campaign_id)",
            (symbol,)).fetchall()
        matching = []
        for previous in legacy:
            old = _candidate_record(connection, previous["scenario_id"])
            if old is None:
                raise CampaignIdentityUnavailable("legacy campaign owner is unproven")
            if _candidate_owner(old) == _candidate_owner(candidate):
                matching.append(previous)
        if len(matching) > 1:
            raise CampaignIdentityUnavailable("legacy owner has multiple unproven roots")
        if matching:
            previous = matching[0]
            return CampaignIdentity(previous["trade_campaign_id"], previous["thesis_root_id"], previous["scenario_id"], root)
        return fresh
    if latest["visible_at"] is None or max(latest["written_at"], latest["visible_at"]) > cutoff:
        raise CampaignIdentityUnavailable("campaign root predecessor is not visible")
    original = json.loads(latest["candidate_json"])
    source, old_source = candidate.get("closed_setup_source_digest"), original.get("closed_setup_source_digest")
    source_at = candidate.get("closed_setup_at")
    proof = None if not source or not old_source or source == old_source or source_at is None else (
        _completed_root_proof(connection, latest["trade_campaign_id"], cutoff=cutoff))
    if proof is not None and proof["closed_at"] < datetime.fromisoformat(source_at).timestamp() <= cutoff:
        proof.update(old_source=old_source, new_source=source, new_setup_at=source_at)
        return CampaignIdentity(fresh.campaign_id, root, scenario_id, root, latest["trade_campaign_id"],
                                json.dumps(proof, sort_keys=True, separators=(",", ":"), allow_nan=False))
    return CampaignIdentity(latest["trade_campaign_id"], latest["thesis_root_id"], latest["origin_scenario_id"], root)


def bind_campaign_cost(connection: sqlite3.Connection, order, *, rates: RoundTripCostRates,
                       unpaid_entry_book_quote: float, written_at: datetime) -> None:
    """Bind the existing sizing model's unpaid costs to this physical approval."""
    if not isinstance(rates, RoundTripCostRates):
        raise ValueError("campaign cost rates must be the shared execution cost contract")
    amount = unpaid_entry_book_quote
    if isinstance(amount, bool) or not math.isfinite(amount) or amount < 0:
        raise ValueError("unpaid entry book cost must be known, finite and nonnegative")
    encoded = json.dumps(asdict(rates), sort_keys=True, separators=(",", ":"))
    digest = _digest(order.payload_digest, encoded, amount)
    prior = connection.execute("SELECT cost_digest FROM campaign_order_costs_v1 WHERE client_order_id=?",
                               (order.client_order_id,)).fetchone()
    if prior:
        if prior[0] != digest:
            raise ApprovalConflict("campaign cost contract changed on retry")
        return
    connection.execute("INSERT INTO campaign_order_costs_v1 VALUES (?,?,?,?,?,NULL)",
        (order.client_order_id, encoded, amount, digest, max(written_at, order.approved_at).timestamp()))


def read_campaign_capacity(connection: sqlite3.Connection, *, scenario_id: str,
        symbol: str, side: Side, as_of: datetime, portfolio_version: int,
        rates: RoundTripCostRates, exclude_client_order_id: str | None = None,
        preparing: bool = False) -> CampaignRiskCapacity | None:
    """One caller-owned account snapshot; this does not reserve or approve anything.

    Closed parents remain in the root's cash ownership. Pending includes every
    unreleased reservation, including cancel-pending. The increment under review
    is excluded by exact order ID, never by symbol, scenario, or reservation group.
    """
    if not connection.in_transaction:
        raise RuntimeError("campaign capacity requires a coherent caller transaction")
    if not isinstance(rates, RoundTripCostRates) or not isinstance(side, Side):
        raise ValueError("campaign capacity requires typed side and cost policy")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("campaign capacity cutoff must be aware")
    cutoff = as_of.timestamp()
    try:
        identity = resolve_campaign_identity(connection, scenario_id=scenario_id, symbol=symbol, side=side,
                                             as_of=as_of, preparing=preparing)
    except CampaignIdentityUnavailable:
        candidate = _candidate_record(connection, scenario_id)
        if candidate is None:
            return None
        root = candidate["thesis_plan"]["thesis_id"]
        return CampaignRiskCapacity(thesis_root_id=root, as_of=as_of, portfolio_version=portfolio_version,
            availability="unavailable", initial_risk_budget_cash=None, loss_high_water_cash=None,
            active_stop_risk_cash=None, pending_risk_cash=None, remaining_cost_tail_cash=None,
            source_scenario_id=scenario_id, source_thesis_id=root)
    if identity is None:
        return None  # Explicit legacy-unattributed API, not evidence of a new root.
    source = ({} if _candidate_record(connection, scenario_id) is None else
              dict(source_scenario_id=scenario_id, source_thesis_id=identity.source_thesis_id))
    campaign = connection.execute("SELECT * FROM trade_campaigns_v1 WHERE trade_campaign_id=?",
                                  (identity.campaign_id,)).fetchone()
    if campaign is None:
        return CampaignRiskCapacity(thesis_root_id=identity.thesis_root_id, as_of=as_of, portfolio_version=portfolio_version,
            availability="new", initial_risk_budget_cash=None, loss_high_water_cash=0.0,
            active_stop_risk_cash=0.0, pending_risk_cash=0.0, remaining_cost_tail_cash=0.0, **source)
    if campaign["symbol"] != symbol:
        raise ApprovalConflict("campaign symbol mismatch")
    root, campaign_id = campaign["thesis_root_id"], campaign["trade_campaign_id"]
    common = dict(thesis_root_id=root, as_of=as_of, portfolio_version=portfolio_version,
                  initial_risk_budget_cash=float(campaign["initial_risk_budget_cash"]), **source)
    def unknown():
        return CampaignRiskCapacity(**common, availability="unavailable", loss_high_water_cash=None,
            active_stop_risk_cash=None, pending_risk_cash=None, remaining_cost_tail_cash=None)
    if (max(campaign["opened_at"], campaign["written_at"]) > cutoff
            or (not preparing and (campaign["visible_at"] is None or campaign["visible_at"] > cutoff))):
        return unknown()
    alias = connection.execute("SELECT written_at,visible_at FROM campaign_scenario_aliases_v1 WHERE scenario_id=?",
                               (scenario_id,)).fetchone()
    if alias is not None and (alias[0] > cutoff or (not preparing and (alias[1] is None or alias[1] > cutoff))):
        return unknown()
    owners = connection.execute("SELECT DISTINCT parent_position_id FROM inventory_layers_v1 "
                                "WHERE trade_campaign_id=?", (campaign_id,)).fetchall()
    cash = connection.execute("SELECT * FROM campaign_cash_events_v1 WHERE trade_campaign_id=? "
                              "ORDER BY sequence DESC LIMIT 1", (campaign_id,)).fetchone()
    if cash is not None and (max(cash["available_at"], cash["written_at"]) > cutoff
            or cash["visible_at"] is None or cash["visible_at"] > cutoff):
        return unknown()
    active, pending, tail = [], [], []
    physical_count = 0
    for owner in owners:
        parent_id = owner[0]
        physical_count += connection.execute("SELECT COUNT(*) FROM shadow_account_fills WHERE position_id=?",
                                             (parent_id,)).fetchone()[0]
        position = connection.execute("SELECT * FROM shadow_account_positions WHERE position_id=?", (parent_id,)).fetchone()
        if position is None:
            continue
        parent_side = Side(position["side"])
        stop_rows = connection.execute("SELECT f.stop_price FROM execution_order_facts f "
            "JOIN effect_outbox o USING(client_order_id) JOIN execution_projections p USING(client_order_id) "
            "WHERE f.scenario_id || ':' || f.leg_id || ':' || f.symbol || ':' || f.position_side = ? "
            "AND o.action=? AND f.order_kind=? AND f.stop_price IS NOT NULL "
            "AND p.status IN (?,?)", (parent_id, OrderAction.PROTECT.value, OrderKind.STOP_MARKET.value,
                                      ExecutionStatus.NEW.value, ExecutionStatus.PARTIALLY_FILLED.value)).fetchall()
        if not stop_rows:
            return unknown()
        stop = (max if parent_side is Side.LONG else min)(float(r[0]) for r in stop_rows)
        quantity = float(position["quantity"])
        active.append(entry_stop_risk_cash(quantity=quantity, entry_price=float(position["average_entry_price"]),
                                           stop_price=stop, side=parent_side))
        tail.append(quantity * campaign_unpaid_cost_per_unit(side=parent_side, rates=rates,
            stop_price=stop, entry_price=None, unpaid_entry_book_quote=0.0))
    recorded_count = connection.execute("SELECT COUNT(*) FROM campaign_cash_events_v1 "
        "WHERE trade_campaign_id=? AND event_key LIKE 'fill:%'", (campaign_id,)).fetchone()[0]
    if recorded_count != physical_count:
        return unknown()  # No invented cash history for a legacy attribution.
    reservations = connection.execute("SELECT r.*, f.order_quantity, f.reference_price, f.stop_price, "
        "c.rates_json, c.unpaid_entry_book_quote, c.written_at AS cost_written_at, "
        "c.visible_at AS cost_visible_at FROM campaign_order_bindings_v1 b "
        "JOIN effect_approvals a USING(client_order_id) JOIN risk_reservations r USING(reservation_id) "
        "JOIN execution_order_facts f USING(client_order_id) LEFT JOIN campaign_order_costs_v1 c USING(client_order_id) "
        "WHERE b.trade_campaign_id=? AND r.state NOT IN ('released','consumed') "
        "AND (? IS NULL OR b.client_order_id<>?)", (campaign_id, exclude_client_order_id, exclude_client_order_id)).fetchall()
    for reservation in reservations:
        if (reservation["rates_json"] is None or reservation["stop_price"] is None
                or reservation["cost_written_at"] > cutoff or reservation["cost_visible_at"] is None
                or reservation["cost_visible_at"] > cutoff):
            return unknown()
        residual_risk = reservation["residual_risk_cash"]
        residual_notional = reservation["residual_notional"]
        pending.append(float(reservation["risk_cash"] if residual_risk is None else residual_risk))
        fraction = 1.0 if residual_notional is None else float(residual_notional) / float(reservation["notional"])
        unit = campaign_unpaid_cost_per_unit(side=Side(reservation["side"]),
            rates=RoundTripCostRates(**json.loads(reservation["rates_json"])),
            stop_price=float(reservation["stop_price"]), entry_price=float(reservation["reference_price"]),
            unpaid_entry_book_quote=float(reservation["unpaid_entry_book_quote"]))
        tail.append(float(reservation["order_quantity"]) * fraction * unit)
    return CampaignRiskCapacity(**common, availability="known",
        loss_high_water_cash=0.0 if cash is None else float(cash["loss_high_water_cash"]),
        active_stop_risk_cash=math.fsum(active), pending_risk_cash=math.fsum(pending),
        remaining_cost_tail_cash=math.fsum(tail))


def campaign_order_budget_denial(connection: sqlite3.Connection, *, client_order_id: str,
                                 as_of: datetime, portfolio_version: int,
                                 preparing: bool = False) -> str | None:
    """Recheck a prepared increment under the existing effect write fence.

    Its active fills stay active; its exact pending remainder is excluded from
    the root read and added ONCE below. Cancellation requests retain that risk.
    No rejection resizes a previously approved order or blocks a reduce order.
    """
    binding = connection.execute("SELECT 1 FROM campaign_order_bindings_v1 WHERE client_order_id=?",
                                 (client_order_id,)).fetchone()
    if binding is None:
        return None  # No inferred attribution or new budget for a legacy order.
    if not preparing:
        from auto_trade.storage.exposure_targets import _assert_runtime_visible
        try:
            _assert_runtime_visible(connection, as_of)
        except ApprovalConflict:
            return "campaign_runtime_not_visible"
    row = connection.execute("SELECT f.*, r.group_risk_cap_cash, r.risk_cash, r.residual_risk_cash, "
        "r.notional, r.residual_notional, r.state AS reservation_state, c.rates_json, "
        "c.unpaid_entry_book_quote, c.written_at AS cost_written_at, c.visible_at AS cost_visible_at "
        "FROM execution_order_facts f JOIN effect_approvals a USING(client_order_id) "
        "JOIN risk_reservations r USING(reservation_id) LEFT JOIN campaign_order_costs_v1 c USING(client_order_id) "
        "WHERE f.client_order_id=?", (client_order_id,)).fetchone()
    if row is None or row["rates_json"] is None or row["stop_price"] is None:
        return "campaign_cost_unavailable"
    if row["reservation_state"] in ("released", "consumed"):
        return "campaign_reservation_released"
    if row["cost_written_at"] > as_of.timestamp():
        return "campaign_cost_from_future"
    if not preparing and (row["cost_visible_at"] is None or row["cost_visible_at"] > as_of.timestamp()):
        return "campaign_cost_not_visible"
    rates = RoundTripCostRates(**json.loads(row["rates_json"]))
    side = Side(row["position_side"])
    capacity = read_campaign_capacity(connection, scenario_id=row["scenario_id"], symbol=row["symbol"],
        side=side, as_of=as_of, portfolio_version=portfolio_version, rates=rates,
        exclude_client_order_id=client_order_id, preparing=preparing)
    if capacity is None:
        return "campaign_root_unavailable"
    remaining = campaign_remaining_risk_cash(capacity,
        current_group_budget_cash=float(row["group_risk_cap_cash"]))
    if remaining is None:
        return "campaign_risk_unavailable"
    fraction = (1.0 if row["residual_notional"] is None else
                float(row["residual_notional"]) / float(row["notional"]))
    quantity = float(row["order_quantity"]) * fraction
    pending_risk = float(row["risk_cash"] if row["residual_risk_cash"] is None else row["residual_risk_cash"])
    unit_cost = campaign_unpaid_cost_per_unit(side=side, rates=rates,
        stop_price=float(row["stop_price"]), entry_price=float(row["reference_price"]),
        unpaid_entry_book_quote=float(row["unpaid_entry_book_quote"]))
    if unit_cost is None:
        return "campaign_cost_unavailable"
    if pending_risk + quantity * unit_cost > remaining + 1e-9:
        return "campaign_budget_exceeded"
    return None


def record_campaign_cash_event(connection: sqlite3.Connection, *, position_id: str,
        event_key: str, realized_pnl_cash: float, paid_fee_cash: float,
        signed_funding_cash: float, source_digest: str, available_at: datetime,
        written_at: datetime) -> None:
    """Fold a UNIQUE physical cash event inside its existing account transaction.

    The sequence is actual cash-book commit order, including late funding receipts.
    Profits cannot erase an earlier loss high-water mark. Learning allocations are
    deliberately absent: their entry fees/funding already have physical cash events.
    """
    if not connection.in_transaction:
        raise RuntimeError("campaign cash must share the physical cash transaction")
    for amount in (realized_pnl_cash, paid_fee_cash, signed_funding_cash):
        if isinstance(amount, bool) or not math.isfinite(amount):
            raise ValueError("campaign cash must be finite")
    if paid_fee_cash < 0 or not event_key or not source_digest:
        raise ValueError("campaign cash requires nonnegative paid fee and source identity")
    for instant in (available_at, written_at):
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("campaign cash clocks must be timezone aware")
    owners = connection.execute(
        "SELECT DISTINCT trade_campaign_id FROM inventory_layers_v1 WHERE parent_position_id = ?",
        (position_id,),
    ).fetchall()
    if not owners:
        return  # Legacy-unattributed cash remains in its physical account ledger.
    if len(owners) != 1:
        raise ApprovalConflict("physical parent belongs to multiple campaigns")
    campaign_id = owners[0][0]
    digest = _digest(event_key, position_id, campaign_id, realized_pnl_cash,
                     paid_fee_cash, signed_funding_cash, source_digest)
    prior = connection.execute(
        "SELECT source_digest FROM campaign_cash_events_v1 WHERE event_key = ?", (event_key,),
    ).fetchone()
    if prior is not None:
        if prior[0] != digest:
            raise ApprovalConflict("campaign cash event conflict")
        return
    previous = connection.execute(
        "SELECT cumulative_net_cash, loss_high_water_cash, written_at FROM campaign_cash_events_v1 "
        "WHERE trade_campaign_id = ? ORDER BY sequence DESC LIMIT 1", (campaign_id,),
    ).fetchone()
    net = math.fsum((0.0 if previous is None else previous[0], realized_pnl_cash,
                    -paid_fee_cash, signed_funding_cash))
    loss = max(0.0 if previous is None else previous[1], max(0.0, -net))
    if not math.isfinite(net) or not math.isfinite(loss):
        raise ValueError("campaign cash accumulation overflow")
    connection.execute(
        "INSERT INTO campaign_cash_events_v1 (event_key, trade_campaign_id, parent_position_id, "
        "realized_pnl_cash, paid_fee_cash, signed_funding_cash, cumulative_net_cash, "
        "loss_high_water_cash, source_digest, available_at, written_at, visible_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (event_key, campaign_id, position_id, realized_pnl_cash, paid_fee_cash, signed_funding_cash,
         net, loss, digest, available_at.timestamp(), max(written_at.timestamp(),
             available_at.timestamp(), float('-inf') if previous is None else previous[2])),
    )


def record_campaign_funding(connection: sqlite3.Connection, *, position_id: str,
                            settlement_grid: int, written_at: datetime) -> None:
    """Read the exact newly inserted settlement; never charge a learning allocation."""
    source = connection.execute(
        "SELECT * FROM shadow_funding_settlements WHERE position_id = ? AND settlement_grid = ?",
        (position_id, settlement_grid),
    ).fetchone()
    if source is None:
        raise ApprovalConflict("campaign funding has no physical settlement")
    available = source["available_at"]
    if available is None:
        raise ApprovalConflict("campaign funding has no recorded cash availability")
    record_campaign_cash_event(connection, position_id=position_id,
        event_key=f"funding:{position_id}:{settlement_grid}", realized_pnl_cash=0.0,
        paid_fee_cash=0.0, signed_funding_cash=float(source["funding_amount"]),
        source_digest=source["source_digest"] or _digest("legacy_cash", tuple(source)),
        available_at=datetime.fromisoformat(available), written_at=written_at)


def bind_campaign_order(connection: sqlite3.Connection, order, reservation, *,
                        position_id: str, planned_add_leg_id: str | None,
                        written_at: datetime, spec: TradeCampaignSpec | None = None,
                        layer: InventoryLayerRef | None = None) -> None:
    """Bind a newly prepared approval; retry cannot change a root, layer or budget.

The production source is the immutable candidate already stored in runtime.sqlite3.
Explicit typed inputs support isolated integration/replay assemblies. Existing orders
without provenance are never silently migrated from today's candidate.
"""
    prior_binding = connection.execute(
        "SELECT * FROM campaign_order_bindings_v1 WHERE client_order_id = ?",
        (order.client_order_id,),
    ).fetchone()
    campaign = connection.execute(
        "SELECT * FROM trade_campaigns_v1 WHERE scenario_id = ?", (order.scenario_id,),
    ).fetchone()
    identity, candidate = None, _candidate_record(connection, order.scenario_id)
    if spec is None or candidate is not None:
        identity = resolve_campaign_identity(connection, scenario_id=order.scenario_id,
            symbol=order.symbol, side=order.side, as_of=max(written_at, order.approved_at), preparing=True)
        if identity is not None:
            if spec is not None and (spec.trade_campaign_id, spec.thesis_root_id) != (
                    identity.campaign_id, identity.thesis_root_id):
                raise ApprovalConflict("explicit campaign cannot replace the declared root")
            campaign = connection.execute("SELECT * FROM trade_campaigns_v1 WHERE trade_campaign_id=?",
                                          (identity.campaign_id,)).fetchone()
    if campaign is None and spec is None:
        # A legacy parent cannot acquire a new budget merely by submitting an ADD.
        if order.action is OrderAction.ADD:
            return
        if candidate is None or identity is None:
            return
        if (candidate["symbol"], candidate["side"]) != (order.symbol, order.side.value):
            raise ApprovalConflict("campaign candidate/order identity mismatch")
        root = identity.thesis_root_id
        refs = candidate["thesis_plan"]["evidence_refs"]
        source = next((ref.split(":", 1)[1] for ref in refs if ref.startswith("market_state:")), None)
        spec = TradeCampaignSpec(identity.campaign_id, order.symbol,
                                 root, order.approved_at, reservation.group_risk_cap_cash,
                                 order.policy_version, source)
    if campaign is None:
        if spec is None:
            return
        if spec.symbol != order.symbol or spec.opened_at > order.approved_at:
            raise ApprovalConflict("campaign identity/time does not match approval")
        if spec.initial_risk_budget_cash > reservation.group_risk_cap_cash + 1e-9:
            raise ApprovalConflict("campaign budget exceeds first approved group budget")
        existing_root = connection.execute(
            "SELECT * FROM trade_campaigns_v1 WHERE thesis_root_id = ? OR trade_campaign_id = ?",
            (spec.thesis_root_id, spec.trade_campaign_id),
        ).fetchone()
        if existing_root is not None:
            raise ApprovalConflict("campaign root already belongs to another episode")
        connection.execute(
            "INSERT INTO trade_campaigns_v1 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (spec.trade_campaign_id, spec.thesis_root_id, order.scenario_id, spec.symbol,
             spec.opened_at.timestamp(), spec.initial_risk_budget_cash, spec.budget_policy_version,
             spec.source_state_digest, max(written_at, spec.opened_at).timestamp()),
        )
        campaign = connection.execute(
            "SELECT * FROM trade_campaigns_v1 WHERE scenario_id = ?", (order.scenario_id,),
        ).fetchone()
    elif spec is not None:
        expected = (spec.trade_campaign_id, spec.thesis_root_id, spec.symbol,
                    spec.initial_risk_budget_cash, spec.budget_policy_version, spec.source_state_digest)
        actual = tuple(campaign[name] for name in ("trade_campaign_id", "thesis_root_id", "symbol",
                       "initial_risk_budget_cash", "budget_policy_version", "source_state_digest"))
        if expected != actual:
            raise ApprovalConflict("campaign immutable specification conflict")
    if campaign["symbol"] != order.symbol:
        raise ApprovalConflict("campaign symbol mismatch")
    if candidate is not None:
        encoded = json.dumps(candidate, sort_keys=True, separators=(",", ":"), allow_nan=False)
        alias = connection.execute("SELECT * FROM campaign_scenario_aliases_v1 WHERE scenario_id=?",
                                   (order.scenario_id,)).fetchone()
        fields = (campaign["trade_campaign_id"], _candidate_owner(candidate),
                  candidate["thesis_plan"]["thesis_id"], encoded)
        if alias is not None and tuple(alias[name] for name in
                ("trade_campaign_id", "owner_digest", "declared_thesis_id", "candidate_json")) != fields:
            raise ApprovalConflict("campaign declaration alias changed")
        if alias is None:
            connection.execute("INSERT INTO campaign_scenario_aliases_v1 (scenario_id,trade_campaign_id,owner_digest,"
                "declared_thesis_id,candidate_json,written_at) VALUES (?,?,?,?,?,?)",
                (order.scenario_id,) + fields + (max(written_at, order.approved_at).timestamp(),))
        if identity is not None and identity.predecessor_id is not None:
            connection.execute("INSERT INTO campaign_root_successions_v1 VALUES (?,?,?,?,?,NULL)",
                (identity.predecessor_id, identity.campaign_id, identity.succession_proof_json,
                 _digest(identity.succession_proof_json), max(written_at, order.approved_at).timestamp()))
    planned = planned_add_leg_id or order.leg_id
    if layer is None:
        role = "conviction" if order.action is OrderAction.ADD else "scout"
        if order.action is OrderAction.ENTRY:
            sibling = connection.execute(
                "SELECT 1 FROM inventory_layers_v1 WHERE trade_campaign_id = ? AND planned_leg_id <> ?",
                (campaign["trade_campaign_id"], planned),
            ).fetchone()
            if sibling:
                role = "confirmation"
        layer = InventoryLayerRef(campaign["trade_campaign_id"],
            "layer-" + _digest(campaign["trade_campaign_id"], position_id, planned),
            planned, position_id, role, order.intent_payload_digest)
    if (layer.trade_campaign_id != campaign["trade_campaign_id"]
            or layer.planned_leg_id != planned or layer.parent_position_id not in (None, position_id)):
        raise ApprovalConflict("campaign layer/parent/leg mismatch")
    existing_layer = connection.execute(
        "SELECT * FROM inventory_layers_v1 WHERE layer_id = ?", (layer.layer_id,),
    ).fetchone()
    if existing_layer is None:
        connection.execute("INSERT INTO inventory_layers_v1 VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (layer.layer_id, layer.trade_campaign_id, layer.planned_leg_id, position_id,
             layer.entry_role, layer.evidence_digest, written_at.timestamp()))
    elif (existing_layer["trade_campaign_id"], existing_layer["parent_position_id"],
          existing_layer["planned_leg_id"]) != (layer.trade_campaign_id, position_id, planned):
        raise ApprovalConflict("inventory layer identity conflict")
    # Retry delivery metadata may change; immutable logical layer origin does not.
    binding = _digest(order.client_order_id, order.payload_digest, layer.trade_campaign_id,
                      layer.layer_id, position_id, planned)
    if prior_binding is not None:
        if prior_binding["binding_digest"] != binding:
            raise ApprovalConflict("campaign order binding conflict")
        return
    connection.execute("INSERT INTO campaign_order_bindings_v1 VALUES (?, ?, ?, ?, ?, NULL)",
        (order.client_order_id, layer.trade_campaign_id, layer.layer_id, binding, written_at.timestamp()))


def record_layer_fill(connection: sqlite3.Connection, *, event_id: str, client_order_id: str,
                      position_id: str, action: OrderAction, quantity: float,
                      economics_digest: str, written_at: datetime,
                      selected_layer_id: str | None = None) -> None:
    """Shares are committed with the physical fill, never in a post-commit callback."""
    increasing = action in (OrderAction.ENTRY, OrderAction.ADD)
    prior = connection.execute("SELECT * FROM layer_fill_attributions_v1 WHERE event_id = ?",
                               (event_id,)).fetchall()
    if prior:
        if (any(row["source_economics_digest"] != economics_digest for row in prior)
                or not math.isclose(sum(abs(row["signed_quantity"]) for row in prior), quantity,
                                    rel_tol=1e-12, abs_tol=1e-12)):
            raise ApprovalConflict("campaign fill digest/quantity conflict")
        return
    if increasing:
        bound = connection.execute(
            "SELECT b.layer_id, l.parent_position_id FROM campaign_order_bindings_v1 b "
            "JOIN inventory_layers_v1 l USING(layer_id) WHERE client_order_id = ?", (client_order_id,),
        ).fetchone()
        if bound is None:
            return  # explicit legacy-unattributed, never symbol grouping
        if bound["parent_position_id"] != position_id:
            raise ApprovalConflict("campaign fill parent mismatch")
        allocation = [(bound["layer_id"], quantity)]
    else:
        if selected_layer_id is None:
            selection = connection.execute(
                "SELECT selected_layer_id FROM layer_close_selections_v1 WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
            selected_layer_id = None if selection is None else selection[0]
        rows = connection.execute(
            "SELECT layer_id, SUM(signed_quantity) AS quantity FROM layer_fill_attributions_v1 "
            "WHERE parent_position_id = ? GROUP BY layer_id ORDER BY layer_id", (position_id,),
        ).fetchall()
        live = [(row["layer_id"], float(row["quantity"])) for row in rows if row["quantity"] > 1e-12]
        if not live:
            return
        if selected_layer_id is not None:
            live = [item for item in live if item[0] == selected_layer_id]
        total = sum(qty for _, qty in live)
        if total < quantity - 1e-9:
            raise ApprovalConflict("campaign close exceeds attributed parent/layer quantity")
        allocation, remaining = [], quantity
        for index, (layer_id, qty) in enumerate(live):
            allocated = remaining if index == len(live) - 1 else quantity * qty / total
            allocation.append((layer_id, allocated))
            remaining -= allocated
    for layer_id, qty in allocation:
        connection.execute("INSERT INTO layer_fill_attributions_v1 VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (event_id, layer_id, position_id, qty if increasing else -qty,
             min(1.0, qty / quantity), economics_digest, written_at.timestamp()))
    physical = connection.execute(
        "SELECT realized_pnl, fee_quote, available_at FROM shadow_account_fills WHERE event_id = ?",
        (event_id,),
    ).fetchone()
    if physical is None or physical["available_at"] is None:
        raise ApprovalConflict("campaign fill has no physically recorded cash source")
    record_campaign_cash_event(connection, position_id=position_id, event_key="fill:" + event_id,
        realized_pnl_cash=float(physical["realized_pnl"]), paid_fee_cash=float(physical["fee_quote"]),
        signed_funding_cash=0.0, source_digest=economics_digest,
        available_at=datetime.fromisoformat(physical["available_at"]), written_at=written_at)


def bind_layer_close(connection: sqlite3.Connection, order, *, position_id: str,
                     selected_layer_id: str | None, written_at: datetime, replay: bool) -> None:
    prior = connection.execute(
        "SELECT * FROM layer_close_selections_v1 WHERE client_order_id = ?", (order.client_order_id,),
    ).fetchone()
    if prior is not None:
        # An existing order's recovery inherits its durable selection. An explicit
        # different layer can never rewrite it, including after a partial fill.
        if ((prior["parent_position_id"], prior["payload_digest"]) != (position_id, order.payload_digest)
                or (selected_layer_id is not None and prior["selected_layer_id"] != selected_layer_id)):
            raise ApprovalConflict("close layer selection conflict")
        return
    if replay:
        if selected_layer_id is not None:
            raise ApprovalConflict("legacy close cannot acquire a layer selection")
        return
    if selected_layer_id is not None:
        if order.action is not OrderAction.REDUCE or order.close_position:
            raise ApprovalConflict("layer selection is only valid for a partial REDUCE")
        layer = connection.execute(
            "SELECT parent_position_id FROM inventory_layers_v1 WHERE layer_id = ?", (selected_layer_id,),
        ).fetchone()
        if layer is None or layer[0] != position_id:
            raise ApprovalConflict("close layer belongs to another parent or is unknown")
        remaining = float(connection.execute(
            "SELECT COALESCE(SUM(signed_quantity), 0) FROM layer_fill_attributions_v1 WHERE layer_id = ?",
            (selected_layer_id,),
        ).fetchone()[0])
        if order.quantity > remaining + 1e-12:
            raise ApprovalConflict("selected close exceeds layer quantity")
    connection.execute("INSERT INTO layer_close_selections_v1 VALUES (?, ?, ?, ?, ?, NULL)",
        (order.client_order_id, position_id, selected_layer_id, order.payload_digest, written_at.timestamp()))


def _campaign_order_coverage(connection, campaign, layers, fills, *, as_of):
    """Same-snapshot order obligations from original receipts, never current states."""
    from auto_trade.storage.effect_store import _fold_effect_transition_states, position_identity
    cutoff = as_of.timestamp()
    required_tables = {"campaign_scenario_aliases_v1", "execution_order_facts", "effect_outbox", "effect_approvals",
                       "execution_projections", "effect_transitions_v1", "campaign_order_bindings_v1"}
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not required_tables <= tables:
        return False, None  # old read-only source: no migration or inferred terminal state
    campaign_id = campaign["trade_campaign_id"]
    parents = {layer["parent_position_id"] for layer in layers}
    aliases = connection.execute("SELECT scenario_id FROM campaign_scenario_aliases_v1 WHERE trade_campaign_id=? "
        "AND written_at<=? AND visible_at<=?", (campaign_id, cutoff, cutoff)).fetchall()
    scenarios = sorted({campaign["scenario_id"], *(row[0] for row in aliases)})
    orders = connection.execute("SELECT f.*,o.action,a.reservation_id,p.close_position,b.trade_campaign_id AS bound_campaign,"
        "b.written_at AS bound_written,b.visible_at AS bound_visible FROM execution_order_facts f "
        "LEFT JOIN effect_outbox o USING(client_order_id) LEFT JOIN effect_approvals a USING(client_order_id) "
        "LEFT JOIN execution_projections p USING(client_order_id) LEFT JOIN campaign_order_bindings_v1 b USING(client_order_id) "
        "WHERE b.trade_campaign_id=? OR f.scenario_id IN (" + ",".join("?" for _ in scenarios) + ") ORDER BY f.client_order_id",
        (campaign_id, *scenarios)).fetchall()
    filled = {}
    for row in fills.values():
        filled.setdefault(row["client_order_id"], []).append(float(row["quantity"]))
    complete, pending, known = True, [], set()
    for order in orders:
        try:
            prepared = None if order["prepared_at"] is None else datetime.fromisoformat(order["prepared_at"])
        except (ValueError, TypeError):
            prepared = None
        if prepared is None or prepared.utcoffset() is None:
            complete = False
            continue
        if prepared is not None and prepared > as_of:
            continue
        coid = order["client_order_id"]
        if order["symbol"] != campaign["symbol"]:
            complete = False
            continue
        known.add(coid)
        if order["action"] in ("entry", "add"):
            owned = (order["bound_campaign"] == campaign_id and order["bound_visible"] is not None
                     and max(order["bound_written"], order["bound_visible"]) <= cutoff)
        else:
            owned = position_identity(order["scenario_id"], order["leg_id"], order["symbol"], order["position_side"]) in parents
        if not owned or order["action"] not in ("entry", "add", "reduce", "protect"):
            complete = False
            continue
        transitions = connection.execute("SELECT * FROM effect_transitions_v1 WHERE client_order_id=? "
            "AND event_observed_at<=? AND available_at<=? AND written_at<=? AND visible_at<=? "
            "ORDER BY CASE WHEN transition_ordinal IS NULL THEN 1 ELSE 0 END,transition_ordinal,written_at,transition_id",
            (coid, cutoff, cutoff, cutoff, cutoff)).fetchall()
        states, invalid = _fold_effect_transition_states(transitions)
        required = ("approval", "effect", "execution_projection") + (() if order["reservation_id"] is None else ("reservation",))
        if coid in invalid or any((coid, kind) not in states for kind in required):
            complete = False
            continue
        effect, status = states[coid, "effect"], states[coid, "execution_projection"]
        quantity = math.fsum(filled.get(coid, ()))
        if effect == "unknown_reconcile" or status == "unknown":
            complete = False
            continue
        if status in ("filled", "canceled", "rejected", "expired"):
            if status == "filled" and quantity <= 0:
                complete = False  # terminal projection without its visible physical fill
            continue
        if effect == "denied" and status == "prepared" and quantity == 0:
            continue  # sealed zero-fill denial; not an accepted maker cancellation
        if effect not in ("ready", "claimed", "terminal") or status not in ("prepared", "new", "partially_filled"):
            complete = False
            continue
        if status == "partially_filled" and quantity <= 0:
            complete = False
            continue
        # A single-shot MARKET partial has no resting remainder. A LIMIT or
        # protective order still needs actual terminal/cancellation evidence.
        if status == "partially_filled" and order["order_kind"] == OrderKind.MARKET.value:
            continue
        if order["close_position"] or quantity < order["order_quantity"]:
            pending.append(coid)
        else:
            complete = False
    bindings = connection.execute("SELECT client_order_id FROM campaign_order_bindings_v1 WHERE trade_campaign_id=? "
        "AND written_at<=? AND visible_at<=?", (campaign_id, cutoff, cutoff)).fetchall()
    complete = complete and bool(known) and all(row[0] in known for row in bindings)
    return complete, tuple(sorted(pending)) if complete else None


def campaign_projection(connection: sqlite3.Connection, *, as_of: datetime) -> tuple[dict, ...]:
    """Read a PIT projection; caller owns a read snapshot and mode=ro if appropriate."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("campaign cutoff must be timezone aware")
    cutoff = as_of.timestamp()
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='trade_campaigns_v1'"
    ).fetchone():
        return ()
    campaigns = connection.execute(
        "SELECT * FROM trade_campaigns_v1 WHERE opened_at <= ? AND written_at <= ? "
        "AND visible_at <= ? ORDER BY trade_campaign_id", (cutoff, cutoff, cutoff),
    ).fetchall()
    result = []
    for campaign in campaigns:
        layers = connection.execute(
            "SELECT * FROM inventory_layers_v1 WHERE trade_campaign_id = ? "
            "AND written_at <= ? AND visible_at <= ? ORDER BY layer_id",
            (campaign["trade_campaign_id"], cutoff, cutoff),
        ).fetchall()
        projected = []
        parent_fills: dict[str, dict[str, sqlite3.Row]] = {}
        closing_coverage = {}
        for layer in layers:
            attributions = connection.execute(
                "SELECT a.signed_quantity, a.share, s.rowid AS physical_sequence, s.* FROM layer_fill_attributions_v1 a "
                "JOIN shadow_account_fills s USING(event_id) WHERE a.layer_id = ? "
                "AND a.written_at <= ? AND a.visible_at <= ? AND s.visible_at <= ? "
                "ORDER BY s.rowid", (layer["layer_id"], cutoff, cutoff, cutoff),
            ).fetchall()
            item = dict(layer)
            item.update(open_qty=0.0, realized_pnl=0.0, fee_cash=0.0, allocated_funding_cash=0.0,
                        funded_initial_risk_cash=0.0, allocated_initial_risk_cash=0.0,
                        net_pnl=0.0, fill_ids=[], fill_allocations=[], provenance="recorded")
            for row in attributions:
                if (row["available_at"] is None
                        or datetime.fromisoformat(row["observed_at"]) > as_of
                        or datetime.fromisoformat(row["available_at"]) > as_of):
                    continue
                fraction = float(row["share"])
                parent_fills.setdefault(layer["parent_position_id"], {})[row["event_id"]] = row
                item["open_qty"] += float(row["signed_quantity"])
                item["realized_pnl"] += float(row["realized_pnl"]) * fraction
                item["fee_cash"] += float(row["fee_quote"]) * fraction
                key = "funded_initial_risk_cash" if row["signed_quantity"] > 0 else "allocated_initial_risk_cash"
                item[key] += float(row["initial_risk_cash"]) * fraction
                revisions = connection.execute(
                    "SELECT * FROM shadow_fill_economics_revisions_v1 WHERE event_id = ? "
                    "AND visible_at <= ?", (row["event_id"], cutoff),
                ).fetchall()
                eligible = [rev for rev in revisions if datetime.fromisoformat(rev["available_at"]) <= as_of
                            and datetime.fromisoformat(rev["written_at"]) <= as_of]
                latest = max(eligible, key=lambda rev: (datetime.fromisoformat(rev["available_at"]),
                    datetime.fromisoformat(rev["written_at"]), rev["revision_id"]), default=None)
                funding = row["base_allocated_funding_quote"] if latest is None else latest["allocated_funding_quote"]
                net = row["base_net_pnl"] if latest is None else latest["net_pnl"]
                if row["action"] in ("reduce", "protect"):
                    witness = row["base_economics_digest"] if latest is None else latest["economics_digest"]
                    covered = row["base_funding_complete"] if latest is None else latest["funding_complete"]
                    closing_coverage[row["event_id"]] = None if not witness or covered is None else bool(covered)
                item["allocated_funding_cash"] += float(funding) * fraction
                if net is not None:
                    item["net_pnl"] += float(net) * fraction
                item["fill_ids"].append(row["event_id"])
                item["fill_allocations"].append(dict(event_id=row["event_id"], share=fraction,
                                                     signed_quantity=float(row["signed_quantity"])))
            projected.append(item)
        for parent_id, fills in parent_fills.items():
            # Physical average-cost accounting is shared by all residual slices.
            # Selecting an origin layer cannot rewrite the parent's actual P&L.
            qty, basis, risk = 0.0, 0.0, 0.0
            for fill in sorted(fills.values(), key=lambda row: row["physical_sequence"]):
                amount = float(fill["quantity"])
                if fill["action"] in (OrderAction.ENTRY.value, OrderAction.ADD.value):
                    basis = (qty * basis + amount * float(fill["price"])) / (qty + amount)
                    qty += amount
                    risk += float(fill["initial_risk_cash"])
                else:
                    qty -= amount
                    risk -= float(fill["initial_risk_cash"])
            siblings = [item for item in projected if item["parent_position_id"] == parent_id]
            total = sum(max(0.0, item["open_qty"]) for item in siblings)
            remainder = max(0.0, risk)
            live = [item for item in siblings if item["open_qty"] > 1e-12]
            for item in siblings:
                item["remaining_accounting_basis_price"] = basis if total > 1e-12 else None
                item["remaining_accounting_cost_cash"] = max(0.0, item["open_qty"]) * basis
                item["remaining_initial_risk_cash"] = 0.0
            for index, item in enumerate(live):
                allocated = remainder if index == len(live) - 1 else max(0.0, risk) * item["open_qty"] / total
                item["remaining_initial_risk_cash"] = allocated
                remainder -= allocated
        for item in projected:
            # Prepared but unfilled layers have no physical accounting basis yet.
            item.setdefault("remaining_accounting_basis_price", None)
            item.setdefault("remaining_accounting_cost_cash", 0.0)
            item.setdefault("remaining_initial_risk_cash", 0.0)
        cash = connection.execute(
            "SELECT cumulative_net_cash, loss_high_water_cash FROM campaign_cash_events_v1 "
            "WHERE trade_campaign_id = ? AND available_at <= ? AND written_at <= ? "
            "AND visible_at <= ? ORDER BY sequence DESC LIMIT 1",
            (campaign["trade_campaign_id"], cutoff, cutoff, cutoff),
        ).fetchone()
        has_fills = any(item["fill_ids"] for item in projected)
        unique_fills = {event_id: row for fills in parent_fills.values() for event_id, row in fills.items()}
        opened = {parent: math.fsum(row["quantity"] for row in fills.values() if row["action"] in ("entry", "add"))
                  for parent, fills in parent_fills.items()}
        closed = {parent: math.fsum(row["quantity"] for row in fills.values() if row["action"] in ("reduce", "protect"))
                  for parent, fills in parent_fills.items()}
        physically_closed = bool(opened) and all(quantity > 0 and math.isclose(quantity, closed[parent], rel_tol=1e-12, abs_tol=0)
                                                for parent, quantity in opened.items())
        funding_complete = False
        if physically_closed and closing_coverage:
            funding_complete = (None if any(value is None for value in closing_coverage.values())
                                else all(closing_coverage.values()))
        funding_cash = connection.execute("SELECT SUM(signed_funding_cash) FROM campaign_cash_events_v1 "
            "WHERE trade_campaign_id=? AND available_at<=? AND written_at<=? AND visible_at<=?",
            (campaign["trade_campaign_id"], cutoff, cutoff, cutoff)).fetchone()[0]
        order_complete, pending_ids = _campaign_order_coverage(connection, campaign, layers, unique_fills, as_of=as_of)
        result.append({**dict(campaign), "as_of": as_of.astimezone(timezone.utc).isoformat(),
                       "layers": projected, "provenance": "recorded",
                       "cumulative_net_cash": cash[0] if cash is not None else None if has_fills else 0.0,
                       "loss_high_water_cash": cash[1] if cash is not None else None if has_fills else 0.0,
                       "signed_funding_cash": funding_cash if funding_cash is not None else None if has_fills else 0.0,
                       "funding_complete": funding_complete,
                       "order_coverage_complete": order_complete, "pending_order_ids": pending_ids,
                       "fee_cash": sum(item["fee_cash"] for item in projected),
                       "realized_pnl": sum(item["realized_pnl"] for item in projected),
                       "allocated_funding_cash": sum(item["allocated_funding_cash"] for item in projected)})
    return tuple(result)


# DX06: durable inputs and chosen plans, not another execution or allocation path.
# The target/effect book is read on the SAME connection. Current projections are
# never replayed backwards; an incompatible current book requires a new solve.
def _management_json(value):
    def plain(item):
        if is_dataclass(item):
            return {field.name: plain(getattr(item, field.name)) for field in fields(item)}
        if isinstance(item, datetime):
            return item.astimezone(timezone.utc).isoformat()
        if isinstance(item, Mapping):
            return {key: plain(value) for key, value in item.items()}
        if isinstance(item, (tuple, list)):
            return [plain(value) for value in item]
        if isinstance(item, (set, frozenset)):
            return sorted(plain(value) for value in item)
        return item
    return json.dumps(plain(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _management_time(at):
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("campaign management requires an aware actual cutoff")
    return at.timestamp()


def _available_at(row, cutoff, *, evidence=(), physical=()):
    """True when a sealed durable row is readable at ``cutoff``.

    The two clock families a durable row carries are NOT interchangeable, and the sub-tick
    tolerance may only ever touch one of them (astra REFUTE S0, 2026-09-13):

    * ``evidence`` — ``source_cutoff`` / the target's ``as_of``: the coordinate whose knowledge the
      row summarises. Compared STRICTLY. A row whose evidence postdates the decision describes a
      world that did not exist when the decision was taken, and reading it is lookahead however
      small the gap. Under a live wall clock this is never a tie: ticks are seconds apart, so
      ``app/ticks._monotonic_now`` never has to break one.
    * ``physical`` — ``written_at`` / ``visible_at``: when the row was actually written and sealed.
      These are the only stamps the +1us monotonic tie-breaker can reach, so they may lead the read
      cutoff by up to the tolerance and no further.

    A row is never available unsealed, whatever either clock says.
    """
    if row["visible_at"] is None:
        return False
    if any(row[name] > cutoff for name in evidence):
        return False
    return not any(stamp_after_cutoff(row[name], cutoff) for name in physical)


@dataclass(frozen=True, kw_only=True)
class CampaignParentPlan:
    """Normal-plan evidence; physical quantity, side and ownership come from SQLite.

    available_at is the caller's actual evidence receipt, not the tick's old event
    time. Plans must be prepared before the target source cutoff. It is persisted
    as supplied and cannot confer historical visibility on the journal itself.
    """
    position_id: str
    position_version: int
    scenario_id: str
    available_at: datetime
    facts: tuple[SituationFact, ...] = ()
    planned_add_leg_id: str | None = None
    add_band: tuple[float, float] | None = None
    consumed_add_leg_ids: tuple[str, ...] = ()
    lifecycle: LifecycleState | None = None
    add_intent: ManageIntent | None = None

    def __post_init__(self):
        from auto_trade.position.models import TradeCampaignParent
        from auto_trade.position.intent import ManageIntent, manage_intent_payload_digest
        if not isinstance(self.scenario_id, str) or not self.scenario_id.strip():
            raise ValueError("normal plan requires its source scenario identity")
        _management_time(self.available_at)
        if self.add_intent is not None:
            intent = self.add_intent
            if type(intent) is not ManageIntent or intent.payload_digest != manage_intent_payload_digest(intent):
                raise ValueError("normal ADD requires the existing intent payload digest")
            if (intent.position_id, intent.position_version, intent.scenario_id) != (
                    self.position_id, self.position_version, self.scenario_id):
                raise ValueError("normal ADD intent parent/source/version mismatch")
            if intent.created_at > self.available_at:
                raise ValueError("normal ADD intent is newer than its receipt")
            for name in ("planned_add_leg_id", "add_band"):
                value = getattr(intent, name)
                if getattr(self, name) not in (None, value):
                    raise ValueError("normal ADD hint differs from its actual intent")
                object.__setattr__(self, name, value)
        checked = TradeCampaignParent(position_id=self.position_id, position_version=self.position_version,
            side=Side.LONG, layer_ids=(), remaining_quantity=None, pending_orders=None,
            facts=self.facts, planned_add_leg_id=self.planned_add_leg_id, add_band=self.add_band,
            consumed_add_leg_ids=self.consumed_add_leg_ids, lifecycle=self.lifecycle)
        if any(fact.observed_at > self.available_at for fact in checked.facts):
            raise ValueError("normal plan receipt precedes its facts")
        for name in ("facts", "consumed_add_leg_ids"):
            object.__setattr__(self, name, getattr(checked, name))
        if self.add_band is not None:
            object.__setattr__(self, "add_band", tuple(self.add_band))


@dataclass(frozen=True, kw_only=True)
class CampaignManagementSnapshot:
    view: TradeCampaignView
    target: CampaignExposureTarget
    thesis_root_id: str
    input_digest: str
    source_cutoff: datetime
    previous_revision: int
    source_json: str
    input_json: str
    unrepresented_pending_order_ids: tuple[str, ...] = ()
    recorded_decisions: tuple[ManageDecision, ...] | None = None
    recorded_state_after: TradeCampaignState | None = None
    publication_pending: bool = False

    @property
    def capacity(self) -> CampaignRiskCapacity | None:
        """The exact captured B/L/active/pending/unpaid-cost projection, no I/O."""
        payload = json.loads(self.source_json)["capacity"]
        if payload is None:
            return None
        payload["as_of"] = datetime.fromisoformat(payload["as_of"])
        return CampaignRiskCapacity(**payload)


@dataclass(frozen=True, kw_only=True)
class CampaignManagementReceipt:
    trade_campaign_id: str
    thesis_root_id: str
    revision: int
    input_digest: str
    source_cutoff: datetime
    written_at: datetime
    visible_at: datetime | None
    state_after: TradeCampaignState
    decisions: tuple[ManageDecision, ...]
    selection_digest: str | None = None


@dataclass(frozen=True, kw_only=True)
class CampaignFlatObservation:
    """A physical lifecycle fact, never a target, allocation or action proposal."""
    trade_campaign_id: str
    thesis_root_id: str
    symbol: str
    source_cutoff: datetime
    physical_closed_at: datetime
    physical_digest: str
    source_json: str
    previous_revision: int
    previous_decision_revision: int | None
    initial_risk_budget_cash: float
    loss_high_water_cash: float | None
    cumulative_net_cash: float | None
    last_evidence_digest: str | None
    last_target_digest: str | None

    @property
    def target(self) -> None:
        return None

    @property
    def state_after(self) -> TradeCampaignState:
        from auto_trade.position.models import TradeCampaignState
        return TradeCampaignState.FLAT


@dataclass(frozen=True, kw_only=True)
class CampaignLifecycleReceipt:
    observation: CampaignFlatObservation
    revision: int
    written_at: datetime
    visible_at: datetime | None

    @property
    def state_after(self) -> TradeCampaignState:
        return self.observation.state_after


@dataclass(frozen=True, kw_only=True)
class CampaignFlatCandidatePage:
    trade_campaign_ids: tuple[str, ...]
    next_after: str | None


@dataclass(frozen=True, kw_only=True)
class PendingCampaignAddOrigin:
    ref: CampaignAddOriginRef
    intent: ManageIntent

    def __post_init__(self):
        from auto_trade.position.models import CampaignAddOriginRef
        from auto_trade.position.intent import ManageIntent, manage_intent_payload_digest
        if (type(self.ref) is not CampaignAddOriginRef or type(self.intent) is not ManageIntent
                or self.intent.payload_digest != manage_intent_payload_digest(self.intent)
                or self.intent.expires_at != self.ref.expires_at):
            raise ValueError("campaign ADD origin requires exact original intent/digest/expiry")


@dataclass(frozen=True, kw_only=True)
class CampaignAddDisposition:
    dispatch_ref: CampaignDispatchRef
    origin_ref: CampaignAddOriginRef
    reason: str
    target_revision: int
    binding_digest: str
    source_cutoff: datetime
    written_at: datetime
    visible_at: datetime | None

    @property
    def disposition(self) -> str:
        return "deferred"


def _management_origin_ref(raw):
    from auto_trade.position.models import CampaignAddOriginRef
    if raw is None:
        return None
    fields = dict(raw)
    fields["expires_at"] = datetime.fromisoformat(fields["expires_at"])
    return CampaignAddOriginRef(**fields)


def _management_add_intent(snapshot, position_id):
    from auto_trade.position.intent import ManageIntent, manage_intent_payload_digest
    from auto_trade.setup.edge import CellKey
    rows = [p["add_intent"] for p in json.loads(snapshot.input_json)["plans"]
            if p["position_id"] == position_id and p.get("add_intent") is not None]
    if len(rows) != 1:
        raise ApprovalConflict("campaign ADD origin has no exact full intent")
    raw = dict(rows[0])
    raw["side"] = Side(raw["side"])
    raw["cell_key"] = CellKey(**(raw["cell_key"] | {"side": Side(raw["cell_key"]["side"])}))
    raw["add_band"] = tuple(raw["add_band"])
    raw["created_at"], raw["expires_at"] = datetime.fromisoformat(raw["created_at"]), datetime.fromisoformat(raw["expires_at"])
    intent = ManageIntent(**raw)
    if intent.payload_digest != manage_intent_payload_digest(intent):
        raise ApprovalConflict("campaign ADD origin intent digest changed")
    return intent


def _management_decisions(encoded):
    from auto_trade.position.lifecycle import LifecycleState
    from auto_trade.position.models import (ManageDecision, ManageAction, Situation, Priority,
        DownstreamRoute, ProposedGeometry, CampaignActionPlan)
    result = []
    for row in json.loads(encoded):
        row["situation"], row["action"] = Situation(row["situation"]), ManageAction(row["action"])
        row["priority"] = Priority(row["priority"])
        row["required_downstream_route"] = DownstreamRoute(row["required_downstream_route"])
        row["evidence_refs"] = tuple(row["evidence_refs"])
        row["suppressed_situations"] = tuple(Situation(value) for value in row["suppressed_situations"])
        if row["proposed_geometry"] is not None:
            geometry = row["proposed_geometry"]
            if geometry["add_band"] is not None:
                geometry["add_band"] = tuple(geometry["add_band"])
            row["proposed_geometry"] = ProposedGeometry(**geometry)
        if row["campaign_plan"] is not None:
            if row["campaign_plan"].get("add_origin") is not None:
                row["campaign_plan"]["add_origin"] = _management_origin_ref(row["campaign_plan"]["add_origin"])
            row["campaign_plan"] = CampaignActionPlan(**row["campaign_plan"])
        for name in ("lifecycle_before", "lifecycle_after"):
            if row[name] is not None:
                row[name] = LifecycleState(row[name])
        result.append(ManageDecision(**row))
    return tuple(result)


def _management_snapshot(encoded):
    from auto_trade.position.lifecycle import LifecycleState
    from auto_trade.position.models import TradeCampaignView, TradeCampaignParent, TradeCampaignState, SituationFact, Situation
    from auto_trade.risk.models import CampaignExposureTarget, ParentExposureTarget, PendingExposureOrder, VenueBracket
    row = json.loads(encoded)
    view = row["view"]
    view["as_of"] = datetime.fromisoformat(view["as_of"])
    view["state"] = TradeCampaignState(view["state"])
    if view.get("rebalance_bracket") is not None:
        bracket = dict(view["rebalance_bracket"])
        for name in ("as_of", "expires_at"):
            bracket[name] = datetime.fromisoformat(bracket[name])
        view["rebalance_bracket"] = VenueBracket(**bracket)
    parents = []
    for parent in view["parents"]:
        if parent.get("add_origin") is not None:
            parent["add_origin"] = _management_origin_ref(parent["add_origin"])
        parent["side"] = Side(parent["side"])
        parent["facts"] = tuple(SituationFact(Situation(f["situation"]), datetime.fromisoformat(f["observed_at"]),
                                             tuple(f["evidence_refs"])) for f in parent["facts"])
        if parent["lifecycle"] is not None:
            parent["lifecycle"] = LifecycleState(parent["lifecycle"])
        if parent["add_band"] is not None:
            parent["add_band"] = tuple(parent["add_band"])
        if parent["pending_orders"] is not None:
            parent["pending_orders"] = tuple(PendingExposureOrder(**p) for p in parent["pending_orders"])
        # Historical snapshots predate desired sources. Decode new rows using
        # the publisher's exact typed contract, including original decision digest.
        demand, decision = parent.get("desired_demand"), parent.get("desired_decision")
        if demand is not None or decision is not None:
            from auto_trade.storage.exposure_targets import _decode_demand_source
            desired = _decode_demand_source({"source": {"demand": demand, "decision": decision}})
            parent["desired_demand"], parent["desired_decision"] = desired.demand, desired.decision
        parents.append(TradeCampaignParent(**parent))
    view["parents"] = tuple(parents)
    for target in view["parent_targets"]:
        target["as_of"], target["side"] = datetime.fromisoformat(target["as_of"]), Side(target["side"])
    view["parent_targets"] = tuple(ParentExposureTarget(**p) for p in view["parent_targets"])
    row["view"] = TradeCampaignView(**view)
    row["target"]["as_of"] = datetime.fromisoformat(row["target"]["as_of"])
    row["target"]["side"] = Side(row["target"]["side"])
    row["target"] = CampaignExposureTarget(**row["target"])
    row["source_cutoff"] = datetime.fromisoformat(row["source_cutoff"])
    row["unrepresented_pending_order_ids"] = tuple(row["unrepresented_pending_order_ids"])
    return CampaignManagementSnapshot(**row)


def _management_receipt(row):
    from auto_trade.position.models import TradeCampaignState
    stamp = lambda value: datetime.fromtimestamp(value, timezone.utc)
    return CampaignManagementReceipt(trade_campaign_id=row["trade_campaign_id"], thesis_root_id=row["thesis_root_id"],
        revision=row["revision"], input_digest=row["input_digest"], source_cutoff=stamp(row["source_cutoff"]),
        written_at=stamp(row["written_at"]), visible_at=None if row["visible_at"] is None else stamp(row["visible_at"]),
        state_after=TradeCampaignState(row["state_after"]), decisions=_management_decisions(row["decisions_json"]),
        selection_digest=row["selection_digest"] if "selection_digest" in row.keys() else None)


def _verified_management_record(row):
    """Decode actual history against its original optional-field encoding/hash."""
    try:
        raw = json.loads(row["snapshot_json"])
        snapshot = _management_snapshot(row["snapshot_json"])
        receipt = _management_receipt(row)
        source = json.loads(snapshot.source_json)
        if receipt.selection_digest is not None and receipt.selection_digest != _digest(
                row["input_digest"], row["decisions_json"], row["state_after"]):
            raise ApprovalConflict("campaign_journal_selection_digest_changed")
        if (row["input_digest"] != _digest(snapshot.input_json, _management_json(raw["view"]))
                or (snapshot.input_digest, snapshot.view.trade_campaign_id, snapshot.view.revision,
                    snapshot.thesis_root_id, _management_time(snapshot.source_cutoff)) != (
                    row["input_digest"], row["trade_campaign_id"], row["revision"], row["thesis_root_id"], row["source_cutoff"])
                or json.loads(snapshot.input_json)["source"] != source
                or source["root"]["thesis_root_id"] != row["thesis_root_id"]):
            raise ApprovalConflict("campaign_journal_record_hash_changed")
        parents = {p.position_id: p for p in snapshot.view.parents}
        for decision in receipt.decisions:
            plan = decision.campaign_plan
            parent = parents.get(decision.position_id)
            if (parent is None or parent.position_version != decision.position_version or plan is None
                    or (plan.trade_campaign_id, plan.campaign_revision, plan.target_decision_revision,
                        plan.target_binding_digest) != (receipt.trade_campaign_id, receipt.revision,
                            snapshot.target.decision_revision, snapshot.target.binding_digest)):
                raise ApprovalConflict("campaign_journal_record_plan_changed")
            from auto_trade.position.models import ManageAction
            if decision.action is ManageAction.ADD_PARTIAL and plan.add_origin != parent.add_origin:
                raise ApprovalConflict("campaign_journal_record_origin_changed")
        return snapshot, receipt
    except (KeyError, TypeError, ValueError) as exc:
        raise ApprovalConflict("campaign_journal_record_invalid") from exc


def _management_source(connection, target, *, cutoff, rates):
    """A bounded current book plus root-local metadata/aggregates, no fill replay."""
    from auto_trade.storage.exposure_targets import _assert_runtime_visible, _book, _decode, _json, _digest as book_digest
    _assert_runtime_visible(connection, target.as_of)
    published = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    if published is None or not _available_at(published, cutoff, evidence=("as_of",),
                                              physical=("written_at", "visible_at")):
        raise ApprovalConflict("campaign target publication is unavailable")
    targets = _decode(published["payload_json"])
    if target not in targets.campaigns:
        raise ApprovalConflict("campaign target is not the exact latest published target")
    book = _book(connection)
    version = connection.execute("SELECT revision,digest FROM exposure_book_versions_v1 WHERE singleton=1").fetchone()
    if (_json(book) != published["book_json"] or version is None
            or (version[0], version[1]) != (target.reservation_version, book_digest(book))):
        raise ApprovalConflict("campaign target source book changed; a new allocation is required")
    campaign_id = target.campaign_id
    campaign = connection.execute("SELECT * FROM trade_campaigns_v1 WHERE trade_campaign_id=?", (campaign_id,)).fetchone()
    if campaign is None or campaign["symbol"] != target.symbol:
        raise ApprovalConflict("campaign has no recorded root")
    source_at = target.as_of.timestamp()
    def sealed(rows):
        for row in rows:
            if row["visible_at"] is None or max(row["written_at"], row["visible_at"]) > source_at:
                raise ApprovalConflict("campaign source is unsealed or newer than target source cutoff")
        return [dict(row) for row in rows]
    sealed([campaign])
    if campaign["opened_at"] > source_at:
        raise ApprovalConflict("campaign root opened after target source cutoff")
    layers = sealed(connection.execute("SELECT * FROM inventory_layers_v1 WHERE trade_campaign_id=? ORDER BY layer_id",
                                       (campaign_id,)).fetchall())
    aliases = sealed(connection.execute("SELECT * FROM campaign_scenario_aliases_v1 WHERE trade_campaign_id=? ORDER BY sequence",
                                        (campaign_id,)).fetchall())
    bindings = sealed(connection.execute("SELECT * FROM campaign_order_bindings_v1 WHERE trade_campaign_id=? ORDER BY client_order_id",
                                         (campaign_id,)).fetchall())
    successions = sealed(connection.execute("SELECT * FROM campaign_root_successions_v1 WHERE predecessor_id=? OR successor_id=?",
                                            (campaign_id, campaign_id)).fetchall())
    cash = connection.execute("SELECT * FROM campaign_cash_events_v1 WHERE trade_campaign_id=? ORDER BY sequence DESC LIMIT 1",
                               (campaign_id,)).fetchone()
    if cash is not None:
        sealed([cash])
        if cash["available_at"] > source_at:
            raise ApprovalConflict("campaign cash is newer than target source cutoff")
    parent_ids = {layer["parent_position_id"] for layer in layers}
    physical = [p for p in book["positions"] if p["position_id"] in parent_ids]
    if physical and {p["side"] for p in physical} != {target.side.value}:
        raise ApprovalConflict("campaign journal requires the actual single-root side; hedge coordination is separate")
    parent_targets = tuple(p for p in targets.parents if p.campaign_id == campaign_id)
    physical_targets = {p.parent_position_id: p for p in parent_targets if p.parent_position_id is not None}
    for p in physical:
        owners = connection.execute("SELECT DISTINCT trade_campaign_id FROM inventory_layers_v1 WHERE parent_position_id=?",
                                    (p["position_id"],)).fetchall()
        pt = physical_targets.get(p["position_id"])
        if (len(owners) != 1 or owners[0][0] != campaign_id or pt is None
                or (pt.position_version, pt.side.value, pt.symbol) != (p["position_version"], p["side"], p["symbol"])):
            raise ApprovalConflict("campaign physical parent ownership/version differs from target")
    if set(physical_targets) != {p["position_id"] for p in physical}:
        raise ApprovalConflict("campaign target contains a noncurrent physical parent")
    pending = []
    for order in book["orders"]:
        if order["action"] in ("entry", "add"):
            owner = connection.execute("SELECT l.parent_position_id,l.trade_campaign_id FROM campaign_order_bindings_v1 b "
                "JOIN inventory_layers_v1 l USING(layer_id) WHERE b.client_order_id=?", (order["client_order_id"],)).fetchone()
            if owner is None or owner[1] != campaign_id:
                continue
            parent = owner[0]
        else:
            # Existing reduce ownership is the physical identity, not a symbol join.
            from auto_trade.storage.effect_store import position_identity
            parent = position_identity(order["scenario_id"], order["leg_id"], order["symbol"], order["position_side"])
            if parent not in parent_ids:
                continue
        cancel = connection.execute("SELECT cancel_requested_at FROM passive_order_projections WHERE client_order_id=?",
                                     (order["client_order_id"],)).fetchone()
        canceled_at = None if cancel is None else cancel[0]
        if canceled_at is not None and _management_time(datetime.fromisoformat(canceled_at)) > source_at:
            raise ApprovalConflict("campaign cancellation is newer than target source cutoff")
        cancel_receipts = []
        if canceled_at is not None:
            cancel_receipts = connection.execute("SELECT * FROM effect_transitions_v1 WHERE client_order_id=? "
                "AND entity_kind='passive_cancel' AND to_state='requested' ORDER BY transition_id",
                (order["client_order_id"],)).fetchall()
            requested = _management_time(datetime.fromisoformat(canceled_at))
            if len(cancel_receipts) != 1 or cancel_receipts[0]["available_at"] != requested:
                raise ApprovalConflict("campaign cancellation lacks an exact physical request receipt")
            sealed(cancel_receipts)
        quantity = order["requested_quantity"] - order["cumulative_filled_quantity"]
        if order["close_position"]:
            current = next((p for p in physical if p["position_id"] == parent), None)
            if current is None:
                raise ApprovalConflict("close-position residual has no actual parent")
            quantity = current["quantity"]
        if not math.isfinite(quantity) or quantity < 0:
            raise ApprovalConflict("campaign executable residual is malformed")
        pending.append(dict(parent_position_id=parent, order_id=order["client_order_id"],
            kind="reduce" if order["action"] == "reduce" else "increase", quantity=quantity,
            cancel_pending=canceled_at is not None, cancel_receipts=[dict(r) for r in cancel_receipts]))
    counts = []
    for parent in sorted(parent_ids):
        count = connection.execute("SELECT COUNT(*),COALESCE(SUM(action IN ('reduce','protect')),0) "
                                   "FROM shadow_account_fills WHERE position_id=?", (parent,)).fetchone()
        counts.append((parent, *count))
    # Keep the existing B/L/cost contract, including unknown costs and closed cash.
    side = Side(physical[0]["side"]) if physical else Side(parent_targets[0].side) if parent_targets else Side.LONG
    capacity = read_campaign_capacity(connection, scenario_id=campaign["scenario_id"], symbol=target.symbol,
        side=side, as_of=target.as_of, portfolio_version=target.portfolio_version, rates=rates)
    if capacity is not None and capacity.thesis_root_id != campaign["thesis_root_id"]:
        raise ApprovalConflict("campaign capacity root changed")
    costs = sealed(connection.execute("SELECT c.* FROM campaign_order_costs_v1 c JOIN campaign_order_bindings_v1 b "
        "USING(client_order_id) WHERE b.trade_campaign_id=? ORDER BY c.client_order_id", (campaign_id,)).fetchall())
    source = dict(book=book, target_publication=dict(published), root=dict(campaign), layers=layers, aliases=aliases,
        bindings=bindings, successions=successions, cash=None if cash is None else dict(cash), costs=costs,
        physical=physical, parent_targets=parent_targets, pending=pending, counts=counts, capacity=capacity)
    from auto_trade.storage.exposure_targets import read_exposure_demand_sources
    # The source book precedes publication; the publication receipt is checked
    # at capture cutoff in this same read transaction, never at target.as_of.
    desired = read_exposure_demand_sources(connection, decision_at=datetime.fromtimestamp(cutoff, timezone.utc))
    if desired:
        source["desired_sources"] = {parent: item for parent, item in desired.items() if parent in parent_ids}
    return source


def _management_portfolio(portfolio, source, target):
    from auto_trade.risk.models import PortfolioRiskSnapshot
    if type(portfolio) is not PortfolioRiskSnapshot or portfolio.as_of > target.as_of:
        raise ApprovalConflict("campaign portfolio is untyped or newer than target source cutoff")
    book = source["book"]
    if (portfolio.version, portfolio.kill_epoch, portfolio.kill_entries) != (
            book["portfolio_version"], book["kill_epoch"], bool(book["kill_entries"])):
        raise ApprovalConflict("campaign portfolio authority changed")
    actual = {p["position_id"]: (p["symbol"], p["side"], p["quantity"], p["position_version"], p["average_entry_price"])
              for p in book["positions"]}
    supplied = {p.position_id: (p.symbol, p.side.value, p.quantity, p.position_version, p.entry_price) for p in portfolio.positions}
    if actual != supplied:
        raise ApprovalConflict("campaign portfolio parent quantities/version changed")
    supplied = {r.reservation_id: r for r in portfolio.reservations if r.state.value not in ("released", "consumed")}
    if set(supplied) != {r["reservation_id"] for r in book["reservations"]}:
        raise ApprovalConflict("campaign portfolio reservations changed")
    for row in book["reservations"]:
        r = supplied[row["reservation_id"]]
        amounts = tuple(row[name] if row["residual_" + name] is None else row["residual_" + name]
                        for name in ("risk_cash", "notional", "initial_margin"))
        if (row["version"], row["state"], row["symbol"], row["side"], row["intent_id"], *amounts) != (
                r.version, r.state.value, r.symbol, r.side.value, r.intent_id, r.risk_cash, r.notional, r.initial_margin):
            raise ApprovalConflict("campaign portfolio reservation state/amounts changed")


def _flat_identity(value):
    if type(value) is not str or not value.strip():
        raise ValueError("physical lifecycle requires a nonempty campaign identity")
    return value


def _flat_visible(row, cutoff):
    if row["visible_at"] is None or max(row["written_at"], row["visible_at"]) > cutoff:
        raise ApprovalConflict("physical lifecycle source is unsealed or from the future")
    return max(row["written_at"], row["visible_at"])


def _flat_source(connection, campaign_id, as_of):
    """Root-local physical receipts; no target or funding-completion inference.

    The existing effect clock fences current tables. Only this root's compact
    fill facts are streamed through the indexed layer attribution relation.
    Economics revisions are intentionally not physical lifecycle events.
    """
    from auto_trade.storage.exposure_targets import _assert_runtime_visible
    from auto_trade.storage.effect_store import _PENDING_EXIT_SCHEMA, EffectState
    cutoff = _management_time(as_of)
    _assert_runtime_visible(connection, as_of)
    root = connection.execute("SELECT * FROM trade_campaigns_v1 WHERE trade_campaign_id=?", (campaign_id,)).fetchone()
    if root is None:
        raise ApprovalConflict("physical lifecycle root is unknown")
    _flat_visible(root, cutoff)
    if root["opened_at"] > cutoff:
        raise ApprovalConflict("physical lifecycle root is from the future")
    layers = connection.execute("SELECT * FROM inventory_layers_v1 WHERE trade_campaign_id=? ORDER BY layer_id",
                                (campaign_id,)).fetchall()
    for layer in layers:
        _flat_visible(layer, cutoff)
    parents, has_opened, closed_at = [], False, 0.0
    for parent_id in sorted({r["parent_position_id"] for r in layers}):
        owners = connection.execute("SELECT DISTINCT trade_campaign_id FROM inventory_layers_v1 WHERE parent_position_id=?",
                                    (parent_id,)).fetchall()
        if len(owners) != 1 or owners[0][0] != campaign_id:
            raise ApprovalConflict("physical lifecycle parent ownership is ambiguous")
        position = connection.execute("SELECT symbol,side,quantity,position_version FROM shadow_account_positions WHERE position_id=?",
                                      (parent_id,)).fetchone()
        if position is not None:
            quantity = position["quantity"]
            if type(quantity) not in (int, float) or not math.isfinite(quantity) or quantity < 0:
                raise ApprovalConflict("physical lifecycle inventory is malformed")
            if quantity > 0:
                return None
        facts = connection.execute("SELECT f.event_id,f.client_order_id,f.position_id,f.action,f.side,f.quantity,"
            "f.observed_at,f.available_at,f.visible_at FROM shadow_account_fills f JOIN "
            "(SELECT DISTINCT event_id FROM layer_fill_attributions_v1 WHERE parent_position_id=?) a USING(event_id) "
            "ORDER BY f.event_id", (parent_id,))
        hasher, opening, closing, count, sides = hashlib.sha256(), [], [], 0, set()
        for fill in facts:
            if (fill["position_id"] != parent_id or fill["action"] not in ("entry", "add", "reduce", "protect")
                    or not math.isfinite(fill["quantity"]) or fill["quantity"] <= 0):
                raise ApprovalConflict("physical lifecycle fill identity/quantity is malformed")
            if fill["available_at"] is None or fill["visible_at"] is None:
                raise ApprovalConflict("physical lifecycle fill receipt is missing")
            observed = _management_time(datetime.fromisoformat(fill["observed_at"]))
            received = _management_time(datetime.fromisoformat(fill["available_at"]))
            if max(observed, received, fill["visible_at"]) > cutoff or received < observed:
                raise ApprovalConflict("physical lifecycle fill receipt is from the future or malformed")
            receipt = connection.execute("SELECT * FROM effect_transitions_v1 WHERE client_order_id=? "
                "AND source_event_id=? AND entity_kind='execution_projection'", (fill["client_order_id"], fill["event_id"])).fetchall()
            if len(receipt) != 1:
                raise ApprovalConflict("physical lifecycle fill lacks its exact source transition")
            sealed_at = _flat_visible(receipt[0], cutoff)
            if receipt[0]["available_at"] > cutoff:
                raise ApprovalConflict("physical lifecycle fill transition is from the future")
            attributions = connection.execute("SELECT signed_quantity,written_at,visible_at FROM layer_fill_attributions_v1 "
                "WHERE event_id=? AND parent_position_id=?", (fill["event_id"], parent_id)).fetchall()
            for attribution in attributions:
                _flat_visible(attribution, cutoff)
            increasing = fill["action"] in ("entry", "add")
            expected = fill["quantity"] if increasing else -fill["quantity"]
            if not math.isclose(math.fsum(r["signed_quantity"] for r in attributions), expected, rel_tol=1e-12, abs_tol=0):
                raise ApprovalConflict("physical lifecycle fill attribution differs")
            (opening if increasing else closing).append(fill["quantity"])
            if not increasing:
                closed_at = max(closed_at, received, fill["visible_at"], sealed_at)
            sides.add(fill["side"])
            count += 1
            hasher.update((_management_json(dict(fill)) + "\n").encode())
        if len(sides) > 1 or (position is not None and sides and position["side"] not in sides):
            raise ApprovalConflict("physical lifecycle parent side changed")
        opened, closed = math.fsum(opening), math.fsum(closing)
        if not math.isfinite(opened) or not math.isfinite(closed) or not math.isclose(opened, closed, rel_tol=1e-12, abs_tol=0):
            raise ApprovalConflict("physical lifecycle zero inventory has no conserving close evidence")
        has_opened |= opened > 0
        parents.append(dict(position_id=parent_id, fill_count=count, opened_quantity=opened,
                            closed_quantity=closed, fill_digest=hasher.hexdigest()))
    if not has_opened:
        return None  # Never-funded/canceled setup is not an observed last-parent close.
    bindings = connection.execute("SELECT * FROM campaign_order_bindings_v1 WHERE trade_campaign_id=? ORDER BY client_order_id",
                                  (campaign_id,)).fetchall()
    for binding in bindings:
        _flat_visible(binding, cutoff)
        if connection.execute("SELECT 1 FROM execution_order_facts f JOIN effect_outbox o USING(client_order_id) "
                "JOIN execution_projections p USING(client_order_id) WHERE f.client_order_id=?",
                (binding["client_order_id"],)).fetchone() is None:
            raise ApprovalConflict("physical lifecycle bound order source is missing")
    orders = connection.execute("SELECT f.client_order_id,o.action,f.scenario_id,f.leg_id,f.symbol,f.position_side,"
        "o.state AS effect_state,p.status,p.requested_quantity,p.cumulative_filled_quantity,p.close_position,"
        "pp.working AS passive_working,b.trade_campaign_id AS bound_campaign "
        "FROM execution_order_facts f LEFT JOIN effect_outbox o USING(client_order_id) "
        "LEFT JOIN execution_projections p USING(client_order_id) LEFT JOIN passive_order_projections pp USING(client_order_id) "
        "LEFT JOIN campaign_order_bindings_v1 b USING(client_order_id) "
        "WHERE o.action IN ('entry','add','reduce') AND (b.trade_campaign_id=? OR f.scenario_id=? OR f.scenario_id IN "
        "(SELECT scenario_id FROM campaign_scenario_aliases_v1 WHERE trade_campaign_id=?)) ORDER BY f.client_order_id",
        (campaign_id, root["scenario_id"], campaign_id)).fetchall()
    physical_orders = []
    for order in orders:
        if order["bound_campaign"] not in (None, campaign_id) or order["symbol"] != root["symbol"]:
            raise ApprovalConflict("physical lifecycle order root differs")
        if order["effect_state"] is None or order["status"] is None:
            raise ApprovalConflict("physical lifecycle order projection is missing")
        if order["effect_state"] == "unknown_reconcile" or order["status"] == "unknown":
            raise ApprovalConflict("physical lifecycle pending execution is unknown")
        residual = order["requested_quantity"] - order["cumulative_filled_quantity"]
        if not math.isfinite(residual) or (residual < 0 and not order["close_position"]):
            raise ApprovalConflict("physical lifecycle execution residual is malformed")
        terminal = order["effect_state"] in ("denied", "terminal") or order["status"] in ("filled", "canceled", "rejected", "expired")
        if not terminal:
            if order["action"] == "reduce":
                cell = _PENDING_EXIT_SCHEMA.get((EffectState(order["effect_state"]), ExecutionStatus(order["status"])))
                if cell is None:
                    raise ApprovalConflict("physical lifecycle reduction disposition is unknown")
                executable = cell[1] or order["passive_working"] == 1
            else:
                # A single-shot taker partial has no resting increment. Accepted
                # passive plans retain their obligation through final settlement.
                executable = order["status"] != "partially_filled" or order["passive_working"] is not None
            if executable and (residual > 0 or order["close_position"]):
                return None
        receipts = connection.execute("SELECT * FROM effect_transitions_v1 WHERE client_order_id=? "
            "AND ((entity_kind='effect' AND to_state=?) OR (entity_kind='execution_projection' AND to_state=?)) "
            "ORDER BY transition_id", (order["client_order_id"], order["effect_state"], order["status"])).fetchall()
        if {receipt["entity_kind"] for receipt in receipts} != {"effect", "execution_projection"}:
            raise ApprovalConflict("physical lifecycle order lacks its current source receipt")
        for receipt in receipts:
            closed_at = max(closed_at, _flat_visible(receipt, cutoff), receipt["available_at"])
            if receipt["available_at"] > cutoff:
                raise ApprovalConflict("physical lifecycle order receipt is from the future")
        physical_orders.append(dict(order))
    # Preserve accounting/source context without making it a physical-close or
    # new-root condition. Late zero-cash funding coverage cannot renew this fact.
    cash = connection.execute("SELECT * FROM campaign_cash_events_v1 WHERE trade_campaign_id=? ORDER BY sequence DESC LIMIT 1",
                              (campaign_id,)).fetchone()
    if cash is not None:
        _flat_visible(cash, cutoff)
        if cash["available_at"] > cutoff:
            raise ApprovalConflict("physical lifecycle cash context is from the future")
    previous = connection.execute("SELECT revision,input_digest,last_evidence_digest,last_target_digest,written_at,visible_at "
        "FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? ORDER BY revision DESC LIMIT 1", (campaign_id,)).fetchone()
    if previous is not None:
        _flat_visible(previous, cutoff)
    physical = dict(root=(root["trade_campaign_id"], root["thesis_root_id"], root["symbol"]),
        layers=[dict(r) for r in layers], parents=parents, orders=physical_orders,
        physical_closed_at=closed_at)
    return dict(kind="physical_flat", target=None, physical=physical, root=dict(root),
                cash=None if cash is None else dict(cash), previous_decision=None if previous is None else dict(previous))


def _flat_observation(source, as_of, previous_revision):
    root, cash, decision = source["root"], source["cash"], source["previous_decision"]
    return CampaignFlatObservation(trade_campaign_id=root["trade_campaign_id"], thesis_root_id=root["thesis_root_id"],
        symbol=root["symbol"], source_cutoff=as_of,
        physical_closed_at=datetime.fromtimestamp(source["physical"]["physical_closed_at"], timezone.utc),
        physical_digest=_digest(_management_json(source["physical"])), source_json=_management_json(source),
        previous_revision=previous_revision, previous_decision_revision=None if decision is None else decision["revision"],
        initial_risk_budget_cash=root["initial_risk_budget_cash"], loss_high_water_cash=None if cash is None else cash["loss_high_water_cash"],
        cumulative_net_cash=None if cash is None else cash["cumulative_net_cash"],
        last_evidence_digest=None if decision is None else decision["last_evidence_digest"],
        last_target_digest=None if decision is None else decision["last_target_digest"])


def _flat_receipt(row):
    raw = json.loads(row["observation_json"])
    for key in ("source_cutoff", "physical_closed_at"):
        raw[key] = datetime.fromisoformat(raw[key])
    observation = CampaignFlatObservation(**raw)
    source = json.loads(observation.source_json)
    expected = _flat_observation(source, observation.source_cutoff, observation.previous_revision)
    if (observation != expected or source["kind"] != "physical_flat" or source["target"] is not None
            or (observation.trade_campaign_id, observation.thesis_root_id, observation.physical_digest,
                _management_time(observation.source_cutoff), observation.previous_revision + 1) != (
                row["trade_campaign_id"], row["thesis_root_id"], row["physical_digest"], row["source_cutoff"], row["revision"])):
        raise ApprovalConflict("physical lifecycle receipt digest/identity differs")
    stamp = lambda value: datetime.fromtimestamp(value, timezone.utc)
    return CampaignLifecycleReceipt(observation=observation, revision=row["revision"], written_at=stamp(row["written_at"]),
                                   visible_at=None if row["visible_at"] is None else stamp(row["visible_at"]))


def _origin_from_selection(snapshot, decision):
    from auto_trade.position.models import CampaignAddOriginRef, ManageAction
    plan = decision.campaign_plan
    if decision.action is not ManageAction.ADD_PARTIAL or plan is None or plan.add_origin is not None:
        raise ApprovalConflict("campaign ADD origin must reference an original fresh selection")
    parent = next(p for p in snapshot.view.parents if p.position_id == decision.position_id)
    if parent.add_origin is not None:
        raise ApprovalConflict("campaign ADD carried origin cannot become a fresh permission")
    intent = _management_add_intent(snapshot, decision.position_id)
    if (intent.position_version != decision.position_version or intent.symbol != snapshot.view.symbol
            or plan.requested_quantity is None or plan.requested_quantity <= 0
            or plan.planned_add_leg_id not in (None, intent.planned_add_leg_id)):
        raise ApprovalConflict("campaign ADD origin selection differs from its intent")
    return PendingCampaignAddOrigin(ref=CampaignAddOriginRef(campaign_id=snapshot.view.trade_campaign_id,
        revision=snapshot.view.revision, decision_id=decision.decision_id,
        quantity_cap=plan.requested_quantity, expires_at=intent.expires_at), intent=intent)


def _read_origin(connection, ref, *, as_of):
    snapshot, decision, _ = _dispatch_selection(connection, ref.campaign_id, ref.revision, ref.decision_id, as_of)
    origin = _origin_from_selection(snapshot, decision)
    if origin.ref != ref:
        raise ApprovalConflict("campaign ADD original cap/expiry changed")
    return origin


def _origin_consumed(connection, origin):
    intent = origin.intent
    return connection.execute("SELECT 1 FROM execution_order_facts f JOIN execution_projections p USING(client_order_id) "
        "JOIN campaign_order_bindings_v1 b USING(client_order_id) WHERE b.trade_campaign_id=? AND f.planned_add_leg_id=? "
        "AND f.scenario_id=? AND f.leg_id=? AND f.symbol=? AND f.position_side=? "
        "AND p.cumulative_filled_quantity>0 LIMIT 1", (origin.ref.campaign_id, intent.planned_add_leg_id,
            intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value)).fetchone() is not None


def _assert_add_origin_rung_available(connection, intent, *, as_of):
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.storage.scenario_store import deserialize_runtime
    row = connection.execute("SELECT runtime_json,revision FROM scenario_legs WHERE scenario_id=? AND leg_id=?",
                             (intent.scenario_id, intent.planned_add_leg_id)).fetchone()
    # Derived pyramid/secondary intents need not have a scenario-leg row. Their
    # original full intent is verified separately; do not invent such a row.
    if row is None:
        return
    try:
        runtime = deserialize_runtime(row["runtime_json"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ApprovalConflict("campaign ADD rung state is unavailable") from exc
    if ((runtime.scenario_id, runtime.leg_id, runtime.revision) != (
            intent.scenario_id, intent.planned_add_leg_id, row["revision"])
            or runtime.last_occurred_at > as_of
            or runtime.state not in (LegState.WAITING, LegState.APPROACHING, LegState.ARMED, LegState.CANCELLED)):
        # The scenario CAS currently has no physical write/seal receipt. This
        # veto cannot attest a historical retirement or its effective time.
        # Preserve the origin in its head and report unknown instead of [] .
        raise ApprovalConflict("campaign ADD rung state is unavailable for origin resume")


def _origin_head(connection, row, *, as_of):
    """One current head and exact original PKs, never a journal-history scan.

    Return live origins and witnessed retirements; reading itself never records
    a retirement or a clock. Unavailable evidence raises instead of becoming [].
    """
    from auto_trade.storage.exposure_targets import _assert_runtime_visible
    from auto_trade.position.models import ManageAction, TradeCampaignState
    _assert_runtime_visible(connection, as_of)
    if row is None:
        return (), ()
    cutoff = _management_time(as_of)
    if not _available_at(row, cutoff, evidence=("source_cutoff",),
                         physical=("written_at", "visible_at")):
        raise ApprovalConflict("campaign ADD head is unsealed or from the future")
    snapshot, receipt = _verified_management_record(row)
    refs = [_management_origin_ref(raw) for raw in json.loads(snapshot.input_json).get("pending_add_origin_refs", ())]
    for decision in receipt.decisions:
        if decision.action is ManageAction.ADD_PARTIAL and decision.campaign_plan.add_origin is None:
            refs.append(_origin_from_selection(snapshot, decision).ref)
    keyed = {}
    for ref in refs:
        if ref.campaign_id != receipt.trade_campaign_id or ref.revision > receipt.revision:
            raise ApprovalConflict("campaign ADD carried origin owner/revision changed")
        key = (ref.campaign_id, ref.revision, ref.decision_id)
        if key in keyed and keyed[key] != ref:
            raise ApprovalConflict("campaign ADD duplicate origin changed")
        keyed[key] = ref
    terminal = {d.position_id for d in receipt.decisions if d.action in (ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY)}
    invalidated = (snapshot.view.invalidation is True or receipt.state_after in (
        TradeCampaignState.INVALIDATED, TradeCampaignState.EMERGENCY_EXIT, TradeCampaignState.FLAT))
    live, retired = [], []
    for key in sorted(keyed):
        ref = keyed[key]
        origin = _read_origin(connection, ref, as_of=as_of)
        intent = origin.intent
        if intent.created_at > as_of:
            raise ApprovalConflict("campaign ADD original intent is from the future")
        physical = connection.execute("SELECT quantity,position_version,symbol,side FROM shadow_account_positions WHERE position_id=?",
                                      (intent.position_id,)).fetchone()
        reason = None
        if _origin_consumed(connection, origin):
            reason = "positive_fill_consumed"
        elif as_of >= ref.expires_at:
            reason = "original_intent_expired"
        elif invalidated or intent.position_id in terminal:
            reason = "terminal_campaign_decision"
        elif physical is None or physical["quantity"] <= 0:
            reason = "physical_parent_closed"
        elif (physical["position_version"], physical["symbol"], physical["side"]) != (
                intent.position_version, intent.symbol, intent.side.value):
            reason = "physical_parent_version_changed"
        else:
            identity = resolve_campaign_identity(connection, scenario_id=intent.scenario_id, symbol=intent.symbol,
                side=intent.side, as_of=as_of)
            if identity is None:
                raise ApprovalConflict("campaign ADD current root is unavailable")
            if identity.campaign_id != ref.campaign_id:
                reason = "physical_root_changed"
        if reason is None:
            _assert_add_origin_rung_available(connection, intent, as_of=as_of)
            live.append(origin)
        else:
            retired.append((ref, reason))
    return tuple(live), tuple(retired)


def _select_parent_origin(origins, position_id, intent):
    own = tuple(o for o in origins if o.intent.position_id == position_id)
    if intent is None:
        # The public reader and app both order by exact original PK. HOLD may
        # preserve several unresolved permissions; it selects the earliest one.
        return next(iter(own), None)
    same = tuple(o for o in own if o.intent.manage_intent_id == intent.manage_intent_id)
    if len(same) > 1 or any(o.intent != intent for o in same):
        raise ApprovalConflict("campaign ADD full original intent cannot be renewed or made ambiguous")
    return next(iter(same), None)


def _add_disposition_row(row):
    stamp = lambda at: datetime.fromtimestamp(at, timezone.utc)
    ref = decode_campaign_dispatch_ref(row["dispatch_ref_json"])
    origin = _management_origin_ref(json.loads(row["origin_ref_json"]))
    if (ref.campaign_id, ref.campaign_revision, ref.decision_id) != (
            row["trade_campaign_id"], row["campaign_revision"], row["decision_id"]):
        raise ApprovalConflict("campaign ADD disposition identity changed")
    return CampaignAddDisposition(dispatch_ref=ref, origin_ref=origin, reason=row["reason"],
        target_revision=row["target_revision"], binding_digest=row["binding_digest"],
        source_cutoff=stamp(row["source_cutoff"]), written_at=stamp(row["written_at"]),
        visible_at=None if row["visible_at"] is None else stamp(row["visible_at"]))


def _verified_add_disposition(connection, row):
    result = _add_disposition_row(row)
    ref = result.dispatch_ref
    snapshot, decision, _ = _dispatch_selection(connection, ref.campaign_id, ref.campaign_revision,
                                               ref.decision_id, result.source_cutoff)
    from auto_trade.position.models import ManageAction
    if decision.action is not ManageAction.ADD_PARTIAL:
        raise ApprovalConflict("campaign ADD disposition selection changed")
    origin = _selected_add_origin(connection, ref, snapshot, decision, as_of=result.source_cutoff)
    if result.origin_ref != origin.ref or (result.target_revision, result.binding_digest) != (
            snapshot.target.decision_revision, snapshot.target.binding_digest):
        raise ApprovalConflict("campaign ADD disposition original binding changed")
    return result


def read_add_disposition(connection, dispatch_ref: CampaignDispatchRef, *, as_of: datetime) -> CampaignAddDisposition | None:
    """Current exact selection outcome; no older/later selection inference."""
    if not connection.in_transaction or type(dispatch_ref) is not CampaignDispatchRef:
        raise ApprovalConflict("campaign ADD disposition read requires transaction and exact reference")
    row = connection.execute("SELECT * FROM campaign_add_dispositions_v1 WHERE trade_campaign_id=? "
        "AND campaign_revision=? AND decision_id=?", (dispatch_ref.campaign_id,
            dispatch_ref.campaign_revision, dispatch_ref.decision_id)).fetchone()
    if row is None:
        return None
    cutoff = _management_time(as_of)
    if not _available_at(row, cutoff, evidence=("source_cutoff",),
                         physical=("written_at", "visible_at")):
        raise ApprovalConflict("campaign ADD disposition is unsealed or from the future")
    result = _verified_add_disposition(connection, row)
    if result.dispatch_ref != dispatch_ref:
        raise ApprovalConflict("campaign ADD disposition origin changed")
    return result


class CampaignManagementJournal:
    """Same-runtime read snapshots and two-phase append-only decision receipts.

    Call capture once/root after urgent execution and a new jointly published
    target. Call the pure controller in app, then commit the chosen decisions
    BEFORE normal dispatch. A receipt is evidence, never allocation or approval.
    """
    def __init__(self, path, *, clock, read_only: bool = False):
        if type(read_only) is not bool:
            raise TypeError("journal read_only must be boolean")
        self.path, self.clock, self.read_only = Path(path), clock, read_only
        if not read_only:
            with self._connection() as connection:
                install_campaign_schema(connection)

    @contextmanager
    def _connection(self, *, read_only=False):
        if self.read_only and not read_only:
            raise PermissionError("campaign journal was opened read-only")
        connection = (sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None)
                      if read_only else sqlite3.connect(self.path, isolation_level=None))
        connection.row_factory = sqlite3.Row
        try:
            if read_only:
                connection.execute("PRAGMA query_only=ON")
            yield connection
        finally:
            connection.close()

    def flat_observation_key(self, *, as_of: datetime) -> str | None:
        """Settled-input digest for the physical lifecycle pass, or ``None`` when unsettled.

        ``flat_candidates`` keeps matching a physically closed root forever (it has no
        "already observed at this digest" exclusion) and its keyset cursor restarts at
        ``None`` whenever a page is not full, so the caller re-reads and re-commits sealed
        history on every tick. This is the cheap revision witness that lets it skip that
        work: it aggregates every durable relation the candidate scan and ``_flat_source``
        read — append-only evidence by row count, sealed count and max stamps; the current
        projections by the state columns they mutate in place. Two equal keys therefore
        prove no new physical evidence exists, so the pass would rebuild byte-identical
        sources, recapture the stored observation and write nothing.

        ``None`` means the inputs are NOT settled at ``as_of``: some row is unsealed (it
        still needs recovery) or is stamped after the cutoff (a later cutoff makes it
        readable with no further write). Neither may be latched, so the caller must run
        the pass. This is a durable-evidence key, never a TTL or a clock window: only a
        ledger write moves it.
        """
        cutoff = _management_time(as_of)
        parts: list[str] = []
        settled = True
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not _FLAT_KEY_RELATIONS <= names:
                return None  # An assembly without the whole effect book cannot prove settlement.
            for table in _FLAT_KEY_SEALED_RELATIONS:
                total, sealed, written, visible = connection.execute(
                    f"SELECT COUNT(*),COUNT(visible_at),COALESCE(MAX(written_at),0),"
                    f"COALESCE(MAX(visible_at),0) FROM {table}").fetchone()
                settled = settled and total == sealed and written <= cutoff and visible <= cutoff
                parts.append(f"{table}={total},{sealed},{written!r},{visible!r}")
            total, sealed, written, visible, available = connection.execute(
                "SELECT COUNT(*),COUNT(visible_at),COALESCE(MAX(written_at),0),COALESCE(MAX(visible_at),0),"
                "COALESCE(MAX(available_at),0) FROM effect_transitions_v1").fetchone()
            settled = settled and total == sealed and max(written, visible, available) <= cutoff
            parts.append(f"effect_transitions_v1={total},{sealed},{written!r},{visible!r},{available!r}")
            total, sealed, visible, available = connection.execute(
                "SELECT COUNT(*),COUNT(visible_at),COALESCE(MAX(visible_at),0),"
                "COALESCE(MAX(available_at),'') FROM shadow_account_fills").fetchone()
            settled = settled and total == sealed and visible <= cutoff
            parts.append(f"shadow_account_fills={total},{sealed},{visible!r},{available!r}")
            for sql in _FLAT_KEY_CURRENT_SQL:
                # tuple(): this connection's row_factory yields sqlite3.Row, whose repr
                # carries its object address and would reseed the digest on every read.
                parts.append(repr(tuple(connection.execute(sql).fetchone())))
        return _digest(*parts) if settled else None

    def flat_candidates(self, *, as_of: datetime, after_campaign_id: str | None = None,
                        limit: int = 64) -> CampaignFlatCandidatePage:
        """Keyset page of physically closed candidates, including missed/recoverable roots.

        Not a FLAT proof. The caller must capture each root and advance next_after;
        completed pages may be scanned again without generating new observations.
        """
        from auto_trade.storage.exposure_targets import _assert_runtime_visible
        cutoff = _management_time(as_of)
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("physical lifecycle candidate limit must be 1..256")
        if after_campaign_id is not None:
            _flat_identity(after_campaign_id)
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            _assert_runtime_visible(connection, as_of)
            rows = connection.execute("SELECT c.trade_campaign_id FROM trade_campaigns_v1 c "
                "WHERE (? IS NULL OR c.trade_campaign_id>?) AND c.opened_at<=? AND c.written_at<=? AND c.visible_at<=? "
                "AND (EXISTS (SELECT 1 FROM campaign_lifecycle_observations_v1 h WHERE h.trade_campaign_id=c.trade_campaign_id "
                "AND h.visible_at IS NULL) OR (EXISTS (SELECT 1 FROM inventory_layers_v1 l JOIN layer_fill_attributions_v1 f USING(layer_id) "
                "WHERE l.trade_campaign_id=c.trade_campaign_id AND f.signed_quantity<0) "
                "AND NOT EXISTS (SELECT 1 FROM inventory_layers_v1 l JOIN shadow_account_positions p "
                "ON p.position_id=l.parent_position_id WHERE l.trade_campaign_id=c.trade_campaign_id AND p.quantity<>0))) "
                "ORDER BY c.trade_campaign_id LIMIT ?", (after_campaign_id, after_campaign_id, cutoff, cutoff, cutoff, limit + 1)).fetchall()
            ids = tuple(r[0] for r in rows[:limit])
            return CampaignFlatCandidatePage(trade_campaign_ids=ids, next_after=ids[-1] if len(rows) > limit else None)

    def capture_flat(self, trade_campaign_id: str, *, as_of: datetime) -> CampaignFlatObservation | None:
        """Read one physical close. Known nonflat returns None; unknown evidence raises.

        No clock sampling, target publication, budget reset, or action election.
        Reobserving an identical closure returns its original captured context.
        """
        _flat_identity(trade_campaign_id)
        cutoff = _management_time(as_of)
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            source = _flat_source(connection, trade_campaign_id, as_of)
            if source is None:
                return None
            latest = connection.execute("SELECT * FROM campaign_lifecycle_observations_v1 WHERE trade_campaign_id=? "
                "ORDER BY revision DESC LIMIT 1", (trade_campaign_id,)).fetchone()
            previous = 0 if latest is None else latest["revision"]
            captured = _flat_observation(source, as_of, previous)
            if latest is not None:
                if latest["written_at"] > cutoff or (latest["visible_at"] is not None and latest["visible_at"] > cutoff):
                    raise ApprovalConflict("physical lifecycle observation is newer than cutoff")
                if latest["physical_digest"] == captured.physical_digest:
                    return _flat_receipt(latest).observation
                if latest["visible_at"] is None:
                    raise ApprovalConflict("previous physical lifecycle observation needs recovery")
            return captured

    def commit_flat(self, observation: CampaignFlatObservation) -> CampaignLifecycleReceipt:
        """CAS a physical observation, then seal after commit at the actual clock."""
        from auto_trade.storage.visibility_clock import attest_visibility_clock
        if type(observation) is not CampaignFlatObservation:
            raise ValueError("physical lifecycle commit requires CampaignFlatObservation")
        source = json.loads(observation.source_json)
        if (source.get("kind") != "physical_flat" or source.get("target") is not None
                or observation != _flat_observation(source, observation.source_cutoff, observation.previous_revision)
                or type(observation.previous_revision) is not int or observation.previous_revision < 0):
            raise ApprovalConflict("physical lifecycle observation payload differs")
        encoded = _management_json(observation)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            old = connection.execute("SELECT * FROM campaign_lifecycle_observations_v1 WHERE trade_campaign_id=? AND physical_digest=?",
                (observation.trade_campaign_id, observation.physical_digest)).fetchone()
            if old is not None:
                if old["observation_json"] != encoded:
                    raise ApprovalConflict("physical lifecycle retry context changed")
                if old["visible_at"] is not None:
                    receipt = _flat_receipt(old)
                    connection.execute("COMMIT")
                    return receipt  # A historical receipt, no new decision authority.
            else:
                current = _flat_source(connection, observation.trade_campaign_id, observation.source_cutoff)
                if current is None or _management_json(current) != observation.source_json:
                    raise ApprovalConflict("physical lifecycle source changed before commit")
                latest = connection.execute("SELECT revision,visible_at FROM campaign_lifecycle_observations_v1 "
                    "WHERE trade_campaign_id=? ORDER BY revision DESC LIMIT 1", (observation.trade_campaign_id,)).fetchone()
                if (0 if latest is None else latest[0]) != observation.previous_revision or (latest is not None and latest[1] is None):
                    raise ApprovalConflict("physical lifecycle revision CAS failed")
                # The fence takes the RAW observation; the stored write floors at the source it
                # records, so the row never predates its own cutoff and the event floor never
                # becomes the clock (same shape as ``seal_campaign_visibility``'s MAX seal).
                # A strict refusal here fails on the tick clock's own monotonic tie-breaker
                # (``app/ticks.py`` ``_monotonic_now`` adds 1us when the injected clock has not
                # moved), which is a microsecond of bookkeeping, not knowledge from the future.
                observed = _management_time(self.clock())
                attest_visibility_clock(connection, "campaign_management", observed)
                written = max(observed, _management_time(observation.source_cutoff))
                connection.execute("INSERT INTO campaign_lifecycle_observations_v1 VALUES (?,?,?,?,?,?,?,NULL)",
                    (observation.trade_campaign_id, observation.previous_revision + 1, observation.thesis_root_id,
                     observation.physical_digest, _management_time(observation.source_cutoff), encoded, written))
            connection.execute("COMMIT")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM campaign_lifecycle_observations_v1 WHERE trade_campaign_id=? AND physical_digest=?",
                (observation.trade_campaign_id, observation.physical_digest)).fetchone()
            receipt = self._seal_flat_row(connection, row)
            connection.execute("COMMIT")
            return receipt

    def _seal_flat_row(self, connection, row):
        from auto_trade.storage.visibility_clock import attest_visibility_clock
        receipt = _flat_receipt(row)
        if receipt.visible_at is not None:
            return receipt
        # Same floor on the seal side: the fence records the raw observation, the published
        # ``visible_at`` can never precede the write or the cutoff it makes visible.
        observed = _management_time(self.clock())
        attest_visibility_clock(connection, "campaign_management", observed)
        visible = max(observed, row["written_at"], row["source_cutoff"])
        connection.execute("UPDATE campaign_lifecycle_observations_v1 SET visible_at=? "
            "WHERE trade_campaign_id=? AND revision=? AND visible_at IS NULL", (visible, row["trade_campaign_id"], row["revision"]))
        return _flat_receipt(dict(row) | {"visible_at": visible})

    def recover_flat(self, trade_campaign_id: str) -> CampaignLifecycleReceipt | None:
        """Seal original history after restart, even if today's inventory has changed."""
        _flat_identity(trade_campaign_id)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM campaign_lifecycle_observations_v1 WHERE trade_campaign_id=? "
                "ORDER BY revision DESC LIMIT 1", (trade_campaign_id,)).fetchone()
            receipt = None if row is None else self._seal_flat_row(connection, row)
            connection.execute("COMMIT")
            return receipt

    def latest_flat(self, trade_campaign_id: str, *, as_of: datetime,
                    require_current: bool = False) -> CampaignLifecycleReceipt | None:
        """PIT receipt history. require_current additionally proves the same close now.

        A later fill must not make an old historical FLAT the current state.
        Current-table validation is strict; it cannot replay a later book backwards.
        """
        _flat_identity(trade_campaign_id)
        cutoff = _management_time(as_of)
        if type(require_current) is not bool:
            raise ValueError("require_current must be bool")
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM campaign_lifecycle_observations_v1 WHERE trade_campaign_id=? "
                "AND source_cutoff<=? AND written_at<=? AND visible_at<=? ORDER BY revision DESC LIMIT 1",
                (trade_campaign_id, cutoff, cutoff, cutoff)).fetchone()
            if row is None:
                return None
            receipt = _flat_receipt(row)
            if require_current:
                source = _flat_source(connection, trade_campaign_id, as_of)
                if source is None or _digest(_management_json(source["physical"])) != receipt.observation.physical_digest:
                    return None
            return receipt

    def capture(self, *, target: CampaignExposureTarget, portfolio: PortfolioRiskSnapshot,
                plans: tuple[CampaignParentPlan, ...], rates: RoundTripCostRates, as_of: datetime, evidence_digest: str,
                invalidation: bool | None = None, margin_available_cash: float | None = None,
                rebalance_floor_notional_usdt: float = 0.0,
                rebalance_bracket: VenueBracket | None = None) -> CampaignManagementSnapshot:
        from auto_trade.position.models import TradeCampaignView, TradeCampaignParent, TradeCampaignState
        from auto_trade.risk.models import CampaignExposureTarget, PendingExposureOrder, VenueBracket
        from auto_trade.risk.joint_allocation import campaign_remaining_risk_cash
        if type(target) is not CampaignExposureTarget or not isinstance(rates, RoundTripCostRates):
            raise ValueError("campaign capture requires typed target and cost rates")
        cutoff = _management_time(as_of)
        if target.as_of > as_of or not isinstance(evidence_digest, str) or not evidence_digest.strip():
            raise ValueError("campaign capture requires visible target and source evidence digest")
        if rebalance_bracket is not None and (type(rebalance_bracket) is not VenueBracket
                or rebalance_bracket.symbol != target.symbol or rebalance_bracket.as_of > as_of):
            raise ValueError("campaign rebalance bracket must match symbol and source cutoff")
        plans = tuple(sorted(plans, key=lambda p: p.position_id))
        if any(type(plan) is not CampaignParentPlan for plan in plans) or len({p.position_id for p in plans}) != len(plans):
            raise ValueError("campaign capture requires unique typed normal plans")
        if any(plan.available_at > target.as_of for plan in plans):
            raise ApprovalConflict("normal plan receipt is newer than target source cutoff")
        if margin_available_cash is not None and (type(margin_available_cash) not in (int, float)
                or not math.isfinite(margin_available_cash) or not 0 <= margin_available_cash <= portfolio.available_balance):
            raise ValueError("campaign margin must be known within the supplied portfolio balance")
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            source = _management_source(connection, target, cutoff=cutoff, rates=rates)
            _management_portfolio(portfolio, source, target)
            latest = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? "
                                        "ORDER BY revision DESC LIMIT 1", (target.campaign_id,)).fetchone()
            payload = dict(source=source, target=target, plans=plans, rates=rates, evidence_digest=evidence_digest,
                invalidation=invalidation, margin_available_cash=margin_available_cash,
                rebalance_floor_notional_usdt=rebalance_floor_notional_usdt, rebalance_bracket=rebalance_bracket,
                portfolio_as_of=portfolio.as_of, portfolio_equity=portfolio.equity, portfolio_balance=portfolio.available_balance)
            # Internal carry is derived only for a genuinely new input. Otherwise
            # deriving this head's own origin would manufacture one extra revision
            # on every exact retry, and an unsealed exact retry could not recover.
            if latest is not None:
                if latest["written_at"] > cutoff:
                    raise ApprovalConflict("campaign management source write is newer than read cutoff")
                old, _ = _verified_management_record(latest)
                old_payload = json.loads(old.input_json)
                for name in ("pending_add_origin_refs", "retired_add_origin_refs"):
                    old_payload.pop(name, None)
                if _management_json(old_payload) == _management_json(payload):
                    if latest["visible_at"] is not None and latest["visible_at"] > cutoff:
                        raise ApprovalConflict("campaign management revision is newer than read cutoff")
                    return replace(old, recorded_decisions=None if latest["visible_at"] is None else _management_decisions(latest["decisions_json"]),
                        recorded_state_after=None if latest["visible_at"] is None else TradeCampaignState(latest["state_after"]),
                        publication_pending=latest["visible_at"] is None)
                if latest["visible_at"] is None or max(latest["written_at"], latest["visible_at"]) > cutoff:
                    raise ApprovalConflict("previous campaign management revision is unavailable")
            origins, retired = _origin_head(connection, latest, as_of=as_of)
            if origins:
                payload["pending_add_origin_refs"] = tuple(o.ref for o in origins)
            if retired:
                payload["retired_add_origin_refs"] = retired
            actual = {p["position_id"]: p for p in source["physical"]}
            if {p.position_id for p in plans} != set(actual):
                raise ApprovalConflict("normal plans must cover every actual campaign parent exactly once")
            parents = []
            for plan in plans:
                physical = actual[plan.position_id]
                if plan.position_version != physical["position_version"]:
                    raise ApprovalConflict("normal plan parent version changed")
                identity = resolve_campaign_identity(connection, scenario_id=plan.scenario_id, symbol=target.symbol,
                    side=Side(physical["side"]), as_of=target.as_of)
                if identity is None or (identity.campaign_id, identity.thesis_root_id) != (
                        target.campaign_id, source["root"]["thesis_root_id"]):
                    raise ApprovalConflict("normal plan has no exact source root provenance")
                # Match the source to this physical parent, not merely another alias in the root.
                source_scenarios = connection.execute("SELECT DISTINCT f.scenario_id FROM execution_order_facts f "
                    "JOIN campaign_order_bindings_v1 b USING(client_order_id) JOIN inventory_layers_v1 l USING(layer_id) "
                    "WHERE l.parent_position_id=?", (plan.position_id,)).fetchall()
                if source_scenarios and {r[0] for r in source_scenarios} != {plan.scenario_id}:
                    raise ApprovalConflict("normal plan scenario does not own this physical parent")
                if not source_scenarios and plan.scenario_id != source["root"]["scenario_id"]:
                    raise ApprovalConflict("legacy parent source is unproven")
                candidate = _candidate_record(connection, plan.scenario_id)
                if plan.add_intent is not None:
                    from auto_trade.storage.effect_store import position_identity
                    intent = plan.add_intent
                    if ((intent.symbol, intent.side.value) != (target.symbol, physical["side"])
                            or position_identity(intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value) != plan.position_id
                            or intent.expires_at <= target.as_of):
                        raise ApprovalConflict("normal ADD intent physical identity or lifetime differs")
                    # Existing 08 assembler and 06 verifier own permission/rung
                    # semantics (including derived rungs). No second leg catalog.
                    if candidate is None or not any(leg["leg_id"] == intent.leg_id for leg in candidate["legs"]):
                        raise ApprovalConflict("normal ADD intent has no recorded origin parent leg")
                elif plan.planned_add_leg_id is not None and (candidate is None or not any(
                        leg["leg_id"] == plan.planned_add_leg_id and leg["role"] == "add" for leg in candidate["legs"])):
                    raise ApprovalConflict("normal planned ADD needs its declared leg or actual typed intent")
                layers = [layer for layer in source["layers"] if layer["parent_position_id"] == plan.position_id]
                consumed = set(plan.consumed_add_leg_ids)
                for layer in layers:
                    if connection.execute("SELECT 1 FROM layer_fill_attributions_v1 WHERE layer_id=? "
                            "AND signed_quantity>0 LIMIT 1", (layer["layer_id"],)).fetchone():
                        consumed.add(layer["planned_leg_id"])
                orders = tuple(PendingExposureOrder(p["order_id"], p["kind"], p["quantity"] * target.valuation_price,
                    p["cancel_pending"]) for p in source["pending"] if p["parent_position_id"] == plan.position_id)
                desired = source.get("desired_sources", {}).get(plan.position_id)
                selected_origin = _select_parent_origin(origins, plan.position_id, plan.add_intent)
                parents.append(TradeCampaignParent(position_id=plan.position_id, position_version=physical["position_version"],
                    side=Side(physical["side"]), layer_ids=tuple(layer["layer_id"] for layer in layers),
                    remaining_quantity=physical["quantity"], pending_orders=orders, facts=plan.facts,
                    planned_add_leg_id=plan.planned_add_leg_id if selected_origin is None else selected_origin.intent.planned_add_leg_id,
                    add_band=plan.add_band if selected_origin is None else selected_origin.intent.add_band,
                    consumed_add_leg_ids=tuple(consumed), lifecycle=plan.lifecycle,
                    desired_demand=None if desired is None else desired.demand,
                    desired_decision=None if desired is None else desired.decision,
                    add_origin=None if selected_origin is None else selected_origin.ref))
            source_json = _management_json(source)
            input_json = _management_json(payload)
            previous = 0 if latest is None else latest["revision"]
            state = TradeCampaignState.SCOUT if latest is None else TradeCampaignState(latest["state_after"])
            if invalidation is True:
                state = TradeCampaignState.INVALIDATED
            elif state not in (TradeCampaignState.INVALIDATED, TradeCampaignState.EMERGENCY_EXIT):
                if not parents:
                    state = TradeCampaignState.FLAT
                elif len({p.side for p in parents}) > 1:
                    state = TradeCampaignState.HEDGED
                elif any(p["kind"] == "reduce" and p["quantity"] > 0 for p in source["pending"]):
                    state = TradeCampaignState.REDUCING
                elif any(count[2] for count in source["counts"]):
                    state = TradeCampaignState.HARVESTING
                elif len({leg for p in parents for leg in p.consumed_add_leg_ids}) > 1:
                    state = TradeCampaignState.BUILDING
            capacity = source["capacity"]
            budget = source["root"]["initial_risk_budget_cash"]
            unrepresented = tuple(sorted(p["order_id"] for p in source["pending"]
                                         if p["parent_position_id"] not in actual and p["quantity"] > 0))
            coords = {field: getattr(target, field) for field in ("symbol", "as_of", "portfolio_version", "reservation_version",
                "decision_revision", "binding_digest", "policy_version", "valuation_price", "unit")}
            cash = source["cash"]
            view = TradeCampaignView(**coords, trade_campaign_id=target.campaign_id, state=state, revision=previous + 1,
                evidence_digest=evidence_digest, parents=tuple(parents), parent_targets=source["parent_targets"],
                parents_complete=not unrepresented, invalidation=invalidation, initial_budget_cash=budget,
                remaining_budget_cash=None if capacity is None else campaign_remaining_risk_cash(capacity, current_group_budget_cash=budget),
                active_stop_risk_cash=None if capacity is None else capacity.active_stop_risk_cash,
                pending_risk_cash=None if capacity is None else capacity.pending_risk_cash,
                remaining_cost_tail_cash=None if capacity is None else capacity.remaining_cost_tail_cash,
                margin_available_cash=margin_available_cash,
                net_cash=cash["cumulative_net_cash"] if cash is not None else None if any(c[1] for c in source["counts"]) else 0.0,
                last_evidence_digest=None if latest is None else latest["last_evidence_digest"],
                last_target_digest=None if latest is None else latest["last_target_digest"],
                rebalance_floor_notional_usdt=rebalance_floor_notional_usdt, rebalance_bracket=rebalance_bracket)
            return CampaignManagementSnapshot(view=view, target=target, thesis_root_id=source["root"]["thesis_root_id"],
                input_digest=_digest(input_json, _management_json(view)), source_cutoff=as_of, previous_revision=previous,
                source_json=source_json, input_json=input_json,
                unrepresented_pending_order_ids=unrepresented)

    def commit(self, snapshot: CampaignManagementSnapshot, decisions: tuple[ManageDecision, ...],
               *, state_after: TradeCampaignState) -> CampaignManagementReceipt:
        from auto_trade.position.models import TradeCampaignState, ManageDecision, ManageAction
        from auto_trade.storage.visibility_clock import attest_visibility_clock
        if type(snapshot) is not CampaignManagementSnapshot or not isinstance(state_after, TradeCampaignState):
            raise ValueError("campaign commit requires typed snapshot and resulting state")
        if snapshot.view.state in (TradeCampaignState.INVALIDATED, TradeCampaignState.EMERGENCY_EXIT):
            permitted = {snapshot.view.state, TradeCampaignState.EMERGENCY_EXIT}
            if state_after not in permitted:
                raise ApprovalConflict("campaign invalidation/emergency cannot be reset by a journal proposal")
        if state_after is TradeCampaignState.FLAT and (snapshot.unrepresented_pending_order_ids or any(
                p.remaining_quantity != 0 or p.pending_orders is None or any(o.remaining_notional_usdt > 0 for o in p.pending_orders)
                for p in snapshot.view.parents)):
            raise ApprovalConflict("campaign cannot record FLAT before physical inventory and pending are empty")
        decisions = tuple(decisions)
        by_parent = {p.position_id: p for p in snapshot.view.parents}
        for decision in decisions:
            if type(decision) is not ManageDecision or decision.position_id not in by_parent:
                raise ApprovalConflict("chosen campaign decision has no captured parent")
            plan = decision.campaign_plan
            if (decision.position_version != by_parent[decision.position_id].position_version or plan is None
                    or (plan.trade_campaign_id, plan.campaign_revision, plan.target_decision_revision, plan.target_binding_digest) != (
                        snapshot.view.trade_campaign_id, snapshot.view.revision, snapshot.target.decision_revision, snapshot.target.binding_digest)):
                raise ApprovalConflict("chosen campaign decision coordinates differ from snapshot")
            if decision.action is ManageAction.ADD_PARTIAL and plan.add_origin != by_parent[decision.position_id].add_origin:
                raise ApprovalConflict("chosen campaign ADD origin differs from captured parent")
        if len({d.decision_id for d in decisions}) != len(decisions):
            raise ValueError("duplicate chosen campaign decision")
        encoded = _management_json(decisions)
        clean = replace(snapshot, recorded_decisions=None, recorded_state_after=None, publication_pending=False)
        captured = _management_json(clean)
        campaign_id = snapshot.view.trade_campaign_id
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            old = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? AND input_digest=?",
                                      (campaign_id, snapshot.input_digest)).fetchone()
            if old is not None:
                if (_management_snapshot(old["snapshot_json"]), old["decisions_json"], old["state_after"]) != (clean, encoded, state_after.value):
                    raise ApprovalConflict("campaign decision retry payload changed")
                if old["visible_at"] is not None:
                    connection.execute("COMMIT")
                    return _management_receipt(old)  # Absolutely no clock or DB writes.
            else:
                if (_digest(snapshot.input_json, _management_json(snapshot.view)) != snapshot.input_digest
                        or snapshot.view.revision != snapshot.previous_revision + 1):
                    raise ApprovalConflict("campaign input digest/revision is malformed")
                request = json.loads(snapshot.input_json)
                if (request["target"] != json.loads(_management_json(snapshot.target))
                        or snapshot.thesis_root_id != request["source"]["root"]["thesis_root_id"]
                        or snapshot.view.trade_campaign_id != snapshot.target.campaign_id
                        or snapshot.view.evidence_digest != request["evidence_digest"]):
                    raise ApprovalConflict("campaign snapshot target/root/source identity changed")
                source = _management_source(connection, snapshot.target, cutoff=_management_time(snapshot.source_cutoff),
                                             rates=RoundTripCostRates(**request["rates"]))
                if _management_json(source) != snapshot.source_json or request["source"] != json.loads(snapshot.source_json):
                    raise ApprovalConflict("campaign source book/cash/ownership changed before commit")
                last = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? "
                                          "ORDER BY revision DESC LIMIT 1", (campaign_id,)).fetchone()
                if (0 if last is None else last["revision"]) != snapshot.previous_revision or (last is not None and last["visible_at"] is None):
                    raise ApprovalConflict("campaign management revision CAS failed")
                origins, retired = _origin_head(connection, last, as_of=snapshot.source_cutoff)
                if (_management_json(tuple(o.ref for o in origins)) != _management_json(request.get("pending_add_origin_refs", ()))
                        or _management_json(retired) != _management_json(request.get("retired_add_origin_refs", ()))):
                    raise ApprovalConflict("campaign ADD origin carry changed before commit")
                for parent in snapshot.view.parents:
                    supplied = any(p["position_id"] == parent.position_id and p.get("add_intent") is not None
                                   for p in request["plans"])
                    intent = _management_add_intent(snapshot, parent.position_id) if supplied else None
                    original = _select_parent_origin(origins, parent.position_id, intent)
                    if parent.add_origin != (None if original is None else original.ref):
                        raise ApprovalConflict("campaign ADD parent origin differs from exact carry")
                written = _management_time(self.clock())
                attest_visibility_clock(connection, "campaign_management", written)
                cutoff = _management_time(snapshot.source_cutoff)
                if clock_trails_evidence(written, cutoff):
                    raise ApprovalConflict("campaign journal write precedes its source receipt")
                # The fence recorded the RAW observation; the ROW floors at the source receipt it
                # records. The cutoff carries the tick's +1us monotonic tie-break, so a clock
                # sampled here trails it by microseconds on a stepped/frozen clock — flooring keeps
                # the journal row from predating its own source without inventing an observation.
                written = max(written, cutoff)
                connection.execute("INSERT INTO campaign_management_decisions_v1 "
                    "(trade_campaign_id,revision,thesis_root_id,input_digest,source_cutoff,snapshot_json,decisions_json,state_after,"
                    "last_evidence_digest,last_target_digest,written_at,visible_at,selection_digest) VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,?)",
                    (campaign_id, snapshot.view.revision, snapshot.thesis_root_id, snapshot.input_digest,
                     _management_time(snapshot.source_cutoff), captured, encoded, state_after.value,
                     snapshot.view.evidence_digest, snapshot.target.binding_digest, written,
                     _digest(snapshot.input_digest, encoded, state_after.value)))
            connection.execute("COMMIT")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? AND input_digest=?",
                                      (campaign_id, snapshot.input_digest)).fetchone()
            receipt = self._seal_row(connection, row)
            connection.execute("COMMIT")
            return receipt

    def _seal_row(self, connection, row):
        from auto_trade.storage.visibility_clock import attest_visibility_clock
        _verified_management_record(row)
        if row["visible_at"] is not None:
            return _management_receipt(row)
        visible = _management_time(self.clock())
        attest_visibility_clock(connection, "campaign_management", visible)
        floor = max(row["written_at"], row["source_cutoff"])
        if clock_trails_evidence(visible, floor):
            raise ApprovalConflict("campaign journal seal precedes its actual source write")
        visible = max(visible, floor)  # visible never precedes the write it publishes
        connection.execute("UPDATE campaign_management_decisions_v1 SET visible_at=? "
            "WHERE trade_campaign_id=? AND revision=? AND visible_at IS NULL",
            (visible, row["trade_campaign_id"], row["revision"]))
        return _management_receipt(dict(row) | {"visible_at": visible})

    def recover(self, trade_campaign_id: str) -> CampaignManagementReceipt | None:
        """Publish an already committed record at actual recovery time.

        Does not recapture/revise an old decision against today's book. After
        recovery app must obtain a fresh physical/target snapshot for dispatch.
        A missing or already sealed row observes no clock and performs no write.
        """
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? "
                                     "ORDER BY revision DESC LIMIT 1", (trade_campaign_id,)).fetchone()
            if row is None:
                connection.execute("COMMIT")
                return None
            snapshot = _management_snapshot(row["snapshot_json"])
            # Preserve the original encoded view digest across additive optional
            # fields. Typed decoding supplies None for old rows without rewriting history.
            original_view = json.loads(row["snapshot_json"])["view"]
            if (snapshot.input_digest != _digest(snapshot.input_json, _management_json(original_view))
                    or (snapshot.input_digest, snapshot.view.revision, snapshot.thesis_root_id,
                        snapshot.view.trade_campaign_id, _management_time(snapshot.source_cutoff)) != (
                        row["input_digest"], row["revision"], row["thesis_root_id"], row["trade_campaign_id"], row["source_cutoff"])
                    or json.loads(snapshot.input_json)["source"] != json.loads(snapshot.source_json)):
                raise ApprovalConflict("campaign recovery source digest/revision differs")
            receipt = self._seal_row(connection, row)
            connection.execute("COMMIT")
            return receipt

    def latest(self, trade_campaign_id: str, *, as_of: datetime) -> CampaignManagementReceipt | None:
        cutoff = _management_time(as_of)
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? "
                "AND source_cutoff<=? AND written_at<=? AND visible_at<=? ORDER BY revision DESC LIMIT 1",
                (trade_campaign_id, cutoff, cutoff, cutoff)).fetchone()
            return None if row is None else _verified_management_record(row)[1]

    def records(self, *, as_of: datetime) -> tuple[CampaignManagementReceipt, ...]:
        """Offline PIT enumeration of actual decision receipts, ordered root/revision.

        No current-state inference, source backfill, migration or publication.
        Physical lifecycle observations remain distinct from action decisions.
        """
        return tuple(receipt for _, receipt in self.records_with_inputs(as_of=as_of))

    def records_with_inputs(self, *, as_of: datetime) -> tuple[tuple[CampaignManagementSnapshot, CampaignManagementReceipt], ...]:
        """Return original verified snapshots and receipts under the same PIT cut.

        This reads stored inputs verbatim through the historical codec, without
        recapturing current targets, renewing intents or filling legacy fields.
        """
        cutoff = _management_time(as_of)
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            rows = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE source_cutoff<=? "
                "AND written_at<=? AND visible_at<=? ORDER BY trade_campaign_id,revision", (cutoff, cutoff, cutoff))
            return tuple(_verified_management_record(row) for row in rows)


    def pending_add_origins(self, trade_campaign_id: str, *, as_of: datetime) -> tuple[PendingCampaignAddOrigin, ...]:
        _flat_identity(trade_campaign_id)
        _management_time(as_of)
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? "
                                     "ORDER BY revision DESC LIMIT 1", (trade_campaign_id,)).fetchone()
            return _origin_head(connection, row, as_of=as_of)[0]

    def add_disposition(self, dispatch_ref: CampaignDispatchRef, *, as_of: datetime) -> CampaignAddDisposition | None:
        with self._connection(read_only=True) as connection:
            connection.execute("BEGIN")
            return read_add_disposition(connection, dispatch_ref, as_of=as_of)

    def record_add_disposition(self, dispatch_ref: CampaignDispatchRef, *, reason: str) -> CampaignAddDisposition:
        """Record this selected attempt's pre-effect deferral, not origin retirement.

        The caller supplies an actual final-risk refusal reason. It grants no
        authority and cannot change an old order, allocation, TTL or cash budget.
        """
        from auto_trade.storage.visibility_clock import attest_visibility_clock
        from auto_trade.storage.exposure_targets import _assert_runtime_visible
        from auto_trade.position.models import ManageAction
        if type(dispatch_ref) is not CampaignDispatchRef or type(reason) is not str or not reason.strip() or reason != reason.strip():
            raise ValueError("ADD disposition needs an exact dispatch reference and reason")
        key = (dispatch_ref.campaign_id, dispatch_ref.campaign_revision, dispatch_ref.decision_id)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            old = connection.execute("SELECT * FROM campaign_add_dispositions_v1 WHERE trade_campaign_id=? "
                                    "AND campaign_revision=? AND decision_id=?", key).fetchone()
            if old is not None:
                if old["dispatch_ref_json"] != _management_json(dispatch_ref) or old["reason"] != reason:
                    raise ApprovalConflict("campaign ADD disposition replay changed")
                if old["visible_at"] is not None:
                    result = _verified_add_disposition(connection, old)
                    connection.execute("COMMIT")
                    return result
            else:
                now = self.clock()
                written = _management_time(now)
                _assert_runtime_visible(connection, now)
                snapshot, decision, parent = _dispatch_selection(connection, *key, now)
                if decision.action is not ManageAction.ADD_PARTIAL:
                    raise ApprovalConflict("campaign ADD disposition requires an ADD selection")
                latest = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? "
                    "ORDER BY revision DESC LIMIT 1", (key[0],)).fetchone()
                if latest["revision"] != key[1]:
                    raise ApprovalConflict("campaign ADD disposition selection was superseded")
                origins, _ = _origin_head(connection, latest, as_of=now)
                origin = _selected_add_origin(connection, dispatch_ref, snapshot, decision, as_of=now)
                if origin not in origins:
                    raise ApprovalConflict("campaign ADD disposition origin is no longer pending")
                published = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
                binding_floor = (None if published is None or published["visible_at"] is None
                                 else max(published["as_of"], published["written_at"], published["visible_at"]))
                if (binding_floor is None or clock_trails_evidence(written, binding_floor)
                        or (published["decision_revision"], published["binding_digest"]) != (
                            snapshot.target.decision_revision, snapshot.target.binding_digest)):
                    raise ApprovalConflict("campaign ADD disposition selected binding is unavailable")
                # Floor the ROW's stamp at the binding it refuses against (sub-tick tie-break only
                # — a larger trail already raised above) so it never predates its source. ``written``
                # stays the RAW observation for the fence below: attesting the floored value raised
                # the durable high-water mark above the physical clock, and the very next seal —
                # reading that same unmoved clock — was refused as a regression that never happened
                # (astra REFUTE S1, 2026-09-13).
                stamp = max(written, binding_floor)
                if json.loads(published["intent_bindings_json"]).get(origin.intent.manage_intent_id) != ["position", origin.intent.position_id]:
                    raise ApprovalConflict("campaign ADD disposition has no exact selected intent binding")
                physical = connection.execute("SELECT quantity,position_version FROM shadow_account_positions WHERE position_id=?",
                                              (parent.position_id,)).fetchone()
                if physical is None or (physical[0], physical[1]) != (parent.remaining_quantity, parent.position_version):
                    raise ApprovalConflict("campaign ADD disposition physical parent changed")
                if connection.execute("SELECT 1 FROM execution_order_facts WHERE campaign_dispatch_ref_json=? LIMIT 1",
                                      (_management_json(dispatch_ref),)).fetchone():
                    raise ApprovalConflict("campaign ADD disposition is only for pre-effect refusal")
                attest_visibility_clock(connection, "campaign_add_disposition", written)  # RAW
                connection.execute("INSERT INTO campaign_add_dispositions_v1 VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                    (*key, _management_json(dispatch_ref), _management_json(origin.ref), reason,
                     snapshot.target.decision_revision, snapshot.target.binding_digest, stamp, stamp))
            connection.execute("COMMIT")
        return self.recover_add_disposition(dispatch_ref)

    def recover_add_disposition(self, dispatch_ref: CampaignDispatchRef) -> CampaignAddDisposition | None:
        from auto_trade.storage.visibility_clock import attest_visibility_clock
        if type(dispatch_ref) is not CampaignDispatchRef:
            raise ValueError("ADD disposition recovery requires exact dispatch reference")
        key = (dispatch_ref.campaign_id, dispatch_ref.campaign_revision, dispatch_ref.decision_id)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM campaign_add_dispositions_v1 WHERE trade_campaign_id=? "
                                    "AND campaign_revision=? AND decision_id=?", key).fetchone()
            if row is None:
                connection.execute("COMMIT")
                return None
            result = _verified_add_disposition(connection, row)
            if result.dispatch_ref != dispatch_ref:
                raise ApprovalConflict("campaign ADD disposition recovery origin changed")
            if row["visible_at"] is not None:
                connection.execute("COMMIT")
                return result
            # Validate original evidence at its own cutoff. A later selection or
            # fill cannot rewrite this earlier refusal, nor can it revive it.
            _read_origin(connection, result.origin_ref, as_of=result.source_cutoff)
            visible = _management_time(self.clock())
            attest_visibility_clock(connection, "campaign_add_disposition", visible)
            floor = max(row["source_cutoff"], row["written_at"])
            if clock_trails_evidence(visible, floor):
                raise ApprovalConflict("campaign ADD disposition seal precedes source write")
            visible = max(visible, floor)  # visible never precedes the write it publishes
            connection.execute("UPDATE campaign_add_dispositions_v1 SET visible_at=? WHERE trade_campaign_id=? "
                               "AND campaign_revision=? AND decision_id=? AND visible_at IS NULL", (visible, *key))
            connection.execute("COMMIT")
            return _add_disposition_row(dict(row) | {"visible_at": visible})


def decode_campaign_dispatch_ref(encoded: str | None) -> CampaignDispatchRef | None:
    if encoded is None:
        return None
    try:
        return CampaignDispatchRef(**json.loads(encoded))
    except (TypeError, ValueError, KeyError) as exc:
        raise ApprovalConflict("campaign_dispatch_ref_invalid") from exc


def _dispatch_selection(connection, campaign_id, revision, decision_id, as_of):
    row = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? AND revision=?",
                             (campaign_id, revision)).fetchone()
    if row is None:
        raise ApprovalConflict("campaign_dispatch_decision_missing")
    cutoff = _management_time(as_of)
    if not _available_at(row, cutoff, evidence=("source_cutoff",),
                         physical=("written_at", "visible_at")):
        raise ApprovalConflict("campaign_dispatch_decision_unavailable")
    snapshot, receipt = _verified_management_record(row)
    if receipt.selection_digest is None:
        raise ApprovalConflict("campaign_dispatch_legacy_selection_unverified")
    selected = tuple(d for d in receipt.decisions if d.decision_id == decision_id)
    if len(selected) != 1:
        raise ApprovalConflict("campaign_dispatch_decision_missing")
    decision = selected[0]
    plan = decision.campaign_plan
    if plan is None or (plan.trade_campaign_id, plan.campaign_revision,
            plan.target_decision_revision, plan.target_binding_digest) != (
            campaign_id, revision, snapshot.target.decision_revision, snapshot.target.binding_digest):
        raise ApprovalConflict("campaign_dispatch_plan_changed")
    parent = next((p for p in snapshot.view.parents if p.position_id == decision.position_id), None)
    if parent is None or parent.position_version != decision.position_version:
        raise ApprovalConflict("campaign_dispatch_parent_changed")
    return snapshot, decision, parent


def _selected_add_origin(connection, ref, snapshot, decision, *, as_of):
    carried = decision.campaign_plan.add_origin
    if carried is None:
        if ref.origin_revision is not None:
            raise ApprovalConflict("campaign_dispatch_origin_not_selected")
        return _origin_from_selection(snapshot, decision)
    if (ref.origin_revision, ref.origin_decision_id) != (carried.revision, carried.decision_id):
        raise ApprovalConflict("campaign_dispatch_origin_not_selected")
    parent = next(p for p in snapshot.view.parents if p.position_id == decision.position_id)
    refs = tuple(_management_origin_ref(raw) for raw in json.loads(snapshot.input_json).get("pending_add_origin_refs", ()))
    if parent.add_origin != carried or carried not in refs:
        raise ApprovalConflict("campaign_dispatch_origin_not_carried")
    return _read_origin(connection, carried, as_of=as_of)


def campaign_dispatch_ref_required(connection, order, *, planned_add_leg_id=None) -> bool:
    """Recognize new campaign actions without relabeling legacy order lineage."""
    if order.action is OrderAction.REDUCE:
        return bool(order.source_decision_id and order.source_decision_id.startswith("campaign-decision-"))
    if order.action is not OrderAction.ADD:
        return False
    from auto_trade.storage.effect_store import position_identity
    parent = position_identity(order.scenario_id, order.leg_id, order.symbol, order.side.value)
    rows = connection.execute("SELECT j.snapshot_json,j.decisions_json FROM campaign_management_decisions_v1 j "
        "WHERE j.trade_campaign_id IN (SELECT trade_campaign_id FROM inventory_layers_v1 WHERE parent_position_id=?) "
        "AND j.revision=(SELECT MAX(n.revision) FROM campaign_management_decisions_v1 n WHERE n.trade_campaign_id=j.trade_campaign_id)",
        (parent,)).fetchall()
    for row in rows:
        snapshot = _management_snapshot(row["snapshot_json"])
        plans = json.loads(snapshot.input_json)["plans"]
        if any(p.get("add_intent", {}).get("manage_intent_id") == order.intent_id
               for p in plans if p.get("add_intent") is not None):
            return True
        for raw in json.loads(snapshot.input_json).get("pending_add_origin_refs", ()):
            # Recognition is not authorization: the actual transaction validator
            # independently requires visible, current, unconsumed original proof.
            origin = connection.execute("SELECT snapshot_json FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? "
                "AND revision=?", (raw["campaign_id"], raw["revision"])).fetchone()
            if origin is not None and any(p.get("add_intent", {}).get("manage_intent_id") == order.intent_id
                    for p in json.loads(_management_snapshot(origin[0]).input_json)["plans"] if p.get("add_intent") is not None):
                return True
    return False


def validate_campaign_dispatch_ref(connection, ref: CampaignDispatchRef, *, as_of: datetime,
        order=None, client_order_id: str | None = None, planned_add_leg_id: str | None = None) -> None:
    """Current ordinary authority inside the existing prepare/claim/fill transaction.

    The caller excludes already-accepted maker facts. A durable P0/P1 reduction
    bypasses ordinary target lifetime; it never derives urgency from order text.
    """
    from auto_trade.storage.effect_store import position_identity
    from auto_trade.storage.exposure_targets import _assert_runtime_visible, _book, _decode, read_exposure_demand_sources
    from auto_trade.position.models import ManageAction, DownstreamRoute, campaign_rebalance_bracket_digest
    from auto_trade.position.priority import situation_priority
    if not connection.in_transaction or type(ref) is not CampaignDispatchRef:
        raise ApprovalConflict("campaign_dispatch_ref_invalid")
    if order is not None:
        client_order_id = order.client_order_id
        side = order.side if order.action is OrderAction.ADD else Side.SHORT if order.side is Side.LONG else Side.LONG
        facts = dict(action=order.action.value, symbol=order.symbol, position_side=side.value,
            scenario_id=order.scenario_id, leg_id=order.leg_id, order_quantity=order.quantity,
            source_decision_id=order.source_decision_id or (order.decision_id if order.action is OrderAction.ADD else None),
            source_intent_id=order.intent_id, source_intent_digest=order.intent_payload_digest,
            planned_add_leg_id=planned_add_leg_id, close_position=order.close_position)
    else:
        stored = connection.execute("SELECT f.*,o.action,p.close_position FROM execution_order_facts f "
            "JOIN effect_outbox o USING(client_order_id) JOIN execution_projections p USING(client_order_id) "
            "WHERE f.client_order_id=?", (client_order_id,)).fetchone()
        if stored is None:
            raise ApprovalConflict("campaign_dispatch_order_missing")
        facts = dict(stored)
    # The caller hands a RAW store clock (``effect_store._resolve_campaign_dispatch_ref`` passes
    # ``self._knowledge_clock()``), while every coordinate read below was stamped on the TICK clock,
    # which leads it by microseconds whenever ``app/ticks._monotonic_now`` had to break a tie. Floor
    # the cutoff at THIS dispatch's own approval/prepare coordinate before anything is read.
    #
    # The floor deliberately does NOT come from ``snapshot.source_cutoff`` any more (astra REFUTE S0,
    # 2026-09-13): that let the row being authorised choose the coordinate it was authorised at, so
    # one future row widened every freshness window behind it. This coordinate belongs to the ORDER
    # instead — it is fixed before the journal is consulted and cannot be moved by what is found
    # there — and ``_dispatch_selection`` below still compares ``source_cutoff`` STRICTLY against it,
    # so a snapshot postdating even this order's own approval is refused outright.
    own_decision_at = order.approved_at if order is not None else (
        None if facts.get("prepared_at") is None else datetime.fromisoformat(facts["prepared_at"]))
    if own_decision_at is not None:
        as_of = max(as_of, own_decision_at)
    snapshot, decision, parent = _dispatch_selection(connection, ref.campaign_id,
        ref.campaign_revision, ref.decision_id, as_of)
    actual_parent = position_identity(facts["scenario_id"], facts["leg_id"], facts["symbol"], facts["position_side"])
    action = OrderAction(facts["action"])
    expected_action = OrderAction.ADD if decision.action is ManageAction.ADD_PARTIAL else OrderAction.REDUCE
    if (action != expected_action or decision.action not in (ManageAction.ADD_PARTIAL, ManageAction.PARTIAL_EXIT,
            ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY) or decision.position_id != actual_parent
            or (facts["symbol"], facts["position_side"]) != (snapshot.view.symbol, parent.side.value)
            or (action is OrderAction.REDUCE and facts["source_decision_id"] != decision.decision_id)):
        raise ApprovalConflict("campaign_dispatch_order_source_mismatch")
    quantity, cap = facts["order_quantity"], decision.campaign_plan.requested_quantity
    if (type(quantity) not in (int, float) or not math.isfinite(quantity) or quantity <= 0
            or cap is None or quantity > cap and not math.isclose(quantity, cap, rel_tol=1e-12, abs_tol=0)):
        raise ApprovalConflict("campaign_dispatch_quantity_exceeds_cap")
    owners = connection.execute("SELECT DISTINCT trade_campaign_id FROM inventory_layers_v1 WHERE parent_position_id=?",
                                (actual_parent,)).fetchall()
    if len(owners) != 1 or owners[0][0] != ref.campaign_id:
        raise ApprovalConflict("campaign_dispatch_root_changed")
    urgent = (action is OrderAction.REDUCE and decision.priority.value in (0, 1)
        and situation_priority(decision.situation) is decision.priority
        and decision.required_downstream_route is DownstreamRoute.RISK_REDUCE)
    if urgent:
        if ref.origin_revision is not None:
            raise ApprovalConflict("campaign_dispatch_origin_action_mismatch")
        return
    _assert_runtime_visible(connection, as_of)
    latest = connection.execute("SELECT MAX(revision) FROM campaign_management_decisions_v1 WHERE trade_campaign_id=?",
                                (ref.campaign_id,)).fetchone()[0]
    if latest != ref.campaign_revision:
        raise ApprovalConflict("campaign_dispatch_decision_superseded")
    published = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    cutoff = _management_time(as_of)
    if published is None or not _available_at(published, cutoff, evidence=("as_of",),
                                              physical=("written_at", "visible_at")):
        raise ApprovalConflict("campaign_dispatch_target_unavailable")
    if (published["decision_revision"], published["binding_digest"]) != (
            snapshot.target.decision_revision, snapshot.target.binding_digest):
        raise ApprovalConflict("campaign_dispatch_target_changed")
    target = next((p for p in _decode(published["payload_json"]).parents if p.parent_position_id == actual_parent), None)
    if target is None or target.campaign_id != ref.campaign_id or target.target_notional_usdt is None:
        raise ApprovalConflict("campaign_dispatch_target_unknown")
    book = _book(connection)
    physical = next((p for p in book["positions"] if p["position_id"] == actual_parent), None)
    if physical is None or (physical["position_version"], physical["quantity"]) != (parent.position_version, parent.remaining_quantity):
        raise ApprovalConflict("campaign_dispatch_parent_changed")
    pending = []
    for item in book["orders"]:
        if item["client_order_id"] == client_order_id or position_identity(item["scenario_id"], item["leg_id"],
                item["symbol"], item["position_side"]) != actual_parent:
            continue
        if item["effect_state"] == "unknown_reconcile" or item["status"] == "unknown":
            raise ApprovalConflict("campaign_dispatch_pending_unknown")
        q = physical["quantity"] if item["close_position"] else item["requested_quantity"] - item["cumulative_filled_quantity"]
        cancel = connection.execute("SELECT cancel_requested_at FROM passive_order_projections WHERE client_order_id=?",
                                    (item["client_order_id"],)).fetchone()
        pending.append((item["client_order_id"], "reduce" if item["action"] == "reduce" else "increase", q,
                        cancel is not None and cancel[0] is not None))
    original_pending = [(p["order_id"], p["kind"], p["quantity"], p["cancel_pending"])
        for p in json.loads(snapshot.source_json)["pending"]
        if p["parent_position_id"] == actual_parent and p["order_id"] != client_order_id]
    if sorted(pending) != sorted(original_pending):
        raise ApprovalConflict("campaign_dispatch_pending_changed")
    desired = read_exposure_demand_sources(connection, decision_at=as_of).get(actual_parent)
    if parent.desired_demand is not None:
        if desired is None or (desired.demand, desired.decision) != (parent.desired_demand, parent.desired_decision):
            raise ApprovalConflict("campaign_dispatch_source_changed")
        if desired.demand.status_at(as_of) != "active":
            raise ApprovalConflict("campaign_dispatch_source_" + desired.demand.status_at(as_of))
    elif desired is not None:
        raise ApprovalConflict("campaign_dispatch_source_changed")
    net = physical["quantity"] + math.fsum(p[2] * (1 if p[1] == "increase" else -1) for p in pending)
    target_q = target.target_notional_usdt / target.valuation_price
    permitted = max(0.0, target_q - net) if action is OrderAction.ADD else min(physical["quantity"], max(0.0, net - target_q))
    if quantity > permitted and not math.isclose(quantity, permitted, rel_tol=1e-12, abs_tol=0):
        raise ApprovalConflict("campaign_dispatch_quantity_exceeds_target")
    if action is OrderAction.REDUCE:
        if ref.origin_revision is not None:
            raise ApprovalConflict("campaign_dispatch_origin_action_mismatch")
        bracket = snapshot.view.rebalance_bracket
        plan = decision.campaign_plan
        if plan.rebalance_bracket_digest is not None:
            if (bracket is None or bracket.version != plan.rebalance_bracket_version
                    or campaign_rebalance_bracket_digest(bracket) != plan.rebalance_bracket_digest
                    or not bracket.usable(as_of, symbol=facts["symbol"], version=plan.rebalance_bracket_version)):
                raise ApprovalConflict("campaign_dispatch_bracket_unavailable")
        return
    if read_add_disposition(connection, ref, as_of=as_of) is not None:
        raise ApprovalConflict("campaign_dispatch_selected_attempt_deferred")
    origin = _selected_add_origin(connection, ref, snapshot, decision, as_of=as_of)
    head = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? AND revision=?",
                              (ref.campaign_id, ref.campaign_revision)).fetchone()
    if origin not in _origin_head(connection, head, as_of=as_of)[0]:
        raise ApprovalConflict("campaign_dispatch_origin_retired")
    raw_intent = json.loads(_management_json(origin.intent))
    current_intent = next((p["add_intent"] for p in json.loads(snapshot.input_json)["plans"]
        if p["position_id"] == actual_parent and p.get("add_intent") is not None), None)
    if ((current_intent != raw_intent and (current_intent is not None or decision.campaign_plan.add_origin is None))
            or (facts["source_intent_id"], facts["source_intent_digest"], facts["source_decision_id"], facts["planned_add_leg_id"]) != (
                raw_intent["manage_intent_id"], raw_intent["payload_digest"], raw_intent["decision_id"], raw_intent["planned_add_leg_id"])
            or origin.intent.position_version != parent.position_version):
        raise ApprovalConflict("campaign_dispatch_add_origin_changed")
    if datetime.fromisoformat(raw_intent["created_at"]) > as_of or datetime.fromisoformat(raw_intent["expires_at"]) <= as_of:
        raise ApprovalConflict("campaign_dispatch_origin_expired")
    if quantity > origin.ref.quantity_cap:
        raise ApprovalConflict("campaign_dispatch_origin_cap_exceeded")
    if _origin_consumed(connection, origin):
        raise ApprovalConflict("campaign_dispatch_origin_consumed")


def campaign_dispatch_denial(connection, *, client_order_id: str, as_of: datetime) -> str | None:
    row = connection.execute("SELECT campaign_dispatch_ref_json FROM execution_order_facts WHERE client_order_id=?",
                             (client_order_id,)).fetchone()
    if row is None or row[0] is None:
        return None  # Legacy NULL never acquires invented current provenance.
    try:
        validate_campaign_dispatch_ref(connection, decode_campaign_dispatch_ref(row[0]),
            client_order_id=client_order_id, as_of=as_of)
    except (ApprovalConflict, ValueError, TypeError, KeyError) as exc:
        return str(exc) if isinstance(exc, ApprovalConflict) else "campaign_dispatch_source_invalid"
    return None


def validate_campaign_reduce_cancellation(connection, *, client_order_id: str,
        decision_id: str, request_id: str, now: datetime) -> None:
    """Prove supersession inside the existing fenced, never-filled exit seal.

    Only an earlier ordinary campaign partial can lose its target permission.
    Protective/urgent/legacy exits retain their existing recovery owner.
    """
    from auto_trade.position.models import ManageAction, Situation
    cutoff = _management_time(now)
    rows = connection.execute("SELECT j.* FROM campaign_management_decisions_v1 j JOIN "
        "(SELECT trade_campaign_id,MAX(revision) AS revision FROM campaign_management_decisions_v1 "
        "GROUP BY trade_campaign_id) latest USING(trade_campaign_id,revision)").fetchall()
    matching = [(row, decision) for row in rows for decision in _management_decisions(row["decisions_json"])
                if decision.decision_id == decision_id]
    if len(matching) != 1:
        raise ApprovalConflict("campaign cancellation is not the latest recorded decision")
    row, decision = matching[0]
    plan = decision.campaign_plan
    if (row["visible_at"] is None or max(row["source_cutoff"], row["written_at"], row["visible_at"]) > cutoff
            or decision.action is not ManageAction.CANCEL_RESTING or plan is None
            or (client_order_id, request_id) not in plan.cancel_requests
            or (plan.trade_campaign_id, plan.campaign_revision) != (row["trade_campaign_id"], row["revision"])):
        raise ApprovalConflict("campaign cancellation receipt is unavailable or mismatched")
    target = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    if (target is None or target["visible_at"] is None
            or max(target["as_of"], target["written_at"], target["visible_at"]) > cutoff
            or (target["decision_revision"], target["binding_digest"]) != (
                plan.target_decision_revision, plan.target_binding_digest)):
        raise ApprovalConflict("campaign cancellation target changed")
    position = connection.execute("SELECT position_version FROM shadow_account_positions WHERE position_id=? AND quantity>0",
                                  (decision.position_id,)).fetchone()
    if position is None or position[0] != decision.position_version:
        raise ApprovalConflict("campaign cancellation parent changed")
    order = connection.execute("SELECT source_decision_id,scenario_id,leg_id,symbol,position_side "
        "FROM execution_order_facts WHERE client_order_id=?", (client_order_id,)).fetchone()
    if order is None or order["source_decision_id"] is None:
        raise ApprovalConflict("campaign cancellation has no source decision")
    from auto_trade.storage.effect_store import position_identity
    if position_identity(order["scenario_id"], order["leg_id"], order["symbol"], order["position_side"]) != decision.position_id:
        raise ApprovalConflict("campaign cancellation source parent differs")
    old_rows = connection.execute("SELECT * FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? AND revision<?",
                                  (row["trade_campaign_id"], row["revision"])).fetchall()
    prior = [(old, item) for old in old_rows for item in _management_decisions(old["decisions_json"])
             if item.decision_id == order["source_decision_id"]]
    if len(prior) != 1:
        raise ApprovalConflict("campaign cancellation source is not a recorded campaign action")
    old, source = prior[0]
    if (old["visible_at"] is None or max(old["source_cutoff"], old["written_at"], old["visible_at"]) > cutoff
            or source.action is not ManageAction.PARTIAL_EXIT or source.priority.value not in (2, 3)
            or source.campaign_plan is None
            or source.position_id != decision.position_id
            or (source.campaign_plan.trade_campaign_id, source.campaign_plan.campaign_revision) != (old["trade_campaign_id"], old["revision"])
            or source.campaign_plan.target_decision_revision >= plan.target_decision_revision):
        raise ApprovalConflict("campaign cancellation cannot supersede a protective or current exit")
    snapshot = _management_snapshot(old["snapshot_json"])
    parent = next((p for p in snapshot.view.parents if p.position_id == source.position_id), None)
    if parent is None:
        raise ApprovalConflict("campaign cancellation source parent is not captured")
    if parent.desired_demand is None and parent.desired_decision is None:
        if source.situation is Situation.NO_MATERIAL_CHANGE and source.policy_version == "manage:campaign:v1":
            return  # Existing native allocation partial, no ordinary source lineage.
        raise ApprovalConflict("campaign cancellation has no original ordinary source")
    from auto_trade.storage.exposure_targets import _decode_demand_source
    origin = parent.desired_decision
    demand = parent.desired_demand
    prior_payload = json.loads(json.loads(snapshot.source_json)["target_publication"]["payload_json"])
    prior_record = prior_payload.get("desired_sources", {}).get(source.position_id)
    current_record = json.loads(target["payload_json"]).get("desired_sources", {}).get(source.position_id)
    if prior_record is None or current_record is None:
        raise ApprovalConflict("campaign cancellation desired source publication is missing")
    previous_desired = _decode_demand_source(prior_record)
    current_desired = _decode_demand_source(current_record)
    if (previous_desired.demand != demand or previous_desired.decision != origin
            or origin.action is not ManageAction.PARTIAL_EXIT or origin.priority.value not in (2, 3)
            or current_desired.decision.action is not ManageAction.PARTIAL_EXIT
            or current_desired.demand.status_at(now) != "active"
            or demand.status_at(snapshot.target.as_of) != "active"
            or source.proposed_geometry is None or origin.proposed_geometry is None
            or replace(origin.proposed_geometry, exit_fraction=source.proposed_geometry.exit_fraction) != source.proposed_geometry
            or (source.situation, source.priority, source.policy_version) != (origin.situation, origin.priority, origin.policy_version)
            or source.evidence_refs != origin.evidence_refs + (f"source_decision:{origin.decision_id}",
                f"desired_source:{demand.request_id}", f"target:{snapshot.target.binding_digest}")):
        raise ApprovalConflict("campaign cancellation is not an active original ordinary partial")
    root = (row["trade_campaign_id"], row["thesis_root_id"])
    if any((record.get("campaign_id"), record.get("thesis_root_id")) != root for record in (prior_record, current_record)):
        raise ApprovalConflict("campaign cancellation desired source root differs")
    if current_desired.demand.request_id == demand.request_id:
        if current_desired != previous_desired:
            raise ApprovalConflict("campaign cancellation same source payload changed")
    elif demand.request_id not in current_record.get("superseded_request_ids", []):
        raise ApprovalConflict("campaign cancellation desired source has no explicit ancestry")
