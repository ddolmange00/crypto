"""TRADING_STRATEGY_SYSTEM_DESIGN §10 — IMPULSE 아키타입 (구조없는 모멘텀/변동성 확장, side-symmetric).

돌파(구조레벨 retest)와 구별(§2 "임펄스 ≠ 돌파"): 모멘텀-임펄스 엔진이 MR 폴백→no_target_zone 되는 마지막
누수 봉합. 핀: thesis SSOT 유도 allowlist(frozenset 이원화 회피) · RVOL 밴드(2.0~5.0, one-sided floor 아님) ·
소진 필터(is_exhaustion + rejection wick) · tight-stop(확장leg base) + measured-move TP · shallow-pullback
limit(chase 금지) · single-leg · confirm=retest_reclaim · default OFF · 좌표 불변식(양방향).
"""
import types

import trade.strategy.scenario.zone_scenario as zs
from trade.observe.regime.trend_phase import PHASE_MARKUP, TrendPhaseState


def _c(o, h, l, c, v=100.0):
    return types.SimpleNamespace(open=float(o), high=float(h), low=float(l),
                                 close=float(c), volume=float(v), timestamp=0)


def _snap(mark, candles_15m, tp_state=None):
    return types.SimpleNamespace(symbol="BTCUSDT", mark_price=float(mark),
                                 candles_15m=candles_15m, trend_phase=tp_state, density=0)


def _patch_atr(monkeypatch, atr=1.0):
    """build_sr_map → 15m ATR 만 담은 최소 srmap(impulse 는 ATR 만 소비, ssr=None·room_gate off)."""
    srmap = types.SimpleNamespace(by_tf={"15m": types.SimpleNamespace(atr=float(atr))})
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: srmap)
    monkeypatch.setenv("CRYPTO_ARCHETYPE_IMPULSE_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)


# base(저변동 35봉) + 상승 확장 5봉(마지막 고볼륨=RVOL≈3). 마지막봉 wick 작음.
_BASE = [_c(100, 100.2, 99.8, 100) for _ in range(35)]
_EXP_UP = [_c(100.2, 102.1, 100.1, 102), _c(102, 104.1, 101.9, 104),
           _c(104, 106.1, 103.9, 106), _c(106, 108.1, 105.9, 108),
           _c(108, 110.1, 107.9, 110, v=300)]
_EXP_DN = [_c(99.8, 99.9, 97.9, 98), _c(98, 98.1, 95.9, 96),
           _c(96, 96.1, 93.9, 94), _c(94, 94.1, 91.9, 92),
           _c(92, 92.1, 89.9, 90, v=300)]


def _build_direct(mark, candles, side, monkeypatch, tp_state=None, engine="MomentumBurst"):
    _patch_atr(monkeypatch)
    reasons = []
    st = zs.ST_IMPULSE_LONG if side == "long" else zs.ST_IMPULSE_SHORT
    scn = zs._build_impulse(_snap(mark, candles, tp_state), side, engine,
                            trade_style="day", out_scenario_type=st, block_reason=reasons)
    return scn, reasons


# ── allowlist: thesis SSOT 유도(frozenset 하드카피 이원화 회피) ────────────────────
def test_impulse_engine_allowlist_derived_from_thesis():
    for e in ("MomentumBurst", "VolatilityContraction", "Scalp1m", "Scalp1mAlma",
              "LiquidityGap", "FundingFlow", "CrowdedSqueeze", "Day5m", "TrendInitiation"):
        assert zs._is_impulse_engine(e), e
    # 구조레벨 돌파(retest 큐레이션) 은 임펄스 아님
    for e in ("DonchianVolumeBreakout", "AscendingTriangle", "BullFlag", "DoubleBottom"):
        assert not zs._is_impulse_engine(e), e
    # bearish breakdown 큐레이션도 아님
    for e in ("DescendingTriangle", "BearFlag", "DoubleTop", "HeadAndShoulders"):
        assert not zs._is_impulse_engine(e), e
    # 비-BREAKOUT thesis · 미등록 → False(조용한 오분류 차단)
    for e in ("TrendPullback", "VWAPReclaim", "KeltnerRSI", "", "GhostEngine"):
        assert not zs._is_impulse_engine(e), e


# ── long: 상승 임펄스 라우팅(dispatcher 경유) ───────────────────────────────────
def test_impulse_long_routing(monkeypatch):
    _patch_atr(monkeypatch)
    scn = zs.build_zone_scenario(_snap(110.3, _BASE + _EXP_UP), "long", "MomentumBurst",
                                 decision_id="i1", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == zs.ST_IMPULSE_LONG
    assert scn.structural_sl < scn.enter1 < scn.tp      # 좌표 불변식
    assert scn.enter1 < 110.3                            # shallow 눌림 limit(mark 아래)
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.structural_sl < scn.enter2 < scn.enter1
    assert scn.confirm_mode == "retest_reclaim"
    assert scn.confirm_level == scn.enter1
    assert scn.observe_family == "impulse"
    assert scn.entry_mode == "limit"
    assert (scn.tp - scn.enter1) / (scn.enter1 - scn.structural_sl) >= 1.0   # RR floor


# ── short: 하락 임펄스 미러 (short 게이트 opt-in 필요) ────────────────────────────
def test_impulse_short_routing(monkeypatch):
    _patch_atr(monkeypatch)
    monkeypatch.setenv("CRYPTO_IMPULSE_SHORT_ENABLED", "1")   # G6 short-lock opt-in
    scn = zs.build_zone_scenario(_snap(89.7, _BASE + _EXP_DN), "short", "MomentumBurst",
                                 decision_id="i2", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == zs.ST_IMPULSE_SHORT
    assert scn.tp < scn.enter1 < scn.structural_sl       # 미러 불변식
    assert scn.enter1 > 89.7                             # shallow 반등 limit(mark 위)
    assert scn.observe_family == "impulse"


# ── G6 short-EV lock: short 는 default 잠김(long +EV 입증 전 보류) ─────────────────
def test_impulse_short_locked_by_default(monkeypatch):
    _patch_atr(monkeypatch)
    monkeypatch.delenv("CRYPTO_IMPULSE_SHORT_ENABLED", raising=False)
    assert zs._impulse_short_enabled() is False
    reasons = []
    scn = zs._build_impulse(_snap(89.7, _BASE + _EXP_DN), "short", "MomentumBurst",
                            trade_style="day", out_scenario_type=zs.ST_IMPULSE_SHORT,
                            block_reason=reasons)
    assert scn is None and "impulse_short_locked" in reasons


# ── RVOL 밴드 하한: 저볼륨(RVOL<2) = 진짜 임펄스 아님 ─────────────────────────────
def test_impulse_rvol_low_rejected(monkeypatch):
    exp = _EXP_UP[:-1] + [_c(108, 110.1, 107.9, 110, v=100)]   # 마지막봉 base 볼륨
    scn, reasons = _build_direct(110.3, _BASE + exp, "long", monkeypatch)
    assert scn is None and "impulse_rvol_low" in reasons


# ── RVOL 상한 cap: 과대볼륨(RVOL>5) = climax(소진)봉 배제 ─────────────────────────
def test_impulse_rvol_climax_rejected(monkeypatch):
    exp = _EXP_UP[:-1] + [_c(108, 110.1, 107.9, 110, v=600)]
    scn, reasons = _build_direct(110.3, _BASE + exp, "long", monkeypatch)
    assert scn is None and "impulse_rvol_climax" in reasons


# ── 소진 필터 #1: trend_phase.is_exhaustion ─────────────────────────────────────
def test_impulse_exhaustion_rejected(monkeypatch):
    tp = TrendPhaseState(phase=PHASE_MARKUP, phase_bias=0.5, confidence=0.6,
                         direction="up", adx=30.0, hurst=0.4, is_exhaustion=True)
    scn, reasons = _build_direct(110.3, _BASE + _EXP_UP, "long", monkeypatch, tp_state=tp)
    assert scn is None and "impulse_exhaustion" in reasons


# ── rejection wick: 확장봉 counter-wick 과대 = 거부 ──────────────────────────────
def test_impulse_rejection_wick_rejected(monkeypatch):
    exp = _EXP_UP[:-1] + [_c(108, 118.0, 107.9, 110, v=300)]   # upper wick 8 / range 10.1 = 0.79 > 0.5
    scn, reasons = _build_direct(110.3, _BASE + exp, "long", monkeypatch)
    assert scn is None and "impulse_rejection_wick" in reasons


# ── RR floor: min_rr 높이면 chase RR<floor 차단 ────────────────────────────────
def test_impulse_rr_poor_rejected(monkeypatch):
    monkeypatch.setenv("CRYPTO_IMPULSE_MIN_RR", "5.0")   # 실 RR≈1.7 < 5 → 차단
    scn, reasons = _build_direct(110.3, _BASE + _EXP_UP, "long", monkeypatch)
    assert scn is None and "impulse_rr_poor" in reasons


# ── default OFF: enabled=False ──────────────────────────────────────────────────
def test_impulse_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_ARCHETYPE_IMPULSE_ENABLED", raising=False)
    assert zs._archetype_impulse_enabled() is False


# ── 데이터 부족(캔들 미달) → None ───────────────────────────────────────────────
def test_impulse_insufficient_candles(monkeypatch):
    scn, reasons = _build_direct(110.3, _EXP_UP, "long", monkeypatch)   # 5봉뿐(<30)
    assert scn is None and "impulse_insufficient_candles" in reasons


# ── RR-inflation 봉합: 오래된 deep swing 이 target 을 부풀리지 않게 recent-leg 배수로 캡 ──
def test_impulse_proj_capped_to_recent_leg(monkeypatch):
    _patch_atr(monkeypatch)
    # proj window(30봉) 안에 오래된 deep dip(89.7) → uncapped full_range≈20.4. 최근 3봉은 top 근처(tight leg)
    # → recent_leg≈2.4, k_cap=3 → cap≈7.2 << 20.4. tp−enter1 이 캡에 묶임을 검증.
    head = [_c(100, 100.2, 99.8, 100) for _ in range(6)]
    dip = [_c(95, 95.1, 89.7, 92), _c(92, 96.0, 91.9, 95)]     # deep swing_low=89.7 (proj window 내)
    mid = [_c(100, 100.2, 99.8, 100) for _ in range(19)]
    up = [_c(102, 104.1, 101.9, 104), _c(104, 106.1, 103.9, 106),
          _c(106, 108.1, 105.9, 108), _c(108, 110.1, 107.7, 110, v=300)]
    candles = head + dip + mid + up                            # 6+2+19+4 = 31봉
    reasons = []
    scn = zs._build_impulse(_snap(110.3, candles), "long", "MomentumBurst", trade_style="day",
                            out_scenario_type=zs.ST_IMPULSE_LONG, block_reason=reasons)
    assert scn is not None, reasons
    reward = scn.tp - scn.enter1
    full_range = 110.1 - 89.7                         # ≈20.4 (uncapped 이었으면 이 값)
    recent_leg = 110.1 - 103.9                        # swing_high − origin_low(last 3 봉 최저 = 103.9)
    assert reward < full_range                        # 캡 발동
    assert reward <= 3.0 * recent_leg + 1e-6          # k_cap=3 배수 상한


# ── NaN 볼륨 = RVOL 밴드 우회 차단(safety S3) ───────────────────────────────────
def test_impulse_nan_volume_blocked(monkeypatch):
    # NaN 을 baseline 창(prior_vols = 마지막봉 직전 20봉) 안에 배치 → avg_vol=NaN → 우회 대신 차단.
    exp = [_c(100.2, 102.1, 100.1, 102), _c(102, 104.1, 101.9, 104),
           _c(104, 106.1, 103.9, 106), _c(106, 108.1, 105.9, 108, v=float("nan")),
           _c(108, 110.1, 107.9, 110, v=300)]
    scn, reasons = _build_direct(110.3, _BASE + exp, "long", monkeypatch)
    assert scn is None and "impulse_no_volume_base" in reasons
