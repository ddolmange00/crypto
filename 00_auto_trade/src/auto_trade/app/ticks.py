"""The six loop ticks, wired to the assembled concrete ports (I-4b + slice 41).

One :class:`RuntimeTicks` holds the shared runtime state the loops mutate and exposes the
six async ticks the ``AppWorkerGroup`` drives through ``CadencedLoop``s:

  * ``scan_tick``        — awaits ``ScanPipeline.run_scan`` (itself async, bounded-concurrent
    public GETs) and folds the report into two cross-loop signals: the aggregate market-data
    health (``market_data_health`` for the health snapshot) and a rate-pressure observation
    (a ``cooldown_exhausted`` outcome flips ``rate_budget_available`` off for a window).
  * ``watch_tick``       — runs ``run_scenario_watch_tick`` over the shared snapshot registry's
    latest per-symbol snapshot, with the MANDATORY freshness triple. The registry is the SAME
    object the reducer marks from (single mark source — see below). The scenario reaper it runs
    is passed the effect store's open-position scenario ids so a scenario with a live shadow
    position is not TTL-reaped out from under 08 manage.
  * ``entry_tick``       — drains the durable intent outbox via ``EntryExecutionPipeline`` and
    arms each fill's protective STOP + TP bracket.
  * ``exit_tick``        — closes open positions whose STOP/TP bracket a closed candle triggers
    via ``ExitExecutionPipeline`` (the risk-reducing protective-close lane — kill never blocks
    it). A recorded close auto-settles net_r and feeds calibration.
  * ``kill_tick``        — reduces the portfolio, assembles a coherent ``HealthSnapshot``,
    ``decide_recovery`` + ``run_kill_producers`` (recovery bridge THEN metric policy, one call).
  * ``calibration_tick`` — folds completed shadow fills into cell statistics.

Two assembly invariants this module enforces (slice-38 hand-off obligations):

  * SINGLE MARK SOURCE / dual-view: the scenario-watch input (``registry.latest()``) and the
    portfolio reducer's ``MarkSnapshotReader`` (``registry.current(watermark)``) are the SAME
    ``CoherentSnapshotRegistry`` — there is no forked snapshot store. The reducer's own
    ``coherent_watermark == watermark`` guard is the fail-closed enforcement that a mark not
    coherent at the requested watermark is never used. Residual (documented, safe): under the
    current per-symbol capture clock a held open position is markable only when a snapshot
    coherent at the reducer's watermark exists; otherwise the reducer fails closed. A pinned
    single-watermark scan publish that makes multi-symbol marks coherent is a capture-layer
    follow-up, not this assembly slice.
  * REDUCER WATERMARK SEQUENCING: the entry, exit, and kill ticks are the only effect/reducer
    mutators and share one ``_reducer_lock`` (never concurrent) plus one monotonic wall clock,
    so the reducer's durable checkpoint never observes a backward watermark across loops and no
    two effect mutations race the same per-tick fencing lease (entry and exit share the
    effect-outbox owner, so they must not overlap).

Safety: nothing here places or signs an order. Every fill is a public-book shadow simulation
(entry: aggressive depth fill; exit: candle-triggered protective close); the kill gate is only
TRIPPED/CLEARED through its own atomic authority operations (never bypassed) and never blocks a
risk-reducing exit. Public GETs are the only network I/O (in the scan/entry sources)."""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional

from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
from auto_trade.app.entry_execution import EntryExecutionPipeline
from auto_trade.app.exit_execution import ExitExecutionPipeline
from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.app.types import SLOW_REDUCER_RUN_SECONDS, TickContext
from auto_trade.app.loops.watch_loop import run_scenario_watch_tick
from auto_trade.entry.invalidation import InvalidationEvaluatorRegistry
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.health import build_health_snapshot
from auto_trade.storage.kill import (
    REDUCER_KILL_REASON_PREFIX,
    REDUCER_UNAVAILABLE_REASON,
    AuthorityVersionStore,
    KillPolicyTuning,
    run_kill_producers,
)
from auto_trade.storage.recovery import RecoveryAction, RecoveryState, decide_recovery
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.research.learn.calibration import SqliteCalibrationStore
from auto_trade.market_data.health import DataHealthState
from auto_trade.research.learn.watch_disposition import STAGE_GATE
from auto_trade.market_data.live_frame import overlay_live_quote
from auto_trade.market_data.quality import FreshnessPolicy
from auto_trade.market_data.source_fields import MARK_FIELD
from auto_trade.risk.models import RiskLimits
from auto_trade.risk.portfolio_reducer import (
    DEFAULT_MARK_HOLD_MAX_AGE_SECONDS,
    MarkUnavailable,
    SqlitePortfolioSnapshotStore,
)


def _local_wall_now() -> datetime:
    """Raw local wall clock — the default when no exchange clock is injected."""
    return datetime.now(timezone.utc)

logger = logging.getLogger(__name__)

#: How often (seconds, monotonic) the watch lane summarizes its live-frame census — one INFO line
#: instead of one per 5s tick. A measurement cadence, not a policy dial.
_LIVE_FRAME_CENSUS_INTERVAL_SECONDS = 60.0


class RuntimeQuiescenceTimeout(TimeoutError):
    """The runtime shutdown deadline elapsed while blocking work was still alive."""

    def __init__(self, timeout_seconds: float, labels: tuple[str, ...]) -> None:
        self.timeout_seconds = timeout_seconds
        self.labels = labels
        joined = ", ".join(labels)
        super().__init__(
            "runtime executor quiescence deadline exceeded after "
            f"{timeout_seconds:.3f}s; {len(labels)} blocking operation(s) still running: {joined}"
        )

# Recent-rate-pressure window: once the scan lane exhausts its per-symbol cooldown retries
# (HTTP 429/418), the runtime reports rate budget as UNAVAILABLE for this many seconds so the
# health snapshot cannot read "budget available" while the exchange is actively throttling. A
# structural ops signal (not a financial dial); one minute comfortably covers a cluster of
# throttled scan ticks at the default 30s cadence.
# Slow-blocking-operation observability (2026-09-03 실가동 결함 B 계측 — 관측 전용, 거동 불변).
# entry/exit/manage/kill 의 블로킹 본체는 전부 1-스레드 reducer executor 를 직렬로 공유하므로
# (구조확정 2의 mutation 단일경로), 느린 잡 하나가 나머지 레인의 대기 틱을 동시에 timeout
# 시킨다. 실사고에서 네 레인이 동기 TimeoutError 를 반복했지만 로그에 "무엇이 스레드를 잡고
# 있었는지"가 없어 원인 잡을 특정할 수 없었다 — 이 임계는 그 이름을 남기기 위한 것이다.
# 근거: 가장 빡빡한 레인 timeout = 4.0s (types.py DEFAULT_{ENTRY,EXIT,MANAGE}_TIMEOUT_SECONDS)
#   → run 2.0s = 남의 예산 절반을 태운 시점(=용의자), wait 1.0s = 큐 대기가 이미 비정상(=피해자).
# background executor 는 다중 스레드에 macro timeout 90s 가 상한이라 훨씬 느슨하게 잡는다
# (gamma 10s 자체 예산·수집 GET 은 수십 초가 정상 범위일 수 있음).
_SLOW_REDUCER_WAIT_SECONDS: float = 1.0
#: 틱-내부 phase 계측(manage_execution)과 공유하는 SSOT — app.types 소유.
_SLOW_REDUCER_RUN_SECONDS: float = SLOW_REDUCER_RUN_SECONDS
_SLOW_BACKGROUND_WAIT_SECONDS: float = 5.0
_SLOW_BACKGROUND_RUN_SECONDS: float = 30.0

_COOLDOWN_OBSERVATION_WINDOW_SECONDS: float = 60.0

# Hard local ceiling on the cold-registry boot window (see ``RuntimeTicks.kill_tick``). The window's
# natural closers are the first published mark and the first finished scan tick, but BOTH are
# properties of the scan loop's liveness, not of this module — a scan worker that dies before ever
# completing a tick would otherwise leave the window open indefinitely. This counter makes the bound
# local and unconditional: at most this many kill ticks are EVER skipped in a process, after which
# the reducer is read normally and a failure trips as it always did. Six ticks is ~60s at the default
# 10s kill cadence, comfortably past the 20s scan-tick timeout that the window is meant to cover.
_MAX_COLD_REGISTRY_SKIPS: int = 6

# Trip-side hysteresis for the recovery kill (2026-07-21 kill-flap root fix). The recovery bridge
# CLEAR path already requires ``consecutive_healthy_samples >= 3`` (HealthSnapshot.ready), but the
# TRIP path had NO persistence requirement: a SINGLE kill tick observing a transient
# ``protection_debt`` (an open position's mark momentarily on the wrong side of its protective stop,
# or a sub-tick fill→arm gap — both self-heal in one to two ticks) tripped the DURABLE,
# epoch-bumping, 대표님-alerting ``recovery:protective_only`` kill, which then cleared once health
# re-settled, then re-tripped on the next transient — the observed epoch 6→7→8→9 flap. This asymmetry
# is the root: make the trip require the escalation to PERSIST this many consecutive kill ticks
# (trip lands on the 3rd escalation tick = ~20s past the first, i.e. two 10s intervals — symmetric to
# the 3-sample clear gate) so noise cannot flap a durable kill while a GENUINELY sustained protection
# debt still trips (after the debounce). A fail-closed escalation cause (a FAILED recovery state, or a
# real effect-truth loss — account/store/owner) is NEVER debounced: it trips on the first tick,
# unchanged (see ``_run_kill_sync``).
# NOTE (2026-07-21, 3-lens verify — safety/quant/grok): in the CURRENT wiring this immediate-trip axis
# is DEAD — ``_build`` hardcodes account_known/store_healthy/owner_fenced=True and ``decide_recovery``
# never returns FAILED, so ``immediate_escalation`` is always False and EVERY recovery escalation
# (all protection_debt-driven) goes through the debounce. This is forward-correct: when health wiring
# later feeds real account/store/owner signals, the immediate-trip branch activates unchanged. Until
# then, do NOT read the immediate-trip branch as live behaviour (§3-J latent-coupling lock).
_RECOVERY_ESCALATION_DEBOUNCE_TICKS: int = 3

# How long an OPEN position may stay UNMARKABLE (the reducer's ``MarkUnavailable`` — a data-feed 순단
# where no fresh coherent mark exists) before the kill tick ESCALATES from a silent HOLD to the durable,
# alerting ``reducer:unavailable`` kill (network 순단 복원력 Fix①/S3, 2026-07-21). Below this bound a
# feed gap is treated as recoverable: entries fail closed on their own (entry_execution's own
# ``current()`` raises the same ``MarkUnavailable`` per intent — see ``_run_kill_sync``), so NOT
# tripping a durable kill is safe and stops the routine-순단 kill-flap + 대표님 paging that the 90s
# frame-freshness bound produced. Past this bound an open position left unmarkable for minutes IS a
# real risk (equity/drawdown blind), so the fail-closed durable kill + alert is warranted. 900s mirrors
# V2's stale-price BLOCK bound (which likewise never KILLED — the escalate here is the V3 safety
# addition on a SUSTAINED outage, not a routine gap). Measured on the offset-corrected monotonic clock.
_MARK_UNAVAILABLE_ESCALATION_SECONDS: float = 900.0

# Consecutive fully-down scan ticks before the feed-gap alert fires (network 순단 복원력). A single
# bad scan tick (one flaky GET) must not page 대표님; a WHOLE-universe outage sustained past this many
# ticks (≈60s at the 30s scan cadence) is a real feed 순단 worth ONE "feed down" message (recovery
# sends ONE "back"). This is the operator-visibility signal that replaces the old per-tick kill spam —
# 대표님 still learns the feed is down, without the flood, and the bot keeps retrying + auto-resumes.
_FEED_GAP_DOWN_TICKS: int = 2

# Max dead scenario rows the calibration-tick reaper deletes per call. Steady-state reaps a handful
# (well under this), so it never truncates normal operation; the cap only matters if a large backlog
# exists (e.g. a restart onto the fix without first running scripts/ops/prune_dead_scenarios.py) — it
# then drains the backlog over several calibration ticks (≈5min cadence) instead of one long
# lock-holding burst that would contend with the live scan/watch writers.
_DEAD_SCENARIO_REAP_MAX_PER_TICK: int = 2000


class RuntimeTicks:
    """Shared runtime state + the five async loop ticks (constructor-injected ports)."""

    def __init__(
        self,
        *,
        scan_pipeline: ScanPipeline,
        scenario_store: SqliteScenarioStore,
        trigger_evaluators: TriggerEvaluatorRegistry,
        invalidation_evaluators: InvalidationEvaluatorRegistry,
        snapshot_registry: CoherentSnapshotRegistry,
        mark_freshness_policy: FreshnessPolicy,
        entry_pipeline: EntryExecutionPipeline,
        exit_pipeline: ExitExecutionPipeline,
        manage_pipeline: ManageExecutionPipeline,
        effect_store: SqliteEffectStore,
        portfolio_store: SqlitePortfolioSnapshotStore,
        authority_store: AuthorityVersionStore,
        limits: RiskLimits,
        kill_tuning: KillPolicyTuning,
        calibration_store: SqliteCalibrationStore,
        shadow_fill_reader,
        exit_review_store=None,
        exit_review_decision_reader=None,
        exit_review_mark_reader=None,
        exit_review_kill_reader=None,
        graduation_proposal_store=None,
        notifier=None,
        clock: Optional[Callable[[], datetime]] = None,
        exchange_clock=None,
        quarter_cooloff_seconds: Optional[float] = None,
        opportunity_gate,
        # maker E tape collector (app/passive_tape.PassiveTapeCollector). None = lane 은
        # no-op (exit_review/graduation 과 동일한 미배선 계약) — 직접 조립 하니스·기존
        # 테스트가 byte-identical 하게 남는다. 프로덕션 bootstrap 은 항상 주입한다.
        passive_tape_collector=None,
        # Live decision frame (2026-09-05, ``observe/live_frame``): a duck-typed source with a
        # ``live_quote_mid(symbol)`` seam (``StreamBackedPublicSource``). When present the watch tick
        # re-anchors each coherent snapshot on the stream plane's <=1s quote mid BEFORE judging the
        # trigger, so a leg arms/fires on where the market IS. None, a source without the seam, or an
        # empty stream cache = the snapshot is judged as before (byte-identical — replay/tests).
        live_quote_source=None,
        # 05 watch-lane DEFER census (2026-09-06, ``learn/watch_disposition``): durable per-leg
        # counts of every held verdict (watcher defers + opportunity-gate holds). None = replay /
        # direct harnesses (byte-identical); production bootstrap always injects the store.
        watch_disposition_store=None,
        closed_candle_source=None,
        # U9-b1 캔들 이력 백필 러너(``infra/candle_history.CandleBackfillRunner``). None =
        # lane 은 no-op (exit_review/graduation 과 동일한 미배선 계약) — replay·직접 조립
        # 하니스가 byte-identical 하게 남는다. 프로덕션 bootstrap 만 주입한다.
        candle_backfill_runner=None,
    ) -> None:
        self._scan_pipeline = scan_pipeline
        self._scenario_store = scenario_store
        self._trigger_evaluators = trigger_evaluators
        self._invalidation_evaluators = invalidation_evaluators
        self._closed_candle_source = closed_candle_source
        self._snapshot_registry = snapshot_registry
        self._mark_freshness_policy = mark_freshness_policy
        self._entry_pipeline = entry_pipeline
        self._exit_pipeline = exit_pipeline
        self._manage_pipeline = manage_pipeline
        self._effect_store = effect_store
        self._portfolio_store = portfolio_store
        self._authority = authority_store
        self._limits = limits
        self._kill_tuning = kill_tuning
        self._calibration_store = calibration_store
        self._shadow_fill_reader = shadow_fill_reader
        # S2a quarter-boundary cooloff dial: ``None`` = un-tuned = the watcher's own default
        # (``entry/watcher.QUARTER_COOLOFF_SECONDS``) — bootstrap resolves the operator dial and
        # injects it here, the same resolved-value pattern as ``limits``/``kill_tuning``.
        self._quarter_cooloff_seconds = quarter_cooloff_seconds
        # 04-6 Phase 2 arbitration gate — REQUIRED (no default): the watch tick refuses to
        # run without one, so a composer must state its choice (ArbiterOpportunityGate in
        # production, AdmitAllGate in mechanics-only scopes).
        self._opportunity_gate = opportunity_gate
        # M9-c exit-review lane (post-hoc trade self-critique — record-only). All three are None in a
        # runtime that did not wire the plane (byte-identical prior behaviour); bootstrap wires the
        # verdict store + the decision-journal reader + the observation-mark reader. NOTHING here feeds
        # a decision (lookahead firewall — the store is written only, never read on any judgment path).
        self._exit_review_store = exit_review_store
        self._exit_review_decision_reader = exit_review_decision_reader
        self._exit_review_mark_reader = exit_review_mark_reader
        # P2-KX: the durable kill-exit valuation reader (09 side of the counterfactual join). None ->
        # the verdict rows simply carry no kill axes (byte-identical prior behaviour).
        self._exit_review_kill_reader = exit_review_kill_reader
        # Record-only graduation proof lane (auto-adjust slice 1). None in a runtime that did not wire
        # it (byte-identical prior behaviour). The proof runner is READ-ONLY on the calibration store
        # (it applies no transition); its output is written ONLY to this proposals store, which NOTHING
        # on a decision path reads (lookahead / promotion firewall — the store never feeds a judgment).
        self._graduation_proposal_store = graduation_proposal_store
        self._passive_tape_collector = passive_tape_collector
        self._candle_backfill_runner = candle_backfill_runner
        self._live_quote_source = live_quote_source
        # Live-frame census for the watch lane (observation only): how many symbol-ticks judged a
        # stream quote vs the scan mark since the last INFO line. One line per minute at most — the
        # evidence that the seam is live in production without a log line per 5s tick.
        self._live_frame_census = [0, 0]  # [symbol-ticks on a live frame, symbol-ticks judged]
        self._live_frame_basis_bps: list[float] = []  # |quote mid / scan mark - 1| samples (bps)
        self._live_frame_census_logged_monotonic: Optional[float] = None
        # 05 watch-lane DEFER census (2026-09-06): the store above plus a 60s INFO census of the
        # opportunity-gate holds. Observation only, fail-soft: a store fault is a latched WARNING,
        # never a skipped watch tick.
        self._watch_disposition_store = watch_disposition_store
        self._gate_hold_census: dict[str, int] = {}
        self._gate_hold_census_logged_monotonic: Optional[float] = None
        self._warned_watch_disposition_store = False
        # ONE TIMELINE: the decision clock must sit on the same timeline as the
        # exchange-sourced ``coherent_watermark`` it is compared against
        # (``_coherent_watermark`` clamps to it; ``portfolio_reducer._read_marks``
        # future-guards against it). Production injects the offset-corrected
        # ExchangeClock; the default is the raw local clock (previous behaviour).
        # ONE TIMELINE 강제(2렌즈 합의 S2, 2026-08-01): ``exchange_clock`` 이 제공되면 결정
        # 벽시계는 반드시 그 객체에서 유도한다 — ``clock=``/``exchange_clock=`` 두 인자를 서로
        # 다른 시계로 조립하면 watch(페어 읽기)와 entry/exit/kill(_wall_now)이 다른 타임라인을
        # 타는 분리 조립이 가능했다(현행 조립 지점은 bootstrap 1곳이라 미실현이었지만, 구조로
        # 차단한다). exchange_clock 없이 clock 콜러블만 주입하는 조립은 종전과 동일.
        self._clock: Callable[[], datetime] = (
            exchange_clock.now if exchange_clock is not None else (clock or _local_wall_now)
        )
        # The refreshable clock behind ``self._clock`` (None when a caller injected a plain
        # callable or nothing). Held only so ``clock_tick`` can re-measure the offset.
        self._exchange_clock = exchange_clock
        self._warned_host_monotonic = False
        # Observation-only Telegram alert layer (None -> disabled). Kill trip/clear transitions
        # are observed here (fail-soft, dedup'd on the authority snapshot); it never gates a kill.
        self._notifier = notifier

        # Serializes the three reducer consumers (entry, exit, kill) so the durable portfolio
        # checkpoint never observes a backward watermark across loops. The exit tick joined
        # entry/kill here in slice 41: it MUTATES effects (records the protective-close batch)
        # and shares the effect-outbox fencing lease with entry, so it must not overlap either.
        # Created lazily inside a running loop (Python 3.9 binds asyncio.Lock to the loop at
        # construction).
        self._reducer_lock: Optional[asyncio.Lock] = None
        # Dedicated single-thread executor for the reducer-serialized ticks (entry, exit, kill).
        # It keeps the safety-critical kill loop off the shared default executor, so a busy scan
        # (many public-GET symbol threads) can never starve the kill loop while entry/exit holds
        # the reducer lock. The single worker also runs entry/exit/kill in submission order.
        # Threads are spawned lazily on first submit; ``close`` shuts it down at runtime stop.
        self._initialize_executor_lifecycle()
        self._initialize_runtime_state()

    def _initialize_executor_lifecycle(self) -> None:
        """Create executor/tracker state before any worker can submit blocking work."""

        self._reducer_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="v3-reducer"
        )
        # Every other synchronous tick body used to run in asyncio's DEFAULT executor. Cancelling
        # the awaiting tick marks only its asyncio wrapper cancelled; the underlying callable keeps
        # running and may still hold a pooled SQLite checkout. Own this executor so shutdown can
        # track the real ``concurrent.futures.Future`` lifetime instead of the cancelled wrapper.
        # The omitted max_workers intentionally preserves ThreadPoolExecutor's/default-executor's
        # platform default concurrency. Both pools are released only AFTER bounded quiescence and
        # always with wait=False (worker_group owns the deadline).
        self._background_executor = ThreadPoolExecutor(thread_name_prefix="v3-background")
        self._executor_state_lock = threading.Lock()
        self._inflight_blocking: dict[object, str] = {}
        self._detached_blocking: set[object] = set()
        # A cadence timeout cancels only the outer awaiter. Keep the real scan lifetime here so
        # the next cadence/manual request joins it instead of mutating the same stores concurrently.
        self._active_scan_operation: Optional[asyncio.Task[Any]] = None
        self._executor_admission_open = True
        self._executors_closed = False

    def _initialize_runtime_state(self) -> None:
        """Initialize non-executor state after the lifecycle seam is ready."""

        # Guards cross-thread state (kill tick runs in an executor thread; scan/boot signals
        # are set on the event loop). Monotonic wall clock lives here too.
        self._state_lock = threading.Lock()
        self._last_now: Optional[datetime] = None
        self._last_cooldown_at: Optional[datetime] = None
        self._market_health: DataHealthState = DataHealthState.UNUSABLE
        self._boot_ready = False
        # COLD-REGISTRY BOOT WINDOW (see ``kill_tick``). The snapshot registry is in-memory, so a
        # restart starts it EMPTY; the kill loop and the scan loop are both armed at
        # ``CadencedLoop.run``'s ``next_deadline = time.monotonic()``, so the kill tick can reach
        # the reducer BEFORE the first scan publishes any mark. Latched True the moment the first
        # scan tick TERMINATES (any outcome) — the window can never outlive one scan tick.
        self._boot_scan_complete = False
        # Kill ticks skipped inside that window so far — the third, unconditional closer
        # (``_MAX_COLD_REGISTRY_SKIPS``). Kill-tick-only state, but written under ``_state_lock``
        # alongside the latch it guards.
        self._cold_registry_skips = 0
        # Kill-tick-only state (kill ticks are reducer-lock serialized -> single-threaded).
        self._consecutive_healthy = 0
        # Run of consecutive kill ticks whose recovery decision escalated on a DEBOUNCE-ELIGIBLE
        # (transient-prone protection_debt) cause. Trip-side hysteresis: the durable recovery kill
        # only trips once this reaches ``_RECOVERY_ESCALATION_DEBOUNCE_TICKS`` (see ``_run_kill_sync``).
        # Reset to 0 the moment a tick does not escalate on that cause, so it counts CONSECUTIVE ticks.
        self._consecutive_escalation = 0
        # First kill tick (offset-corrected monotonic instant) at which the OPEN-position mark went
        # unavailable in an UNBROKEN run of ``MarkUnavailable`` holds (feed 순단). None whenever the
        # last reducer read succeeded. Drives the HOLD→escalate boundary in ``_run_kill_sync`` (Fix①/S3)
        # — reset to None the moment a reduction succeeds (feed recovered), so the escalate timer only
        # ever measures a CONTINUOUS outage. Kill-tick-only state (kill ticks are reducer-lock
        # serialized), but written under ``_state_lock`` for cross-thread visibility.
        self._mark_unavailable_since: Optional[datetime] = None
        # Consecutive fully-down scan ticks (feed-gap debounce, see ``_observe_scan``). Drives the
        # edge-only ``notify_feed_gap`` operator alert — 대표님 visibility into a market-feed 순단
        # WITHOUT the old per-tick kill spam.
        self._consecutive_feed_down = 0
        self._health_revision = 0
        # Edge-trigger memo for the authority-state log line (observation only — see
        # ``_log_kill_state``). None until the first kill tick observes the authority.
        self._last_kill_state: Optional[tuple] = None

    # -- boot-ready handoff --------------------------------------------------

    def set_boot_ready(self, ready: bool) -> None:
        """Record the reconcile-ready signal (workers.start(allow_new)) for the health build."""
        with self._state_lock:
            self._boot_ready = ready

    # -- blocking-call lifecycle ---------------------------------------------

    async def run_background(self, label: str, call: Callable[..., Any], *args: object) -> Any:
        """Run one non-reducer blocking operation on the owned, tracked executor.

        This is public only for the two worker-group-owned bodies (macro collection and critical
        authority trip). RuntimeTicks' own blocking bodies use the same seam below.
        """

        return await self._run_tracked(self._background_executor, label, call, *args)

    async def _run_reducer(self, label: str, call: Callable[..., Any], *args: object) -> Any:
        return await self._run_tracked(self._reducer_executor, label, call, *args)

    async def _run_tracked(
        self,
        executor: ThreadPoolExecutor,
        label: str,
        call: Callable[..., Any],
        *args: object,
    ) -> Any:
        clean_label = label.strip()
        if not clean_label:
            raise ValueError("blocking operation label must be non-empty")
        timed_call = self._time_blocking_operation(executor, clean_label, call, *args)
        with self._executor_state_lock:
            if not self._executor_admission_open or self._executors_closed:
                raise RuntimeError(
                    f"runtime blocking-operation admission is closed: {clean_label}"
                )
            # Submit while holding the admission lock: begin_shutdown cannot pass between the
            # admission decision and the Future becoming visible in the tracked set.
            future = executor.submit(timed_call)
            self._inflight_blocking[future] = clean_label
        future.add_done_callback(self._retire_blocking_future)
        try:
            return await asyncio.wrap_future(future)
        except asyncio.CancelledError:
            # asyncio cancellation cannot stop an already-running thread. Mark the real Future so
            # a later root exception is logged exactly once instead of disappearing with the
            # cancelled wrapper. The lock resolves callback-vs-cancellation ordering.
            log_now = False
            with self._executor_state_lock:
                if future in self._inflight_blocking:
                    self._detached_blocking.add(future)
                elif future.done():
                    log_now = True
            if log_now:
                self._log_detached_blocking_error(clean_label, future)
            raise

    def _time_blocking_operation(
        self,
        executor: ThreadPoolExecutor,
        label: str,
        call: Callable[..., Any],
        *args: object,
    ) -> Callable[[], Any]:
        """Wrap one blocking body so its queue-wait/run durations are observable.

        Runs entirely in the worker thread; the awaiting tick's result/exception path is
        unchanged (observability only). The WARN survives tick cancellation on purpose — a
        cadence timeout cancels only the asyncio wrapper while the thread keeps running, and
        that overrunning thread is exactly the culprit this log must name (결함 B: 네 레인
        동기 TimeoutError 에서 원인 잡이 무기록이었다).
        """
        if executor is self._reducer_executor:
            pool_name = "reducer"
            wait_warn = _SLOW_REDUCER_WAIT_SECONDS
            run_warn = _SLOW_REDUCER_RUN_SECONDS
        else:
            pool_name = "background"
            wait_warn = _SLOW_BACKGROUND_WAIT_SECONDS
            run_warn = _SLOW_BACKGROUND_RUN_SECONDS
        submitted = time.monotonic()

        def timed_call() -> Any:
            started = time.monotonic()
            try:
                return call(*args)
            finally:
                finished = time.monotonic()
                waited = started - submitted
                ran = finished - started
                if waited >= wait_warn or ran >= run_warn:
                    logger.warning(
                        "slow blocking operation %s on %s pool: queue-wait %.2fs run %.2fs "
                        "(warn at wait>=%.1fs or run>=%.1fs)",
                        label,
                        pool_name,
                        waited,
                        ran,
                        wait_warn,
                        run_warn,
                    )

        return timed_call

    def _retire_blocking_future(self, future: Future[Any]) -> None:
        detached = False
        with self._executor_state_lock:
            label = self._inflight_blocking.pop(future, "blocking-operation")
            if future in self._detached_blocking:
                self._detached_blocking.remove(future)
                detached = True
        if detached:
            self._log_detached_blocking_error(label, future)

    @staticmethod
    def _log_detached_blocking_error(label: str, future: Future[Any]) -> None:
        if future.cancelled():
            return
        try:
            error = future.exception()
        except BaseException as exc:  # defensive: completion callbacks must never fail
            error = exc
        if error is not None:
            logger.error(
                "detached blocking operation failed: %s",
                label,
                exc_info=(type(error), error, error.__traceback__),
            )

    def _retire_scan_operation(self, future: asyncio.Future[Any]) -> None:
        error: Optional[BaseException] = None
        if not future.cancelled():
            try:
                error = future.exception()
            except BaseException as exc:  # defensive: callback must always retire the operation
                error = exc
        with self._executor_state_lock:
            self._inflight_blocking.pop(future, None)
            if self._active_scan_operation is future:
                self._active_scan_operation = None
        if error is not None:
            logger.error(
                "tracked scan operation failed",
                exc_info=(type(error), error, error.__traceback__),
            )

    def _retire_completed_locked(self) -> list[tuple[str, Future[Any]]]:
        """Retire already-finished entries while preserving detached root exceptions."""

        detached_done: list[tuple[str, Future[Any]]] = []
        done = [future for future in self._inflight_blocking if future.done()]
        for future in done:
            label = self._inflight_blocking.pop(future, "blocking-operation")
            if future in self._detached_blocking:
                self._detached_blocking.remove(future)
                detached_done.append((label, future))
        return detached_done

    def begin_shutdown(self) -> None:
        """Atomically deny new blocking work before worker cancellation begins."""

        with self._executor_state_lock:
            self._executor_admission_open = False

    async def wait_for_quiescence(self, timeout_seconds: float) -> None:
        """Wait up to ``timeout_seconds`` for every admitted operation's REAL lifetime."""

        self.begin_shutdown()
        timeout = max(0.0, float(timeout_seconds))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            with self._executor_state_lock:
                # Callbacks normally retire completed work. Filtering here also closes the tiny
                # submit-completed-before-callback-registration race without trusting callback timing.
                detached_done = self._retire_completed_locked()
                labels = tuple(sorted(self._inflight_blocking.values()))
            for label, future in detached_done:
                self._log_detached_blocking_error(label, future)
            if not labels:
                return
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise RuntimeQuiescenceTimeout(timeout, labels)
            await asyncio.sleep(min(0.01, remaining))

    # -- ticks ---------------------------------------------------------------

    async def scan_tick(self, tick: TickContext) -> Any:
        # ScanPipeline itself fans out blocking symbol work on asyncio's default executor. Keep a
        # separately tracked inner task and shield it from CadencedLoop cancellation. A timed-out
        # scan is JOINED by the next request; a second real scan must not overlap it.
        clean_label = f"scan:{tick.tick_id}"
        with self._executor_state_lock:
            if not self._executor_admission_open or self._executors_closed:
                raise RuntimeError(
                    f"runtime blocking-operation admission is closed: {clean_label}"
                )
            operation = self._active_scan_operation
            if operation is None or operation.done():
                operation = asyncio.create_task(
                    self._run_scan_operation(tick), name=f"scan-operation:{tick.tick_id}"
                )
                self._active_scan_operation = operation
                self._inflight_blocking[operation] = clean_label
                operation.add_done_callback(self._retire_scan_operation)
        try:
            return await asyncio.shield(operation)
        finally:
            # Closes the cold-registry boot window on ANY termination — success, exception, or the
            # loop's per-tick timeout cancellation (``CadencedLoop`` wraps the tick in
            # ``asyncio.wait_for``, so a hung scan raises CancelledError in here). That bound is
            # what keeps the window from ever becoming an open-ended kill amnesty: after the first
            # scan tick ends, a reducer failure is a real signal again and trips as before.
            with self._state_lock:
                self._boot_scan_complete = True

    async def _run_scan_operation(self, tick: TickContext) -> Any:
        """Run and observe one real scan lifetime exactly once, independent of outer timeouts."""

        report = await self._scan_pipeline.run_scan(tick)
        self._observe_scan(report)
        return report

    async def watch_tick(self, tick: TickContext) -> None:
        # ONE TIMELINE (R1 게이트⑧, 2026-08-01): watcher 의 cache_age 는
        # ``monotonic_now - received_monotonic`` 인데 received_monotonic 은 주입 transport 의
        # 좌표다. 여기만 host ``time.monotonic()`` 을 직호출하면 리플레이(가상 시계)에서 두
        # 좌표가 분열해 cache_age 가 host 가동시간만큼 폭주 → 모든 트리거가 영구 STALE 로
        # 죽는다(quant 렌즈 F7). 주입 clock 의 페어 읽기로 통일한다 — VirtualClock 은 락으로
        # 원자적, ExchangeClock 은 근사 동시 읽기(무보정 LOCAL monotonic — exchange_clock.py:
        # 259-270)라 라이브 거동은 이전과 동일하다.
        if self._exchange_clock is not None:
            now, monotonic_now = self._exchange_clock.now_with_monotonic()
        else:
            # 조용한 host-monotonic 폴백 금지(2렌즈 합의): 이 분기는 exchange_clock 없이 직접
            # 조립한 하니스에서만 도달하며, 리플레이 조립이라면 F7 을 무증상으로 재현한다 —
            # 침묵 대신 1회 loud 경고로 표면화한다(라이브 bootstrap 은 항상 exchange_clock 주입).
            if not self._warned_host_monotonic:
                self._warned_host_monotonic = True
                logger.warning(
                    "watch_tick monotonic falls back to HOST time.monotonic() — no exchange_clock "
                    "injected; a replay/virtual-clock assembly on this path would silently defer "
                    "every trigger (F7)"
                )
            now = self._wall_now()
            monotonic_now = time.monotonic()
        # LOOKAHEAD GUARD (codex T3 S0, 2026-08-04): ``latest()`` has no watermark bound, and the
        # old order read the snapshots BEFORE the decision clock — a frame whose
        # ``coherent_watermark`` sits ahead of ``now`` (clock skew / replay injection) would hand
        # the trigger a candle that closed in the decision clock's future. Enforce only clause (a)
        # of ``current()``'s contract (watermark <= now, ALWAYS enforced); the 90s age clause stays
        # OUT — watch owns its own staleness handling via the monotonic cache_age pair above.
        snapshots = self._snapshot_registry.latest()
        coherent = {
            symbol: snapshot
            for symbol, snapshot in snapshots.items()
            if snapshot.coherent_watermark <= now
        }
        if len(coherent) != len(snapshots):
            dropped = sorted(set(snapshots) - set(coherent))
            logger.warning(
                "watch_tick dropped %d future-watermark snapshot(s) %s — coherent_watermark ahead "
                "of decision clock %s (lookahead guard; frame retried next tick)",
                len(dropped), dropped, now.isoformat(),
            )
        # LIVE DECISION FRAME (2026-09-05): judge the trigger on where the market IS. Each coherent
        # snapshot is re-anchored on the stream plane's fresh quote mid when one is fresher than the
        # snapshot's own mark (``observe/live_frame.overlay_live_quote`` — closed bars untouched, the
        # frame clock advanced WITH the price so the derived frame is point-in-time honest). The same
        # clause-(a) lookahead guard as above applies to the derived frame. No seam / no fresher
        # quote = the snapshot is judged exactly as before.
        coherent = self._live_frames(coherent, now, monotonic_now)
        await self.run_background("watch", self._run_watch_sync, coherent, now, monotonic_now)

    def _live_frames(
        self,
        snapshots: Mapping[str, Any],
        now: datetime,
        monotonic_now: float,
    ) -> Mapping[str, Any]:
        """Re-anchor each snapshot on its live quote when fresher (fail-soft, observation-censused).

        BASE-FRAME FRESHNESS FIRST (2026-09-05 quant REFUTE S1-1 — the same ordering the manage lane
        uses): the watch lane's only staleness gate downstream is ``watch_leg``'s re-grade of the
        ``mark`` field, and the overlay replaces exactly that field with a <=1s quote. Re-anchoring a
        STALE scan frame would therefore let a leg arm on minutes-old closed bars / regime / level
        anchors behind a fresh price — the "stale-but-VALID mark can never arm new risk" invariant
        (``app/watch.py``) voided through the back door. So a snapshot whose own watermark is older
        than the mark-freshness bound is left as it is (its stale mark then defers in ``watch_leg``
        exactly as before); a fresh quote cannot make a dead REST feed acceptable. A bound that cannot
        be read as a number is treated as "cannot judge" = no overlay (fail-closed, never fail-open).
        """
        source = self._live_quote_source
        reader = None if source is None else getattr(source, "live_quote_mid", None)
        if not callable(reader):
            return snapshots
        bound = getattr(self._mark_freshness_policy, "max_transport_age_seconds", None)
        if (
            isinstance(bound, bool)
            or not isinstance(bound, (int, float))
            or not math.isfinite(bound)
            or bound <= 0.0
        ):
            return snapshots
        overlaid = dict(snapshots)
        live_count = 0
        basis_bps: list[float] = []
        for symbol, snapshot in snapshots.items():
            if (now - snapshot.coherent_watermark).total_seconds() > bound:
                continue  # stale scan frame: judged (and deferred) on its own stale mark, as before
            try:
                reading = reader(symbol)
                live = overlay_live_quote(snapshot, reading, monotonic_now=monotonic_now)
            except Exception:  # noqa: BLE001 — an observation plane never aborts the watch tick
                logger.warning("live frame overlay failed symbol=%s", symbol, exc_info=True)
                continue
            if live is None or live.coherent_watermark > now:
                continue
            overlaid[symbol] = live
            live_count += 1
            # Basis census (measurement, never an input): |quote mid / scan mark - 1| in bps. The two
            # price definitions' actual distance on this venue was asserted, not measured, before this
            # line existed (quant REFUTE U-1) — this is the cheapest honest measurement of it.
            base_mark = snapshot.fields.get(MARK_FIELD)
            try:
                scan_mark = float(base_mark.value) if base_mark is not None else 0.0
                live_mark = float(live.fields[MARK_FIELD].value)
                if scan_mark > 0.0 and math.isfinite(live_mark):
                    basis_bps.append(abs(live_mark / scan_mark - 1.0) * 10_000.0)
            except (TypeError, ValueError, KeyError):
                pass
        census = self._live_frame_census
        census[0] += live_count
        census[1] += len(snapshots)
        self._live_frame_basis_bps.extend(basis_bps)
        last = self._live_frame_census_logged_monotonic
        if last is None:
            self._live_frame_census_logged_monotonic = monotonic_now
        elif monotonic_now - last >= _LIVE_FRAME_CENSUS_INTERVAL_SECONDS:
            samples = sorted(self._live_frame_basis_bps)
            median_bps = samples[len(samples) // 2] if samples else float("nan")
            logger.info(
                "watch live frames: %d/%d symbol-ticks judged on the stream quote "
                "(last %.0fs; the rest on the scan mark) | quote-vs-mark median %.2f bps over %d",
                census[0], census[1], monotonic_now - last, median_bps, len(samples),
            )
            census[0] = census[1] = 0
            self._live_frame_basis_bps.clear()
            self._live_frame_census_logged_monotonic = monotonic_now
        if live_count == 0:
            return snapshots  # byte-identical mapping object when nothing was re-anchored
        return MappingProxyType(overlaid)

    async def entry_tick(self, tick: TickContext) -> None:
        async with self._reducer_guard():
            now = self._monotonic_now()
            report = await self._run_reducer("entry", self._entry_pipeline.run_once, now)
        # deep-review S2 (2026-08-04): per-intent 격리가 오류를 리포트에 담는데 리포트를 버리면
        # 실패가 100% 침묵한다(watch 레인 :544 와 동일 클래스). 거동 불변 — 표면화만.
        errors = getattr(report, "intent_errors", ()) or ()
        if errors:
            logger.warning(
                "entry tick: %d intent(s) errored (intents stay durable, retried next tick): %s",
                len(errors), "; ".join(str(e) for e in list(errors)[:5]),
            )

    async def exit_tick(self, tick: TickContext) -> None:
        # Reducer-serialized like entry/kill: the exit tick MUTATES effects (records the
        # protective-close batch, closing a position and settling the shadow account), so it
        # shares the same _reducer_lock + single reducer executor. That keeps it off any
        # concurrent path with the entry tick (they share the effect-outbox fencing lease, so
        # an overlap would stale one fence) and keeps the reducer's checkpoint watermark
        # nondecreasing under the one monotonic clock.
        async with self._reducer_guard():
            now = self._monotonic_now()
            report = await self._run_reducer("exit", self._exit_pipeline.run_once, now)
        # safety S2-1 (2026-07-27): per-position isolation inside the pipeline swallows close
        # failures into the report — discarding it here made a permanently un-closeable position
        # (e.g. a mis-injected economics value, a store contract trip) INVISIBLE while its
        # protective close silently stalled every tick. Surface loudly; the reap is unchanged.
        if report.position_errors:
            logger.warning(
                "exit tick: %d protective close(s) errored (positions stay open, retried "
                "next tick): %s",
                len(report.position_errors),
                "; ".join(f"{coid}: {err}" for coid, err in report.position_errors[:5]),
            )
        # Gap back-fill defer (2026-07-27): a position whose observation hole could not be proven
        # this tick is POSTPONED, not errored — surfaced here so a persistently deferring position
        # (venue data hole, endpoint down past the back-off) is operator-visible, the same
        # visibility lesson as the error reap above.
        if report.deferred:
            logger.warning(
                "exit tick: %d protective close(s) deferred (observation gap unproven — "
                "back-filling/backing off, retried next tick)",
                report.deferred,
            )

    async def manage_tick(self, tick: TickContext) -> None:
        # The 08 hard-fact judgment lane (slice 42h). Reducer-serialized on the SAME
        # _reducer_lock + single executor as entry/exit: it MUTATES effects (supersedes brackets,
        # records reduce fills, re-arms protection) and shares the effect-outbox fencing lease, so
        # it must never overlap them. Exit and manage never run concurrently (shared guard); when
        # both fire in a cycle the bracket-trigger close (exit) is the mechanical safety floor and
        # is intended to settle first, but the safety does NOT depend on cross-loop ordering — a
        # closed position is excluded by read_open_protective_positions and the claim-time residual
        # bound denies any stale reduce (double-close guard), so either order is safe.
        async with self._reducer_guard():
            now = self._monotonic_now()
            report = await self._run_reducer("manage", self._manage_pipeline.run_once, now)
        # deep-review S2: per-position 격리 오류의 침묵 폐기 봉합(위 entry 레인과 동일).
        errors = getattr(report, "errors", ()) or getattr(report, "position_errors", ()) or ()
        if errors:
            logger.warning(
                "manage tick: %d position(s) errored (positions stay protected, retried next "
                "tick): %s", len(errors), "; ".join(str(e) for e in list(errors)[:5]),
            )

    async def kill_tick(self, tick: TickContext) -> None:
        # ORDERING GATE (cold-registry boot window). The mark registry is in-memory and therefore
        # EMPTY on every restart, while the kill and scan loops are armed to fire at the same
        # instant. If a position is open, the reducer's ``_mark`` then raises
        # ``mark snapshot unavailable`` purely because no scan has published yet, and this tick
        # trips ``reducer:unavailable`` — a live restart artefact (2026-07-21 log: ``runtime phase
        # -> running`` -> ``authority[reducer read failed]`` -> ``mark snapshot unavailable for
        # BNBUSDT`` -> only THEN ``scan[scan:1]``), one bogus kill + one bogus 대표님 alert per
        # restart. The fix is ordering, not tolerance: while the registry has published NOTHING and
        # the first scan tick has not finished, the reducer is not consulted at all, so nothing is
        # judged against a mark that does not exist. Every closer is one-way and a hard skip budget
        # (``_MAX_COLD_REGISTRY_SKIPS``) bounds the window locally even if the scan loop never runs,
        # so this can only ever suppress the first few ticks of a process: after that the reducer is
        # read exactly as before and a genuine failure trips (a real signal, including the financial
        # axes). Skipping is strictly safer than tolerating — no reduction is read, so no
        # release/clear happens either and a kill latched BEFORE the restart survives untouched.
        if self._in_cold_registry_boot_window():
            logger.info(
                "kill tick %s skipped: snapshot registry still cold (pre-first-scan boot window)",
                tick.tick_id,
            )
            return
        async with self._reducer_guard():
            now = self._monotonic_now()
            await self._run_reducer("kill", self._run_kill_sync, now)

    def _in_cold_registry_boot_window(self) -> bool:
        """True only while NO mark has ever been published AND no scan tick has finished.

        Three one-way closers, ANY of which ends the window permanently: the first finished scan
        tick, the first published mark, and the ``_MAX_COLD_REGISTRY_SKIPS`` budget. The first two
        are the natural conditions; the third is the unconditional local bound that does not depend
        on the scan loop ever running (a scan worker dead before its first completed tick must not
        buy an open-ended kill amnesty). So this is not a state the runtime can re-enter and it
        cannot mask a later failure: a mid-session registry that goes stale (marks published, then
        aged out) is NOT this state — it fails closed through the reducer exactly as before.

        Called on the event loop before the reducer executor hand-off; the lock is defensive.
        """
        with self._state_lock:
            if self._boot_scan_complete:
                return False
            if self._cold_registry_skips >= _MAX_COLD_REGISTRY_SKIPS:
                return False
            if self._snapshot_registry.latest():
                return False
            self._cold_registry_skips += 1
            return True

    def close(self) -> None:
        """Release owned executors after the caller has proved quiescence.

        Never joins here: AppWorkerGroup applies the single bounded shutdown deadline first.
        A direct/replay caller must have no in-flight work; otherwise closing would recreate the
        store-use-after-close seam this lifecycle contract exists to eliminate.
        """

        self.begin_shutdown()
        with self._executor_state_lock:
            detached_done = self._retire_completed_locked()
            labels = tuple(sorted(self._inflight_blocking.values()))
            if labels:
                raise RuntimeError(
                    "cannot close RuntimeTicks while blocking operations are running: "
                    + ", ".join(labels)
                )
            if self._executors_closed:
                return
            self._executors_closed = True
        for label, future in detached_done:
            self._log_detached_blocking_error(label, future)
        self._background_executor.shutdown(wait=False, cancel_futures=True)
        self._reducer_executor.shutdown(wait=False, cancel_futures=True)

    def _reducer_guard(self) -> asyncio.Lock:
        # Lazy single-loop lock (Python 3.9): the first entry/kill tick creates it inside the
        # running loop. Both callers run on the event-loop thread, so the create-if-None has no
        # await between check and set — no race.
        if self._reducer_lock is None:
            self._reducer_lock = asyncio.Lock()
        return self._reducer_lock

    async def clock_tick(self, tick: TickContext) -> None:
        """Re-measure the exchange clock offset (network I/O -> executor, never the loop).

        ``refresh`` never raises; a failure keeps the last good offset. When no exchange
        clock was injected this is a no-op, so a runtime built with a fake transport keeps
        the raw local clock exactly as before.
        """
        if self._exchange_clock is None:
            return
        await self.run_background("clock", self._exchange_clock.refresh)

    async def calibration_tick(self, tick: TickContext) -> None:
        now = self._wall_now()
        await self.run_background("calibration", self._run_calibration_sync, now)

    async def passive_tape_tick(self, tick: TickContext) -> None:
        """working maker 주문의 aggTrades tape 를 전진시킨다 (maker E collector lane).

        No-op when the collector is unwired (직접 조립 하니스). REST GET 이 있으므로 executor
        로 내리고(clock/calibration 패턴), **reducer 락을 잡지 않는다** — 이 lane 은 passive
        큐 상태 축만 CAS 로 만지며 체결 사실 기록(record_execution)은 entry lane 소유다.
        working 주문과 미완료 MODEL 비용 측정을 같은 수집 예산으로 처리한다. 결정 시계는 다른 레인과
        동일한 exchange-보정 벽시계(_wall_now) — accepted_at/deadline 과 한 타임라인.
        """
        collector = self._passive_tape_collector
        if collector is None:
            return
        now = self._wall_now()
        report = await self.run_background(
            "passive_tape", collector.collect_once, now, tick.deadline_monotonic
        )
        if report.deadline_deferred:
            logger.warning(
                "passive tape tick: request budget deferred %d order(s); round-robin "
                "cursor will resume next tick",
                report.deadline_deferred,
            )
        if report.overlap_skipped:
            logger.error(
                "passive tape tick: prior executor call still running; overlapping fetch "
                "was blocked"
            )
            # CadencedLoop resets its consecutive-failure counter on a normal return. A
            # predecessor that outlived its timeout is therefore a failed critical tick,
            # not healthy work: propagate failure so a permanently stuck transport reaches
            # the loop's bounded escalation instead of being masked by endless skips.
            raise RuntimeError("passive tape collector predecessor is still running")
        if report.errors:
            logger.warning(
                "passive tape tick: %d order(s) errored (rows stay durable, retried next "
                "tick): %s",
                len(report.errors),
                "; ".join(f"{coid}: {err}" for coid, err in report.errors[:5]),
            )
        if report.conflicts:
            logger.error(
                "passive tape tick: %d coverage conflict(s) frozen — same-symbol risk "
                "increases are blocked until resolved",
                report.conflicts,
            )
        if report.measurement_completed or report.measurement_unmeasured:
            logger.info(
                "passive MODEL cost measurement: completed=%d unmeasured=%d pending_polled=%d",
                report.measurement_completed, report.measurement_unmeasured,
                report.polled_measurements,
            )
        if report.measurement_errors:
            logger.warning(
                "passive MODEL cost measurement unavailable: %s",
                "; ".join(f"{root}: {err}" for root, err in report.measurement_errors[:5]),
            )

    async def exit_review_tick(self, tick: TickContext) -> None:
        """Review every closed, markout-mature position into an immutable exit-regret verdict.

        Record-only (post-hoc trade self-critique). No-op when the plane is unwired. Runs off the loop
        thread like calibration; the reviewer is fully fail-soft internally, so a review fault surfaces
        as a (non-escalating) failed tick, never a trading effect.
        """
        if (
            self._exit_review_store is None
            or self._exit_review_decision_reader is None
            or self._exit_review_mark_reader is None
        ):
            return
        now = self._wall_now()
        await self.run_background("exit_review", self._run_exit_review_sync, now)

    async def candle_backfill_tick(self, tick: TickContext) -> None:
        """캔들 이력을 보관 목표까지 **예산만큼** 과거로 채운다 (U9-b1 백필 lane).

        미배선이면 no-op(exit_review/graduation 과 동일 계약). 블로킹 공개 GET 이 있으므로
        clock/calibration 과 같이 executor 로 내린다 — **스캔/워치/매니지 틱 안에서는 절대
        돌지 않는다**(그 틱 예산 40/4/4s 를 한 페이지도 잡아먹지 않는 것이 이 lane 의 존재
        이유다). 러너가 내부에서 쌍별로 fail-soft 이므로 예외는 비-critical 실패 틱으로만
        보이고 매매에 영향이 없다.
        """
        if self._candle_backfill_runner is None:
            return
        now = self._wall_now()
        await self.run_background("candle_backfill", self._run_candle_backfill_sync, now)

    async def graduation_proof_tick(self, tick: TickContext) -> None:
        """Compute the record-only graduation proof for every cell and persist the proposals.

        Record-only (auto-adjust slice 1). No-op when the proposals store is unwired. Runs off the loop
        thread like calibration; the runner is READ-ONLY on the calibration store (no transition is
        committed) and the recorder is fail-soft per candidate, so a proof fault surfaces as a
        (non-escalating) failed tick, never a trading effect. Nothing here changes the entry/sizing edge
        — ``lookup`` still returns the ungraduated bootstrap edge until a SEPARATE, approval-gated slice
        applies a transition.
        """
        if self._graduation_proposal_store is None:
            return
        now = self._wall_now()
        await self.run_background("graduation_proof", self._run_graduation_proof_sync, now)

    # -- sync tick bodies (executor-bridged) ---------------------------------

    def _run_watch_sync(
        self,
        snapshots: Mapping[str, object],
        now: datetime,
        monotonic_now: float,
    ) -> None:
        # A scenario with a live shadow position must survive the TTL reaper: 08 manage (and
        # this slice's exit lane's reconstruction of the scenario's SL/TP) reads the live
        # scenario while the position is open. The set is a read-only effect-store query (a
        # closing position that races this read merely stays protected one extra tick).
        protected_scenario_ids = self._effect_store.open_position_scenario_ids()
        report = run_scenario_watch_tick(
            self._scenario_store,
            snapshots,
            self._trigger_evaluators,
            self._invalidation_evaluators,
            now=now,
            monotonic_now=monotonic_now,
            mark_freshness_policy=self._mark_freshness_policy,
            opportunity_gate=self._opportunity_gate,
            protected_scenario_ids=protected_scenario_ids,
            quarter_cooloff_seconds=self._quarter_cooloff_seconds,
            closed_candle_source=self._closed_candle_source,
            decision_clock=(
                self._exchange_clock.now_with_monotonic
                if self._exchange_clock is not None else None
            ),
        )
        # safety S1 (2026-08-01): the per-leg isolation inside the watch tick swallows evaluator
        # exceptions into the report — discarding it made a leg that throws EVERY tick invisible
        # (the "5/8 blueprints died as market-quiet" silence class). Mirror the exit lane's
        # visibility reap (safety S2-1, 2026-07-27): surface loudly, behaviour unchanged.
        cooloff_defers = (report.defer_codes or {}).get("quarter_boundary_cooloff", 0)
        if cooloff_defers:
            # deep-review S3 (2026-08-04): '쿨오프 때문에 안 들어감'이 로그에 흔적을 남겨야
            # '셋업 없음'과 사후 구분된다. INFO 1줄 — 경계당 최대 2~3회(5s 틱 × 10s 창).
            logger.info("watch tick: %d emission(s) held by quarter-boundary cooloff", cooloff_defers)
        # 2026-09-06: every OTHER held verdict was invisible here (only the cooloff code was
        # logged) — the opportunity gate held the book's only armed leg for 3.5h with no trace.
        self._record_watch_dispositions(report, now, monotonic_now)
        if report.leg_errors:
            logger.warning(
                "watch tick: %d leg evaluation(s) errored (legs stay armed, retried next "
                "tick): %s",
                len(report.leg_errors),
                "; ".join(
                    f"{scenario_id}/{leg_id}: {err}"
                    for scenario_id, leg_id, err in report.leg_errors[:5]
                ),
            )

    def _record_watch_dispositions(self, report, now: datetime, monotonic_now: float) -> None:
        """Persist this tick's held verdicts and log a 60s census of opportunity-gate holds.

        Observation only. The durable write is fail-soft (latched WARNING, retried next tick);
        the INFO census runs on the same 60s cadence as the live-frame census so a symbol that is
        starving at the gate is visible in the log within a minute, not only in the daily report.
        """
        defers = tuple(getattr(report, "leg_dispositions", ()) or ())
        for item in defers:
            if item.stage == STAGE_GATE:
                self._gate_hold_census[item.code] = self._gate_hold_census.get(item.code, 0) + 1
        last = self._gate_hold_census_logged_monotonic
        if last is None:
            self._gate_hold_census_logged_monotonic = monotonic_now
        elif monotonic_now - last >= _LIVE_FRAME_CENSUS_INTERVAL_SECONDS:
            if self._gate_hold_census:
                logger.info(
                    "watch tick: intent verdict(s) held by the opportunity gate (last %.0fs): %s",
                    monotonic_now - last,
                    ", ".join(
                        f"{code}={count}"
                        for code, count in sorted(self._gate_hold_census.items())
                    ),
                )
                self._gate_hold_census.clear()
            self._gate_hold_census_logged_monotonic = monotonic_now
        store = self._watch_disposition_store
        if store is None or not defers:
            return
        try:
            store.record_tick(now, defers)
        except Exception as exc:  # noqa: BLE001 — an evidence sink never breaks the watch tick
            if not self._warned_watch_disposition_store:
                self._warned_watch_disposition_store = True
                logger.warning(
                    "watch disposition census write failed — 05 census degraded until the next "
                    "successful write (%s: %s)",
                    type(exc).__name__,
                    exc,
                )
            return
        self._warned_watch_disposition_store = False

    def _run_calibration_sync(self, now: datetime) -> None:
        # Fold completed shadow-fill positions into cell statistics. 졸업 루프 완결(2026-08-05):
        # 이 fold 는 ARMED 셀의 proof 유지·자동 강등까지 수행한다(calibration.
        # _maintain_armed_proof). 승격은 여기가 아니라 데스크 승인 경로
        # (apply_graduation_approval — 전 게이트 서버 재계산)뿐이므로, 비승인 셀은 이
        # tick 이 아무리 돌아도 ungraduated 로 남는다(fail-closed 불변).
        self._calibration_store.refresh_from_shadow_fills(
            self._shadow_fill_reader, as_of=now
        )
        # Outbox hygiene (2026-07-21): retire the outbox rows of protective orders that already
        # resolved (canceled/superseded or filled). Nothing else ever moves them off READY, so they
        # accumulated unboundedly (258 live). STATE-ONLY on already-terminal projections — no
        # position/fill/equity write — and fail-soft: a sweep fault must never abort the calibration
        # tick's real work, so it is isolated here rather than allowed to escalate a maintenance
        # chore into a failed tick.
        try:
            swept = self._effect_store.terminalize_settled_orders()
            if swept:
                logger.info("outbox sweep: terminalized %d settled order rows", swept)
        except Exception:  # noqa: BLE001 — maintenance only, never a trading effect
            logger.debug("outbox settled-order sweep failed", exc_info=True)
        try:
            swept = self._effect_store.terminalize_orphaned_management_exits()
            if swept:
                logger.info(
                    "outbox sweep: terminalized %d position-absent REDUCE rows", swept
                )
        except Exception:  # noqa: BLE001 — maintenance only, claim-time residual gate remains
            logger.warning("orphan REDUCE sweep failed", exc_info=True)
        # Layer-0 scenario hygiene (2026-07-25): reap scenarios that can no longer produce a NEW
        # entry and hold no live position. The clock reaper (``reap_expired``, run in the watch tick)
        # cannot touch a no-clock-expiry setup (year-9999 sentinel), and a leg that emitted its intent
        # / expired / invalidated freezes non-watchable while its ``scenarios`` row stays
        # status='active' forever — so those rows accumulated without bound (26k live-measured). This
        # state-based sweep removes them. The protect-set is the SAME live-position query the watch
        # reaper and manage join use (one SSOT), read fresh here. Fail-soft and isolated for the same
        # reason as the outbox sweep above: a hygiene fault must never abort the calibration tick.
        try:
            reaped = self._scenario_store.reap_dead_scenarios(
                now,
                protected_scenario_ids=self._effect_store.open_position_scenario_ids(),
                max_delete=_DEAD_SCENARIO_REAP_MAX_PER_TICK,
            )
            if reaped:
                # reaped == cap ⇒ a backlog is still draining (the one-time accumulation was not
                # pre-cleared by scripts/ops/prune_dead_scenarios.py); it drains further next tick.
                if reaped >= _DEAD_SCENARIO_REAP_MAX_PER_TICK:
                    logger.info(
                        "scenario sweep: reaped %d dead scenario rows (per-tick cap hit; "
                        "backlog still draining — run scripts/ops/prune_dead_scenarios.py to clear "
                        "it in one pass)",
                        reaped,
                    )
                else:
                    logger.info("scenario sweep: reaped %d dead scenario rows", reaped)
        except Exception:  # noqa: BLE001 — maintenance only, never a trading effect
            # WARNING (not debug): a persistently-failing sweep silently lets the scenarios table
            # regrow to the unbounded state this reaper exists to prevent — that must be visible at
            # prod log levels, unlike the settled-order sweep above (whose failure is self-healing).
            logger.warning("dead-scenario sweep failed", exc_info=True)
        # U6 hypothesis-journal hygiene: ``record_hypotheses`` appends a row per symbol on every set
        # change and nothing ever deleted one — the same unbounded shape as the dead-scenario
        # accumulation above. The reaper keeps the newest row per symbol at ANY age (that row is the
        # runtime's live episode state and the next write's CAS baseline) and trims only history
        # past retention. Same isolation and the same WARNING rationale as the sweep above.
        try:
            reaped = self._scenario_store.reap_hypothesis_sets(now)
            if reaped:
                logger.info("hypothesis journal sweep: reaped %d superseded set rows", reaped)
        except Exception:  # noqa: BLE001 — maintenance only, never a trading effect
            logger.warning("hypothesis journal sweep failed", exc_info=True)
        # S7 SignalFlow hygiene (설계 §8.3-5): drop arrivals past their window expiry and any left by a
        # position that is no longer open. The state-based half already runs inside the full-close
        # transaction, so this is the clock half + the crash-window backstop — together they bound the
        # table by the OPEN position set. Same isolation and the same WARNING rationale as the
        # dead-scenario sweep above: an observation plane whose reaper silently stops running is exactly
        # the 2026-07-25 accumulation stall.
        try:
            reaped = self._effect_store.reap_signal_arrivals(now)
            if reaped:
                logger.info("signal-flow sweep: reaped %d arrival rows", reaped)
        except Exception:  # noqa: BLE001 — maintenance only, never a trading effect
            logger.warning("signal-arrival sweep failed", exc_info=True)

    def _run_exit_review_sync(self, now: datetime) -> None:
        # Post-hoc: fold every closed, markout-mature, not-yet-reviewed position into a durable
        # exit-regret verdict. The reviewer isolates each position (fail-soft) and writes ONLY the
        # dedicated exit_reviews plane — never any decision/trading state (lookahead firewall).
        self._exit_review_store.review_matured_positions(
            fill_reader=self._shadow_fill_reader,
            cash_path_reader=self._effect_store,
            decision_reader=self._exit_review_decision_reader,
            mark_reader=self._exit_review_mark_reader,
            now=now,
            # P2-KX: joins each closed position to the kill-exit valuation(s) it met while open.
            kill_reader=self._exit_review_kill_reader,
        )

    def _run_graduation_proof_sync(self, now: datetime) -> None:
        # Record-only: the calibration store's proof runner is READ-ONLY (it writes NO
        # calibration_monotonicity / calibration_transitions row — writing one would let the next
        # calibration tick silently ARM the cell), so this can never change the live edge. Its
        # candidates are persisted ONLY to the proposals plane (the dashboard approval-queue source).
        candidates = self._calibration_store.evaluate_graduation_candidates(as_of=now)
        self._graduation_proposal_store.record_candidates(candidates, now=now)

    def _run_candle_backfill_sync(self, now: datetime) -> None:
        """예산 한 몫만 쓰고 커서를 남긴다 — 러너가 요청 회계·프루닝·쌍별 격리를 소유한다."""
        reports = self._candle_backfill_runner.run_once(now)
        for report in reports:
            if report.requests:
                logger.info(
                    "candle backfill symbol=%s tf=%s stored=%d requests=%d complete=%s floor=%s",
                    report.symbol, report.timeframe.value, report.stored_bars,
                    report.requests, report.complete, report.floor_open_ms,
                )

    def _run_kill_sync(self, now: datetime) -> None:
        try:
            # KILL-PATH read: mark an OPEN position's equity/drawdown against a LAST-GOOD mark up to
            # ``DEFAULT_MARK_HOLD_MAX_AGE_SECONDS`` old (Fix②), so a transient feed gap keeps the
            # financial kill axes LIVE instead of immediately failing closed at the 90s entry bound.
            # The ENTRY path (``portfolio_store.current`` from the entry tick) does NOT pass this and
            # keeps the 90s freshness/lookahead contract. When even the wide bound is exceeded the
            # read raises ``MarkUnavailable`` and the HOLD/escalate handler below owns it.
            reduction = self._portfolio_store.current_reduction(
                now, mark_hold_max_age_seconds=DEFAULT_MARK_HOLD_MAX_AGE_SECONDS
            )
        except MarkUnavailable:
            # FEED-TRANSIENT (data-feed 순단), NOT an integrity loss: an OPEN position cannot be
            # marked this tick because no fresh coherent mark exists (fapi outage / stale-beyond-bound
            # frame). This is categorically distinct from the ``except Exception`` below — which is a
            # shadow account/store/owner read FAILURE (a real integrity loss that must fail closed to
            # a durable kill). Here we HOLD instead: new entries independently fail closed (the entry
            # tick's own ``portfolio_port.current(now)`` raises this SAME ``MarkUnavailable`` per
            # intent — entry_execution isolates it and never fills), so NOT tripping a durable kill is
            # safe and stops the routine-순단 kill-flap + 대표님 paging that the 90s frame-freshness
            # bound produced (2026-07-21: fapi 순단 -> ``reducer:unavailable`` re-trip every tick +
            # restart-trap). We do NOT ``clear_if_reason`` — no healthy observation was made — so a
            # kill latched before this survives untouched. Escalate to the durable kill ONLY once the
            # outage is SUSTAINED past ``_MARK_UNAVAILABLE_ESCALATION_SECONDS`` (an open position blind
            # to equity/drawdown for minutes IS a real risk).
            with self._state_lock:
                self._consecutive_healthy = 0
                # No escalation OBSERVATION this tick (the reducer read did not complete), so break the
                # recovery-escalation run exactly as the failure path below does.
                self._consecutive_escalation = 0
                if self._mark_unavailable_since is None:
                    self._mark_unavailable_since = now
                outage_seconds = (now - self._mark_unavailable_since).total_seconds()
            if outage_seconds >= _MARK_UNAVAILABLE_ESCALATION_SECONDS:
                tripped = self._authority.trip_if_clear(
                    REDUCER_UNAVAILABLE_REASON, now=now
                )
                self._observe_kill(tripped)
                self._log_kill_state(tripped, "reducer mark unavailable (sustained)")
                logger.warning(
                    "kill tick: open-position mark unavailable for %.0fs (>= %.0fs sustained) "
                    "-> escalated to durable kill on '%s'",
                    outage_seconds,
                    _MARK_UNAVAILABLE_ESCALATION_SECONDS,
                    REDUCER_UNAVAILABLE_REASON,
                )
            else:
                logger.info(
                    "kill tick: open-position mark unavailable (feed 순단, %.0fs < %.0fs) -> HOLD "
                    "(entries fail closed independently; durable kill NOT tripped, no alert)",
                    outage_seconds,
                    _MARK_UNAVAILABLE_ESCALATION_SECONDS,
                )
            return
        except Exception:
            # The portfolio reduction (durable account read) is unavailable: block new entries
            # fail-closed and surface the failure (retried next tick). The entry claim's own
            # fail-closed authority read also blocks entries while the store is unreadable.
            with self._state_lock:
                self._consecutive_healthy = 0
            # This tick carries NO escalation observation (the reducer read failed), so break the
            # consecutive run rather than let a stale count carry across the gap — the reducer axis
            # already fails closed below, so requiring a fresh consecutive run afterward is safe.
            self._consecutive_escalation = 0
            # Stamp with the tick's exchange-timeline instant (not a raw local clock) so
            # ``kill_tripped_at`` and the frame watermark stay on ONE timeline — see
            # ``KillProducer.evaluate_and_apply``.
            tripped = self._authority.trip_if_clear(
                REDUCER_UNAVAILABLE_REASON, now=now
            )
            self._observe_kill(tripped)
            self._log_kill_state(tripped, "reducer read failed")
            logger.warning(
                "kill tick: portfolio reduction unavailable -> entries killed on '%s'",
                REDUCER_UNAVAILABLE_REASON,
                exc_info=True,
            )
            raise

        # FEED RECOVERED: the durable portfolio read just SUCCEEDED, so the open position is markable
        # again — reset the ``MarkUnavailable`` outage timer so the HOLD→escalate boundary only ever
        # measures a CONTINUOUS gap (a later, separate outage restarts the clock). Reset BEFORE the
        # symmetric release below so an escalated ``reducer:unavailable`` kill is both cleared (there)
        # and disarmed (here) on the same recovering tick.
        with self._state_lock:
            self._mark_unavailable_since = None

        # SYMMETRIC RELEASE (the trip above is only half a control loop). The durable portfolio
        # read just SUCCEEDED, which IS the observation that the ``reducer:unavailable`` condition
        # is resolved — so release that axis here, at the one site that can witness the resolution.
        # This is not an unconditional open: ``clear_if_reason`` releases ONLY a kill whose reason
        # is owned by the ``reducer:`` namespace (a financial/manual/recovery/worker kill is left
        # exactly as it is), it is a no-op when no reducer kill is active, and it refuses
        # fail-closed while the store is still pre-publish. Ordered BEFORE
        # ``run_kill_producers`` deliberately — the same reason the recovery bridge runs before the
        # metric policy (kill.py ``run_kill_producers`` docstring): a still-breaching financial
        # condition that was masked while the reducer reason held the metric slot must re-trip in
        # THIS tick, before any entry claim can observe the cleared flag.
        self._authority.clear_if_reason(REDUCER_KILL_REASON_PREFIX)

        snapshot = reduction.snapshot
        protection_debt = snapshot.protection_debt_quantity
        with self._state_lock:
            market_health = self._market_health
            boot_ready = self._boot_ready
        rate_budget = self._rate_budget(now)
        coherent_watermark = self._coherent_watermark(now)
        self._health_revision += 1

        def _build(samples: int):
            return build_health_snapshot(
                revision=self._health_revision,
                as_of=now,
                coherent_watermark=coherent_watermark,
                market_data_health=market_health,
                market_baseline_ready=boot_ready,
                account_known=True,
                store_healthy=True,
                reconcile_complete=boot_ready,
                protection_debt_quantity=protection_debt,
                owner_fenced=True,
                rate_budget_available=rate_budget,
                consecutive_healthy_samples=samples,
            )

        # Single SSOT for "healthy": probe with the sample gate forced satisfied so the run
        # counter is driven off HealthSnapshot.ready itself (no hand-duplicated flag AND).
        base_ok = _build(3).ready
        if base_ok:
            self._consecutive_healthy += 1
        else:
            self._consecutive_healthy = 0
        health = _build(self._consecutive_healthy)

        decision = decide_recovery(
            health,
            has_open_position=bool(snapshot.positions),
            kill_entries=snapshot.kill_entries,
        )
        # TRIP-SIDE HYSTERESIS (2026-07-21 recovery-kill flap root fix). The recovery bridge would
        # trip on a FAILED state or an ESCALATE action. Classify the cause: a FAILED recovery state or
        # a genuine effect-truth loss (account/store/owner) is a fail-closed condition that must trip
        # IMMEDIATELY and is never debounced; a PROTECTIVE_ONLY escalation whose sole driver is a
        # transient ``protection_debt`` (effect-truth known) is debounced so a mark momentarily
        # touching a stop cannot flap the durable, epoch-bumping, alerting kill. Confirmation requires
        # the debounce-eligible escalation to persist ``_RECOVERY_ESCALATION_DEBOUNCE_TICKS``
        # consecutive kill ticks (symmetric to the 3-sample clear gate). A still-active recovery kill
        # is NEITHER tripped nor cleared while unconfirmed (apply_recovery_kill returns early), so this
        # only suppresses the durable TRIP of a not-yet-sustained transient — never a clear, never the
        # financial/reducer axes, never an exit.
        escalates = (
            decision.state is RecoveryState.FAILED
            or RecoveryAction.ESCALATE in decision.actions
        )
        immediate_escalation = decision.state is RecoveryState.FAILED or not (
            health.account_known and health.store_healthy and health.owner_fenced
        )
        if escalates and not immediate_escalation:
            self._consecutive_escalation += 1
        else:
            self._consecutive_escalation = 0
        escalation_confirmed = (
            immediate_escalation
            or self._consecutive_escalation >= _RECOVERY_ESCALATION_DEBOUNCE_TICKS
        )
        after = run_kill_producers(
            self._authority,
            decision=decision,
            health_ready=health.ready,
            facts=reduction.kill_facts,
            limits=self._limits,
            tuning=self._kill_tuning,
            escalation_confirmed=escalation_confirmed,
        )
        # Observation-only: alert on a kill trip/clear transition (never gates the kill; the
        # authority mutation above already happened). Fail-soft inside the notifier.
        self._observe_kill(after)
        self._log_kill_state(after, "kill tick")

    def _observe_kill(self, snapshot) -> None:
        if self._notifier is not None:
            self._notifier.observe_kill_state(snapshot)

    def _log_kill_state(self, snapshot, context: str) -> None:
        """Log the entry-authority state on CHANGE only (observability, never a gate).

        The kill flag is the single most common reason the pipeline produces nothing, and it was
        previously invisible outside the durable store — a 19h latch had to be diagnosed by DB
        forensics because the log carried no authority line at all. Edge-triggered on the
        (flag, metric reason, manual reason, epoch) tuple so a persistent kill costs ONE line, not
        one per tick. Pure observation: no decision reads this, and any failure here is swallowed
        so logging can never break the safety-critical kill lane.
        """
        try:
            state = (
                bool(snapshot.kill_entries),
                snapshot.kill_reason,
                snapshot.manual_reason,
                snapshot.kill_epoch,
            )
            with self._state_lock:
                if state == self._last_kill_state:
                    return
                self._last_kill_state = state
            logger.info(
                "authority[%s]: kill_entries=%s metric_reason=%r manual_reason=%r epoch=%d",
                context,
                state[0],
                state[1],
                state[2],
                state[3],
            )
        except Exception:  # observation must never break the kill lane
            logger.debug("kill-state logging failed", exc_info=True)

    # -- scan signal folding -------------------------------------------------

    def _observe_scan(self, report) -> None:
        market_health = self._aggregate_market_health(report)
        cooldown = any(
            outcome.error is not None
            and outcome.error.startswith("cooldown_exhausted")
            for outcome in report.outcomes
        )
        # Feed-gap edge detection (operator visibility into a market-data 순단). A WHOLE-universe
        # outage (every scanned symbol failed) sustained past ``_FEED_GAP_DOWN_TICKS`` fires ONE
        # "feed down" alert; a clearly-recovered tick (nothing failed) fires ONE "back" alert. A
        # partial degrade (some symbols) is neither edge — left as-is (no flap). The notifier itself
        # is edge-idempotent, so calling it every tick past the threshold is safe.
        fully_down = (
            report.symbols_scanned > 0
            and report.failed_symbols == report.symbols_scanned
        )
        feed_recovered = report.symbols_scanned > 0 and report.failed_symbols == 0
        with self._state_lock:
            self._market_health = market_health
            if cooldown:
                self._last_cooldown_at = self._clock()
            if fully_down:
                self._consecutive_feed_down += 1
                announce_down = self._consecutive_feed_down >= _FEED_GAP_DOWN_TICKS
            else:
                announce_down = False
                if feed_recovered:
                    self._consecutive_feed_down = 0
        if self._notifier is not None:
            # Off the state lock (notifier enqueues/does I/O). Edge-idempotent both directions.
            if announce_down:
                self._notifier.notify_feed_gap(
                    active=True, detail="every scanned symbol failed"
                )
            elif feed_recovered:
                self._notifier.notify_feed_gap(active=False)

    @staticmethod
    def _aggregate_market_health(report) -> DataHealthState:
        if report.failed_symbols or report.deadline_skipped:
            return DataHealthState.DEGRADED
        states = tuple(
            outcome.data_health
            for outcome in report.outcomes
            if outcome.data_health is not None
        )
        if not states or len(states) != report.symbols_scanned:
            return DataHealthState.UNUSABLE
        if all(state == DataHealthState.HEALTHY.value for state in states):
            return DataHealthState.HEALTHY
        return DataHealthState.DEGRADED

    # -- clocks + signals ----------------------------------------------------

    def _rate_budget(self, now: datetime) -> bool:
        with self._state_lock:
            last = self._last_cooldown_at
        if last is None:
            return True
        return (now - last).total_seconds() >= _COOLDOWN_OBSERVATION_WINDOW_SECONDS

    def _coherent_watermark(self, now: datetime) -> datetime:
        watermarks = [
            snapshot.coherent_watermark
            for snapshot in self._snapshot_registry.latest().values()
        ]
        if not watermarks:
            return now
        # Clamp to as_of (now): HealthSnapshot requires coherent_watermark <= as_of.
        return min(max(watermarks), now)

    def _monotonic_now(self) -> datetime:
        with self._state_lock:
            candidate = self._clock()
            if self._last_now is not None and candidate <= self._last_now:
                candidate = self._last_now + timedelta(microseconds=1)
            self._last_now = candidate
            return candidate

    def _wall_now(self) -> datetime:
        return self._clock()


__all__ = ["RuntimeQuiescenceTimeout", "RuntimeTicks"]
