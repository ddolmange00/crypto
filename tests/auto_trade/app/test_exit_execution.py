"""Slice 41 exit tick: the protective-close lane closes open positions on a closed candle.

Drives the REAL wired ports (``build_runtime``) so a scenario walks the whole chain to an open
shadow position with a STOP+TP bracket, then publishes a closed M3 candle that crosses one
bracket leg and runs ``ExitExecutionPipeline.run_once``:

  * a candle that crosses the take-profit closes the position at a WINNING net_r (>0) — the
    loss-only calibration-sample bias this slice fixes (before it, only stop-outs could settle);
  * a candle that crosses the invalidation stop closes it at a LOSING net_r (<0);
  * either way the OCO sibling leg is CANCELED in the SAME batch and the ledger auto-settles;
  * re-applying the same candle after the close is a no-op (the closed position is excluded).

Safety: no real venue, no signing. Every close is a public-book candle simulation of an
already-armed protective bracket; nothing here can place a real order, widen a stop, or ask 06.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.entry_service import _client_order_id
from auto_trade.app.exit_execution import ExitExecutionPipeline
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.execution.models import OrderAction, OrderKind
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    FundingSettlementFact,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.strategies.models import Side

from tests.auto_trade.app.test_shadow_e2e_smoke import (
    _boot,
    _build,
    _config,
    _run_pinned_scan,
    _walk_leg_to_intent,
)
from tests.auto_trade.scan_fixtures import BASE, BASE_PRICE

# The materialized fixture scenario is LONG with these coordinates — **derived from the one
# place that owns them** (``scan_fixtures.SatisfiableAnchorBlueprint``), not re-typed: entry band
# [BASE*0.9995, BASE] = [63968, 64000], invalidation stop BASE*0.997 = 63808, payoff target
# BASE*1.011 = 64704. U13 rescaled that blueprint to the synthetic tape's real scale (the old
# [63000, 64000]/62000/66500 coordinates were a 3.1% stop that no weapon emits) and the gate
# leaves this stop where the blueprint put it — ``_open_bracketed_position`` asserts exactly that
# below, so a future coordinate change fails loudly here instead of drifting silently.
_STOP_PRICE = BASE_PRICE * 0.997
_TARGET_PRICE = BASE_PRICE * 1.011
_EXIT_NOW = BASE + timedelta(minutes=6)

#: 이 파일의 모든 캔들은 위 브래킷을 기준으로 정의한다 — "목표를 넘는 봉 / 스톱을 깨는 봉 /
#: 브래킷 안에 머무는 봉" 세 모양이고, 좌표가 다시 바뀌면 이 세 줄만 따라오면 된다.
_TP_CROSSING = dict(open_=64300.0, high=64900.0, low=64100.0, close=64850.0)
_STOP_CROSSING = dict(open_=63900.0, high=63950.0, low=63700.0, close=63750.0)
_INSIDE = dict(open_=63900.0, high=64100.0, low=63850.0, close=63950.0)


def _open_bracketed_position(tmp_path, *, entry_limits=None):
    """Open one real shadow LONG position with its STOP+TP bracket armed (whole chain)."""
    config = _config()
    if entry_limits is not None:
        # All admission/target/risk producers use the same FIRST-root policy.
        fields = ("max_trade_risk_fraction", "max_portfolio_heat_fraction",
                  "max_cluster_heat_fraction", "max_total_margin_fraction",
                  "max_symbol_notional_fraction")
        tuning = {f"risk.{name}": getattr(entry_limits, name) for name in fields}
        tuning.update({f"risk.style_base_r_{style}": value
                       for style, value in entry_limits.style_base_r.items()})
        config = replace(config, numeric_tuning={**config.numeric_tuning, **tuning})
    assembled, weapons, _transport = _build(tmp_path, config=config)
    _boot(assembled)
    _run_pinned_scan(assembled, weapons, config)
    snapshots = assembled.snapshot_registry.latest()
    intents = _walk_leg_to_intent(assembled, weapons, snapshots)
    assert len(intents) == 1
    intent = intents[0]
    report = assembled.ticks._entry_pipeline.run_once(BASE)
    assert report.filled == 1
    client_order_id = _client_order_id(intent)
    entry_projection = assembled.effect_store.read_projection(client_order_id)
    assert entry_projection.status is ExecutionStatus.FILLED
    # Both bracket legs are armed NEW (the loss-only bias fix places a TP alongside the stop).
    stop = assembled.effect_store.read_projection(f"protect:{client_order_id}")
    take_profit = assembled.effect_store.read_projection(f"take-profit:{client_order_id}")
    assert stop.status is ExecutionStatus.NEW
    assert take_profit.status is ExecutionStatus.NEW
    # The coordinates every candle below is written against. Asserting them HERE means a blueprint
    # rescale (or a structural-stop widening) shows up as one failure in the fixture rather than as
    # a dozen unexplained fill-price mismatches spread across the file.
    position = assembled.effect_store.read_open_protective_positions()[0]
    armed = {leg.order_kind: leg for leg in position.protective_legs}
    assert armed[OrderKind.STOP_MARKET].stop_price == pytest.approx(_STOP_PRICE)
    assert armed[OrderKind.TAKE_PROFIT_MARKET].take_profit_price == pytest.approx(_TARGET_PRICE)
    return assembled, intent, client_order_id, entry_projection


def _candle_snapshot(symbol, *, open_, high, low, close):
    """A SymbolSnapshot carrying one closed M3 candle (open_time>=fill activation @ BASE)."""
    candle = CandleBar(
        open_time=BASE,
        close_time=BASE + timedelta(minutes=3),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=12.0,
    )
    watermark = BASE + timedelta(minutes=6)
    return SymbolSnapshot(
        frame_id=f"exit-frame:{symbol}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("exit-test",), BASE, 1
        ),
    )


class _RecordingBackfill:
    """Programmable ProtectiveBackfillSource stub: records every call, returns bars or raises.

    The default (no bars, no error) makes any UNEXPECTED hole loud: a gap the test did not stage
    returns an empty series, fails the lane's coverage predicate, and the close defers — the
    asserting test then fails on ``closed == 0`` instead of silently passing.
    """

    def __init__(self, bars=(), error: Exception | None = None) -> None:
        self.bars = tuple(bars)
        self.error = error
        self.calls: list[tuple[str, Timeframe, object, object]] = []

    def closed_candles(self, symbol, timeframe, start_open, end_open):
        self.calls.append((symbol, timeframe, start_open, end_open))
        if self.error is not None:
            raise self.error
        return self.bars


def _exit_pipeline(assembled, *, latency_adverse_move_bps: float = 0.0, backfill=None):
    # Mechanics tests pin trigger/settlement behavior with λ=0 so exact-price assertions stay
    # meaningful; the B4 S2-1 protective taker economics (λ + carried fee/role) have their own
    # dedicated test below with an explicit λ.
    return ExitExecutionPipeline(
        effect_store=assembled.effect_store,
        snapshot_source=assembled.snapshot_registry,
        lease_store=assembled.ownership_store,
        backfill_source=backfill if backfill is not None else _RecordingBackfill(),
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=latency_adverse_move_bps,
    )


def test_take_profit_candle_closes_position_at_a_winning_net_r(tmp_path) -> None:
    # THE bias-fix evidence: a take-profit exit is now recordable (net_r>0), not only stops.
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)

    # A candle whose high crosses the target (64704) but whose low never reaches the stop.
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_TP_CROSSING)
    )

    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.position_errors == ()
    assert report.open_positions == 1
    assert report.closed == 1

    # LEDGER: the position is fully closed; the take-profit leg settled a WINNING net_r.
    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item
        for item in fills
        if item.client_order_id == f"take-profit:{client_order_id}"
    )
    assert close_fill.action is OrderAction.PROTECT
    assert close_fill.net_r is not None
    assert close_fill.net_r > 0
    # The TP clamps to the trigger price (windfall-free), so it fills at the target, not the
    # candle high.
    assert close_fill.price == pytest.approx(_TARGET_PRICE)

    # The stop sibling was CANCELED in the same batch (OCO), never filled.
    stop = assembled.effect_store.read_projection(f"protect:{client_order_id}")
    assert stop.status is ExecutionStatus.CANCELED
    assert stop.cumulative_filled_quantity == 0.0


def test_stop_candle_closes_position_at_a_losing_net_r(tmp_path) -> None:
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)

    # A candle whose low crosses the stop (63808) but whose high never reaches the target.
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_STOP_CROSSING)
    )

    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.closed == 1

    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item for item in fills if item.client_order_id == f"protect:{client_order_id}"
    )
    assert close_fill.action is OrderAction.PROTECT
    assert close_fill.net_r is not None
    assert close_fill.net_r < 0

    # The take-profit sibling was CANCELED in the same batch (OCO), never filled.
    take_profit = assembled.effect_store.read_projection(f"take-profit:{client_order_id}")
    assert take_profit.status is ExecutionStatus.CANCELED
    assert take_profit.cumulative_filled_quantity == 0.0


def test_rearmed_sibling_clock_close_batch_still_commits(tmp_path) -> None:
    """grok S1 (2026-07-28, model-independent REFUTE): the per-leg CANCEL clamp alone left the
    close batch dead end-to-end. With the STOP re-armed AFTER the replayed bar (an 08 re-arm
    stamps the fresh leg at wall-clock now), the FILLED TP carries the bar's market fact while
    the sibling CANCEL carries the later re-arm clock — and record_execution_batch's old
    completeness invariant ("share one market fact") rejected the mixed-stamp batch every tick,
    forever. The invariant now anchors on the FILLED market fact: siblings may be stamped
    at/after it (their own clock), never before."""
    import sqlite3

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)

    # An 08 re-arm mints the protective leg's clock at wall-clock now — AFTER the bar this exit
    # tick replays. Stamp that state on the leg's durable clock (the projection row).
    rearm_at = BASE + timedelta(hours=2)
    connection = sqlite3.connect(assembled.effect_store._path)
    try:
        connection.execute(
            "UPDATE execution_projections SET last_observed_at = ? WHERE client_order_id = ?",
            (rearm_at.isoformat(), f"protect:{client_order_id}"),
        )
        connection.commit()
    finally:
        connection.close()

    # The TP crosses on a bar BACKDATED relative to the re-armed stop clock. The tick itself runs
    # AFTER the re-arm (production shape: a re-arm is always in the tick's past, so the lease
    # window at tick time covers the clamped cancel instant).
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_TP_CROSSING)
    )

    report = _exit_pipeline(assembled).run_once(rearm_at + timedelta(minutes=6))
    assert report.position_errors == ()
    assert report.closed == 1

    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    stop = assembled.effect_store.read_projection(f"protect:{client_order_id}")
    assert stop.status is ExecutionStatus.CANCELED
    # The cancel kept the re-armed leg's clock (never regressed) — and the batch committed anyway.
    assert stop.last_observed_at == rearm_at


def test_reapplying_the_same_candle_is_idempotent_no_double_close(tmp_path) -> None:
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_TP_CROSSING)
    )
    pipeline = _exit_pipeline(assembled)

    first = pipeline.run_once(_EXIT_NOW)
    assert first.closed == 1

    # The position is now closed (its legs are terminal), so the reader excludes it: a second
    # tick against the same latest candle finds nothing to close — no double settlement.
    second = pipeline.run_once(_EXIT_NOW + timedelta(seconds=5))
    assert second.open_positions == 0
    assert second.closed == 0
    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    winning_fills = [
        item
        for item in assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
        if item.client_order_id == f"take-profit:{client_order_id}"
    ]
    assert len(winning_fills) == 1


def test_non_triggering_candle_leaves_the_position_open(tmp_path) -> None:
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    # A candle strictly inside the bracket (never reaches stop or target).
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_INSIDE)
    )

    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.open_positions == 1
    assert report.closed == 0
    account = assembled.effect_store.read_shadow_account()
    assert len(account.open_positions) == 1
    # The bracket stays armed (both legs still NEW).
    assert (
        assembled.effect_store.read_projection(f"protect:{client_order_id}").status
        is ExecutionStatus.NEW
    )
    assert (
        assembled.effect_store.read_projection(f"take-profit:{client_order_id}").status
        is ExecutionStatus.NEW
    )


def test_reader_returns_the_full_bracket_material(tmp_path) -> None:
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)
    positions = assembled.effect_store.read_open_protective_positions()
    assert len(positions) == 1
    position = positions[0]
    assert position.entry_client_order_id == client_order_id
    assert position.scenario_id == intent.scenario_id
    assert position.symbol == intent.symbol
    assert position.position_side is Side.LONG
    kinds = {leg.order_kind for leg in position.protective_legs}
    assert kinds == {OrderKind.STOP_MARKET, OrderKind.TAKE_PROFIT_MARKET}
    stop_leg = next(
        leg for leg in position.protective_legs if leg.order_kind is OrderKind.STOP_MARKET
    )
    tp_leg = next(
        leg
        for leg in position.protective_legs
        if leg.order_kind is OrderKind.TAKE_PROFIT_MARKET
    )
    assert stop_leg.stop_price == pytest.approx(_STOP_PRICE)
    assert tp_leg.take_profit_price == pytest.approx(_TARGET_PRICE)


def test_no_open_positions_is_a_clean_no_op(tmp_path) -> None:
    assembled, _weapons, _transport = _build(tmp_path)
    _boot(assembled)
    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.open_positions == 0
    assert report.closed == 0
    assert report.position_errors == ()


def _funding_pnl(effect_store) -> float:
    import sqlite3

    connection = sqlite3.connect(effect_store._path)
    try:
        connection.row_factory = sqlite3.Row
        return float(
            connection.execute(
                "SELECT funding_pnl FROM shadow_account_state WHERE singleton_id = 1"
            ).fetchone()["funding_pnl"]
        )
    finally:
        connection.close()


def _far_future_close_snapshot(
    symbol, *, open_, high, low, close, mark, funding, mark_event_time=None
):
    """A closing candle 8h+ after the entry (crosses a funding boundary), carrying mark + funding.

    ``mark_event_time`` is the market-observation instant stamped on the mark/rate fields. It defaults
    to the candle's close instant so the funding catch-up's no-lookahead gate (mark observed <= close)
    passes; a value AFTER the close_time exercises the SKIP branch (a post-close mark is a lookahead).
    """
    from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed

    far_open = BASE + timedelta(hours=8, minutes=1)
    close_time = far_open + timedelta(minutes=3)
    candle = CandleBar(
        open_time=far_open,
        close_time=close_time,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=12.0,
    )
    watermark = far_open + timedelta(minutes=6)
    event_time = close_time if mark_event_time is None else mark_event_time
    funding_boundary = BASE.replace(hour=16, minute=0, second=0, microsecond=0)
    meta = FieldMeta(
        source="exit-test",
        event_time=event_time,
        received_time=watermark,
        received_monotonic=1.0,
        sequence=1,
        quality=FieldQuality.VALID,
    )
    return SymbolSnapshot(
        frame_id=f"exit-frame:{symbol}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={
            "mark": Observed(value=mark, meta=meta),
            "funding_rate": Observed(value=funding, meta=meta),
        },
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("exit-test",), BASE, 1
        ),
        funding_settlements=(
            FundingSettlementFact(
                settlement_at=funding_boundary,
                funding_rate=funding,
                mark_price=mark,
                available_at=event_time,
                source="exit-test-funding-history",
            ),
        ),
    )


_M3 = timedelta(minutes=3)


def _m3_bars(start, count, **shape):
    """``count`` contiguous in-bracket M3 bars from ``start`` (never cross the stop or the TP)."""
    open_, high, low, close = (
        {**_INSIDE, **shape}[name] for name in ("open_", "high", "low", "close")
    )
    return tuple(
        CandleBar(
            open_time=start + index * _M3,
            close_time=start + (index + 1) * _M3,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=5.0,
        )
        for index in range(count)
    )


def _staged_gap(assembled, first_open):
    """The exact ``(gap_start, missing)`` the lane will derive for a window starting at ``first_open``.

    Mirrors the lane's own grid derivation (multiples of the interval back from the window's first
    bar, resumed from the earliest leg activation) so a staged back-fill is contiguous by
    construction and the test does not hard-code the fixture's activation instant.
    """
    position = assembled.effect_store.read_open_protective_positions()[0]
    earliest = min(
        value
        for value in (leg.projection.last_observed_at for leg in position.protective_legs)
        if value is not None
    )
    missing = (first_open - earliest) // _M3
    return first_open - missing * _M3, missing


def _late_candle_snapshot(symbol, *, open_time, open_, high, low, close):
    """A SymbolSnapshot whose ONE closed M3 bar opens at ``open_time`` (a resumed, late window)."""
    candle = CandleBar(
        open_time=open_time,
        close_time=open_time + _M3,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=12.0,
    )
    watermark = open_time + timedelta(minutes=6)
    return SymbolSnapshot(
        frame_id=f"exit-frame-late:{symbol}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("exit-test",), BASE, 1
        ),
    )


def test_exit_close_catches_up_funding_boundary_before_retiring_position(tmp_path) -> None:
    # F: the exit worker and the manage worker run on independent loops, so a funding boundary crossed
    # just before a protective close may not have been accrued by a manage tick yet. Once the close
    # retires the position row the accrual no-ops forever and that boundary's funding is lost. The exit
    # close must catch up any boundary <= the close instant FIRST (idempotent). Here a LONG position
    # is held from BASE across an 8h boundary and then take-profit-closed with a positive funding rate;
    # the boundary funding (LONG pays a positive rate) must land in the durable equity ledger.
    assembled, intent, client_order_id, _ep = _open_bracketed_position(tmp_path)
    assert _funding_pnl(assembled.effect_store) == pytest.approx(0.0)

    snapshot = _far_future_close_snapshot(
        intent.symbol, **_TP_CROSSING,
        mark=64000.0, funding=0.0001,
    )
    assembled.snapshot_registry.publish(snapshot)
    now = snapshot.coherent_watermark

    # The 8h jump is, to the gap-aware lane, an 8h observation hole — stage its closed bars so
    # the close is provable (an unstaged hole now DEFERS instead of gap-filling, by design).
    far_open = snapshot.candles[Timeframe.M3][0].open_time
    gap_start, missing = _staged_gap(assembled, far_open)
    backfill = _RecordingBackfill(bars=_m3_bars(gap_start, missing))
    report = _exit_pipeline(assembled, backfill=backfill).run_once(now)

    assert report.position_errors == ()
    assert report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # The crossed boundary's funding was settled BEFORE the close retired the position (pre-fix it was
    # lost -> 0.0). LONG pays a positive funding rate, so the equity ledger moves negative.
    assert _funding_pnl(assembled.effect_store) < 0.0


def test_exit_close_skips_funding_catch_up_when_mark_observed_after_close(tmp_path) -> None:
    # C (S0 no-lookahead): the exit close replays a PAST candle, so the coherent snapshot's mark/rate
    # is normally observed AFTER that backdated close. Settling the crossed boundary with such a
    # post-close mark and stamping it at the close would fold future market information into the close's
    # net-R. The catch-up must SKIP when the mark's market ``event_time`` is after the close instant —
    # an honest under-count. Pre-fix this settled the boundary anyway (funding_pnl < 0); the gate now
    # leaves the equity ledger untouched.
    assembled, intent, _client_order_id, _ep = _open_bracketed_position(tmp_path)
    assert _funding_pnl(assembled.effect_store) == pytest.approx(0.0)

    far_open = BASE + timedelta(hours=8, minutes=1)
    snapshot = _far_future_close_snapshot(
        intent.symbol, **_TP_CROSSING,
        mark=64000.0, funding=0.0001,
        # Mark observed 3 minutes AFTER the candle closed -> a post-close (lookahead) mark.
        mark_event_time=far_open + timedelta(minutes=6),
    )
    assembled.snapshot_registry.publish(snapshot)

    gap_start, missing = _staged_gap(assembled, far_open)
    backfill = _RecordingBackfill(bars=_m3_bars(gap_start, missing))
    report = _exit_pipeline(assembled, backfill=backfill).run_once(snapshot.coherent_watermark)

    assert report.position_errors == ()
    assert report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # No lookahead settlement: the boundary funding is honestly under-counted, not fabricated at close.
    assert _funding_pnl(assembled.effect_store) == pytest.approx(0.0)


def test_protective_close_pays_adverse_lambda_and_carries_taker_fee_end_to_end(tmp_path) -> None:
    """B4 감사 S2-1 e2e 잠금 (grok): λ≠0 이 파이프라인→시뮬→record_execution_batch→원장까지
    흐른다 — TP 트리거 clamp 가격 위에 λ 불리(매도청산=아래로)가 실리고, 원장 수수료는 폴백이
    아니라 이벤트 자신의 taker fee 다 (λ 반영 체결가 기준이라 두 값이 미세하게 다르다)."""
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_TP_CROSSING)
    )

    report = _exit_pipeline(assembled, latency_adverse_move_bps=10.0).run_once(_EXIT_NOW)
    assert report.position_errors == ()
    assert report.closed == 1

    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item for item in fills if item.client_order_id == f"take-profit:{client_order_id}"
    )
    expected_price = _TARGET_PRICE * (1.0 - 10.0 / 10_000)
    assert close_fill.price == pytest.approx(expected_price, rel=1e-12)
    assert close_fill.price < _TARGET_PRICE  # 매도 청산: λ 는 항상 불리(아래) 방향
    assert close_fill.fee_quote == pytest.approx(
        close_fill.quantity * expected_price * assembled.effect_store.shadow_fee_rate,
        rel=1e-9,
    )


# ── Gap back-fill (2026-07-27 관측공백 갭체결 근본수정) ────────────────────────────────
# The measured defect: after a ~2h observation gap the resumed window's FIRST bar had already
# opened through three resting stops, so all three filled at that bar's gap-through OPEN
# (0.20~0.32% worse than the stop) while the bars that really crossed — hours earlier — were
# never evaluated. These tests pin the fix: the lane back-fills the hole and settles on the TRUE
# first crossing bar, and when the hole cannot be proven complete it DEFERS instead.

_GAP_WINDOW_OPEN = BASE + timedelta(minutes=60)
_GAP_NOW = _GAP_WINDOW_OPEN + timedelta(minutes=10)
#: 재개된 창의 봉 — 스톱(63808) **아래에서 열린다**(결함의 체결 자리).
_GAP_THROUGH_OPEN = dict(open_=63700.0, high=63750.0, low=63600.0, close=63650.0)


def _publish_gap_through_window(assembled, symbol) -> None:
    """The resumed late window: its one bar opens BELOW the stop (the defect's fill site)."""
    assembled.snapshot_registry.publish(
        _late_candle_snapshot(
            symbol,
            open_time=_GAP_WINDOW_OPEN,
            **_GAP_THROUGH_OPEN,
        )
    )


def test_gap_hole_backfilled_close_fills_at_true_crossing_bar_not_gap_open(tmp_path) -> None:
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    _publish_gap_through_window(assembled, intent.symbol)

    gap_start, missing = _staged_gap(assembled, _GAP_WINDOW_OPEN)
    assert missing >= 2  # a real multi-bar hole, or the scenario is not exercising the fix
    # The blind stretch: in-bracket bars, then the TRUE first crossing bar — it opens ABOVE the
    # stop and prints through it, so a real exchange fills AT the stop, not at any later open.
    crossing = CandleBar(
        open_time=gap_start + (missing - 1) * _M3,
        close_time=gap_start + missing * _M3,
        open=63850.0,          # 스톱 위에서 열려
        high=63880.0,
        low=63780.0,           # 스톱을 뚫고 내려갔다 -> 거래소는 스톱 가격에 체결한다
        close=63820.0,
        volume=5.0,
    )
    backfill = _RecordingBackfill(bars=_m3_bars(gap_start, missing - 1) + (crossing,))

    report = _exit_pipeline(assembled, backfill=backfill).run_once(_GAP_NOW)
    assert report.position_errors == ()
    assert report.closed == 1
    assert backfill.calls == [(intent.symbol, Timeframe.M3, gap_start, _GAP_WINDOW_OPEN)]

    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item for item in fills if item.client_order_id == f"protect:{client_order_id}"
    )
    # AT the stop, ON the true crossing bar — never the resumed bar's gap-through open (63700).
    assert close_fill.price == pytest.approx(_STOP_PRICE)
    assert close_fill.observed_at == crossing.close_time


def test_gap_backfilled_true_gap_open_still_fills_at_that_bars_open(tmp_path) -> None:
    # A REAL gap inside the blind stretch (the bar itself opened through the stop) keeps the
    # exchange-equivalent worse fill at ITS open — back-fill recovers reality, it never beautifies it.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    _publish_gap_through_window(assembled, intent.symbol)

    gap_start, missing = _staged_gap(assembled, _GAP_WINDOW_OPEN)
    gapped = CandleBar(
        open_time=gap_start + (missing - 1) * _M3,
        close_time=gap_start + missing * _M3,
        open=63790.0,          # 이 봉 자체가 스톱(63808) 아래에서 열렸다 = 진짜 갭
        high=63850.0,
        low=63760.0,
        close=63800.0,
        volume=5.0,
    )
    backfill = _RecordingBackfill(bars=_m3_bars(gap_start, missing - 1) + (gapped,))

    report = _exit_pipeline(assembled, backfill=backfill).run_once(_GAP_NOW)
    assert report.closed == 1
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item for item in fills if item.client_order_id == f"protect:{client_order_id}"
    )
    assert close_fill.price == pytest.approx(gapped.open)
    assert close_fill.observed_at == gapped.close_time


def test_gap_backfill_failure_or_short_coverage_defers_the_close(tmp_path) -> None:
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    _publish_gap_through_window(assembled, intent.symbol)
    gap_start, missing = _staged_gap(assembled, _GAP_WINDOW_OPEN)
    position_id = assembled.effect_store.read_shadow_account().open_positions[0].position_id

    # Fetch failure: the hole cannot be proven — the close DEFERS (no error, no fill, bracket armed).
    failing = _RecordingBackfill(error=RuntimeError("fapi unreachable"))
    report = _exit_pipeline(assembled, backfill=failing).run_once(_GAP_NOW)
    assert report.position_errors == ()
    assert report.closed == 0
    assert failing.calls  # it DID try

    # Short coverage (one bar missing): same defer — a partial market must never settle a close.
    short = _RecordingBackfill(bars=_m3_bars(gap_start, missing - 1))
    report = _exit_pipeline(assembled, backfill=short).run_once(_GAP_NOW)
    assert report.closed == 0

    # Nothing settled, nothing advanced: both legs still NEW, no watermark was written.
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1
    assert (
        assembled.effect_store.read_projection(f"protect:{client_order_id}").status
        is ExecutionStatus.NEW
    )
    assert assembled.effect_store.read_protective_eval_watermark(position_id) is None


def test_contiguous_window_never_calls_backfill(tmp_path) -> None:
    # The steady state (bot alive every bar): no hole, no fetch — behaviour is the pre-fix lane's.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_STOP_CROSSING)
    )
    backfill = _RecordingBackfill()
    report = _exit_pipeline(assembled, backfill=backfill).run_once(_EXIT_NOW)
    assert report.closed == 1
    assert backfill.calls == []


def test_no_trigger_run_advances_watermark_and_next_tick_resumes_from_it(tmp_path) -> None:
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    position_id = assembled.effect_store.read_shadow_account().open_positions[0].position_id

    # Tick 1: an in-bracket bar — no trigger, and the judged-through instant becomes durable.
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_INSIDE)
    )
    first = _RecordingBackfill()
    report = _exit_pipeline(assembled, backfill=first).run_once(_EXIT_NOW)
    assert report.closed == 0
    assert assembled.effect_store.read_protective_eval_watermark(position_id) == (
        Timeframe.M3.value,
        BASE + _M3,
    )

    # Tick 2: the next window starts one bar LATER — the lane resumes from the WATERMARK (not the
    # bracket activation), back-fills exactly the one missing bar, and advances again.
    assembled.snapshot_registry.publish(
        _late_candle_snapshot(
            intent.symbol,
            open_time=BASE + 2 * _M3,
            **_INSIDE,
        )
    )
    second = _RecordingBackfill(bars=_m3_bars(BASE + _M3, 1))
    report = _exit_pipeline(assembled, backfill=second).run_once(_EXIT_NOW + timedelta(minutes=6))
    assert report.closed == 0
    assert second.calls == [(intent.symbol, Timeframe.M3, BASE + _M3, BASE + 2 * _M3)]
    assert assembled.effect_store.read_protective_eval_watermark(position_id) == (
        Timeframe.M3.value,
        BASE + 3 * _M3,
    )


def test_watermark_row_dies_with_the_position_on_close(tmp_path) -> None:
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    position_id = assembled.effect_store.read_shadow_account().open_positions[0].position_id

    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, **_INSIDE)
    )
    pipeline = _exit_pipeline(assembled)
    assert pipeline.run_once(_EXIT_NOW).closed == 0
    assert assembled.effect_store.read_protective_eval_watermark(position_id) is not None

    # The closing bar is contiguous with the watermark (no hole), crosses the target, retires the
    # position — and the watermark row dies in the SAME transaction.
    assembled.snapshot_registry.publish(
        _late_candle_snapshot(
            intent.symbol,
            open_time=BASE + _M3,
            **_TP_CROSSING,
        )
    )
    assert pipeline.run_once(_EXIT_NOW + timedelta(minutes=3)).closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    assert assembled.effect_store.read_protective_eval_watermark(position_id) is None


def test_take_profit_crossed_during_the_hole_clamps_to_trigger(tmp_path) -> None:
    # The winner-side mirror: a TP crossed while blind settles ON its bar AT the trigger
    # (windfall-free clamp preserved) — the resumed window is never reached.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _late_candle_snapshot(
            intent.symbol,
            open_time=_GAP_WINDOW_OPEN,
            **_INSIDE,
        )
    )
    gap_start, missing = _staged_gap(assembled, _GAP_WINDOW_OPEN)
    tp_crossing = CandleBar(
        open_time=gap_start + (missing - 1) * _M3,
        close_time=gap_start + missing * _M3,
        open=64650.0,          # 목표(64704) 아래에서 열려 그 위로 뚫는다
        high=64900.0,
        low=64600.0,
        close=64850.0,
        volume=5.0,
    )
    backfill = _RecordingBackfill(bars=_m3_bars(gap_start, missing - 1) + (tp_crossing,))

    report = _exit_pipeline(assembled, backfill=backfill).run_once(_GAP_NOW)
    assert report.closed == 1
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item for item in fills if item.client_order_id == f"take-profit:{client_order_id}"
    )
    assert close_fill.net_r is not None and close_fill.net_r > 0
    assert close_fill.price == pytest.approx(_TARGET_PRICE)
    assert close_fill.observed_at == tp_crossing.close_time


def test_protective_eval_watermark_store_contract(tmp_path) -> None:
    assembled, _weapons, _transport = _build(tmp_path)
    _boot(assembled)
    store = assembled.effect_store
    key = "scenario-x:leg1:BTCUSDT:long"

    assert store.read_protective_eval_watermark(key) is None
    t0 = BASE + _M3
    store.advance_protective_eval_watermark(key, Timeframe.M3.value, t0)
    assert store.read_protective_eval_watermark(key) == (Timeframe.M3.value, t0)
    # MONOTONE: an at/older instant under the same timeframe is a no-op.
    store.advance_protective_eval_watermark(key, Timeframe.M3.value, BASE)
    assert store.read_protective_eval_watermark(key) == (Timeframe.M3.value, t0)
    # A timeframe change re-anchors (the old point does not describe the new cadence).
    store.advance_protective_eval_watermark(key, Timeframe.M1.value, BASE)
    assert store.read_protective_eval_watermark(key) == (Timeframe.M1.value, BASE)
    with pytest.raises(ValueError):
        store.advance_protective_eval_watermark(key, Timeframe.M3.value, datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        store.advance_protective_eval_watermark("   ", Timeframe.M3.value, t0)
    with pytest.raises(ValueError):
        store.read_protective_eval_watermark("   ")


def test_long_hole_is_consumed_in_bounded_chunks_across_ticks(tmp_path, monkeypatch) -> None:
    # Safety S1: the 4s reducer-serialized tick must never inherit a paged fetch storm — a hole
    # wider than one chunk is consumed ONE bounded GET per tick, each chunk committed to the
    # watermark so progress is monotone across ticks (this is also how a first boot after deploy
    # catches up a long-lived position without a giant fetch).
    from auto_trade.app import exit_execution as exit_mod

    monkeypatch.setattr(exit_mod, "_MAX_BACKFILL_BARS_PER_TICK", 2)
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    first_open = BASE + 4 * _M3
    assembled.snapshot_registry.publish(
        _late_candle_snapshot(
            intent.symbol,
            open_time=first_open,
            **_INSIDE,
        )
    )
    gap_start, missing = _staged_gap(assembled, first_open)
    assert missing > 2  # wider than one chunk, or chunking is not exercised
    position_id = assembled.effect_store.read_shadow_account().open_positions[0].position_id

    # Tick 1: ONE chunk is fetched and judged; the window is withheld; the watermark commits the
    # chunk end. Bounded progress — neither a close nor a defer.
    tick1 = _RecordingBackfill(bars=_m3_bars(gap_start, 2))
    r1 = _exit_pipeline(assembled, backfill=tick1).run_once(_GAP_NOW)
    assert r1.closed == 0 and r1.deferred == 0 and r1.position_errors == ()
    assert tick1.calls == [(intent.symbol, Timeframe.M3, gap_start, gap_start + 2 * _M3)]
    assert assembled.effect_store.read_protective_eval_watermark(position_id) == (
        Timeframe.M3.value,
        gap_start + 2 * _M3,
    )

    # Tick 2: resumes at the committed chunk end; the rest fits one chunk, so the window rides
    # along and the watermark lands on the window bar's close.
    rest = missing - 2
    assert rest <= 2
    tick2 = _RecordingBackfill(bars=_m3_bars(gap_start + 2 * _M3, rest))
    r2 = _exit_pipeline(assembled, backfill=tick2).run_once(_GAP_NOW + timedelta(minutes=1))
    assert r2.closed == 0 and r2.deferred == 0
    assert tick2.calls == [(intent.symbol, Timeframe.M3, gap_start + 2 * _M3, first_open)]
    assert assembled.effect_store.read_protective_eval_watermark(position_id) == (
        Timeframe.M3.value,
        first_open + _M3,
    )


def test_backfill_failure_backs_off_before_refetching(tmp_path) -> None:
    # Safety/quant S1: a failed back-fill must not re-fire at the raw 5s tick cadence against a
    # degraded endpoint — the SAME pipeline instance waits out _BACKFILL_RETRY_DELAY, and the
    # deferred count makes the stall operator-visible instead of a warning stream.
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    _publish_gap_through_window(assembled, intent.symbol)
    failing = _RecordingBackfill(error=RuntimeError("fapi unreachable"))
    pipeline = _exit_pipeline(assembled, backfill=failing)

    r1 = pipeline.run_once(_GAP_NOW)
    assert r1.deferred == 1 and r1.position_errors == ()
    assert len(failing.calls) == 1
    # Inside the back-off window: still deferred, but NO new fetch.
    r2 = pipeline.run_once(_GAP_NOW + timedelta(seconds=30))
    assert r2.deferred == 1
    assert len(failing.calls) == 1
    # Past the back-off: it tries again.
    r3 = pipeline.run_once(_GAP_NOW + timedelta(seconds=61))
    assert r3.deferred == 1
    assert len(failing.calls) == 2


def test_build_runtime_wires_the_rest_backfill_source(tmp_path) -> None:
    # Composition contract (the hazard-sizing wiring lesson): the production exit pipeline must
    # hold the REAL rest-backed back-fill adapter — a stub-only surface would leave the fix inert
    # exactly where it matters.
    from auto_trade.app.bootstrap import _RestProtectiveBackfill

    assembled, _weapons, _transport = _build(tmp_path)
    pipeline = assembled.ticks._exit_pipeline
    assert isinstance(pipeline._backfill_source, _RestProtectiveBackfill)
