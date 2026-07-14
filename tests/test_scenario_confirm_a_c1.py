"""Phase C A-C1 — 확증 스테이지 공통 계약 + 큐 상태 의미 표.

검증 축:
  1) QUEUE_STATE_MEANING 표 완결(rename 금지 라벨 전부)
  2) resolve_confirm_mode: own_level / breakout_stop → retest_reclaim · MR → zone_touch
  3) evaluate_retest_reclaim 공유 판정 (ownlevel 경로와 동일 결과)
  4) queue 디스패치: confirm_mode/observe_family 로 retest 경로 진입 (ST_OWN_LEVEL 외)
  5) MR byte-identical (candles 무관)
  6) breakout builder: confirm_mode + confirm_level 세팅
"""
from __future__ import annotations

from types import SimpleNamespace

import trade.strategy.scenario.queue as q
from trade.strategy.scenario.confirm import (
    ARMED_STATES,
    CONFIRM_RETEST_RECLAIM,
    CONFIRM_ZONE_TOUCH,
    CONFIRM_WAIT_STATES,
    QUEUE_STATE_MEANING,
    default_confirm_mode_for_builder,
    evaluate_retest_reclaim,
    needs_candle_confirm,
    resolve_confirm_level,
    resolve_confirm_mode,
    state_meaning,
)
from trade.strategy.scenario.types import (
    ABORT,
    APPROACH_CONFIRM,
    ENTER_1,
    EXPIRED,
    INVALIDATED,
    MANAGE,
    OBS_FAMILY_BREAKOUT_STOP,
    ST_BREAKOUT_RETEST_LONG,
    ST_MEAN_REVERSION,
    ST_OWN_LEVEL,
    WATCH,
)


def _c(low, high, close, ts=None):
    ns = SimpleNamespace(low=float(low), high=float(high), close=float(close))
    if ts is not None:
        ns.timestamp = ts
    return ns


# ── 1) 상태 의미 표 ──────────────────────────────────────────────────────

def test_queue_state_meaning_covers_all_labels():
    required = {
        "WATCH", "APPROACH_CONFIRM", "ENTER_1", "ENTER_2", "MANAGE", "ABORT",
        "BROKEN", "RETESTING", "RECLAIMED",
    }
    assert required <= set(QUEUE_STATE_MEANING.keys())
    for st, meta in QUEUE_STATE_MEANING.items():
        assert "role" in meta and "ko" in meta
        assert "armed" in meta and "confirm_wait" in meta


def test_state_meaning_roles():
    assert state_meaning(WATCH)["role"] == "plan_only"
    assert state_meaning(APPROACH_CONFIRM)["confirm_wait"] is True
    assert state_meaning(ENTER_1)["armed"] is True
    assert ENTER_1 in ARMED_STATES
    assert APPROACH_CONFIRM in CONFIRM_WAIT_STATES


# ── 2) confirm_mode 해석 ─────────────────────────────────────────────────

def test_resolve_mode_own_level():
    assert resolve_confirm_mode({"scenario_type": ST_OWN_LEVEL}) == CONFIRM_RETEST_RECLAIM
    assert needs_candle_confirm({"scenario_type": ST_OWN_LEVEL}) is True


def test_resolve_mode_breakout_stop_family():
    rec = {"scenario_type": ST_BREAKOUT_RETEST_LONG, "observe_family": OBS_FAMILY_BREAKOUT_STOP}
    assert resolve_confirm_mode(rec) == CONFIRM_RETEST_RECLAIM
    assert needs_candle_confirm(rec) is True


def test_resolve_mode_mr_zone_touch():
    rec = {"scenario_type": ST_MEAN_REVERSION}
    assert resolve_confirm_mode(rec) == CONFIRM_ZONE_TOUCH
    assert needs_candle_confirm(rec) is False


def test_resolve_mode_explicit_field_wins():
    rec = {"scenario_type": ST_MEAN_REVERSION, "confirm_mode": CONFIRM_RETEST_RECLAIM}
    assert resolve_confirm_mode(rec) == CONFIRM_RETEST_RECLAIM


def test_resolve_mode_strict_close_alias():
    assert resolve_confirm_mode({"confirm_mode": "strict_close"}) == CONFIRM_RETEST_RECLAIM


def test_default_builder_modes():
    assert default_confirm_mode_for_builder(scenario_type=ST_OWN_LEVEL) == CONFIRM_RETEST_RECLAIM
    assert default_confirm_mode_for_builder(
        observe_family=OBS_FAMILY_BREAKOUT_STOP, entry_mode="stop",
    ) == CONFIRM_RETEST_RECLAIM
    assert default_confirm_mode_for_builder(entry_mode="limit") == CONFIRM_ZONE_TOUCH


# ── 3) retest_reclaim 공유 판정 ───────────────────────────────────────────

def test_evaluate_retest_reclaim_confirmed():
    rec = {"side": "long", "enter1": 100.0, "confirm_level": 100.0, "trade_style": "swing"}
    candles = [_c(101, 103, 102), _c(99.5, 101, 100.5)]
    assert evaluate_retest_reclaim(rec, candles) is True


def test_evaluate_retest_reclaim_unconfirmed():
    rec = {"side": "long", "enter1": 100.0, "confirm_level": 100.0}
    candles = [_c(101, 104, 103), _c(103, 106, 105)]  # no retest
    assert evaluate_retest_reclaim(rec, candles) is False


def test_evaluate_no_candles_false():
    rec = {"side": "long", "enter1": 100.0}
    assert evaluate_retest_reclaim(rec, None) is False
    assert evaluate_retest_reclaim(rec, []) is False


def test_resolve_confirm_level_fallback():
    assert resolve_confirm_level({"confirm_level": 99.5, "enter1": 100.0}) == 99.5
    assert resolve_confirm_level({"enter1": 100.0}) == 100.0
    assert resolve_confirm_level({}) is None


# ── 4) queue 디스패치 일반화 (ST_OWN_LEVEL 외 retest 경로) ────────────────

def test_breakout_stop_path_fires_on_reclaim():
    """observe_family=breakout_stop → retest 경로 (scenario_type 이 own_level 아니어도)."""
    rec = {
        "scenario_type": ST_BREAKOUT_RETEST_LONG,
        "observe_family": OBS_FAMILY_BREAKOUT_STOP,
        "confirm_mode": CONFIRM_RETEST_RECLAIM,
        "side": "long",
        "state": WATCH,
        "structural_sl": 98.0,
        "enter1": 100.0,
        "confirm_level": 100.0,
        "ttl_min": 60.0,
        "trade_style": "swing",
        "atr": 0.0,
    }
    candles = [_c(101, 103, 102), _c(99.5, 101, 100.5)]
    ns, ab = q._next_state(rec, mark=101.0, elapsed_min=5.0, state_elapsed_min=5.0, candles=candles)
    assert ns == ENTER_1 and ab is None


def test_breakout_stop_no_candles_no_fire():
    rec = {
        "scenario_type": ST_BREAKOUT_RETEST_LONG,
        "observe_family": OBS_FAMILY_BREAKOUT_STOP,
        "confirm_mode": CONFIRM_RETEST_RECLAIM,
        "side": "long",
        "state": WATCH,
        "structural_sl": 98.0,
        "enter1": 100.0,
        "confirm_level": 100.0,
        "ttl_min": 60.0,
        "trade_style": "swing",
    }
    ns, ab = q._next_state(rec, mark=101.0, elapsed_min=5.0, state_elapsed_min=5.0, candles=None)
    assert ns == WATCH and ab is None  # 확증 전 체결 금지


def test_retest_path_sl_and_ttl():
    rec = {
        "scenario_type": ST_OWN_LEVEL,
        "side": "long",
        "state": WATCH,
        "structural_sl": 98.0,
        "enter1": 100.0,
        "ttl_min": 60.0,
        "trade_style": "swing",
    }
    assert q._next_state_retest_reclaim(rec, mark=97.0, candles=[_c(99, 101, 100)], elapsed_min=5.0) == (
        ABORT, INVALIDATED,
    )
    assert q._next_state_retest_reclaim(rec, mark=101.0, candles=None, elapsed_min=61.0) == (
        ABORT, EXPIRED,
    )


def test_retest_path_approach_when_near_level():
    """WATCH + atr>0 + mark 근접 → APPROACH_CONFIRM (상태 의미 표 정합)."""
    rec = {
        "scenario_type": ST_OWN_LEVEL,
        "side": "long",
        "state": WATCH,
        "structural_sl": 90.0,
        "enter1": 100.0,
        "confirm_level": 100.0,
        "ttl_min": 60.0,
        "trade_style": "swing",
        "atr": 2.0,  # approach_k default 0.5 → 1.0 이내 근접
    }
    # 미확증 candles + mark near
    candles = [_c(101, 103, 102)]  # no reclaim
    ns, ab = q._next_state_retest_reclaim(rec, mark=100.5, candles=candles, elapsed_min=5.0)
    assert ns == APPROACH_CONFIRM and ab is None


def test_ownlevel_alias_still_works():
    rec = {
        "scenario_type": ST_OWN_LEVEL, "side": "long", "state": WATCH,
        "structural_sl": 98.0, "enter1": 100.0, "ttl_min": 60.0, "trade_style": "swing",
    }
    candles = [_c(101, 103, 102), _c(99.5, 101, 100.5)]
    ns, ab = q._next_state_ownlevel(rec, mark=101.0, candles=candles, elapsed_min=5.0)
    assert ns == ENTER_1 and ab is None


def test_mr_byte_identical_with_candles():
    # mark far but *not* runaway: r=|enter1-sl|=5 · runaway=enter1+1.5R=102.5 → mark=100 OK stay WATCH
    mr = {
        "scenario_type": ST_MEAN_REVERSION, "side": "long", "state": WATCH,
        "structural_sl": 90.0, "enter1": 95.0, "target_lo": 95.0, "target_hi": 96.0,
        "atr": 1.0, "ttl_min": 60.0, "trade_style": "swing",
    }
    ns_d, _ = q._next_state(mr, mark=100.0, elapsed_min=5.0, state_elapsed_min=5.0,
                            candles=[_c(1, 2, 1)])
    ns_m, _ = q._next_state_meanreversion(mr, mark=100.0, elapsed_min=5.0, state_elapsed_min=5.0)
    assert ns_d == ns_m
    assert ns_d == WATCH  # 원거리·미접근 · candles 무시


def test_mr_runaway_still_identical():
    mr = {
        "scenario_type": ST_MEAN_REVERSION, "side": "long", "state": WATCH,
        "structural_sl": 90.0, "enter1": 95.0, "target_lo": 95.0, "target_hi": 96.0,
        "atr": 1.0, "ttl_min": 60.0, "trade_style": "swing",
    }
    # mark 110 ≥ 95+1.5*5 → runaway ABORT
    assert q._next_state(mr, mark=110.0, elapsed_min=5.0, candles=[_c(1, 2, 1)]) == (
        q._next_state_meanreversion(mr, mark=110.0, elapsed_min=5.0)
    )


def test_after_enter_manage():
    rec = {
        "scenario_type": ST_OWN_LEVEL, "side": "long", "state": ENTER_1,
        "structural_sl": 98.0, "enter1": 100.0, "ttl_min": 60.0, "trade_style": "swing",
    }
    assert q._next_state_retest_reclaim(rec, mark=101.0, candles=None, elapsed_min=5.0)[0] == MANAGE


# ── 5) breakout builder 필드 ─────────────────────────────────────────────

def test_breakout_builder_sets_confirm_contract(monkeypatch):
    """flag ON 시 _build_breakout 이 confirm_mode/level/family 세팅 (확증 전 체결 계약)."""
    monkeypatch.setenv("CRYPTO_ARCHETYPE_BREAKOUT_ENABLED", "1")
    from trade.strategy.scenario import zone_scenario as zs

    # Minimal SR mock via monkeypatch of build_sr_map/select_style_sr
    class _Z:
        def __init__(self, lo, hi, tf="1h"):
            self.lo, self.hi, self.tf = lo, hi, tf
            self.family_density = 1

    class _TL:
        atr = 100.0

    class _Map:
        by_tf = {"1h": _TL(), "4h": _TL(), "1d": _TL()}

    class _SSR:
        nearest_resistance = _Z(10100, 10200)
        nearest_support = _Z(9800, 9900)

    monkeypatch.setattr(zs, "build_sr_map", lambda *a, **k: _Map())
    monkeypatch.setattr(zs, "select_style_sr", lambda *a, **k: _SSR())

    snap = SimpleNamespace(symbol="BTCUSDT", mark_price=10000.0)
    scn = zs._build_breakout(snap, "long", "DonchianVolumeBreakout", trade_style="day")
    assert scn is not None
    assert scn.observe_family == OBS_FAMILY_BREAKOUT_STOP
    assert scn.confirm_mode == CONFIRM_RETEST_RECLAIM
    assert scn.confirm_level == scn.enter1
    assert scn.entry_mode == "stop"
    assert resolve_confirm_mode(scn.as_dict()) == CONFIRM_RETEST_RECLAIM
    assert needs_candle_confirm(scn.as_dict()) is True
