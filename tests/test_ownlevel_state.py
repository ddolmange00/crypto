"""_next_state_ownlevel 확증-fire 전이 (ENTRY_ARCHITECTURE_REDESIGN 1b).

own_level scenario = zone-touch 대신 retest_reclaim 확증으로 WATCH→ENTER_1 fire. 안전(SL→INVALIDATED·
TTL→EXPIRED)은 MR 동일. candles None=전진 없음(안전). MR 경로 byte-identical(dispatch 는 own_level 만).
"""
from __future__ import annotations

from types import SimpleNamespace

import trade.strategy.scenario.queue as q
from trade.strategy.scenario.types import (
    ABORT, ENTER_1, EXPIRED, INVALIDATED, MANAGE, ST_OWN_LEVEL, ST_MEAN_REVERSION, WATCH,
)


def _c(low, high, close):
    return SimpleNamespace(low=float(low), high=float(high), close=float(close))


def _rec(state=WATCH, side="long", sl=98.0, enter1=100.0, ttl=60.0):
    return {"scenario_type": ST_OWN_LEVEL, "side": side, "state": state,
            "structural_sl": sl, "enter1": enter1, "ttl_min": ttl, "trade_style": "swing"}


def test_ownlevel_confirmed_fires_enter1():
    # confirm_level=enter1=100. 봉이 되돌림(low 99.5)+재복귀(close 100.5) → 확증 → ENTER_1.
    candles = [_c(101, 103, 102), _c(99.5, 101, 100.5)]
    ns, ab = q._next_state_ownlevel(_rec(), mark=101.0, candles=candles, elapsed_min=5.0)
    assert ns == ENTER_1 and ab is None


def test_ownlevel_unconfirmed_stays_watch():
    # 되돌림 없이 달아남 → 미확증 → WATCH 유지.
    candles = [_c(101, 104, 103), _c(103, 106, 105)]
    ns, ab = q._next_state_ownlevel(_rec(), mark=105.0, candles=candles, elapsed_min=5.0)
    assert ns == WATCH and ab is None


def test_ownlevel_no_candles_no_advance():
    ns, ab = q._next_state_ownlevel(_rec(), mark=101.0, candles=None, elapsed_min=5.0)
    assert ns == WATCH and ab is None


def test_ownlevel_sl_breach_invalidated():
    # 진입 전 SL(98) 돌파(mark 97) → ABORT/INVALIDATED (안전, MR 동일).
    ns, ab = q._next_state_ownlevel(_rec(), mark=97.0, candles=[_c(99.5, 101, 100.5)], elapsed_min=5.0)
    assert ns == ABORT and ab == INVALIDATED


def test_ownlevel_ttl_expired():
    ns, ab = q._next_state_ownlevel(_rec(ttl=60.0), mark=101.0, candles=None, elapsed_min=61.0)
    assert ns == ABORT and ab == EXPIRED


def test_ownlevel_after_entry_single_leg_manage():
    # ENTER_1 후 = single-leg → 즉시 MANAGE 인계(무보호 고아 방지).
    ns, ab = q._next_state_ownlevel(_rec(state=ENTER_1), mark=101.0, candles=None, elapsed_min=5.0)
    assert ns == MANAGE and ab is None


def test_dispatch_mr_byte_identical():
    # MR(non-own_level) → _next_state 가 _next_state_meanreversion 호출(candles 무관). WATCH 유지(mark 원거리).
    mr = {"scenario_type": ST_MEAN_REVERSION, "side": "long", "state": WATCH,
          "structural_sl": 90.0, "enter1": 95.0, "target_lo": 95.0, "target_hi": 96.0,
          "atr": 1.0, "ttl_min": 60.0, "trade_style": "swing"}
    ns_disp, _ = q._next_state(mr, mark=110.0, elapsed_min=5.0, state_elapsed_min=5.0, candles=[_c(1, 2, 1)])
    ns_direct, _ = q._next_state_meanreversion(mr, mark=110.0, elapsed_min=5.0, state_elapsed_min=5.0)
    assert ns_disp == ns_direct   # candles 무시, MR 동일


def _ct(low, high, close, ts_ms):
    return SimpleNamespace(low=float(low), high=float(high), close=float(close), timestamp=int(ts_ms))


def test_ownlevel_since_enqueue_filter():
    # 실제 ms 타임스탬프. enqueue=1.7e12ms. 확증봉이 enqueue *전*이면 미인정, *후*면 확증.
    rec = _rec()
    rec["enqueue_ts"] = "2023-11-14T22:13:20+00:00"     # = 1_700_000_000 sec = 1.7e12 ms
    pre = [_ct(99.5, 101, 100.5, 1_699_999_000_000)]    # enqueue 전 retest-reclaim → 무시
    assert q._next_state_ownlevel(rec, mark=101.0, candles=pre, elapsed_min=5.0)[0] == WATCH
    post = [_ct(101, 103, 102, 1_699_999_000_000),
            _ct(99.5, 101, 100.5, 1_700_001_000_000)]   # enqueue 후 확증
    assert q._next_state_ownlevel(rec, mark=101.0, candles=post, elapsed_min=5.0)[0] == ENTER_1
