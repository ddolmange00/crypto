"""TRADING_STRATEGY_SYSTEM_DESIGN §5·§7 — 매물대 순수(VPVR v2 노드 반등, side-symmetric).

대표님 "매물대로 지지·손절 구간 정하기": VPVR v2 HVN(지지/저항) 반등 진입 · SL=지지 HVN 하위 LVN 뒤/너머 ·
TP=반대 HVN/POC. D자형(균형=레인지) 게이트로 추세장 배제 · confirm=retest_reclaim(rejection) · default OFF.
"""
import types

import trade.strategy.scenario.zone_scenario as zs
from trade.observe.regime.trend_phase import PHASE_MARKUP, TrendPhaseState


def _c(h, l, v):
    return types.SimpleNamespace(high=float(h), low=float(l), close=(h + l) / 2,
                                 volume=float(v), timestamp=0)


# 균형 D자형: 넓은 캔들로 볼륨 분산(central POC ~104, wide VA) + 지지 shelf ~102 (POC-centrality 통과)
_DSHAPE = ([_c(108, 102, 300) for _ in range(30)]
           + [_c(106, 104, 500) for _ in range(20)]
           + [_c(103, 101, 400) for _ in range(22)])
# bimodal(두 극단 클러스터 + hollow 중앙): VA-width 는 넓지만 POC 편향 → D자형 아님(F4 배제 대상)
_BIMODAL = ([_c(100.4, 99.6, 500) for _ in range(40)]
            + [_c(105.3, 104.7, 30) for _ in range(10)]
            + [_c(110.4, 109.6, 400) for _ in range(30)])


def _snap(mark, tp_state=None, candles=None):
    return types.SimpleNamespace(symbol="BTCUSDT", mark_price=float(mark),
                                 candles_15m=(candles if candles is not None else _DSHAPE),
                                 trend_phase=tp_state, density=0)


def _patch(monkeypatch, atr=1.0):
    srmap = types.SimpleNamespace(by_tf={"15m": types.SimpleNamespace(atr=float(atr))})
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: srmap)
    monkeypatch.setenv("CRYPTO_ARCHETYPE_VPVR_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)


# ── long: 지지 HVN 반등 (dispatcher 경유) ────────────────────────────────────────
def test_vpvr_long_routing(monkeypatch):
    _patch(monkeypatch)
    scn = zs.build_zone_scenario(_snap(104.0), "long", "VWAPReclaim",
                                 decision_id="v1", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == zs.ST_VPVR_BOUNCE_LONG
    assert scn.structural_sl < scn.enter1 < scn.tp        # 불변식
    assert scn.enter1 < 104.0                             # 지지로 반등 대기(mark 아래)
    assert scn.structural_sl < scn.enter1                 # SL=지지 너머(손절 구간)
    # TP §7 = POC 우선(평균회귀) → 현실적 RR(far shelf 부풀림 아님, F3 봉합)
    assert (scn.tp - scn.enter1) / (scn.enter1 - scn.structural_sl) < 5.0
    assert scn.confirm_mode == "retest_reclaim"
    assert scn.observe_family == "vpvr_bounce"
    assert scn.entry_mode == "limit"


# ── short: 저항 HVN 반등 미러 ───────────────────────────────────────────────────
def test_vpvr_short_routing(monkeypatch):
    _patch(monkeypatch)
    scn = zs.build_zone_scenario(_snap(103.0), "short", "KeltnerRSI",
                                 decision_id="v2", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == zs.ST_VPVR_BOUNCE_SHORT
    assert scn.tp < scn.enter1 < scn.structural_sl        # 미러 불변식
    assert scn.enter1 > 103.0                             # 저항으로 반등 대기(mark 위)


# ── F4 봉합: bimodal(VA 넓지만 POC 편향)은 D자형 아님 → 배제(MR 폴백) ───────────────
def test_vpvr_bimodal_rejected(monkeypatch):
    scn, reasons = _direct(101.0, "long", monkeypatch, candles=_BIMODAL)
    assert scn is None and "vpvr_not_dshape" in reasons


def _direct(mark, side, monkeypatch, tp_state=None, candles=None):
    _patch(monkeypatch)
    reasons = []
    st = zs.ST_VPVR_BOUNCE_LONG if side == "long" else zs.ST_VPVR_BOUNCE_SHORT
    scn = zs._build_vpvr_pure(_snap(mark, tp_state, candles), side, "VWAPReclaim",
                              trade_style="day", out_scenario_type=st, block_reason=reasons)
    return scn, reasons


# ── D자형 게이트: 강추세(markup)면 배제 ─────────────────────────────────────────
def test_vpvr_trend_phase_excluded(monkeypatch):
    tp = TrendPhaseState(phase=PHASE_MARKUP, phase_bias=0.5, confidence=0.6,
                         direction="up", adx=30.0, hurst=0.6, is_exhaustion=False)
    scn, reasons = _direct(104.0, "long", monkeypatch, tp_state=tp)
    assert scn is None and "vpvr_not_dshape" in reasons


# ── 지지 HVN 부재(mark 가 모든 HVN 아래) → vpvr_no_support ────────────────────────
def test_vpvr_no_support_below_mark(monkeypatch):
    scn, reasons = _direct(99.0, "long", monkeypatch)   # mark 99 < 모든 HVN(~101,102,104)
    assert scn is None and "vpvr_no_support" in reasons


# ── default OFF ─────────────────────────────────────────────────────────────────
def test_vpvr_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_ARCHETYPE_VPVR_ENABLED", raising=False)
    assert zs._archetype_vpvr_enabled() is False


# ── D자형 게이트 helper: 균형=True · bimodal/강추세=False ─────────────────────────
def test_vpvr_dshape_helper():
    from trade.observe.analysis.volume_profile import compute_volume_profile_v2
    vp = compute_volume_profile_v2(_DSHAPE, buckets=240)
    assert zs._vpvr_is_dshape(vp, _snap(104.0)) is True           # 균형 = D자형
    vpb = compute_volume_profile_v2(_BIMODAL, buckets=240)
    assert zs._vpvr_is_dshape(vpb, _snap(101.0, candles=_BIMODAL)) is False   # bimodal = 배제(F4)
    tp = TrendPhaseState(phase=PHASE_MARKUP, phase_bias=0.5, confidence=0.6,
                         direction="up", adx=30.0, hurst=0.6, is_exhaustion=False)
    assert zs._vpvr_is_dshape(vp, _snap(104.0, tp)) is False      # 강추세 = 배제
