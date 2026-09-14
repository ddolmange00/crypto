"""The 06 verdict plane — one durable row per risk evaluation, INCLUDING the ones that denied.

Why this plane exists (P2-D0 evidence-capture contract, §4.3 "06 ``allowed/deny/no_inputs``를 반환 전에
durable 기록"): the only durable trace 06 left behind was conditional on getting far enough. An
APPROVED entry became an effect + a ``binding_telemetry`` row (``infra/effect_store.py``); an entry
DENY became a ``binding_telemetry`` row carrying the cell key and reason codes only; and the whole 08
ADD lane — deny AND "inputs absent" alike — left nothing but a ``logger.info`` line
(``app/manage_execution.py`` ``_execute_add``). That is why the 2026-07-26 ADD-starvation diagnosis
had to grep stdout for its ``no_addable_quantity`` count (396 per that campaign's report — a log
count, not a stored one), and why it still could not say WHICH budget was empty: the min-combine's
candidate map (``risk/sizing.py``) is computed, compared, and then thrown away with only the winning
reason string surviving.

So this plane records, per evaluation:

* the VERDICT — ``allowed`` / ``deny`` / ``no_inputs`` (the third is the lane's own "06 was never
  asked, because an input was missing" state, with the typed cause; without it a lane that stops
  short of 06 vanishes from the denominator exactly like the pre-P2-D0 scan cells did).
* the FULL reason list, not the first one (06 accumulates its identity/eligibility reasons). Since
  S03(2026-09-08) the ECONOMIC GEOMETRY reasons JOIN that accumulated list instead of returning
  alone — one contract (``risk.economic_geometry.solve_economic_geometry``) produces them all in one
  pass: ``target_cannot_pay_round_trip`` (순보상 <= 0 = 목표에 정확히 도달해도 왕복 비용을 못 갚음),
  ``adverse_entry_through_armed_stop``, ``armed_stop_not_on_loss_side``,
  ``economic_geometry_degenerate``. A census may therefore see them COMBINED with
  identity/eligibility reasons, which is more information, not less. The demoted dial gates
  (``entry_cost_over_fee_floor`` / ``target_reward_under_fee_floor`` / ``reward_to_risk_below_floor``)
  appear only on pre-S03 rows; the current runtime records what those dials WOULD have denied in
  ``EconomicGeometry.baseline.would_deny`` instead (§15.2 비교 기준 정책).
* the ECONOMIC GEOMETRY of the evaluated coordinate (``geometry_json``, S03): the stop width,
  requested/approved quantity, notional, risk cash, cost and the demoted dials' reproduction
  (``baseline.would_deny``). This is the census input for the §15.2 cap release — without it
  "how many trades does the new policy admit that the old one refused, and what did their geometry
  look like" has no denominator.
* the min-combine CANDIDATE MAP and its WINNER(s) (``sizing_candidates`` / ``bindings``): every cap's
  remaining notional at judgment time, so "no addable quantity" resolves to "``trade_risk`` was 0
  because the blended position already owned its whole R" versus "``symbol_notional`` was 0" as DATA.
* the join keys — decision / intent / scenario / position / leg / approval / reservation ids +
  ``intent_payload_digest`` — so a row joins to the scan disposition upstream and to the effect /
  fill / outcome downstream (§4.3 id closure).
* the approved quantity / notional / risk / leverage / margin when the verdict allowed.

**Nothing here judges.** Every field is a value the risk gate already produced on this evaluation;
this module only types and stores it. The plane is read by NOTHING on a decision path.

Point-in-time discipline — TWO clocks, and the second one is not decoration (codex S0):

* ``evaluated_at`` = the risk gate's OWN judgment clock (the ``now`` handed to
  ``evaluate_entry_intent`` / ``evaluate_management_intent``: the exchange-corrected runtime clock,
  never a fresh local wall clock — ONE TIMELINE).
* ``available_at`` = ``max(evaluated_at, the latest receive clock of the inputs the verdict consumed)``.
  Both lanes size against a public ORDER BOOK, and a book can be RECEIVED after the tick's ``now``
  (``observe/models.OrderBookSnapshot.received_at``; the shadow fill already anchors to that honest
  receive time for exactly this reason). Stamping such a verdict at ``evaluated_at`` alone would make
  knowledge that existed only at 12:00:05 look available at 12:00:00 — future data persisted into the
  past. So a PIT consumer must filter on ``available_at``, and ``evaluated_at`` is the decision label,
  not an availability claim. ``available_at > evaluated_at`` is legal and expected; the reverse is
  refused by the record.

The row is committed synchronously with the evaluation (same tick, same call chain), so no third
"when was it written" clock exists.

Placement — a DEDICATED sqlite file, for the same reason ``learn/scan_disposition.py`` takes one, and
one more that is specific to this plane:

* ``runtime.sqlite3`` is the execution-truth store, and this write lands at the exact moment the
  entry / manage tick is about to prepare + claim an effect. Sharing that file would put a fail-soft
  observation append in contention with the tick's critical write lock — the worst possible place.
* ``learning.sqlite3`` holds the decision journal / event ledger / exit reviews, which the manage
  tick also writes; the ADD lane would contend with itself.
* the ``binding_telemetry`` table stays where it is and is NOT replaced. It is a different grain and
  a different durability contract: per-CELL arming/eligibility counters, whose approve rows are
  committed inside the effect transaction (exactly-once with the effect). This plane is per-EVALUATION
  full-trace evidence with fail-soft durability. The overlap is the deny reason list, deliberately
  duplicated rather than re-pointed — a fail-soft evidence sink must not become the source of a row
  the execution-truth transaction depends on.

Idempotency: the UNIQUE key is a digest of the WHOLE row, so re-recording a byte-identical evaluation
(a crash-resume that re-runs the same tick at the same clock) is a no-op, while any divergence for the
same intent + instant inserts a second row and stays visible instead of being silently dropped. Two
rows sharing ``(intent_id, evaluated_at)`` with different verdicts is therefore a detectable anomaly,
never a hidden overwrite.

**Plane boundary (quant REFUTE S2-2): this plane is the 06 JUDGMENT, not the outcome.** 07-lane
dispositions — ``reservation_contention``, ``approval_conflict``, a claim refusal, a resume abandon —
are NOT here (they are the effect store's own durable truth). So some ``ALLOWED`` rows are approvals
that were never executed, and the shortfall is computed by joining ``approval_id`` to the effect
store, never by reading this plane alone. Counting "why did an ADD not happen?" from this plane by
itself under-counts every post-approval refusal.

Fail-soft, and honest about what that costs: the two lanes write from different threads, so a write
can in principle lose to the busy timeout. Such a loss is LOGGED by the caller (never silent) but is
not counted here — counting expected-vs-written belongs to the ``CaptureCompletenessManifest`` (a
separate P2-D0 item), not to a second bookkeeping scheme invented in this module.

Unmeasured after deployment (deliberately not pre-solved): the live row volume (bounded by intents
reaching 06 + assembled ADD attempts, so orders of magnitude below the scan denominator) and hence
whether any retention is ever needed, and the real contention rate between the two lanes.

Timestamps are REAL epoch seconds (UTC), the same convention as ``learn/scan_disposition.py`` and
``infra/flow_observations.py``. Joining to an ISO-string plane requires an explicit conversion.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import List, Mapping, Optional, Tuple

from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    install_capture_receipt_schema,
    read_capture_receipt,
    record_capture_receipt,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    CaptureExpectation,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

# Subordinate-plane discipline (same as the scan denominator / flow sinks): this plane is written on
# the tick's path but is never allowed to stall it, so the connect timeout is short and every caller
# fails soft.
#
# 0.2s, not the 1.0s the sibling planes use (codex S1 — the write sits on a lane that is about to
# prepare/claim/fill). Measured on this host: an uncontended commit is p50 2.3ms / p95 5.4ms / max
# 7.6ms, while a write blocked by a held lock consumed the WHOLE timeout before raising. So the
# timeout is the only real exposure, and lowering it caps a pathological stall at ~0.2s (a fifth of
# one manage tick) at the price of losing that one row — which is logged, and is the correct trade for
# an evidence plane whose reader is offline.
_CONNECT_TIMEOUT_SECONDS = 0.2
logger = logging.getLogger(__name__)


class RiskLane(str, Enum):
    """Which risk gate produced the verdict.

    * ``ENTRY`` — ``risk/engine.evaluate_entry_intent`` (05 -> 06 -> 07 entry lane).
    * ``ADD``   — ``risk/management.evaluate_management_intent`` (08 risk-increasing ADD lane).
    """

    ENTRY = "entry"
    ADD = "add"


class RiskVerdict(str, Enum):
    """The three-way verdict axis (audit §4.3).

    * ``ALLOWED``   — the gate approved; the row carries the approval identity + sized quantity.
    * ``DENY``      — the gate refused; the row carries the FULL reason list.
    * ``NO_INPUTS`` — the gate was never asked because an input was absent; the row carries the typed
      cause. Without this state a lane that stops short of 06 leaves no trace at all.
    """

    ALLOWED = "allowed"
    DENY = "deny"
    NO_INPUTS = "no_inputs"


def _text(value: str, name: str) -> str:
    normalized = str(value).strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _optional_text(value: Optional[str], name: str) -> Optional[str]:
    if value is None:
        return None
    return _text(value, name)


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be numeric")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite")
    return numeric


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _instant(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


@dataclass(frozen=True)
class RiskDecisionRecord:
    """One risk evaluation, durably. Every field is a value the gate already produced.

    ``reasons`` is the gate's complete reason tuple for a ``DENY`` (never the first one only) or the
    lane's typed cause for a ``NO_INPUTS``; an ``ALLOWED`` verdict carries none. ``sizing_candidates``
    is the min-combine candidate map (cap name -> remaining notional) at judgment time and
    ``bindings`` its winner(s) — present whenever the evaluation reached sizing, which is what turns
    a bare ``no_addable_quantity`` into "this cap was the empty one". ``sizing_outcome`` is
    ``"resolved"`` or the sizing-stage reason, and stays ``None`` when the evaluation denied BEFORE
    sizing (so "sizing was never reached" is distinguishable from "sizing refused").

    **Causal boundary (quant REFUTE S2-1): ``sizing_outcome`` owns the cause, not ``bindings``.** A
    binding is the CAUSE only when its value is 0 — an exhausted cap (``no_addable_quantity`` /
    ``risk_capacity_exhausted``, and the zero-cap case of the solver reasons). For
    ``liquidation_buffer_unavailable`` / ``position_leverage_exceeds_safe`` /
    ``margin_capacity_exhausted`` with a POSITIVE binding value the cause is the leverage/buffer
    SOLVER, not the cap; there ``bindings`` is context (which budget was tightest), never the reason.
    Reading a non-zero binding as the cause would misattribute a solver refusal to a budget.

    **CENSUS DISCONTINUITY (2026-09-03, safety S3-4).** An exhausted MARGIN budget used to be
    recorded as ``liquidation_buffer_unavailable`` (the solver returns 0 for a zero basis and the
    old code reported the solver's reason); since 2026-09-03 it is recorded as its real cause,
    ``margin_capacity_exhausted`` (``risk/sizing.py`` — live at the time of the split: 52 such denies
    while the buffer itself still admitted 41x). A time series that crosses that date must therefore
    SUM the two strings to stay continuous; comparing either one alone across the boundary reads as a
    regime change that never happened.
    """

    lane: RiskLane
    verdict: RiskVerdict
    symbol: str
    side: Side
    cell_key: CellKey
    intent_id: str
    decision_id: str
    scenario_id: str
    evaluated_at: datetime
    # REQUIRED, never defaulted (codex S0): a caller that forgets it would silently backdate a verdict
    # informed by a book received after ``evaluated_at``. See the module docstring's clock contract.
    available_at: datetime
    reasons: Tuple[str, ...] = ()
    intent_payload_digest: Optional[str] = None
    position_id: Optional[str] = None
    leg_id: Optional[str] = None
    planned_add_leg_id: Optional[str] = None
    approval_id: Optional[str] = None
    reservation_id: Optional[str] = None
    arming_state: Optional[str] = None
    policy_version: Optional[str] = None
    sizing_outcome: Optional[str] = None
    sizing_candidates: Mapping[str, float] = field(default_factory=dict)
    bindings: Tuple[str, ...] = ()
    quantity: Optional[float] = None
    notional: Optional[float] = None
    risk_cash: Optional[float] = None
    leverage: Optional[float] = None
    initial_margin: Optional[float] = None
    #: S03 (2026-09-08): 이 판정을 만든 공통 경제기하의 직렬화 요약
    #: (``risk.economic_geometry.EconomicGeometry.as_payload`` — 좌표·스톱 폭·요청/승인 수량·명목·
    #: 위험액·비용·binding cap·옛 정책 재현(``baseline``)). **캡 해제의 census 는 이 컬럼으로만
    #: 만들어진다**: 강등된 다이얼이 무엇을 거부했을지(``baseline.would_deny``)와 실제 판정이 한
    #: 행에 있어야 "몇 건이 새로 통과했고 그 거래들의 기하가 무엇이었나"를 셀 수 있다. 기존 행은
    #: NULL(additive migration) — 그 행들은 pre-S03 정책의 판정이므로 소급 계산하지 않는다.
    geometry_json: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.lane, RiskLane):
            raise ValueError("lane must be a RiskLane")
        if not isinstance(self.verdict, RiskVerdict):
            raise ValueError("verdict must be a RiskVerdict")
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        if not isinstance(self.cell_key, CellKey):
            raise ValueError("cell_key must be a CellKey")
        if self.cell_key.side is not self.side:
            raise ValueError("record and cell_key side mismatch")
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        for name in ("intent_id", "decision_id", "scenario_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        for name in (
            "intent_payload_digest",
            "position_id",
            "leg_id",
            "planned_add_leg_id",
            "approval_id",
            "reservation_id",
            "arming_state",
            "policy_version",
            "sizing_outcome",
            "geometry_json",
        ):
            object.__setattr__(self, name, _optional_text(getattr(self, name), name))

        reasons = tuple(_text(value, "reason") for value in self.reasons)
        object.__setattr__(self, "reasons", reasons)
        # The gate's own contract (``risk/models.RiskDecision``): an allowed decision carries no
        # reasons and an approval, a refusal carries reasons and no approval. Mirroring it here means
        # a mis-assembled row is refused at the boundary instead of poisoning the plane.
        if self.verdict is RiskVerdict.ALLOWED:
            if reasons:
                raise ValueError("an allowed verdict cannot carry reasons")
            if self.approval_id is None or self.quantity is None:
                raise ValueError("an allowed verdict must carry its approval identity and quantity")
        else:
            if not reasons:
                raise ValueError("a deny/no-input verdict requires at least one typed reason")
            if self.approval_id is not None or self.quantity is not None:
                raise ValueError("a refused verdict cannot carry an approval or a quantity")
        if self.verdict is RiskVerdict.NO_INPUTS and self.sizing_candidates:
            raise ValueError("a no-input verdict never reached sizing")

        for name in ("evaluated_at", "available_at"):
            value = getattr(self, name)
            if (
                not isinstance(value, datetime)
                or value.tzinfo is None
                or value.utcoffset() is None
            ):
                raise ValueError(f"{name} must be a timezone-aware datetime")
        if self.available_at < self.evaluated_at:
            raise ValueError("available_at must not precede evaluated_at")

        candidates = {}
        for key, value in dict(self.sizing_candidates).items():
            candidates[_text(key, "sizing candidate name")] = _finite(
                value, "sizing candidate"
            )
        object.__setattr__(self, "sizing_candidates", MappingProxyType(candidates))
        bindings = tuple(_text(value, "binding") for value in self.bindings)
        if bindings and not candidates:
            raise ValueError("bindings require the candidate map they were selected from")
        for name in bindings:
            if name not in candidates:
                raise ValueError(f"binding {name} is not one of the recorded candidates")
        object.__setattr__(self, "bindings", bindings)

        for name in ("quantity", "notional", "risk_cash", "leverage", "initial_margin"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _finite(value, name))

    @property
    def row_digest(self) -> str:
        """Content identity of the whole row — the replay key (see module docstring).

        S03 교정 2차: ``geometry_json`` 이 NULL 이면 그 키를 payload 에서 **뺀다**. pre-S03 writer
        는 그 키 자체가 없는 payload 로 digest 를 계산해 저장했으므로, ``"geometry_json": null``
        을 넣으면 같은 행의 digest 가 달라져 재기록이 중복 행을 만든다(Codex REFUTE R2 항목 5 의
        실행 결과: 행 수 1 → 2). 키를 빼면 옛 형식과 byte-identical 이라 추가 마이그레이션 없이
        멱등성이 복원되고, 기하가 **있는** 행은 종전대로 정체성에 접힌다.
        """
        payload = {
            "lane": self.lane.value,
            "verdict": self.verdict.value,
            "symbol": self.symbol,
            "side": self.side.value,
            "strategy_id": self.cell_key.strategy_id,
            "regime": self.cell_key.regime,
            "style": self.cell_key.style,
            "intent_id": self.intent_id,
            "decision_id": self.decision_id,
            "scenario_id": self.scenario_id,
            "evaluated_at": self.evaluated_at.timestamp(),
            "available_at": self.available_at.timestamp(),
            "reasons": list(self.reasons),
            "intent_payload_digest": self.intent_payload_digest,
            "position_id": self.position_id,
            "leg_id": self.leg_id,
            "planned_add_leg_id": self.planned_add_leg_id,
            "approval_id": self.approval_id,
            "reservation_id": self.reservation_id,
            "arming_state": self.arming_state,
            "policy_version": self.policy_version,
            "sizing_outcome": self.sizing_outcome,
            "sizing_candidates": dict(self.sizing_candidates),
            "bindings": list(self.bindings),
            "quantity": self.quantity,
            "notional": self.notional,
            "risk_cash": self.risk_cash,
            "leverage": self.leverage,
            "initial_margin": self.initial_margin,
        }
        if self.geometry_json is not None:
            payload["geometry_json"] = self.geometry_json
        return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


_ROW_COLUMNS = """
    seq, lane, verdict, symbol, side, strategy_id, regime, style, intent_id, decision_id,
    scenario_id, evaluated_at, available_at, reasons_json, intent_payload_digest, position_id,
    leg_id,
    planned_add_leg_id, approval_id, reservation_id, arming_state, policy_version,
    sizing_outcome, sizing_candidates_json, bindings_json, quantity, notional, risk_cash,
    leverage, initial_margin, geometry_json
"""


class SqliteRiskDecisionStore:
    """Durable (WAL) append-only 06 verdict plane: one row per evaluation, idempotent on replay."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        capture_manifest: Optional[SqliteCaptureCompletenessManifest] = None,
        capture_runtime_id: Optional[str] = None,
        read_only: bool = False,
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._read_only = bool(read_only)
        if self._read_only:
            if capture_manifest is not None:
                raise ValueError("read-only risk source cannot own capture writes")
            if not Path(self._path).is_file():
                raise FileNotFoundError(self._path)
        else:
            self._initialize()
        self._capture_coordinator = (
            None
            if capture_manifest is None
            else CaptureCoordinator(
                capture_manifest,
                runtime_id=capture_runtime_id,
                worker="risk-decision",
            )
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            Path(self._path).resolve().as_uri() + "?mode=ro" if self._read_only else self._path,
            timeout=self._connect_timeout, isolation_level=None, uri=self._read_only,
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS risk_decisions (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    lane TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    style TEXT NOT NULL,
                    intent_id TEXT NOT NULL,
                    decision_id TEXT NOT NULL,
                    scenario_id TEXT NOT NULL,
                    evaluated_at REAL NOT NULL,
                    available_at REAL NOT NULL,
                    reasons_json TEXT NOT NULL,
                    intent_payload_digest TEXT,
                    position_id TEXT,
                    leg_id TEXT,
                    planned_add_leg_id TEXT,
                    approval_id TEXT,
                    reservation_id TEXT,
                    arming_state TEXT,
                    policy_version TEXT,
                    sizing_outcome TEXT,
                    sizing_candidates_json TEXT,
                    bindings_json TEXT,
                    quantity REAL,
                    notional REAL,
                    risk_cash REAL,
                    leverage REAL,
                    initial_margin REAL,
                    -- S03: EconomicGeometry 요약 (기존 행은 NULL — additive migration 아래).
                    geometry_json TEXT,
                    -- Whole-row content identity: a byte-identical re-record is a no-op, any
                    -- divergence inserts a visible second row (never a silent overwrite).
                    row_digest TEXT NOT NULL UNIQUE
                );
                CREATE INDEX IF NOT EXISTS idx_risk_decisions_intent
                    ON risk_decisions (intent_id, evaluated_at);
                CREATE INDEX IF NOT EXISTS idx_risk_decisions_verdict
                    ON risk_decisions (lane, verdict, evaluated_at);
                """
            )
            # ADDITIVE MIGRATION (S03). An existing plane predates ``geometry_json``; adding the
            # column with a default NULL preserves every stored row AND its ``row_digest``: the
            # digest payload OMITS the key when the value is None (see ``row_digest``), so a
            # pre-S03 row's digest is byte-identical before and after migration and re-recording it
            # is still a no-op. No backfill: the geometry of a pre-S03 verdict was never produced,
            # and inventing one would fabricate census evidence.
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(risk_decisions)").fetchall()
            }
            if "geometry_json" not in columns:
                connection.execute(
                    "ALTER TABLE risk_decisions ADD COLUMN geometry_json TEXT"
                )
            install_capture_receipt_schema(connection)
        finally:
            connection.close()

    # -- write ---------------------------------------------------------------

    def begin_capture(
        self, record: RiskDecisionRecord
    ) -> Optional[CaptureExpectation]:
        """Open the expectation before a downstream effect transaction starts.

        ENTRY/ADD use this seam to make an effect->risk process death visible as a missing receipt.
        Direct callers keep the historical expectation-on-record behavior.
        """
        if not isinstance(record, RiskDecisionRecord):
            raise TypeError("record must be a RiskDecisionRecord")
        return self._open_capture_expectation(record)

    def record(
        self,
        record: RiskDecisionRecord,
        *,
        capture_expectation: Optional[CaptureExpectation] = None,
        open_capture: bool = True,
    ) -> bool:
        """Append one verdict. Returns False when this exact row was already stored (replay)."""
        if not isinstance(record, RiskDecisionRecord):
            raise TypeError("record must be a RiskDecisionRecord")
        expectation = (
            self._open_capture_expectation(record)
            if open_capture
            else capture_expectation
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            logical_conflict = (
                connection.execute(
                    """SELECT 1 FROM risk_decisions
                       WHERE lane = ? AND intent_id = ? AND evaluated_at = ?
                         AND row_digest <> ? LIMIT 1""",
                    (
                        record.lane.value,
                        record.intent_id,
                        record.evaluated_at.timestamp(),
                        record.row_digest,
                    ),
                ).fetchone()
                is not None
            )
            written = (
                connection.execute(
                    """
                    INSERT OR IGNORE INTO risk_decisions (
                        lane, verdict, symbol, side, strategy_id, regime, style, intent_id,
                        decision_id, scenario_id, evaluated_at, available_at, reasons_json,
                        intent_payload_digest, position_id, leg_id, planned_add_leg_id,
                        approval_id, reservation_id, arming_state, policy_version,
                        sizing_outcome, sizing_candidates_json, bindings_json, quantity,
                        notional, risk_cash, leverage, initial_margin, geometry_json, row_digest
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                              ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        _canonical_json(list(record.reasons)),
                        record.intent_payload_digest,
                        record.position_id,
                        record.leg_id,
                        record.planned_add_leg_id,
                        record.approval_id,
                        record.reservation_id,
                        record.arming_state,
                        record.policy_version,
                        record.sizing_outcome,
                        (
                            _canonical_json(dict(record.sizing_candidates))
                            if record.sizing_candidates
                            else None
                        ),
                        _canonical_json(list(record.bindings)) if record.bindings else None,
                        record.quantity,
                        record.notional,
                        record.risk_cash,
                        record.leverage,
                        record.initial_margin,
                        record.geometry_json,
                        record.row_digest,
                    ),
                ).rowcount
                > 0
            )
            if expectation is not None:
                record_capture_receipt(
                    connection,
                    CaptureReceipt(
                        attempt_id=expectation.attempt_id,
                        plane=CapturePlane.RISK_DECISION,
                        source_store=self.capture_source_store,
                        source_key=record.row_digest,
                        source_digest=record.row_digest,
                        expectation_digest=expectation.expected_digest,
                        written=1 if written and not logical_conflict else 0,
                        duplicate=1 if not written and not logical_conflict else 0,
                        conflict=1 if logical_conflict else 0,
                        error=0,
                        committed_at=max(datetime.now(timezone.utc), record.available_at),
                        source_available_at=record.available_at,
                    ),
                )
            connection.execute("COMMIT")
        except Exception:
            # Only roll back a transaction that actually began: when ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY) no transaction is active, and an unconditional ROLLBACK would
            # raise "cannot rollback - no transaction is active", masking the real cause.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            self._fail_capture_expectation(expectation, "source_write")
            raise
        finally:
            connection.close()
        if expectation is not None and self._capture_coordinator is not None:
            try:
                receipt = self.capture_receipt(expectation.attempt_id)
                if receipt is None:
                    raise RuntimeError("risk source committed without capture receipt")
                self._capture_coordinator.reconcile(receipt)
            except Exception:  # source receipt stays durable for restart reconciliation
                logger.warning("risk capture reconciliation failed", exc_info=True)
        return written

    @property
    def capture_source_store(self) -> str:
        return Path(self._path).name

    def capture_receipt(self, attempt_id: str) -> Optional[CaptureReceipt]:
        return read_capture_receipt(self._path, attempt_id)

    def _open_capture_expectation(
        self, record: RiskDecisionRecord
    ) -> Optional[CaptureExpectation]:
        coordinator = self._capture_coordinator
        if coordinator is None:
            return None
        try:
            return coordinator.begin(
                tick_id=(
                    f"{record.lane.value}:{record.intent_id}:"
                    f"{record.evaluated_at.isoformat()}"
                ),
                plane=CapturePlane.RISK_DECISION,
                source_store=self.capture_source_store,
                scope_key=record.row_digest,
                expected=1,
                expected_digest=record.row_digest,
                opened_at=record.available_at,
                settle_after=record.available_at + timedelta(seconds=120),
            )
        except Exception:
            logger.warning("risk capture expectation failed", exc_info=True)
            return None

    def _fail_capture_expectation(
        self, expectation: Optional[CaptureExpectation], error_stage: str
    ) -> None:
        if expectation is None or self._capture_coordinator is None:
            return
        try:
            self._capture_coordinator.fail(
                expectation.attempt_id,
                error_stage=error_stage,
                recorded_at=max(datetime.now(timezone.utc), expectation.opened_at),
            )
        except Exception:
            logger.warning("risk capture terminal accounting failed", exc_info=True)

    # -- read ----------------------------------------------------------------

    def records(
        self,
        *,
        lane: Optional[RiskLane] = None,
        verdict: Optional[RiskVerdict] = None,
        intent_id: Optional[str] = None,
    ) -> List[RiskDecisionRecord]:
        """Every stored verdict matching the filters, ascending by insertion order."""
        clauses = []
        parameters: List[object] = []
        if lane is not None:
            clauses.append("lane = ?")
            parameters.append(lane.value)
        if verdict is not None:
            clauses.append("verdict = ?")
            parameters.append(verdict.value)
        if intent_id is not None:
            clauses.append("intent_id = ?")
            parameters.append(intent_id.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        connection = self._connect()
        try:
            rows = connection.execute(
                f"SELECT {_ROW_COLUMNS} FROM risk_decisions {where} ORDER BY seq ASC",
                tuple(parameters),
            ).fetchall()
        finally:
            connection.close()
        return [_row_to_record(row) for row in rows]

    def count(self) -> int:
        """Total stored verdicts (an audit read, never a hot path)."""
        connection = self._connect()
        try:
            total = connection.execute("SELECT COUNT(*) FROM risk_decisions").fetchone()[0]
        finally:
            connection.close()
        return int(total)


def _row_to_record(row: sqlite3.Row) -> RiskDecisionRecord:
    return RiskDecisionRecord(
        lane=RiskLane(row["lane"]),
        verdict=RiskVerdict(row["verdict"]),
        symbol=row["symbol"],
        side=Side(row["side"]),
        cell_key=CellKey(
            strategy_id=row["strategy_id"],
            regime=row["regime"],
            side=Side(row["side"]),
            style=row["style"],
        ),
        intent_id=row["intent_id"],
        decision_id=row["decision_id"],
        scenario_id=row["scenario_id"],
        evaluated_at=_instant(row["evaluated_at"]),
        available_at=_instant(row["available_at"]),
        reasons=tuple(json.loads(row["reasons_json"])),
        intent_payload_digest=row["intent_payload_digest"],
        position_id=row["position_id"],
        leg_id=row["leg_id"],
        planned_add_leg_id=row["planned_add_leg_id"],
        approval_id=row["approval_id"],
        reservation_id=row["reservation_id"],
        arming_state=row["arming_state"],
        policy_version=row["policy_version"],
        sizing_outcome=row["sizing_outcome"],
        sizing_candidates=(
            {}
            if row["sizing_candidates_json"] is None
            else json.loads(row["sizing_candidates_json"])
        ),
        bindings=(
            () if row["bindings_json"] is None else tuple(json.loads(row["bindings_json"]))
        ),
        quantity=row["quantity"],
        notional=row["notional"],
        risk_cash=row["risk_cash"],
        leverage=row["leverage"],
        initial_margin=row["initial_margin"],
        geometry_json=row["geometry_json"],
    )


__all__ = [
    "RiskDecisionRecord",
    "RiskLane",
    "RiskVerdict",
    "SqliteRiskDecisionStore",
]
