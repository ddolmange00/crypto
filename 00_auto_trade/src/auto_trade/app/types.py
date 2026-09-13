"""Runtime-only state carried by the thin application layer."""

from __future__ import annotations

import logging
import time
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
# is the loop period; the timeout is the per-tick ceiling. Coalescing (loops.py) is what keeps
# a slow tick from overlapping the next, so the ceiling may exceed the interval (see the note
# on the reducer-lane ceilings below); the scan pair (45s/40s) keeps its ceiling below.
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
# Per-tick ceiling for the four reducer-pool lanes (watch/entry/exit/manage). 2026-09-13 live
# measurement (session §4.30–4.35): the four lanes share ONE reducer thread, so one slow op queues
# the others behind it, and under host disk contention (the bot's own scan reads + other
# projects' processes + Desk background jobs) a 2-position manage tick ran 4–8 s wall at <1 s CPU
# (waiting, not computing). A 4 s ceiling turned that wait into 5 consecutive TimeoutErrors,
# worker death, restart-budget exhaustion and a ``worker_critical`` kill three times in one
# evening — with the EXIT lane (the protective evaluation) dying alongside. A slow tick is
# COALESCED by ``loops.CadencedLoop`` (the next deadline moves, ticks never overlap), so a
# ceiling above the 5 s interval only lowers cadence under load instead of killing the lane;
# 10 s still fails a genuinely hung tick well inside the kill lane's 10 s cadence. The
# structural work (bot read volume, Desk read-model bounds — U10; lane isolation — U11) lowers
# the baseline; this ceiling is the safety margin, not the fix.
DEFAULT_WATCH_TIMEOUT_SECONDS: float = 10.0
DEFAULT_ENTRY_INTERVAL_SECONDS: float = 5.0
DEFAULT_ENTRY_TIMEOUT_SECONDS: float = 10.0
DEFAULT_EXIT_INTERVAL_SECONDS: float = 5.0
DEFAULT_EXIT_TIMEOUT_SECONDS: float = 10.0
DEFAULT_MANAGE_INTERVAL_SECONDS: float = 5.0
DEFAULT_MANAGE_TIMEOUT_SECONDS: float = 10.0
DEFAULT_KILL_INTERVAL_SECONDS: float = 10.0
DEFAULT_KILL_TIMEOUT_SECONDS: float = 8.0

# 느린 블로킹 본체를 WARN 으로 지목하는 임계 — reducer 풀(entry/exit/manage/kill)의 run 기준.
# ``app.ticks`` 의 레인 계측과 ``app.manage_execution`` 의 틱-내부 phase 계측이 **같은 임계**를
# 써야 한다: 레인 로그가 "manage 3.2s" 를 찍은 그 틱이 곧 phase 내역을 남긴 틱이어야 두 줄을
# 짝지어 읽을 수 있다(임계가 갈라지면 내역 없는 WARN·WARN 없는 내역이 생긴다 — §3-J).
SLOW_REDUCER_RUN_SECONDS: float = 2.0
# Maker tape and independent MODEL measurements share one order-first collector.
# 17s = two default 8s request-admission slots + 1s DB/dispatch headroom. The former
# 15s budget could not reserve a measurement slot and starved it behind a 7.1s GET.
# The 10s cadence stays unchanged: CadencedLoop coalesces a slow tick, while the
# collector's lock prevents overlapping executor work. Transport retries/DB stalls
# can still exhaust this ceiling; the existing critical-loop supervision owns that.
DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS: float = 10.0
DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS: float = 17.0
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
# O6 macro-context collector cadence. A SLOW
# lane deliberately decoupled from the ~2s..30s trading loops: FRED is a daily series and
# the ETF proxies only need minute-scale macro context, so a 120s interval keeps this off
# the hot path while costing ~7 vendor GETs (5 ETF + 2 FRED) per cycle — 3.5/min, far under
# the 60/min Finnhub budget. The 90s per-tick timeout is a generous ceiling below the
# interval: even 7 sequential fetches at the 10s transport timeout coalesce (loops.py)
# instead of overlapping the next cycle. NON-critical (like clock/calibration): a macro-feed
# outage must never escalate the kill authority — a dead feed is graded MacroFreshness.DEAD and
# reaches N5 as a reasoned unusable component, never a silent neutral (the V2 FRED lesson).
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


class PhaseStopwatch:
    """한 레인 틱(manage/entry — 같은 단일 reducer 스레드를 공유한다)의 소요를 **국면별로** 쪼개는 순차 스톱워치 (관측 전용).

    결함 B(entry/exit/manage/kill 네 레인 동기 TimeoutError) 의 비용이 어디인지 확정하기 위한
    계측이다. 2026-09-03 오프라인 실측으로 세 후보가 이미 기각됐다 — 순수 판정
    ``run_manage_tick`` 50.0ms/건(n=6, 저장된 실입력 재생) · semantic replay 인코딩 38.2ms/건
    (n=5) · effect/scenario store 읽기 0~5ms. 4포지션이어도 합이 ~0.36s 인데 라이브 관측은
    2~5s 라 **90% 가 미귀속**이었고, 그 잔여는 라이브가 아니면 재현되지 않는다(§3-O⑥).

    **합계 = 전체는 산술 항등식이지 커버리지 증거가 아니다** (quant REFUTE S2-4 채택). ``mark``
    가 직전 구간을 닫고 다음을 여는 텔레스코핑이라 마크를 하나 빼도 합은 그대로다 — 빠진 마크는
    "구멍"이 아니라 **직전 라벨로의 오귀속**으로 나타나고, 그건 산술로 잡히지 않는다. 그래서
    라벨-내용 대응은 계약 테스트가 잠그고, 라벨 이름은 **그 구간이 실제로 하는 일**을 가리켜야
    한다(라벨이 거짓이면 다음 수술이 엉뚱한 곳을 판다 — quant REFUTE S1-2/3/4 채택).

    두 축을 함께 싣는다 (quant REFUTE S2-2 채택): ``perf_counter`` 벽시계는 "느리다"를 말할 뿐
    "내가 느린가, 남의 락을 기다렸나"를 구분하지 못한다. 같은 구간의 ``thread_time``(이 스레드의
    CPU) 을 함께 재서 **벽시계≫CPU = 대기**(sqlite 락·네트워크), **벽시계≈CPU = 계산**으로 읽는다.
    CPU 축의 한계: Windows ``GetThreadTimes`` 는 실질 15.6ms 격자라 수십 ms
    구간은 0 으로 반올림된다(실측) — 초 단위 틱을 재는 이 용도에선 무해하다.
    라벨별 통과 횟수도 센다 — 조기반환 경로가 있어 ``positions=N`` 은 각 국면의 실행 횟수가
    아니고, 그 분모로 나눈 1건당 비용은 거짓이다(quant REFUTE S2-1 채택).

    로그는 틱 전체가 :data:`SLOW_REDUCER_RUN_SECONDS` 를 넘을 때만 1줄 — 정상 틱에서 매 5초
    로그를 늘리지 않는다.
    """

    __slots__ = ("_lane", "_logger", "_totals", "_counts", "_cpu", "_opened_at",
                 "_cpu_at", "_label", "_started_at", "_units", "_logged")

    def __init__(self, lane: str, logger: logging.Logger) -> None:
        self._lane = lane
        self._logger = logger
        self._started_at = time.perf_counter()
        self._opened_at = self._started_at
        self._cpu_at = self._thread_cpu()
        self._label = "prologue"
        self._totals: dict[str, float] = {}
        self._counts: dict[str, int] = {}
        self._cpu: dict[str, float] = {}
        self._units = 0
        self._logged = False

    @staticmethod
    def _thread_cpu() -> float:
        # thread_time 은 이 스레드의 CPU 시간(Windows/Linux 지원). 없으면 CPU 축만 포기한다.
        clock = getattr(time, "thread_time", None)
        return clock() if clock is not None else 0.0

    def mark(self, label: str) -> None:
        now = time.perf_counter()
        cpu = self._thread_cpu()
        self._totals[self._label] = self._totals.get(self._label, 0.0) + (now - self._opened_at)
        self._cpu[self._label] = self._cpu.get(self._label, 0.0) + (cpu - self._cpu_at)
        self._counts[label] = self._counts.get(label, 0) + 1
        self._opened_at = now
        self._cpu_at = cpu
        self._label = label

    def note_units(self, count: int) -> None:
        """이 틱이 다룬 단위 수(manage=포지션 · entry=intent).

        국면 실행 횟수와는 다르다 — 조기반환 경로가 있어 이 값으로 나눈 1건당 비용은 거짓일
        수 있다. 그래서 라벨마다 통과 횟수를 따로 센다(quant REFUTE S2-1).
        """

        self._units = count

    def elapsed(self) -> float:
        return time.perf_counter() - self._started_at

    def log_if_slow(self) -> None:
        """느린 틱에서만 국면 내역을 남긴다.

        ``run_once`` 의 ``finally`` 에서 불린다 — **예외로 끝난 틱이야말로 찾는 표본**이기
        때문이다(quant REFUTE S1-1 채택: 실측된 라이브 실패모드가 "수 초 블록 후
        ``database is locked``" 다). 재호출 시 epilogue 가 자기에게 누적되지 않도록 1회만
        발화하고(S3-3), 관측이 보호 틱을 깨뜨리지 않도록 fail-soft 다(S3-7 — 이 파일의
        "an instrument never aborts a protective tick" 관례와 동형).
        """

        if self._logged:
            return
        self._logged = True
        try:
            self.mark("epilogue")
            total = self.elapsed()
            if total < SLOW_REDUCER_RUN_SECONDS:
                return
            breakdown = " ".join(
                "%s=%.2fs/cpu%.2f(%d)" % (
                    label, seconds, self._cpu.get(label, 0.0), self._counts.get(label, 0)
                )
                for label, seconds in sorted(
                    self._totals.items(), key=lambda pair: -pair[1]
                )
                if seconds >= 0.005
            )
            self._logger.warning(
                "slow %s tick: total %.2fs units=%d | %s",
                self._lane,
                total,
                self._units,
                breakdown,
            )
        except Exception:  # an instrument never aborts a protective tick
            self._logger.warning(
                "%s phase instrumentation failed (fail-soft)", self._lane, exc_info=True
            )
