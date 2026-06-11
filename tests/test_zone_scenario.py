"""Overhaul P1 — zone_scenario planner (engine/analysis/zone_scenario.py).

핀: enter1/enter2/sl/tp = zone band 경계(long/short 대칭) · 불변(enter1>enter2>sl long) · room(B3) ·
   좌표 무효 None · scan-pass enqueue gate OFF=no-op.
"""
import types

import engine.analysis.zone_scenario as zs
from engine.analysis.confluence_zone_map import Zone, ZoneMap


def _zone(center, lo, hi, role, density=2):
    return Zone(center=center, lo=lo, hi=hi, families=("swing",) * density,
                density=density, role=role, n_levels=density)


def _zm_long():
    # 현재가 105: 지지 [98,100](nearest)·[93,95](deeper) / 저항 [109,111]
    sup1 = _zone(99, 98, 100, "support", 3)
    sup2 = _zone(94, 93, 95, "support", 2)
    res1 = _zone(110, 109, 111, "resistance", 2)
    zones = tuple(sorted([sup1, sup2, res1], key=lambda z: z.center))
    return ZoneMap(current_price=105.0, atr=2.0, zones=zones,
                   nearest_support=sup1, nearest_resistance=res1)


def _snap():
    return types.SimpleNamespace(symbol="BTCUSDT")


def test_long_coords(monkeypatch):
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)  # default 0.25
    scn = zs.build_zone_scenario(_snap(), "long", "TrendPullback", decision_id="d1")
    assert scn is not None
    assert scn.enter1 == 100.0          # target.hi
    assert scn.enter2 == 95.0           # deeper support.hi
    assert scn.structural_sl == 93.0 - 0.5   # deeper.lo − 0.25×ATR(2) = 92.5
    assert scn.tp == 109.0              # resistance.lo
    assert scn.density == 3
    # 불변: sl < enter2 < enter1 < tp
    assert scn.structural_sl < scn.enter2 < scn.enter1 < scn.tp
    # room_fav_r 저장(Codex S2) — enter1 기준 다음 반대 zone 거리(R), cohort 변별용
    assert scn.room_fav_r is not None
    assert isinstance(scn.room_fav_r, float) and scn.room_fav_r > 0


def test_short_coords(monkeypatch):
    # 미러: 저항 [100,102](nearest)·[105,107](deeper) / 지지 [90,92]
    res1 = _zone(101, 100, 102, "resistance", 3)
    res2 = _zone(106, 105, 107, "resistance", 2)
    sup1 = _zone(91, 90, 92, "support", 2)
    zm = ZoneMap(current_price=95.0, atr=2.0,
                 zones=tuple(sorted([res1, res2, sup1], key=lambda z: z.center)),
                 nearest_support=sup1, nearest_resistance=res1)
    monkeypatch.setattr(zs, "build_zone_map", lambda s: zm)
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)
    scn = zs.build_zone_scenario(_snap(), "short", "Breakdown")
    assert scn.enter1 == 100.0          # target.lo (저항 하단)
    assert scn.enter2 == 105.0          # deeper resistance.lo
    assert scn.structural_sl == 107.0 + 0.5  # deeper.hi + 0.25×2
    assert scn.tp == 92.0               # 지지 hi
    assert scn.tp < scn.enter1 < scn.enter2 < scn.structural_sl


def test_single_leg_no_deeper_zone(monkeypatch):
    # deeper 지지 없음 → enter2=None, SL = target.lo − buf
    sup1 = _zone(99, 98, 100, "support", 3)
    res1 = _zone(110, 109, 111, "resistance", 2)
    zm = ZoneMap(105.0, 2.0, tuple(sorted([sup1, res1], key=lambda z: z.center)), sup1, res1)
    monkeypatch.setattr(zs, "build_zone_map", lambda s: zm)
    scn = zs.build_zone_scenario(_snap(), "long", "X")
    assert scn.enter2 is None and scn.structural_sl == 98.0 - 0.5


def test_none_when_no_opposite_zone(monkeypatch):
    # 저항(tp) 없음 → None
    sup1 = _zone(99, 98, 100, "support", 3)
    zm = ZoneMap(105.0, 2.0, (sup1,), sup1, None)
    monkeypatch.setattr(zs, "build_zone_map", lambda s: zm)
    assert zs.build_zone_scenario(_snap(), "long", "X") is None


def test_none_on_bad_side_or_no_zonemap(monkeypatch):
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    assert zs.build_zone_scenario(_snap(), "neutral", "X") is None
    monkeypatch.setattr(zs, "build_zone_map", lambda s: None)
    assert zs.build_zone_scenario(_snap(), "long", "X") is None


# ── scan-pass enqueue gate ────────────────────────────────────────────────────
def test_maybe_enqueue_off_noop(monkeypatch):
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    monkeypatch.delenv("CRYPTO_SCENARIO_ENTRY_ENABLED", raising=False)  # default OFF
    assert zs.maybe_enqueue_scenario(_snap(), "long", "X") is None      # no-op
