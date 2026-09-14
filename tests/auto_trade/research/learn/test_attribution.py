"""M9-c attribution/replay core tests: net-R parity, markout lookahead, regret, replay, join."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

import auto_trade.research.learn.calibration as calibration
from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.research.learn.attribution import (
    DEFAULT_REGRET_THRESHOLD_R,
    ExitChannel,
    RegretKind,
    aggregate_realized_economics,
    attribute_position,
    classify_exit_regret,
    compute_markout,
    paper_tiger_disqualifier_labels,
    replay_decision_journal,
)
from auto_trade.position.disqualifiers import unevaluable_disqualifier_labels
from auto_trade.position.journal import ManageDecisionRecord
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 20, 10, tzinfo=timezone.utc)
POSITION_ID = "scenario-1:leg1:BTCUSDT:LONG"


# --------------------------------------------------------------------------- fixtures


def _fill(
    event_id: str,
    action: OrderAction,
    quantity: float,
    observed_at: datetime,
    *,
    price: float = 100.0,
    realized_pnl: float = 0.0,
    net_pnl: float | None = None,
    net_r: float | None = None,
    initial_risk_cash: float = 100.0,
    fee_quote: float = 0.0,
    allocated_entry_fee_quote: float = 0.0,
    position_id: str = POSITION_ID,
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=position_id,
        action=action,
        side=Side.LONG if action in (OrderAction.ENTRY, OrderAction.ADD) else Side.SHORT,
        strategy_id="A_pullback_swing",
        regime="trend",
        position_side=Side.LONG,
        style="swing",
        correlation_cluster="btc-beta",
        quantity=quantity,
        price=price,
        realized_pnl=realized_pnl,
        fee_quote=fee_quote,
        initial_risk_cash=initial_risk_cash,
        allocated_entry_fee_quote=allocated_entry_fee_quote,
        net_pnl=net_pnl,
        net_r=net_r,
        observed_at=observed_at,
        available_at=observed_at,
        funding_complete=True,
    )


def _closed_position_fills() -> tuple[ShadowFillRecord, ...]:
    """One LONG opened qty=1 @100 (risk 100), closed in TWO half exits (the double-count trap).

    exit1: +40 net_pnl over its 50 risk slice -> net_r 0.8; exit2: +60 over 50 -> net_r 1.2.
    Position net-R must be (40+60)/100 = 1.0, NOT the naive 0.8+1.2 = 2.0.
    """
    return (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0, initial_risk_cash=100.0,
              fee_quote=0.5),
        _fill("x1", OrderAction.REDUCE, 0.5, NOW + timedelta(minutes=30), price=140.0,
              realized_pnl=20.0, net_pnl=40.0, net_r=0.8, initial_risk_cash=50.0,
              fee_quote=1.0, allocated_entry_fee_quote=0.25),
        _fill("x2", OrderAction.REDUCE, 0.5, NOW + timedelta(minutes=60), price=160.0,
              realized_pnl=30.0, net_pnl=60.0, net_r=1.2, initial_risk_cash=50.0,
              fee_quote=1.0, allocated_entry_fee_quote=0.25),
    )


def _record(
    decision_id: str,
    observed_at: datetime,
    *,
    situation: str,
    action: str = "hold",
    route: str = "none",
    reason: str = "accepted",
    suppressed: tuple[str, ...] = (),
    position_id: str = POSITION_ID,
    available_at: datetime | None = None,
) -> ManageDecisionRecord:
    return ManageDecisionRecord(
        decision_id=decision_id,
        position_id=position_id,
        frame_id=f"manage:{decision_id}:{position_id}",
        observed_at=observed_at,
        available_at=observed_at if available_at is None else available_at,
        position_version=1,
        situation=situation,
        action=action,
        route=route,
        reason=reason,
        suppressed_situations=suppressed,
        favorable_r=0.5,
        max_favorable_r=1.0,
    )


def _candle(minutes_after_now: int, close: float) -> CandleBar:
    open_time = NOW + timedelta(minutes=minutes_after_now)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=1),
        open=close,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=10.0,
    )


# --------------------------------------------------------------------------- realized economics


def test_realized_net_r_aggregates_pnl_over_summed_risk_not_summed_per_fill_net_r():
    econ = aggregate_realized_economics(_closed_position_fills())
    assert econ.is_closed is True
    # The critical parity/anti-double-count property: 1.0, not 2.0.
    assert econ.realized_net_r == pytest.approx(1.0)
    assert econ.total_initial_risk_cash == pytest.approx(100.0)
    assert econ.realized_net_pnl == pytest.approx(50.0)  # 20 + 30 realized_pnl over exits
    # cost_r = (fee + allocated_entry_fee) over exits / total risk = (1+0.25 + 1+0.25)/100.
    assert econ.cost_r == pytest.approx(2.5 / 100.0)
    # total_fees = actual cash fees (entry 0.5 + exit 1.0 + exit 1.0) = 2.5 — NOT 3.0. The exits'
    # allocated_entry_fee (0.25+0.25=0.5) is the entry fee re-attributed, not new money; adding it
    # to the entry fill's own 0.5 would double-count. cost_r * total_risk must equal total_fees.
    assert econ.total_fees == pytest.approx(2.5)
    assert econ.cost_r * econ.total_initial_risk_cash == pytest.approx(econ.total_fees)
    # One R in price = 100 risk / 1.0 qty.
    assert econ.per_unit_risk_price == pytest.approx(100.0)


def test_open_position_has_no_realized_net_r():
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, initial_risk_cash=100.0),
        _fill("x1", OrderAction.REDUCE, 0.4, NOW + timedelta(minutes=30), price=120.0,
              net_pnl=20.0, net_r=0.5, initial_risk_cash=40.0),
    )
    econ = aggregate_realized_economics(fills)
    assert econ.is_closed is False
    assert econ.realized_net_r is None
    assert econ.per_unit_risk_price is None


def test_missing_per_fill_net_r_yields_none_not_zero():
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, initial_risk_cash=100.0),
        _fill("x1", OrderAction.REDUCE, 1.0, NOW + timedelta(minutes=30), price=120.0,
              realized_pnl=20.0, net_pnl=None, net_r=None, initial_risk_cash=100.0),
    )
    econ = aggregate_realized_economics(fills)
    assert econ.is_closed is True
    assert econ.realized_net_r is None  # honest missing, never 0.0
    assert econ.cost_r is None


# --------------------------------------------------------------------------- calibration parity


@dataclass
class _StaticReader:
    fills: tuple[ShadowFillRecord, ...]

    def read_shadow_fills(self, *, as_of: datetime):
        return self.fills


def test_net_r_and_cost_r_byte_parity_with_calibration_store(tmp_path):
    """The SSOT drift-lock: feed identical fills to the calibration store and to attribution;
    the persisted net_r/cost_r must equal attribution's realized_net_r/cost_r (§3-J latent coupling).
    """
    fills = _closed_position_fills()
    store = calibration.SqliteCalibrationStore(
        tmp_path / "calibration.sqlite3",
        config=calibration.CalibrationConfig(model_version="parity-v1"),
    )
    inserted = store.refresh_from_shadow_fills(
        _StaticReader(fills), as_of=NOW + timedelta(hours=2)
    )
    assert inserted == 1

    import sqlite3

    connection = sqlite3.connect(tmp_path / "calibration.sqlite3")
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT net_r, cost_r FROM calibration_observations WHERE position_id = ?",
        (POSITION_ID,),
    ).fetchone()
    connection.close()

    econ = aggregate_realized_economics(fills)
    assert econ.realized_net_r == pytest.approx(float(row["net_r"]), rel=1e-12, abs=1e-12)
    assert econ.cost_r == pytest.approx(float(row["cost_r"]), rel=1e-12, abs=1e-12)


# --------------------------------------------------------------------------- markout (lookahead)


def test_markout_uses_only_post_exit_candles_and_measures_favorable_direction():
    econ = aggregate_realized_economics(_closed_position_fills())
    closed_at = NOW + timedelta(minutes=60)
    exit_price = 160.0
    # A STRADDLE bar: opened BEFORE the exit, closed AFTER. The open_time filter (S2-a) excludes it,
    # so every measured bar is a fully post-exit confirmed candle (matches "exit bar strict exclude").
    straddle = CandleBar(
        open_time=NOW + timedelta(minutes=59, seconds=30),
        close_time=NOW + timedelta(minutes=60, seconds=30),
        open=170.0, high=171.0, low=169.0, close=170.0, volume=5.0,
    )
    candles = (
        _candle(30, 150.0),  # fully BEFORE close -> ignored
        straddle,            # straddle -> excluded by the open_time filter (S2-a)
        _candle(70, 180.0),  # fully after: +20 price -> +0.2 R
        _candle(80, 200.0),  # fully after: +40 price -> +0.4 R
    )
    markout = compute_markout(
        exit_price=exit_price,
        position_side=Side.LONG,
        per_unit_risk_price=econ.per_unit_risk_price,
        closed_at=closed_at,
        post_exit_candles=candles,
        horizon_bars=6,
    )
    assert markout.evaluable is True
    assert markout.horizon_bars == 2  # straddle + pre-exit both excluded
    assert markout.series == pytest.approx((0.2, 0.4))
    assert markout.final_r == pytest.approx(0.4)


def test_markout_short_direction_and_honest_absence():
    # SHORT: price FALLING after exit is favorable (positive markout).
    markout = compute_markout(
        exit_price=100.0,
        position_side=Side.SHORT,
        per_unit_risk_price=50.0,
        closed_at=NOW,
        post_exit_candles=(_candle(10, 75.0),),  # -25 price / 50 risk -> +0.5 R favorable for short
        horizon_bars=6,
    )
    assert markout.final_r == pytest.approx(0.5)

    absent = compute_markout(
        exit_price=100.0,
        position_side=Side.LONG,
        per_unit_risk_price=50.0,
        closed_at=NOW,
        post_exit_candles=(),
        horizon_bars=6,
    )
    assert absent.evaluable is False
    assert absent.final_r is None


# --------------------------------------------------------------------------- exit-regret buckets


def _markout_with(final_r: float):
    return compute_markout(
        exit_price=100.0,
        position_side=Side.LONG,
        per_unit_risk_price=1.0,
        closed_at=NOW,
        post_exit_candles=(_candle(10, 100.0 + final_r),),
        horizon_bars=1,
    )


def _markout_path(r_values):
    """청산 후 R 경로 하나를 markout 으로 — 끝점이 아니라 **경로**를 검사하기 위한 헬퍼."""
    return compute_markout(
        exit_price=100.0,
        position_side=Side.LONG,
        per_unit_risk_price=1.0,
        closed_at=NOW,
        post_exit_candles=tuple(
            _candle(10 * (index + 1), 100.0 + value) for index, value in enumerate(r_values)
        ),
        horizon_bars=len(r_values),
    )


def test_exit_regret_four_bucket_arithmetic():
    tau = DEFAULT_REGRET_THRESHOLD_R
    # winner + large favorable continuation -> missed runner
    assert classify_exit_regret(
        realized_net_r=1.0, markout=_markout_with(tau + 0.5)
    ).kind is RegretKind.MISSED_RUNNER
    # winner + little continuation -> captured
    assert classify_exit_regret(
        realized_net_r=1.0, markout=_markout_with(tau - 0.1)
    ).kind is RegretKind.CAPTURED
    # loser + favorable recovery after cut -> premature stop
    assert classify_exit_regret(
        realized_net_r=-0.5, markout=_markout_with(tau + 0.5)
    ).kind is RegretKind.PREMATURE_STOP
    # loser + kept going against -> correct invalidation
    assert classify_exit_regret(
        realized_net_r=-0.5, markout=_markout_with(-1.0)
    ).kind is RegretKind.CORRECT_INVALIDATION


def test_a_noise_sized_post_exit_drift_is_not_a_good_exit():
    """실사고 잠금 (2026-07-22) — 청산 후 −0.03R 움직인 손실 청산이 "잘한 매매"로 나갔다.

    대표님: "손절후 0.03R 이동했다고 잘한매매? 뭔 개병신같은 매매복기냐."
    CORRECT_INVALIDATION 이 **else 분기**였던 탓에, 청산 후 반등이 tau 만 못 넘으면 무엇이든
    "옳은 손절"이 됐다 — 노이즈 크기 관측으로 "손절이 나를 구했다"는 인과를 단정한 것.
    이제 손절 정당성은 **양의 증거**(tau 만큼의 실제 추가 손실)를 요구한다.
    """
    tau = DEFAULT_REGRET_THRESHOLD_R
    incident = classify_exit_regret(realized_net_r=-0.05, markout=_markout_path([-0.03]))
    assert incident.kind is RegretKind.INDECISIVE
    assert incident.kind is not RegretKind.CORRECT_INVALIDATION

    assert classify_exit_regret(
        realized_net_r=-0.05, markout=_markout_path([-(tau + 0.01)])
    ).kind is RegretKind.CORRECT_INVALIDATION
    for drift in (-tau, -0.001, 0.0, 0.1, tau):
        assert classify_exit_regret(
            realized_net_r=-0.05, markout=_markout_path([drift])
        ).kind is RegretKind.INDECISIVE


def test_a_round_trip_after_the_exit_is_not_a_good_cut():
    """THE PATH LOCK — 대표님: "팔고나서 몇분 찔금 관찰하고 복기하는게 매매 복기냐 ...
    몇분 더 들고있었을때 최대수익 왜 너무 일찍 팔았는지 그게 매매복기지."

    청산 후 크게 갔다가 되돌아오면 끝점(final_r)만 보고 "안 튀었네 → 옳은 손절"이 됐다.
    실제로는 그만큼 벌 수 있었던 것을 일찍 판 것이다. 이제 **경로의 peak** 로 판정한다.
    """
    round_trip = _markout_path([0.4, 1.5, 0.8, -0.02])
    assert round_trip.final_r == pytest.approx(-0.02)
    assert round_trip.peak_r == pytest.approx(1.5)

    verdict = classify_exit_regret(realized_net_r=-0.5, markout=round_trip)
    assert verdict.kind is RegretKind.PREMATURE_STOP  # 너무 일찍 팔았다
    assert verdict.kind is not RegretKind.CORRECT_INVALIDATION


def test_a_winner_that_spiked_then_retraced_is_still_a_missed_runner():
    """이익 청산도 같은 논리 — 스파이크 후 되돌림이면 러너를 놓친 것이지 잘 잡은 게 아니다."""
    assert classify_exit_regret(
        realized_net_r=1.0, markout=_markout_path([0.1, 2.0, 0.05])
    ).kind is RegretKind.MISSED_RUNNER


def test_the_cut_is_validated_only_by_a_real_further_drop():
    """손절 정당성은 trough(실제로 더 빠진 양)로만 인정된다."""
    assert classify_exit_regret(
        realized_net_r=-0.5, markout=_markout_path([-0.3, -0.9, -1.4])
    ).kind is RegretKind.CORRECT_INVALIDATION
    assert classify_exit_regret(
        realized_net_r=-0.5, markout=_markout_path([-0.02, 0.01, -0.03])
    ).kind is RegretKind.INDECISIVE


def test_a_booked_winner_needs_no_post_exit_proof():
    """비대칭은 의도 — 실현 이익은 사후 가격흐름의 증명이 필요 없다(이미 벌었다).

    손실만 "잘랐더니 더 빠졌다"는 증거를 요구한다. 따라서 CAPTURED 는 else 분기로 남는다.
    """
    tau = DEFAULT_REGRET_THRESHOLD_R
    for drift in (-1.0, -0.03, 0.0, tau):
        assert classify_exit_regret(
            realized_net_r=1.0, markout=_markout_path([drift])
        ).kind is RegretKind.CAPTURED


def test_markout_records_when_the_peak_happened_and_how_long_it_watched():
    """복기 카드가 "몇 분 뒤 최대 얼마"를 말하려면 시각과 관측 구간이 있어야 한다."""
    path = _markout_path([0.2, 1.1, 0.4])
    assert path.peak_r == pytest.approx(1.1)
    assert path.trough_r == pytest.approx(0.2)
    assert path.peak_offset_seconds is not None and path.peak_offset_seconds > 0
    assert path.span_seconds is not None and path.span_seconds > 0
    # peak 는 마지막 관측보다 앞에서 찍혔다 — "몇 분 뒤"가 실제로 구분된다.
    assert path.peak_offset_seconds < path.span_seconds


def test_exit_regret_unevaluable_when_net_r_or_markout_absent():
    assert classify_exit_regret(
        realized_net_r=None, markout=_markout_with(1.0)
    ).kind is RegretKind.UNEVALUABLE
    absent = compute_markout(
        exit_price=100.0, position_side=Side.LONG, per_unit_risk_price=1.0,
        closed_at=NOW, post_exit_candles=(), horizon_bars=1,
    )
    assert classify_exit_regret(
        realized_net_r=1.0, markout=absent
    ).kind is RegretKind.UNEVALUABLE


def test_negative_regret_threshold_rejected():
    with pytest.raises(ValueError):
        classify_exit_regret(realized_net_r=1.0, markout=_markout_with(1.0),
                             regret_threshold_r=-0.1)


# --------------------------------------------------------------------------- position attribution


def test_attribute_position_joins_decisions_fills_and_suppressed_distribution():
    records = (
        _record("d1", NOW, situation="no_material_change", suppressed=("tp1_reached",)),
        _record("d2", NOW + timedelta(minutes=30), situation="tp1_reached",
                action="reduce_position", route="risk_reduce",
                suppressed=("breakeven_earned", "tp1_reached")),
        _record("d3", NOW + timedelta(minutes=60), situation="structural_invalidation",
                action="full_exit", route="risk_reduce", reason="accepted",
                suppressed=("tp1_reached",)),
    )
    attribution = attribute_position(
        position_id=POSITION_ID,
        records=records,
        fills=_closed_position_fills(),
        post_exit_candles=(_candle(70, 180.0),),
        horizon_bars=6,
    )
    assert attribution.economics.realized_net_r == pytest.approx(1.0)
    assert attribution.decision_count == 3
    assert attribution.opened_at == NOW
    assert attribution.closed_at == NOW + timedelta(minutes=60)
    assert attribution.holding_seconds == pytest.approx(3600.0)
    # terminal (nearest close) decision is the exit attribution.
    assert attribution.terminal_situation == "structural_invalidation"
    assert attribution.terminal_action == "full_exit"
    # physical exit channel: the last exit fill here is a REDUCE.
    assert attribution.exit_channel is ExitChannel.MANAGE_REDUCE
    # suppressed consumption is aggregated across every tick (tp1_reached pressed down 3x).
    assert attribution.suppressed_consumption["tp1_reached"] == 3
    assert attribution.suppressed_consumption["breakeven_earned"] == 1
    # dwell-invariant DISTINCT set alongside the raw dwell-weighted counts (S2-e).
    assert set(attribution.suppressed_unique) == {"tp1_reached", "breakeven_earned"}
    assert attribution.elected_situation_counts["structural_invalidation"] == 1
    # exit price is the quantity-weighted VWAP of the exits (140@0.5, 160@0.5) = 150 (S2-b).
    assert attribution.markout.final_r == pytest.approx(0.3)  # (180-150)/100


def test_attribute_position_protective_leg_exit_channel():
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, initial_risk_cash=100.0),
        _fill("x1", OrderAction.PROTECT, 1.0, NOW + timedelta(minutes=20), price=90.0,
              realized_pnl=-10.0, net_pnl=-10.0, net_r=-0.1, initial_risk_cash=100.0),
    )
    records = (_record("d1", NOW, situation="no_material_change"),)
    attribution = attribute_position(
        position_id=POSITION_ID, records=records, fills=fills
    )
    assert attribution.exit_channel is ExitChannel.PROTECTIVE_LEG
    assert attribution.economics.realized_net_r == pytest.approx(-0.1)


def test_multi_fill_exit_reference_price_is_quantity_weighted_vwap():
    # A staged close (0.25 @ 120, 0.75 @ 160) exits at VWAP = (120*0.25 + 160*0.75)/1.0 = 150, NOT
    # the last fill's 160 (S2-b). markout at +30 above VWAP = +0.3 R (per_unit_risk 100).
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0, initial_risk_cash=100.0),
        _fill("x1", OrderAction.REDUCE, 0.25, NOW + timedelta(minutes=20), price=120.0,
              realized_pnl=5.0, net_pnl=10.0, net_r=0.4, initial_risk_cash=25.0),
        _fill("x2", OrderAction.REDUCE, 0.75, NOW + timedelta(minutes=40), price=160.0,
              realized_pnl=45.0, net_pnl=90.0, net_r=1.2, initial_risk_cash=75.0),
    )
    attribution = attribute_position(
        position_id=POSITION_ID,
        records=(_record("d1", NOW, situation="hold"),),
        fills=fills,
        post_exit_candles=(_candle(50, 180.0),),  # +30 above the 150 VWAP
        horizon_bars=6,
    )
    assert attribution.markout.final_r == pytest.approx(0.3)


def test_attribute_position_rejects_foreign_position_rows():
    with pytest.raises(ValueError):
        attribute_position(
            position_id=POSITION_ID,
            records=(_record("d1", NOW, situation="hold", position_id="OTHER:leg:X:LONG"),),
            fills=(),
        )


# --------------------------------------------------------------------------- deterministic replay


def test_replay_is_deterministic_and_verifies_integrity():
    records = (
        _record("d1", NOW, situation="hold"),
        _record("d2", NOW + timedelta(minutes=15), situation="tp1_reached"),
    )
    first = replay_decision_journal(records)
    second = replay_decision_journal(records)
    assert first.is_consistent is True
    assert first.divergences == ()
    # Determinism: identical digests on a re-run.
    assert first.digests == second.digests
    assert len(first.digests) == 2


def test_replay_detects_conflicting_digest_for_same_decision_id():
    base = _record("dup", NOW, situation="hold")
    conflicting = _record("dup", NOW, situation="tp1_reached")  # same id, different payload
    result = replay_decision_journal((base, conflicting))
    assert result.is_consistent is False
    assert any("conflicting digest" in message for message in result.divergences)


# --------------------------------------------------------------------------- paper-tiger visibility


def test_paper_tiger_labels_reexport_the_unevaluable_registry():
    labels = paper_tiger_disqualifier_labels()
    assert labels == unevaluable_disqualifier_labels()
    assert labels  # non-empty in this build
    # Each entry carries an honest deferral reason string.
    assert all(isinstance(reason, str) and reason for reason in labels.values())


def test_boundary_quantity_residual_agrees_across_attribution_and_calibration(tmp_path):
    # F10: attribution and the calibration store must decide a position's exits reconcile to its
    # entries on the SAME closure tolerance. At a boundary residual of 5e-10 the old additive ±1e-12
    # made calibration SKIP the cohort while attribution (1e-9 isclose) treated it as closed — a
    # silent divergence. Both now share ``quantity_reconciles`` (rel/abs 1e-9).
    residual = 5e-10
    fills = (
        _fill("e1", OrderAction.ENTRY, 1.0, NOW, price=100.0, initial_risk_cash=100.0,
              fee_quote=0.5),
        _fill("x1", OrderAction.REDUCE, 0.5, NOW + timedelta(minutes=30), price=140.0,
              realized_pnl=20.0, net_pnl=40.0, net_r=0.8, initial_risk_cash=50.0,
              fee_quote=1.0, allocated_entry_fee_quote=0.25),
        _fill("x2", OrderAction.REDUCE, 0.5 - residual, NOW + timedelta(minutes=60), price=160.0,
              realized_pnl=30.0, net_pnl=60.0, net_r=1.2, initial_risk_cash=50.0,
              fee_quote=1.0, allocated_entry_fee_quote=0.25),
    )
    # attribution treats the position as closed at this residual.
    assert aggregate_realized_economics(fills).is_closed is True
    # calibration accepts the SAME cohort (previously skipped by the tighter additive tolerance).
    store = calibration.SqliteCalibrationStore(
        tmp_path / "calibration.sqlite3",
        config=calibration.CalibrationConfig(model_version="f10-v1"),
    )
    inserted = store.refresh_from_shadow_fills(
        _StaticReader(fills), as_of=NOW + timedelta(hours=2)
    )
    assert inserted == 1


def test_replay_does_not_flag_a_legacy_record_as_a_round_trip_mismatch():
    # Slice-11 regression: ``available_at_verified`` is provenance ABOUT the payload and is not
    # serialized, so if it participated in equality every pre-Slice-10 record would fail the replay's
    # deserialize(serialize(record)) == record check and report a phantom divergence for the whole
    # journal. It is declared compare=False precisely so replay stays honest.
    import json

    from auto_trade.position.journal import (
        deserialize_decision_record,
        serialize_decision_record,
    )

    payload = json.loads(serialize_decision_record(_record("d1", NOW, situation="hold")))
    payload.pop("available_at")  # a pre-Slice-10 row never had it
    legacy = deserialize_decision_record(json.dumps(payload))
    assert legacy.available_at_verified is False

    result = replay_decision_journal((legacy,))

    assert result.divergences == ()
    assert result.is_consistent is True
