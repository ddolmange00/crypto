"""Tests for the pure soft-conviction evidence producer (manage/evidence.py, slice 42i-c).

Covers, for the four in-scope groups (momentum / structure / volume_flow / derivatives):
  * directional sign (favorable / adverse / neutral) per group;
  * LONG/SHORT symmetry under a full price+field mirror (odd function of the inputs);
  * component missingness -> excluded; all-missing -> ``value=None``;
  * conservative freshness age (group age = max component age) + config half-life;
  * anchor boundary pins to the sourced constants (taker/funding/LSR/divergence-z);
  * field-name drift lock (the two CORE ratio keys stay in binance_rest.CORE_FIELD_NAMES).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.position.conviction import ConvictionGroup, GroupEvidence
from auto_trade.position.evidence import ManageEvidenceConfig, build_group_evidence
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.market_data.models import CandleBar, Timeframe
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.market_data.sources.binance_rest import CORE_FIELD_NAMES
from auto_trade.strategies.models import Side

G = ConvictionGroup
BASE = datetime(2026, 7, 1, tzinfo=timezone.utc)
WM = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)

# Small-window config so a handful of bars satisfies ATR/ADX/EMA/swing (parity with the
# test_payoff PayoffConfig(atr_period=2, swing_pivot_k=1) approach). Hurst still abstains (<200
# bars) -> momentum quality rides on ADX alone, which is the documented graceful path.
CFG = ManageEvidenceConfig(
    atr_period=2, adx_period=2, ema_fast=2, ema_slow=4, swing_pivot_k=1
)


# ------------------------------------------------------------------ builders


def _bar(index: int, low: float, high: float, close: float) -> CandleBar:
    return CandleBar(
        open_time=BASE + timedelta(hours=index),
        close_time=BASE + timedelta(hours=index + 1),
        open=(low + high) / 2.0,
        high=high,
        low=low,
        close=close,
        volume=10.0,
    )


def _h1(closes, *, spread: float = 1.5):
    return {Timeframe.H1: tuple(_bar(i, c - spread, c + spread, c) for i, c in enumerate(closes))}


def _position(**overrides) -> PositionSnapshot:
    base = dict(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
    )
    base.update(overrides)
    return PositionSnapshot(**base)


def _frame(*, side=Side.LONG, mark=108.0, entry=100.0, invalidation=None) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=WM,
        mark_price=mark,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=_position(side=side, entry_price=entry, invalidation_price=invalidation),
    )


def _observed(value: float, *, age_sec: float = 0.0, quality=FieldQuality.VALID):
    event_time = WM - timedelta(seconds=age_sec)
    return Observed(
        value=value,
        meta=FieldMeta(
            source="evidence-test",
            event_time=event_time,
            received_time=WM,
            received_monotonic=1.0,
            sequence=1,
            quality=quality,
        ),
    )


def _fields(*, taker=None, divz=None, funding=None, lsr=None, ages=None) -> dict:
    ages = ages or {}
    out = {}
    if taker is not None:
        out["taker_buy_sell_ratio"] = _observed(taker, age_sec=ages.get("taker", 0.0))
    if divz is not None:
        out["crowd_top_divergence_z"] = _observed(divz, age_sec=ages.get("divz", 0.0))
    if funding is not None:
        out["funding_rate"] = _observed(funding, age_sec=ages.get("funding", 0.0))
    if lsr is not None:
        out["long_short_ratio"] = _observed(lsr, age_sec=ages.get("lsr", 0.0))
    return out


def _prov(timeframe: str = "1h"):
    return LevelProvenance(
        source="vpvr",
        timeframe=timeframe,
        observed_at=WM,
        confirmed_at=WM,
        input_frame_id="frame-lvl",
    )


def _hvn(
    role: LevelRole, mid: float, *, strength: float = 0.8, timeframe: str = "1h"
) -> Level:
    return Level(
        id=f"lvl-{role.value}-{timeframe}-{mid}",
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.VPVR_HVN,
        lo=mid - 0.5,
        mid=mid,
        hi=mid + 0.5,
        base_strength=strength,
        uncertainty=0.1,
        evidence=LevelEvidence(),
        provenance=(_prov(timeframe),),
    )


def _book(*, supports=(), resistances=(), quality=LevelBookQuality.VALID) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-lvl",
        as_of=WM,
        watermark=WM,
        config_fingerprint="fp",
        supports=tuple(supports),
        resistances=tuple(resistances),
        nodes=(),
        quality=quality,
    )


def _unusable_book() -> LevelBook:
    return _book(quality=LevelBookQuality.UNUSABLE)


# Rising zigzag (higher-lows) that also trends up -> momentum + AND a confirmed higher-low swing.
_UP = [100.0, 103.0, 101.0, 105.0, 103.0, 107.0, 105.0, 109.0, 108.0]
_DOWN = [108.0, 105.0, 107.0, 103.0, 105.0, 101.0, 103.0, 99.0, 100.0]
_FLAT = [100.0] * 9


# ------------------------------------------------------------------- momentum


def test_momentum_sign_favorable_adverse_neutral():
    up = build_group_evidence(_frame(mark=108.0), {}, _h1(_UP), _unusable_book(), CFG)
    down = build_group_evidence(_frame(mark=108.0), {}, _h1(_DOWN), _unusable_book(), CFG)
    flat = build_group_evidence(_frame(mark=100.0), {}, _h1(_FLAT), _unusable_book(), CFG)
    assert up[G.MOMENTUM].value > 0.0
    assert down[G.MOMENTUM].value < 0.0
    assert flat[G.MOMENTUM].value == pytest.approx(0.0, abs=1e-9)


def test_momentum_absent_without_enough_candles():
    # One H1 bar -> no ATR/EMA -> momentum abstains (a bare frame cannot read an HTF trend).
    ev = build_group_evidence(_frame(), {}, _h1([100.0]), _unusable_book(), CFG)
    assert ev[G.MOMENTUM].value is None
    assert ev[G.MOMENTUM].age_sec is None  # abstained -> no age


def test_candle_group_carries_a_real_staleness_age():
    # F2: a present momentum/structure read decays — age = observed_at - last confirmed bar close.
    # _UP bars close at BASE + (i+1)h; the last (index 8) closes at BASE + 9h. WM = BASE + 12h.
    ev = build_group_evidence(
        _frame(mark=108.0, entry=100.0, invalidation=95.0), {}, _h1(_UP), _unusable_book(), CFG
    )
    expected_age = (WM - (BASE + timedelta(hours=len(_UP)))).total_seconds()
    for group in (G.MOMENTUM, G.STRUCTURE):
        assert ev[group].value is not None
        assert ev[group].age_sec == pytest.approx(expected_age)
        assert ev[group].half_life_sec == pytest.approx(CFG.candle_half_life_sec)


def test_momentum_quality_floor_when_no_trend_read_resolves():
    # F3: with ADX/Hurst both uncomputable (window too short for ADX, always short for Hurst) the
    # trend quality falls back to quality_floor (not a fail-open 1.0). Compare floor 0.5 vs 1.0 on
    # the SAME 6-bar series: the value scales exactly by the floor ratio.
    cfg_lo = ManageEvidenceConfig(atr_period=2, adx_period=3, ema_fast=2, ema_slow=4, swing_pivot_k=1, quality_floor=0.5)
    cfg_hi = ManageEvidenceConfig(atr_period=2, adx_period=3, ema_fast=2, ema_slow=4, swing_pivot_k=1, quality_floor=1.0)
    closes = [100.0, 102.0, 101.0, 104.0, 103.0, 106.0]  # 6 bars: ADX needs 7, Hurst needs 200
    lo = build_group_evidence(_frame(), {}, _h1(closes), _unusable_book(), cfg_lo)
    hi = build_group_evidence(_frame(), {}, _h1(closes), _unusable_book(), cfg_hi)
    assert lo[G.MOMENTUM].value == pytest.approx(0.5 * hi[G.MOMENTUM].value)


# ------------------------------------------------------------------ structure


def test_structure_sign_favorable_adverse():
    # Favorable: rising confirmed swing lows + a nearby major support below + room above entry.
    book_sup = _book(supports=(_hvn(LevelRole.SUPPORT, 104.0),))
    fav = build_group_evidence(
        _frame(mark=108.0, entry=100.0, invalidation=95.0), {}, _h1(_UP), book_sup, CFG
    )
    assert fav[G.STRUCTURE].value > 0.0
    # Adverse: falling swing lows + overhead resistance + mark below entry (room < 1).
    book_res = _book(resistances=(_hvn(LevelRole.RESISTANCE, 104.0),))
    adv = build_group_evidence(
        _frame(mark=98.0, entry=100.0, invalidation=95.0), {}, _h1(_DOWN), book_res, CFG
    )
    assert adv[G.STRUCTURE].value < 0.0


def test_one_sided_vpvr_decays_monotonically_with_distance():
    # F4: a lone support far from the mark reads weaker than one right under it (the old flat
    # 0.5·strength gave a tick-away and a tens-of-ATR-away level the identical value). Flat candles
    # (no swing) isolate the VPVR+room mean; the frame (hence room) is identical, so the structure
    # difference is the VPVR distance decay.
    flat = _h1([100.0] * 7, spread=2.0)
    frame = _frame(mark=108.0, entry=100.0, invalidation=95.0)
    near = build_group_evidence(
        frame, {}, flat, _book(supports=(_hvn(LevelRole.SUPPORT, 106.0),)), CFG
    )
    far = build_group_evidence(
        frame, {}, flat, _book(supports=(_hvn(LevelRole.SUPPORT, 80.0),)), CFG
    )
    assert near[G.STRUCTURE].value > far[G.STRUCTURE].value


def test_one_sided_vpvr_abstains_without_an_atr_length_scale():
    # A one-sided read needs an ATR scale to weight distance; one bar -> no ATR -> vpvr abstains
    # (and no swing either), so structure is None rather than a distance-blind flat value.
    ev = build_group_evidence(
        _frame(mark=108.0, entry=100.0, invalidation=95.0),
        {},
        _h1([100.0]),
        _book(supports=(_hvn(LevelRole.SUPPORT, 106.0),)),
        CFG,
    )
    assert ev[G.STRUCTURE].value is None


def test_structure_absent_on_bare_frame():
    # No swings (one bar), unusable book, so the invalidation-room refinement never fires alone.
    ev = build_group_evidence(
        _frame(mark=108.0, entry=100.0, invalidation=95.0), {}, _h1([100.0]), _unusable_book(), CFG
    )
    assert ev[G.STRUCTURE].value is None


def test_structure_invalidation_room_only_refines_present_structure():
    # A confirmed swing exists -> room is folded in. The favorable room lifts the value above the
    # swing-only reading (proof that room participates, not that it fires standalone).
    book_none = _unusable_book()
    swing_only = build_group_evidence(
        _frame(mark=100.0, entry=100.0, invalidation=95.0), {}, _h1(_UP), book_none, CFG
    )  # mark == entry -> room == 0 (neutral refinement)
    with_room = build_group_evidence(
        _frame(mark=112.0, entry=100.0, invalidation=95.0), {}, _h1(_UP), book_none, CFG
    )  # deep favorable room -> lifts the mean
    assert swing_only[G.STRUCTURE].value is not None
    assert with_room[G.STRUCTURE].value > swing_only[G.STRUCTURE].value


# ---------------------------------------------------------------- volume_flow


def test_volume_flow_sign_favorable_adverse_neutral():
    fav = build_group_evidence(_frame(), _fields(taker=1.5), _h1([100.0]), _unusable_book(), CFG)
    adv = build_group_evidence(_frame(), _fields(taker=0.5), _h1([100.0]), _unusable_book(), CFG)
    neu = build_group_evidence(_frame(), _fields(taker=1.0), _h1([100.0]), _unusable_book(), CFG)
    assert fav[G.VOLUME_FLOW].value > 0.0
    assert adv[G.VOLUME_FLOW].value < 0.0
    assert neu[G.VOLUME_FLOW].value == pytest.approx(0.0, abs=1e-12)


def test_volume_flow_divergence_is_contrarian():
    # Crowd euphoria (positive divergence z) is bearish -> opposes a LONG, supports a SHORT.
    long_ev = build_group_evidence(
        _frame(side=Side.LONG), _fields(divz=2.0), _h1([100.0]), _unusable_book(), CFG
    )
    short_ev = build_group_evidence(
        _frame(side=Side.SHORT, mark=108.0, entry=110.0), _fields(divz=2.0), _h1([100.0]),
        _unusable_book(), CFG,
    )
    assert long_ev[G.VOLUME_FLOW].value < 0.0
    assert short_ev[G.VOLUME_FLOW].value > 0.0


def test_volume_flow_missing_component_excluded_then_none():
    only_taker = build_group_evidence(_frame(), _fields(taker=2.0), _h1([100.0]), _unusable_book(), CFG)
    assert only_taker[G.VOLUME_FLOW].value == pytest.approx(math.tanh(1.0))  # taker alone, r=2 anchor
    both_absent = build_group_evidence(_frame(), {}, _h1([100.0]), _unusable_book(), CFG)
    assert both_absent[G.VOLUME_FLOW].value is None


# ----------------------------------------------------------------- derivatives


def test_derivatives_sign_favorable_adverse_neutral():
    # LONG contrarian: funding opposite the crowd (negative) + crowd short (LSR<1) = favorable.
    fav = build_group_evidence(
        _frame(), _fields(funding=-0.005, lsr=0.6), _h1([100.0]), _unusable_book(), CFG
    )
    adv = build_group_evidence(
        _frame(), _fields(funding=0.005, lsr=1.4), _h1([100.0]), _unusable_book(), CFG
    )
    neu = build_group_evidence(
        _frame(), _fields(funding=0.0, lsr=1.0), _h1([100.0]), _unusable_book(), CFG
    )
    assert fav[G.DERIVATIVES].value > 0.0
    assert adv[G.DERIVATIVES].value < 0.0
    assert neu[G.DERIVATIVES].value == pytest.approx(0.0, abs=1e-12)


def test_derivatives_missing_component_excluded_then_none():
    only_funding = build_group_evidence(
        _frame(), _fields(funding=0.003), _h1([100.0]), _unusable_book(), CFG
    )
    assert only_funding[G.DERIVATIVES].value == pytest.approx(-math.tanh(1.0))  # funding alone
    absent = build_group_evidence(_frame(), {}, _h1([100.0]), _unusable_book(), CFG)
    assert absent[G.DERIVATIVES].value is None


# ------------------------------------------------------------- anchor pins


def test_field_anchor_boundary_pins():
    # Pin the sourced anchors. taker/LSR use the log form with ratio_log_scale=log2, so r=2 is the
    # documented equivalence point of the old additive anchor (tanh(1)).
    taker = build_group_evidence(_frame(), _fields(taker=2.0), _h1([100.0]), _unusable_book(), CFG)
    assert taker[G.VOLUME_FLOW].value == pytest.approx(math.tanh(1.0))  # r=2 == old anchor
    divz = build_group_evidence(_frame(), _fields(divz=2.0), _h1([100.0]), _unusable_book(), CFG)
    assert divz[G.VOLUME_FLOW].value == pytest.approx(-math.tanh(1.0))  # 2-sigma scale
    funding = build_group_evidence(_frame(), _fields(funding=0.003), _h1([100.0]), _unusable_book(), CFG)
    assert funding[G.DERIVATIVES].value == pytest.approx(-math.tanh(1.0))  # V2 _FUND_EXTREME 0.003
    lsr = build_group_evidence(_frame(), _fields(lsr=2.0), _h1([100.0]), _unusable_book(), CFG)
    assert lsr[G.DERIVATIVES].value == pytest.approx(-math.tanh(1.0))  # r=2 == old anchor


def test_ratio_normalization_is_log_symmetric():
    # F1: a 2x buy (taker=2) and a 2x sell (taker=0.5) are equal-magnitude opposite (the old
    # additive tanh(r-1) form was asymmetric: r=2 -> +1, r=0.5 -> -0.5).
    buy = build_group_evidence(_frame(), _fields(taker=2.0), _h1([100.0]), _unusable_book(), CFG)
    sell = build_group_evidence(_frame(), _fields(taker=0.5), _h1([100.0]), _unusable_book(), CFG)
    assert buy[G.VOLUME_FLOW].value == pytest.approx(-sell[G.VOLUME_FLOW].value)
    # LSR mirror (contrarian): lsr=r and lsr=1/r are symmetric too.
    long_lsr = build_group_evidence(_frame(), _fields(lsr=3.0), _h1([100.0]), _unusable_book(), CFG)
    inv_lsr = build_group_evidence(_frame(), _fields(lsr=1 / 3.0), _h1([100.0]), _unusable_book(), CFG)
    assert long_lsr[G.DERIVATIVES].value == pytest.approx(-inv_lsr[G.DERIVATIVES].value)


# ------------------------------------------------------------- freshness age


def test_group_age_is_the_conservative_max_component_age():
    ev = build_group_evidence(
        _frame(),
        _fields(taker=1.3, divz=-0.5, ages={"taker": 100.0, "divz": 250.0}),
        _h1([100.0]),
        _unusable_book(),
        CFG,
    )
    vf = ev[G.VOLUME_FLOW]
    assert vf.age_sec == pytest.approx(250.0)  # max(100, 250)
    assert vf.half_life_sec == pytest.approx(CFG.field_half_life_sec)


def test_non_valid_field_is_dropped_like_a_missing_key():
    stale = {"taker_buy_sell_ratio": _observed(1.5, quality=FieldQuality.STALE)}
    ev = build_group_evidence(_frame(), stale, _h1([100.0]), _unusable_book(), CFG)
    assert ev[G.VOLUME_FLOW].value is None


# --------------------------------------------------------------- side mirror


def _mirror_closes(closes, center):
    return [2 * center - c for c in closes]


def test_all_four_groups_are_side_symmetric_under_a_full_mirror():
    center = 100.0
    long_ev = build_group_evidence(
        _frame(side=Side.LONG, mark=108.0, entry=100.0, invalidation=95.0),
        _fields(taker=1.3, divz=-0.8, funding=-0.001, lsr=0.85),
        _h1(_UP),
        _unusable_book(),
        CFG,
    )
    short_ev = build_group_evidence(
        _frame(
            side=Side.SHORT,
            mark=2 * center - 108.0,
            entry=2 * center - 100.0,
            invalidation=2 * center - 95.0,
        ),
        # F1: ratios mirror MULTIPLICATIVELY (1/r), funding/divergence mirror additively (-x). The
        # old additive (2-r) ratio mirror gave false comfort — it matched the asymmetric formula.
        _fields(taker=1 / 1.3, divz=0.8, funding=0.001, lsr=1 / 0.85),
        _h1(_mirror_closes(_UP, center)),
        _unusable_book(),
        CFG,
    )
    for group in (G.MOMENTUM, G.STRUCTURE, G.VOLUME_FLOW, G.DERIVATIVES):
        lv = long_ev[group].value
        sv = short_ev[group].value
        assert (lv is None) == (sv is None), group
        if lv is not None:
            assert lv == pytest.approx(sv, abs=1e-9), group
            assert lv > 0.0, group  # the mirror is a favorable position on both sides


# ----------------------------------------------------------- structural guards


def test_out_of_scope_groups_are_omitted():
    ev = build_group_evidence(_frame(), _fields(taker=1.2), _h1(_UP), _unusable_book(), CFG)
    assert set(ev) == {G.MOMENTUM, G.STRUCTURE, G.VOLUME_FLOW, G.DERIVATIVES}
    assert G.LIQUIDITY not in ev and G.EVENT not in ev


def test_core_ratio_field_names_are_drift_locked():
    # The two locally-declared CORE ratio keys must stay in the producer SSOT tuple.
    assert "taker_buy_sell_ratio" in CORE_FIELD_NAMES
    assert "long_short_ratio" in CORE_FIELD_NAMES


def test_config_rejects_malformed_dials():
    for kwargs in (
        dict(ema_fast=5, ema_slow=4),
        dict(atr_period=1),
        dict(adx_period=1),
        dict(momentum_scale=0.0),
        dict(funding_extreme=-1.0),
        dict(hurst_random=0.6, hurst_trend=0.55),
        dict(field_half_life_sec=0.0),
        dict(ratio_log_scale=0.0),
        dict(candle_half_life_sec=-1.0),
        dict(quality_floor=1.5),
        dict(quality_floor=-0.1),
    ):
        with pytest.raises(ValueError):
            ManageEvidenceConfig(**kwargs)


def test_all_groups_none_yields_a_neutral_synthesis():
    from auto_trade.position.conviction import synthesize_conviction

    ev = build_group_evidence(_frame(), {}, _h1([100.0]), _unusable_book(), CFG)
    assert all(ev[g].value is None for g in ev)
    conviction = synthesize_conviction(ev)
    assert conviction.n_groups == 0
    assert conviction.delta == pytest.approx(0.0)


def test_structure_ignores_a_micro_timeframe_level():
    # 구조 근거(conviction 입력)도 같은 결함을 공유했다: 3m HVN 이 "major 구조 쿠션"으로 읽혔다.
    # 3m 만 있는 책은 구조 판정에서 빈 책과 같아야 한다(스윙도 없으면 기권).
    flat = _h1([100.0] * 7, spread=2.0)
    frame = _frame(mark=108.0, entry=100.0, invalidation=95.0)
    micro = build_group_evidence(
        frame, {}, flat, _book(supports=(_hvn(LevelRole.SUPPORT, 106.0, timeframe="3m"),)), CFG
    )
    empty = build_group_evidence(frame, {}, flat, _unusable_book(), CFG)
    assert micro[G.STRUCTURE].value == empty[G.STRUCTURE].value

    # 같은 레벨이 1h 이면 구조로 읽혀 값이 생긴다 — 필터가 전부를 죽이지 않았다는 대조군.
    structural = build_group_evidence(
        frame, {}, flat, _book(supports=(_hvn(LevelRole.SUPPORT, 106.0, timeframe="1h"),)), CFG
    )
    assert structural[G.STRUCTURE].value != micro[G.STRUCTURE].value
