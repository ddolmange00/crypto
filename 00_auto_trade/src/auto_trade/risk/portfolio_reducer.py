"""Portfolio risk read-model reduction from durable V3 execution facts."""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping, Protocol, Sequence

from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.execution.models import OrderAction, OrderKind
from auto_trade.storage.effect_store import current_open_protection_debt_quantity
from auto_trade.storage.kill import (
    _KST,  # 리스크 일 경계 SSOT (KST 00:00, 대표님 2026-07-23)
    AuthorityVersionSnapshot,
    KillFacts,
    KillPolicyTuning,
    claims_in_window,
)
from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.market_data.health import (
    FUTURE_SKEW_TOLERANCE_SECONDS,
    DataHealthState,
    describe_data_health,
)
from auto_trade.market_data.models import SymbolSnapshot
from auto_trade.market_data.quality import FieldQuality, Observed
from auto_trade.market_data.sources.exchange_clock import (
    _MAX_LOCAL_BEHIND_OFFSET_SECONDS as _EXCHANGE_MAX_LOCAL_BEHIND_OFFSET_SECONDS,
)
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    PositionRisk,
    RiskReservation,
)
from auto_trade.strategies.models import Side


logger = logging.getLogger(__name__)


# Upper bound (seconds) on how far an INVALID ``future_source_timestamp`` mark's event_time may
# lead the capture clock and still be treated as a CLIENT-CLOCK ARTIFACT usable for real-time
# position marking. DERIVED from the exchange clock's max plausible host-behind offset
# (observe/sources/exchange_clock.py ``_MAX_LOCAL_BEHIND_OFFSET_SECONDS`` = 5.0s — the largest
# local lag that module will ever treat as drift rather than a broken/hostile clock). A future
# lead beyond this is NOT clock drift, so it stays fail-closed (a genuinely corrupt far-future
# stamp can never be marked against). This is NOT a widening of the 1.0s future-skew grading
# tolerance (that lookahead contract is untouched at the producer); it is a SEPARATE bound on the
# reducer's decision to *recover a value the observation layer already graded INVALID*.
#
# DERIVED (not a duplicated literal) from the exchange clock's own bound so the two can never
# drift apart: if that module ever retunes the max plausible host-behind offset, this artifact
# bound follows automatically, and if it renames/removes the symbol this import fails loudly at
# load time rather than silently keeping a stale 5.0s. (A separate lock test also pins the
# equality so a future edit that re-hardcodes a literal here is rejected —
# tests/auto_trade/risk/test_portfolio_reducer.py.)
_MAX_CLOCK_ARTIFACT_SKEW_SECONDS = _EXCHANGE_MAX_LOCAL_BEHIND_OFFSET_SECONDS


# Default open-position MARKING stale tolerance (seconds) for the kill-path portfolio read
# (network순단 복원력 Fix②, 2026-07-21). The registry's ``current`` filter serves the reducer only
# marks fresher than the 90s mark-freshness policy (the ENTRY lookahead contract — UNCHANGED); this
# wider bound is a SEPARATE, kill-path-only tolerance on how stale a LAST-GOOD mark the reducer may
# reuse to keep an OPEN position's equity/drawdown live through a transient feed gap. Rationale: the
# protective STOP is a resting order (exit lane's candle-triggered close), so the mechanical safety
# floor does NOT depend on this mark — the mark only feeds portfolio equity/drawdown/heat, which
# tolerates tens-to-hundreds of seconds of staleness. V2 parity: V2's stale-price BLOCK was 900s and
# never killed.
#   SSOT: this module constant is the value the kill tick passes (``app.ticks`` hardcodes it — there is
#   NO env/typed dial; change it here). Interaction to know (2026-07-21 2-lens review): this HOLD bound
#   and ``app.ticks._MARK_UNAVAILABLE_ESCALATION_SECONDS`` are ADDITIVE — a mark may be up to this many
#   seconds stale before the kill read raises ``MarkUnavailable``, THEN the escalation timer runs, so an
#   open position can be equity/drawdown-blind for up to the SUM (~1800s) before the durable
#   ``reducer:unavailable`` kill trips. Bounded by the resting SL (mechanical floor) + entries failing
#   closed independently throughout.
DEFAULT_MARK_HOLD_MAX_AGE_SECONDS = 900.0


class MarkUnavailable(ValueError):
    """An OPEN position cannot be marked this tick because the feed mark is absent/stale/unhealthy.

    This is the RECOVERABLE observation-gap failure class (a transient data-feed순단), categorically
    distinct from an INTEGRITY loss (shadow account/store/owner/authority read failure) which stays a
    plain ``RuntimeError``/``ValueError``. The kill tick catches THIS class to HOLD (block new entries
    fail-closed, do NOT trip a durable kill, suppress the alert) and only escalates to a durable kill
    once the gap is SUSTAINED past the long-outage threshold — see ``app/ticks._run_kill_sync``.

    Subclasses ``ValueError`` so every existing ``except Exception`` / ``pytest.raises(ValueError,
    match="mark snapshot unavailable")`` site keeps its exact prior behaviour and message; the kill
    tick's NEW ``except MarkUnavailable`` (ordered before ``except Exception``) is the only site that
    distinguishes the two classes.
    """


def _is_clock_skew_mark(observed: object, captured_at: datetime) -> bool:
    """True iff a non-HEALTHY mark is unusable ONLY because of a bounded client-clock skew.

    Distinguishes the two failure modes that both surface as ``data_health != HEALTHY`` (kill-flap
    root fix, 2026-07-21): a CLOCK ARTIFACT — a present, finite, positive mark whose SOLE defect is
    ``future_source_timestamp`` and whose event_time leads the capture clock by more than the 1.0s
    grading tolerance but no more than the max plausible host-clock offset — versus a REAL
    unavailability (absent / non-finite / genuinely stale / any other error), which stays fail-closed.

    The value was already validated (finite, positive, in-domain) at the producer; the exchange never
    sends a future price, so a future-skewed public mark is a drifting local clock, not a bad price.
    Every OTHER cause returns False so the caller fails closed exactly as before.

    OPERATOR NOTE — the usable recovery margin is only what remains after the post-mark fetch delay:
    the skew we test is measured at receipt, but by the time the reducer marks the position some wall
    time has elapsed, so the effective margin is ``skew_captured = skew_received - elapsed_post_mark_fetch``.
    Under high post-fetch latency the recovered lead can exceed the bound and the fix stops applying;
    at that point the mark is no longer treated as a clock artifact and the reducer degrades to
    fail-closed (``reducer:unavailable`` trip) rather than marking against a stale-beyond-bound price.
    """
    if not isinstance(observed, Observed):
        return False
    meta = observed.meta
    if meta.quality is not FieldQuality.INVALID:
        return False
    # SOLE defect must be the future skew — any other error means a different, real fault.
    if tuple(meta.errors) != ("future_source_timestamp",):
        return False
    if meta.event_time is None:
        return False
    value = observed.value
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        return False
    skew_seconds = (meta.event_time - captured_at).total_seconds()
    return FUTURE_SKEW_TOLERANCE_SECONDS < skew_seconds <= _MAX_CLOCK_ARTIFACT_SKEW_SECONDS


class MarkSnapshotReader(Protocol):
    def current(
        self, watermark: datetime, *, max_age_seconds: float | None = None
    ) -> Mapping[str, SymbolSnapshot]: ...


class ReservationSnapshotReader(Protocol):
    def current(self, watermark: datetime) -> Sequence[RiskReservation]: ...


class AuthoritySnapshotReader(Protocol):
    def read(self) -> AuthorityVersionSnapshot: ...


class ClaimCounter(Protocol):
    """The two INDEPENDENT freq-kill claim counts (KILL-1) — see ``infra/kill.py``."""

    def count_entry_claims_since(self, cutoff: datetime) -> int: ...

    def count_add_claims_since(self, cutoff: datetime) -> int: ...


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
        self._pool = SqliteConnectionPool(self._path, timeout=10, name="portfolio_reducer")

    def current(self, watermark: datetime) -> PortfolioRiskSnapshot:
        # ENTRY-PATH read: DEFAULT mark tolerance (the 90s entry freshness / lookahead contract). The
        # wider ``mark_hold_max_age_seconds`` is passed ONLY by the kill tick's ``current_reduction``
        # call (open-position marking through a feed gap) — a new entry must still see a mark fresh
        # to the entry policy, so this deliberately does NOT widen it.
        return self.current_reduction(watermark).snapshot

    def current_reduction(
        self, watermark: datetime, *, mark_hold_max_age_seconds: float | None = None
    ) -> PortfolioReduction:
        self._aware(watermark, "watermark")
        with self._lock:
            mark_snapshots = self._read_marks(
                watermark, mark_hold_max_age_seconds=mark_hold_max_age_seconds
            )
            reservations = tuple(self._reservation_reader.current(watermark))
            if any(not isinstance(item, RiskReservation) for item in reservations):
                raise TypeError("reservation reader must return RiskReservation values")
            authority = self._authority_store.read()
            if not isinstance(authority, AuthorityVersionSnapshot):
                raise TypeError("authority store must return AuthorityVersionSnapshot")
            claim_counts = claims_in_window(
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
                entry_claims_in_window=claim_counts.entry,
                add_claims_in_window=claim_counts.add,
                now=watermark,
            )
            return PortfolioReduction(snapshot, facts, account.peak_guard_reason)

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Close the pooled connections this reducer opened (teardown; safe to repeat)."""

        self._pool.close()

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

            # 리스크 일 경계 = KST 00:00 (대표님 2026-07-23). daily_start_equity 는 KST 하루가 바뀔 때
            # 리셋되고 daily_pnl = equity − daily_start 가 KST 일 기준이 된다. 컬럼명 utc_day 는 스키마
            # 마이그레이션 회피 위해 유지하되 값은 이제 KST 달력일이다(kill.daily_loss 경계와 동일 SSOT).
            utc_day = watermark.astimezone(_KST).date().isoformat()
            last_equity = account["last_equity"]
            last_reduced_at = account["last_reduced_at"]
            if (last_equity is None) != (last_reduced_at is None):
                raise ValueError("last portfolio reduction evidence is incomplete")
            checkpoint_at = watermark
            if last_reduced_at is not None:
                previous_reduction_at = datetime.fromisoformat(last_reduced_at)
                self._aware(previous_reduction_at, "last_reduced_at")
                if previous_reduction_at > watermark:
                    checkpoint_at = self._absorbed_checkpoint(
                        previous_reduction_at, watermark, utc_day
                    )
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
                    # from every downstream reading. (2026-08-04: the ``drawdown:limit`` KILL
                    # this comment once armed is RETIRED — 영구 잠금 설계, 대표님 지시. The
                    # integrity signal is now the preserved FACT itself: the true
                    # drawdown_fraction keeps flowing into KillFacts, and peak_guard_reason
                    # is persisted for post-hoc audit (표시 표면 배선은 후속 — 현재 소비자는
                    # 이 durable 컬럼뿐임을 정직하게 적는다). Whether the peak reflects a real
                    # loss or a corrupt row, preserving + surfacing beats silently discarding.)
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
                    checkpoint_at.isoformat(),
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

    def _read_marks(
        self, watermark: datetime, *, mark_hold_max_age_seconds: float | None = None
    ) -> Mapping[str, SymbolSnapshot]:
        # ``mark_hold_max_age_seconds`` widens the frame-age filter for the KILL-tick open-position
        # marking read ONLY (Fix②); ``None`` keeps the reader's default (entry-freshness) bound. The
        # future-guard below is applied to whatever the reader returns regardless (lookahead is never
        # relaxed — only the LOWER staleness bound is widened, never the upper future bound). The
        # kwarg is passed ONLY when set so the DEFAULT (entry) read keeps the plain ``current(wm)``
        # call shape (a reader that does not model a hold bound is unaffected).
        if mark_hold_max_age_seconds is None:
            raw = self._mark_reader.current(watermark)
        else:
            raw = self._mark_reader.current(
                watermark, max_age_seconds=mark_hold_max_age_seconds
            )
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

    @staticmethod
    def _absorbed_checkpoint(
        previous_reduction_at: datetime, watermark: datetime, utc_day: str
    ) -> datetime:
        """Keep the durable checkpoint monotone across a backward watermark, or fail closed.

        WHY a backward watermark happens at all (live 2026-09-03, 15 occurrences): the four
        reducer-mutating lanes (entry/exit/manage/kill) read their clock INSIDE ``_reducer_guard``
        through the ratcheting ``RuntimeTicks._monotonic_now``, so they are ordered by
        construction. The watch lane's :class:`ArbiterOpportunityGate` is a FIFTH consumer that
        ``app/ticks.py`` never counted (its module invariant still says entry/exit/kill are "the
        only effect/reducer mutators"): it calls ``portfolio_port.current(now)`` — which WRITES this
        checkpoint — with the raw ``exchange_clock`` reading taken before the tick was queued onto
        the background executor, outside that guard. Two orderings then regress the watermark: a
        reducer lane committing between the watch lane's clock read and its reduction, and an
        exchange clock-offset refresh that shortens the offset while ``_monotonic_now``'s ratchet
        holds the older, larger value.

        Neither is data corruption — the marks, positions and equity read at ``watermark`` are
        exactly as valid as at ``previous_reduction_at`` — but raising made the whole tick fail
        closed, and the ``opportunity gate`` deferred EVERY pending intent in the batch. So a
        same-risk-day regression is absorbed: the reduction is computed at the requested watermark
        and only the persisted checkpoint is held forward, loudly.

        A regression that CROSSES the KST risk day still raises: that one is not cosmetic, because
        the ``utc_day`` rollover below would re-seed ``daily_start_equity`` from ``last_equity`` and
        silently reset the day's PnL — the exact axis the kill policy reads. Deliberately no numeric
        second bound: a large regression cannot reach here with an open position (``_read_marks``
        raises ``MarkUnavailable`` first, at the 90s entry / 900s kill freshness contract), and any
        invented seconds limit would be a guess, not a derived one.
        """
        regression = (previous_reduction_at - watermark).total_seconds()
        previous_day = previous_reduction_at.astimezone(_KST).date().isoformat()
        if previous_day != utc_day:
            raise ValueError(
                "portfolio reduction watermark cannot move backward across the risk day "
                f"({regression:.3f}s, {previous_day} -> {utc_day})"
            )
        logger.warning(
            "portfolio reduction watermark moved backward %.3fs (%s -> %s) within risk day %s — "
            "lane/clock ordering artifact; reduced at the requested watermark and held the durable "
            "checkpoint forward",
            regression,
            previous_reduction_at.isoformat(),
            watermark.isoformat(),
            utc_day,
        )
        return previous_reduction_at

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
                    position_version=int(row["position_version"]),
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
            # 첫-init 베이스라인도 KST 일 경계(롤오버·kill 과 동일 SSOT — grok 검수 S2: 여기만 UTC 잔재였음).
            day_start = watermark.astimezone(_KST).replace(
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
        """Resolve the marking price for an OPEN position, fail-closed on a genuinely bad feed.

        A bounded ``future_source_timestamp`` clock artifact is recovered (``_is_clock_skew_mark``);
        every other non-HEALTHY cause raises. The clock-artifact recovery is not free of latency: the
        usable margin is ``skew_captured - elapsed_post_mark_fetch``, so a high post-mark fetch delay
        shrinks it and, past the bound, this method degrades to the fail-closed ``reducer:unavailable``
        trip instead of marking against a stale-beyond-bound price.
        """
        snapshot = snapshots.get(symbol)
        # Coherent contract: the mark must exist and not be from the future of the decision watermark
        # (frame freshness is the mark reader's ``current`` SSOT — see ``_read_marks``). A missing or
        # future frame fails closed (the open position cannot be marked this tick).
        if snapshot is None or snapshot.coherent_watermark > watermark:
            raise MarkUnavailable(f"mark snapshot unavailable for {symbol}")
        observed = snapshot.fields.get("mark")
        healthy = snapshot.data_health.state is DataHealthState.HEALTHY
        # TWO FAILURE MODES, distinguished (2026-07-21 kill-flap root fix). A non-HEALTHY mark is
        # normally a real feed problem -> fail-closed -> ``reducer:unavailable`` kill. But if the SOLE
        # cause is a bounded ``future_source_timestamp`` skew on an otherwise present+finite+positive
        # mark, that is a CLIENT-CLOCK ARTIFACT (our offset-corrected clock momentarily lagged the
        # exchange by >1s between offset refreshes), NOT an unusable price. Marking an OPEN position
        # (real-time equity/drawdown/liquidation) against the freshest server-priced mark is correct;
        # fail-closing over it halts entries on a drifting client clock (exchange_clock.py) AND masks
        # the financial kill axes behind ``reducer:unavailable``. So the clock-artifact case USES the
        # value; every other non-HEALTHY cause (absent / non-finite / genuinely stale / any other
        # error / a skew beyond the max plausible offset) stays fail-closed, unchanged.
        if not healthy and not _is_clock_skew_mark(observed, snapshot.captured_at):
            # Name WHY (future_skew / stale age / absent). This raise is what trips
            # ``reducer:unavailable`` and blocks every entry, so it must carry its own
            # diagnosis rather than sending the reader to another log to find it.
            raise MarkUnavailable(
                f"mark data health is not healthy for {symbol}: "
                + describe_data_health(
                    snapshot.data_health,
                    snapshot.fields,
                    now=snapshot.coherent_watermark,
                )
            )
        if observed is None:
            raise MarkUnavailable(f"mark is not valid for {symbol}")
        # A HEALTHY snapshot still requires a VALID mark grade; the clock-artifact branch above already
        # proved value integrity (finite/positive/sole-future-skew) for the INVALID-but-usable case.
        if healthy and observed.meta.quality is not FieldQuality.VALID:
            raise MarkUnavailable(f"mark is not valid for {symbol}")
        value = observed.value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise MarkUnavailable(f"mark must be finite and positive for {symbol}")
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


__all__ = ["MarkUnavailable", "PortfolioReduction", "SqlitePortfolioSnapshotStore"]
