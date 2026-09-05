"""I-2 ScanPipeline (app.scan) end-to-end + scheduler contract tests."""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import replace
from urllib.parse import urlsplit

import pytest

from auto_trade.app.composition import assemble_weapons
from auto_trade.app.runtime import RuntimeController
from auto_trade.app.scan import (
    ScanPipeline,
    _NETWORK_RETRY_MAX_ATTEMPTS,
    _derive_fetch_limits,
    _derive_trend_ema_periods,
)
from auto_trade.app.types import DEFAULT_SCAN_TIMEOUT_SECONDS, ScanReport, TickContext
from auto_trade.app.types import (
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DEFAULT_WATCH_INTERVAL_SECONDS,
)
from auto_trade.infra.config import (
    APP_SCAN_INTERVAL_KEY,
    APP_SCAN_TIMEOUT_KEY,
    APP_WATCH_INTERVAL_KEY,
    NUMERIC_TUNING_BOUNDS,
    RuntimeConfig,
    RuntimeMode,
)
from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.observe.capture import CLOSED_BAR_FETCH_MARGIN
from auto_trade.observe.indicators import ema_lookback
from auto_trade.observe.market_view import (
    MARKET_VIEW_H4_MIN_HISTORY_BARS,
    STRUCTURE_EMA_SLOW,
)
from auto_trade.observe.models import Timeframe
from auto_trade.observe.sources.base import CooldownRetryPolicy
from auto_trade.observe.sources.binance_rest import (
    BinancePublicRestSource,
    DEPTH_PATH,
    PREMIUM_INDEX_PATH,
)
from auto_trade.observe.sources.base import TransportNetworkError, TransportResponse
from auto_trade.strategy.models import Side

from tests.auto_trade.app.test_runtime import BootSpy, WorkerSpy, WEAPON_ASSEMBLY
from tests.auto_trade.scan_fixtures import (
    BASE,
    RECEIVED_MONOTONIC,
    FakeScanTransport,
    clock,
    fake_firing_assembly,
    fake_materializing_assembly,
    fake_mixed_assembly,
    fake_source,
)


def _config(symbols=("BTCUSDT",), tuning=None):
    return RuntimeConfig(
        mode=RuntimeMode.SHADOW,
        symbols=tuple(symbols),
        numeric_tuning=tuning or {},
    )


def _pipeline(source, assembly, config, **kwargs):
    # Default a monotonic clock well before any test deadline so the per-symbol deadline
    # gate never skips; the deadline tests override ``monotonic`` explicitly.
    kwargs.setdefault("monotonic", lambda: 0.0)
    return ScanPipeline(
        source=source,
        assembly=assembly,
        config=config,
        clock=clock,
        **kwargs,
    )


class RecordingSleep:
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


# ── end-to-end: fake responses -> snapshot -> opinion -> materialize -> ScanReport ──


def test_end_to_end_firing_strategy_produces_scan_report() -> None:
    pipeline = _pipeline(fake_source(), fake_firing_assembly(side=Side.LONG), _config())
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    assert isinstance(report, ScanReport)
    assert report.symbols_scanned == 1
    outcome = report.outcomes[0]
    assert outcome.symbol == "BTCUSDT"
    assert outcome.error is None
    assert outcome.data_health == "healthy"  # HEALTHY snapshot -> materialize reached anchor check
    assert outcome.candidate_opinions == 1  # LONG fired
    assert outcome.abstained_opinions >= 1  # SHORT unsupported -> abstain
    # Unsatisfiable anchor contract -> DEFER at the materialization boundary.
    assert outcome.deferred == 1
    assert outcome.materialized == 0
    assert outcome.rejected == 0
    assert report.total_candidates == 1
    assert report.total_deferred == 1


def test_abstain_disqualifiers_surface_in_top_disqualifiers() -> None:
    pipeline = _pipeline(fake_source(), fake_firing_assembly(side=Side.LONG), _config())
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    codes = {code for code, _ in report.top_disqualifiers}
    assert "unsupported_side" in codes


def test_end_to_end_materializing_strategy_reaches_materialized() -> None:
    # Satisfiable anchor (vpvr_poc — always emitted by the synthetic level book) + HEALTHY
    # snapshot + no overlay -> materialize_scenario returns MATERIALIZED and the scan lane
    # counts it (the materializer pass-through exercised end-to-end, not just at unit level).
    pipeline = _pipeline(fake_source(), fake_materializing_assembly(), _config())
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.error is None
    assert outcome.data_health == "healthy"
    assert outcome.candidate_opinions == 1
    assert outcome.materialized == 1
    assert outcome.deferred == 0
    assert outcome.rejected == 0
    assert report.total_materialized == 1


# ── fetch-limit derivation (arsenal-driven, replaces the old static map) ──


def test_derive_fetch_limits_matches_active_warmup_contract() -> None:
    # The kline window is now derived from the active arsenal's CandleRequirements (each
    # timeframe's max effective bars, folded with lookback params/offsets), floored for H1
    # at the O5 VOL_SHOCK history and topped with the truncation margin. On the current
    # arsenal the result must reproduce the recursive-indicator warm-up contract — and
    # only those timeframes.  The final +5 remains a forming/watermark truncation margin,
    # not indicator history.
    limits = _derive_fetch_limits(assemble_weapons())

    assert {tf.value: limits[tf] for tf in limits} == {
        "3m": 146,
        "5m": 145,
        # B1 (2026-07-27): cascade floors in _derive_fetch_limits itself — M1 judged bar 3 + margin.
        "1m": 8,
        "15m": 146,
        # 2026-08-10: 269 -> 500. The H1 floor is no longer only the VOL_SHOCK seed depth — the
        # Hurst regime axis reads a pinned 480-return suffix and its band is derived from the null
        # sigma measured at exactly that length, so the floor must guarantee it with headroom.
        # 500 is also the top of Binance's cheapest kline weight tier, so the longer window costs
        # no extra rate limit. Every other H1 organ is suffix-pinned (warmed ADX/ATR), so this
        # lifts the Hurst window and the VOL_SHOCK seed depth and nothing else.
        "1h": 500,
        # EMA warm-up 계약(quant S2-7, 2026-08-01): A6가 유일한 H4 선언자 — ema_lookback(50)=150 + margin 5.
        "4h": 155,
    }
    # H1 is always present (the O5 classifier needs it even if no weapon requires H1).
    assert Timeframe.H1 in limits


def test_narrow_weapon_bundle_keeps_manage_m3_floor() -> None:
    limits = _derive_fetch_limits(assemble_weapons(["A_pullback_swing"]))

    # A_pullback declares no M3 candles.  M3 still exists because manage owns that
    # cadence independently of the selected opinion producer.
    assert limits[Timeframe.M3] == 145


def test_h4_floor_survives_a_bundle_with_no_h4_weapon() -> None:
    """P13 (2026-09-05): 앵커 바이어스의 H4 수요는 로스터가 아니라 소비자가 선언한다.

    H4 를 선언하는 무기는 A6 하나뿐이었다(grep). 그 무기가 로스터에서 빠지면 H4 창이 사라지고
    ``market_view.resolve_bias`` 는 영구히 BIAS_NEUTRAL("anchor_h4_structure_absent") 이 된다 —
    아무 테스트도 깨지지 않은 채 관측 레인만 조용히 죽는 잠재 결합. H1 바닥과 같은 방식으로
    무조건 바닥을 깔아 끊는다.
    """
    limits = _derive_fetch_limits(assemble_weapons(["A_pullback_swing"]))

    assert (
        limits[Timeframe.H4]
        == MARKET_VIEW_H4_MIN_HISTORY_BARS + CLOSED_BAR_FETCH_MARGIN
    )
    # 소비자가 선언한 수요는 최소한 구조 EMA 쌍의 느린 쪽(50)을 예열해야 한다 — 그 EMA 가
    # 없으면 ``structure_direction`` 이 기권하고 바이어스는 다시 NEUTRAL 로 떨어진다.
    assert MARKET_VIEW_H4_MIN_HISTORY_BARS >= ema_lookback(STRUCTURE_EMA_SLOW)


def test_period_change_expands_the_same_fetch_contract_used_by_the_gate() -> None:
    base = assemble_weapons(["A5_htf_day_pullback"])
    spec = base.strategy_registry.active_specs[0]
    parameters = dict(spec.parameters)
    parameters["a5_atr_period"] = 21.0
    changed_spec = replace(spec, parameters=parameters)
    changed_registry = replace(base.strategy_registry, specs=(changed_spec,))
    changed = replace(base, strategy_registry=changed_registry)

    # ATR21 needs 210 warmed bars plus one trigger-exclusion bar, then the public
    # collector requests five more rows for forming/watermark truncation.
    assert _derive_fetch_limits(changed)[Timeframe.M15] == 216


def test_parameter_bound_trend_ema_demand_lifts_producer_periods_and_fetch_depth() -> None:
    base = assemble_weapons(["BM2_vol_contraction_scalp"])
    spec = base.strategy_registry.active_specs[0]
    parameters = dict(spec.parameters)
    parameters.update(bm2_ema_fast_1h=30.0, bm2_ema_slow_1h=200.0)
    changed_spec = replace(spec, parameters=parameters)
    changed = replace(
        base,
        strategy_registry=replace(base.strategy_registry, specs=(changed_spec,)),
    )

    assert set(_derive_trend_ema_periods(changed)[Timeframe.H1]) >= {
        9,
        20,
        21,
        30,
        50,
        200,
    }
    assert _derive_fetch_limits(changed)[Timeframe.H1] == 605


# ── per-tick deadline consumption (was a decorative TickContext field) ──


def test_deadline_reached_skips_all_symbols_and_surfaces_them() -> None:
    pipeline = _pipeline(
        fake_source(),
        fake_firing_assembly(side=Side.LONG),
        _config(("BTCUSDT", "ETHUSDT")),
        monotonic=lambda: 100.0,  # already past the 21.0 deadline
        max_concurrency=1,
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    assert report.outcomes == ()
    assert report.symbols_scanned == 0
    assert report.deadline_skipped == ("BTCUSDT", "ETHUSDT")


def test_deadline_partial_scans_until_budget_then_skips_the_rest() -> None:
    calls = {"n": 0}

    def monotonic() -> float:
        calls["n"] += 1
        # First admitted symbol is under budget; every later symbol is over it.
        return 0.0 if calls["n"] == 1 else 100.0

    pipeline = _pipeline(
        fake_source(),
        fake_firing_assembly(side=Side.LONG),
        _config(("BTCUSDT", "ETHUSDT")),
        monotonic=monotonic,
        max_concurrency=1,
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    assert report.symbols_scanned == 1
    assert len(report.deadline_skipped) == 1
    scanned = {outcome.symbol for outcome in report.outcomes}
    assert scanned | set(report.deadline_skipped) == {"BTCUSDT", "ETHUSDT"}


# ── per-weapon failure isolation (one detector exception must not kill the symbol) ──


def test_one_weapon_exception_is_isolated_and_surfaced_not_symbol_fatal() -> None:
    # fake_mixed_assembly = one firing weapon + one weapon whose detector raises. The
    # raising weapon must abstain (fail-closed) and surface its error, while the firing
    # weapon still produces its candidate; the symbol itself is never aborted.
    pipeline = _pipeline(fake_source(), fake_mixed_assembly(), _config())
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.error is None  # symbol not aborted by the raising weapon
    assert outcome.candidate_opinions == 1  # firing weapon still evaluated
    assert outcome.deferred == 1  # its unsatisfiable anchor DEFERs
    assert {sid for sid, _ in outcome.weapon_errors} == {"boom_strat"}
    assert "RuntimeError" in outcome.weapon_errors[0][1]
    # ScanReport flattens weapon errors to (symbol, strategy_id, error).
    assert report.weapon_errors == (
        ("BTCUSDT", "boom_strat", outcome.weapon_errors[0][1]),
    )


# ── per-symbol failure isolation ──


def test_one_symbol_failure_is_isolated_from_the_rest() -> None:
    source = BinancePublicRestSource(
        transport=FakeScanTransport(raise_on_symbol_path=("ETH", PREMIUM_INDEX_PATH))
    )
    pipeline = _pipeline(
        source, fake_firing_assembly(side=Side.LONG), _config(("BTCUSDT", "ETHUSDT")), max_concurrency=1
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    assert report.symbols_scanned == 2
    assert report.failed_symbols == 1
    by_symbol = {outcome.symbol: outcome for outcome in report.outcomes}
    assert by_symbol["BTCUSDT"].error is None
    assert by_symbol["BTCUSDT"].candidate_opinions == 1
    assert by_symbol["ETHUSDT"].error is not None
    assert "ConnectionError" in by_symbol["ETHUSDT"].error


# ── cooldown (429) retry consumption ──


@pytest.mark.parametrize("cooldown_path", (PREMIUM_INDEX_PATH, DEPTH_PATH))
def test_cooldown_exhaustion_records_error_and_sleeps(cooldown_path) -> None:
    source = BinancePublicRestSource(
        transport=FakeScanTransport(cooldown_paths=frozenset({cooldown_path}))
    )
    sleep = RecordingSleep()
    pipeline = _pipeline(
        source,
        fake_firing_assembly(side=Side.LONG),
        _config(),
        retry_policy=CooldownRetryPolicy(base_seconds=0.01, cap_seconds=0.01, max_attempts=2),
        sleep=sleep,
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.error is not None
    assert outcome.error.startswith("cooldown_exhausted:http_429")
    assert len(sleep.waits) == 1  # one retry consumed the pure policy verdict


class _CooldownOnceTransport:
    """Return HTTP 429 for ``cooldown_path`` on the first hit, then delegate (200)."""

    def __init__(self, inner: FakeScanTransport, cooldown_path: str) -> None:
        self._inner = inner
        self._cooldown_path = cooldown_path
        self._fired = False
        self.requests = inner.requests

    def fetch(self, request):
        if urlsplit(request.url).path == self._cooldown_path and not self._fired:
            self._fired = True
            self.requests.append(request)
            return TransportResponse(429, "", (), BASE, RECEIVED_MONOTONIC)
        return self._inner.fetch(request)


def test_cooldown_retry_then_success() -> None:
    source = BinancePublicRestSource(
        transport=_CooldownOnceTransport(FakeScanTransport(), PREMIUM_INDEX_PATH)
    )
    sleep = RecordingSleep()
    pipeline = _pipeline(
        source,
        fake_firing_assembly(side=Side.LONG),
        _config(),
        retry_policy=CooldownRetryPolicy(base_seconds=0.01, cap_seconds=0.01, max_attempts=3),
        sleep=sleep,
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.error is None
    assert outcome.candidate_opinions == 1
    assert outcome.deferred == 1
    assert len(sleep.waits) == 1


# ── connection-failure (TransportNetworkError) retry — network 순단 복원력 Fix③ ──


class _NetworkFailTransport:
    """Raise ``TransportNetworkError`` for ``path`` — once (then delegate 200) or on every hit."""

    def __init__(self, inner: FakeScanTransport, path: str, *, always: bool) -> None:
        self._inner = inner
        self._path = path
        self._always = always
        self._fired = False
        self.requests = inner.requests

    def fetch(self, request):
        if urlsplit(request.url).path == self._path and (self._always or not self._fired):
            self._fired = True
            self.requests.append(request)
            raise TransportNetworkError(request.url, reason="connection reset by peer")
        return self._inner.fetch(request)


def test_network_error_retry_then_success() -> None:
    """A one-shot wire blip is absorbed WITHIN the tick — the symbol still publishes its mark."""
    source = BinancePublicRestSource(
        transport=_NetworkFailTransport(FakeScanTransport(), PREMIUM_INDEX_PATH, always=False)
    )
    sleep = RecordingSleep()
    pipeline = _pipeline(
        source, fake_firing_assembly(side=Side.LONG), _config(), sleep=sleep
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.error is None  # the retry recovered the blip
    assert outcome.candidate_opinions == 1
    assert len(sleep.waits) == 1  # exactly one short network backoff consumed


def test_network_error_exhaustion_isolates_the_symbol() -> None:
    """A SUSTAINED connection failure exhausts the small retry budget and isolates the symbol."""
    source = BinancePublicRestSource(
        transport=_NetworkFailTransport(FakeScanTransport(), PREMIUM_INDEX_PATH, always=True)
    )
    sleep = RecordingSleep()
    pipeline = _pipeline(
        source, fake_firing_assembly(side=Side.LONG), _config(), sleep=sleep
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.error is not None
    assert outcome.error.startswith("network_exhausted")
    assert len(sleep.waits) == _NETWORK_RETRY_MAX_ATTEMPTS - 1  # retries before isolation


def test_network_retry_never_sleeps_past_the_tick_deadline() -> None:
    """BUDGET GUARD: a hard outage must not let the retry loop overrun the scan-tick deadline.

    With the clock already at the deadline edge, the first backoff would cross it -> isolate
    immediately WITHOUT sleeping (the next 30s cadence retries the symbol fresh; the kill-side Fix①
    is the backstop for a sustained outage — the retry must never itself hang the tick).
    """
    source = BinancePublicRestSource(
        transport=_NetworkFailTransport(FakeScanTransport(), PREMIUM_INDEX_PATH, always=True)
    )
    sleep = RecordingSleep()
    pipeline = _pipeline(
        source,
        fake_firing_assembly(side=Side.LONG),
        _config(),
        sleep=sleep,
        monotonic=lambda: 20.9,  # any backoff would cross the 21.0 deadline
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.error.startswith("network_exhausted")
    assert sleep.waits == []  # never slept past the tick budget


# ── runtime deadline fix (was `started`, immediate expiry) ──


class _RecordingScan:
    def __init__(self) -> None:
        self.tick = None

    async def run_scan(self, tick: TickContext) -> ScanReport:
        self.tick = tick
        return ScanReport(tick_id=tick.tick_id, outcomes=())


def _run_once_and_capture(config: RuntimeConfig) -> TickContext:
    async def exercise() -> TickContext:
        boot = BootSpy()
        scan = _RecordingScan()
        controller = RuntimeController(
            config=config,
            boot=boot,
            workers=WorkerSpy(boot.events),
            scan_runner=scan.run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        await controller.start()
        await controller.run_once_scan()
        await controller.stop("test")
        return scan.tick

    return asyncio.run(exercise())


def test_run_once_scan_deadline_uses_default_timeout_not_start() -> None:
    tick = _run_once_and_capture(_config())
    assert tick.deadline_monotonic == tick.started_monotonic + DEFAULT_SCAN_TIMEOUT_SECONDS
    assert tick.deadline_monotonic > tick.started_monotonic


def test_run_once_scan_deadline_honors_configured_timeout() -> None:
    tick = _run_once_and_capture(_config(tuning={APP_SCAN_TIMEOUT_KEY: 12.0}))
    assert tick.deadline_monotonic == tick.started_monotonic + 12.0


# ── scan cadence dial registration/coherence ──


@pytest.mark.parametrize(
    "key, default",
    (
        (APP_SCAN_INTERVAL_KEY, DEFAULT_SCAN_INTERVAL_SECONDS),
        (APP_SCAN_TIMEOUT_KEY, DEFAULT_SCAN_TIMEOUT_SECONDS),
    ),
)
def test_scan_dial_default_sits_within_registered_bounds(key, default) -> None:
    lower, upper = NUMERIC_TUNING_BOUNDS[key]
    assert lower < default <= upper


def test_runtime_config_accepts_registered_scan_dials() -> None:
    config = _config(
        tuning={APP_SCAN_INTERVAL_KEY: 45.0, APP_SCAN_TIMEOUT_KEY: 25.0}
    )
    assert config.numeric_tuning[APP_SCAN_INTERVAL_KEY] == 45.0
    assert config.numeric_tuning[APP_SCAN_TIMEOUT_KEY] == 25.0


def test_out_of_bounds_scan_dial_is_rejected() -> None:
    with pytest.raises(ValueError, match="outside registered bounds"):
        _config(tuning={APP_SCAN_TIMEOUT_KEY: 9999.0})


# ── I-3b: scan -> ScenarioStore persistence (materialized candidate is stored) ──


def test_scan_without_store_leaves_stored_count_zero(tmp_path) -> None:
    pipeline = _pipeline(fake_source(), fake_materializing_assembly(), _config())
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    assert report.outcomes[0].materialized == 1
    assert report.outcomes[0].stored == 0
    assert report.total_stored == 0


def test_scan_persists_materialized_candidate_and_is_replay_safe(tmp_path) -> None:
    store = SqliteScenarioStore(tmp_path / "scenarios.db")
    pipeline = _pipeline(
        fake_source(),
        fake_materializing_assembly(),
        _config(),
        scenario_store=store,
    )
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    report = asyncio.run(pipeline.run_scan(tick))

    outcome = report.outcomes[0]
    assert outcome.materialized == 1
    assert outcome.stored == 1
    assert report.total_stored == 1
    stored = store.active_scenarios(BASE)
    assert len(stored) == 1
    assert stored[0].candidate.scenario_id.startswith("scenario-")
    assert stored[0].candidate.scenario_id != "scn-1"  # policy-bound authority identity

    # A second identical scan re-materializes the same scenario; the UNIQUE store write
    # ignores the duplicate (replay-safe) so nothing new is persisted.
    replay = asyncio.run(pipeline.run_scan(tick))
    assert replay.outcomes[0].materialized == 1
    assert replay.outcomes[0].stored == 0
    assert len(store.active_scenarios(BASE)) == 1


# ── I-3b: watch-loop cadence dial (registered like the scan dials, consumed by I-4) ──


def test_watch_dial_default_sits_within_registered_bounds() -> None:
    lower, upper = NUMERIC_TUNING_BOUNDS[APP_WATCH_INTERVAL_KEY]
    assert lower < DEFAULT_WATCH_INTERVAL_SECONDS <= upper


def test_runtime_config_accepts_registered_watch_dial() -> None:
    config = _config(tuning={APP_WATCH_INTERVAL_KEY: 12.0})
    assert config.numeric_tuning[APP_WATCH_INTERVAL_KEY] == 12.0


# ── scan-tick observability (대표님 2026-07-21: 왜 시나리오가 0인가를 로그로) ──────────────────


def test_scan_summary_logs_one_line_per_tick_with_defer_reason_counts(caplog) -> None:
    """The funnel + WHY it narrowed must be visible in the log, not only in SQLite.

    Locks: exactly ONE summary line per tick (no per-symbol spam) and the DEFER/REJECT reason
    codes actually appearing in it — that code never left the materializer before.
    """
    pipeline = _pipeline(fake_source(), fake_firing_assembly(side=Side.LONG), _config())
    tick = TickContext(tick_id="t-log", started_monotonic=1.0, deadline_monotonic=21.0)

    with caplog.at_level("INFO", logger="auto_trade.app.scan"):
        report = asyncio.run(pipeline.run_scan(tick))

    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "auto_trade.app.scan" and record.getMessage().startswith("scan[")
    ]
    assert len(lines) == 1
    line = lines[0]
    assert "t-log" in line
    assert "deferred=1" in line
    assert "required_anchor_missing" in line
    assert "defer:" in line
    # The counters in the line agree with the report the pipeline actually returned.
    assert f"materialized={report.total_materialized}" in line
    assert f"stored={report.total_stored}" in line


def test_scan_summary_logging_does_not_change_any_scan_decision() -> None:
    """Pure observation: the report is byte-identical whether or not the log is emitted."""
    import logging

    config = _config()
    tick = TickContext(tick_id="t1", started_monotonic=1.0, deadline_monotonic=21.0)

    with_logging = asyncio.run(
        _pipeline(fake_source(), fake_materializing_assembly(), config).run_scan(tick)
    )
    logging.getLogger("auto_trade.app.scan").disabled = True
    try:
        without_logging = asyncio.run(
            _pipeline(fake_source(), fake_materializing_assembly(), config).run_scan(tick)
        )
    finally:
        logging.getLogger("auto_trade.app.scan").disabled = False

    assert with_logging == without_logging


def test_scan_summary_survives_an_unformattable_report(caplog) -> None:
    """Telemetry must never abort a scan tick (the log call is inside a swallow)."""
    pipeline = _pipeline(fake_source(), fake_materializing_assembly(), _config())

    class _Exploding:
        def __getattr__(self, name):
            raise RuntimeError("boom")

    with caplog.at_level("DEBUG", logger="auto_trade.app.scan"):
        pipeline._log_scan_summary(_Exploding(), Counter())  # must not raise
