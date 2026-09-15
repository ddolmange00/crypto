"""42i-g — 08 ADD execution keystone: 06 gate -> 07 fill -> blend -> ADD-parented re-arm -> close.

Drives the REAL wired effect store + exit lane on an open LONG position and executes an assembled
ADD intent through ``ManageExecutionPipeline`` (the SAME 06 evaluator + 07 prepare/claim/fill the
entry lane uses; the calibration edge + portfolio snapshot are injected as controlled fakes so the
test is deterministic without a graduated calibration history). It verifies the ENTRY+ADD blended
protection contract this slice completes:

  * the ADD folds into ONE position row (blended average entry, ``position_version`` + 1);
  * the ADD-parented STOP credits ``add_qty`` against the ADD projection, so the blended protection
    debt returns to 0 (entry_qty on the entry projection + add_qty on the ADD projection);
  * the manage frame then reads the blended position as fully protected (no false PROTECTION_DEBT);
  * a STOP trigger closes the WHOLE blended position through the exit lane, and the ledger settles a
    blended net-R across the ENTRY + ADD funded legs (gate 3 — OCO multi-leg reconstruction probe);
  * the re-armed ADD stop never retreats the SL (no-retreat);
  * the pre-fix crash LOOP (a blended REARM raising ``protected > filled``) is reproduced with the
    ADD-stop arming disabled, then healed once it is armed (gate 2④, failing-test-first).

Safety: no real venue, no signing. Every fill is a public-book aggressive-fill simulation of an
already-open position; the 06 gate re-checks kill / blended isolated-liquidation buffer /
protection-debt (a risk INCREASE, so blocked by kill — unlike an exit).
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.exit_execution import ExitExecutionPipeline
from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.app.entry_service import _campaign_cost_arguments
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.execution.models import OrderKind, build_reduce_order
from auto_trade.position.charter import (
    charter_digest,
    resolve_management_charter,
    serialize_charter,
)
from auto_trade.position.intent import SupersedeScope, build_add_intent
from auto_trade.position.models import ProposedGeometry, Situation, SituationFact
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import resolve_manage_action
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    BookLevel,
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
    OrderBookSnapshot,
)
from auto_trade.risk.models import (
    PositionRisk,
    ReservationState,
    RiskLimits,
    RiskReservation,
)
from auto_trade.setup.edge import CellKey, EdgeEstimate
from auto_trade.setup.models import ExitStyle, ManagementCharterSpec, ThesisKind
from auto_trade.strategies.models import Side

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position as _open_entry_position
from tests.auto_trade.scan_fixtures import BASE, BASE_PRICE

_ADD_NOW = BASE + timedelta(minutes=6)
_STOP = BASE_PRICE * 0.997
_ENTRY_HIGH = BASE_PRICE
_TARGET = BASE_PRICE * 1.011
_ENTRY_STOP_GAP = _ENTRY_HIGH - _STOP
_ADD_CENTER = _ENTRY_HIGH - 0.50 * _ENTRY_STOP_GAP
_ADD_HALF_WIDTH = 0.12 * _ENTRY_STOP_GAP
_ADD_BAND = (_ADD_CENTER - _ADD_HALF_WIDTH, _ADD_CENTER + _ADD_HALF_WIDTH)
_ADD_MARK = _ADD_CENTER  # inside the rung, above the stop and below the entry edge
_BOOK_HALF_SPREAD = 0.005 * _ENTRY_STOP_GAP
_BOOK_BID = _ADD_MARK - _BOOK_HALF_SPREAD
_BOOK_ASK = _ADD_MARK + _BOOK_HALF_SPREAD
_ADVERSE_ASK = _ENTRY_HIGH + 0.40 * (_TARGET - _ENTRY_HIGH)
_ADVERSE_BID = _ADVERSE_ASK - _BOOK_HALF_SPREAD
_STOP_CROSSED_ASK = _STOP - 0.50 * _ENTRY_STOP_GAP
_STOP_CROSSED_BID = _STOP_CROSSED_ASK - _BOOK_HALF_SPREAD
_LOSS_SIDE_TIGHTEN = _STOP + 0.50 * (_ADD_MARK - _STOP)
_LOOSER_THAN_STOP = _STOP - 0.50 * (_ADD_MARK - _STOP)
_BELOW_STOP_MARK = _STOP - 0.25 * _ENTRY_STOP_GAP
_DEEP_BELOW_STOP = _STOP - 0.50 * _ENTRY_STOP_GAP
_BENIGN_MARK = _ADD_MARK
_ABOVE_ENTRY_MARK = _ENTRY_HIGH + 0.20 * (_TARGET - _ENTRY_HIGH)
_PROFIT_LOCK_STOP = _ENTRY_HIGH + 0.25 * (_TARGET - _ENTRY_HIGH)
_PROFIT_MARK = _ENTRY_HIGH + 0.40 * (_TARGET - _ENTRY_HIGH)
_TARGET_CROSS_MARK = _TARGET + 0.10 * _ENTRY_STOP_GAP
_GAIN_SIDE_STOP = _ENTRY_HIGH + 0.80 * (_TARGET - _ENTRY_HIGH)


class _SynthGapBackfill:
    """Exit-lane gap back-fill stub for these staged fixtures (candles open at +6m, activation ~BASE):
    synthesizes exactly the contiguous pre-window M3 bars the lane asks for. Bars sit BETWEEN every
    stop and the TP (lows above tightened stops, highs below ``_TARGET``), so the synthetic stretch never
    triggers and the test's own staged candle stays the settling bar."""

    def closed_candles(self, symbol, timeframe, start_open, end_open):
        interval = timedelta(minutes=3)
        bars = []
        cursor = start_open
        while cursor < end_open:
            bars.append(
                CandleBar(
                    open_time=cursor,
                    close_time=cursor + interval,
                    open=_STOP + 0.72 * (_TARGET - _STOP),
                    high=_STOP + 0.76 * (_TARGET - _STOP),
                    low=_STOP + 0.68 * (_TARGET - _STOP),
                    close=_STOP + 0.74 * (_TARGET - _STOP),
                    volume=1.0,
                )
            )
            cursor += interval
        return tuple(bars)
_CELL = CellKey(strategy_id="A_pullback_swing", regime="trend", side=Side.LONG, style="swing")


class _FakeCalibration:
    """Returns a graduated, fresh-and-matched edge for the ADD cell (no calibration history needed)."""

    def lookup(self, cell_key, now, *, scenario_id, liquidity_state, expires_at, capacity_notional):
        return EdgeEstimate(
            strategy_id=cell_key.strategy_id,
            scenario_id=scenario_id,
            regime=cell_key.regime,
            side=cell_key.side,
            style=cell_key.style,
            graduated=True,
            calibration_band="B",
            liquidity_state=liquidity_state,
            n_eff=100.0,
            gross_r_mean=1.2,
            cost_r=0.1,
            funding_r=0.0,
            net_r_mean=1.1,
            net_r_lcb=1.0,
            gross_r_lcb=1.2,
            cost_r_tail=0.2,
            capacity_notional=max(capacity_notional, 1.0),
            calibrated_at=now - timedelta(days=1),
            expires_at=now + timedelta(hours=1),
            model_version="edge-v1",
            provenance=("locked-walk-forward",),
        )


def _publish_mark(assembled, mark, watermark, *, regime=MarketRegime.TREND):
    """Publish a coherent BTCUSDT mark snapshot AT ``watermark`` (== the portfolio-read instant).

    The real portfolio reducer's mark reader requires ``coherent_watermark == watermark`` exactly, so
    the ADD's ``portfolio_port.current(now)`` (now == watermark) can price the position risk.

    ``regime`` defaults to the fixture's OPEN-time regime ('trend'), so REGIME_TRANSITION stays silent.
    A caller that needs a PARTIAL_EXIT driver passes a shifted regime (S3 2026-07-27: the bare TP1
    price touch is a P4 HOLD observation and no longer drives a partial by itself).
    """
    from auto_trade.market_data.quality import Observed

    clock = assembled.ticks._exchange_clock
    if clock.now() < watermark:
        clock.advance_to(watermark)

    candle = CandleBar(
        open_time=BASE,
        close_time=BASE + timedelta(minutes=3),
        open=_ADD_MARK,
        high=_ENTRY_HIGH,
        low=_ADD_BAND[0],
        close=_ADD_MARK,
        volume=10.0,
    )
    assembled.snapshot_registry.publish(
        SymbolSnapshot(
            frame_id="add-mark",
            symbol="BTCUSDT",
            captured_at=watermark,
            coherent_watermark=watermark,
            fields={"mark": Observed(value=mark, meta=_meta(watermark))},
            candles={Timeframe.M3: (candle,)},
            data_health=DataHealth(DataHealthState.HEALTHY),
            market_conditions=MarketConditionSet(
                regime, frozenset(), ("add-test",), BASE, 1
            ),
        )
    )


def _add_intent(
    position,
    *,
    add_band=_ADD_BAND,
    target_near_edge=None,
    ladder_entry_near_edge=None,
    current_stop=_STOP,
    cell_key=_CELL,
):
    """Build the rung-stable ADD ManageIntent targeting the real durable position."""
    snap = PositionSnapshot(
        position_id=(
            f"{position.scenario_id}:{position.leg_id}:"
            f"{position.symbol}:{position.position_side.value}"
        ),
        position_version=position.position_version,
        symbol=position.symbol,
        side=position.position_side,
        entry_price=position.average_entry_price,
        open_quantity=position.open_quantity,
        scenario_id=position.scenario_id,
        leg_id=position.leg_id,
        current_stop=current_stop,
    )
    frame = ManageFrame(
        frame_id="add-frame-1",
        observed_at=_ADD_NOW,
        mark_price=_ADD_MARK,
        kill_exit_required=False,
        protected_quantity=position.open_quantity,
        position=snap,
    )
    decision = resolve_manage_action(
        snap.position_id,
        frame.frame_id,
        snap.position_version,
        (
            SituationFact(
                situation=Situation.PLANNED_LADDER_READY,
                observed_at=_ADD_NOW,
                evidence_refs=("frame:add-frame-1", "planned_add_leg:add-leg-2"),
            ),
        ),
        proposed_geometry=ProposedGeometry(
            add_band=add_band,
            take_profit_price=target_near_edge,
        ),
    )
    return build_add_intent(
        decision,
        frame,
        cell_key=cell_key,
        planned_add_leg_id="add-leg-2",
        ladder_entry_near_edge=ladder_entry_near_edge,
        created_at=_ADD_NOW,
        ttl_sec=300.0,
    )


# Permissive risk budget for the ADD re-approval so the (default-sized) fixture swing position does
# not exhaust the per-trade R budget in the test — this exercises the ADD execution MECHANICS
# (fill / blend / protection re-arm / close), not the sizing policy (unit-tested in
# tests/auto_trade/risk/test_management_intent.py). Isolated leverage / liquidation buffer stay
# governed by the position + venue bracket (a real risk line, untouched here).
_ADD_LIMITS = RiskLimits(
    max_trade_risk_fraction=0.5,
    max_portfolio_heat_fraction=0.9,
    max_cluster_heat_fraction=0.9,
    max_total_margin_fraction=0.95,
    # A higher style base-R so the add's per-trade risk target exceeds the fixture position's already
    # -open risk (F4 nets it out) — otherwise the swing position alone fills the default 0.01 budget.
    # 2026-09-14: U13 rescaled the pinned blueprint's stop from ~3.1% to 0.3% of price, so the SAME
    # base-R now asks for ~10x the notional; the symbol-notional cap (0.5x equity here) then shrinks
    # the leg to ~3% of its intended risk and 06 denies ``size_below_economic_floor`` — the fixture
    # position never opens. The dial is scaled by the same factor as the stop so the relation this
    # fixture locked is preserved (intended notional ~1.3x equity vs a 0.5x cap = ~0.37 of intent,
    # comfortably over ``min_size_fraction_of_intent`` 0.25) instead of a number that only worked at
    # the old coordinates.
    style_base_r={"scalp": 0.004, "day": 0.004, "swing": 0.004},
    # S03(2026-09-08): RR 하한은 기준값으로 강등돼 판정에 참여하지 않는다. 값은 baseline 비교
    # 계산이 읽으므로 이 픽스처가 그때 잠갔던 의도(기하 mechanics 만 잠근다)는 그대로 유지된다.
    min_reward_to_risk=0.02,
)


def _open_bracketed_position(tmp_path):
    # A small initial leg leaves real room in the FIRST root budget for the ADD.
    return _open_entry_position(tmp_path, entry_limits=replace(
        _ADD_LIMITS, max_symbol_notional_fraction=0.5))


def _attach_target_charter(
    assembled, intent, *, second_entry: str = "PULLBACK_ADD"
) -> None:
    """Give a legacy fixture an explicit partial target for target-zone manage tests."""
    from auto_trade.storage.effect_store import PositionMarker, SqliteEffectStore, position_identity

    position, = assembled.effect_store.read_open_protective_positions()
    unit_risk = assembled.effect_store.read_approved_unit_risk(position.entry_client_order_id)
    book = assembled.ticks._entry_pipeline._charter_book
    assert unit_risk is not None and book is not None and intent.payoff.targets
    spec = ManagementCharterSpec(
        thesis_kind=ThesisKind.CONTINUATION,
        exit_style=ExitStyle.SWING,
        kind_giveback_mult=1.0,
        add_units=1,
        add_size_ratios=(1.0,),
        thesis_timeframe="1h",
        # kappa=1 keeps the fixture neutral; this test exercises target routing, not ATR scaling.
        thesis_atr=unit_risk,
        atr_period=14,
        birth_regime=position.birth_regime or "trend",
        max_holding_seconds=intent.payoff.max_holding_seconds,
        second_entry=second_entry,
        tp1_target=replace(intent.payoff.targets[0], exit_frac=0.4),
        runner_policy=intent.payoff.runner_policy,
    )
    charter = resolve_management_charter(
        spec,
        book,
        entry_price=position.average_entry_price,
        stop_distance=unit_risk,
        invalidation_boundary=intent.invalidation.boundary,
    )
    assert charter is not None
    document = serialize_charter(charter)
    digest = charter_digest(charter)
    position_id = position_identity(
        position.scenario_id,
        position.leg_id,
        position.symbol,
        position.position_side.value,
    )
    with sqlite3.connect(assembled.effect_store._path) as connection:
        SqliteEffectStore._apply_position_marker(
            connection,
            PositionMarker(position_id, "charter", intent.created_at, text=document),
        )
        SqliteEffectStore._apply_position_marker(
            connection,
            PositionMarker(
                position_id,
                "charter_digest",
                intent.created_at,
                text=digest,
            ),
        )
    stored, = assembled.effect_store.read_open_protective_positions()
    assert stored.charter_json == document
    assert stored.charter_digest == digest
    loaded = assembled.ticks._manage_pipeline._position_charter(stored)
    assert loaded == charter
    assert loaded.tp1_target is not None
    assert loaded.tp1_target.exit_frac == pytest.approx(0.4)


def _add_pipeline(assembled):
    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_FixtureClockSource(_FutureDepth(assembled.source, _ADD_NOW), assembled),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=_ADD_LIMITS,
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        # Only the calibration edge is faked (no graduated history under test); the portfolio is the
        # REAL reducer so its versions match the durable authority the claim CAS re-reads.
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )


def _lease(assembled):
    return assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _ADD_NOW, timedelta(seconds=60)
    )


def _run_add(assembled, pipeline, intent):
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    pipeline._book_source = _FixtureClockSource(pipeline._book_source, assembled)
    return pipeline._execute_add(intent, _ADD_MARK, _lease(assembled), _ADD_NOW)


class _FixtureClockSource:
    """Advance the injected virtual clock when the fixture delivers its book.

    Payload timestamps are preserved; the simulated reader/writer cannot claim
    receipt of a future book while its own clock remains pinned before receipt.
    """

    def __init__(self, source, assembled):
        self.source = source
        self.clock = assembled.ticks._exchange_clock

    def __getattr__(self, name):
        return getattr(self.source, name)

    def depth(self, *args):
        book = self.source.depth(*args)
        if book.received_at is not None and self.clock.now() < book.received_at:
            self.clock.advance_to(book.received_at)
        return book


# ============================ gate 1 — entry-only byte-identical ============================


def test_entry_only_protected_quantity_equals_the_entry_projection_credit(tmp_path) -> None:
    # gate 1: the aggregated OpenProtectedPosition.protected_quantity (the ENTRY+ADD credit sum the
    # reader now computes) equals the entry projection's OWN protected_quantity for a single-parent
    # (ENTRY-only) position — the exact value the manage frame read before this field existed. This
    # locks the additive/new-case-only claim: the reader change cannot move an ENTRY-only position.
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    assert position.protected_quantity == pytest.approx(
        position.entry_projection.protected_quantity
    )
    assert position.protected_quantity == pytest.approx(position.open_quantity)  # fully protected
    # Each protective leg's parent is the entry order (single parent) — byte-identical reconstruction.
    for leg in position.protective_legs:
        assert leg.parent_projection.client_order_id == position.entry_client_order_id


# ============================ gate 2① — fill + blend + debt 0 ============================


def test_add_fills_blends_and_zeros_protection_debt(tmp_path) -> None:
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    qty_before = before.open_quantity
    version_before = before.position_version
    entry_before = before.average_entry_price

    pipeline = _add_pipeline(assembled)
    intent = _add_intent(before)
    admitted = []
    real_admission = pipeline._add_admission

    def capture_admission(**kwargs):
        binding = real_admission(**kwargs)
        admitted.append((kwargs, binding))
        return binding

    pipeline._add_admission = capture_admission
    filled = _run_add(assembled, pipeline, intent)
    assert filled is True
    (request, binding), = admitted
    assert request["intent"] is intent
    assert request["position"].position_id == intent.position_id
    assert request["candidate"].scenario_id == intent.scenario_id
    assert request["campaign_capacity"] is not None
    add_coid = f"mng-add:{intent.manage_intent_id}"
    assert assembled.effect_store.read_allocation_binding(add_coid) == (
        binding.allocation_version, binding.distribution_digest)
    # Verify the actual published solve's binding, never a synthetic app stamp.
    with sqlite3.connect(assembled.effect_store._path) as connection:
        target = connection.execute(
            "SELECT b.parent_kind,b.parent_id,b.intent_id,t.allocation_version,"
            "t.distribution_digest FROM exposure_order_bindings_v1 b "
            "JOIN exposure_targets_v1 t USING(binding_digest) WHERE b.client_order_id=?",
            (add_coid,),
        ).fetchone()
    assert target == ("position", intent.position_id, intent.manage_intent_id,
                      binding.allocation_version, binding.distribution_digest)

    after = assembled.effect_store.read_open_protective_positions()[0]
    # Blend: ONE position row, grown quantity, version advanced, average entry moved.
    assert len(assembled.effect_store.read_open_protective_positions()) == 1
    assert after.open_quantity > qty_before
    assert after.position_version == version_before + 1
    assert after.average_entry_price != pytest.approx(entry_before)
    add_qty = after.open_quantity - qty_before
    # ENTRY+ADD credit: the aggregated protected_quantity equals the blended open (debt 0).
    assert after.protected_quantity == pytest.approx(after.open_quantity)
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)
    # Two STOP legs now protect the blend: the entry stop (entry_qty) + the ADD stop (add_qty).
    stop_qtys = sorted(
        leg.parent_projection.cumulative_filled_quantity
        for leg in after.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
    )
    assert stop_qtys == pytest.approx(sorted([qty_before, add_qty]))
    # No-retreat: the ADD stop sits at the existing protective stop, never looser.
    for leg in after.protective_legs:
        if leg.order_kind is OrderKind.STOP_MARKET:
            assert leg.stop_price == pytest.approx(_STOP)
    # S5-b (grok S2 배선 잠금): the durable SUM the ratchet base reads equals the filled add qty —
    # the store method, not a fixture-injected field, is what the frame assembler threads.
    summed = assembled.effect_store.filled_add_quantity(
        before.scenario_id, before.leg_id, before.symbol, before.position_side
    )
    assert summed == pytest.approx(add_qty)


class _FutureDepth:
    """Stamps the depth's receive time into a fixed future instant so the ADD fill consumes a book
    received AFTER the tick ``now`` — the recorded observed_at must equal that receive time (book.
    as_of), never the earlier ``now`` (stamping ``now`` backdates future data = PIT lookahead)."""

    def __init__(self, inner, received_at):
        from dataclasses import replace as _replace

        self._inner = inner
        self._received_at = received_at
        self._replace = _replace

    def depth(self, symbol, limit):
        snapshot = self._inner.depth(symbol, limit)
        # Keep the execution book inside the U13 rung while preserving a real bid/ask spread.
        return self._replace(
            snapshot,
            bids=(BookLevel(_BOOK_BID, 1000.0),),
            asks=(BookLevel(_BOOK_ASK, 1000.0),),
            received_at=self._received_at,
        )


class _DecisionThenAdverseDepth:
    """Use normal depth for 06, then a worse public book for the actual shadow fill."""

    def __init__(self, inner):
        self._inner = inner
        self.calls = 0

    def depth(self, symbol, limit):
        self.calls += 1
        if self.calls == 1:
            return OrderBookSnapshot(
                last_update_id=998,
                bids=(BookLevel(_BOOK_BID, 1000.0),),
                asks=(BookLevel(_BOOK_ASK, 1000.0),),
                received_at=_ADD_NOW,
            )
        return OrderBookSnapshot(
            last_update_id=999,
            bids=(BookLevel(_ADVERSE_BID, 1000.0),),
            asks=(BookLevel(_ADVERSE_ASK, 1000.0),),
            received_at=_ADD_NOW + timedelta(seconds=5),
        )


class _DecisionThenLateDepth:
    """Use a timely 06 book, then unchanged prices received after reservation expiry."""

    def __init__(self):
        self.calls = 0

    def depth(self, symbol, limit):
        self.calls += 1
        return OrderBookSnapshot(
            last_update_id=1000 + self.calls,
            bids=(BookLevel(_BOOK_BID, 1000.0),),
            asks=(BookLevel(_BOOK_ASK, 1000.0),),
            received_at=(
                _ADD_NOW
                if self.calls == 1
                else _ADD_NOW + timedelta(seconds=6)
            ),
        )


class _StopCrossedDepth:
    """A fresh LONG fill book whose executable ask has crossed below the durable STOP."""

    def depth(self, symbol, limit):
        return OrderBookSnapshot(
            last_update_id=1003,
            bids=(BookLevel(_STOP_CROSSED_BID, 1000.0),),
            asks=(BookLevel(_STOP_CROSSED_ASK, 1000.0),),
            received_at=_ADD_NOW + timedelta(seconds=1),
        )


class _ShortDecisionThenFillDepth:
    """A valid SHORT ADD decision book followed by a controlled executable fill bid."""

    def __init__(self, fill_bid):
        self.calls = 0
        self.fill_bid = fill_bid

    def depth(self, symbol, limit):
        self.calls += 1
        if self.calls == 1:
            return OrderBookSnapshot(
                last_update_id=1004,
                bids=(BookLevel(101.9, 1000.0),),
                asks=(BookLevel(102.0, 1000.0),),
                received_at=_ADD_NOW,
            )
        return OrderBookSnapshot(
            last_update_id=1005,
            bids=(BookLevel(self.fill_bid, 1000.0),),
            asks=(BookLevel(self.fill_bid + 0.1, 1000.0),),
            received_at=_ADD_NOW + timedelta(seconds=1),
        )


def test_add_fill_observed_at_is_the_consumed_book_receive_time_not_tick_now(tmp_path) -> None:
    # Lookahead fix (mirror of the REDUCE case): the ADD fill's ExecutionEvent.observed_at must be
    # the consumed book's receive time (book.as_of), not the tick-start ``now`` the old code stamped.
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    # A book received a few seconds into the tick (after ``now``) — the realistic bug shape, kept
    # inside the 60s add lease TTL so the effect fence (reads observed_at) still validates.
    future_receive = _ADD_NOW + timedelta(seconds=5)
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_FutureDepth(assembled.source, future_receive),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=_ADD_LIMITS,
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )
    intent = _add_intent(before)

    assert _run_add(assembled, pipeline, intent) is True

    add_coid = f"mng-add:{intent.manage_intent_id}"
    projection = assembled.effect_store.read_projection(add_coid)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.last_observed_at == future_receive  # == book.as_of
    assert projection.last_observed_at != _ADD_NOW  # NOT the tick now (the old lookahead bug)


def test_add_execution_fill_below_target_fee_floor_is_atomically_abandoned(tmp_path) -> None:
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    fees_before = assembled.effect_store.read_shadow_account().fees_paid
    source = _DecisionThenAdverseDepth(assembled.source)
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=_ADD_LIMITS,
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )
    # The near target stays only 1.2% of the target gap beyond the adverse fill, below round-trip fees.
    intent = _add_intent(
        before,
        target_near_edge=_ADVERSE_ASK + 0.012 * (_TARGET - _ENTRY_HIGH),
    )

    assert _run_add(assembled, pipeline, intent) is False

    after = assembled.effect_store.read_open_protective_positions()[0]
    assert after.open_quantity == pytest.approx(before.open_quantity)
    assert after.average_entry_price == pytest.approx(before.average_entry_price)
    assert after.position_version == before.position_version
    assert assembled.effect_store.read_shadow_account().fees_paid == pytest.approx(fees_before)
    assert assembled.effect_store.filled_add_rung_ids(
        before.scenario_id,
        before.leg_id,
        before.symbol,
        before.position_side,
    ) == frozenset()

    add_coid = f"mng-add:{intent.manage_intent_id}"
    assert assembled.effect_store.read_projection(add_coid).status is ExecutionStatus.PREPARED
    with sqlite3.connect(assembled.effect_store._path) as connection:
        row = connection.execute(
            """
            SELECT o.state, o.reason, a.state, a.reason, r.state
            FROM effect_outbox o
            JOIN effect_approvals a ON a.approval_id = o.approval_id
            JOIN risk_reservations r ON r.reservation_id = a.reservation_id
            WHERE o.client_order_id = ?
            """,
            (add_coid,),
        ).fetchone()
    assert row == (
        "denied",
        "add_geometry_invalid_at_fill",
        "denied",
        "add_geometry_invalid_at_fill",
        "released",
    )
    denial = assembled.effect_store.read_binding_telemetry()[-1]
    assert denial.decision == "deny"
    assert denial.observed_at == _ADD_NOW + timedelta(seconds=5)
    assert denial.observed_at != _ADD_NOW

    # S5-b (safety S2-2 zero-fill lock): a DENIED/zero-fill ADD contributes NOTHING to the
    # ratchet base sum — only genuine fills grow it.
    pos0 = assembled.effect_store.read_open_protective_positions()[0]
    assert assembled.effect_store.filled_add_quantity(
        pos0.scenario_id, pos0.leg_id, pos0.symbol, pos0.position_side
    ) == pytest.approx(0.0)

    # The rung is a logical opportunity, while this DENIED effect is only one physical attempt.
    # A later favorable book must mint a new durable attempt rather than get stuck forever on the
    # rung-stable DENIED coid. The rung is consumed only when that later attempt actually fills.
    retry_at = _ADD_NOW + timedelta(seconds=7)
    retry_pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_FutureDepth(assembled.source, retry_at),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=_ADD_LIMITS,
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )
    _publish_mark(assembled, _ADD_MARK, retry_at)
    retry_lease = assembled.ownership_store.acquire(
        "effect-outbox",
        _ENTRY_LEASE_OWNER_ID,
        retry_at,
        timedelta(seconds=60),
    )

    assert retry_pipeline._execute_add(intent, _ADD_MARK, retry_lease, retry_at) is True

    retry_coid = f"mng-add:{intent.manage_intent_id}:attempt-1"
    assert assembled.effect_store.read_projection(retry_coid).status is ExecutionStatus.FILLED
    assert assembled.effect_store.read_projection(add_coid).status is ExecutionStatus.PREPARED
    assert assembled.effect_store.filled_add_rung_ids(
        before.scenario_id,
        before.leg_id,
        before.symbol,
        before.position_side,
    ) == frozenset({intent.planned_add_leg_id})


def test_add_book_after_reservation_expiry_is_atomically_abandoned(tmp_path) -> None:
    """ADD uses the same fill-time reservation-expiry authority as ENTRY."""
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    fees_before = assembled.effect_store.read_shadow_account().fees_paid
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_DecisionThenLateDepth(),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=_ADD_LIMITS,
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )
    intent = _add_intent(before)

    assert _run_add(assembled, pipeline, intent) is False

    after = assembled.effect_store.read_open_protective_positions()[0]
    assert after.open_quantity == pytest.approx(before.open_quantity)
    assert after.average_entry_price == pytest.approx(before.average_entry_price)
    assert after.position_version == before.position_version
    assert assembled.effect_store.read_shadow_account().fees_paid == pytest.approx(fees_before)
    assert assembled.effect_store.filled_add_rung_ids(
        before.scenario_id,
        before.leg_id,
        before.symbol,
        before.position_side,
    ) == frozenset()

    add_coid = f"mng-add:{intent.manage_intent_id}"
    assert assembled.effect_store.read_projection(add_coid).status is ExecutionStatus.PREPARED
    with sqlite3.connect(assembled.effect_store._path) as connection:
        row = connection.execute(
            """
            SELECT o.state, o.reason, a.state, a.reason, r.state
            FROM effect_outbox o
            JOIN effect_approvals a ON a.approval_id = o.approval_id
            JOIN risk_reservations r ON r.reservation_id = a.reservation_id
            WHERE o.client_order_id = ?
            """,
            (add_coid,),
        ).fetchone()
    assert row == (
        "denied",
        "reservation_expired",
        "denied",
        "reservation_expired",
        "released",
    )
    denial = assembled.effect_store.read_binding_telemetry()[-1]
    assert denial.decision == "deny"
    assert denial.reasons == ("reservation_expired",)
    assert denial.observed_at == _ADD_NOW + timedelta(seconds=6)


def test_add_fill_that_loses_ladder_fee_benefit_is_atomically_abandoned(tmp_path) -> None:
    """The actual fill cannot consume a rung whose price improvement disappeared in transit."""
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_DecisionThenAdverseDepth(assembled.source),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        # U13 이후 픽스처 스탑이 0.3% 라 rung 개선폭(~0.11%)이 06 사전 게이트의 왕복비용
        # 하한(0.12%)을 못 넘는다 — 이 테스트의 대상은 **체결 시점** 게이트이므로 사전 게이트는
        # 비용 0 근처로 열어 두고, 불리한 북이 개선분을 지우는 체결 판정만 본다.
        limits=replace(_ADD_LIMITS, round_trip_fee_fraction=1e-6, latency_leg_cost_fraction=0.0),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )
    # 06 prices a band wholly below the actual position average; the adverse book erases the benefit.
    ladder_reference = before.average_entry_price
    intent = _add_intent(
        before,
        add_band=_ADD_BAND,
        target_near_edge=_TARGET + 2.0 * (_TARGET - _ENTRY_HIGH),
        ladder_entry_near_edge=ladder_reference,
    )

    assert _run_add(assembled, pipeline, intent) is False

    add_coid = f"mng-add:{intent.manage_intent_id}"
    assert assembled.effect_store.read_projection(add_coid).status is ExecutionStatus.PREPARED
    with sqlite3.connect(assembled.effect_store._path) as connection:
        row = connection.execute(
            "SELECT o.state, o.reason, r.state "
            "FROM effect_outbox o "
            "JOIN effect_approvals a ON a.approval_id = o.approval_id "
            "JOIN risk_reservations r ON r.reservation_id = a.reservation_id "
            "WHERE o.client_order_id = ?",
            (add_coid,),
        ).fetchone()
    assert row == (
        "denied",
        "add_rung_reward_under_fee_floor_at_fill",
        "released",
    )
    assert assembled.effect_store.filled_add_rung_ids(
        before.scenario_id,
        before.leg_id,
        before.symbol,
        before.position_side,
    ) == frozenset()


def test_an_add_fill_past_the_old_drift_ceiling_now_blends(
    tmp_path,
) -> None:
    """S03 재표현 — ADD 레인의 고정 drift 상한도 기준값으로 강등됐다(§15.2, 진입 레인과 대칭).

    U13 좌표에서도 06의 밴드 상단 대비 실제 체결은 더 불리하다. 옛 1.15 천장은 이 rung 을 버렸지만, 목표를 선언하지
    않은 rung 에는 갚아야 할 보상 축이 없고 스톱도 관통하지 않았다 — 예산 대비 배수 하나로 위험
    감소도 아닌 정상 체결을 버리지 않는다. 배수는 원장 관측치로 남는다.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_DecisionThenAdverseDepth(assembled.source),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=replace(_ADD_LIMITS, max_fill_risk_drift=1.15),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )

    intent = _add_intent(before)
    assert _run_add(assembled, pipeline, intent) is True

    after = assembled.effect_store.read_open_protective_positions()[0]
    assert after.open_quantity > before.open_quantity
    assert after.position_version > before.position_version

    add_coid = f"mng-add:{intent.manage_intent_id}"
    with sqlite3.connect(assembled.effect_store._path) as connection:
        state = connection.execute(
            "SELECT state FROM effect_outbox WHERE client_order_id = ?",
            (add_coid,),
        ).fetchone()[0]
    assert state != "denied"


def test_add_whose_durable_risk_budget_is_unreadable_is_abandoned_under_its_own_label(
    tmp_path,
) -> None:
    """Fail-closed, and labelled per lane so the ADD population stays separately countable."""
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    intent = _add_intent(before)
    # Blind ONLY the durable per-unit risk read, after the parent position is already open.
    assembled.effect_store.read_approved_unit_risk = lambda client_order_id: None

    assert _run_add(assembled, pipeline, intent) is False

    add_coid = f"mng-add:{intent.manage_intent_id}"
    with sqlite3.connect(assembled.effect_store._path) as connection:
        row = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (add_coid,),
        ).fetchone()
    assert row == ("denied", "add_risk_budget_unreadable_at_fill")
    after = assembled.effect_store.read_open_protective_positions()[0]
    assert after.open_quantity == pytest.approx(before.open_quantity)
    assert after.position_version == before.position_version


def test_add_fill_inside_its_budget_still_fills_and_records_its_drift(tmp_path) -> None:
    """The other side of the ADD boundary + the durable measurement the resize study needs."""
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    intent = _add_intent(before)

    assert _run_add(assembled, pipeline, intent) is True

    add_coid = f"mng-add:{intent.manage_intent_id}"
    with sqlite3.connect(assembled.effect_store._path) as connection:
        drift = connection.execute(
            "SELECT fill_risk_drift FROM shadow_account_fills WHERE client_order_id = ?",
            (add_coid,),
        ).fetchone()[0]
    # The rung book ask remains inside the band, so realized stop distance stays below worst-case risk.
    expected_drift = (_BOOK_ASK - _STOP) / (_ADD_BAND[1] - _STOP)
    assert drift == pytest.approx(expected_drift)
    assert drift < _ADD_LIMITS.max_fill_risk_drift


def test_add_no_false_protection_debt_on_next_manage_tick(tmp_path) -> None:
    # gate 2④ (healed side): after the ADD re-arm, the manage frame reads the blended position as
    # fully protected — PROTECTION_DEBT never fires, so no REARM crash loop.
    assembled, intent0, coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True

    # A benign mark (above invalidation, below TP, above the liq guard) — the only thing that could
    # flatten a fully-protected blended position would be a false PROTECTION_DEBT. Run a real tick.
    assembled.snapshot_registry.publish(_benign_snapshot("BTCUSDT", _BENIGN_MARK))
    report = pipeline.run_once(_ADD_NOW + timedelta(seconds=1))
    assert report.position_errors == ()
    assert report.flattened == 0
    assert report.rearmed == 0  # no false debt -> no re-arm
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1


def test_blended_single_stop_rearm_would_violate_the_credit_invariant(tmp_path) -> None:
    # gate 2④ (failing-first — reproduce the crash CAUSE): the PRE-FIX re-arm credited the WHOLE
    # blend against the ENTRY projection (filled = entry_qty), which the per-projection invariant
    # rejects (protected > filled). This is exactly the raise the parent-aware re-arm below avoids.
    from dataclasses import replace

    from auto_trade.execution.lifecycle import apply_protection_event
    from auto_trade.execution.models import ManagementApproval, PositionRef, build_protective_order
    from auto_trade.execution.models import OrderAction
    from auto_trade.execution.protection import protection_ack_event

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    after = assembled.effect_store.read_open_protective_positions()[0]
    entry_projection = after.entry_projection  # filled == entry_qty (the ADD is its own projection)
    blended = after.open_quantity
    assert blended > entry_projection.cumulative_filled_quantity  # a real blend

    # A single stop crediting the WHOLE blend against the entry projection (the pre-fix shape).
    approval = ManagementApproval(
        management_approval_id="probe-single-stop",
        position_ref=PositionRef(
            scenario_id=after.scenario_id,
            leg_id=after.leg_id,
            symbol=after.symbol,
            side=after.position_side,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=_STOP,
        take_profit_price=None,
        issued_at=_ADD_NOW,
        expires_at=_ADD_NOW + timedelta(minutes=5),
    )
    sized = replace(entry_projection, cumulative_filled_quantity=blended)
    stop_order = build_protective_order(approval, sized, client_order_id="probe-single-stop")
    event = protection_ack_event(entry_projection, stop_order, source_sequence=2, observed_at=_ADD_NOW)
    with pytest.raises(ValueError, match="protected quantity cannot exceed filled quantity"):
        apply_protection_event(entry_projection, event)


def test_blended_rearm_arms_one_stop_per_parent_no_crash(tmp_path) -> None:
    # gate 2④ (fix — 정상): the parent-aware re-arm arms ONE close_position STOP per funded parent
    # (entry_qty on the entry projection + add_qty on the ADD projection), so a blended TIGHTEN moves
    # BOTH stops to the tighter price WITHOUT the credit-invariant crash and keeps debt 0.
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    after = assembled.effect_store.read_open_protective_positions()[0]

    plan = _hold_plan(after)
    # The rung mark remains above this stop, making it a valid loss-side tighten for a LONG.
    armed = pipeline._arm_stop(
        plan.decision.idempotency_key, after, _LOSS_SIDE_TIGHTEN, after.open_quantity, _ADD_MARK,
        _lease(assembled), _ADD_NOW,
    )
    assert len(armed) == 2  # one stop per funded parent (entry + ADD)
    pipeline._supersede(
        after, SupersedeScope.ALL_PROTECTIVE_LEGS, plan.decision.idempotency_key,
        _lease(assembled), _ADD_NOW, armed,
    )
    # The tighter blended bracket credits the whole blend at the derived loss-side stop.
    reread = assembled.effect_store.read_open_protective_positions()[0]
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)
    new_stops = [
        leg
        for leg in reread.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
    ]
    assert len(new_stops) == 2
    assert all(leg.stop_price == pytest.approx(_LOSS_SIDE_TIGHTEN) for leg in new_stops)


def test_partial_decision_records_and_executes_the_same_pit_parent_topology(tmp_path) -> None:
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True

    from auto_trade.position.intent import BracketSupersede, ReduceDirective

    position = assembled.effect_store.read_open_protective_positions()[0]
    plan = _hold_plan(position)
    reduce_quantity = position.open_quantity * 0.25
    residual = position.open_quantity - reduce_quantity
    directive = ReduceDirective(
        approval=replace(
            _reduce_approval(position),
            quantity=reduce_quantity,
            close_position=False,
            source_decision_id=plan.decision.decision_id,
        ),
        supersede=BracketSupersede(
            reason="test residual topology",
            residual_quantity=residual,
            full_close=False,
            scope=SupersedeScope.ALL_PROTECTIVE_LEGS,
        ),
    )
    plan = replace(plan, directive=directive)

    topology = pipeline._expected_residual_protection_topology(
        plan,
        position,
        as_of=_ADD_NOW + timedelta(seconds=1),
    )
    assert topology is not None
    assert len(topology) == 2
    assert sum(item.protected_quantity for item in topology) == pytest.approx(residual)

    armed = pipeline._arm_stop(
        plan.decision.idempotency_key,
        position,
        _LOSS_SIDE_TIGHTEN,
        residual,
        _ADD_MARK,
        _lease(assembled),
        _ADD_NOW + timedelta(seconds=1),
        enforce_loss_side=False,
        source_decision_id=plan.decision.decision_id,
        expected_protection_topology=topology,
    )
    assert armed == frozenset(item.protective_client_order_id for item in topology)


def test_add_intervention_runner_cap_is_folded_into_journal_topology(tmp_path) -> None:
    """Zeno 캡의 단일 소유 = 순수 lane (2렌즈 REFUTE 채택, 2026-09-02).

    ADD 개입 뒤 pinned floor 를 넘는 partial 요청은 **plan 조립 지점**(service
    ``_cap_partial_directive_to_runner_floor``)에서 수량·잔여가 함께 캡되고, 저널/expected
    topology 는 그 캡된 plan 을 읽는다 — app 집행기가 수량을 처음 바꾸면 topology 가드가 캡
    재시도마다 fail-closed 되고 semantic replay digest 가 DIVERGED 로 오염되는 결함의 잠금.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True

    from types import SimpleNamespace

    from auto_trade.position.intent import BracketSupersede, ReduceDirective
    from auto_trade.position.service import (
        REASON_ACCEPTED,
        _cap_partial_directive_to_runner_floor,
    )

    position = assembled.effect_store.read_open_protective_positions()[0]
    allowed = position.open_quantity * 0.10
    floor = position.open_quantity - allowed
    position = replace(position, tp1_residual_floor=floor)
    plan = _hold_plan(position)
    requested = position.open_quantity * 0.25
    directive = ReduceDirective(
        approval=replace(
            _reduce_approval(position),
            quantity=requested,
            close_position=False,
            source_decision_id=plan.decision.decision_id,
        ),
        supersede=BracketSupersede(
            reason="test capped residual topology",
            residual_quantity=position.open_quantity - requested,
            full_close=False,
            scope=SupersedeScope.ALL_PROTECTIVE_LEGS,
        ),
    )

    # 순수 lane 캡 — frame.position 계약면(partial_residual_floor·open_quantity)만 읽는다.
    capped, reason = _cap_partial_directive_to_runner_floor(
        directive,
        SimpleNamespace(
            position=SimpleNamespace(
                partial_residual_floor=floor, open_quantity=position.open_quantity
            )
        ),
    )
    assert reason == REASON_ACCEPTED
    assert capped is not None
    assert capped.approval.quantity == pytest.approx(allowed)
    assert capped.supersede.residual_quantity == pytest.approx(floor)

    # 캡된 plan 에서 만든 기대 topology 가 실 잔여(= floor)를 정확히 덮는다.
    plan = replace(plan, directive=capped)
    topology = pipeline._expected_residual_protection_topology(
        plan,
        position,
        as_of=_ADD_NOW + timedelta(seconds=1),
    )
    assert topology is not None
    assert sum(item.protected_quantity for item in topology) == pytest.approx(
        capped.supersede.residual_quantity
    )


def test_tighten_above_the_add_fill_arms_and_closes(tmp_path) -> None:
    # S1 (safety REFUTE — 평단↓ ADD): a profit-lock tighten to a stop ABOVE the ADD's own fill price
    # (the average-down LADDER scale-in the project intends) must ARM (not raise the stale fill-based
    # loss-side check) AND the position must still CLOSE at the tightened level via the exit lane. The
    # pre-fix code raised "protective stop must be on the loss side of the fill" for the ADD-parented
    # stop, silently dropping the tighten (position kept the looser stop). This is the regression lock.
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    after = assembled.effect_store.read_open_protective_positions()[0]
    add_fill = min(
        leg.parent_projection.average_fill_price
        for leg in after.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
    )
    tightened = _PROFIT_LOCK_STOP
    assert tightened > add_fill  # a stop ABOVE the ADD's own dip fill (the pre-fix crash trigger)

    plan = _hold_plan(after)
    # A profit-level mark above the tightened target keeps this a valid loss-side profit-lock; the
    # S2 defense-in-depth guard passes (target < mark) while the stale fill-based check is skipped.
    armed = pipeline._arm_stop(
        plan.decision.idempotency_key, after, tightened, after.open_quantity, _PROFIT_MARK,
        _lease(assembled), _ADD_NOW,
    )
    assert len(armed) == 2  # both parents re-armed at the tighter level (no loss-side raise)
    pipeline._supersede(
        after, SupersedeScope.ALL_PROTECTIVE_LEGS, plan.decision.idempotency_key,
        _lease(assembled), _ADD_NOW, armed,
    )
    reread = assembled.effect_store.read_open_protective_positions()[0]
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)
    new_stops = [
        leg
        for leg in reread.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
    ]
    assert len(new_stops) == 2 and all(l.stop_price == pytest.approx(tightened) for l in new_stops)

    # The exit lane reconstructs BOTH tightened stops (each above its parent's fill) and closes the
    # whole blend when a candle crosses the tightened level — no reconstruction raise.
    assembled.snapshot_registry.publish(_tightened_stop_candle("BTCUSDT", low=_ADD_MARK))
    exit_pipeline = ExitExecutionPipeline(
        effect_store=assembled.effect_store,
        snapshot_source=assembled.snapshot_registry,
        lease_store=assembled.ownership_store,
        backfill_source=_SynthGapBackfill(),
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=0.0,
    )
    report = exit_pipeline.run_once(_ADD_NOW + timedelta(minutes=3))
    assert report.position_errors == ()
    assert report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def _tightened_stop_candle(symbol, *, low):
    """A closed M3 candle around the derived profit lock whose low crosses it."""
    open_time = _ADD_NOW
    candle = CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=3),
        open=_PROFIT_LOCK_STOP + 0.20 * (_TARGET - _ENTRY_HIGH),
        high=_PROFIT_LOCK_STOP + 0.30 * (_TARGET - _ENTRY_HIGH),
        low=low,
        close=_ENTRY_HIGH - 0.25 * _ENTRY_STOP_GAP,
        volume=10.0,
    )
    return SymbolSnapshot(
        frame_id=f"tight-stop:{symbol}",
        symbol=symbol,
        captured_at=open_time + timedelta(minutes=3),
        coherent_watermark=open_time + timedelta(minutes=3),
        fields={},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("tight-stop",), BASE, 1
        ),
    )


def _hold_plan(position):
    """A minimal HOLD ManageTickPlan (its idempotency_key seeds the re-arm coids)."""
    from auto_trade.position.models import Situation as _S
    from auto_trade.position.priority import resolve_manage_action
    from auto_trade.position.service import ManageJournalEntry, ManageTickPlan

    decision = resolve_manage_action(
        "scn-1:leg-1:BTCUSDT:long",
        "rearm-frame",
        position.position_version,
        (
            SituationFact(
                situation=_S.NO_MATERIAL_CHANGE,
                observed_at=_ADD_NOW,
                evidence_refs=("frame:rearm-frame",),
            ),
        ),
    )
    return ManageTickPlan(
        position_id=decision.position_id,
        decision=decision,
        directive=None,
        reason="hold",
        add_lane_deferred=False,
        journal_entries=(
            ManageJournalEntry(
                position_id=decision.position_id,
                decision_id=decision.decision_id,
                situation=decision.situation.value,
                action=decision.action.value,
                route=decision.required_downstream_route.value,
                reason="hold",
            ),
        ),
    )


# =================== batch-2 — crash-window contract recovery (S1-1 / S1-2) ===================


def test_orphaned_add_protection_debt_is_recovered_by_the_rearm_path(tmp_path, monkeypatch) -> None:
    # batch-2 S1-1: reproduce a fill->arm crash (the ADD fills but its protective stop never arms), so
    # the blended position carries a stuck PROTECTION_DEBT. The REARM path must RECOVER it: on the next
    # manage tick PROTECTION_DEBT (P0) resolves to REARM_PROTECTION, ``_funded_stop_parents`` reads the
    # orphan ADD from the durable effect store (it has no active protective leg), and the re-arm arms
    # its residual credit -> debt 0. The tick after is a clean F6 no-op (fully covered). (The prior
    # false "re-drives THIS arm" contract could not do this — grok-verified.)
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    monkeypatch.setattr(pipeline, "_arm_add_protection", lambda *a, **k: None)  # crash before the arm
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    assert assembled.effect_store.total_protection_debt_quantity() > 0.0  # orphan debt stuck
    monkeypatch.undo()

    # Recovery tick: a benign mark above invalidation and below TP fires only
    # PROTECTION_DEBT -> REARM, which arms the orphan ADD stop.
    # 전제 명시(2026-08-05 gap guard): 이 하네스는 exit 레인을 돌리지 않아 평가 워터마크가
    # 없다 — 라이브에선 exit 레인이 매 no-trigger 틱마다 쓰는 행이다. 신선한 행을 직접 써서
    # "미소진 hole 없음"(가드 통과) 전제를 라이브와 동일하게 만든다.
    from auto_trade.storage.effect_store import position_identity as _pid

    assembled.effect_store.advance_protective_eval_watermark(
        _pid(before.scenario_id, before.leg_id, before.symbol, before.position_side.value),
        "3m",
        _ADD_NOW,
    )
    assembled.snapshot_registry.publish(_benign_snapshot("BTCUSDT", _BENIGN_MARK))
    report = pipeline.run_once(_ADD_NOW + timedelta(seconds=1))
    assert report.position_errors == ()
    assert report.rearmed == 1
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)
    recovered = assembled.effect_store.read_open_protective_positions()[0]
    assert recovered.protected_quantity == pytest.approx(recovered.open_quantity)

    # The next tick is a clean no-op (every funded parent is covered at the target — no churn loop).
    assembled.snapshot_registry.publish(
        _benign_snapshot("BTCUSDT", _BENIGN_MARK, watermark=_ADD_NOW + timedelta(seconds=5))
    )
    report2 = pipeline.run_once(_ADD_NOW + timedelta(seconds=5))
    assert report2.position_errors == ()
    assert report2.rearmed == 0 and report2.held == 1


def test_filled_add_rung_is_durably_consumed_regardless_of_leg_runtime(tmp_path) -> None:
    # batch-2 S1-2: after an ADD fills, its rung is DURABLY consumed — the ADD order stamped its
    # planned_add_leg_id atomically with the fill (``filled_add_rung_ids``). So a re-fire is blocked
    # even though the scenario LegRuntime is still a pre-order WAITING state: the arm->mark crash-window
    # double-add is closed because rung consumption no longer depends on the (non-atomic) scenario mark.
    from auto_trade.entry.lifecycle import LegState

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True  # fills rung "add-leg-2"
    after = assembled.effect_store.read_open_protective_positions()[0]

    assert "add-leg-2" in assembled.effect_store.filled_add_rung_ids(
        after.scenario_id, after.leg_id, after.symbol, after.position_side
    )
    # The filled rung is NOT available even with a fresh WAITING LegRuntime (durable > mark).
    assert pipeline._planned_add_leg(_stored_with_leg_id("add-leg-2", LegState.WAITING), after) is None
    # A DIFFERENT (unfilled) rung is still available — consumption is per-rung, not per-position.
    assert (
        pipeline._planned_add_leg(_stored_with_leg_id("add-leg-9", LegState.WAITING), after)
        is not None
    )


def _stored_with_leg_id(leg_id, state):
    """A minimal ladder scenario carrying LEG1 plus the requested ADD rung/runtime."""
    from types import SimpleNamespace

    from auto_trade.setup.models import LegRole, LegSpec, PriceBand, TriggerSpec

    add_spec = LegSpec(
        leg_id=leg_id,
        role=LegRole.ADD,
        anchor_id="anchor",
        band=PriceBand(low=_ADD_BAND[0], high=_ADD_BAND[1], reference=_ADD_MARK),
        trigger=TriggerSpec(event="e", confirmation="c", max_wait_seconds=60),
        allocation_frac=0.5,
        on_fail="skip",
    )
    leg1_spec = LegSpec(
        leg_id="leg-1",
        role=LegRole.LEG1,
        anchor_id="entry-anchor",
        band=PriceBand(low=BASE_PRICE * 0.9995, high=_ENTRY_HIGH, reference=_ENTRY_HIGH),
        trigger=TriggerSpec(event="e", confirmation="c", max_wait_seconds=60),
        allocation_frac=0.5,
        on_fail="skip",
    )
    return SimpleNamespace(
        candidate=SimpleNamespace(
            legs=(leg1_spec, add_spec),
            payoff=SimpleNamespace(exit_policy=None, targets=()),
        ),
        legs=(SimpleNamespace(leg_id=leg_id, runtime=SimpleNamespace(state=state)),),
    )


# =================== batch-3 — recovery-gate + F6 churn + clean-cancel (grok delta) ===================


def test_recovery_rearm_exempt_from_loss_side_gate_and_exit_closes(tmp_path) -> None:
    # batch-3 MAJOR-1: a RECOVERY re-arm (restoring the recorded stop, enforce_loss_side=False) MUST
    # arm even when the mark has already passed the stop (LONG mark <= stop) — else a debt recovery
    # loops forever (REARM elected every tick, never arming). The restored stop then closes normally
    # via the STANDARD exit sim (single exit path). A NEW tighten would still be gated (next test).
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    after = assembled.effect_store.read_open_protective_positions()[0]

    plan = _hold_plan(after)
    lease = _lease(assembled)
    # The mark has already crossed below the recorded stop (a self-firing level for a NEW
    # tighten) — a recovery restores it regardless.
    armed = pipeline._arm_stop(
        plan.decision.idempotency_key, after, _STOP, after.open_quantity, _BELOW_STOP_MARK, lease,
        _ADD_NOW, enforce_loss_side=False,
    )
    assert len(armed) == 2  # recovery arms both funded parents despite mark <= stop
    pipeline._supersede(
        after, SupersedeScope.ALL_PROTECTIVE_LEGS, plan.decision.idempotency_key, lease,
        _ADD_NOW, armed,
    )
    assert assembled.effect_store.total_protection_debt_quantity() == pytest.approx(0.0)

    # The restored structural stops trigger through the standard exit-lane sim on a crossing candle.
    assembled.snapshot_registry.publish(_stop_candle("BTCUSDT", low=_DEEP_BELOW_STOP))
    report = ExitExecutionPipeline(
        effect_store=assembled.effect_store,
        snapshot_source=assembled.snapshot_registry,
        lease_store=assembled.ownership_store,
        backfill_source=_SynthGapBackfill(),
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=0.0,
    ).run_once(_ADD_NOW + timedelta(minutes=3))
    assert report.position_errors == ()
    assert report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def test_new_tighten_gate_blocks_a_gain_side_stop(tmp_path) -> None:
    # batch-3 MAJOR-1 (the retained defense): a NEW TIGHTEN (enforce_loss_side=True) to a stop on the
    # GAIN side of the mark (a self-firing level) arms NOTHING — the defense-in-depth guard is kept
    # for genuine tightens even though the recovery path is exempt.
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    after = assembled.effect_store.read_open_protective_positions()[0]
    # The stop is above the mark for a LONG (gain side -> would fire immediately).
    blocked = pipeline._arm_stop(
        _hold_plan(after).decision.idempotency_key, after, _GAIN_SIDE_STOP, after.open_quantity, _ENTRY_HIGH,
        _lease(assembled), _ADD_NOW, enforce_loss_side=True,
    )
    assert blocked == frozenset()


def test_partial_reduce_leaves_no_rearm_churn(tmp_path) -> None:
    # batch-3 MAJOR-2: after a TP1 partial reduce on a blended (ENTRY+ADD) position the per-parent
    # credit distribution legitimately leaves the ADD parent with NO stop (its credit fell to 0), yet
    # the position is FULLY covered (debt 0). A subsequent rearm-elected situation (guard unavailable
    # -> EXCHANGE_DEGRADED) must NO-OP (F6 = debt-covered + a valid target STOP), not cancel+rearm
    # every tick. The old "every funded parent holds a stop at target" F6 would churn forever here.
    from tests.auto_trade.app.test_manage_execution import _RaisingBracket, _manage_pipeline

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _attach_target_charter(assembled, intent)
    before = assembled.effect_store.read_open_protective_positions()[0]
    add_pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, add_pipeline, _add_intent(before)) is True
    pre_partial = assembled.effect_store.read_open_protective_positions()[0]

    # The charter's declared take-profit coordinate banks a partial and re-arms the residual STOP.
    # A LATER watermark than the ADD tick so the
    # registry accepts the replace.
    # 전제 명시(2026-08-05 partial gap guard): 이 하네스는 exit 레인을 돌리지 않아 평가 워터마크가
    # 영영 없다 — 라이브에선 exit 레인이 매 no-trigger 틱마다 쓰는 행이다. 신선한 행을 직접 써서
    # "미소진 hole 없음"(가드 통과) 전제를 라이브와 동일하게 만든다.
    from auto_trade.storage.effect_store import position_identity

    assembled.effect_store.advance_protective_eval_watermark(
        position_identity(
            before.scenario_id, before.leg_id, before.symbol, before.position_side.value
        ),
        "3m",
        _ADD_NOW,
    )
    _publish_mark(
        assembled, _TARGET_CROSS_MARK, _ADD_NOW + timedelta(seconds=1), regime=MarketRegime.RANGE
    )
    tp = add_pipeline.run_once(_ADD_NOW + timedelta(seconds=1))
    assert tp.position_errors == () and tp.reduced == 1
    residual = assembled.effect_store.read_open_protective_positions()[0]
    assert residual.open_quantity == pytest.approx(pre_partial.open_quantity * 0.6, abs=0.001)
    assert residual.protected_quantity == pytest.approx(residual.open_quantity)  # debt 0 after partial

    # A rearm-elected situation (liquidation guard unavailable -> EXCHANGE_DEGRADED) run TWICE.
    degraded = _manage_pipeline(assembled, bracket_source=_RaisingBracket())
    _publish_mark(assembled, _ABOVE_ENTRY_MARK, _ADD_NOW + timedelta(seconds=2))
    first = degraded.run_once(_ADD_NOW + timedelta(seconds=2))
    _publish_mark(assembled, _ABOVE_ENTRY_MARK, _ADD_NOW + timedelta(seconds=3))
    second = degraded.run_once(_ADD_NOW + timedelta(seconds=3))
    # Both ticks are clean no-ops (F6 debt-covered + target STOP present) — no cancel+rearm churn.
    assert first.position_errors == () and second.position_errors == ()
    assert first.rearmed == 0 and second.rearmed == 0
    assert first.held == 1 and second.held == 1


def test_a_resumed_reduce_refuses_to_over_close_a_closed_position(tmp_path) -> None:
    """HF-2 item 5a: the RESUME path re-checks what the claim-time guard would have enforced.

    A crash between a reduce's claim and its fill leaves a durable CLAIMED+PREPARED effect.
    ``_market_reduce`` resumes off that projection WITHOUT re-claiming (the rebuilt order's clock
    cannot reproduce the claim), so the store's ``position_not_open`` / ``reduce_exceeds_open`` guard
    never runs again — and the position can be gone by then. Resuming would fill a reduce against a
    position that no longer exists.

    Driven exactly that way: the fill is suppressed on the first tick (the crash), the position is then
    closed through the store, and the SAME frame is re-ticked so the same decision resumes the same
    coid.
    """
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    _attach_target_charter(assembled, intent)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)

    # TICK 1 with the fill suppressed = the claim->fill crash window.
    prepared: list[str] = []

    def _crash_before_fill(reduce_coid, *args, **kwargs):
        prepared.append(reduce_coid)

    pipeline._fill_reduce = _crash_before_fill
    # The declared target zone elects the partial that reaches the resume seam.
    _publish_mark(assembled, _TARGET_CROSS_MARK, _ADD_NOW, regime=MarketRegime.RANGE)
    pipeline.run_once(_ADD_NOW)
    assert prepared, "the partial did not reach the reduce lane"
    reduce_coid = prepared[0]
    assert (
        assembled.effect_store.read_projection(reduce_coid).status
        is ExecutionStatus.PREPARED
    )

    # The position is closed through the store while that effect sits unfilled.
    lease = _lease(assembled)
    flatten = build_reduce_order(
        replace(
            _reduce_approval(before),
            quantity=before.open_quantity,
            close_position=True,
        ),
        before.entry_projection,
        client_order_id="flatten-out-of-band", close_reason="manage:test")
    assembled.effect_store.prepare_management(flatten)
    assembled.effect_store.record_execution(
        ExecutionEvent(
            event_id="flatten-out-of-band-fill",
            client_order_id=flatten.client_order_id,
            exchange_order_id="shadow:flatten",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=before.open_quantity,
            average_fill_price=before.average_entry_price,
            source_sequence=9,
            observed_at=_ADD_NOW + timedelta(seconds=1),
        ),
        lease,
    )
    assert assembled.effect_store.read_shadow_account().open_positions == ()

    # TICK 2 on the SAME frame with the real fill restored: the resume must REFUSE, not fill.
    del pipeline._fill_reduce
    report = pipeline.run_once(_ADD_NOW)
    assert report.position_errors == ()
    assert (
        assembled.effect_store.read_projection(reduce_coid).cumulative_filled_quantity
        == 0.0
    )
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def _reduce_approval(position):
    """A minimal REDUCE ManagementApproval bound to ``position`` (test-local, store-level flatten)."""
    from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef

    return ManagementApproval(
        management_approval_id="flatten-out-of-band-approval",
        position_ref=PositionRef(
            position.scenario_id,
            position.leg_id,
            position.symbol,
            position.position_side,
        ),
        action=OrderAction.REDUCE,
        quantity=position.open_quantity,
        close_position=True,
        stop_price=None,
        take_profit_price=None,
        issued_at=_ADD_NOW,
        expires_at=_ADD_NOW + timedelta(minutes=5),
    )


def test_a_hazard_shrinks_the_add_size_instead_of_collapsing_its_budget(tmp_path) -> None:
    """HF-2 item 1 invariant: a hazard SIZES an ADD down by ``multiplier x`` instead of collapsing the
    budget that would refuse it.

    SCOPE (FIX-D): the invariant is about BUDGET-COORDINATE denials (the regression below). A hazard
    CAN still deny by shrinking the leg under an absolute ADD-1 floor (``below_venue_minimum`` /
    ``add_below_min_unit``) — an intended fail-closed judgment, pinned in
    ``tests/auto_trade/risk/test_venue_quantity_filter.py``.

    The regression: the hazard axis used to shrink ``RiskLimits`` for the ADD lane. That is
    ratio-preserving for an ENTRY, but an ADD nets the EXISTING leg's risk out of the per-trade R
    budget ("the blended position owns one R"), so a shrunken budget minus the FULL existing risk
    collapsed the increment and a normally-allowed scale-in came back ``no_addable_quantity``
    (codex reproduction: qty 6.6667 -> deny). The axis now scales the approved QUANTITY instead, so no
    budget is mixed across scaled and unscaled units.

    HF-3 strengthened the assertion below to an EXACT equality. This fixture's calm ADD is bound by
    ``margin_capacity``, not by the R axis, and while the multiplier was applied to the LIMITS that cap
    did not scale at all — so the hazard was a partial (here 0.75x) or total no-op depending on the
    fixture. The multiplier is now applied once to the min-combine's winning notional, so the shrink is
    exactly ``m`` whichever cap won.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    intent = _add_intent(before)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)

    calm = _add_pipeline(assembled)
    calm_decision = calm._evaluate_add(intent, before, _ADD_NOW)
    assert calm_decision is not None and calm_decision.allowed
    calm_quantity = calm_decision.approval.quantity

    hazard = _add_pipeline(assembled)
    hazard._hazard_size_multiplier = lambda _as_of, **_kw: 0.5
    hazard_decision = hazard._evaluate_add(intent, before, _ADD_NOW)

    assert hazard_decision is not None
    assert hazard_decision.allowed is True  # no budget-coordinate deny was manufactured
    # Half, even though this fixture's binding cap is ``margin_capacity`` (a non-R cap that no
    # limits-scaling could reach). Per-cap coverage is at the 06 level in
    # tests/auto_trade/risk/test_management_intent.py.
    # ADD-1: the shrink is ``quantize(m x calm)`` — this BTCUSDT bracket's step is 0.001, so a calm
    # 0.081 halves to 0.0405 and truncates DOWN to 0.040. The invariant is unchanged in substance (a
    # hazard only ever makes an ADD smaller, and never denies it); it is exact only up to the venue
    # grid, which no sizing axis may round up past.
    assert "margin_capacity" in calm_decision.approval.constraint_bindings
    step = calm._bracket_source.current(before.symbol, _ADD_NOW).step_size
    assert hazard_decision.approval.quantity == pytest.approx(
        calm_quantity * 0.5, abs=step
    )
    assert hazard_decision.approval.quantity <= calm_quantity * 0.5
    # The binding label reports the book's tightest cap, not a hazard-scaled one.
    assert (
        hazard_decision.approval.constraint_bindings
        == calm_decision.approval.constraint_bindings
    )
    # The approval stays internally consistent (built by 06, never post-scaled by the app).
    assert hazard_decision.approval.notional == pytest.approx(
        hazard_decision.approval.quantity * hazard_decision.approval.approved_entry_price
    )
    # A multiplier of 1.0 is byte-identical to the calm path (no second evaluation).
    neutral = _add_pipeline(assembled)
    neutral._hazard_size_multiplier = lambda _as_of, **_kw: 1.0
    neutral_decision = neutral._evaluate_add(intent, before, _ADD_NOW)
    assert neutral_decision.approval.quantity == pytest.approx(calm_quantity)


def test_zero_fill_add_rung_stays_reavailable_partial_is_consumed(tmp_path) -> None:
    # batch-3 MINOR: the durable consumption key registers ONLY a genuinely-filled ADD. A prepared but
    # ZERO-FILL ADD rung is NOT in filled_add_rung_ids (re-available, clean-cancel); once it holds ANY
    # fill it is permanently consumed (a partial-then-cancelled rung's units are already blended).
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    lease = _lease(assembled)
    # Drive the 06 gate + 07 prepare/claim for a rung, but DO NOT fill it (0-fill).
    intent = _add_intent(before)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    decision = pipeline._evaluate_add(intent, before, _ADD_NOW)
    assert decision is not None and decision.allowed
    from auto_trade.execution.models import build_add_approved_order
    from auto_trade.execution.approval import ApprovalContext
    from auto_trade.storage.effect_store import EffectState

    add_coid = f"mng-add:{intent.manage_intent_id}"
    order = build_add_approved_order(
        approval=decision.approval, decision_id=intent.decision_id,
        scenario_id=intent.scenario_id, cell_key=intent.cell_key,
        client_order_id=add_coid, quantity=decision.approval.quantity,
    )
    assembled.effect_store.prepare(order, decision.reservation, planned_add_leg_id="add-leg-2",
                                   **_campaign_cost_arguments(decision, pipeline._limits))
    ctx = ApprovalContext(
        now=_ADD_NOW, portfolio_version=order.portfolio_version,
        reservation_version=order.reservation_version, bracket_version=order.bracket_version,
        health_version=order.health_version, kill_epoch=order.kill_epoch, kill_entries=False,
    )
    assert assembled.effect_store.claim(order, ctx, lease).state is EffectState.CLAIMED

    ident = (before.scenario_id, before.leg_id, before.symbol, before.position_side)
    # 0-fill so far -> NOT consumed (re-available).
    assert "add-leg-2" not in assembled.effect_store.filled_add_rung_ids(*ident)
    # Record a PARTIAL fill -> now durably consumed (permanently).
    assembled.effect_store.record_execution(
        ExecutionEvent(
            event_id=f"partial|{add_coid}",
            client_order_id=add_coid,
            exchange_order_id=f"shadow-mng-add:{add_coid}",
            status=ExecutionStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=decision.approval.quantity / 2.0,
            average_fill_price=_ADD_MARK,
            source_sequence=1,
            observed_at=_ADD_NOW,
            fee_quote=0.0,
            liquidity_role="taker",
        ),
        lease,
    )
    assert "add-leg-2" in assembled.effect_store.filled_add_rung_ids(*ident)


@pytest.mark.parametrize(
    ("parent_change", "expected_reason"),
    (
        # The durable target/campaign guards now reject these crash images
        # before the app's second parent check or any public-book fill.
        ("position_gone", "exposure recheck: exposure physical parents changed"),
        ("position_version", "exposure recheck: exposure parent quantity/cost/version is not explained by own fills"),
        ("protection_missing", "campaign_risk_unavailable"),
        ("stop_into_band", "add_band_crosses_current_stop"),
        ("protection_debt", "protection_debt_before_add_fill"),
        ("fill_crosses_stop", "add_fill_crosses_current_stop"),
    ),
)
def test_crash_resumed_claim_revalidates_parent_safety(
    tmp_path,
    parent_change,
    expected_reason,
) -> None:
    """A pre-crash 06 approval cannot bypass current stop/debt state on resume."""
    from auto_trade.execution.approval import ApprovalContext
    from auto_trade.execution.models import build_add_approved_order
    from auto_trade.storage.effect_store import EffectState

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    lease = _lease(assembled)
    intent = _add_intent(before)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    decision = pipeline._evaluate_add(intent, before, _ADD_NOW)
    assert decision is not None and decision.allowed
    add_coid = f"mng-add:{intent.manage_intent_id}"
    order = build_add_approved_order(
        approval=decision.approval,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        cell_key=intent.cell_key,
        client_order_id=add_coid,
        quantity=decision.approval.quantity,
    )
    assembled.effect_store.prepare(
        order,
        decision.reservation,
        planned_add_leg_id=intent.planned_add_leg_id,
        **_campaign_cost_arguments(decision, pipeline._limits),
    )
    assert assembled.effect_store.claim(
        order,
        ApprovalContext(
            now=_ADD_NOW,
            portfolio_version=order.portfolio_version,
            reservation_version=order.reservation_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            kill_entries=False,
        ),
        lease,
    ).state is EffectState.CLAIMED

    # Crash before fill. Durable parent safety changes without consuming the old approval.
    if parent_change == "position_gone":
        # The exit reducer's terminal durable effect is deletion of this authority row. Inject that
        # post-commit state directly: this test owns ADD resume fencing, not the exit simulator.
        with sqlite3.connect(assembled.effect_store._path) as connection:
            connection.execute(
                "DELETE FROM shadow_account_positions WHERE position_id = ?",
                (f"{before.scenario_id}:{before.leg_id}:{before.symbol}:"
                 f"{before.position_side.value}",),
            )
        assert assembled.effect_store.read_open_protective_positions() == ()
    elif parent_change == "position_version":
        with sqlite3.connect(assembled.effect_store._path) as connection:
            connection.execute(
                "UPDATE shadow_account_positions "
                "SET position_version = position_version + 1 "
                "WHERE position_id = ?",
                (f"{before.scenario_id}:{before.leg_id}:{before.symbol}:"
                 f"{before.position_side.value}",),
            )
    elif parent_change == "protection_missing":
        from auto_trade.execution.lifecycle import ExecutionEvent

        stop_leg = next(
            leg
            for leg in before.protective_legs
            if leg.order_kind is OrderKind.STOP_MARKET
            and leg.projection.status is ExecutionStatus.NEW
        )
        assembled.effect_store.record_execution_batch(
            (
                ExecutionEvent(
                    event_id=f"cancel-stop-before-add|{stop_leg.client_order_id}",
                    client_order_id=stop_leg.client_order_id,
                    exchange_order_id=stop_leg.projection.exchange_order_id,
                    status=ExecutionStatus.CANCELED,
                    cumulative_filled_quantity=stop_leg.projection.cumulative_filled_quantity,
                    average_fill_price=None,
                    source_sequence=stop_leg.projection.last_source_sequence + 1,
                    observed_at=_ADD_NOW,
                ),
            ),
            lease,
        )
        # A missing STOP normally also revokes protection credit. Restore the credited parent row to
        # emulate a corrupt/stale-credit crash image and prove the explicit no-STOP fail-closed branch
        # cannot be bypassed merely because the numeric debt looks covered.
        with sqlite3.connect(assembled.effect_store._path) as connection:
            connection.execute(
                "UPDATE execution_projections SET protected_quantity = ? "
                "WHERE client_order_id = ?",
                (before.open_quantity, before.entry_client_order_id),
            )
    elif parent_change == "stop_into_band":
        # A protective tighten deliberately does not bump position_version, so stop geometry itself
        # must be re-read rather than relying on version alone.
        tightened = _ADD_MARK
        armed = pipeline._arm_stop(
            "crash-resume-stop-tighten",
            before,
            tightened,
            before.open_quantity,
            _PROFIT_MARK,
            lease,
            _ADD_NOW,
        )
        pipeline._supersede(
            before,
            SupersedeScope.STOP_LEG_ONLY,
            "crash-resume-stop-tighten",
            lease,
            _ADD_NOW,
            armed,
        )
    elif parent_change == "protection_debt":
        # Emulate a reconciled partial protection loss while one stop remains active. This is the
        # exact durable shape the fresh 06 protection-debt gate rejects.
        with sqlite3.connect(assembled.effect_store._path) as connection:
            connection.execute(
                "UPDATE execution_projections "
                "SET protected_quantity = protected_quantity / 2.0 "
                "WHERE client_order_id = ?",
                (before.entry_client_order_id,),
            )
    if parent_change != "position_gone":
        changed = assembled.effect_store.read_open_protective_positions()[0]
        if parent_change == "position_version":
            assert changed.position_version == before.position_version + 1
        else:
            assert changed.position_version == before.position_version
        if parent_change == "stop_into_band":
            assert pipeline._stop_price(changed) == pytest.approx(_ADD_MARK)
        elif parent_change == "protection_debt":
            assert pipeline._stop_price(changed) is not None
            assert changed.protected_quantity < changed.open_quantity
        elif parent_change == "protection_missing":
            assert pipeline._stop_price(changed) is None

    resume_at = _ADD_NOW + timedelta(seconds=1)
    resumed = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=(
            _StopCrossedDepth()
            if parent_change == "fill_crosses_stop"
            else _FutureDepth(assembled.source, resume_at)
        ),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=_ADD_LIMITS,
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=assembled.portfolio_store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=lambda: _ADD_NOW,
    )
    resume_lease = assembled.ownership_store.acquire(
        "effect-outbox",
        _ENTRY_LEASE_OWNER_ID,
        resume_at,
        timedelta(seconds=60),
    )

    assert resumed._execute_add(intent, _ADD_MARK, resume_lease, resume_at) is False
    add_projection = assembled.effect_store.read_projection(add_coid)
    assert add_projection.status is ExecutionStatus.PREPARED
    assert add_projection.cumulative_filled_quantity == 0.0
    with sqlite3.connect(assembled.effect_store._path) as connection:
        row = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (add_coid,),
        ).fetchone()
    assert row == ("denied", expected_reason)
    assert assembled.effect_store.filled_add_rung_ids(
        before.scenario_id,
        before.leg_id,
        before.symbol,
        before.position_side,
    ) == frozenset()


@pytest.mark.parametrize(
    ("fill_bid", "target_near_edge", "ladder_entry_near_edge", "expected_reason"),
    (
        (106.0, None, None, "add_fill_crosses_current_stop"),
        # S03: 체결 시점 목표 재검의 임계는 손익분기다 — 100.2 체결에서 100.15 목표의 보상 0.05 는
        # 그 좌표의 왕복 수수료 0.1002 를 못 갚는다.
        (100.2, 100.15, None, "add_geometry_invalid_at_fill"),
        (100.1, None, 100.0, "add_rung_reward_under_fee_floor_at_fill"),
    ),
)
def test_short_add_actual_fill_gates_are_directionally_symmetric(
    tmp_path,
    fill_bid,
    target_near_edge,
    ladder_entry_near_edge,
    expected_reason,
) -> None:
    """STOP, target, and ladder final-fill gates are not LONG-only integration accidents."""
    from auto_trade.execution.protection import protection_ack_event
    from tests.auto_trade.app.test_shadow_e2e_smoke import _build
    from tests.auto_trade.execution.test_models_approval import NOW as ENTRY_NOW
    from tests.auto_trade.storage.test_shadow_account_ledger import (
        _activate_protective,
        _claim_entry,
        _entry_order_for_side,
        _fill,
        _protective_close,
    )
    from tests.auto_trade.risk.test_management_intent import (
        _bracket as _risk_bracket,
        _portfolio as _risk_portfolio,
        _position_risk as _risk_position,
    )
    from tests.auto_trade.app.test_entry_execution import _FakeBracketPort

    assembled, _weapons, _transport = _build(tmp_path)
    entry_order, entry_decision = _entry_order_for_side(Side.SHORT)
    assembled.effect_store.prepare(entry_order, entry_decision.reservation)
    entry_lease = assembled.ownership_store.acquire(
        "effect-outbox",
        _ENTRY_LEASE_OWNER_ID,
        ENTRY_NOW,
        timedelta(minutes=10),
    )
    _claim_entry(assembled.effect_store, entry_order, entry_decision, entry_lease)
    entry_projection = assembled.effect_store.record_execution(
        _fill(
            entry_order,
            event_id="short-add-parent-fill",
            price=entry_order.reference_price,
        ),
        entry_lease,
    )
    stop = _protective_close(entry_order, entry_projection, stop_price=105.0)
    assembled.effect_store.prepare_management(stop)
    _activate_protective(assembled.effect_store, stop, entry_lease)
    assembled.effect_store.record_protection(
        protection_ack_event(
            entry_projection,
            stop,
            source_sequence=2,
            observed_at=ENTRY_NOW + timedelta(seconds=2),
        ),
        entry_lease,
    )
    before = assembled.effect_store.read_open_protective_positions()[0]
    assert before.position_side is Side.SHORT
    assert before.protected_quantity == pytest.approx(before.open_quantity)

    class _ShortPortfolio:
        def current(self, now):
            return _risk_portfolio(
                as_of=now,
                positions=(
                    _risk_position(
                        position_id=(
                            f"{before.scenario_id}:{before.leg_id}:{before.symbol}:"
                            f"{before.position_side.value}"
                        ),
                        side=Side.SHORT,
                        position_version=before.position_version,
                        quantity=before.open_quantity,
                        entry_price=before.average_entry_price,
                        mark_price=102.0,
                        stop_price=105.0,
                        leverage=before.entry_leverage,
                    ),
                ),
            )

    source = _ShortDecisionThenFillDepth(fill_bid)
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=source,
        bracket_source=_FakeBracketPort(
            _risk_bracket(
                as_of=_ADD_NOW - timedelta(minutes=1),
                expires_at=_ADD_NOW + timedelta(hours=1),
            )
        ),
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        # This independent 100-unit SHORT fixture carries a wider stop than the U13 blueprint;
        # give it enough per-trade R to reach the final-fill gates this parametrization targets.
        limits=replace(
            _ADD_LIMITS,
            max_fill_risk_drift=1.15,
            style_base_r={**_ADD_LIMITS.style_base_r, "swing": 0.02},
        ),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration(),
        portfolio_port=_ShortPortfolio(),
        knowledge_clock=lambda: _ADD_NOW,
    )
    intent = _add_intent(
        before,
        # 밴드 하단이 06 사전 게이트의 worst-fill 이다. 하한이 0.2424%→0.3030% 로 오르며(FEE-1)
        # 101.0 은 사전 게이트에서 먼저 걸려 **체결가 재검사에 도달하지 못했다** — 이 테스트가 보려는
        # 것은 사전 게이트가 아니라 최종 체결 게이트이므로 밴드를 하한 위로 옮긴다.
        add_band=(101.5, 103.0),
        target_near_edge=target_near_edge,
        ladder_entry_near_edge=ladder_entry_near_edge,
        current_stop=105.0,
        cell_key=CellKey(
            strategy_id="A_pullback_swing",
            regime="trend",
            side=Side.SHORT,
            style="swing",
        ),
    )
    _publish_mark(assembled, 102.0, _ADD_NOW)
    add_lease = assembled.ownership_store.acquire(
        "effect-outbox",
        _ENTRY_LEASE_OWNER_ID,
        _ADD_NOW,
        timedelta(seconds=60),
    )

    assert pipeline._execute_add(intent, 102.0, add_lease, _ADD_NOW) is False

    add_coid = f"mng-add:{intent.manage_intent_id}"
    with sqlite3.connect(assembled.effect_store._path) as connection:
        row = connection.execute(
            "SELECT state, reason FROM effect_outbox WHERE client_order_id = ?",
            (add_coid,),
        ).fetchone()
    assert row == ("denied", expected_reason)
    assert assembled.effect_store.read_projection(add_coid).status is ExecutionStatus.PREPARED
    assert assembled.effect_store.filled_add_rung_ids(
        before.scenario_id,
        before.leg_id,
        before.symbol,
        before.position_side,
    ) == frozenset()


# ============================ gate 3 — post-ADD exit-lane close (OCO probe) ============================


def test_post_add_position_closes_whole_blend_on_stop_and_settles_blended_net_r(tmp_path) -> None:
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before)) is True
    blended = assembled.effect_store.read_shadow_account().open_positions[0].quantity

    # A candle whose low crosses the structural stop — the exit lane reconstructs the WHOLE bracket
    # (entry stop + ADD stop + entry TP, three OCO legs under TWO parents) and closes the blend.
    assembled.snapshot_registry.publish(
        _stop_candle("BTCUSDT", low=_DEEP_BELOW_STOP)
    )
    exit_pipeline = ExitExecutionPipeline(
        effect_store=assembled.effect_store,
        snapshot_source=assembled.snapshot_registry,
        lease_store=assembled.ownership_store,
        backfill_source=_SynthGapBackfill(),
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=0.0,
    )
    report = exit_pipeline.run_once(_ADD_NOW + timedelta(minutes=3))

    assert report.position_errors == ()
    assert report.closed == 1
    # The blended position is fully gone (no residual) — the OCO reconstruction across two parents
    # closed exactly the blended quantity.
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # A blended net-R was settled across the ENTRY + ADD funded legs (a stop-out -> negative net_r).
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    closes = [f for f in fills if f.action.value == "protect" and f.net_r is not None]
    assert closes, "the protective close must settle a net_r"
    assert closes[-1].net_r < 0  # a stop-out is a loss
    assert blended > before.open_quantity


# ============================ gate 4 — TIGHTEN + ADD same-tick augmentation ============================


def test_tighten_and_add_coexist_on_one_plan() -> None:
    # gate 4: the augmentation gate assembles an ADD intent BESIDE an elected protective directive
    # when a P5 add fact fired (suppressed) and the elected action is TIGHTEN_STOP — and the plan
    # contract now permits the pair (Turtle: raise stop + add on one tick).
    from auto_trade.position.intent import TightenDirective
    from auto_trade.position.service import ManageJournalEntry, ManageTickPlan
    from tests.auto_trade.position.test_intent import _decision, _frame, _position

    decision = _decision(Situation.EXHAUSTION_GIVEBACK)  # a P3 TIGHTEN elect
    frame = _frame(_position(current_stop=95.0))
    # A minimal well-formed TightenDirective (its exact geometry is irrelevant to the contract test).
    from auto_trade.position.intent import build_tighten_directive
    from auto_trade.position.models import ProposedGeometry as _Geo

    tighten = build_tighten_directive(
        _decision(Situation.EXHAUSTION_GIVEBACK, geometry=_Geo(stop_price=96.0)),
        frame,
        issued_at=frame.observed_at,
        ttl_sec=60,
    ).directive
    assert isinstance(tighten, TightenDirective)
    # A tighten directive + an add intent is now a valid plan (augmentation exception).
    # Build any rung-stable add intent for the same position identity.
    from auto_trade.position.priority import resolve_manage_action as _resolve

    add_decision = _resolve(
        "position-1",
        "frame-1",
        7,
        (
            SituationFact(
                situation=Situation.PLANNED_LADDER_READY,
                observed_at=frame.observed_at,
                evidence_refs=("frame:frame-1", "planned_add_leg:add-leg-2"),
            ),
        ),
        proposed_geometry=ProposedGeometry(add_band=(90.0, 95.0)),
    )
    add_intent = build_add_intent(
        add_decision,
        frame,
        cell_key=CellKey(strategy_id="s", regime="trend", side=Side.LONG, style="swing"),
        planned_add_leg_id="add-leg-2",
        created_at=frame.observed_at,
        ttl_sec=60,
    )
    plan = ManageTickPlan(
        position_id=decision.position_id,
        decision=decision,
        directive=tighten,
        reason="accepted",
        add_lane_deferred=False,
        journal_entries=(
            ManageJournalEntry(
                position_id=decision.position_id,
                decision_id=decision.decision_id,
                situation=decision.situation.value,
                action=decision.action.value,
                route=decision.required_downstream_route.value,
                reason="accepted",
            ),
        ),
        add_intent=add_intent,
    )
    assert plan.directive is tighten and plan.add_intent is add_intent


# ============================ shared snapshot helpers ============================


def _meta(mark_time):
    from auto_trade.market_data.quality import FieldMeta, FieldQuality

    return FieldMeta(
        source="add-test",
        event_time=mark_time,
        received_time=mark_time,
        received_monotonic=1.0,
        sequence=1,
        quality=FieldQuality.VALID,
    )


def _benign_snapshot(symbol, mark, *, watermark=None):
    from auto_trade.market_data.quality import Observed

    watermark = watermark or _ADD_NOW + timedelta(seconds=1)
    candle = CandleBar(
        open_time=BASE,
        close_time=BASE + timedelta(minutes=3),
        open=_ADD_MARK,
        high=_ENTRY_HIGH,
        low=_ADD_BAND[0],
        close=_ADD_MARK,
        volume=10.0,
    )
    return SymbolSnapshot(
        frame_id=f"add-benign:{symbol}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={"mark": Observed(value=mark, meta=_meta(watermark))},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("add-test",), BASE, 1
        ),
    )


def _stop_candle(symbol, *, low):
    open_time = _ADD_NOW
    close_time = _ADD_NOW + timedelta(minutes=3)
    candle = CandleBar(
        open_time=open_time,
        close_time=close_time,
        open=_STOP + 0.50 * _ENTRY_STOP_GAP,
        high=_STOP + 0.75 * _ENTRY_STOP_GAP,
        low=low,
        close=_BELOW_STOP_MARK,
        volume=10.0,
    )
    return SymbolSnapshot(
        frame_id=f"add-stop:{symbol}",
        symbol=symbol,
        captured_at=close_time,
        coherent_watermark=close_time,
        fields={},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("add-stop",), BASE, 1
        ),
    )


# ============================ 42j-a — TP1∩BE residual graft (real-path) ============================


def test_arm_residual_stop_grafts_breakeven_when_more_protective(tmp_path) -> None:
    # grok REFUTE batch-2 S2-3 (real-path integration): a ReduceDirective's residual_stop_price (a BE
    # graft) is planted at the actual re-armed residual STOP when it is MORE protective than the
    # The graft is below the rung mark but above the structural stop, so it is strictly tighter.
    assembled, _i, _c, _ep = _open_bracketed_position(tmp_path)
    pos = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    plan = _hold_plan(pos)
    lease = _lease(assembled)
    armed = pipeline._arm_residual_stop(
        plan, pos, _ADD_MARK, lease, _ADD_NOW, graft_stop=_LOSS_SIDE_TIGHTEN
    )
    assert armed
    pipeline._supersede(
        pos, SupersedeScope.ALL_PROTECTIVE_LEGS, plan.decision.idempotency_key, lease, _ADD_NOW, armed
    )
    reread = assembled.effect_store.read_open_protective_positions()[0]
    new_stops = [
        leg for leg in reread.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and leg.projection.status is ExecutionStatus.NEW
    ]
    assert new_stops and all(
        leg.stop_price == pytest.approx(_LOSS_SIDE_TIGHTEN) for leg in new_stops
    )


def test_arm_residual_stop_graft_never_loosens_the_recorded_stop(tmp_path) -> None:
    # The graft can only ratchet: a level below the structural stop is ignored in favor of that stop
    # locked in test_service_cancel_resting.py::test_more_protective_stop_never_retreats).
    assembled, _i, _c, _ep = _open_bracketed_position(tmp_path)
    pos = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    plan = _hold_plan(pos)
    lease = _lease(assembled)
    armed = pipeline._arm_residual_stop(
        plan, pos, _ADD_MARK, lease, _ADD_NOW, graft_stop=_LOOSER_THAN_STOP
    )
    assert armed
    pipeline._supersede(
        pos, SupersedeScope.ALL_PROTECTIVE_LEGS, plan.decision.idempotency_key, lease, _ADD_NOW, armed
    )
    reread = assembled.effect_store.read_open_protective_positions()[0]
    new_stops = [
        leg for leg in reread.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and leg.projection.status is ExecutionStatus.NEW
    ]
    assert new_stops and all(leg.stop_price == pytest.approx(_STOP) for leg in new_stops)


def test_arm_residual_stop_without_graft_uses_the_recorded_stop(tmp_path) -> None:
    # graft None (no BREAKEVEN_EARNED co-fire) -> pre-carve-out behavior: residual re-armed at the
    # recorded structural stop only. Byte-identical to the path before the 42j-a graft.
    assembled, _i, _c, _ep = _open_bracketed_position(tmp_path)
    pos = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    plan = _hold_plan(pos)
    lease = _lease(assembled)
    armed = pipeline._arm_residual_stop(plan, pos, _ADD_MARK, lease, _ADD_NOW, graft_stop=None)
    assert armed
    pipeline._supersede(
        pos, SupersedeScope.ALL_PROTECTIVE_LEGS, plan.decision.idempotency_key, lease, _ADD_NOW, armed
    )
    reread = assembled.effect_store.read_open_protective_positions()[0]
    new_stops = [
        leg for leg in reread.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and leg.projection.status is ExecutionStatus.NEW
    ]
    assert new_stops and all(leg.stop_price == pytest.approx(_STOP) for leg in new_stops)


# ═════════ ADD-1 S1 — the frame latch, generalized from PYRAMID-only to per-family ═════════
#
# The S2-2 latch comment described "small units chained on a frozen frame" verbatim, but the latch
# itself was keyed on ``position_id`` alone and only consulted on the PYRAMID path — while the lane
# that actually chained was SECONDARY (15 filled adds on one DOGE position). Re-keying to
# (position_id, family) bounds every family per observation window and must leave the pyramid's own
# behaviour byte-identical.


def _permission_only_pyramid_scenario():
    """A MOMENTUM scenario with NO fee-covered ADD rung = a permission-only pyramid plan."""
    from types import SimpleNamespace

    from auto_trade.setup.models import ExitPolicy, ExitStyle, ThesisKind

    return SimpleNamespace(
        legs=(),
        candidate=SimpleNamespace(
            legs=(),
            payoff=SimpleNamespace(
                targets=(),
                exit_policy=ExitPolicy(
                    thesis_kind=ThesisKind.MOMENTUM,
                    style=ExitStyle.SWING,
                    runner_fraction=0.3,
                ),
            ),
        ),
    )


def test_the_pyramid_frame_latch_still_issues_one_permission_per_frame(tmp_path) -> None:
    """Byte-invariant: the pyramid keeps its "one permission per (position, frame)" behaviour."""
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    stored = _permission_only_pyramid_scenario()

    first = pipeline._planned_add_leg(stored, position, "frame-A")
    assert first is not None and first.band is None  # a permission-only pyramid plan
    assert pipeline._planned_add_leg(stored, position, "frame-A") is None  # latched
    # A NEW observation window re-opens it (that is the whole point: the reads can have changed).
    assert pipeline._planned_add_leg(stored, position, "frame-B") is not None


def test_the_latch_is_per_family_so_the_two_add_lanes_cannot_latch_each_other(tmp_path) -> None:
    """The generalization's load-bearing property: family-keyed, not position-keyed.

    A pyramid permission issued on this frame must NOT consume the secondary lane's window (they
    consume different rungs and are justified by different reads), and vice versa.
    """
    from auto_trade.position.adds import PYRAMID_LEG_PREFIX
    from auto_trade.position.secondary import SECONDARY_LEG_PREFIX

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    position_id = pipeline._position_id(position)

    assert pipeline._planned_add_leg(_permission_only_pyramid_scenario(), position, "frame-A")
    assert pipeline._add_frame_latched(position_id, PYRAMID_LEG_PREFIX, "frame-A") is True
    assert pipeline._add_frame_latched(position_id, SECONDARY_LEG_PREFIX, "frame-A") is False

    pipeline._latch_add_frame(position_id, SECONDARY_LEG_PREFIX, "frame-A")
    assert pipeline._add_frame_latched(position_id, SECONDARY_LEG_PREFIX, "frame-A") is True
    # ... and neither latch leaks into the next window.
    assert pipeline._add_frame_latched(position_id, SECONDARY_LEG_PREFIX, "frame-B") is False
    assert pipeline._add_frame_latched(position_id, PYRAMID_LEG_PREFIX, "frame-B") is False


def test_the_secondary_frame_latch_bounds_the_chain_inside_one_window(tmp_path) -> None:
    """THE 15-ADD CHAIN, at the layer that owns the latch state.

    Live shape: the same frozen frame produced tick after tick, each electing a DIFFERENT fresh
    scenario id (the previous one now durably consumed), so nothing per-signal could stop it. Once the
    window is latched the tick passes ``secondary_add_latched=True`` into the pure service and no
    permission is issued at all, whatever new id arrives.
    """
    from auto_trade.position.secondary import SECONDARY_LEG_PREFIX

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    position_id = pipeline._position_id(position)

    assert pipeline._add_frame_latched(position_id, SECONDARY_LEG_PREFIX, "frame-frozen") is False
    pipeline._latch_add_frame(position_id, SECONDARY_LEG_PREFIX, "frame-frozen")
    # Every later tick on the SAME watermark is refused, regardless of how many fresh ids appear.
    for _ in range(5):
        assert pipeline._add_frame_latched(position_id, SECONDARY_LEG_PREFIX, "frame-frozen") is True
    # A genuinely new observation window is required for the next unit.
    assert pipeline._add_frame_latched(position_id, SECONDARY_LEG_PREFIX, "frame-next") is False


def test_a_frameless_caller_is_never_latched(tmp_path) -> None:
    # The latch is a per-OBSERVATION-WINDOW bound; with no frame identity there is nothing to compare,
    # so it must neither block nor record (the pre-latch callers stay byte-identical).
    from auto_trade.position.secondary import SECONDARY_LEG_PREFIX

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    position_id = pipeline._position_id(position)

    pipeline._latch_add_frame(position_id, SECONDARY_LEG_PREFIX, None)
    assert pipeline._add_frame_latch == {}
    assert pipeline._add_frame_latched(position_id, SECONDARY_LEG_PREFIX, None) is False


def test_the_production_tick_actually_passes_the_secondary_latch(tmp_path, monkeypatch) -> None:
    """WIRING (배선은 소비자까지가 완결): the pure gate is only real if the tick supplies it.

    ``run_manage_tick``'s ``secondary_add_latched`` defaults to False, so a producer-only latch would
    be a silent no-op — exactly the failure class that left the hazard sizing dial dead for weeks.
    This captures the kwargs the REAL tick is called with (the real function still runs), asserts the
    latch is threaded, and asserts it flips once the window is latched.
    """
    from auto_trade.position.secondary import SECONDARY_LEG_PREFIX
    import auto_trade.app.manage_execution as manage_execution_module

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)

    captured: list[dict] = []
    real_tick = manage_execution_module.run_manage_tick

    def _recording_tick(*args, **kwargs):
        captured.append(kwargs)
        return real_tick(*args, **kwargs)

    monkeypatch.setattr(manage_execution_module, "run_manage_tick", _recording_tick)

    assembled.snapshot_registry.publish(_benign_snapshot("BTCUSDT", _BENIGN_MARK))
    assert pipeline.run_once(_ADD_NOW + timedelta(seconds=1)).position_errors == ()
    assert captured, "the manage tick did not run"
    assert captured[-1]["secondary_add_latched"] is False  # an unlatched window
    assert pipeline._add_frame_latch == {}  # nothing latched it (no secondary add was assembled)

    # Latch the exact window this tick observed (the ManageFrame id the pipeline minted from the
    # snapshot), then re-run on the SAME frame: the tick must now be handed True.
    observed_frame_id = f"manage:add-benign:BTCUSDT:{pipeline._position_id(position)}"
    pipeline._latch_add_frame(
        pipeline._position_id(position), SECONDARY_LEG_PREFIX, observed_frame_id
    )
    captured.clear()
    assert pipeline.run_once(_ADD_NOW + timedelta(seconds=1)).position_errors == ()
    assert captured[-1]["secondary_add_latched"] is True


def test_the_latch_backstop_evicts_only_closed_positions(tmp_path) -> None:
    """FIX-A (codex S2): the memory backstop must not break the family isolation it guards.

    THE DEFECT: at the cap the latch used to ``clear()`` WHOLESALE, so secondary entries accumulating
    from closed-position turnover would evict a LIVE pyramid latch — re-opening its permission on the
    same frozen frame, which is the exact chain the latch exists to stop. Eviction is now selective:
    inactive first, live never (until the unreachable all-live branch).
    """
    from auto_trade.app.manage_execution import _NO_EFFECT_MEMO_CAP
    from auto_trade.position.adds import PYRAMID_LEG_PREFIX
    from auto_trade.position.secondary import SECONDARY_LEG_PREFIX

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    live_id = pipeline._position_id(position)

    # The live position holds a PYRAMID latch on the current frame.
    pipeline._prune_add_frame_latch(frozenset({live_id}))
    pipeline._latch_add_frame(live_id, PYRAMID_LEG_PREFIX, "frame-frozen")
    # ... and the process has since accumulated latches for long-closed positions up to the cap.
    for index in range(_NO_EFFECT_MEMO_CAP):
        pipeline._add_frame_latch[(f"closed-position-{index}", SECONDARY_LEG_PREFIX)] = "old-frame"
    assert len(pipeline._add_frame_latch) > _NO_EFFECT_MEMO_CAP

    # One more latch trips the backstop. Pre-FIX-A this cleared everything and the live pyramid
    # permission re-opened on "frame-frozen"; now only the closed-position entries go.
    pipeline._latch_add_frame(live_id, SECONDARY_LEG_PREFIX, "frame-frozen")

    assert pipeline._add_frame_latched(live_id, PYRAMID_LEG_PREFIX, "frame-frozen") is True
    assert pipeline._add_frame_latched(live_id, SECONDARY_LEG_PREFIX, "frame-frozen") is True
    assert not any(
        key[0].startswith("closed-position-") for key in pipeline._add_frame_latch
    )


def test_the_tick_prunes_latches_of_positions_that_closed(tmp_path) -> None:
    """Closed-position turnover is what makes the latch grow, so the tick retires exactly that.

    Also covers the empty-book path: a tick that finds NO open position still prunes (otherwise the
    latch would only ever be cleaned while positions exist — i.e. never at the moment its entries
    become stale).
    """
    from auto_trade.position.secondary import SECONDARY_LEG_PREFIX

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    live_id = pipeline._position_id(position)

    pipeline._latch_add_frame(live_id, SECONDARY_LEG_PREFIX, "frame-1")
    pipeline._latch_add_frame("gone-position", SECONDARY_LEG_PREFIX, "frame-1")

    assembled.snapshot_registry.publish(_benign_snapshot("BTCUSDT", _BENIGN_MARK))
    assert pipeline.run_once(_ADD_NOW + timedelta(seconds=1)).position_errors == ()

    assert (live_id, SECONDARY_LEG_PREFIX) in pipeline._add_frame_latch      # still open -> kept
    assert ("gone-position", SECONDARY_LEG_PREFIX) not in pipeline._add_frame_latch
    assert pipeline._latch_active_position_ids == frozenset({live_id})


def test_topology_matches_is_quantity_tolerant_but_id_exact() -> None:
    """topology 가드의 허용오차 계약 (2렌즈 REFUTE S2 봉합).

    id·구성 변화 = 진짜 "결정 후 topology 변경" 위험이라 정확 비교, 수량은
    PROTECTION_QUANTITY_TOLERANCE(1e-9) 안이면 동일 — 섀도우 체결 누적합의 1-ulp 잔차가
    캡된 partial 재시도의 재무장을 영구 fail-closed 시키지 않게 한다.
    """
    from auto_trade.app.manage_execution import _topology_matches
    from auto_trade.execution.protection import ProtectionExpectationV1

    base = (ProtectionExpectationV1("p1", "c1", 1.0),)
    within = (ProtectionExpectationV1("p1", "c1", 1.0 + 1e-12),)
    beyond = (ProtectionExpectationV1("p1", "c1", 1.0 + 2e-9),)
    other_parent = (ProtectionExpectationV1("p2", "c1", 1.0),)

    assert _topology_matches(base, within)
    assert not _topology_matches(base, beyond)
    assert not _topology_matches(base, other_parent)
    assert not _topology_matches(base, base + base)


# ── S03 검수 반영(항목 7, safety/quant REFUTE S2·S3-2): 목표 없는 ADD 도 재해석·기록 ────────
#
# 구 래퍼는 ``intent.target_near_edge is not None`` 일 때만 체결 시 경제 재해에 들어가서,
# 신호주도(targetless) rung 은 체결 시점 경제 검사가 **0** 이었다. 이제 좌표는 항상 다시 풀리고
# 실현 기하가 기록되며, **거부만** 보상 축이 정의될 때(목표가 있을 때)로 제한된다.


def test_a_targetless_add_fill_is_re_interpreted_and_recorded(tmp_path, caplog) -> None:
    import logging

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    before = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    intent = _add_intent(before)  # target_near_edge=None = 신호주도 rung
    assert intent.target_near_edge is None

    with caplog.at_level(logging.DEBUG, logger="auto_trade.app.manage_execution"):
        assert _run_add(assembled, pipeline, intent) is True

    # 1) 목표가 없다고 체결이 막히지 않는다(거부는 보상 축이 정의될 때만).
    after = assembled.effect_store.read_open_protective_positions()[0]
    assert after.open_quantity > before.open_quantity
    # 2) 그러나 실현 좌표는 **재해석되고 기록된다** — 구 래퍼에서는 이 줄 자체가 없었다.
    records = [
        record.getMessage()
        for record in caplog.records
        if "manage add realized geometry" in record.getMessage()
    ]
    assert records, "targetless add must still record its realized geometry"
    assert "net_reward=None" in records[-1]


# ── S03 교정 2차(항목 4): ADD 체결의 실현 자원 재검 ──────────────────────────────────────────


def test_an_add_that_breaks_the_blended_liquidation_buffer_is_abandoned(tmp_path) -> None:
    """Codex 예: 부모 1@100 · ADD 1@130 · 스톱 99 · 10 배.

    합산 명목 230 · 증거금 23 인데 스톱까지의 손실은 32 다 — 스톱에 닿기 전에 증거금이 먼저
    사라진다(솔버 허용 레버리지 6 배). 진입 레인에는 이 축이 있었고 ADD 레인에는 없었다.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    intent = _add_intent(position)
    parent = replace(
        position, open_quantity=1.0, average_entry_price=100.0, entry_leverage=10
    )

    unfit = pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=130.0,
        filled_quantity=1.0,
        current_stop=99.0,
        now=_ADD_NOW,
    )
    assert unfit == "add_fill_allocation_unfit"

    # 대조군: 같은 부모에 같은 가격으로 얇게 얹으면 블렌드가 스톱을 견딘다.
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=100.5,
        filled_quantity=0.01,
        current_stop=99.0,
        now=_ADD_NOW,
    ) is None


# ── S03 교정 3차(Codex R3 B): 되더하는 증거금은 **이 부모 포지션**만 ──────────────────────


class _FixedPortfolio:
    """한 스냅샷만 돌려주는 포트 — 형제 포지션을 실제 원장 없이 세울 수 있게 한다."""

    def __init__(self, snapshot) -> None:
        self._snapshot = snapshot

    def current(self, now):  # noqa: D401 - 포트 계약 그대로
        return self._snapshot


def test_a_sibling_positions_margin_is_not_available_to_this_add(tmp_path) -> None:
    """Codex 반례: 부모·형제 각 ``1@100·L10`` · 부모에 ADD ``2@100·L10`` · W30 · 가용 10.

    필요 증거금은 부모+ADD 블렌드 30 인데, 형제 포지션(같은 심볼·방향, **다른 정체**)의 증거금
    10 까지 가용에 되더하던 첫 판은 가용을 30 으로 만들어 통과시켰다. 정직한 판정은
    필요 30 + 형제 10 = 40 > 30 = 거부다.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    intent = _add_intent(position)
    parent = replace(
        position, open_quantity=1.0, average_entry_price=100.0, entry_leverage=10
    )
    live = assembled.portfolio_store.current(_ADD_NOW)
    parent_risk = PositionRisk(
        position_id=intent.position_id,
        symbol=intent.symbol,
        side=intent.side,
        quantity=1.0,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=99.0,
        leverage=10,
        correlation_cluster=live.correlation_clusters[intent.symbol],
    )
    sibling = replace(
        parent_risk, position_id=f"{intent.position_id}-sibling"
    )  # 같은 심볼·방향, 다른 시나리오/레그 = 다른 증거금 주머니

    pipeline._portfolio_port = _FixedPortfolio(
        replace(
            live,
            equity=30.0,
            available_balance=10.0,  # 30 − 부모 10 − 형제 10
            positions=(parent_risk, sibling),
            reservations=(),
        )
    )
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=100.0,
        filled_quantity=2.0,
        current_stop=99.0,
        now=_ADD_NOW,
    ) == "add_fill_allocation_unfit"

    # 대조군: 형제가 없으면 같은 자본으로 같은 ADD 가 통과한다 — 판정을 가른 것은 오직 형제의 돈이다.
    pipeline._portfolio_port = _FixedPortfolio(
        replace(
            live,
            equity=30.0,
            available_balance=20.0,  # 30 − 부모 10
            positions=(parent_risk,),
            reservations=(),
        )
    )
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=100.0,
        filled_quantity=2.0,
        current_stop=99.0,
        now=_ADD_NOW,
    ) is None


# ── S03 교정 4차(Codex R4 S1): ADD 레인의 bracket 상한도 **심볼 전체 노출** ──────────────────


class _CappedBracket:
    """실제 bracket 을 그대로 쓰되 명목 상한만 바꿔 끼운다(이 축만 시험한다)."""

    def __init__(self, source, max_notional: float) -> None:
        self._source = source
        self._max_notional = max_notional

    def current(self, symbol, now):
        return replace(self._source.current(symbol, now), max_notional=self._max_notional)


def test_the_add_bracket_ceiling_counts_the_whole_symbol_not_just_the_parent(
    tmp_path,
) -> None:
    """진입 레인과 같은 반례를 ADD 좌표로: 부모 ``5@100`` + 형제 ``5@100`` + ADD ``1@100``.

    실제 심볼 노출은 500 + 500 + 100 = 1100 > 상한 1000 인데, 부모 블렌드(600)만 보던 판정은
    통과시켰다. 06 의 ``venue_bracket`` 예산은 같은 심볼 전체 노출을 차감한다.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    intent = _add_intent(position)
    parent = replace(
        position, open_quantity=5.0, average_entry_price=100.0, entry_leverage=10
    )
    live = assembled.portfolio_store.current(_ADD_NOW)
    parent_risk = PositionRisk(
        position_id=intent.position_id,
        symbol=intent.symbol,
        side=intent.side,
        quantity=5.0,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=99.0,
        leverage=10,
        correlation_cluster=live.correlation_clusters[intent.symbol],
    )
    sibling = replace(parent_risk, position_id=f"{intent.position_id}-sibling")
    pipeline._portfolio_port = _FixedPortfolio(
        replace(
            live,
            equity=10_000.0,
            available_balance=9_900.0,  # 자본 축은 넉넉하다 — 이 판정은 상한 축이다
            positions=(parent_risk, sibling),
            reservations=(),
        )
    )

    pipeline._bracket_source = _CappedBracket(assembled.bracket_port, 1_000.0)
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=100.0,
        filled_quantity=1.0,
        current_stop=99.0,
        now=_ADD_NOW,
    ) == "add_fill_allocation_unfit"

    # 대조군: 같은 노출 1100 이 상한 아래면 통과한다(부모 블렌드 600 만 보던 판정은 상한 1000
    # 에서도 통과했다 — 판정을 가른 것은 형제의 노출이다).
    pipeline._bracket_source = _CappedBracket(assembled.bracket_port, 1_200.0)
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=100.0,
        filled_quantity=1.0,
        current_stop=99.0,
        now=_ADD_NOW,
    ) is None


# ── S03 교정 5차(Codex R5 S1 ×2): ADD 의 bracket 축도 06 의 집계와 **글자 그대로** 같다 ──────
#
# (1) 원가 바닥이 06 승인 수량을 거부했다(부모 원가 > mark). (2) 06 이 예산에서 빼는 타 활성
#     예약을 재검이 세지 않아 상한을 넘는 ADD 가 통과했다.


def _foreign_reservation(
    intent, cluster, *, portfolio_version: int, notional: float, initial_margin: float
):
    """같은 심볼의 **다른 intent** 활성 예약 — 06 의 venue_bracket 예산이 이미 빼는 항."""
    return RiskReservation(
        reservation_id="res-foreign",
        group_id="foreign-group",
        intent_id="foreign-intent",
        intent_payload_digest="d" * 64,
        portfolio_version=portfolio_version,
        version=1,
        symbol=intent.symbol,
        side=intent.side,
        correlation_cluster=cluster,
        risk_cash=5.0,
        notional=notional,
        initial_margin=initial_margin,
        state=ReservationState.RESERVED,
        created_at=_ADD_NOW - timedelta(seconds=5),
        expires_at=_ADD_NOW + timedelta(minutes=5),
        allocation_frac=1.0,
    )


def test_the_add_bracket_axis_uses_mark_exposure_not_the_cost_basis_floor(tmp_path) -> None:
    """Codex 반례 R5-1: 부모 ``5@102``(mark 100) + ADD ``5@100`` · 스톱 99 · 상한 1000.

    06 은 mark 노출(500 + 500 = 1000)로 예산을 짜 수량 5 를 승인한다. 원가 바닥
    ``max(blended_notional=1010, 1000)`` 을 두던 판정은 그 승인을 1010 > 1000 으로 거부했다 —
    원가 블렌드는 증거금·청산 축의 좌표이지 거래소 명목 상한의 좌표가 아니다.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    intent = _add_intent(position)
    parent = replace(
        position, open_quantity=5.0, average_entry_price=102.0, entry_leverage=10
    )
    live = assembled.portfolio_store.current(_ADD_NOW)
    parent_risk = PositionRisk(
        position_id=intent.position_id,
        symbol=intent.symbol,
        side=intent.side,
        quantity=5.0,
        entry_price=102.0,
        mark_price=100.0,  # 원가 > mark — 이 간극이 옛 바닥과 06 집계를 갈랐다
        stop_price=99.0,
        leverage=10,
        correlation_cluster=live.correlation_clusters[intent.symbol],
    )
    pipeline._portfolio_port = _FixedPortfolio(
        replace(
            live,
            equity=10_000.0,
            available_balance=9_900.0,  # 자본 축은 넉넉하다 — 이 판정은 상한 축이다
            positions=(parent_risk,),
            reservations=(),
        )
    )

    pipeline._bracket_source = _CappedBracket(assembled.bracket_port, 1_000.0)
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=100.0,
        filled_quantity=5.0,
        current_stop=99.0,
        now=_ADD_NOW,
    ) is None

    # 대조군: 같은 mark 노출 1000 이 상한 위로 올라가면 거부된다(판정선은 원가 1010 이 아니라
    # mark 1000 이다).
    pipeline._bracket_source = _CappedBracket(assembled.bracket_port, 999.0)
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=100.0,
        filled_quantity=5.0,
        current_stop=99.0,
        now=_ADD_NOW,
    ) == "add_fill_allocation_unfit"


def test_other_active_reservations_are_counted_in_the_add_bracket_exposure(
    tmp_path,
) -> None:
    """Codex 반례 R5-2 의 ADD 좌표: 부모 ``1@100`` + 타 활성 예약 500 + ADD ``4.95@102``.

    실제 심볼 노출은 100 + 500 + 504.9 = 1104.9 > 상한 1100 인데, 예약 항을 빼먹은 재검은
    604.9 만 보고 통과시켰다 — 06 의 ``venue_bracket`` 예산은 그 예약을 이미 뺀다.
    """
    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    intent = _add_intent(position)
    parent = replace(
        position, open_quantity=1.0, average_entry_price=100.0, entry_leverage=10
    )
    live = assembled.portfolio_store.current(_ADD_NOW)
    cluster = live.correlation_clusters[intent.symbol]
    parent_risk = PositionRisk(
        position_id=intent.position_id,
        symbol=intent.symbol,
        side=intent.side,
        quantity=1.0,
        entry_price=100.0,
        mark_price=100.0,
        stop_price=99.0,
        leverage=10,
        correlation_cluster=cluster,
    )
    base = replace(
        live,
        equity=10_000.0,
        available_balance=9_900.0,
        positions=(parent_risk,),
        reservations=(
            _foreign_reservation(
                intent,
                cluster,
                portfolio_version=live.version,
                notional=500.0,
                initial_margin=50.0,
            ),
        ),
    )
    pipeline._portfolio_port = _FixedPortfolio(base)

    pipeline._bracket_source = _CappedBracket(assembled.bracket_port, 1_100.0)
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=102.0,
        filled_quantity=4.95,
        current_stop=99.0,
        now=_ADD_NOW,
    ) == "add_fill_allocation_unfit"

    # 대조군 ①: 같은 노출 1104.9 가 상한 아래면 통과한다.
    pipeline._bracket_source = _CappedBracket(assembled.bracket_port, 1_110.0)
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=102.0,
        filled_quantity=4.95,
        current_stop=99.0,
        now=_ADD_NOW,
    ) is None

    # 대조군 ②: 타 예약이 없으면 같은 ADD 가 같은 상한에서 통과한다 — 판정을 가른 것은 그 예약이다.
    pipeline._bracket_source = _CappedBracket(assembled.bracket_port, 1_100.0)
    pipeline._portfolio_port = _FixedPortfolio(replace(base, reservations=()))
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=102.0,
        filled_quantity=4.95,
        current_stop=99.0,
        now=_ADD_NOW,
    ) is None

    # 대조군 ③: **자기 예약**(manage_intent_id)은 이 체결로 종결되므로 세지 않는다.
    own = replace(
        _foreign_reservation(
            intent,
            cluster,
            portfolio_version=live.version,
            notional=500.0,
            initial_margin=50.0,
        ),
        reservation_id="res-own",
        intent_id=intent.manage_intent_id,
    )
    pipeline._portfolio_port = _FixedPortfolio(replace(base, reservations=(own,)))
    assert pipeline._add_allocation_reason(
        intent,
        parent,
        fill_price=102.0,
        filled_quantity=4.95,
        current_stop=99.0,
        now=_ADD_NOW,
    ) is None


def test_an_add_with_unreadable_allocation_inputs_is_abandoned(tmp_path) -> None:
    """판독 실패는 통과가 아니라 포기다 — 진입 레인과 같은 규약."""

    class _Exploding:
        def current(self, *args, **kwargs):
            raise RuntimeError("venue bracket read failed")

    assembled, _intent0, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    pipeline._bracket_source = _Exploding()
    assert pipeline._add_allocation_reason(
        _add_intent(position),
        replace(position, open_quantity=1.0, average_entry_price=100.0, entry_leverage=10),
        fill_price=100.5,
        filled_quantity=0.01,
        current_stop=99.0,
        now=_ADD_NOW,
    ) == "add_fill_allocation_unreadable"
