"""Runtime-only state carried by the thin application layer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple


# Consumer-side defaults for the scan-loop cadence dials whose keys+bounds are
# registered in ``infra.config`` (``APP_SCAN_INTERVAL_KEY`` / ``APP_SCAN_TIMEOUT_KEY``),
# mirroring how ``observe.conditions`` keeps the O5 dial defaults at the consumer. The
# 30s interval is the V2 SSOT (``config/settings.py`` ``scan_interval_seconds=30``); the
# per-tick timeout must stay **strictly below** the interval so a slow tick is coalesced
# (loops.py) rather than overlapping the next.
#
# 2026-08-08 (Windows / flaky TLS): each symbol issues ~12 public GETs; a hung SSL
# handshake burns multi-second budget. 20s (and even 28s under 30s interval) still
# produced TimeoutError cascades → LoopEscalation on this host. Raise the *pair*
# together so the below-interval coalesce contract holds while the 6-symbol book
# has room for one slow wave + transport blip retry without cancelling in-flight
# executor work (cancelled ticks leave threads running and pile load onto the next).
DEFAULT_SCAN_INTERVAL_SECONDS: float = 45.0
DEFAULT_SCAN_TIMEOUT_SECONDS: float = 40.0

# Consumer-side default for the scenario-watch cadence dial (``APP_WATCH_INTERVAL_KEY``).
# The watch loop advances stored scenario legs; a 5s interval reacts to intrabar trigger
# state faster than the 30s scan cadence without adding public-GET load (the watch tick
# reads durable state + an injected snapshot, it does not fetch). The CadencedLoop that
# consumes this is assembled in I-4.
DEFAULT_WATCH_INTERVAL_SECONDS: float = 5.0

# I-4b consumer-side loop cadence + timeout defaults (dial keys/bounds registered in
# ``infra.config``; the CadencedLoops are assembled in ``app/worker_group.py``). The interval
# is the loop period; the timeout is a conservative per-tick ceiling BELOW the interval so a
# slow tick is coalesced (loops.py) rather than overlapping the next — the same relationship
# the scan interval(30s)/timeout(20s) pair uses.
#   * entry: drains the durable intent outbox; matched to the 5s watch cadence so a freshly
#     emitted intent is picked up within one watch period.
#   * exit: closes open positions whose STOP/TP bracket a closed candle triggers; a 5s cadence
#     (matching entry/watch) reacts to a protective trigger promptly — a fast protective loop
#     is safety-critical, so the cadence is on the hot side, not a slow learning refresh.
#   * kill: re-evaluates the authority kill/recovery from the portfolio reduction; 10s reacts
#     to a breach well inside the freq-kill window (V2 CRYPTO_FREQ_KILL_WINDOW_MIN=10) without
#     hammering the durable authority store.
#   * calibration: folds completed shadow fills into cell statistics; 300s (5m) matches the
#     positioning-ratio bucket cadence and is a learning-loop refresh, not a hot path.
DEFAULT_WATCH_TIMEOUT_SECONDS: float = 4.0
DEFAULT_ENTRY_INTERVAL_SECONDS: float = 5.0
DEFAULT_ENTRY_TIMEOUT_SECONDS: float = 4.0
DEFAULT_EXIT_INTERVAL_SECONDS: float = 5.0
DEFAULT_EXIT_TIMEOUT_SECONDS: float = 4.0
DEFAULT_MANAGE_INTERVAL_SECONDS: float = 5.0
DEFAULT_MANAGE_TIMEOUT_SECONDS: float = 4.0
DEFAULT_KILL_INTERVAL_SECONDS: float = 10.0
DEFAULT_KILL_TIMEOUT_SECONDS: float = 8.0
# maker E tape collector lane (dial key = ``execution.passive_poll_interval_seconds`` — 설계
# SSOT §② 가 execution 패밀리로 명명). 10s = 설계 engineering default: active-maker-only 라
# 평시(working maker 0) tick 은 sqlite 1회 조회의 no-op 이고, working 시 심볼당 분당 6회
# ×weight20 은 코어 6심볼 전부 걸려도 720/min — 2,400/min 예산 내. Collector가 tick의
# monotonic deadline을 받아 새 GET 시작을 제한하고 중첩 executor를 차단한다. 15s는 public
# REST 단일 호출 상한(10s)보다 길어 첫 요청이 구조적으로 timeout에 선행한다.
DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS: float = 10.0
DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS: float = 15.0
DEFAULT_CALIBRATION_INTERVAL_SECONDS: float = 300.0
DEFAULT_CALIBRATION_TIMEOUT_SECONDS: float = 60.0
# M9-c exit-review lane (post-hoc trade self-critique): folds every closed, markout-mature position
# into an immutable exit-regret verdict. A learning-loop refresh like calibration, not a hot path —
# 300s (5m) cadence, well within the markout wait deadline (30m). NON-critical: a review failure must
# never escalate the kill authority (record-only, zero trading effect).
DEFAULT_EXIT_REVIEW_INTERVAL_SECONDS: float = 300.0
DEFAULT_EXIT_REVIEW_TIMEOUT_SECONDS: float = 60.0
# Graduation proof lane (record-only): the read-only proof runner computes the walk-forward
# monotonicity proof + statistical gates for every cell and records the predicted transition as a
# durable PROPOSAL — it applies NOTHING (no calibration_transitions write), so it is a learning-loop
# refresh like calibration/exit-review, not a hot path — 300s (5m) cadence. NON-critical: a proof
# refresh failure must never escalate the kill authority (record-only, zero trading effect).
DEFAULT_GRADUATION_PROOF_INTERVAL_SECONDS: float = 300.0
DEFAULT_GRADUATION_PROOF_TIMEOUT_SECONDS: float = 60.0
# Exchange clock-offset refresh. 60s keeps a genuine host-clock step (NTP correction,
# VM resume) from sitting uncorrected for long, while costing 5 weight-1 GETs a minute
# against a 2400/min budget. Well inside the offset TTL (900s), so the offset is
# normally many refreshes fresh.
DEFAULT_CLOCK_INTERVAL_SECONDS: float = 60.0
DEFAULT_CLOCK_TIMEOUT_SECONDS: float = 30.0
# O6 macro-context collector cadence (Stage 1 — record-only, ZERO trading impact). A SLOW
# lane deliberately decoupled from the ~2s..30s trading loops: FRED is a daily series and
# the ETF proxies only need minute-scale macro context, so a 120s interval keeps this off
# the hot path while costing ~7 vendor GETs (5 ETF + 2 FRED) per cycle — 3.5/min, far under
# the 60/min Finnhub budget. The 90s per-tick timeout is a generous ceiling below the
# interval: even 7 sequential fetches at the 10s transport timeout coalesce (loops.py)
# instead of overlapping the next cycle. NON-critical (like clock/calibration): a macro-feed
# outage must never escalate the kill authority — a dead feed is graded MacroFreshness.DEAD
# and logged, never a silent neutral (the V2 FRED lesson).
DEFAULT_MACRO_INTERVAL_SECONDS: float = 120.0
DEFAULT_MACRO_TIMEOUT_SECONDS: float = 90.0


class RuntimePhase(str, Enum):
    CREATED = "created"
    STARTING = "starting"
    RECONCILING = "reconciling"
    RUNNING = "running"
    DEGRADED = "degraded"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True)
class TickContext:
    tick_id: str
    started_monotonic: float
    deadline_monotonic: float


@dataclass(frozen=True)
class LoopHealth:
    name: str
    started_ticks: int
    completed_ticks: int
    failed_ticks: int
    consecutive_failures: int
    last_started_monotonic: Optional[float]
    last_completed_monotonic: Optional[float]
    last_error: Optional[str]


@dataclass(frozen=True)
class AppHealth:
    phase: RuntimePhase
    mode: str
    stop_reason: Optional[str]
    # Per-loop tick health (empty before workers start). Exposes the swallowed-failure axis —
    # consecutive_failures / last_error per loop — so runtime health is not phase-only (codex R8).
    loops: Tuple["LoopHealth", ...] = ()


@dataclass(frozen=True)
class SymbolScanOutcome:
    """Per-symbol result of one scan tick (fail-isolated — a failed symbol carries an
    ``error`` and never aborts the tick). Counts are the ``StrategyOpinion`` dispositions
    and ``MaterializationAction`` outcomes observed for the symbol this tick."""

    symbol: str
    frame_id: Optional[str]
    data_health: Optional[str]
    candidate_opinions: int
    abstained_opinions: int
    materialized: int
    deferred: int
    rejected: int
    # Materialized candidates newly persisted to the ScenarioStore this tick (I-3b). 0 when
    # no store is wired (scan stays read-only) or when every candidate was a UNIQUE-conflict
    # replay of an already-stored scenario.
    stored: int = 0
    error: Optional[str] = None
    # (strategy_id, error) for any weapon whose evaluation raised this tick — a per-weapon
    # exception is isolated (fail-closed: that weapon abstains) and never aborts the symbol.
    weapon_errors: Tuple[Tuple[str, str], ...] = ()
    # P2-D0 denominator capture completeness for this symbol's frame (0/0/0 when the scan-disposition
    # plane is not wired). ``expected`` = the cells the producer owed (active weapons x sides),
    # ``written`` = cells that produced a NEW durable observation, ``failed`` = cells the plane never
    # accepted (record build failure, conflict, or a whole-frame write fault). A replayed cell counts
    # as none of the three, so ``expected - written - failed`` is the replayed remainder.
    #
    # These exist because the sink is fail-soft: without them a silent write failure is indistinguish-
    # able from "nothing to record", which is exactly the missing-not-at-random hole this plane was
    # built to close (codex S1). They are the precursor of the ``CaptureCompletenessManifest``.
    disposition_expected: int = 0
    disposition_written: int = 0
    disposition_failed: int = 0

    def __post_init__(self) -> None:
        counts = (
            self.candidate_opinions,
            self.abstained_opinions,
            self.materialized,
            self.deferred,
            self.rejected,
            self.stored,
            self.disposition_expected,
            self.disposition_written,
            self.disposition_failed,
        )
        if any(value < 0 for value in counts):
            raise ValueError("scan outcome counts must be non-negative")
        if self.disposition_written + self.disposition_failed > self.disposition_expected:
            raise ValueError("disposition capture counts cannot exceed the expected cells")


@dataclass(frozen=True)
class ScanReport:
    """Structured result of one scan tick (``ScanPipelinePort.run_scan`` return).

    Carries observations plus a ``stored`` count: when a ScenarioStore is wired (I-3b) each
    MATERIALIZED candidate is persisted (the durable scenario/watch mutation lane); with no
    store the scan stays read-only and ``total_stored`` is 0. That persistence is INSERT-OR-
    IGNORE — intra-frame replay-safe only, NOT cross-tick dedup: scenario_id embeds frame_id,
    so a persistent setup accrues a fresh scenario_id every tick (capped only by TTL), and
    frame-independent setup dedup is an I-3c decision. ``top_disqualifiers`` is the
    highest-frequency abstain
    reasons across all symbols this tick, for scan-health telemetry. ``deadline_skipped``
    is the symbols the scheduler skipped because the per-tick deadline was reached before
    their turn (the ``TickContext.deadline_monotonic`` budget is honored, not decorative).
    """

    tick_id: str
    outcomes: Tuple[SymbolScanOutcome, ...]
    top_disqualifiers: Tuple[Tuple[str, int], ...] = ()
    deadline_skipped: Tuple[str, ...] = ()

    @property
    def symbols_scanned(self) -> int:
        return len(self.outcomes)

    @property
    def weapon_errors(self) -> Tuple[Tuple[str, str, str], ...]:
        """Flattened ``(symbol, strategy_id, error)`` for every per-weapon evaluation
        failure isolated this tick (a weapon exception abstains only that weapon)."""
        return tuple(
            (outcome.symbol, strategy_id, error)
            for outcome in self.outcomes
            for strategy_id, error in outcome.weapon_errors
        )

    @property
    def failed_symbols(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.error is not None)

    @property
    def total_candidates(self) -> int:
        return sum(outcome.candidate_opinions for outcome in self.outcomes)

    @property
    def total_abstained(self) -> int:
        return sum(outcome.abstained_opinions for outcome in self.outcomes)

    @property
    def total_materialized(self) -> int:
        return sum(outcome.materialized for outcome in self.outcomes)

    @property
    def total_deferred(self) -> int:
        return sum(outcome.deferred for outcome in self.outcomes)

    @property
    def total_rejected(self) -> int:
        return sum(outcome.rejected for outcome in self.outcomes)

    @property
    def total_stored(self) -> int:
        return sum(outcome.stored for outcome in self.outcomes)

    @property
    def total_disposition_expected(self) -> int:
        """Denominator cells this tick's scanned frames owed the scan-disposition plane."""
        return sum(outcome.disposition_expected for outcome in self.outcomes)

    @property
    def total_disposition_written(self) -> int:
        """Denominator cells that produced a new durable observation this tick."""
        return sum(outcome.disposition_written for outcome in self.outcomes)

    @property
    def total_disposition_failed(self) -> int:
        """Denominator cells the plane never accepted this tick (the MNAR signal — 0 is healthy).

        Symbols the deadline skipped are NOT counted here: they produced no frame, so they owed no
        cells. ``deadline_skipped`` names them, and closing that gap end-to-end is the
        ``CaptureCompletenessManifest`` slice.
        """
        return sum(outcome.disposition_failed for outcome in self.outcomes)
