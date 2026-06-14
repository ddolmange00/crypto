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


# ── Phase 1-1b (2026-06-14): 최소 SL 거리 가드 (stop_floor carve-out 후 노이즈 즉시손절 방지) ──

def test_enter2_glued_to_sl_drops_to_single_leg(monkeypatch):
    """깊은 leg(enter2)가 SL 에 sub-floor 로 붙으면 enter2=None(단일-leg) — ADA falling-knife 회피."""
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)          # 0.0035 = 0.35%
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)  # 0.25
    sup1 = _zone(99, 98, 100, "support", 3)
    sup2 = _zone(94.05, 94.0, 94.1, "support", 2)   # 얇은 깊은 band(height 0.1) + 작은 ATR
    res1 = _zone(110, 109, 111, "resistance", 2)
    zm = ZoneMap(105.0, 0.01, tuple(sorted([sup1, sup2, res1], key=lambda z: z.center)), sup1, res1)
    monkeypatch.setattr(zs, "build_zone_map", lambda s: zm)
    scn = zs.build_zone_scenario(_snap(), "long", "X")
    assert scn is not None
    # enter2(94.1) − SL(94.0−0.0025=93.9975)=0.1025 < 0.35(=0.0035×enter1 100) → enter2 drop
    assert scn.enter2 is None
    assert scn.enter1 == 100.0   # 단일-leg 진입은 유지


def test_enter1_glued_to_sl_rejects(monkeypatch):
    """enter1 이 SL 에 sub-floor 로 붙은 저품질 zone 은 reject(None) — 진입이 자기 무효화에 밀착."""
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)
    sup1 = _zone(99.975, 99.95, 100.0, "support", 3)  # 얇은 nearest, deeper 없음, 작은 ATR
    res1 = _zone(110, 109, 111, "resistance", 2)
    zm = ZoneMap(105.0, 0.01, tuple(sorted([sup1, res1], key=lambda z: z.center)), sup1, res1)
    monkeypatch.setattr(zs, "build_zone_map", lambda s: zm)
    # enter1=100.0, SL=99.95−0.0025=99.9475 → enter1−SL=0.0525 < 0.35 → reject
    assert zs.build_zone_scenario(_snap(), "long", "X") is None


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


def test_short_enter2_glued_drops_to_single_leg(monkeypatch):
    """1-1b short 대칭(cov): 깊은 저항 leg(enter2)가 SL 에 sub-floor 면 enter2=None(단일-leg)."""
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)
    res1 = _zone(101, 100, 102, "resistance", 3)
    res2 = _zone(105.05, 105.0, 105.1, "resistance", 2)   # 얇은 깊은 저항(height 0.1) + 작은 ATR
    sup1 = _zone(91, 90, 92, "support", 2)
    zm = ZoneMap(95.0, 0.01, tuple(sorted([res1, res2, sup1], key=lambda z: z.center)), sup1, res1)
    monkeypatch.setattr(zs, "build_zone_map", lambda s: zm)
    scn = zs.build_zone_scenario(_snap(), "short", "Breakdown")
    assert scn is not None
    # enter2(105.0) − SL(105.1+0.0025) = 0.1025 < 0.35(=0.0035×enter1 100) → enter2 drop
    assert scn.enter2 is None and scn.enter1 == 100.0


# ── Phase 1.5 S2 (2026-06-14): carry(ThesisBuilder 그룹 A 운반) 전파 ──────────────
def test_carry_fields_propagated(monkeypatch):
    """carry(decision-time 판단)가 ZoneScenario 필드로 전파 → fire 까지 보존(ADA 처방 입력)."""
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    carry = {"conviction": 0.67, "n_bases": 2, "analysis_score": 80,
             "regime_verdict": "block", "regime_block_reasons": ["up_chop"],
             "btc_thesis_aligned": False, "elig_verdict": "suppress",
             "elig_engine_net_r": -0.3, "elig_strength": 0.5}
    scn = zs.build_zone_scenario(_snap(), "long", "TrendPullback", carry=carry)
    assert scn.conviction == 0.67 and scn.n_bases == 2 and scn.analysis_score == 80
    assert scn.regime_verdict == "block" and scn.regime_block_reasons == ["up_chop"]
    assert scn.btc_thesis_aligned is False
    assert scn.elig_verdict == "suppress" and scn.elig_engine_net_r == -0.3


def test_carry_none_defaults(monkeypatch):
    """carry 없으면 안전 기본값(행동 무변경, S3 전 미소비)."""
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    scn = zs.build_zone_scenario(_snap(), "long", "X")
    assert scn.conviction == 0.0 and scn.regime_verdict == "" and scn.analysis_score == 55
    assert scn.btc_thesis_aligned is None and scn.elig_verdict == ""


def test_carry_end_to_end_into_thesis(monkeypatch):
    """S2 carry plumbing 보존(필드 전파)하되 D3 veto 는 **fire-시점 fresh recompute**(설계변경
    2026-06-14 Option B) — stale carry 단독으로는 veto 안 함(staleness 제거). fresh=block 일 때만 차단."""
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    import engine.signal.thesis_builder as tb
    from engine.signal.thesis_builder import build_thesis
    scn = zs.build_zone_scenario(_snap(), "long", "TrendPullback",
                                 carry={"regime_verdict": "block"})
    rec = scn.as_dict()
    assert rec["regime_verdict"] == "block"          # carry 전파는 보존(journal/표시용)
    # stale carry 단독(snapshot=None) → veto 안 함(staleness 제거) — enter1=100,sl=92.5,tp=109 좌표 정합
    th0, r0 = build_thesis(rec, "leg1", mark=100.0)
    assert th0.is_valid and "regime_block" not in r0
    # fire-시점 fresh recompute=block + thesis 반대(4h) → Worst-Pocket veto (TrendPullback=추세추종)
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    monkeypatch.setattr(tb, "_thesis_misaligned", lambda side, snap: True)
    th, reasons = build_thesis(rec, "leg1", mark=100.0, snapshot=types.SimpleNamespace())
    assert not th.is_valid and "regime_block" in reasons


def test_empty_engine_rejected(monkeypatch):
    """S2(deep-review): 빈 engine 시나리오는 build 거부 → regime_side polarity 우회(역추세) 차단."""
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    assert zs.build_zone_scenario(_snap(), "long", "") is None
    assert zs.build_zone_scenario(_snap(), "long", "   ") is None
    assert zs.build_zone_scenario(_snap(), "long", "TrendPullback") is not None  # 정상 engine OK


# ── scan-pass enqueue gate ────────────────────────────────────────────────────
def test_maybe_enqueue_off_noop(monkeypatch):
    monkeypatch.setattr(zs, "build_zone_map", lambda s: _zm_long())
    monkeypatch.delenv("CRYPTO_SCENARIO_ENTRY_ENABLED", raising=False)  # default OFF
    assert zs.maybe_enqueue_scenario(_snap(), "long", "X") is None      # no-op
