"""Portfolio risk read-model reduction from durable V3 execution facts."""

from __future__ import annotations

import math
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Protocol, Sequence

from auto_trade.execute.lifecycle import ExecutionStatus
from auto_trade.execute.models import OrderAction, OrderKind
from auto_trade.infra.effect_store import current_open_protection_debt_quantity
from auto_trade.infra.kill import (
    AuthorityVersionSnapshot,
    KillFacts,
    KillPolicyTuning,
    claims_in_window,
)
from auto_trade.observe.health import DataHealthState, describe_data_health
from auto_trade.observe.models import SymbolSnapshot
from auto_trade.observe.quality import FieldQuality
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    PositionRisk,
    RiskReservation,
)
from auto_trade.strategy.models import Side


class MarkSnapshotReader(Protocol):
    def current(self, watermark: datetime) -> Mapping[str, SymbolSnapshot]: ...


class ReservationSnapshotReader(Protocol):
    def current(self, watermark: datetime) -> Sequence[RiskReservation]: ...


class AuthoritySnapshotReader(Protocol):
    def read(self) -> AuthorityVersionSnapshot: ...


class ClaimCounter(Protocol):
    def count_claims_since(self, cutoff: datetime) -> int: ...


@dataclass(frozen=True)
class PortfolioReduction:
    snapshot: PortfolioRiskSnapshot
    kill_facts: KillFacts
    peak_guard_reason: str


@dataclass(frozen=True)
class _AccountReduction:
    equity: float
    available_balance: float
    daily_pnl: float
    drawdown_fraction: float
    positions: tuple[PositionRisk, ...]
    protection_debt_quantity: float
    peak_guard_reason: str


class SqlitePortfolioSnapshotStore:
    """Build one coherent risk view without leaking assembly into ``00_app``."""

    def __init__(
        self,
        path: str | Path,
        *,
        mark_reader: MarkSnapshotReader,
        reservation_reader: ReservationSnapshotReader,
        authority_store: AuthoritySnapshotReader,
        claim_counter: ClaimCounter,
        allowed_symbols: frozenset[str],
        correlation_clusters: Mapping[str, str],
        kill_tuning: KillPolicyTuning,
    ) -> None:
        self._path = str(path)
        self._mark_reader = mark_reader
        self._reservation_reader = reservation_reader
        self._authority_store = authority_store
        self._claim_counter = claim_counter
        self._allowed_symbols = self._normalize_symbols(allowed_symbols)
        self._correlation_clusters = self._normalize_clusters(correlation_clusters)
        missing_clusters = self._allowed_symbols.difference(self._correlation_clusters)
        if missing_clusters:
            raise ValueError("every allowed symbol requires a correlation cluster")
        if not isinstance(kill_tuning, KillPolicyTuning):
            raise TypeError("kill_tuning must be KillPolicyTuning")
        self._kill_tuning = kill_tuning
        self._peak_guard_pending = True
        self._lock = threading.Lock()

    def current(self, watermark: datetime) -> PortfolioRiskSnapshot:
        return self.current_reduction(watermark).snapshot

    def current_reduction(self, watermark: datetime) -> PortfolioReduction:
        self._aware(watermark, "watermark")
        with self._lock:
            mark_snapshots = self._read_marks(watermark)
            reservations = tuple(self._reservation_reader.current(watermark))
            if any(not isinstance(item, RiskReservation) for item in reservations):
                raise TypeError("reservation reader must return RiskReservation values")
            authority = self._authority_store.read()
            if not isinstance(authority, AuthorityVersionSnapshot):
                raise TypeError("authority store must return AuthorityVersionSnapshot")
            claim_count = claims_in_window(
                self._claim_counter,
                now=watermark,
                tuning=self._kill_tuning,
            )
            account = self._reduce_account(mark_snapshots, watermark)
            snapshot = PortfolioRiskSnapshot(
                version=authority.portfolio_version,
                as_of=watermark,
                equity=account.equity,
                available_balance=account.available_balance,
                daily_pnl=account.daily_pnl,
                drawdown_fraction=account.drawdown_fraction,
                positions=account.positions,
                reservations=reservations,
                kill_entries=authority.kill_entries,
                kill_epoch=authority.kill_epoch,
                allowed_symbols=self._allowed_symbols,
                bracket_version=authority.bracket_version,
                health_version=authority.health_version,
                correlation_clusters=self._correlation_clusters,
                protection_debt_quantity=account.protection_debt_quantity,
            )
            facts = KillFacts(
                daily_pnl=snapshot.daily_pnl,
                equity=snapshot.equity,
                drawdown_fraction=snapshot.drawdown_fraction,
                claims_in_window=claim_count,
                now=watermark,
            )
            return PortfolioReduction(snapshot, facts, account.peak_guard_reason)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _reduce_account(
        self,
        mark_snapshots: Mapping[str, SymbolSnapshot],
        watermark: datetime,
    ) -> _AccountReduction:
        connection = self._connect()
        checked_peak = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            account = connection.execute(
                "SELECT * FROM shadow_account_state WHERE singleton_id = 1"
            ).fetchone()
            if account is None:
                raise RuntimeError("shadow account state is unavailable")
            # LIVE-PAPER ONLY: this checkpoint folds current operational truth.
            # It is not a replay/learning reader; reuse requires observed_at <=
            # watermark filtering across positions, order facts, and stops first.
            position_rows = connection.execute(
                "SELECT * FROM shadow_account_positions ORDER BY position_id"
            ).fetchall()
            risk_facts = connection.execute(
                """
                SELECT f.*, o.action
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN execution_projections p
                  ON p.client_order_id = f.client_order_id
                WHERE o.action IN (?, ?)
                  AND p.cumulative_filled_quantity > 0
                """,
                (OrderAction.ENTRY.value, OrderAction.ADD.value),
            ).fetchall()
            active_stops = connection.execute(
                """
                SELECT f.*, p.status
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN execution_projections p
                  ON p.client_order_id = f.client_order_id
                WHERE o.action = ?
                  AND f.order_kind = ?
                  AND f.stop_price IS NOT NULL
                  AND p.status IN (?, ?)
                """,
                (
                    OrderAction.PROTECT.value,
                    OrderKind.STOP_MARKET.value,
                    ExecutionStatus.NEW.value,
                    ExecutionStatus.PARTIALLY_FILLED.value,
                ),
            ).fetchall()
            positions, forced_unprotected = self._position_risks(
                position_rows,
                risk_facts,
                active_stops,
                mark_snapshots,
                watermark,
            )
            unrealized_pnl = sum(self._unrealized(item) for item in positions)
            cash_balance = self._finite(account["cash_balance"], "cash_balance")
            funding_pnl = self._finite(account["funding_pnl"], "funding_pnl")
            equity = cash_balance + funding_pnl + unrealized_pnl
            if not math.isfinite(equity) or equity <= 0:
                raise ValueError("marked equity must be finite and positive")

            utc_day = watermark.astimezone(timezone.utc).date().isoformat()
            last_equity = account["last_equity"]
            last_reduced_at = account["last_reduced_at"]
            if (last_equity is None) != (last_reduced_at is None):
                raise ValueError("last portfolio reduction evidence is incomplete")
            if last_reduced_at is not None:
                previous_reduction_at = datetime.fromisoformat(last_reduced_at)
                self._aware(previous_reduction_at, "last_reduced_at")
                if previous_reduction_at > watermark:
                    raise ValueError("portfolio reduction watermark cannot move backward")
            daily_start = account["daily_start_equity"]
            if account["utc_day"] is None and daily_start is None:
                daily_start = self._initial_daily_start(
                    connection,
                    account,
                    watermark,
                    current_equity=equity,
                )
            elif account["utc_day"] != utc_day or daily_start is None:
                if last_equity is None:
                    raise RuntimeError(
                        "daily equity rollover requires a prior durable reduction"
                    )
                daily_start = self._positive(last_equity, "last_equity")
            daily_start = self._positive(daily_start, "daily_start_equity")
            daily_pnl = equity - daily_start
            if not math.isfinite(daily_pnl):
                raise ValueError("daily_pnl must be finite")

            peak = self._positive(account["equity_peak"], "equity_peak")
            peak_sanity_max = self._fraction(
                account["peak_sanity_max"], "peak_sanity_max"
            )
            peak_guard_reason = str(account["peak_guard_reason"])
            if self._peak_guard_pending:
                implied_drawdown = max(0.0, (peak - equity) / peak)
                if implied_drawdown > peak_sanity_max:
                    # A boot drawdown past the sanity band is PRESERVED, not discarded.
                    # Zeroing the peak here (the old behaviour) erased a genuine large loss
                    # and permanently muted the drawdown kill (max_drawdown_fraction 0.15):
                    # after a 30% real loss + restart, drawdown_fraction went to 0 and
                    # ``drawdown:limit`` never tripped. Keeping the durable peak lets the true
                    # drawdown flow into KillFacts.drawdown_fraction so the existing
                    # drawdown:limit trip fires (fail-closed) — a >sanity drawdown is always
                    # >= max_drawdown_fraction with the default 0.25 > 0.15 ordering, so the
                    # kill (and its alert) is the consumed integrity signal. Whether the peak
                    # reflects a real loss (kill correct) or a corrupt peak (kill is the
                    # conservative response), halting entries + surfacing this reason beats
                    # silently discarding. The reason is persisted for post-hoc audit.
                    peak_guard_reason = "peak_sanity_exceeded_preserved"
                checked_peak = True
            peak = max(peak, equity)
            drawdown = max(0.0, (peak - equity) / peak)

            debt = current_open_protection_debt_quantity(
                connection,
                forced_unprotected_position_ids=forced_unprotected,
            )
            initial_margin = sum(item.initial_margin for item in positions)
            available_balance = max(0.0, min(equity, equity - initial_margin))
            connection.execute(
                """
                UPDATE shadow_account_state
                SET equity_peak = ?, peak_guard_reason = ?,
                    utc_day = ?, daily_start_equity = ?,
                    last_equity = ?, last_reduced_at = ?
                WHERE singleton_id = 1
                """,
                (
                    peak,
                    peak_guard_reason,
                    utc_day,
                    daily_start,
                    equity,
                    watermark.isoformat(),
                ),
            )
            connection.execute("COMMIT")
            if checked_peak:
                self._peak_guard_pending = False
            return _AccountReduction(
                equity=equity,
                available_balance=available_balance,
                daily_pnl=daily_pnl,
                drawdown_fraction=drawdown,
                positions=positions,
                protection_debt_quantity=debt,
                peak_guard_reason=peak_guard_reason,
            )
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _read_marks(self, watermark: datetime) -> Mapping[str, SymbolSnapshot]:
        raw = self._mark_reader.current(watermark)
        normalized: dict[str, SymbolSnapshot] = {}
        for key, snapshot in raw.items():
            symbol = str(key).strip().upper()
            if not symbol or symbol in normalized:
                raise ValueError("mark reader returned an invalid or duplicate symbol")
            if not isinstance(snapshot, SymbolSnapshot) or snapshot.symbol != symbol:
                raise ValueError("mark snapshot symbol mismatch")
            # Coherent contract (not exact-match): the mark's frame must not be from the future of the
            # decision watermark (lookahead guard). Frame FRESHNESS (a lower bound on how old the frame
            # may be) is the mark reader's ``current`` contract SSOT (CoherentSnapshotRegistry filters
            # it in), so this consumer only future-guards what the reader returned — a mark newer than
            # the decision clock is a temporal impossibility and fails closed.
            # STRICT future-guard (kept strict on purpose). The registry's ``current`` already
            # filters ``coherent_watermark <= watermark`` (snapshot_registry.py), and ``_mark``
            # re-rejects ``> watermark`` — three guards for one "no future mark" invariant. They
            # are deliberately NOT loosened: the offset-corrected clock removes the STEADY-lag
            # incident (both sides now share the exchange timeline, so in steady state
            # coherent_watermark <= watermark holds), which is the failure that actually locked
            # entries out. The only residual is a DOWNWARD offset step landing between a scan
            # publish and a kill read (a sub-second window) — and that fails closed harmlessly:
            # ``reducer:unavailable`` self-heals on the very next kill tick (~10s) via the
            # symmetric release in ticks._run_kill_sync, because the offsets re-align. A transient
            # fail-closed blip is the safe direction; adding tolerance here (and it would have to
            # be added at all three guard sites to have any effect) is not worth relaxing a
            # lookahead invariant for a self-healing edge.
            lead_seconds = (snapshot.coherent_watermark - watermark).total_seconds()
            if lead_seconds > 0:
                raise ValueError(
                    "mark snapshot coherent watermark is in the future for "
                    f"{symbol}: watermark={snapshot.coherent_watermark.isoformat()} "
                    f"decision={watermark.isoformat()} (lead={lead_seconds:+.3f}s)"
                )
            normalized[symbol] = snapshot
        return normalized

    def _position_risks(
        self,
        position_rows: Sequence[sqlite3.Row],
        risk_facts: Sequence[sqlite3.Row],
        active_stops: Sequence[sqlite3.Row],
        mark_snapshots: Mapping[str, SymbolSnapshot],
        watermark: datetime,
    ) -> tuple[tuple[PositionRisk, ...], frozenset[str]]:
        metadata: dict[str, list[sqlite3.Row]] = {}
        for fact in risk_facts:
            metadata.setdefault(self._position_id(fact), []).append(fact)
        stops: dict[str, list[float]] = {}
        stop_sides: dict[str, Side] = {}
        for fact in active_stops:
            position_id = self._position_id(fact)
            stop = self._positive(fact["stop_price"], "active stop")
            side = Side(fact["position_side"])
            stops.setdefault(position_id, []).append(stop)
            stop_sides[position_id] = side

        result = []
        forced_unprotected: set[str] = set()
        for row in position_rows:
            position_id = str(row["position_id"])
            symbol = str(row["symbol"]).upper()
            side = Side(row["side"])
            facts = metadata.get(position_id)
            if not facts:
                raise RuntimeError("open shadow position is missing risk-increasing facts")
            leverages = {int(fact["leverage"]) for fact in facts}
            durable_clusters = {
                str(fact["correlation_cluster"])
                for fact in facts
                if fact["correlation_cluster"] is not None
            }
            configured_cluster = self._correlation_clusters.get(symbol)
            if (
                len(leverages) != 1
                or configured_cluster is None
                or durable_clusters != {configured_cluster}
            ):
                raise ValueError("open position leverage or correlation cluster is ambiguous")
            mark = self._mark(symbol, mark_snapshots, watermark)
            stop_candidates = stops.get(position_id, ())
            stop_price = None
            if stop_candidates:
                if stop_sides[position_id] is not side:
                    raise ValueError("active stop side mismatch")
                stop_price = (
                    max(stop_candidates) if side is Side.LONG else min(stop_candidates)
                )
                if (side is Side.LONG and stop_price >= mark) or (
                    side is Side.SHORT and stop_price <= mark
                ):
                    stop_price = None
                    forced_unprotected.add(position_id)
            result.append(
                PositionRisk(
                    position_id=position_id,
                    symbol=symbol,
                    side=side,
                    quantity=self._positive(row["quantity"], "position quantity"),
                    entry_price=self._positive(
                        row["average_entry_price"], "average entry price"
                    ),
                    mark_price=mark,
                    stop_price=stop_price,
                    leverage=leverages.pop(),
                    correlation_cluster=configured_cluster,
                )
            )
        return tuple(result), frozenset(forced_unprotected)

    @staticmethod
    def _position_id(row: sqlite3.Row) -> str:
        return (
            f"{row['scenario_id']}:{row['leg_id']}:{row['symbol']}:"
            f"{row['position_side']}"
        )

    @staticmethod
    def _unrealized(position: PositionRisk) -> float:
        move = position.mark_price - position.entry_price
        return position.quantity * (move if position.side is Side.LONG else -move)

    @staticmethod
    def _initial_daily_start(
        connection: sqlite3.Connection,
        account: sqlite3.Row,
        watermark: datetime,
        *,
        current_equity: float,
    ) -> float:
        """Establish the best available baseline on the first durable checkpoint."""

        row = connection.execute(
            "SELECT MIN(observed_at) AS first_fill_at FROM shadow_account_fills"
        ).fetchone()
        first_fill_at = row["first_fill_at"]
        if first_fill_at is not None:
            first_fill = datetime.fromisoformat(first_fill_at)
            SqlitePortfolioSnapshotStore._aware(first_fill, "first fill time")
            day_start = watermark.astimezone(timezone.utc).replace(
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
            if first_fill < day_start:
                return SqlitePortfolioSnapshotStore._positive(
                    current_equity, "current_equity"
                )
        return SqlitePortfolioSnapshotStore._positive(
            account["seed_equity"], "seed_equity"
        )

    @staticmethod
    def _mark(
        symbol: str,
        snapshots: Mapping[str, SymbolSnapshot],
        watermark: datetime,
    ) -> float:
        snapshot = snapshots.get(symbol)
        # Coherent contract: the mark must exist and not be from the future of the decision watermark
        # (frame freshness is the mark reader's ``current`` SSOT — see ``_read_marks``). A missing or
        # future frame fails closed (the open position cannot be marked this tick).
        if snapshot is None or snapshot.coherent_watermark > watermark:
            raise ValueError(f"mark snapshot unavailable for {symbol}")
        if snapshot.data_health.state is not DataHealthState.HEALTHY:
            # Name WHY (future_skew / stale age / absent). This raise is what trips
            # ``reducer:unavailable`` and blocks every entry, so it must carry its own
            # diagnosis rather than sending the reader to another log to find it.
            raise ValueError(
                f"mark data health is not healthy for {symbol}: "
                + describe_data_health(
                    snapshot.data_health,
                    snapshot.fields,
                    now=snapshot.coherent_watermark,
                )
            )
        observed = snapshot.fields.get("mark")
        if observed is None or observed.meta.quality is not FieldQuality.VALID:
            raise ValueError(f"mark is not valid for {symbol}")
        value = observed.value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError(f"mark must be finite and positive for {symbol}")
        return float(value)

    @staticmethod
    def _normalize_symbols(values: frozenset[str]) -> frozenset[str]:
        normalized = frozenset(str(value).strip().upper() for value in values)
        if not normalized or any(not symbol for symbol in normalized):
            raise ValueError("allowed_symbols must be non-empty")
        return normalized

    @staticmethod
    def _normalize_clusters(values: Mapping[str, str]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for raw_symbol, raw_cluster in values.items():
            symbol = str(raw_symbol).strip().upper()
            cluster = str(raw_cluster).strip()
            if not symbol or not cluster or symbol in normalized:
                raise ValueError("correlation cluster mapping is invalid")
            normalized[symbol] = cluster
        return normalized

    @staticmethod
    def _aware(value: datetime, name: str) -> None:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{name} must be timezone-aware")

    @staticmethod
    def _finite(value: object, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name} must be numeric")
        normalized = float(value)
        if not math.isfinite(normalized):
            raise ValueError(f"{name} must be finite")
        return normalized

    @staticmethod
    def _positive(value: object, name: str) -> float:
        normalized = SqlitePortfolioSnapshotStore._finite(value, name)
        if normalized <= 0:
            raise ValueError(f"{name} must be positive")
        return normalized

    @staticmethod
    def _fraction(value: object, name: str) -> float:
        normalized = SqlitePortfolioSnapshotStore._finite(value, name)
        if not 0 < normalized < 1:
            raise ValueError(f"{name} must be in (0, 1)")
        return normalized


__all__ = ["PortfolioReduction", "SqlitePortfolioSnapshotStore"]
