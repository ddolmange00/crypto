"""DX05 target facts in runtime.sqlite3; existing effect transactions own execution.

No sizing or reservation engine lives here. Order bindings record which parent's
target an existing prepare/claim consumed, including its exact quantity and intent.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Optional

from auto_trade.execution.approval import ApprovalConflict
from auto_trade.storage.kill import AuthorityVersionStore
from auto_trade.storage.visibility_clock import (
    CLOCK_TIEBREAK_TOLERANCE_SECONDS,
    attest_visibility_clock,
    clock_trails_evidence,
    stamp_after_cutoff,
)
from auto_trade.storage.trade_campaign_ledger import CampaignIdentity, resolve_campaign_identity
from auto_trade.position.models import ManageDecision
from auto_trade.risk.models import (ExposureTarget, CampaignExposureTarget, ParentExposureTarget, ExposureTargetSet,
                                    ParentExposureDemand, ParentExposureRelease, ExposureDemandValidity,
                                    ExposureReleaseDisposition)
from auto_trade.strategies.models import Side

_TERMINAL = {"filled", "canceled", "rejected", "expired"}
#: Seconds the effect writer's attested clock may lead an exposure decision clock before the
#: read is refused as future evidence. The tick clock adds a +1µs monotonic tie-breaker per tick
#: (``app/ticks._monotonic_now``); anything beyond a millisecond is a genuine skew, not bookkeeping.
#: One definition for every lane — see ``infra/visibility_clock``.
RUNTIME_CLOCK_TIEBREAK_TOLERANCE_SECONDS = CLOCK_TIEBREAK_TOLERANCE_SECONDS


def _legacy_parent_of(owners, order):
    """The legacy (pre-ledger, ``campaign_id=None``) owner a working order belongs to, else None."""
    from auto_trade.storage.effect_store import position_identity  # local: effect_store imports this module

    parent = position_identity(order["scenario_id"], order["leg_id"], order["symbol"], order["position_side"])
    owner = owners.get(parent)
    return owner if owner is not None and owner["campaign_id"] is None else None


def _json(value):
    def encode(item):
        if isinstance(item, datetime):
            return item.astimezone(timezone.utc).isoformat()
        raise TypeError(type(item).__name__)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=encode)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def exposure_decision_digest(decision):
    """Use the existing campaign journal's canonical decision serialization."""
    from auto_trade.storage.trade_campaign_ledger import _management_json
    return hashlib.sha256(_management_json(decision).encode()).hexdigest()


def exposure_release_evidence_digest(source):
    """Normal source semantics, excluding refreshed decision/frame identities."""
    from auto_trade.position.models import ManageDecision
    from auto_trade.storage.trade_campaign_ledger import _management_json
    if type(source) is ManageDecision:
        refs = tuple(r for r in source.evidence_refs
                     if not r.startswith(("frame:", "receipt:", "decision:", "position:")))
        if not refs:
            raise ValueError("release requires normal evidence beyond receipt/identity")
        return _digest(dict(situation=source.situation.value, policy=source.policy_version,
            geometry=json.loads(_management_json(source.proposed_geometry)), evidence_refs=refs))
    from auto_trade.setup.models import ScenarioCandidate
    if type(source) is not ScenarioCandidate:
        raise ValueError("release source must be normal decision or scenario candidate")
    return _digest(dict(input_digest=source.input_digest, symbol=source.symbol, side=source.side.value,
                        legs=json.loads(_management_json(source.legs))))


@dataclass(frozen=True, kw_only=True)
class ExposureReleaseRequest:
    """Full original normal source and intent; also re-exported by the gate.

    The source window is distinct from the original intent's own nonrenewable TTL.
    No quantity, allocation, cash or mutable execution outcome is carried here.
    """
    release: ParentExposureRelease
    increase_intent: object
    source: object

    def __post_init__(self):
        from auto_trade.position.intent import ManageIntent, manage_intent_payload_digest
        from auto_trade.position.models import ManageAction, DownstreamRoute
        from auto_trade.entry.models import EntryIntent
        from auto_trade.setup.models import ScenarioCandidate
        r, intent, source = self.release, self.increase_intent, self.source
        if type(r) is not ParentExposureRelease:
            raise ValueError("release request requires ParentExposureRelease")
        if r.source_digest != exposure_decision_digest(source) or r.source_evidence_digest != exposure_release_evidence_digest(source):
            raise ValueError("release source digest/evidence differs from full original source")
        if r.source_kind == "manage_decision":
            if type(intent) is not ManageIntent or type(source) is not ManageDecision:
                raise ValueError("management release needs original ManageIntent and ManageDecision")
            if (source.action is not ManageAction.ADD_PARTIAL or source.required_downstream_route is not DownstreamRoute.RISK_INCREASE
                    or source.priority.value != 5 or source.proposed_geometry is None
                    or source.proposed_geometry.add_band != intent.add_band):
                raise ValueError("release requires the existing elected normal ADD geometry")
            if (source.decision_id, source.position_id, source.position_version, r.source_ref_id,
                    r.increase_intent_id, r.increase_parent_key, r.planned_leg_id) != (
                    intent.decision_id, intent.position_id, intent.position_version, intent.decision_id,
                    intent.manage_intent_id, ("position", intent.position_id), intent.planned_add_leg_id):
                raise ValueError("release source/intent/physical owner/rung mismatch")
            if intent.payload_digest != manage_intent_payload_digest(intent):
                raise ValueError("release original intent payload digest differs")
        else:
            if type(intent) is not EntryIntent or type(source) is not ScenarioCandidate:
                raise ValueError("new-leg release needs full EntryIntent and ScenarioCandidate")
            if (r.increase_intent_id, r.source_ref_id, source.scenario_id, source.symbol, source.side,
                    r.planned_leg_id) != (intent.intent_id, intent.scenario_id, intent.scenario_id,
                    intent.symbol, intent.side, intent.leg_id):
                raise ValueError("release candidate/intent identity mismatch")
            if r.increase_parent_key[0] != "planned_leg" or not any(leg.leg_id == intent.leg_id for leg in source.legs):
                raise ValueError("release requires an actually declared planned leg")
        if r.increase_intent_payload_digest != intent.payload_digest:
            raise ValueError("release must preserve original intent payload")
        if not intent.created_at <= r.available_at < intent.expires_at:
            raise ValueError("release source is outside original intent lifetime")


def _encode_release_request(request):
    from auto_trade.storage.trade_campaign_ledger import _management_json
    return json.loads(_management_json(request))


def _decode_release_request(raw):
    from auto_trade.storage.trade_campaign_ledger import _management_decisions
    from auto_trade.position.intent import ManageIntent
    from auto_trade.setup.edge import CellKey
    r = dict(raw["release"])
    r["increase_parent_key"] = tuple(r["increase_parent_key"])
    r["validity_kind"] = ExposureDemandValidity(r["validity_kind"])
    for name in ("available_at", "expires_at"):
        if r[name] is not None:
            r[name] = datetime.fromisoformat(r[name])
    release = ParentExposureRelease(**r)
    if release.source_kind != "manage_decision":
        raise ApprovalConflict("new physical leg release requires integrated lifecycle proof")
    intent = dict(raw["increase_intent"])
    intent["side"] = Side(intent["side"])
    intent["cell_key"] = CellKey(**{**intent["cell_key"], "side": Side(intent["cell_key"]["side"])})
    intent["add_band"] = tuple(intent["add_band"])
    for name in ("created_at", "expires_at"):
        intent[name] = datetime.fromisoformat(intent[name])
    source, = _management_decisions(_json([raw["source"]]))
    return ExposureReleaseRequest(release=release, increase_intent=ManageIntent(**intent), source=source)


@dataclass(frozen=True, kw_only=True)
class ExposureSourceState:
    head_request_id: str
    retained_source: ExposureDemandSource
    release: Optional[ParentExposureRelease]
    latest_release_request: Optional[ExposureReleaseRequest]
    releases: tuple[ParentExposureRelease, ...]
    disposition: ExposureReleaseDisposition
    effective_demand: Optional[ParentExposureDemand]
    bound_origin_ref: Optional[tuple[int, str]]
    reason: str


def _source_state(record, flag):
    source = _decode_demand_source(record)
    requests = tuple(_decode_release_request(r["request"]) for r in record.get("releases", ()))
    releases = tuple(r.release for r in requests)
    disposition = ExposureReleaseDisposition(flag["disposition"])
    active = disposition in (ExposureReleaseDisposition.RETAINED, ExposureReleaseDisposition.RESTORED)
    return ExposureSourceState(head_request_id=record.get("head_request_id", source.demand.request_id),
        retained_source=source, release=releases[-1] if releases else None, releases=releases,
        latest_release_request=requests[-1] if requests else None,
        disposition=disposition, effective_demand=source.demand if active else None,
        bound_origin_ref=None if flag.get("bound_origin_ref") is None else tuple(flag["bound_origin_ref"]),
        reason=flag["reason"])


@dataclass(frozen=True)
class ExposureDemandSource:
    demand: ParentExposureDemand
    decision: ManageDecision

    def __post_init__(self):
        from auto_trade.position.models import ManageDecision, ManageAction, DownstreamRoute
        d, decision = self.demand, self.decision
        # ``isinstance`` for the decision, exact type for the demand: ``PlaybookDecision``
        # (manage/playbook.py) is a ManageDecision SUBCLASS whose type IS its provenance, and
        # 08 elects those reductions like any other (``manage_execution`` even labels this very
        # demand ``kind="playbook"``). An identity check silently refused every declared-manual
        # reduction — the source was rejected, so the parent kept managing with no demand.
        if type(d) is not ParentExposureDemand or not isinstance(decision, ManageDecision):
            raise ValueError("demand source requires typed demand and original ManageDecision")
        if (decision.position_id, decision.position_version, decision.decision_id, decision.policy_version) != (
                d.parent_position_id, d.source_position_version, d.source_decision_id, d.source_policy_version):
            raise ValueError("demand source decision coordinates differ")
        if exposure_decision_digest(decision) != d.source_decision_digest:
            raise ValueError("demand source decision digest differs")
        if decision.action not in (ManageAction.PARTIAL_EXIT, ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY):
            raise ValueError("only elected normal reductions can create a reduction demand")
        if decision.required_downstream_route is not DownstreamRoute.RISK_REDUCE or decision.priority.value not in (2, 3):
            raise ValueError("urgent/protective demand retains its existing execution owner")
        if not decision.evidence_refs:
            raise ValueError("normal demand requires elected evidence")
        if d.desired_quantity is not None:
            if decision.action in (ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY):
                if d.desired_quantity != 0:
                    raise ValueError("full exit demand must be explicit zero")
            else:
                geometry = decision.proposed_geometry
                if geometry is None or geometry.exit_fraction is None:
                    raise ValueError("partial demand requires original exit geometry")
                minimum = d.source_quantity * (1.0 - geometry.exit_fraction)
                if d.desired_quantity < minimum and not math.isclose(d.desired_quantity, minimum, rel_tol=1e-12, abs_tol=0):
                    raise ValueError("demand exceeds the elected partial reduction")


def _decode_demand_source(record):
    from auto_trade.storage.trade_campaign_ledger import _management_decisions
    raw = dict(record["source"]["demand"])
    raw["side"] = Side(raw["side"])
    raw["validity_kind"] = ExposureDemandValidity(raw["validity_kind"])
    for key in ("available_at", "expires_at"):
        if raw[key] is not None:
            raw[key] = datetime.fromisoformat(raw[key])
    decision, = _management_decisions(_json([record["source"]["decision"]]))
    return ExposureDemandSource(ParentExposureDemand(**raw), decision)


def _current_desired_sources(connection, decision_at):
    row = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    records = {} if row is None else json.loads(row["payload_json"]).get("desired_sources", {})
    if records and (row["visible_at"] is None or stamp_after_cutoff(
            max(row["as_of"], row["written_at"], row["visible_at"]), _epoch(decision_at))):
        raise ApprovalConflict("desired source is unsealed or from the future; recover before allocation")
    for parent, record in records.items():
        source = _decode_demand_source(record)
        if parent != source.demand.parent_position_id:
            raise ApprovalConflict("desired source parent key differs")
    return records


def read_exposure_demand_sources(connection, *, decision_at):
    """Strict current-source read, no writer/migration and no stale fallback.

    Expired/fulfilled goals remain in this map; inspect demand.status_at before
    proposing actions. Current target reads still own their separate cutoff API.
    """
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name='exposure_targets_v1'").fetchone() is None:
        return MappingProxyType({})
    return MappingProxyType({parent: _decode_demand_source(record)
                            for parent, record in _current_desired_sources(connection, decision_at).items()})


def _table(connection, name):
    return connection.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() is not None


def _release_flags(connection, records, decision_at):
    """Derive outcomes from the same DB. Never write a shadow execution counter."""
    result = {}
    cutoff = _epoch(decision_at)
    for parent, record in records.items():
        flag = dict(disposition="retained", reason="original_source", bound_origin_ref=None)
        releases = record.get("releases", ())
        if not releases:
            result[parent] = flag
            continue
        consumed = False
        observed_flags = []
        latest_binding = releases[-1]["selections"][-1]["binding_digest"]
        for entry in releases:
            request = _decode_release_request(entry["request"])
            intent, release = request.increase_intent, request.release
            for grant in entry["selections"]:
                flag = dict(disposition="unknown", reason="selected_outcome_missing",
                            bound_origin_ref=[grant["decision_revision"], grant["binding_digest"]])
                orders = connection.execute(
                    "SELECT b.client_order_id,b.parent_kind,b.parent_id,b.payload_digest,f.source_intent_id,"
                    "f.source_intent_digest,f.source_decision_id,f.planned_add_leg_id,o.state,o.action,"
                    "p.status,p.cumulative_filled_quantity,pp.working AS passive_working,c.trade_campaign_id,c.layer_id "
                    "FROM exposure_order_bindings_v1 b JOIN execution_order_facts f USING(client_order_id) "
                    "JOIN effect_outbox o USING(client_order_id) JOIN execution_projections p USING(client_order_id) "
                    "LEFT JOIN passive_order_projections pp USING(client_order_id) "
                    "JOIN campaign_order_bindings_v1 c USING(client_order_id) WHERE b.binding_digest=? AND b.intent_id=?",
                    (grant["binding_digest"], release.increase_intent_id)).fetchall()
                if not orders and grant["binding_digest"] != latest_binding:
                    # No physical attempt exists for this superseded grant.
                    # New preparation is fenced by the current target CAS.
                    continue
                working = False
                for order in orders:
                    if (order["source_intent_id"], order["source_intent_digest"], order["source_decision_id"],
                            order["planned_add_leg_id"], order["trade_campaign_id"], order["action"],
                            (order["parent_kind"], order["parent_id"])) != (
                            intent.manage_intent_id, intent.payload_digest, intent.decision_id, intent.planned_add_leg_id,
                            record["campaign_id"], "add", release.increase_parent_key):
                        raise ApprovalConflict("release execution binding differs from original source")
                    if order["cumulative_filled_quantity"] > 0:
                        proof = connection.execute("SELECT 1 FROM layer_fill_attributions_v1 f "
                            "JOIN execution_events e USING(event_id) WHERE f.layer_id=? AND e.client_order_id=? "
                            "AND f.signed_quantity>0 AND f.written_at<=? AND f.visible_at<=? LIMIT 1",
                            (order["layer_id"], order["client_order_id"], cutoff, cutoff)).fetchone()
                        if proof is None:
                            raise ApprovalConflict("release positive projection lacks visible physical fill attribution")
                        flag.update(disposition="consumed", reason="bound_positive_fill")
                        consumed = True
                        break
                    if order["state"] == "unknown_reconcile" or order["status"] == "unknown":
                        flag.update(disposition="unknown", reason="bound_order_unknown")
                        working = True
                    elif order["state"] in ("denied", "terminal") or order["status"] in _TERMINAL:
                        flag.update(disposition="restored", reason="bound_zero_fill_terminal")
                    else:
                        working = True
                        flag.update(disposition="conditional", reason="bound_order_pending")
                if consumed:
                    break
                # A valid accepted/working order remains a possible physical fill
                # after intent expiry. Expiry alone never erases that fact.
                if not working and (release.status_at(decision_at) != "active" or decision_at >= intent.expires_at):
                    flag.update(disposition="restored", reason="original_release_or_intent_expired")
                elif not orders and _table(connection, "campaign_management_decisions_v1"):
                    from auto_trade.storage.trade_campaign_ledger import (
                        _verified_management_record, _origin_from_selection, _read_origin,
                        read_add_disposition)
                    from auto_trade.execution.models import CampaignDispatchRef
                    from auto_trade.position.models import ManageAction
                    row = connection.execute("SELECT * FROM campaign_management_decisions_v1 "
                        "WHERE trade_campaign_id=? AND last_target_digest=? ORDER BY revision DESC LIMIT 1",
                        (record["campaign_id"], grant["binding_digest"])).fetchone()
                    if row is not None:
                        if row["visible_at"] is None or stamp_after_cutoff(
                                max(row["source_cutoff"], row["written_at"], row["visible_at"]), cutoff):
                            flag.update(disposition="unknown", reason="release_selection_unavailable")
                        else:
                            snapshot, receipt = _verified_management_record(row)
                            choices = [d for d in receipt.decisions if d.position_id == parent and d.action is ManageAction.ADD_PARTIAL]
                            for decision in choices:
                                origin_ref = decision.campaign_plan.add_origin
                                origin = (_origin_from_selection(snapshot, decision) if origin_ref is None
                                          else _read_origin(connection, origin_ref, as_of=decision_at))
                                if origin.intent != intent or receipt.selection_digest is None:
                                    continue
                                ref = CampaignDispatchRef(record["campaign_id"], receipt.revision, decision.decision_id,
                                    None if origin_ref is None else origin_ref.revision,
                                    None if origin_ref is None else origin_ref.decision_id)
                                disposition = read_add_disposition(connection, ref, as_of=decision_at)
                                flag.update(disposition="restored" if disposition is not None else "conditional",
                                            reason="bound_selection_deferred" if disposition is not None else "bound_selection_pending")
                observed_flags.append(dict(flag))
            if consumed:
                break
        if not consumed and observed_flags:
            # A newer zero-fill denial cannot erase an older unresolved order.
            rank = {"restored": 0, "conditional": 1, "unknown": 2}
            flag = max(observed_flags, key=lambda f: rank[f["disposition"]])
        result[parent] = flag
    return result


def read_exposure_source_states(connection, *, decision_at):
    """Read retained D plus explicit release state on the caller's PIT snapshot.

    Missing/unknown selected outcomes are UNKNOWN, never disappearance of D.
    CONSUMED requires a bound visible actual fill and does not expire afterwards.
    """
    if not connection.in_transaction:
        raise RuntimeError("exposure source states require caller transaction")
    if not _table(connection, "exposure_targets_v1"):
        return MappingProxyType({})
    _assert_runtime_visible(connection, decision_at)
    records = _current_desired_sources(connection, decision_at)
    flags = _release_flags(connection, records, decision_at)
    return MappingProxyType({parent: _source_state(record, flags[parent]) for parent, record in records.items()})


def _stage_releases(connection, records, requests, owners, *, as_of):
    owners = {o["parent_position_id"]: o for o in owners if o["parent_position_id"] is not None}
    flags = _release_flags(connection, records, as_of)
    staged, keys = {}, set()
    for request in requests:
        if type(request) is not ExposureReleaseRequest:
            raise ValueError("release_sources requires ExposureReleaseRequest")
        r, intent = request.release, request.increase_intent
        if r.parent_position_id in staged or r.request_id in keys:
            raise ApprovalConflict("duplicate release request/source owner")
        keys.add(r.request_id)
        old, owner = records.get(r.parent_position_id), owners.get(r.parent_position_id)
        if old is None or owner is None:
            raise ApprovalConflict("release requires its current retained physical source")
        d = _decode_demand_source(old).demand
        if r.source_kind != "manage_decision" or r.increase_parent_key != ("position", r.parent_position_id):
            raise ApprovalConflict("new physical leg release requires integrated declaration/lifecycle proof")
        if d.desired_quantity in (None, 0):
            raise ApprovalConflict("unknown/terminal zero source cannot be released by ordinary ADD")
        if flags[r.parent_position_id]["disposition"] == "consumed":
            raise ApprovalConflict("original reduction is already consumed; no new release needed")
        encoded = _encode_release_request(request)
        same = next((v for v in old.get("releases", ()) if v["request"]["release"]["request_id"] == r.request_id), None)
        if same is not None:
            if same["request"] != encoded or old.get("head_request_id") != r.request_id:
                raise ApprovalConflict("release request ID cannot renew payload/TTL or revive old head")
        elif old.get("releases") and flags[r.parent_position_id]["disposition"] in ("unknown", "conditional"):
            raise ApprovalConflict("prior release outcome unresolved; retry its original request")
        elif r.supersedes_request_id != old.get("head_request_id", d.request_id):
            raise ApprovalConflict("release predecessor differs from current source head")
        if same is None and old.get("releases") and r.source_evidence_digest == old["releases"][-1]["request"]["release"]["source_evidence_digest"]:
            raise ApprovalConflict("new release requires new normal evidence, not a renewed ID/clock")
        if same is None and r.request_id in [d.request_id, *old.get("superseded_request_ids", ())]:
            raise ApprovalConflict("release cannot reuse a prior source identity")
        if r.status_at(as_of) != "active" or as_of >= intent.expires_at or intent.created_at > as_of:
            raise ApprovalConflict("release original source/intent expired or future")
        if r.available_at < d.available_at or intent.created_at < d.available_at:
            raise ApprovalConflict("release normal intent predates its reduction source")
        if (intent.position_id, intent.position_version, intent.symbol, intent.side.value) != (
                owner["parent_position_id"], owner["position_version"], owner["symbol"], owner["side"]):
            raise ApprovalConflict("release intent differs from current physical owner/version")
        root = resolve_campaign_identity(connection, scenario_id=intent.scenario_id, symbol=intent.symbol,
                                         side=intent.side, as_of=as_of)
        if root is None or (root.campaign_id, root.thesis_root_id) != (old["campaign_id"], old["thesis_root_id"]):
            raise ApprovalConflict("release canonical root differs from predecessor")
        used = connection.execute("SELECT 1 FROM inventory_layers_v1 l JOIN layer_fill_attributions_v1 f USING(layer_id) "
            "WHERE l.trade_campaign_id=? AND l.parent_position_id=? AND l.planned_leg_id=? AND f.signed_quantity>0 LIMIT 1",
            (root.campaign_id, r.parent_position_id, r.planned_leg_id)).fetchone()
        if used is not None:
            raise ApprovalConflict("release logical rung already consumed")
        staged[r.parent_position_id] = encoded
    return staged


def _epoch(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("exposure clock must be timezone aware")
    return value.timestamp()


def _quantity(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("exposure quantity must be finite and nonnegative")
    return float(value)


def install_exposure_schema(connection: sqlite3.Connection) -> None:
    for sql in (
        """CREATE TABLE IF NOT EXISTS exposure_book_versions_v1 (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL,
            digest TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS exposure_targets_v1 (
            decision_revision INTEGER PRIMARY KEY, binding_digest TEXT NOT NULL UNIQUE,
            as_of REAL NOT NULL, portfolio_version INTEGER NOT NULL, reservation_version INTEGER NOT NULL,
            allocation_version TEXT NOT NULL, distribution_digest TEXT NOT NULL,
            book_json TEXT NOT NULL, payload_json TEXT NOT NULL, intent_bindings_json TEXT NOT NULL,
            written_at REAL NOT NULL, visible_at REAL)""",
        """CREATE TABLE IF NOT EXISTS exposure_order_bindings_v1 (
            client_order_id TEXT PRIMARY KEY, binding_digest TEXT NOT NULL,
            parent_kind TEXT NOT NULL, parent_id TEXT NOT NULL,
            intent_id TEXT NOT NULL, quantity REAL NOT NULL, payload_digest TEXT NOT NULL)""",
        # One row per parent that predates the campaign ledger. Written once, never updated:
        # it is a disposition receipt, not a migration (see ``record_legacy_parent``).
        """CREATE TABLE IF NOT EXISTS exposure_legacy_parents_v1 (
            parent_position_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, side TEXT NOT NULL,
            position_version INTEGER, provenance TEXT NOT NULL, observed_at REAL NOT NULL)""",
    ):
        connection.execute(sql)


@contextmanager
def read_only_exposure_connection(path):
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def _decode(payload):
    document = json.loads(payload)
    groups = []
    for name, cls in (("symbols", ExposureTarget), ("campaigns", CampaignExposureTarget), ("parents", ParentExposureTarget)):
        rows = []
        for item in document[name]:
            item["as_of"] = datetime.fromisoformat(item["as_of"])
            if "side" in item:
                item["side"] = Side(item["side"])
            rows.append(cls(**item))
        groups.append(tuple(rows))
    return ExposureTargetSet(*groups)


def read_latest_targets(connection, *, decision_at) -> Optional[ExposureTargetSet]:
    cutoff = _epoch(decision_at)
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name='exposure_targets_v1'").fetchone() is None:
        return None
    row = connection.execute("SELECT payload_json FROM exposure_targets_v1 WHERE as_of<=? AND written_at<=? "
                             "AND visible_at<=? ORDER BY decision_revision DESC LIMIT 1", (cutoff, cutoff, cutoff)).fetchone()
    return None if row is None else _decode(row[0])


def read_parent_target(connection, *, decision_at, parent_position_id=None, planned_leg_id=None):
    if (parent_position_id is None) == (planned_leg_id is None):
        raise ValueError("exactly one physical parent or planned leg is required")
    target = read_latest_targets(connection, decision_at=decision_at)
    key = ("position", parent_position_id) if parent_position_id is not None else ("planned_leg", planned_leg_id)
    return None if target is None else next((p for p in target.parents if p.parent_key == key), None)


def _book(connection):
    authority = AuthorityVersionStore.read_from_connection(connection)
    positions = [dict(r) for r in connection.execute(
        "SELECT position_id,symbol,side,quantity,average_entry_price,position_version "
        "FROM shadow_account_positions WHERE quantity>0 ORDER BY position_id")]
    reservations = [dict(r) for r in connection.execute(
        "SELECT * FROM risk_reservations "
        "WHERE state NOT IN ('released','consumed') ORDER BY reservation_id")]
    orders = [dict(r) for r in connection.execute(
        "SELECT o.client_order_id,o.action,a.reservation_id,f.scenario_id,f.leg_id,f.symbol,"
        "f.position_side,p.requested_quantity,p.cumulative_filled_quantity,p.status,p.close_position,"
        "o.state AS effect_state,pp.working AS passive_working "
        "FROM effect_outbox o JOIN effect_approvals a ON a.approval_id=o.approval_id "
        "JOIN execution_order_facts f ON f.client_order_id=o.client_order_id "
        "JOIN execution_projections p ON p.client_order_id=o.client_order_id "
        "LEFT JOIN passive_order_projections pp ON pp.client_order_id=o.client_order_id "
        "WHERE o.action IN ('entry','add','reduce') AND p.status NOT IN ('filled','canceled','rejected','expired') "
        "AND o.state NOT IN ('denied','terminal') "
        "ORDER BY o.client_order_id")]
    from auto_trade.storage.effect_store import _PENDING_EXIT_SCHEMA, EffectState
    from auto_trade.execution.lifecycle import ExecutionStatus
    executable = []
    for order in orders:
        if order["action"] == "reduce":
            cell = _PENDING_EXIT_SCHEMA.get((EffectState(order["effect_state"]), ExecutionStatus(order["status"])))
            if cell is None:
                raise ApprovalConflict("exposure pending reduction state is unavailable")
            # Settled synchronous taker partials have no executable residual.
            # Accepted working makers and UNKNOWN retain their actual obligation.
            if not cell[1] and order["passive_working"] != 1:
                continue
        executable.append(order)
    return {"portfolio_version": authority.portfolio_version, "kill_epoch": authority.kill_epoch,
            "kill_entries": authority.kill_entries, "positions": positions,
            "reservations": reservations, "orders": executable}


def _assert_runtime_visible(connection, at):
    """Fence current-table reads using the effect writer's durable clock/seals.

    These are indexed existence/primary-key probes, not a replay of fill history.
    A current projection with unsealed or future effect evidence is not PIT input.
    """
    cutoff = _epoch(at)
    if connection.execute("SELECT 1 FROM effect_transitions_v1 WHERE visible_at IS NULL LIMIT 1").fetchone():
        raise ApprovalConflict("runtime effect evidence is unsealed")
    if connection.execute("SELECT 1 FROM effect_transitions_v1 WHERE available_at>? LIMIT 1", (cutoff,)).fetchone():
        raise ApprovalConflict("runtime effect evidence is from the future")
    # Row-level strictness: the physical-clock tolerance below never becomes a visibility window —
    # any evidence WRITTEN or SEALED after the decision cutoff is still refused outright.
    if connection.execute("SELECT 1 FROM effect_transitions_v1 WHERE written_at>? OR visible_at>? LIMIT 1",
                          (cutoff, cutoff)).fetchone():
        raise ApprovalConflict("runtime effect evidence is sealed in the future")
    exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='visibility_clocks_v1'").fetchone()
    clock = None if exists is None else connection.execute(
        "SELECT last_observed FROM visibility_clocks_v1 WHERE scope='effect_store'").fetchone()
    # The effect writer attests its RAW clock sample; the tick clock that produced ``at`` carries a
    # +1µs monotonic tie-breaker (``app/ticks._monotonic_now``), so the two can disagree by
    # microseconds in either direction. That is bookkeeping, not future evidence — only a skew
    # beyond the tolerance is a clock fault (same floor idiom as ``app/opportunity_gate``).
    if clock is not None and clock[0] > cutoff + RUNTIME_CLOCK_TIEBREAK_TOLERANCE_SECONDS:
        raise ApprovalConflict("runtime physical clock is newer than exposure decision")
    for table in ("campaign_scenario_aliases_v1", "campaign_root_successions_v1"):
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is None:
            continue
        if connection.execute(f"SELECT 1 FROM {table} WHERE visible_at IS NULL LIMIT 1").fetchone():
            raise ApprovalConflict("runtime campaign identity is unsealed")
        if connection.execute(f"SELECT 1 FROM {table} WHERE written_at>? OR visible_at>? LIMIT 1",
                              (cutoff, cutoff)).fetchone():
            raise ApprovalConflict("runtime campaign identity is from the future")


@dataclass(frozen=True)
class ExposureBookSnapshot:
    as_of: datetime
    portfolio_version: int
    reservation_version: int
    decision_revision: int
    book_json: str
    owners_json: str
    campaign_identities_json: str = "[]"
    desired_sources_json: str = "{}"
    previous_desired_sources_json: str = "{}"
    release_sources_json: str = "{}"
    release_states_json: str = "{}"

    def document(self, field: str):
        """Decode one of this snapshot's immutable ``*_json`` payloads ONCE (pure performance).

        Every field above is a string fixed at construction, so its decoded document is a function
        of the snapshot alone — yet the per-parent loops in ``app/opportunity_gate`` and
        :meth:`ExposureTargetsStore.publish` re-decoded the SAME payload once per parent per call
        (13 of the 37 ``json.loads`` in one two-parent management allocation came from the three
        accessors below). The decoded document is READ-ONLY for every caller: the decoders copy
        before they mutate (``_decode_demand_source`` starts with ``dict(record[...])``), so one
        shared document is the identical value each old call rebuilt. Never mutate what this
        returns — the next caller sees the same object.
        """
        memo = self.__dict__.get("_documents")
        if memo is None:  # frozen dataclass: the memo is not a field, so eq/hash/asdict are unchanged
            memo = {}
            object.__setattr__(self, "_documents", memo)
        try:
            return memo[field]
        except KeyError:
            decoded = json.loads(getattr(self, field))
            memo[field] = decoded
            return decoded

    def demand_source_for(self, parent_position_id):
        record = self.document("desired_sources_json").get(parent_position_id)
        if record is None:
            return None
        # ``_decode_demand_source`` re-serializes and re-parses the decision through the ledger
        # decoder, so the per-parent repeat cost is a full encode+decode, not a dict lookup.
        memo = self.__dict__.get("_demand_sources")
        if memo is None:
            memo = {}
            object.__setattr__(self, "_demand_sources", memo)
        try:
            return memo[parent_position_id]
        except KeyError:
            source = _decode_demand_source(record)
            memo[parent_position_id] = source
            return source

    def source_state_for(self, parent_position_id):
        record = self.document("desired_sources_json").get(parent_position_id)
        if record is None:
            return None
        return _source_state(record, self.document("release_states_json").get(parent_position_id,
            dict(disposition="retained", reason="original_source", bound_origin_ref=None)))

    def release_request_for(self, parent_position_id):
        raw = self.document("release_sources_json").get(parent_position_id)
        return None if raw is None else _decode_release_request(raw)

    def campaign_identity_for(self, scenario_id, *, symbol, side) -> Optional[CampaignIdentity]:
        for row in self.document("campaign_identities_json"):
            if (row["scenario_id"], row["symbol"], row["side"]) == (scenario_id, symbol, side.value):
                return None if row["identity"] is None else CampaignIdentity(**row["identity"])
        raise ApprovalConflict("campaign owner was not captured in allocation snapshot")


def _campaign_identities(connection, requests, *, as_of):
    result = []
    for scenario_id, symbol, side in sorted(set(requests), key=lambda r: (r[0], r[1], r[2].value)):
        identity = resolve_campaign_identity(connection, scenario_id=scenario_id, symbol=symbol, side=side, as_of=as_of)
        result.append(dict(scenario_id=scenario_id, symbol=symbol, side=side.value,
                           identity=None if identity is None else asdict(identity)))
    return result


def _owners(connection, book):
    """Actual parent quantities plus executable residuals, never reserved notional/price guesses.

    A parent with NO ``inventory_layers_v1`` row was opened before the campaign ledger existed
    (a pre-DX04 boot). Its filled inventory is still real gross/net exposure, so it stays in the
    book as an owner with ``campaign_id=None`` (the legacy marker); only
    campaign *increases* are refused for it (``_merge_desired_sources``). Dropping it — or
    refusing the whole publication because of it — would understate exposure for every other
    campaign and starve the entry lane (2026-09-13 live incident: the watch worker died on this
    conflict and tripped the kill authority).
    """
    owners = {}
    positions = {p["position_id"]: p for p in book["positions"]}
    for position_id, position in positions.items():
        rows = connection.execute("SELECT DISTINCT trade_campaign_id FROM inventory_layers_v1 WHERE parent_position_id=?", (position_id,)).fetchall()
        if len(rows) > 1:
            raise ApprovalConflict("exposure parent campaign is ambiguous")
        # Owner dicts are splatted into ``ExposureAllocationInput(**owner)`` downstream — the
        # legacy marker is ``campaign_id=None``, not an extra key.
        owners[position_id] = dict(campaign_id=rows[0][0] if rows else None, symbol=position["symbol"], side=position["side"],
            parent_position_id=position_id, planned_leg_id=None, position_version=position["position_version"],
            filled_quantity=position["quantity"], pending_increase_quantity=0.0)
    represented = set()
    for order in book["orders"]:
        if order["action"] == "reduce":
            continue  # R never subtracts inventory before the actual fill.
        rows = connection.execute("SELECT l.trade_campaign_id,l.parent_position_id FROM campaign_order_bindings_v1 b "
            "JOIN inventory_layers_v1 l ON l.layer_id=b.layer_id WHERE b.client_order_id=?", (order["client_order_id"],)).fetchall()
        legacy_owner = None if rows else _legacy_parent_of(owners, order)
        if legacy_owner is not None:
            # A working increase order of a legacy (pre-ledger) parent has no campaign binding by
            # construction, but its unfilled residual is still exposure the parent will own on fill —
            # keep it on the parent (never drop it), exactly as a bound order's residual is kept below.
            legacy_owner["pending_increase_quantity"] += _quantity(
                order["requested_quantity"] - order["cumulative_filled_quantity"])
            represented.add(order["reservation_id"])
            continue
        if len(rows) != 1:
            raise ApprovalConflict("exposure pending order has no exact campaign/parent")
        campaign, parent_id = rows[0]
        owner = owners.setdefault(parent_id, dict(campaign_id=campaign, symbol=order["symbol"], side=order["position_side"],
            parent_position_id=None, planned_leg_id=parent_id, position_version=None,
            filled_quantity=0.0, pending_increase_quantity=0.0))
        if (owner["campaign_id"], owner["symbol"], owner["side"]) != (campaign, order["symbol"], order["position_side"]):
            raise ApprovalConflict("exposure pending/parent identity mismatch")
        residual = _quantity(order["requested_quantity"] - order["cumulative_filled_quantity"])
        owner["pending_increase_quantity"] += residual
        represented.add(order["reservation_id"])
    for reservation in book["reservations"]:
        if reservation["reservation_id"] in represented:
            continue
        # Reservation release can lag a terminal execution projection. The
        # existing risk ledger still charges it; its executable quantity is zero.
        terminal = connection.execute("SELECT p.status FROM effect_approvals a JOIN execution_projections p "
            "ON p.client_order_id=a.client_order_id WHERE a.reservation_id=?", (reservation["reservation_id"],)).fetchall()
        if len(terminal) != 1 or terminal[0][0] not in _TERMINAL:
            raise ApprovalConflict("exposure reservation has no executable quantity evidence")
    return tuple(owners[key] for key in sorted(owners))


def record_legacy_parent(path, *, position_id, symbol, side, position_version, as_of) -> bool:
    """Record ONE un-attributed legacy parent; True when this call created the row.

    A disposition receipt, NOT a migration: no campaign root, budget, quantity or position identity
    is created or rewritten, and an already recorded parent is left byte-identical
    (``INSERT ... ON CONFLICT DO NOTHING``), so repeated ticks add no rows.

    Written by the manage lane at the point it SKIPS the parent's campaign plans
    (``manage_execution._execute_joint_campaign_plans``) — a legacy-only tick is dropped before any
    exposure capture, so that is the only place the fact is reliably observed. The row exists so
    "this parent is outside the campaign lane" is durable evidence the desk and the ledger can read,
    rather than a WARNING in a log that rotates.
    """
    connection = sqlite3.connect(Path(path))
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN IMMEDIATE")
        install_exposure_schema(connection)
        cursor = connection.execute(
            "INSERT INTO exposure_legacy_parents_v1 (parent_position_id,symbol,side,position_version,"
            "provenance,observed_at) VALUES (?,?,?,?,?,?) ON CONFLICT(parent_position_id) DO NOTHING",
            (position_id, symbol, side, position_version, "legacy_unattributed", _epoch(as_of)))
        created = bool(cursor.rowcount)
        connection.execute("COMMIT")
        return created
    finally:
        connection.close()


def read_legacy_parents(connection):
    """Every recorded legacy disposition, ordered by parent identity (read-only)."""
    return tuple(dict(row) for row in connection.execute(
        "SELECT * FROM exposure_legacy_parents_v1 ORDER BY parent_position_id"))


def _merge_desired_sources(connection, previous, sources, owners, *, as_of, revision):
    """CAS source lineage against the same physical ownership/quantity snapshot."""
    records = json.loads(_json(previous))
    owners = {o["parent_position_id"]: o for o in owners if o["parent_position_id"] is not None}
    seen_parents, seen_requests = set(), set()
    used_ids = {record["source"]["demand"]["request_id"] for record in previous.values()}
    used_ids.update(item for record in previous.values() for item in record.get("superseded_request_ids", []))
    used_ids.update(record.get("head_request_id", record["source"]["demand"]["request_id"]) for record in previous.values())
    for source in sources:
        if type(source) is not ExposureDemandSource:
            raise ValueError("demand_sources must contain ExposureDemandSource")
        d = source.demand
        if d.parent_position_id in seen_parents or d.request_id in seen_requests:
            raise ApprovalConflict("duplicate desired source parent/request")
        seen_parents.add(d.parent_position_id)
        seen_requests.add(d.request_id)
        owner = owners.get(d.parent_position_id)
        if owner is None or (owner["symbol"], owner["side"]) != (d.symbol, d.side.value):
            raise ApprovalConflict("desired source has no exact physical owner")
        old = records.get(d.parent_position_id)
        encoded = json.loads(_json(asdict(source)))
        if old is not None and old["source"]["demand"]["request_id"] == d.request_id:
            if old["source"] != encoded:
                raise ApprovalConflict("desired source request ID payload conflict")
            continue  # same source never refreshes its basis, expiry or origin revision
        if d.request_id in used_ids:
            raise ApprovalConflict("desired source cannot revive/reuse an old request ID")
        if (d.source_position_version, d.source_quantity, d.source_pending_increase_quantity) != (
                owner["position_version"], owner["filled_quantity"], owner["pending_increase_quantity"]):
            raise ApprovalConflict("desired source Q/I/version differs from actual book")
        if d.status_at(as_of) in ("future", "expired"):
            raise ApprovalConflict("new desired source is unavailable at capture")
        if d.supersedes_request_id != (None if old is None else old.get("head_request_id", old["source"]["demand"]["request_id"])):
            raise ApprovalConflict("desired source predecessor differs from current goal")
        if old is not None:
            prior = _decode_demand_source(old).demand
            if d.available_at < prior.available_at or d.source_evidence_digest == prior.source_evidence_digest:
                raise ApprovalConflict("desired supersession requires new evidence, not a new clock/ID")
        if owner["campaign_id"] is None:
            raise ApprovalConflict("desired source parent is a legacy uncampaigned position")
        root = connection.execute("SELECT thesis_root_id,written_at,visible_at FROM trade_campaigns_v1 WHERE trade_campaign_id=?",
                                  (owner["campaign_id"],)).fetchone()
        if root is None or root["visible_at"] is None or max(root["written_at"], root["visible_at"]) > _epoch(as_of):
            raise ApprovalConflict("desired source campaign root unavailable")
        records[d.parent_position_id] = dict(source=encoded, campaign_id=owner["campaign_id"], thesis_root_id=root["thesis_root_id"],
            origin_revision=revision, superseded_request_ids=([] if old is None else
                [*old.get("superseded_request_ids", []), old.get("head_request_id", old["source"]["demand"]["request_id"])]))
        if old is not None and (old.get("releases") or old.get("source_history")):
            records[d.parent_position_id]["source_history"] = [*old.get("source_history", []),
                {k: v for k, v in old.items() if k != "source_history"}]
            records[d.parent_position_id]["head_request_id"] = d.request_id
    # Retain expired and fulfilled sources, including closed parents, as lineage.
    # A reused parent with another root cannot inherit that retained permission.
    for parent, record in records.items():
        if parent in owners:
            root = connection.execute("SELECT thesis_root_id FROM trade_campaigns_v1 WHERE trade_campaign_id=?",
                                      (owners[parent]["campaign_id"],)).fetchone()
            if (owners[parent]["campaign_id"], None if root is None else root[0]) != (record["campaign_id"], record["thesis_root_id"]):
                raise ApprovalConflict("desired source canonical root changed")
            if owners[parent]["position_version"] < _decode_demand_source(record).demand.source_position_version:
                raise ApprovalConflict("desired source physical version regressed")
    return records


def read_exposure_owners(connection, *, decision_at):
    """Read exact Q/I and current parent versions on the caller's snapshot.

    Returns immutable owner mappings with campaign_id, symbol, side (string),
    parent_position_id/planned_leg_id, position_version, filled_quantity and
    pending_increase_quantity, all base quantities. Unknown ownership raises;
    a measured empty set of executable increase orders is the only source of I=0.
    """
    if not connection.in_transaction:
        raise RuntimeError("exposure owners require the caller's read transaction")
    _assert_runtime_visible(connection, decision_at)
    return tuple(MappingProxyType(owner) for owner in _owners(connection, _book(connection)))


def _select_releases(records, staged, selected_ids, *, targets, allocation_version,
                     distribution_digest, intent_bindings, evidence):
    """Attach only represented positive columns of the original solved result."""
    selected_ids = tuple(selected_ids)
    if len(set(selected_ids)) != len(selected_ids):
        raise ApprovalConflict("duplicate selected release")
    by_id = {raw["release"]["request_id"]: (parent, raw) for parent, raw in staged.items()}
    if any(key not in by_id for key in selected_ids):
        raise ApprovalConflict("selected release was not captured")
    result = json.loads(_json(records))
    for key in selected_ids:
        parent, raw = by_id[key]
        request = _decode_release_request(raw)
        r = request.release
        row = next((p for p in targets.parents if p.parent_key == r.increase_parent_key), None)
        if row is None or row.target_notional_usdt is None or intent_bindings.get(r.increase_intent_id) != list(r.increase_parent_key):
            raise ApprovalConflict("selected release lacks exact known parent binding")
        if not isinstance(evidence, dict):
            raise ApprovalConflict("release requires original allocation evidence")
        weight = evidence["projected_weights_r"].get(r.increase_intent_id)
        original = evidence["original_weights_r"].get(r.increase_intent_id)
        inputs = [v for values in evidence["source_inputs"].values() for v in values if v[0] == r.increase_intent_id]
        if len(inputs) != 1 or weight is None or weight <= 0 or weight != original:
            raise ApprovalConflict("release requires selected positive original allocation")
        source = inputs[0]
        if len(source) != 8 or source[1] != r.increase_intent_payload_digest or source[6] != weight:
            raise ApprovalConflict("release allocation source differs from original intent")
        geometry, intent = source[7], request.increase_intent
        if (geometry["position_id"], geometry["position_version"], geometry["planned_add_leg_id"],
                geometry["intent_created_at"], geometry["intent_expires_at"]) != (
                parent, intent.position_version, r.planned_leg_id, intent.created_at.isoformat(), intent.expires_at.isoformat()):
            raise ApprovalConflict("release full original intent/geometry differs")
        distance = _quantity(source[3])
        unit = _quantity(evidence["risk_unit_cash"])
        if distance <= 0 or unit <= 0:
            raise ApprovalConflict("release quantity conversion unavailable")
        quantity = weight * unit / distance
        if not math.isfinite(quantity) or quantity <= 0:
            raise ApprovalConflict("release executable quantity unavailable")
        record = result[parent]
        entry = next((v for v in record.get("releases", ()) if v["request"]["release"]["request_id"] == key), None)
        if entry is None:
            entry = dict(request=raw, predecessor_source_digest=_digest(record["source"]), selections=[])
            record.setdefault("releases", []).append(entry)
            record.setdefault("superseded_request_ids", []).append(record.get("head_request_id", record["source"]["demand"]["request_id"]))
        elif entry["request"] != raw:
            raise ApprovalConflict("release original payload changed")
        record["head_request_id"] = key
        entry["selections"].append(dict(decision_revision=row.decision_revision, binding_digest=row.binding_digest,
            allocation_version=allocation_version, distribution_digest=distribution_digest,
            selected_r=weight, quantity=quantity))
    return result


def _validate_desired_projection(targets, records, owners, as_of, *, flags=None, selected_ids=()):
    physical = {o["parent_position_id"]: o for o in owners if o["parent_position_id"] is not None}
    by_parent = {t.parent_position_id: t for t in targets.parents if t.parent_position_id is not None}
    for parent, record in records.items():
        if parent not in physical:
            continue
        target, owner = by_parent.get(parent), physical[parent]
        d = _decode_demand_source(record).demand
        if target is None or target.campaign_id != record["campaign_id"] or (
                target.position_version, target.symbol, target.side.value) != (owner["position_version"], owner["symbol"], owner["side"]):
            raise ApprovalConflict("desired source missing from exact target owner")
        requested = None if d.desired_quantity is None else d.desired_quantity * target.valuation_price
        expected = (min(d.desired_quantity, owner["filled_quantity"] + owner["pending_increase_quantity"]) * target.valuation_price
                    if d.status_at(as_of) == "active" else None)
        flag = (flags or {}).get(parent, {}).get("disposition", "retained")
        selected = next((r for r in record.get("releases", ()) if r["request"]["release"]["request_id"] in selected_ids), None)
        if selected is not None:
            grant = selected["selections"][-1]
            expected = ((owner["filled_quantity"] + owner["pending_increase_quantity"]) * target.valuation_price
                        + grant["quantity"] * target.valuation_price)
        elif flag in ("unknown", "conditional"):
            expected = None
        elif flag == "consumed":
            # Normal free-column arithmetic is checked by the pure conserving
            # projection. Consumed D is retained for audit, not reapplied.
            expected = target.target_notional_usdt
        expected_release = (record.get("head_request_id") if selected is not None or flag == "consumed" else None)
        if target.release_request_id != expected_release:
            raise ApprovalConflict("target release identity differs from retained source")
        if target.requested_notional_usdt != requested or (target.target_notional_usdt is not None and target.target_notional_usdt != expected):
            raise ApprovalConflict("target does not preserve original desired quantity/expiry")


class ExposureTargetsStore:
    def __init__(self, path, *, clock=lambda: datetime.now(timezone.utc)):
        self.path = Path(path)
        self.clock = clock
        with self._connection() as connection:
            install_exposure_schema(connection)

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    def capture_book(self, portfolio, *, as_of, campaign_requests=(), demand_sources=(), release_sources=()) -> ExposureBookSnapshot:
        if portfolio.as_of > as_of:
            raise ApprovalConflict("portfolio is from the future")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            _assert_runtime_visible(connection, as_of)
            book = _book(connection)
            if book["portfolio_version"] != portfolio.version:
                raise ApprovalConflict("portfolio version changed before exposure capture")
            actual = {p["position_id"]: (p["symbol"], p["side"], p["quantity"], p["position_version"], p["average_entry_price"]) for p in book["positions"]}
            supplied = {p.position_id: (p.symbol, p.side.value, p.quantity, p.position_version, p.entry_price) for p in portfolio.positions}
            if actual != supplied:
                raise ApprovalConflict("portfolio parent quantities/version changed")
            durable_reservations = {r["reservation_id"]: r["version"] for r in book["reservations"]}
            if durable_reservations != {r.reservation_id: r.version for r in portfolio.reservations
                                       if r.state.value not in ("released", "consumed")}:
                raise ApprovalConflict("portfolio reservations changed")
            by_id = {r.reservation_id: r for r in portfolio.reservations}
            for r in book["reservations"]:
                supplied = by_id[r["reservation_id"]]
                amounts = tuple(r[name] if r["residual_" + name] is None else r["residual_" + name]
                                for name in ("risk_cash", "notional", "initial_margin"))
                if ((r["state"], r["symbol"], r["side"], r["intent_id"], *amounts) !=
                        (supplied.state.value, supplied.symbol, supplied.side.value, supplied.intent_id,
                         supplied.risk_cash, supplied.notional, supplied.initial_margin)):
                    raise ApprovalConflict("portfolio reservation state/amounts changed")
            encoded = _json(book)
            digest = _digest(book)
            previous = connection.execute("SELECT revision,digest FROM exposure_book_versions_v1 WHERE singleton=1").fetchone()
            version = 1 if previous is None else previous[0] + int(previous[1] != digest)
            connection.execute("INSERT INTO exposure_book_versions_v1 VALUES (1,?,?) "
                "ON CONFLICT(singleton) DO UPDATE SET revision=excluded.revision,digest=excluded.digest", (version, digest))
            revision = connection.execute("SELECT COALESCE(MAX(decision_revision),0)+1 FROM exposure_targets_v1").fetchone()[0]
            owners = _json(_owners(connection, book))
            identities = _json(_campaign_identities(connection, campaign_requests, as_of=as_of))
            previous_sources = _current_desired_sources(connection, as_of)
            sources = _merge_desired_sources(connection, previous_sources, tuple(demand_sources), json.loads(owners),
                                            as_of=as_of, revision=revision)
            release_sources = tuple(release_sources)
            if any(r.release.parent_position_id in {s.demand.parent_position_id for s in demand_sources} for r in release_sources):
                raise ApprovalConflict("same owner cannot reduce and release in one publication")
            staged = _stage_releases(connection, sources, release_sources, json.loads(owners), as_of=as_of)
            flags = _release_flags(connection, sources, as_of)
            connection.execute("COMMIT")
        return ExposureBookSnapshot(as_of, portfolio.version, version, revision, encoded, owners, identities,
                                    _json(sources), _json(previous_sources), _json(staged), _json(flags))

    def publish(self, targets, *, basis, allocation_version, distribution_digest, intent_bindings, allocation_evidence=None,
                selected_releases=()):
        """Commit source + actual write-clock HWM, then seal at an actual later clock.

        The HWM is independent of eligible/latest target reads. A failed seal
        cannot let a successor hide an earlier physical write at a higher clock.
        Exact already-sealed retries perform no clock observation or DB writes.
        """
        if type(targets) is not ExposureTargetSet or not targets.symbols:
            raise ValueError("a nonempty conserving target vector is required")
        first = targets.symbols[0]
        if (first.as_of, first.portfolio_version, first.reservation_version, first.decision_revision) != (
                basis.as_of, basis.portfolio_version, basis.reservation_version, basis.decision_revision):
            raise ApprovalConflict("target publication coordinates differ from source snapshot")
        if not allocation_version or not distribution_digest:
            raise ValueError("allocation and distribution identities are required")
        # ``basis.document`` decodes each immutable payload ONCE for this snapshot; every helper
        # below deep-copies before it writes (``_merge_desired_sources``/``_select_releases`` start
        # with a ``_json`` round trip), so the shared documents stay read-only here.
        identities = basis.document("campaign_identities_json")
        selected_releases = tuple(selected_releases)
        staged = basis.document("release_sources_json")
        captured = basis.document("desired_sources_json")
        previous_sources = basis.document("previous_desired_sources_json")
        basis_owners = basis.document("owners_json")
        desired = _select_releases(captured, staged, selected_releases, targets=targets,
            allocation_version=allocation_version, distribution_digest=distribution_digest,
            intent_bindings=intent_bindings, evidence=allocation_evidence)
        flags = basis.document("release_states_json")
        _validate_desired_projection(targets, desired, basis_owners, basis.as_of,
                                      flags=flags, selected_ids=selected_releases)
        payload = _json({**asdict(targets), "allocation_evidence": allocation_evidence,
                         "campaign_identities": identities, "desired_sources": desired})
        bindings = _json(intent_bindings)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            old = connection.execute("SELECT * FROM exposure_targets_v1 WHERE binding_digest=?", (first.binding_digest,)).fetchone()
            latest = connection.execute("SELECT COALESCE(MAX(decision_revision),0) FROM exposure_targets_v1").fetchone()[0]
            if old is not None:
                if (old["payload_json"], old["intent_bindings_json"], old["allocation_version"], old["distribution_digest"], old["book_json"]) != (
                        payload, bindings, allocation_version, distribution_digest, basis.book_json):
                    raise ApprovalConflict("exposure binding digest conflict")
                if old["decision_revision"] != latest:
                    raise ApprovalConflict("cannot revive an obsolete target")
                if old["visible_at"] is not None:
                    connection.execute("COMMIT")
                    return targets
            else:
                _assert_runtime_visible(connection, first.as_of)
                # ONE book projection for both CAS checks: ``_owners`` is derived from the same
                # book, and reading it twice cost a second full projection of the same snapshot
                # (identical by construction inside this IMMEDIATE transaction).
                book = _book(connection)
                if latest + 1 != basis.decision_revision or _json(book) != basis.book_json:
                    raise ApprovalConflict("exposure publication CAS failed")
                if _json(_owners(connection, book)) != basis.owners_json:
                    raise ApprovalConflict("parent campaign ownership changed before exposure publication")
                if _json(_current_desired_sources(connection, first.as_of)) != basis.previous_desired_sources_json:
                    raise ApprovalConflict("desired source publication CAS failed")
                additions = [_decode_demand_source(record) for parent, record in captured.items()
                    if previous_sources.get(parent) != record]
                checked = _merge_desired_sources(connection, previous_sources, additions,
                    basis_owners, as_of=first.as_of, revision=first.decision_revision)
                if checked != captured:
                    raise ApprovalConflict("desired source payload omitted or changed retained lineage")
                if _release_flags(connection, captured, first.as_of) != flags:
                    raise ApprovalConflict("release outcome changed before publication")
                if _stage_releases(connection, captured, tuple(_decode_release_request(r) for r in staged.values()),
                                   basis_owners, as_of=first.as_of) != staged:
                    raise ApprovalConflict("release source CAS failed")
                requests = [(r["scenario_id"], r["symbol"], Side(r["side"])) for r in identities]
                if _campaign_identities(connection, requests, as_of=first.as_of) != identities:
                    raise ApprovalConflict("campaign identity changed before exposure publication")
                # Attest the raw physical observation, never a MAX(event floor,
                # clock) value. HWM and source INSERT commit in this same tx.
                written = _epoch(self.clock())
                attest_visibility_clock(connection, "exposure_targets", written)
                if clock_trails_evidence(written, _epoch(first.as_of)):
                    raise ApprovalConflict("exposure publication clock precedes its evidence")
                # The fence above recorded the RAW observation; the ROW floors at the decision it
                # records. ``first.as_of`` was itself floored to this store's clock at capture
                # (``opportunity_gate._capture_exposure_basis``) and then carries the tick's +1us
                # monotonic tie-break, so a clock sampled here trails it by microseconds on a
                # stepped/frozen clock. Flooring keeps the receipt from predating its own evidence
                # without inventing a clock observation; a trail past the tie-break still raised above.
                written = max(written, _epoch(first.as_of))
                for raw in staged.values():
                    r = _decode_release_request(raw)
                    if r.release.request_id in selected_releases and (r.release.status_at(datetime.fromtimestamp(written, timezone.utc)) != "active"
                            or written >= _epoch(r.increase_intent.expires_at)):
                        raise ApprovalConflict("selected release expired before actual source write")
                connection.execute("INSERT INTO exposure_targets_v1 VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                    (first.decision_revision, first.binding_digest, _epoch(first.as_of), first.portfolio_version,
                     first.reservation_version, allocation_version, distribution_digest, basis.book_json, payload, bindings, written))
            connection.execute("COMMIT")
        # Separate actual post-commit seal. A crash above leaves this revision unreadable.
        self._seal(first.binding_digest)
        return targets

    def _seal(self, binding_digest):
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # Another identical publisher may have sealed between the two txs.
            # Its original receipt wins without another physical clock write.
            row = connection.execute("SELECT visible_at FROM exposure_targets_v1 WHERE binding_digest=?",
                                     (binding_digest,)).fetchone()
            if row[0] is not None:
                connection.execute("COMMIT")
                return
            visible = _epoch(self.clock())
            attest_visibility_clock(connection, "exposure_targets", visible)
            # Same floor as the source write: the fence records the physical observation, the row
            # becomes visible at MAX(its own write, that observation) so a seal can never present
            # the revision as visible BEFORE it was written (identical idiom to the leg-runtime
            # receipt seal in ``infra/scenario_store._seal_leg_runtime_receipts``).
            connection.execute("UPDATE exposure_targets_v1 SET visible_at=MAX(written_at,?) "
                               "WHERE binding_digest=? AND visible_at IS NULL",
                               (visible, binding_digest))
            connection.execute("COMMIT")

    def recover_latest(self):
        """Seal a committed source after crash; callers must recapture/reallocate.

        No new source/basis/expiry is constructed. An already sealed row is a no-op.
        """
        with read_only_exposure_connection(self.path) as connection:
            row = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
            if row is None:
                return None
            targets = _decode(row["payload_json"])
            for record in json.loads(row["payload_json"]).get("desired_sources", {}).values():
                _decode_demand_source(record)
        self._seal(row["binding_digest"])
        return targets

    def legacy_parents(self):
        """Recorded ``legacy_unattributed`` dispositions (see :func:`record_legacy_parent`)."""
        with read_only_exposure_connection(self.path) as connection:
            return read_legacy_parents(connection)

    def latest(self, *, decision_at):
        with read_only_exposure_connection(self.path) as connection:
            return read_latest_targets(connection, decision_at=decision_at)

    def parent(self, *, decision_at, parent_position_id=None, planned_leg_id=None):
        with read_only_exposure_connection(self.path) as connection:
            return read_parent_target(connection, decision_at=decision_at,
                                      parent_position_id=parent_position_id, planned_leg_id=planned_leg_id)


def exposure_release_denial(connection, *, binding_digest, intent_id, decision_at, client_order_id=None):
    """Same-DB increase fence; B's journal/dispatch checks remain mandatory.

    A fresh selected binding may precede its journal/outbox. That permission is
    confined to this binding, original source and TTL; it is not a HOLD demand.
    Never call this to censor accepted physical fills.
    """
    if not connection.in_transaction:
        raise RuntimeError("release guard requires caller transaction")
    _assert_runtime_visible(connection, decision_at)
    row = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    if row is None or row["binding_digest"] != binding_digest or row["visible_at"] is None or stamp_after_cutoff(
            max(row["as_of"], row["written_at"], row["visible_at"]), _epoch(decision_at)):
        return "release target is not current/visible"
    key = json.loads(row["intent_bindings_json"]).get(intent_id)
    if key is None:
        return "release intent has no recorded target binding"
    record = json.loads(row["payload_json"]).get("desired_sources", {}).get(key[1])
    if record is None:
        return None
    flag = _release_flags(connection, {key[1]: record}, decision_at)[key[1]]
    entry = next((r for r in record.get("releases", ()) if
        r["request"]["release"]["request_id"] == record.get("head_request_id") and
        r["request"]["release"]["increase_intent_id"] == intent_id and
        any(g["binding_digest"] == binding_digest for g in r["selections"])), None)
    if entry is None:
        return None if flag["disposition"] == "consumed" else "retained reduction has no conditional release for this intent"
    request = _decode_release_request(entry["request"])
    if request.release.status_at(decision_at) != "active" or decision_at >= request.increase_intent.expires_at:
        return "release original source/intent expired"
    if flag["disposition"] == "restored" or (flag["disposition"] == "unknown" and flag["reason"] != "selected_outcome_missing"):
        return "release selection is denied or unavailable: " + flag["reason"]
    # Conflicting R is still real. Publication can request cancel-first; it
    # cannot authorize ADD until the existing cancel owner confirms completion.
    from auto_trade.storage.effect_store import position_identity
    if any(o["action"] == "reduce" and position_identity(o["scenario_id"], o["leg_id"], o["symbol"], o["position_side"]) == key[1]
           for o in _book(connection)["orders"]):
        return "release ADD waits for actual pending reduction/cancel confirmation"
    if flag["disposition"] == "consumed":
        prior = connection.execute("SELECT client_order_id FROM exposure_order_bindings_v1 WHERE binding_digest=? AND intent_id=?",
                                   (binding_digest, intent_id)).fetchall()
        if client_order_id is None or client_order_id not in {p[0] for p in prior}:
            return "release rung already consumed; no new order/top-up"
    return None


def validate_target_claim(connection, *, binding_digest, decision_revision, portfolio_version,
                          reservation_version, parent_kind, parent_id, campaign_id, symbol, side,
                          client_order_id, intent_id, quantity, payload_digest, decision_at):
    """Validate AND bind an increase inside effect_store's existing write transaction.

    Call before prepare writes its reservation and again before claim. This owns
    provenance only; actual fills/accepted residuals/cancel completion remain the
    existing execution projection. Cancel-pending never frees target capacity.
    """
    if not connection.in_transaction:
        raise RuntimeError("target claim requires the caller's write transaction")
    if any(type(v) is not int or v < 0 for v in (decision_revision, portfolio_version, reservation_version)):
        raise ValueError("target versions must be nonnegative integers")
    if any(type(v) is not str or not v.strip() for v in (binding_digest, parent_kind, parent_id,
            campaign_id, symbol, client_order_id, intent_id, payload_digest)):
        raise ValueError("target claim identities must be nonempty strings")
    amount, cutoff = _quantity(quantity), _epoch(decision_at)
    row = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    if row is None or row["visible_at"] is None or stamp_after_cutoff(
            max(row["as_of"], row["written_at"], row["visible_at"]), cutoff):
        raise ApprovalConflict("exposure target unavailable at claim")
    if (row["binding_digest"], row["decision_revision"], row["portfolio_version"], row["reservation_version"]) != (
            binding_digest, decision_revision, portfolio_version, reservation_version):
        raise ApprovalConflict("exposure target revision/version changed")
    target = next((p for p in _decode(row["payload_json"]).parents if p.parent_key == (parent_kind, parent_id)), None)
    if target is None or (target.campaign_id, target.symbol, target.side.value) != (campaign_id, symbol, Side(side).value):
        raise ApprovalConflict("exact parent/campaign/side target mismatch")
    if target.target_notional_usdt is None:
        raise ApprovalConflict("exposure target is unknown")
    _assert_runtime_visible(connection, decision_at)
    bindings = json.loads(row["intent_bindings_json"])
    if bindings.get(intent_id) != [parent_kind, parent_id]:
        raise ApprovalConflict("intent does not own recorded parent target")
    denial = exposure_release_denial(connection, binding_digest=binding_digest, intent_id=intent_id,
                                      decision_at=decision_at, client_order_id=client_order_id)
    if denial is not None:
        raise ApprovalConflict(denial)
    prior = connection.execute("SELECT * FROM exposure_order_bindings_v1 WHERE client_order_id=?", (client_order_id,)).fetchone()
    fields = (binding_digest, parent_kind, parent_id, intent_id, amount, payload_digest)
    if prior is not None and tuple(prior[k] for k in ("binding_digest", "parent_kind", "parent_id", "intent_id", "quantity", "payload_digest")) != fields:
        raise ApprovalConflict("exposure order binding conflict")
    book = _book(connection)
    original = json.loads(row["book_json"])
    claims = [dict(r) for r in connection.execute("SELECT * FROM exposure_order_bindings_v1 WHERE binding_digest=?", (binding_digest,))]
    claim_ids = {c["client_order_id"] for c in claims}
    claim_intents = {c["intent_id"] for c in claims}
    active = {o["client_order_id"]: o for o in book["orders"]}
    for claim in claims:
        order = active.get(claim["client_order_id"])
        if order is not None and order["requested_quantity"] != claim["quantity"]:
            raise ApprovalConflict("prepared order quantity differs from target binding")
    def without_prepared(source):
        return {**source, "orders": [o for o in source["orders"] if o["client_order_id"] not in claim_ids],
                "reservations": [r for r in source["reservations"] if r["intent_id"] not in claim_intents]}
    if without_prepared(book) != without_prepared(original):
        # The first parent's actual fill may precede the next parent's prepare.
        # Reuse continuation's causal proof; no blanket same-batch exemption.
        try:
            _assert_working_book(connection, row, book, claims, decision_at)
        except ApprovalConflict as exc:
            raise ApprovalConflict("exposure source book changed: " + str(exc)) from exc
    owners = _owners(connection, original)
    recorded_targets = {p.parent_key[1]: p for p in _decode(row["payload_json"]).parents}
    for owner in owners:
        if owner["campaign_id"] is None:
            # A legacy (pre-ledger) parent owns no campaign, so the published vector carries no
            # target for it by construction. Its inventory still counts in the book above; only
            # the campaign-scoped target is absent.
            continue
        expected = recorded_targets.get(owner["parent_position_id"] or owner["planned_leg_id"])
        if expected is None or (expected.campaign_id, expected.symbol, expected.side.value) != (
                owner["campaign_id"], owner["symbol"], owner["side"]):
            raise ApprovalConflict("exposure original parent campaign/source changed")
    base = next((o for o in owners if (o["parent_position_id"] or o["planned_leg_id"]) == parent_id), None)
    used = 0.0 if base is None else base["filled_quantity"] + base["pending_increase_quantity"]
    for claim in claims:
        if (claim["parent_kind"], claim["parent_id"]) != (parent_kind, parent_id) or claim["client_order_id"] == client_order_id:
            continue
        projection = connection.execute("SELECT status,cumulative_filled_quantity FROM execution_projections WHERE client_order_id=?",
                                        (claim["client_order_id"],)).fetchone()
        # A filled claim cannot disappear; a canceled residual is released only
        # after its terminal projection, preserving any actual partial fill.
        used += (claim["quantity"] if projection is None or projection[0] not in _TERMINAL
                 else _quantity(projection[1]))
    if used + amount > target.target_notional_usdt / target.valuation_price + 1e-12:
        raise ApprovalConflict("parent exposure target exhausted")
    if prior is None:
        connection.execute("INSERT INTO exposure_order_bindings_v1 VALUES (?,?,?,?,?,?,?)", (client_order_id,) + fields)
    return target


def bind_order_target(connection, order, *, decision_at, replay=False):
    """Effect prepare/claim dispatcher: fetch coordinates from the recorded intent.

    Call in the existing effect write transaction BEFORE inserting its reservation,
    then again before claim. An order cannot attach today's arbitrary parent target.
    ``replay`` permits only target-less isolated legacy assemblies, never a missing
    intent in an assembly which has already published an exposure target.
    """
    from auto_trade.execution.models import OrderAction
    from auto_trade.storage.effect_store import position_identity

    if order.action not in (OrderAction.ENTRY, OrderAction.ADD):
        return None
    if not connection.in_transaction:
        raise RuntimeError("order target binding requires the effect write transaction")
    table = connection.execute("SELECT 1 FROM sqlite_master WHERE name='exposure_targets_v1'").fetchone()
    row = None if table is None else connection.execute(
        "SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    if row is None:
        if replay is True:
            return None
        raise ApprovalConflict("no recorded exposure target for this assembly")
    cutoff = _epoch(decision_at)
    if row["visible_at"] is None or stamp_after_cutoff(
            max(row["as_of"], row["written_at"], row["visible_at"]), cutoff):
        raise ApprovalConflict("superseding exposure target is not yet eligible; no stale fallback")
    if (row["allocation_version"], row["distribution_digest"]) != (order.allocation_version, order.distribution_digest):
        raise ApprovalConflict("order allocation/distribution differs from recorded exposure binding")
    key = json.loads(row["intent_bindings_json"]).get(order.intent_id)
    if key is None or len(key) != 2:
        raise ApprovalConflict("order intent has no recorded parent allocation")
    target = next((p for p in _decode(row["payload_json"]).parents if list(p.parent_key) == key), None)
    if target is None:
        raise ApprovalConflict("recorded intent target is absent")
    physical = position_identity(order.scenario_id, order.leg_id, order.symbol, order.side.value)
    if target.parent_key[1] != physical:
        raise ApprovalConflict("order geometry/parent differs from recorded intent allocation")
    _assert_runtime_visible(connection, decision_at)
    canonical = resolve_campaign_identity(connection, scenario_id=order.scenario_id,
        symbol=order.symbol, side=order.side, as_of=decision_at)
    if canonical is not None and canonical.campaign_id != target.campaign_id:
        raise ApprovalConflict("order campaign root differs from recorded allocation")
    identity_rows = json.loads(row["payload_json"]).get("campaign_identities", [])
    recorded = next((r for r in identity_rows if
        (r["scenario_id"], r["symbol"], r["side"]) == (order.scenario_id, order.symbol, order.side.value)), None)
    if recorded is not None:
        actual = None if canonical is None else asdict(canonical)
        # A first sibling's prepare persists the succession proof/alias. The
        # resolver then returns the direct canonical coordinates for the next
        # sibling; optional *proposed* succession metadata need not be repeated.
        coordinates = ("campaign_id", "thesis_root_id", "origin_scenario_id", "source_thesis_id")
        expected = recorded["identity"]
        if (actual is None) != (expected is None) or (actual is not None and
                any(actual[k] != expected[k] for k in coordinates)):
            raise ApprovalConflict("order campaign identity changed since allocation")
    if order.action is OrderAction.ADD:
        _assert_add_parent(connection, target, symbol=order.symbol, side=order.side.value,
                           parent_client_order_id=getattr(order, "parent_client_order_id", None))
    source = (json.loads(row["payload_json"]).get("allocation_evidence") or {}).get("source_inputs", {})
    evidence = next((item for items in source.values() for item in items if item[0] == order.intent_id), None)
    if evidence is None or evidence[1] != order.intent_payload_digest:
        raise ApprovalConflict("order intent payload differs from target source evidence")
    return validate_target_claim(connection, binding_digest=row["binding_digest"], decision_revision=row["decision_revision"],
        portfolio_version=order.portfolio_version, reservation_version=row["reservation_version"],
        parent_kind=key[0], parent_id=key[1], campaign_id=target.campaign_id, symbol=order.symbol, side=order.side,
        client_order_id=order.client_order_id, intent_id=order.intent_id, quantity=order.quantity,
        payload_digest=order.payload_digest, decision_at=decision_at)


def _assert_add_parent(connection, target, *, symbol, side, parent_client_order_id=None):
    """The existing ADD producer uses scenario/parent leg, not a new child leg."""
    position = connection.execute("SELECT * FROM shadow_account_positions WHERE position_id=? AND quantity>0",
                                  (target.parent_position_id,)).fetchone()
    if position is None or (position["symbol"], position["side"], position["position_version"]) != (
            symbol, side, target.position_version):
        raise ApprovalConflict("ADD actual parent/side/version differs from target")
    # Current build_add_approved_order leaves this optional field None. When a
    # caller supplies it, it must name an actual increasing order of THIS parent.
    if parent_client_order_id is not None:
        from auto_trade.storage.effect_store import position_identity
        parent = connection.execute("SELECT f.*,o.action FROM execution_order_facts f JOIN effect_outbox o "
            "USING(client_order_id) WHERE client_order_id=?", (parent_client_order_id,)).fetchone()
        if (parent is None or parent["action"] not in ("entry", "add") or
                position_identity(parent["scenario_id"], parent["leg_id"], parent["symbol"], parent["position_side"])
                != target.parent_position_id):
            raise ApprovalConflict("ADD parent order reference differs from actual parent")


def _working_order(connection, binding, target_row):
    """Read immutable approval/facts and the mutable execution projection together."""
    from auto_trade.storage.effect_store import position_identity
    order = connection.execute(
        "SELECT f.*,o.action,o.payload_digest AS order_digest,a.payload_digest AS approval_digest,"
        "a.reservation_id,p.requested_quantity,p.cumulative_filled_quantity,p.status,p.average_fill_price "
        "FROM execution_order_facts f JOIN effect_outbox o USING(client_order_id) "
        "JOIN effect_approvals a USING(client_order_id) JOIN execution_projections p USING(client_order_id) "
        "WHERE client_order_id=?", (binding["client_order_id"],)).fetchone()
    if order is None:
        raise ApprovalConflict("exposure prepared order facts are missing")
    if (order["action"] not in ("entry", "add") or
            (order["order_digest"], order["approval_digest"], order["source_intent_id"],
             order["order_quantity"], order["requested_quantity"], order["allocation_version"], order["distribution_digest"])
            != (binding["payload_digest"], binding["payload_digest"], binding["intent_id"],
                binding["quantity"], binding["quantity"], target_row["allocation_version"], target_row["distribution_digest"])):
        raise ApprovalConflict("exposure durable order binding mismatch")
    if position_identity(order["scenario_id"], order["leg_id"], order["symbol"], order["position_side"]) != binding["parent_id"]:
        raise ApprovalConflict("exposure durable parent/side mismatch")
    parent_target = next((p for p in _decode(target_row["payload_json"]).parents
                          if p.parent_key == (binding["parent_kind"], binding["parent_id"])), None)
    campaign = connection.execute("SELECT l.trade_campaign_id,l.parent_position_id FROM campaign_order_bindings_v1 b "
        "JOIN inventory_layers_v1 l USING(layer_id) WHERE b.client_order_id=?", (binding["client_order_id"],)).fetchone()
    if parent_target is None or campaign is None or tuple(campaign) != (parent_target.campaign_id, binding["parent_id"]):
        raise ApprovalConflict("exposure own fill campaign/source ownership changed")
    payload = json.loads(target_row["payload_json"])
    evidence = (payload.get("allocation_evidence") or {}).get("source_inputs", {})
    source = next((v for values in evidence.values() for v in values if v[0] == binding["intent_id"]), None)
    if source is None or source[1] != order["source_intent_digest"]:
        raise ApprovalConflict("exposure durable intent evidence mismatch")
    if json.loads(target_row["intent_bindings_json"]).get(binding["intent_id"]) != [binding["parent_kind"], binding["parent_id"]]:
        raise ApprovalConflict("exposure durable intent parent mismatch")
    if _quantity(order["cumulative_filled_quantity"]) > _quantity(binding["quantity"]):
        raise ApprovalConflict("exposure execution exceeds bound quantity")
    if order["status"] not in _TERMINAL and order["cumulative_filled_quantity"] < order["requested_quantity"]:
        reservation = connection.execute("SELECT * FROM risk_reservations WHERE reservation_id=?",
                                         (order["reservation_id"],)).fetchone()
        if reservation is None or reservation["state"] not in ("reserved", "partially_consumed", "release_pending"):
            raise ApprovalConflict("exposure executable residual has no live reservation")
        if (reservation["intent_id"], reservation["intent_payload_digest"], reservation["symbol"], reservation["side"]) != (
                binding["intent_id"], order["source_intent_digest"], order["symbol"], order["position_side"]):
            raise ApprovalConflict("exposure residual reservation identity mismatch")
        if type(reservation["version"]) is not int or reservation["version"] < 0:
            raise ApprovalConflict("exposure residual reservation version is invalid")
    return order


def _assert_working_book(connection, row, book, claims, decision_at):
    """Allow only proved fills of this allocation's newly prepared orders.

    Shared authority and unrelated commitments remain exact. A position version
    may advance once per durable own fill, with its quantity and accounting cost
    explained by those fills. No version reset or generic 'own order' exemption.
    """
    original = json.loads(row["book_json"])
    expected = {p["position_id"]: dict(p) for p in original["positions"]}
    original_orders = {o["client_order_id"] for o in original["orders"]}
    own_ids, reservation_ids = set(), set()
    cutoff = _epoch(decision_at)
    for claim in claims:
        order = _working_order(connection, claim, row)
        client = claim["client_order_id"]
        if client in original_orders:
            raise ApprovalConflict("exposure preexisting order requires fresh allocation")
        own_ids.add(client)
        reservation_ids.add(order["reservation_id"])
        fills = connection.execute("SELECT * FROM shadow_account_fills WHERE client_order_id=? ORDER BY rowid", (client,)).fetchall()
        quantity, cost = 0.0, 0.0
        for fill in fills:
            if (fill["visible_at"] is None or fill["visible_at"] > cutoff or
                    _epoch(datetime.fromisoformat(fill["available_at"])) > cutoff):
                raise ApprovalConflict("exposure own fill is not yet visible")
            if (fill["position_id"], fill["side"], fill["action"]) != (
                    claim["parent_id"], order["position_side"], order["action"]):
                raise ApprovalConflict("exposure own fill parent mismatch")
            qty, price = _quantity(fill["quantity"]), _quantity(fill["price"])
            if qty == 0 or price == 0:
                raise ApprovalConflict("exposure own fill has invalid economics")
            quantity += qty
            cost += qty * price
        if not math.isclose(quantity, order["cumulative_filled_quantity"], rel_tol=1e-12, abs_tol=1e-12):
            raise ApprovalConflict("exposure fill/projection quantity mismatch")
        if quantity:
            if order["average_fill_price"] is None or not math.isclose(
                    cost / quantity, order["average_fill_price"], rel_tol=1e-12, abs_tol=1e-12):
                raise ApprovalConflict("exposure fill/projection price mismatch")
            position = expected.setdefault(claim["parent_id"], dict(position_id=claim["parent_id"],
                symbol=order["symbol"], side=order["position_side"], quantity=0.0,
                average_entry_price=0.0, position_version=0))
            if (position["symbol"], position["side"]) != (order["symbol"], order["position_side"]):
                raise ApprovalConflict("exposure fill/source parent mismatch")
            position["average_entry_price"] = (position["quantity"] * position["average_entry_price"] + cost) / (position["quantity"] + quantity)
            position["quantity"] += quantity
            position["position_version"] += len(fills)
    current = {p["position_id"]: p for p in book["positions"]}
    if current.keys() != expected.keys():
        raise ApprovalConflict("exposure physical parents changed")
    for key, position in expected.items():
        actual = current[key]
        if any(actual[k] != position[k] for k in ("position_id", "symbol", "side", "position_version")) or any(
                not math.isclose(actual[k], position[k], rel_tol=1e-12, abs_tol=1e-12)
                for k in ("quantity", "average_entry_price")):
            raise ApprovalConflict("exposure parent quantity/cost/version is not explained by own fills")
    def external(source):
        return {**source, "positions": [],
            "orders": [o for o in source["orders"] if o["client_order_id"] not in own_ids],
            "reservations": [r for r in source["reservations"] if r["reservation_id"] not in reservation_ids]}
    if external(book) != external(original):
        raise ApprovalConflict("exposure shared version or external source book changed")


def order_target_denial(connection, *, client_order_id, decision_at) -> str | None:
    """Read-only continuation check; never creates/rebinds an approval or order.

    A denial proposes cancel/abandon before a new simulated risk increase. It is
    NEVER a gate on recording an accepted maker's actual (including late) fill.
    Prepare binds the original full quantity; claim and continuation read here.
    Legacy means no target records; once any target exists missing bindings deny.
    """
    _epoch(decision_at)
    if type(client_order_id) is not str or not client_order_id.strip():
        raise ValueError("client_order_id must be nonempty")
    own_transaction = not connection.in_transaction
    if own_transaction:
        connection.execute("BEGIN")
    try:
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='exposure_targets_v1'").fetchone() is None:
            return None
        row = connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
        if row is None:
            return None
        action = connection.execute("SELECT action FROM effect_outbox WHERE client_order_id=?", (client_order_id,)).fetchone()
        if action is not None and action[0] in ("reduce", "protect"):
            return None
        cutoff = _epoch(decision_at)
        if row["visible_at"] is None or stamp_after_cutoff(
                max(row["as_of"], row["written_at"], row["visible_at"]), cutoff):
            return "exposure target successor is not yet eligible"
        binding = connection.execute("SELECT * FROM exposure_order_bindings_v1 WHERE client_order_id=?", (client_order_id,)).fetchone()
        if binding is None:
            return "exposure order binding missing"
        if binding["binding_digest"] != row["binding_digest"]:
            return "exposure target revision changed"
        target = next((p for p in _decode(row["payload_json"]).parents
                       if p.parent_key == (binding["parent_kind"], binding["parent_id"])), None)
        if target is None or target.target_notional_usdt is None:
            return "exposure parent target is unknown"
        _assert_runtime_visible(connection, decision_at)
        denial = exposure_release_denial(connection, binding_digest=binding["binding_digest"], intent_id=binding["intent_id"],
                                          decision_at=decision_at, client_order_id=client_order_id)
        if denial is not None:
            return denial
        book = _book(connection)
        claims = connection.execute("SELECT * FROM exposure_order_bindings_v1 WHERE binding_digest=?", (row["binding_digest"],)).fetchall()
        _assert_working_book(connection, row, book, claims, decision_at)
        owners = _owners(connection, book)
        owner = next((o for o in owners if (o["parent_position_id"] or o["planned_leg_id"]) == binding["parent_id"]), None)
        if owner is None or (owner["campaign_id"], owner["symbol"], owner["side"]) != (target.campaign_id, target.symbol, target.side.value):
            return "exposure current parent/campaign/side mismatch"
        # Own filled quantity already lives in Q. I contains only executable
        # residuals, including cancel-pending. Never add the original order again.
        used = owner["filled_quantity"] + owner["pending_increase_quantity"]
        if used > target.target_notional_usdt / target.valuation_price + 1e-12:
            return "exposure parent target exhausted"
        return None
    except (ApprovalConflict, ValueError, TypeError, KeyError, IndexError, sqlite3.DatabaseError) as exc:
        return "exposure recheck: " + str(exc)
    finally:
        if own_transaction:
            connection.rollback()
