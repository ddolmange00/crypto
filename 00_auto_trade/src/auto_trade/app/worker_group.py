"""Concrete WorkerGroupPort — the cadenced runtime loops under one TaskSupervisor (I-4b+).

Wraps the assembled :class:`RuntimeTicks` in ``CadencedLoop``s (스캔·워치·진입·청산·관리·
kill 의 trading 코어 + clock/calibration/exit_review/graduation_proof/passive_tape 등 —
전수 SSOT 는 ``_build_loops`` 의 specs) supervised by one :class:`TaskSupervisor`:

  * each loop's interval comes from its registered config dial (falling back to the
    consumer-side default in ``app/types.py``); the per-tick timeout is a conservative
    consumer-side ceiling below the interval so a slow tick coalesces instead of overlapping;
  * scan/watch/entry/exit/kill are CRITICAL (a trading loop that exhausts its restart budget
    must escalate — the exit lane is a protective-close loop, so its failure is safety-
    critical); calibration and exit_review (post-hoc trade self-critique) are non-critical (a
    learning/review refresh failure must not kill trading);
  * ``on_critical_failure`` TRIPS the durable kill authority (blocks new entries) — it reacts
    through the gate's own atomic operation, never bypassing it;
  * ``stop`` sets the shared stop event and awaits the supervisor within a bounded deadline so
    a hung worker can never block shutdown indefinitely.

``start(allow_new)`` forwards the reconcile-ready signal into ``RuntimeTicks`` (the health
build's ``reconcile_complete``/``market_baseline_ready`` inputs) before the loops run.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Mapping, Tuple, Optional

from auto_trade.app.loops import CadencedLoop, LoopPolicy, DEFAULT_CONSECUTIVE_FAILURE_BUDGET
from auto_trade.app.supervisor import RestartPolicy, TaskSupervisor, WorkerSpec
from auto_trade.app.ticks import RuntimeTicks
from auto_trade.market_data.sources.binance_streams import MarketStreamCollector
from auto_trade.market_data.sources.binance_ws import ForceOrderCollector
from auto_trade.app.types import (
    DEFAULT_CALIBRATION_INTERVAL_SECONDS,
    DEFAULT_CALIBRATION_TIMEOUT_SECONDS,
    DEFAULT_CLOCK_INTERVAL_SECONDS,
    DEFAULT_CLOCK_TIMEOUT_SECONDS,
    DEFAULT_ENTRY_INTERVAL_SECONDS,
    DEFAULT_ENTRY_TIMEOUT_SECONDS,
    DEFAULT_EXIT_INTERVAL_SECONDS,
    DEFAULT_EXIT_REVIEW_INTERVAL_SECONDS,
    DEFAULT_EXIT_REVIEW_TIMEOUT_SECONDS,
    DEFAULT_EXIT_TIMEOUT_SECONDS,
    DEFAULT_GRADUATION_PROOF_INTERVAL_SECONDS,
    DEFAULT_GRADUATION_PROOF_TIMEOUT_SECONDS,
    DEFAULT_MACRO_INTERVAL_SECONDS,
    DEFAULT_MACRO_TIMEOUT_SECONDS,
    DEFAULT_MANAGE_INTERVAL_SECONDS,
    DEFAULT_MANAGE_TIMEOUT_SECONDS,
    DEFAULT_KILL_INTERVAL_SECONDS,
    DEFAULT_KILL_TIMEOUT_SECONDS,
    DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS,
    DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DEFAULT_SCAN_TIMEOUT_SECONDS,
    DEFAULT_WATCH_INTERVAL_SECONDS,
    DEFAULT_WATCH_TIMEOUT_SECONDS,
    LoopHealth,
    TickContext,
)
from auto_trade.storage.config import (
    APP_CALIBRATION_INTERVAL_KEY,
    APP_EXIT_REVIEW_INTERVAL_KEY,
    APP_GRADUATION_PROOF_INTERVAL_KEY,
    APP_CLOCK_INTERVAL_KEY,
    APP_ENTRY_INTERVAL_KEY,
    APP_EXIT_INTERVAL_KEY,
    APP_MACRO_INTERVAL_KEY,
    APP_MANAGE_INTERVAL_KEY,
    APP_KILL_INTERVAL_KEY,
    APP_SCAN_INTERVAL_KEY,
    APP_SCAN_TIMEOUT_KEY,
    APP_WATCH_INTERVAL_KEY,
    EXECUTION_PASSIVE_POLL_INTERVAL_KEY,
    RuntimeConfig,
)
from auto_trade.storage.kill import AuthorityVersionStore
from auto_trade.market_data.macro_collector import MacroContextCollector

logger = logging.getLogger(__name__)

# Ops-resilience restart budget (structural, not financial): a critical loop may restart up to
# 5 times inside the rolling window before it escalates (GIVEN_UP -> kill trip); backoff grows
# 1s -> 30s. WINDOW ARITHMETIC (2-lens 교차확정 2026-08-01 — 구 60s는 escalation에 무력):
# a persistently failing critical loop dies via LoopEscalation only every
# ``budget(5) x interval + max_backoff`` seconds — slowest critical loop (scan @30s) ≈ 180s per
# cycle — so a 60s window could NEVER hold 5 restart stamps and GIVEN_UP/kill-trip was
# unreachable for tick-level failure (only instant worker crashes tripped it). 900s = 5 cycles
# of the slowest critical loop; the dial relationship is locked by
# tests/auto_trade/app/test_supervisor.py::test_restart_window_reaches_given_up_for_persistent_loop_failure.
_CRITICAL_MAX_RESTARTS = 5
_CRITICAL_MAX_BACKOFF_SECONDS = 30.0
_DEFAULT_RESTART_POLICY = RestartPolicy(
    max_restarts=_CRITICAL_MAX_RESTARTS,
    window_seconds=_CRITICAL_MAX_RESTARTS
    * (
        DEFAULT_CONSECUTIVE_FAILURE_BUDGET * DEFAULT_SCAN_INTERVAL_SECONDS
        + _CRITICAL_MAX_BACKOFF_SECONDS
    ),
    initial_backoff_seconds=1.0,
    max_backoff_seconds=_CRITICAL_MAX_BACKOFF_SECONDS,
)
# Bounded graceful-shutdown deadline shared by supervisor cancellation AND executor quiescence.
# Cancelling an asyncio wrapper does not stop its underlying thread, so stop first closes blocking
# admission, then tracks the callable's real Future lifetime inside RuntimeTicks. Store teardown is
# denied if this one deadline expires. 15s comfortably exceeds the non-calibration tick timeouts.
_SHUTDOWN_DEADLINE_SECONDS = 15.0
# U9-b1 캔들 이력 백필 lane 의 cadence. app/types.py 의 다른 DEFAULT_*_INTERVAL 과 달리 등록된
# 수치 다이얼이 아니다 — 이 값은 전략/리스크 파라미터가 아니라 **요청 속도 상한**이라서
# 운영 중에 흔들 이유가 없고, 예산(BackfillBudget.max_requests_per_call)과 짝으로만 뜻이 있다.
# 산술: 4요청/15초 x weight 5 = 분당 80 weight (공개 한도 2,400 의 3.3%). 보관 목표 전량은
# 정책 상한으로 5심볼 x 7TF = 100요청이고(``backfill_request_estimate``), 합성 실측에서는
# 콜드 sync 가 최신 페이지 일부를 이미 덮어 80요청 / 20 lane tick ≈ 5분이었다.
DEFAULT_CANDLE_BACKFILL_INTERVAL_SECONDS = 15.0
DEFAULT_CANDLE_BACKFILL_TIMEOUT_SECONDS = 12.0
# Public name for the composition root: the telegram desk derives its long-poll hold and HTTP
# timeout from THIS budget (infra/telegram_desk.poll_timeouts_for_shutdown_budget), because the
# desk is joined with whatever of this deadline remains and raises when it cannot unwind.
SHUTDOWN_DEADLINE_SECONDS = _SHUTDOWN_DEADLINE_SECONDS


class AppWorkerGroup:
    """Concrete ``WorkerGroupPort`` — the cadenced trading/learning loops (``_build_loops`` SSOT)."""

    def __init__(
        self,
        *,
        ticks: RuntimeTicks,
        config: RuntimeConfig,
        authority_store: AuthorityVersionStore,
        force_order_collector: Optional["ForceOrderCollector"] = None,
        market_stream_collector: Optional["MarketStreamCollector"] = None,
        restart_policy: RestartPolicy = _DEFAULT_RESTART_POLICY,
        shutdown_deadline_seconds: float = _SHUTDOWN_DEADLINE_SECONDS,
        notifier=None,
        macro_collector: MacroContextCollector | None = None,
        telegram_desk=None,
    ) -> None:
        self._ticks = ticks
        self._force_order_collector = force_order_collector
        # Public market-stream plane (관측 밀도). NON-CRITICAL by construction: it is not a loop,
        # so it has no supervisor entry and no restart budget — its death degrades every reader to
        # the REST producer it wraps (byte-identical pre-stream behaviour), which is why it must
        # never be able to escalate to a kill trip.
        self._market_stream_collector = market_stream_collector
        self._config = config
        self._authority = authority_store
        # Observation-only alert layer (None -> disabled). A critical worker's death is alerted
        # here in addition to the kill trip below; fail-soft inside the notifier.
        self._notifier = notifier
        # O6 macro-context lane. Production builds keyless Yahoo/Deribit capabilities and adds each
        # credentialed vendor independently. It publishes raw N5 strategy facts, but no active
        # weapon declares them before the forward census.
        self._macro_collector = macro_collector
        # Inbound Telegram command desk (None / unconfigured -> no getUpdates thread). Observation
        # + operator kill-clear only; never on the judgment/order path. Started with the worker
        # group so build_runtime-only tests never open a network poller.
        self._telegram_desk = telegram_desk
        self._restart_policy = restart_policy
        self._shutdown_deadline = shutdown_deadline_seconds
        self._critical = {
            "scan": True,
            "watch": True,
            "entry": True,
            "exit": True,
            "manage": True,
            "kill": True,
            # CRITICAL (maker E): tape 가 멈추면 working maker 의 체결 관측·만료 판정이 전부
            # 정지한다 — resting 주문의 안전망(deadline terminal → fallback/release)이 죽는
            # 것이므로 scan/entry 와 같은 급이다. lane 자체는 collector 미주입 시 no-op.
            "passive_tape": True,
            "calibration": False,
            # NON-critical, like calibration: a record-only exit-review refresh failure must never
            # escalate to a kill trip (it has zero trading effect).
            "exit_review": False,
            # NON-critical, like calibration: the record-only graduation proof lane applies nothing,
            # so a proof refresh failure has zero trading effect and must never escalate.
            "graduation_proof": False,
            # NON-critical: 캔들 이력 백필은 관측 평면의 **과거 채우기**다. 실패해도 증분 동기화
            # (스캔 경로)는 계속 돌고 창이 짧아질 뿐이므로 kill trip 으로 올라가면 안 된다.
            "candle_backfill": False,
            "clock": False,
            # NON-critical: a macro-feed outage is graded DEAD + logged, never escalated to a
            # kill trip. A dead macro loop degrades to a reasoned no-context fact; no active macro
            # weapon exists in this slice.
            "macro": False,
        }
        # Loops are built AFTER the criticality table: a critical loop's policy carries the
        # consecutive-failure escalation budget (codex R8 — persistent tick failure must reach
        # the supervisor as a worker death, never live only as a swallowed error string).
        self._loops: dict[str, CadencedLoop] = self._build_loops(ticks, config)
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None

    def _build_loops(
        self, ticks: RuntimeTicks, config: RuntimeConfig
    ) -> dict[str, CadencedLoop]:
        dials = config.numeric_tuning

        def interval(key: str, default: float) -> float:
            return float(dials.get(key, default))

        specs: Tuple[Tuple[str, float, float, object], ...] = (
            (
                "scan",
                interval(APP_SCAN_INTERVAL_KEY, DEFAULT_SCAN_INTERVAL_SECONDS),
                interval(APP_SCAN_TIMEOUT_KEY, DEFAULT_SCAN_TIMEOUT_SECONDS),
                ticks.scan_tick,
            ),
            (
                "watch",
                interval(APP_WATCH_INTERVAL_KEY, DEFAULT_WATCH_INTERVAL_SECONDS),
                DEFAULT_WATCH_TIMEOUT_SECONDS,
                ticks.watch_tick,
            ),
            (
                "entry",
                interval(APP_ENTRY_INTERVAL_KEY, DEFAULT_ENTRY_INTERVAL_SECONDS),
                DEFAULT_ENTRY_TIMEOUT_SECONDS,
                ticks.entry_tick,
            ),
            (
                "exit",
                interval(APP_EXIT_INTERVAL_KEY, DEFAULT_EXIT_INTERVAL_SECONDS),
                DEFAULT_EXIT_TIMEOUT_SECONDS,
                ticks.exit_tick,
            ),
            (
                "manage",
                interval(APP_MANAGE_INTERVAL_KEY, DEFAULT_MANAGE_INTERVAL_SECONDS),
                DEFAULT_MANAGE_TIMEOUT_SECONDS,
                ticks.manage_tick,
            ),
            (
                "kill",
                interval(APP_KILL_INTERVAL_KEY, DEFAULT_KILL_INTERVAL_SECONDS),
                DEFAULT_KILL_TIMEOUT_SECONDS,
                ticks.kill_tick,
            ),
            (
                # maker E: active-maker-only aggTrades tape collector. 상시 등록 — collector
                # 미주입 조립(테스트·하니스)에선 tick 이 no-op 이라(exit_review 계약과 동일)
                # 거동 무변경이고, 프로덕션에선 working maker 가 없을 때 sqlite 1회 조회다.
                "passive_tape",
                interval(
                    EXECUTION_PASSIVE_POLL_INTERVAL_KEY,
                    DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS,
                ),
                DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS,
                ticks.passive_tape_tick,
            ),
            (
                # NON-critical, like calibration: a clock refresh failure must never escalate.
                # The clock keeps its last good offset (worst case 0.0 = raw local clock), which
                # is strictly the pre-existing behaviour — so a dead clock loop degrades to the
                # old system rather than stopping the new one.
                "clock",
                interval(APP_CLOCK_INTERVAL_KEY, DEFAULT_CLOCK_INTERVAL_SECONDS),
                DEFAULT_CLOCK_TIMEOUT_SECONDS,
                ticks.clock_tick,
            ),
            (
                "calibration",
                interval(
                    APP_CALIBRATION_INTERVAL_KEY, DEFAULT_CALIBRATION_INTERVAL_SECONDS
                ),
                DEFAULT_CALIBRATION_TIMEOUT_SECONDS,
                ticks.calibration_tick,
            ),
            (
                # NON-critical, like calibration: the post-hoc exit-review lane (record-only trade
                # self-critique). The tick is a no-op when the plane is unwired, so this loop simply
                # idles in a runtime that did not build the verdict store.
                "exit_review",
                interval(
                    APP_EXIT_REVIEW_INTERVAL_KEY, DEFAULT_EXIT_REVIEW_INTERVAL_SECONDS
                ),
                DEFAULT_EXIT_REVIEW_TIMEOUT_SECONDS,
                ticks.exit_review_tick,
            ),
            (
                # NON-critical, like calibration/exit_review: the record-only graduation proof lane.
                # The tick is a no-op when the proposals store is unwired, so this loop simply idles in
                # a runtime that did not build the proposals plane.
                "graduation_proof",
                interval(
                    APP_GRADUATION_PROOF_INTERVAL_KEY,
                    DEFAULT_GRADUATION_PROOF_INTERVAL_SECONDS,
                ),
                DEFAULT_GRADUATION_PROOF_TIMEOUT_SECONDS,
                ticks.graduation_proof_tick,
            ),
            (
                # NON-critical, like calibration/exit_review: 예산제 캔들 백필 lane. 러너 미배선이면
                # tick 이 no-op 이라 replay/직접 조립은 거동 무변경이다. **스캔/워치/매니지 틱과
                # 별도 loop** 라는 사실 자체가 "틱 예산 불침범"의 구조적 증명이다.
                "candle_backfill",
                DEFAULT_CANDLE_BACKFILL_INTERVAL_SECONDS,
                DEFAULT_CANDLE_BACKFILL_TIMEOUT_SECONDS,
                ticks.candle_backfill_tick,
            ),
        )
        loop_specs = list(specs)
        if self._macro_collector is not None:
            # O6 macro-context lane — production wires keyless Yahoo/Deribit; isolated replay/test
            # composition does not unless it explicitly injects a collector.
            loop_specs.append(
                (
                    "macro",
                    interval(APP_MACRO_INTERVAL_KEY, DEFAULT_MACRO_INTERVAL_SECONDS),
                    DEFAULT_MACRO_TIMEOUT_SECONDS,
                    self._macro_tick,
                )
            )
        return {
            name: CadencedLoop(
                policy=LoopPolicy(
                    name=name,
                    interval_seconds=interval_seconds,
                    timeout_seconds=timeout_seconds,
                    critical=self._critical[name],
                ),
                tick=tick,
            )
            for name, interval_seconds, timeout_seconds, tick in loop_specs
        }

    async def _macro_tick(self, tick: TickContext) -> None:
        """Run one macro-context collect+journal/publish cycle off the event loop.

        The collector does blocking vendor GETs, so it runs in the default executor (never the
        loop thread), mirroring ``clock_tick``/``calibration_tick``. Per-field feed outages are
        already isolated to ``MacroFreshness.DEAD`` inside the collector; only an UNEXPECTED
        internal fault surfaces as ``MacroCollectionError``, which the CadencedLoop records as a
        (non-escalating) failed tick — the macro lane is non-critical, so a persistently dead
        feed shows up in ``loop_health`` and the logs, never in a kill trip or a trading effect.
        """
        if self._macro_collector is None:
            return
        await self._ticks.run_background(
            "macro", self._macro_collector.collect_and_record
        )

    async def start(self, *, allow_new: bool) -> None:
        if self._task is not None:
            raise RuntimeError("worker group is already started")
        if self._force_order_collector is not None:
            # B1: the ONE V3 websocket (public liquidation stream) joins the worker lifecycle —
            # constructed at build, started only when the runtime actually starts (so tests that
            # build the app never open a network connection), stopped with the group.
            self._force_order_collector.start()
        if self._market_stream_collector is not None:
            # Same contract as the force-order stream: constructed at build, connected only when
            # the runtime actually starts, so an assembly-only test never opens a socket. A start
            # failure must not stop the trading loops — the readers simply stay on REST.
            try:
                self._market_stream_collector.start()
            except Exception:  # noqa: BLE001
                logger.warning(
                    "market stream collector failed to start — observation stays REST-only",
                    exc_info=True,
                )
        self._ticks.set_boot_ready(allow_new)
        stop = asyncio.Event()
        supervisor = TaskSupervisor(
            policy=self._restart_policy,
            on_critical_failure=self._on_critical_failure,
        )
        for name, loop in self._loops.items():
            supervisor.register(
                WorkerSpec(
                    name=name,
                    factory=loop.run,
                    critical=self._critical[name],
                )
            )
        self._stop = stop
        self._supervisor = supervisor
        self._task = asyncio.create_task(supervisor.run(stop), name="worker-group")
        desk = self._telegram_desk
        if desk is not None:
            try:
                desk.start()
            except Exception:  # noqa: BLE001 — desk must never block worker start
                logger.warning("telegram command desk failed to start", exc_info=True)

    async def stop(self) -> None:
        # Admission closes BEFORE any stop signal can cancel an asyncio wrapper. From this point
        # onward every already-admitted concurrent Future remains visible until its real callable
        # exits; no tick can race a new executor submission into the quiescence check.
        self._ticks.begin_shutdown()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._shutdown_deadline
        collector = self._force_order_collector
        collector_stop_error: Optional[BaseException] = None
        if collector is not None:
            try:
                collector.request_stop()
            except Exception as exc:  # noqa: BLE001
                collector_stop_error = exc
        stream_collector = self._market_stream_collector
        if stream_collector is not None:
            try:
                # Signal first so the socket unwinds concurrently with the supervisor join.
                stream_collector.request_stop()
            except Exception:  # noqa: BLE001
                logger.warning("market stream collector stop signal failed", exc_info=True)
        if self._stop is not None:
            self._stop.set()
        desk = self._telegram_desk
        desk_stop_error: Optional[BaseException] = None
        if desk is not None:
            try:
                # Signal before joining the supervisor so a long-poll can unwind concurrently.
                desk.request_stop()
            except Exception as exc:  # noqa: BLE001
                desk_stop_error = exc
        task = self._task
        self._task = None
        if task is not None:
            try:
                await asyncio.wait_for(
                    task, timeout=max(0.0, deadline - loop.time())
                )
            except asyncio.TimeoutError:
                logger.error(
                    "worker group supervisor did not stop within %.1fs; workers cancelled",
                    self._shutdown_deadline,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("worker group supervisor raised during stop")

        # The supervisor being done means only the asyncio wrappers are done. Join the REAL
        # executor futures and the desk thread inside the SAME remaining deadline before stores
        # can close. TelegramCommandDesk retains its thread and raises if the bound expires.
        await self._ticks.wait_for_quiescence(max(0.0, deadline - loop.time()))
        if stream_collector is not None:
            # Joined BEFORE the force-order collector's raising join so a hung observation socket
            # cannot skip this one. Its failure is logged, never raised: this thread owns no store
            # and no decision, so refusing to finish shutdown over it would be strictly worse than
            # leaving one daemon socket to the interpreter exit.
            try:
                stream_collector.stop(join_timeout=max(0.0, deadline - loop.time()))
            except Exception:  # noqa: BLE001
                logger.warning(
                    "market stream collector did not stop within the shutdown deadline",
                    exc_info=True,
                )
        if collector is not None:
            if collector_stop_error is not None:
                raise collector_stop_error
            collector.stop(join_timeout=max(0.0, deadline - loop.time()))
        if desk is not None:
            if desk_stop_error is not None:
                raise desk_stop_error
            desk.stop(join_timeout=max(0.0, deadline - loop.time()))
        self._ticks.close()

    def loop_health(self) -> Mapping[str, LoopHealth]:
        return {name: loop.health() for name, loop in self._loops.items()}

    async def _on_critical_failure(self, name: str) -> None:
        logger.error(
            "critical worker %s exhausted its restart budget; tripping kill authority", name
        )
        # Alert the operator that a critical worker died (observation-only; fail-soft inside the
        # notifier). Sent BEFORE the trip so the alert lands even if the trip write is slow.
        if self._notifier is not None:
            self._notifier.notify_worker_death(name)
        await self._ticks.run_background(
            "critical_authority_trip",
            self._authority.trip_if_clear,
            f"worker_critical:{name}",
        )


__all__ = ["AppWorkerGroup"]
