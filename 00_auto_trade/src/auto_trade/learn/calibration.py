"""Durable point-in-time CellKey calibration and edge production."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional, Protocol

from auto_trade.execute.models import OrderAction
from auto_trade.infra.effect_store import ShadowFillRecord
from auto_trade.learn.attribution import quantity_reconciles
import auto_trade.learn.effective_n as effective_n_module
from auto_trade.learn.effective_n import EffectiveObservation, effective_sample_size
from auto_trade.scenario.edge import CellKey, EdgeEstimate
from auto_trade.strategy.models import Side


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _timestamp(value: datetime) -> str:
    _aware(value, "timestamp")
    return value.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class CalibrationConfig:
    """Stage-2 measurement dials, not performance claims.

    k=150 is the conservative lower edge of the researched 150-300 range.
    The per-cell sample floor and net-R band cuts had no research authority, so
    their conservative lower-bound defaults remain explicit constructor dials.
    """

    prior_net_r: float = 0.0
    shrinkage_k: float = 150.0
    minimum_n_eff: float = 20.0
    band_a_min: float = 0.20
    band_b_min: float = 0.10
    band_c_min: float = 0.0
    model_version: str = "cell-calibration-v2:k150:n20:a020:b010:c000"

    def __post_init__(self) -> None:
        for name in (
            "prior_net_r",
            "shrinkage_k",
            "minimum_n_eff",
            "band_a_min",
            "band_b_min",
            "band_c_min",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{name} must be numeric")
            value = float(value)
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
            object.__setattr__(self, name, value)
        if self.shrinkage_k <= 0 or self.minimum_n_eff <= 0:
            raise ValueError("shrinkage_k and minimum_n_eff must be positive")
        if not self.band_a_min > self.band_b_min > self.band_c_min:
            raise ValueError("calibration band cuts must satisfy A > B > C")
        version = self.model_version.strip()
        if not version:
            raise ValueError("model_version must be non-empty")
        object.__setattr__(self, "model_version", version)


class GraduationState(str, Enum):
    BOOTSTRAP = "bootstrap"
    ARMED_TIERED = "armed_tiered"
    DEMOTED = "demoted"


# Declared semantic version of the graduation math (shrinkage form, LCB,
# n_eff estimator, band cuts). Bump ONLY when a change alters what a stored
# monotonicity proof attests to — cosmetic edits must not brick the store
# (a whole-file byte digest did exactly that: any comment change invalidated
# every persisted graduation proof).
_CODE_DIGEST = "calibration-model-v1"


def _config_digest(config: CalibrationConfig) -> str:
    payload = {
        "band_a_min": config.band_a_min,
        "band_b_min": config.band_b_min,
        "band_c_min": config.band_c_min,
        "minimum_n_eff": config.minimum_n_eff,
        "model_version": config.model_version,
        "prior_net_r": config.prior_net_r,
        "shrinkage_k": config.shrinkage_k,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class _CalibrationStats:
    n_eff: float
    raw_net_r: float
    mean_cost_r: float
    shrunk_net_r: float
    shrunk_lcb: float


class ShadowFillReader(Protocol):
    def read_shadow_fills(
        self, *, as_of: datetime
    ) -> tuple[ShadowFillRecord, ...]: ...


class CalibrationStore(Protocol):
    def lookup(
        self,
        cell_key: CellKey,
        now: datetime,
        *,
        scenario_id: str,
        liquidity_state: str,
        expires_at: datetime,
        capacity_notional: float,
    ) -> EdgeEstimate: ...


class SqliteCalibrationStore:
    """Durable point-in-time cell observations and graduation evidence."""

    def __init__(
        self,
        path: str | Path,
        *,
        config: CalibrationConfig | None = None,
    ) -> None:
        self._path = str(path)
        self._config = config or CalibrationConfig()
        self._config_digest = _config_digest(self._config)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS calibration_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calibration_observations (
                    position_id TEXT PRIMARY KEY,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    net_r REAL NOT NULL,
                    cost_r REAL NOT NULL,
                    opened_at TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    correlation_cluster TEXT NOT NULL,
                    source_event_ids TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calibration_monotonicity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    verified INTEGER NOT NULL,
                    data_as_of TEXT NOT NULL,
                    data_digest TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    evidence_digest TEXT NOT NULL,
                    UNIQUE (
                        strategy_id, regime, side, style,
                        observed_at, evidence_digest
                    )
                );
                CREATE TABLE IF NOT EXISTS calibration_transitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    state TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    evidence_digest TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    data_digest TEXT NOT NULL,
                    config_digest TEXT NOT NULL,
                    UNIQUE (
                        strategy_id, regime, side, style,
                        state, observed_at, evidence_digest
                    )
                );
                """
            )
            self._bind_store_contract(connection)

    def _bind_store_contract(self, connection: sqlite3.Connection) -> None:
        expected = {
            "calibration_code_digest": _CODE_DIGEST,
            "calibration_config_digest": self._config_digest,
        }
        for key, value in expected.items():
            existing = connection.execute(
                "SELECT value FROM calibration_metadata WHERE key = ?", (key,)
            ).fetchone()
            if existing is None:
                if connection.execute(
                    "SELECT COUNT(*) FROM calibration_transitions"
                ).fetchone()[0]:
                    raise ValueError("legacy calibration transitions lack contract digest")
                connection.execute(
                    "INSERT INTO calibration_metadata (key, value) VALUES (?, ?)",
                    (key, value),
                )
            elif existing["value"] != value:
                label = "config" if key.endswith("config_digest") else "code"
                raise ValueError(f"calibration {label} digest mismatch")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    @staticmethod
    def _key_values(cell_key: CellKey) -> tuple[str, str, str, str]:
        if not isinstance(cell_key, CellKey):
            raise TypeError("cell_key must be a CellKey")
        return (
            cell_key.strategy_id,
            cell_key.regime,
            cell_key.side.value,
            cell_key.style,
        )

    @staticmethod
    def _fill_key(fill: ShadowFillRecord) -> CellKey | None:
        if (
            fill.strategy_id is None
            or fill.regime is None
            or fill.position_side is None
            or fill.style is None
        ):
            return None
        return CellKey(
            fill.strategy_id,
            fill.regime,
            fill.position_side,
            fill.style,
        )

    def refresh_from_shadow_fills(
        self, reader: ShadowFillReader, *, as_of: datetime
    ) -> int:
        _aware(as_of, "as_of")
        fills = tuple(
            fill
            for fill in reader.read_shadow_fills(as_of=as_of)
            if fill.observed_at <= as_of
        )
        grouped: dict[str, list[ShadowFillRecord]] = {}
        for fill in fills:
            _aware(fill.observed_at, "fill observed_at")
            grouped.setdefault(fill.position_id, []).append(fill)

        inserted = 0
        touched_keys: set[CellKey] = set()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for position_id, position_fills in grouped.items():
                    position_fills.sort(key=lambda item: (item.observed_at, item.event_id))
                    keys = {
                        key
                        for key in (self._fill_key(fill) for fill in position_fills)
                        if key is not None
                    }
                    if len(keys) != 1 or any(
                        self._fill_key(fill) is None for fill in position_fills
                    ):
                        continue
                    cell_key = next(iter(keys))
                    touched_keys.add(cell_key)
                    clusters = {
                        fill.correlation_cluster
                        for fill in position_fills
                        if fill.correlation_cluster is not None
                    }
                    if len(clusters) != 1 or any(
                        fill.correlation_cluster is None for fill in position_fills
                    ):
                        continue
                    correlation_cluster = next(iter(clusters))
                    entries = tuple(
                        fill
                        for fill in position_fills
                        if fill.action in (OrderAction.ENTRY, OrderAction.ADD)
                    )
                    entry_quantity = sum(fill.quantity for fill in entries)
                    exits = tuple(
                        fill
                        for fill in position_fills
                        if fill.action in (OrderAction.REDUCE, OrderAction.PROTECT)
                    )
                    exit_quantity = sum(fill.quantity for fill in exits)
                    if (
                        entry_quantity <= 0
                        # Shared closure tolerance (learn/attribution.py) — under-exit means the
                        # position is still open; over-exit means an inconsistent lifecycle. Either
                        # way it must never bias cell statistics.
                        or not quantity_reconciles(exit_quantity, entry_quantity)
                        or not exits
                        or not entries
                        or any(
                            fill.net_r is None
                            or fill.net_pnl is None
                            or not math.isfinite(fill.initial_risk_cash)
                            or fill.initial_risk_cash <= 0
                            for fill in exits
                        )
                    ):
                        continue
                    total_risk_cash = sum(fill.initial_risk_cash for fill in exits)
                    if any(
                        not math.isclose(
                            float(fill.net_r),
                            float(fill.net_pnl) / fill.initial_risk_cash,
                            rel_tol=1e-9,
                            abs_tol=1e-12,
                        )
                        for fill in exits
                        if fill.net_r is not None and fill.net_pnl is not None
                    ):
                        raise ValueError("shadow fill net-R identity conflict")
                    net_r = sum(
                        float(fill.net_pnl)
                        for fill in exits
                        if fill.net_pnl is not None
                    ) / total_risk_cash
                    cost_r = sum(
                        fill.fee_quote + fill.allocated_entry_fee_quote
                        for fill in exits
                    ) / total_risk_cash
                    opened_at = min(fill.observed_at for fill in entries)
                    observed_at = max(fill.observed_at for fill in exits)
                    event_ids = json.dumps(
                        [fill.event_id for fill in position_fills],
                        separators=(",", ":"),
                    )
                    values = (
                        position_id,
                        *self._key_values(cell_key),
                        net_r,
                        cost_r,
                        _timestamp(opened_at),
                        _timestamp(observed_at),
                        correlation_cluster,
                        event_ids,
                    )
                    existing = connection.execute(
                        "SELECT * FROM calibration_observations WHERE position_id = ?",
                        (position_id,),
                    ).fetchone()
                    if existing is None:
                        connection.execute(
                            """
                            INSERT INTO calibration_observations VALUES (
                                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                            )
                            """,
                            values,
                        )
                        inserted += 1
                    else:
                        actual = (
                            existing["position_id"],
                            existing["strategy_id"],
                            existing["regime"],
                            existing["side"],
                            existing["style"],
                            float(existing["net_r"]),
                            float(existing["cost_r"]),
                            existing["opened_at"],
                            existing["observed_at"],
                            existing["correlation_cluster"],
                            existing["source_event_ids"],
                        )
                        if actual != values:
                            raise ValueError("calibration observation conflict")
                for cell_key in touched_keys:
                    self._record_transition_if_eligible(
                        connection, cell_key, as_of=as_of
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return inserted

    def record_monotonicity_verification(
        self,
        cell_key: CellKey,
        *,
        verified: bool,
        data_as_of: datetime,
        observed_at: datetime,
        evidence_digest: str,
    ) -> None:
        if not isinstance(verified, bool):
            raise TypeError("verified must be boolean")
        _aware(data_as_of, "data_as_of")
        _aware(observed_at, "observed_at")
        if data_as_of > observed_at:
            raise ValueError("monotonicity data_as_of cannot follow observed_at")
        digest = evidence_digest.strip()
        if not digest:
            raise ValueError("evidence_digest must be non-empty")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT verified, data_as_of, evidence_digest
                FROM calibration_monotonicity
                WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
                  AND observed_at = ?
                """,
                (*self._key_values(cell_key), _timestamp(observed_at)),
            ).fetchone()
            observations = self._observations(connection, cell_key, data_as_of)
            data_digest = self._data_digest(observations)
            values = (
                int(verified),
                _timestamp(data_as_of),
                digest,
            )
            if existing is not None:
                actual = (
                    int(existing["verified"]),
                    existing["data_as_of"],
                    existing["evidence_digest"],
                )
                if actual != values:
                    connection.execute("ROLLBACK")
                    raise ValueError("conflicting monotonicity proof timestamp")
                connection.execute("COMMIT")
                return
            connection.execute(
                """
                INSERT OR IGNORE INTO calibration_monotonicity (
                    strategy_id, regime, side, style,
                    verified, data_as_of, data_digest, observed_at, evidence_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    *self._key_values(cell_key),
                    int(verified),
                    _timestamp(data_as_of),
                    data_digest,
                    _timestamp(observed_at),
                    digest,
                ),
            )
            self._record_transition_if_eligible(
                connection, cell_key, as_of=observed_at
            )
            connection.execute("COMMIT")

    def _latest_monotonicity(
        self, connection: sqlite3.Connection, cell_key: CellKey, now: datetime
    ) -> sqlite3.Row | None:
        return connection.execute(
            """
            SELECT verified, data_as_of, data_digest, observed_at, evidence_digest
            FROM calibration_monotonicity
            WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
              AND observed_at <= ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
            """,
            (*self._key_values(cell_key), _timestamp(now)),
        ).fetchone()

    def _latest_transition(
        self,
        connection: sqlite3.Connection,
        cell_key: CellKey,
        now: datetime,
        *,
        inclusive: bool,
    ) -> sqlite3.Row | None:
        operator = "<=" if inclusive else "<"
        return connection.execute(
            f"""
            SELECT * FROM calibration_transitions
            WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
              AND observed_at {operator} ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
            """,
            (*self._key_values(cell_key), _timestamp(now)),
        ).fetchone()

    @staticmethod
    def _effective_observations(
        observations: tuple[sqlite3.Row, ...],
    ) -> tuple[EffectiveObservation, ...]:
        return tuple(
            EffectiveObservation(
                position_id=row["position_id"],
                net_r=float(row["net_r"]),
                opened_at=datetime.fromisoformat(row["opened_at"]),
                closed_at=datetime.fromisoformat(row["observed_at"]),
                correlation_cluster=row["correlation_cluster"],
            )
            for row in observations
        )

    @classmethod
    def _effective_n(cls, observations: tuple[sqlite3.Row, ...]) -> float:
        return effective_sample_size(cls._effective_observations(observations))

    @staticmethod
    def _data_digest(observations: tuple[sqlite3.Row, ...]) -> str:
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
            for row in observations
        ]
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _statistics(
        self, observations: tuple[sqlite3.Row, ...]
    ) -> _CalibrationStats | None:
        n_eff = self._effective_n(observations)
        if n_eff <= 0:
            return None
        net_values = [float(row["net_r"]) for row in observations]
        cost_values = [float(row["cost_r"]) for row in observations]
        raw_net_r = sum(net_values) / len(net_values)
        mean_cost_r = sum(cost_values) / len(cost_values)
        if len(net_values) > 1:
            variance = sum((value - raw_net_r) ** 2 for value in net_values) / (
                len(net_values) - 1
            )
            # z=1.645 = one-sided 95% lower confidence bound (measurement
            # dial — conservative direction; SE uses n_eff <= len, inflating
            # the bound further).
            raw_lcb = raw_net_r - 1.645 * math.sqrt(variance / n_eff)
        else:
            raw_lcb = raw_net_r
        credibility = n_eff / (n_eff + self._config.shrinkage_k)
        shrunk_net_r = self._config.prior_net_r + (
            raw_net_r - self._config.prior_net_r
        ) * credibility
        shrunk_lcb = self._config.prior_net_r + (
            raw_lcb - self._config.prior_net_r
        ) * credibility
        return _CalibrationStats(
            n_eff=n_eff,
            raw_net_r=raw_net_r,
            mean_cost_r=mean_cost_r,
            shrunk_net_r=shrunk_net_r,
            shrunk_lcb=shrunk_lcb,
        )

    def _record_transition_if_eligible(
        self,
        connection: sqlite3.Connection,
        cell_key: CellKey,
        *,
        as_of: datetime,
    ) -> None:
        proof = self._latest_monotonicity(connection, cell_key, as_of)
        if proof is None:
            return
        observations = self._observations(connection, cell_key, as_of)
        stats = self._statistics(observations)
        latest = self._latest_transition(
            connection, cell_key, as_of, inclusive=True
        )
        proof_cut_is_current = (
            not observations
            or max(row["observed_at"] for row in observations) <= proof["data_as_of"]
        )
        data_digest = self._data_digest(observations)
        eligible = (
            bool(proof["verified"])
            and proof_cut_is_current
            and data_digest == proof["data_digest"]
            and stats is not None
            and stats.n_eff >= self._config.minimum_n_eff
            and stats.shrunk_net_r >= self._config.band_c_min
            and stats.shrunk_lcb > 0
        )
        target: str | None = None
        if eligible and (
            latest is None
            or latest["state"] != GraduationState.DEMOTED.value
            or proof["observed_at"] > latest["observed_at"]
        ):
            target = GraduationState.ARMED_TIERED.value
        elif (
            latest is not None
            and latest["state"] == GraduationState.ARMED_TIERED.value
            and not eligible
        ):
            target = GraduationState.DEMOTED.value
        if target is None or (latest is not None and latest["state"] == target):
            return
        connection.execute(
            """
            INSERT INTO calibration_transitions (
                strategy_id, regime, side, style,
                state, observed_at, evidence_digest,
                code_digest, data_digest, config_digest
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                *self._key_values(cell_key),
                target,
                _timestamp(as_of),
                proof["evidence_digest"],
                _CODE_DIGEST,
                data_digest,
                self._config_digest,
            ),
        )

    def _observations(
        self, connection: sqlite3.Connection, cell_key: CellKey, now: datetime
    ) -> tuple[sqlite3.Row, ...]:
        return tuple(
            connection.execute(
                """
                SELECT * FROM calibration_observations
                WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
                  AND observed_at <= ?
                ORDER BY observed_at, position_id
                """,
                (*self._key_values(cell_key), _timestamp(now)),
            ).fetchall()
        )

    def _band(self, shrunk_net_r: float) -> str | None:
        if shrunk_net_r >= self._config.band_a_min:
            return "A"
        if shrunk_net_r >= self._config.band_b_min:
            return "B"
        if shrunk_net_r >= self._config.band_c_min:
            return "C"
        return None

    def lookup(
        self,
        cell_key: CellKey,
        now: datetime,
        *,
        scenario_id: str,
        liquidity_state: str,
        expires_at: datetime,
        capacity_notional: float,
    ) -> EdgeEstimate:
        _aware(now, "now")
        _aware(expires_at, "expires_at")
        if expires_at <= now:
            raise ValueError("expires_at must be after now")
        if not math.isfinite(capacity_notional) or capacity_notional < 0:
            raise ValueError("capacity_notional must be finite and non-negative")
        with self._connect() as connection:
            observations = self._observations(connection, cell_key, now)
            transition = self._latest_transition(
                connection, cell_key, now, inclusive=False
            )
        stats = self._statistics(observations)
        current_data_digest = self._data_digest(observations)
        authoritative_arm = (
            transition is not None
            and transition["state"] == GraduationState.ARMED_TIERED.value
            and transition["code_digest"] == _CODE_DIGEST
            and transition["config_digest"] == self._config_digest
            and transition["data_digest"] == current_data_digest
        )
        if (
            stats is None
            or stats.n_eff < self._config.minimum_n_eff
            or not authoritative_arm
            or self._band(stats.shrunk_net_r) is None
            or stats.shrunk_lcb <= 0
        ):
            return resolve_edge_estimate(
                None,
                strategy_id=cell_key.strategy_id,
                scenario_id=scenario_id,
                regime=cell_key.regime,
                side=cell_key.side,
                style=cell_key.style,
                liquidity_state=liquidity_state,
                calibrated_at=now,
                expires_at=expires_at,
            )
        provenance = (
            "shadow-fill-net-r:complete-position",
            f"cell:{cell_key.strategy_id}:{cell_key.regime}:{cell_key.side.value}:{cell_key.style}",
            f"as_of:{_timestamp(now)}",
            f"transition:{transition['observed_at']}:{transition['data_digest']}",
            (
                f"dials:k={self._config.shrinkage_k}:"
                f"n={self._config.minimum_n_eff}:"
                f"cuts={self._config.band_a_min},{self._config.band_b_min},"
                f"{self._config.band_c_min}"
            ),
        )
        return EdgeEstimate(
            strategy_id=cell_key.strategy_id,
            scenario_id=scenario_id,
            regime=cell_key.regime,
            side=cell_key.side,
            style=cell_key.style,
            graduated=True,
            calibration_band=self._band(stats.shrunk_net_r),
            liquidity_state=liquidity_state,
            n_eff=stats.n_eff,
            gross_r_mean=stats.shrunk_net_r + stats.mean_cost_r,
            cost_r=stats.mean_cost_r,
            # Slice-5: realized perpetual funding is now folded into each closing fill's ``net_pnl``
            # (effect_store), so it is ALREADY inside ``shrunk_net_r`` here (net_r = net_pnl / risk) and
            # therefore inside ``gross_r_mean`` (= shrunk_net_r + mean_cost_r) — ``gross_r_mean`` is
            # "price P&L + realized funding, ex-fees", NOT pure price alpha (funding rides in gross, not
            # in ``cost_r`` which sums fees only). ``EdgeEstimate.funding_r`` is a DIFFERENT axis — a
            # forward EV drag SUBTRACTED at scenario/edge.py:111 (``expected_net = gross - cost -
            # funding``) and edge.py:168. Setting it to the realized funding would DOUBLE-count
            # (subtract funding a second time from a net-R that already reflects it); the edge cost
            # identity (edge.py:112) is fail-closed and would RAISE rather than silently double-count.
            # It stays 0.0 by design — funding reaches the calibrated edge through net_r/gross, exactly
            # as fees do. A future forward-funding model must rebuild gross_r_mean to EXCLUDE funding
            # before populating this slot.
            funding_r=0.0,
            net_r_mean=stats.shrunk_net_r,
            net_r_lcb=stats.shrunk_lcb,
            gross_r_lcb=stats.shrunk_lcb + stats.mean_cost_r,
            cost_r_tail=stats.mean_cost_r,
            capacity_notional=capacity_notional,
            calibrated_at=now,
            expires_at=expires_at,
            model_version=self._config.model_version,
            provenance=provenance,
        )


def resolve_edge_estimate(
    calibrated: Optional[EdgeEstimate],
    *,
    strategy_id: str,
    scenario_id: str,
    regime: str,
    side: Side,
    style: str,
    liquidity_state: str,
    calibrated_at: datetime,
    expires_at: datetime,
) -> EdgeEstimate:
    """Return a typed calibrated edge or a zero-sample bootstrap payload."""
    if calibrated is not None:
        expected = (
            strategy_id,
            scenario_id,
            regime,
            side,
            style,
            liquidity_state,
        )
        actual = (
            calibrated.strategy_id,
            calibrated.scenario_id,
            calibrated.regime,
            calibrated.side,
            calibrated.style,
            calibrated.liquidity_state,
        )
        if actual != expected:
            raise ValueError("calibrated edge lookup identity mismatch")
        return calibrated
    return EdgeEstimate(
        strategy_id=strategy_id,
        scenario_id=scenario_id,
        regime=regime,
        side=side,
        style=style,
        graduated=False,
        calibration_band=None,
        liquidity_state=liquidity_state,
        n_eff=0.0,
        gross_r_mean=0.0,
        cost_r=0.0,
        funding_r=0.0,
        net_r_mean=0.0,
        net_r_lcb=0.0,
        gross_r_lcb=0.0,
        cost_r_tail=0.0,
        capacity_notional=0.0,
        calibrated_at=calibrated_at,
        expires_at=expires_at,
        model_version="bootstrap-ungraduated-v1",
        provenance=("calibration:ungraduated",),
    )


__all__ = [
    "CalibrationConfig",
    "CalibrationStore",
    "GraduationState",
    "ShadowFillReader",
    "SqliteCalibrationStore",
    "resolve_edge_estimate",
]
