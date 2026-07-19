"""OWNER_TRADING_LIFECYCLE Phase A~E 계약 검증 (2026-07-15).

A1 swing ELC 면제 · A2 소진 chase 차단 · B1 band 불변 · B2 WAIT/FORCE ·
C1 InvalidationSpec · D playbook 분기 · E attribution keys.
"""
from __future__ import annotations

import math

import pytest


# ── A1: style-aware EARLY_LOSS_CUT ─────────────────────────────────

def test_a1_swing_early_loss_cut_disabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_SWING_MIN_HOLD_MIN", raising=False)
    from trade.manage.early_loss_cut import should_early_loss_cut, min_hold_for_style

    assert min_hold_for_style("swing") is None
    # 10분·peak 0.05·손실 — scalp 이면 발동, swing 이면 안 함
    assert should_early_loss_cut(
        hold_minutes=10, peak_favorable_r=0.05, current_favorable_r=-0.3,
        tp1_hit=False, trade_style="swing",
    ) is False
    assert should_early_loss_cut(
        hold_minutes=10, peak_favorable_r=0.05, current_favorable_r=-0.3,
        tp1_hit=False, trade_style="scalp",
    ) is True


def test_a1_day_min_hold_60(monkeypatch):
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_EARLY_LOSS_CUT_DAY_MIN_HOLD_MIN", raising=False)
    from trade.manage.early_loss_cut import should_early_loss_cut, min_hold_for_style

    assert min_hold_for_style("day") == 60
    assert should_early_loss_cut(
        hold_minutes=10, peak_favorable_r=0.05, current_favorable_r=-0.3,
        tp1_hit=False, trade_style="day",
    ) is False
    assert should_early_loss_cut(
        hold_minutes=60, peak_favorable_r=0.05, current_favorable_r=-0.3,
        tp1_hit=False, trade_style="day",
    ) is True


# ── A2: exhaustion chase gate ─────────────────────────────────────

class _TP:
    def __init__(self, *, is_exhaustion=True, direction="up", phase="distribution", phase_bias=0.6):
        self.is_exhaustion = is_exhaustion
        self.direction = direction
        self.phase = phase
        self.phase_bias = phase_bias


def test_a2_blocks_trend_chase_on_exhaustion():
    from trade.strategy.scenario.exhaustion_gate import should_block_exhaustion_chase

    blocked, reason = should_block_exhaustion_chase(
        side="long",
        trend_phase=_TP(direction="up"),
        observe_family="trend_continuation",
    )
    assert blocked is True
    assert "exhaustion_chase" in reason


def test_a2_allows_sweep_on_exhaustion():
    from trade.strategy.scenario.exhaustion_gate import should_block_exhaustion_chase

    blocked, reason = should_block_exhaustion_chase(
        side="long",
        trend_phase=_TP(direction="up"),
        observe_family="sweep",
    )
    assert blocked is False
    assert reason == ""


def test_a2_allows_counter_direction():
    from trade.strategy.scenario.exhaustion_gate import should_block_exhaustion_chase

    # 상승 소진 중 숏 = 반전 시도 → 허용
    blocked, _ = should_block_exhaustion_chase(
        side="short",
        trend_phase=_TP(direction="up", phase_bias=0.6),
        observe_family="impulse",
    )
    assert blocked is False


def test_a2_clean_breakout_not_exhausted():
    from trade.strategy.scenario.exhaustion_gate import should_block_exhaustion_chase

    blocked, _ = should_block_exhaustion_chase(
        side="long",
        trend_phase=_TP(is_exhaustion=False, phase="markup"),
        observe_family="level_retest",
    )
    assert blocked is False


# ── B1: EntryBand ─────────────────────────────────────────────────

def test_b1_band_invariant_long():
    from trade.strategy.scenario.entry_band import (
        bands_from_enters, band_invariant_ok, EntryBand,
    )

    b1, b2 = bands_from_enters(100.0, 98.0, 95.0, "long", atr=2.0)
    assert b1 is not None
    assert band_invariant_ok(b1, side="long", structural_sl=95.0)
    assert b2 is not None
    assert band_invariant_ok(b2, side="long", structural_sl=95.0)
    assert b1.best <= b1.worst


def test_b4_family_band_geometry_differs():
    """동일 mark/enter 에서 family 다르면 band 폭 다름."""
    from trade.strategy.scenario.entry_band import bands_from_enters

    bi, _ = bands_from_enters(
        100.0, None, 95.0, "long", atr=4.0, observe_family="impulse",
    )
    bs, _ = bands_from_enters(
        100.0, None, 95.0, "long", atr=4.0, observe_family="sweep",
    )
    assert bi is not None and bs is not None
    assert abs(bs.worst - bs.best) > abs(bi.worst - bi.best)


def test_b3_plan_rr_conservative_worse_than_mid():
    from trade.strategy.scenario.entry_band import (
        EntryBand, plan_rr_at_full_fill,
    )

    b1 = EntryBand(best=98.0, worst=100.0, weight=0.6)
    b2 = EntryBand(best=96.0, worst=98.0, weight=0.4)
    rr_w = plan_rr_at_full_fill(b1, b2, 94.0, 110.0, "long", conservative=True)
    rr_m = plan_rr_at_full_fill(b1, b2, 94.0, 110.0, "long", conservative=False)
    assert rr_w is not None and rr_m is not None
    # worst 평단이 더 불리 → RR 더 낮음
    assert rr_w <= rr_m


def test_b1_band_invariant_short():
    from trade.strategy.scenario.entry_band import bands_from_enters, band_invariant_ok

    b1, b2 = bands_from_enters(100.0, 102.0, 105.0, "short", atr=2.0)
    assert b1 is not None
    assert band_invariant_ok(b1, side="short", structural_sl=105.0)


# ── B2: WAIT_BETTER / FORCE_AT_EDGE ────────────────────────────────

def test_b2_force_at_edge_and_wait():
    from trade.strategy.scenario.entry_band import (
        EntryBand, classify_band_action, FORCE_AT_EDGE, WAIT_BETTER, IN_BAND,
        should_fire_leg1_in_band,
    )

    band = EntryBand(best=98.0, worst=100.0, weight=0.6)
    # 마지노선
    assert classify_band_action(100.0, band, side="long") == FORCE_AT_EDGE
    assert should_fire_leg1_in_band(100.0, band, side="long", enter1_fallback=99.0) is True
    # 좋은 자리(best 쪽)
    act = classify_band_action(98.2, band, side="long")
    assert act in (IN_BAND, WAIT_BETTER)
    # 구간 밖 위
    from trade.strategy.scenario.entry_band import OUT_OF_BAND
    assert classify_band_action(101.5, band, side="long") == OUT_OF_BAND


# ── C1: InvalidationSpec ──────────────────────────────────────────

def test_c1_invalidation_spec_realizes_sl():
    from trade.strategy.scenario.invalidation import (
        build_invalidation_spec, price_invalidated, KIND_STRUCTURAL_SWING,
    )

    spec = build_invalidation_spec(
        side="long", structural_sl=95.0, kind=KIND_STRUCTURAL_SWING,
        strategy_id="S_test",
    )
    assert spec is not None
    assert spec.price_stop == 95.0
    assert price_invalidated(side="long", mark=94.0, price_stop=95.0) is True
    assert price_invalidated(side="long", mark=96.0, price_stop=95.0) is False


# ── D: manage playbook ────────────────────────────────────────────

def test_d_playbook_invalidation_exit():
    from trade.manage.manage_playbook import ManageContext, decide_on_level_touch, FULL_EXIT

    ctx = ManageContext(
        symbol="BTCUSDT", side="long", entry=100.0, qty=1.0,
        live_sl=95.0, live_tp=110.0, hold_min=30, trade_style="swing",
        mark=94.5, atr=1.0, plan_invalidation=95.0, trend_strength=0.5,
    )
    d = decide_on_level_touch(ctx)
    assert d.action == FULL_EXIT


def test_d_playbook_pyramid_arm():
    from trade.manage.manage_playbook import (
        ManageContext, LevelTouch, decide_on_level_touch, ADD_PYRAMID,
    )

    ctx = ManageContext(
        symbol="BTCUSDT", side="long", entry=100.0, qty=1.0,
        live_sl=95.0, live_tp=110.0, hold_min=60, trade_style="day",
        mark=105.0, atr=1.0, favorable_r=1.2, trend_strength=0.7,
        is_exhaustion=False,
        nearest_above=[LevelTouch(price=107.0, kind="resistance", side_of_book="above", distance_atr=2.0)],
    )
    d = decide_on_level_touch(ctx)
    assert d.action == ADD_PYRAMID
    assert d.meta.get("require_risk_gate") is True


def test_d_swing_holds_without_structure_break():
    from trade.manage.manage_playbook import ManageContext, decide_on_level_touch, HOLD

    ctx = ManageContext(
        symbol="BTCUSDT", side="long", entry=100.0, qty=1.0,
        live_sl=90.0, live_tp=120.0, hold_min=15, trade_style="swing",
        mark=99.0, atr=2.0, favorable_r=-0.2, trend_strength=0.2,
        is_exhaustion=False, plan_invalidation=90.0,
    )
    d = decide_on_level_touch(ctx)
    assert d.action == HOLD
    assert "swing" in d.reason or d.reason == "default_hold"


# ── E2: attribution band quality ──────────────────────────────────

def test_e2_band_fill_quality():
    from trade.learn.attribution import _band_fill_quality
    from types import SimpleNamespace

    dec = {"side": "long", "entry_band1": {"best": 98.0, "worst": 100.0, "weight": 0.6}}
    pos = SimpleNamespace(entry_price=98.0)
    bq = _band_fill_quality(dec, pos)
    assert bq is not None
    assert bq["quality"] == pytest.approx(1.0, abs=0.05)

    pos2 = SimpleNamespace(entry_price=100.0)
    bq2 = _band_fill_quality(dec, pos2)
    assert bq2["quality"] == pytest.approx(0.0, abs=0.05)


# ── C2: strategy → builder 1:1 ────────────────────────────────────

def test_c2_strategy_builder_whitelist():
    from trade.strategy.scenario.strategy_builder_map import (
        preferred_builder_family, builder_family_allowed, BUILDER_SWEEP, BUILDER_LEVEL_RETEST,
    )

    assert preferred_builder_family("B_breakout_day") == BUILDER_LEVEL_RETEST
    assert preferred_builder_family("S_sweep_reversal_swing") == BUILDER_SWEEP
    assert builder_family_allowed("B_breakout_day", observe_family="level_retest") is True
    assert builder_family_allowed("B_breakout_day", observe_family="sweep") is False
    assert builder_family_allowed("S_sweep_reversal_swing", observe_family="sweep") is True
    # 미등록 → 제한 없음
    assert builder_family_allowed("unknown_xyz", observe_family="impulse") is True


# ── C3: leg reap on invalidation ──────────────────────────────────

def test_c3_reap_pending_leg2_on_sl_break():
    from trade.strategy.scenario.leg_reap import (
        should_reap_pending_legs, apply_reap_to_record, price_breaks_invalidation,
    )

    rec = {
        "state": "ENTER_1",
        "side": "long",
        "structural_sl": 95.0,
        "fired_legs": ["leg1"],
        "invalidation": {"price_stop": 95.0, "kind": "structural_swing"},
    }
    ok, reason = should_reap_pending_legs(rec, 94.0)
    assert ok is True
    assert "leg2" in reason or "sl" in reason
    apply_reap_to_record(rec, reason=reason)
    assert rec.get("leg_reap") is True
    assert "ladder_leg2" in (rec.get("pending_legs_cancelled") or [])
    assert price_breaks_invalidation(side="long", mark=94.0, structural_sl=95.0) is True
    assert price_breaks_invalidation(side="long", mark=96.0, structural_sl=95.0) is False


def test_c3_no_reap_when_valid():
    from trade.strategy.scenario.leg_reap import should_reap_pending_legs

    rec = {
        "state": "ENTER_1", "side": "long", "structural_sl": 95.0,
        "fired_legs": ["leg1"],
    }
    ok, _ = should_reap_pending_legs(rec, 100.0)
    assert ok is False


def test_c1_non_price_regime_collapse():
    from trade.strategy.scenario.invalidation import non_price_invalidated
    from types import SimpleNamespace

    tp = SimpleNamespace(
        is_exhaustion=True, phase="distribution",
        reversal_kind="none", reversal_direction="none",
    )
    bad, why = non_price_invalidated(
        conditions=("price_stop", "regime_collapse"),
        trend_phase=tp, side="long",
    )
    assert bad is True
    assert "regime" in why

    tp2 = SimpleNamespace(
        is_exhaustion=False, phase="markup",
        reversal_kind="none", reversal_direction="none",
    )
    ok, _ = non_price_invalidated(
        conditions=("regime_collapse",), trend_phase=tp2, side="long",
    )
    assert ok is False


def test_d2_extend_target_on_strong_trend():
    from trade.manage.manage_playbook import (
        ManageContext, decide_on_level_touch, EXTEND_TARGET,
    )
    ctx = ManageContext(
        symbol="BTCUSDT", side="long", entry=100.0, qty=1.0,
        live_sl=95.0, live_tp=110.0, hold_min=40, trade_style="day",
        mark=109.8, atr=1.0, favorable_r=1.5, trend_strength=0.75,
        is_exhaustion=False, plan_targets=[110.0],
    )
    d = decide_on_level_touch(ctx)
    assert d.action == EXTEND_TARGET


def test_e1_dashboard_plan_includes_band():
    from trade.infra.ops.crypto_dashboard_state import _build_scenario_plan

    row = {
        "enter1": 100.0, "enter2": 98.0, "sl": 95.0, "tp1": 110.0,
        "side": "long", "leg_policy": "scale_in", "engine": "TrendPullback",
        "entry_band1": {"best": 99.0, "worst": 101.0, "weight": 0.6},
        "invalidation": {"kind": "structural_swing", "price_stop": 95.0},
        "scenario_id": "abc123", "strategy_id": "A_pullback_swing",
        "force_at_edge": True,
    }
    plan = _build_scenario_plan(row)
    assert plan["has_plan"] is True
    assert plan["entry_band1"]["best"] == 99.0
    assert plan["invalidation"]["price_stop"] == 95.0
    assert plan["scenario_id"] == "abc123"
    assert plan["force_at_edge"] is True


def test_lifecycle_ensure_backfills_band_on_stale_record():
    """영속 큐(band=None) 백필 — 재시작 전 레코드 봉합."""
    from trade.strategy.scenario.lifecycle_ensure import ensure_lifecycle_on_record

    rec = {
        "symbol": "SOLUSDT", "side": "long", "state": "APPROACH_CONFIRM",
        "enter1": 78.18, "enter2": 77.91, "structural_sl": 76.0, "tp": 82.0,
        "atr": 1.2, "observe_family": "trend_continuation",
        "scenario_type": "trend_continuation_long", "leg_policy": "scale_in",
        "entry_band1": None, "invalidation": None,
    }
    ensure_lifecycle_on_record(rec)
    assert rec.get("entry_band1") is not None
    assert rec["entry_band1"]["best"] > 0
    assert rec.get("invalidation") is not None
    assert rec["invalidation"]["price_stop"] == 76.0
    assert rec.get("leg_policy") == "scale_in"


def test_lifecycle_ensure_synthesizes_enter2():
    from trade.strategy.scenario.lifecycle_ensure import ensure_lifecycle_on_record

    rec = {
        "side": "long", "enter1": 100.0, "enter2": None,
        "structural_sl": 95.0, "tp": 110.0, "atr": 2.0,
    }
    ensure_lifecycle_on_record(rec)
    assert rec.get("enter2") is not None
    assert 95.0 < float(rec["enter2"]) < 100.0


def test_e2_context_keys_appended():
    from trade.learn.entry_decision_codec import _CONTEXT_KEYS
    for k in (
        "zs_entry_band1_best", "zs_entry_band1_worst", "zs_scenario_id",
        "zs_plan_rr_worst", "zs_invalidation_kind", "zs_strategy_id",
    ):
        assert k in _CONTEXT_KEYS


def test_fire_carries_scenario_id():
    from trade.strategy.scenario.fire import build_scenario_signal
    rec = {
        "symbol": "BTCUSDT", "side": "long", "structural_sl": 95.0, "tp": 110.0,
        "enter1": 100.0, "enter2": 98.0, "trade_style": "day",
        "engine": "TrendPullback", "scenario_id": "scn_test_abc",
        "strategy_id": "A_pullback_swing", "leg_policy": "scale_in",
        "analysis_score": 70,
        "entry_band1": {"best": 98.0, "worst": 101.0, "weight": 0.6},
        "entry_band2": {"best": 96.0, "worst": 99.0, "weight": 0.4},
    }
    sig = build_scenario_signal(rec, "leg1", mark=100.0)
    assert sig is not None
    assert getattr(sig, "scenario_id", "") == "scn_test_abc"
    assert sig.strategy_id == "A_pullback_swing"


def test_c2_all_strategies_mapped():
    from trade.strategy.scenario.strategy_builder_map import unmapped_strategies
    miss = unmapped_strategies()
    assert miss == (), f"unmapped strategies: {miss}"


def test_fire_prefers_armed_limit_better_fill():
    from trade.strategy.scenario.fire import build_scenario_signal
    rec = {
        "symbol": "BTCUSDT", "side": "long", "structural_sl": 95.0, "tp": 110.0,
        "enter1": 100.0, "trade_style": "day", "engine": "TrendPullback",
        "scenario_id": "x", "analysis_score": 70,
        "armed_limit_price": 99.0,  # better than mark 100
    }
    sig = build_scenario_signal(rec, "leg1", mark=100.0)
    assert sig is not None
    assert sig.entry_price == pytest.approx(99.0)


def test_near_edge_classify_out_of_band():
    from trade.strategy.scenario.entry_band import (
        EntryBand, classify_band_action, OUT_OF_BAND, FORCE_AT_EDGE,
    )
    band = EntryBand(best=98.0, worst=100.0, weight=0.6)
    # just above worst
    assert classify_band_action(100.5, band, side="long") == OUT_OF_BAND
    assert classify_band_action(100.0, band, side="long") == FORCE_AT_EDGE


def test_b2_deep_favorable_fires_without_retest_candle():
    """retest_reclaim 정체 봉합: 롱 mark < band.best (딥 유리) → candle 없이 ENTER_1."""
    from trade.strategy.scenario.queue import _next_state_retest_reclaim, ENTER_1

    rec = {
        "side": "long",
        "state": "APPROACH_CONFIRM",
        "confirm_mode": "retest_reclaim",
        "structural_sl": 77.137,
        "enter1": 78.181,
        "enter2": 77.911,
        "entry_band1": {"best": 78.128, "worst": 78.233, "weight": 0.6},
        "ttl_min": 60.0,
        "trade_style": "scalp",
        "atr": 0.5,
        "force_at_edge": True,
        "leg_policy": "scale_in",
    }
    ns, ab = _next_state_retest_reclaim(rec, mark=77.86, candles=None, elapsed_min=10.0)
    assert ab is None
    assert ns == ENTER_1
    assert rec.get("band_action") == "DEEP_FAVORABLE"
    assert float(rec.get("armed_limit_price") or 0) == pytest.approx(77.86)


def test_b2_try_band_leg1_fire_room_too_thin():
    """SL 직전 딥유리 = R 붕괴 → 미발주."""
    from trade.strategy.scenario.entry_band import try_band_leg1_fire

    rec = {
        "side": "long",
        "structural_sl": 100.0,
        "enter1": 110.0,
        "entry_band1": {"best": 108.0, "worst": 112.0, "weight": 0.6},
        "ttl_min": 60.0,
        "force_at_edge": True,
    }
    # mark 거의 SL — room < 0.25R
    assert try_band_leg1_fire(rec, 101.0, elapsed_min=5.0) is None
    assert rec.get("band_action") == "ROOM_TOO_THIN"


def test_retest_enter1_waits_leg2_when_scale_in():
    """A3: retest 경로도 enter2 있으면 즉시 MANAGE 하지 않음."""
    from trade.strategy.scenario.queue import (
        _next_state_retest_reclaim, ENTER_1, MANAGE,
    )

    rec = {
        "side": "long",
        "state": ENTER_1,
        "structural_sl": 95.0,
        "enter1": 100.0,
        "enter2": 98.0,
        "leg_policy": "scale_in",
        "ttl_min": 60.0,
        "trade_style": "day",
    }
    ns, _ = _next_state_retest_reclaim(
        rec, mark=99.5, candles=None, elapsed_min=5.0, state_elapsed_min=1.0,
    )
    assert ns == ENTER_1  # leg2 대기
    ns2, _ = _next_state_retest_reclaim(
        rec, mark=99.5, candles=None, elapsed_min=5.0, state_elapsed_min=999.0,
    )
    assert ns2 == MANAGE  # 창 만료


def test_a3_scale_in_leg2_not_duplicate():
    """동방향 open + leg2 신호 → intentional scale-in allow."""
    from trade.risk.duplicate_position_guard import (
        is_duplicate_entry, is_intentional_scale_in_add,
    )
    from types import SimpleNamespace

    positions = {"SOLUSDT": SimpleNamespace(symbol="SOLUSDT", side="long", quantity=10.0)}
    assert is_duplicate_entry("SOLUSDT", positions)[0] is True
    sig = SimpleNamespace(
        symbol="SOLUSDT", side="long", leg_policy="scale_in",
        engine_name="ZoneScenario", reason="zone scenario leg2 진입",
        entry_factors=("scenario leg2",), setup_conditions={"is_leg2": 1.0, "enter2": 77.9},
        client_order_id="sc-test",
    )
    ok, why = is_intentional_scale_in_add(sig, positions)
    assert ok is True
    assert "scale_in" in why


def test_fire_leg2_smaller_size_and_setup_flag():
    from trade.strategy.scenario.fire import build_scenario_signal

    rec = {
        "symbol": "SOLUSDT", "side": "long", "structural_sl": 77.0, "tp": 80.0,
        "enter1": 78.2, "enter2": 77.9, "trade_style": "scalp", "engine": "TrendPullback",
        "scenario_id": "abc", "strategy_id": "A", "leg_policy": "scale_in",
        "analysis_score": 70, "consensus_size_mult": 1.0,
    }
    s1 = build_scenario_signal(rec, "leg1", mark=78.1)
    s2 = build_scenario_signal(rec, "leg2", mark=77.9)
    assert s1 is not None and s2 is not None
    assert float(s2.setup_conditions.get("is_leg2") or 0) >= 1.0
    assert s2.consensus_size_mult < s1.consensus_size_mult


def test_enter2_near_fire_and_scale_in_window():
    from trade.strategy.scenario.queue import (
        _enter2_should_fire, _leg2_window_min, _next_state_retest_reclaim, ENTER_1, ENTER_2,
    )

    assert _enter2_should_fire("long", 77.91, 77.91, atr=0.3, structural_sl=77.0) is True
    # near within 0.85*ATR
    assert _enter2_should_fire("long", 78.10, 77.91, atr=0.3, structural_sl=77.0) is True
    assert _enter2_should_fire("long", 78.50, 77.91, atr=0.3, structural_sl=77.0) is False
    assert _leg2_window_min("scalp", leg_policy="scale_in") >= 90.0
    assert _leg2_window_min("scalp") == 30.0

    rec = {
        "side": "long", "state": ENTER_1, "structural_sl": 77.137,
        "enter1": 78.181, "enter2": 77.911, "leg_policy": "scale_in",
        "ttl_min": 60.0, "trade_style": "scalp", "atr": 0.291,
    }
    ns, _ = _next_state_retest_reclaim(
        rec, mark=78.14, candles=None, elapsed_min=20.0, state_elapsed_min=10.0,
    )
    assert ns == ENTER_2
    assert rec.get("band_action") == "ENTER2_NEAR"


def test_a1_scenario_scale_in_blocks_scalp_10m_elc():
    """SOL 사고: scenario+scale_in 이면 scalp 10분 ELC 발동 금지(day 바닥)."""
    from trade.manage.early_loss_cut import should_early_loss_cut

    # plain scalp 10m → cut
    assert should_early_loss_cut(
        hold_minutes=10, peak_favorable_r=0.07, current_favorable_r=-0.1,
        tp1_hit=False, trade_style="scalp",
    ) is True
    # scenario scale_in → 10m no cut
    assert should_early_loss_cut(
        hold_minutes=10, peak_favorable_r=0.07, current_favorable_r=-0.1,
        tp1_hit=False, trade_style="scalp",
        scenario_id="9b93fcfc8a4c", leg_policy="scale_in",
    ) is False
    # after day floor (60) → cut allowed
    assert should_early_loss_cut(
        hold_minutes=60, peak_favorable_r=0.07, current_favorable_r=-0.1,
        tp1_hit=False, trade_style="scalp",
        scenario_id="9b93fcfc8a4c", leg_policy="scale_in",
    ) is True


def test_e1_live_queue_exports_band_fields(tmp_path, monkeypatch):
    """대시보드 live_queue waiting 에 band·invalidation·plan_rr 포함."""
    import json
    from pathlib import Path
    q = [{
        "symbol": "BTCUSDT", "side": "long", "trade_style": "day",
        "scenario_type": "trend_continuation_long", "state": "WATCH",
        "analysis_score": 80, "engine": "Day15m",
        "enter1": 100.0, "enter2": 99.0, "structural_sl": 98.0, "tp": 110.0,
        "ttl_min": 240.0, "enqueue_ts": "2026-07-16T00:00:00+00:00",
        "scenario_id": "abc123", "leg_policy": "scale_in",
        "band_action": "OUT_OF_BAND",
        "entry_band1": {"best": 99.5, "worst": 100.5, "weight": 0.6},
        "invalidation": {"kind": "structural_swing", "price_stop": 98.0},
        "plan_rr_at_full_fill_worst": 2.1,
        "force_at_edge": True, "confirm_mode": "retest_reclaim",
    }]
    sp = tmp_path / "state"
    sp.mkdir()
    (sp / "scenario_queue.json").write_text(json.dumps(q), encoding="utf-8")
    from trade.infra.ops.crypto_dashboard_state import build_live_queue_panel
    panel = build_live_queue_panel(str(tmp_path))
    assert panel["waiting"]
    w = panel["waiting"][0]
    assert w["entry_band1"]["best"] == 99.5
    assert w["plan_rr_at_full_fill_worst"] == 2.1
    assert w["scenario_id"] == "abc123"
    assert w["leg_policy"] == "scale_in"


def test_approach_k_day_and_high_rr():
    from trade.strategy.scenario.queue import _approach_k
    base = _approach_k()
    day_k = _approach_k({"trade_style": "day"})
    hi = _approach_k({"trade_style": "day", "plan_rr_at_full_fill_worst": 2.5})
    assert day_k >= base
    assert hi >= day_k
    assert hi >= 1.1


def test_reanchor_destroys_plan_rr_blocks_garbage_tp():
    """재앵커 TP 가 deep −EV 면 True → refresh 가 frozen 유지."""
    from trade.strategy.scenario.zone_scenario import _reanchor_destroys_plan_rr

    rec = {
        "side": "short", "structural_sl": 1940.0, "enter2": 1934.0,
        "trade_style": "scalp", "engine": "GEXReversal", "scenario_type": "",
    }
    # mark≈1932, new_tp≈1925.9 → tiny room → deep -EV
    assert _reanchor_destroys_plan_rr(rec, mark=1932.5, new_tp=1925.9, side="short") is True
    # healthy room tp
    assert _reanchor_destroys_plan_rr(rec, mark=1932.5, new_tp=1900.0, side="short") is False


def test_reanchor_rejected_payload_shape(monkeypatch):
    """deep −EV 재앵커 시 updates 에 reanchor_rejected 플래그."""
    from trade.strategy.scenario import zone_scenario as zs
    from trade.levels.model import SRLevelMap, TFLevels

    def _gz(tf, lo, hi, mark, dens=2):
        from types import SimpleNamespace
        return SimpleNamespace(lo=lo, hi=hi, density=dens, center=(lo+hi)/2, tf=tf)

    mark = 100.0
    # support + close resistance that would reanchor badly
    supports = (_gz("1h", 97, 99, mark, 3),)
    resistances = (_gz("1h", 102, 103, mark, 2), _gz("1h", 109, 111, mark, 2))
    sm = SRLevelMap(current_price=mark, by_tf={"1h": TFLevels(
        tf="1h", atr=2.0, supports=supports, resistances=resistances)})
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    rec = {"side": "long", "structural_sl": 92.5, "tp": 109.0, "enter1": 100.0, "trade_style": "day"}
    _u, _r = zs.refresh_fire_coords(rec, mark, type("S", (), {"symbol": "X"})())
    assert _r is None
    assert _u is not None and _u.get("reanchor_rejected") is True
    assert _u.get("rejected_tp") == 102.0
