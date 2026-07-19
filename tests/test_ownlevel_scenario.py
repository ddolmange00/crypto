"""build_ownlevel_scenario (ENTRY_ARCHITECTURE_REDESIGN 항목3 슬라이스1a).

엔진 자기좌표(TradeSignal entry/SL/TP) → ZoneScenario (funnel 우회). 순수 빌더 — 발주·상태변경 0.
불변식: coord(long sl<enter1<tp / short 미러)·EV 게이트(is_negative_ev)·scenario_type=own_level·single-leg.
"""
from __future__ import annotations

from types import SimpleNamespace

import trade.strategy.scenario.zone_scenario as zs
from trade.strategy.scenario.types import ST_OWN_LEVEL


def _sig(side, entry, sl, tp, tp2=None, engine="DonchianVolumeBreakout", style="swing"):
    return SimpleNamespace(
        symbol="BTCUSDT", side=side, entry_price=float(entry), stop_loss=float(sl),
        take_profit_1=float(tp), take_profit_2=(float(tp2) if tp2 is not None else None),
        trade_style=style, engine_name=engine, decision_id="d1", source_engine=engine)


def _snap():
    return SimpleNamespace(symbol="BTCUSDT", atr=2.0)


def test_ownlevel_long_uses_engine_coords():
    scn = zs.build_ownlevel_scenario(_sig("long", 100.0, 98.0, 104.0), _snap(), p_win=0.9)
    assert scn is not None
    assert scn.scenario_type == ST_OWN_LEVEL
    assert scn.enter1 == 100.0 and scn.structural_sl == 98.0 and scn.tp == 104.0  # 엔진 자기좌표 그대로
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None                # single 폐기 — 1·2차 합성
    assert scn.side == "long" and scn.engine == "DonchianVolumeBreakout"
    assert scn.structural_sl < scn.enter1 < scn.tp


def test_ownlevel_short_mirror():
    scn = zs.build_ownlevel_scenario(_sig("short", 100.0, 102.0, 96.0), _snap(), p_win=0.9)
    assert scn is not None
    assert scn.enter1 == 100.0 and scn.structural_sl == 102.0 and scn.tp == 96.0
    assert scn.tp < scn.enter1 < scn.structural_sl


def test_ownlevel_coord_invariant_reject():
    # long 인데 sl>enter1 (무효) → None.
    br = []
    assert zs.build_ownlevel_scenario(_sig("long", 100.0, 101.0, 104.0), _snap(), p_win=0.9, block_reason=br) is None
    assert "coord_invariant" in br


def test_ownlevel_ev_reject():
    # RR 낮고 p_win 낮음 → is_negative_ev → None. RR=(100.5-100)/(100-99)=0.5, p_win 0.3 → EV<0.
    br = []
    assert zs.build_ownlevel_scenario(_sig("long", 100.0, 99.0, 100.5), _snap(), p_win=0.3, block_reason=br) is None
    assert "rr_poor" in br


def test_ownlevel_bad_signal_none():
    bad = SimpleNamespace(side="long")  # entry_price 없음
    assert zs.build_ownlevel_scenario(bad, _snap(), p_win=0.9) is None


def test_ownlevel_tp2_from_signal():
    scn = zs.build_ownlevel_scenario(_sig("long", 100.0, 98.0, 104.0, tp2=108.0), _snap(), p_win=0.9)
    assert scn is not None and scn.tp2 == 108.0   # 신호 자기 tp2 존중


def test_ownlevel_confirm_level_from_own_level():
    sig = _sig("long", 100.0, 98.0, 104.0)
    sig.own_level = 99.5   # 엔진 broken level
    scn = zs.build_ownlevel_scenario(sig, _snap(), p_win=0.9)
    assert scn is not None and scn.confirm_level == 99.5   # own_level→confirm_level


def test_ownlevel_confirm_level_none_when_absent():
    scn = zs.build_ownlevel_scenario(_sig("long", 100.0, 98.0, 104.0), _snap(), p_win=0.9)
    assert scn is not None and scn.confirm_level is None   # own_level 없으면 None(enter1 프록시는 queue서)
