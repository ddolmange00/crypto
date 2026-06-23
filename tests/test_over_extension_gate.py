"""over_extension_gate 2-factor veto 테스트 — 핵심: 확장됐어도 flow 강하면 추세시작(차단 X),
flow 다이버전스면 끝자락(차단). 주인님 우려("FOMO 막다가 추세시작 놓침") 직접 검증.

순수 함수(geometry/flow/evaluate)만 단위검증 — snapshot 추출은 fail-soft wrapper(별도)."""
from __future__ import annotations

from engine.execute.execution import over_extension_gate as g


def _flow(side, cvd, oi, rvol, tfi, htf):
    return g.compute_flow_confirm(side=side, cvd_slope=cvd, oi_signed_side=oi,
                                  rvol=rvol, tfi_side=tfi, htf_aligned=htf)


# ── flow_confirm strong AND 로직 ─────────────────────────────────────────────
def test_flow_strong_requires_cvd_tfi_rvol(monkeypatch):
    # Codex S2: strong = CVD AND TFI AND RVOL(독립 3패밀리). OI 는 circular 라 strict AND 제외.
    _, _, strong = _flow("long", cvd=10.0, oi="long", rvol=2.5, tfi="long", htf=True)
    assert strong is True
    # OI 없어도 strong (OI 는 더이상 필수 아님)
    _, _, strong_no_oi = _flow("long", cvd=10.0, oi=None, rvol=2.5, tfi="long", htf=True)
    assert strong_no_oi is True
    # RVOL<2 → not strong
    _, _, strong2 = _flow("long", cvd=10.0, oi="long", rvol=1.5, tfi="long", htf=True)
    assert strong2 is False
    # CVD diverging → not strong
    _, _, strong3 = _flow("long", cvd=-10.0, oi="long", rvol=2.5, tfi="long", htf=True)
    assert strong3 is False
    # TFI 없으면 → not strong (book leg 누락)
    _, _, strong4 = _flow("long", cvd=10.0, oi="long", rvol=2.5, tfi=None, htf=True)
    assert strong4 is False


def test_flow_confirm_sign_directional():
    # long: CVD up = +, short: CVD up(같은 부호) = - (반대편)
    fc_long, _, _ = _flow("long", cvd=5.0, oi=None, rvol=None, tfi=None, htf=None)
    fc_short, _, _ = _flow("short", cvd=5.0, oi=None, rvol=None, tfi=None, htf=None)
    assert fc_long > 0 and fc_short < 0


# ── geometry direction-aware ─────────────────────────────────────────────────
def test_geometry_directionaware_long_up():
    # long: 현재가가 VWAP 위로 3 ATR = 과확장(위로). short 였으면 0.
    ext_l, comps_l, hc_l = g.compute_geometry_extension(
        side="long", entry=103.0, vwap=100.0, atr=1.0, atr_pct=0.01,
        move_6bar_atr=3.0, consec=4, consec_up=True, rsi=70.0)
    ext_s, comps_s, hc_s = g.compute_geometry_extension(
        side="short", entry=103.0, vwap=100.0, atr=1.0, atr_pct=0.01,
        move_6bar_atr=3.0, consec=4, consec_up=True, rsi=70.0)
    assert ext_l > ext_s  # 위로 늘어난 건 long 에게만 과확장
    assert hc_l is True    # vwap_atr_dist 3>=2.5 → hardcap


def test_geometry_consec_direction_aware():
    # Codex S2: 5연속 *상승*봉 → long 만 consec 카운트, short 는 0.
    _, comps_l, hc_l = g.compute_geometry_extension(
        side="long", entry=100.0, vwap=None, atr=1.0, atr_pct=0.01,
        move_6bar_atr=None, consec=5, consec_up=True, rsi=None)
    _, comps_s, hc_s = g.compute_geometry_extension(
        side="short", entry=100.0, vwap=None, atr=1.0, atr_pct=0.01,
        move_6bar_atr=None, consec=5, consec_up=True, rsi=None)
    assert comps_l.get("consec") == 1.0 and hc_l is True
    assert comps_s.get("consec") == 0.0 and hc_s is False  # 상승봉은 숏에 과확장 아님


def test_geometry_atr_floor_suppresses_vwap_dist():
    # atr_pct < floor(0.0015) → vwap_atr_dist 컴포넌트 미산입(스퀴즈 σ붕괴 오탐 차단)
    ext, comps, _ = g.compute_geometry_extension(
        side="long", entry=103.0, vwap=100.0, atr=1.0, atr_pct=0.0005,
        move_6bar_atr=None, consec=0, rsi=None)
    assert "vwap_atr_dist" not in comps


def test_geometry_rsi_veto_only_when_extended_and_nontrend():
    # RSI>=85 인데 강추세(trend_regime=True) → veto 면제(0.5, hardcap X). 밴드=vwap.py 포맷 "above_2σ".
    _, comps_t, hc_t = g.compute_geometry_extension(
        side="long", entry=100.0, vwap=99.0, atr=1.0, atr_pct=0.01,
        move_6bar_atr=None, consec=0, rsi=90.0, position_band="above_2σ", trend_regime=True)
    assert comps_t.get("rsi_extreme") == 0.5 and hc_t is False
    # non-trend + above_2σ → veto 발동(1.0, hardcap)
    _, comps_n, hc_n = g.compute_geometry_extension(
        side="long", entry=100.0, vwap=99.0, atr=1.0, atr_pct=0.01,
        move_6bar_atr=None, consec=0, rsi=90.0, position_band="above_2σ", trend_regime=False)
    assert comps_n.get("rsi_extreme") == 1.0 and hc_n is True


# ── 2-factor decision (핵심) ─────────────────────────────────────────────────
def _decide(ext, hardcap, flow, strong, monkeypatch=None):
    return g.evaluate_over_extension(
        side="long", ext_score=ext, ext_components={}, hardcap=hardcap,
        flow_confirm=flow, flow_components={}, flow_strong=strong)


def test_low_ext_passes():
    v = _decide(0.3, False, 0.0, False)
    assert v.action == "pass" and v.size_mult == 1.0


def test_extended_with_strong_flow_NOT_blocked(monkeypatch):
    # ★ 주인님 핵심: 확장(ext≥0.80) + flow STRONG = 진짜 추세시작 → queue_pullback (하드블록 X)
    monkeypatch.delenv("CRYPTO_OVER_EXT_SIZE_DOWN_MULT", raising=False)
    v = _decide(0.9, True, 0.8, True)
    assert v.action == "queue_pullback" and v.action != "block"
    assert v.size_mult < 1.0


def test_extended_with_diverging_flow_blocked():
    # ★ 확장 + flow 다이버전스(strong=False) = FOMO 끝자락 → block
    v = _decide(0.9, True, -0.6, False)
    assert v.action == "block"


def test_hardcap_forces_extended_branch_even_low_ext():
    # Codex S2 #1: ext_score 낮아도 hardcap=True 면 *확장* 분기 강제(과거 ext<mid 면 hardcap 무시 버그).
    v = _decide(0.25, True, -0.5, False)   # low ext but hardcap + diverging flow
    assert v.action == "block"
    # hardcap + 강한 flow → block 아니라 queue_pullback
    v2 = _decide(0.25, True, 0.8, True)
    assert v2.action == "queue_pullback"


def test_mid_ext_weak_flow_sizedown():
    v = _decide(0.65, False, 0.0, False)
    assert v.action == "size_down" and v.size_mult < 1.0


def test_mid_ext_strong_flow_passes():
    v = _decide(0.65, False, 0.6, True)
    assert v.action == "pass"


def test_thresholds_env_invalid_recovers(monkeypatch):
    # 역순 임계(block<mid) → default 복구
    monkeypatch.setenv("CRYPTO_OVER_EXT_EXT_BLOCK", "0.3")
    monkeypatch.setenv("CRYPTO_OVER_EXT_EXT_MID", "0.7")
    b, m, fs, mult = g._thresholds()
    assert b >= m  # 복구됨


def test_disabled_by_default():
    # R9(2026-06-23): mode 폐기 + is_enabled default OFF(데이터-반증 비활성무기). opt-in 만 veto.
    import os
    os.environ.pop("CRYPTO_OVER_EXTENSION_GATE_ENABLED", None)
    assert g.is_enabled() is False
    os.environ["CRYPTO_OVER_EXTENSION_GATE_ENABLED"] = "1"
    try:
        assert g.is_enabled() is True
    finally:
        os.environ.pop("CRYPTO_OVER_EXTENSION_GATE_ENABLED", None)


def test_evaluate_from_signal_failsoft_on_garbage():
    from types import SimpleNamespace
    # 캔들 부족 → None (fail-soft, raise X)
    sig = SimpleNamespace(side="long", entry_price=100.0)
    snap = SimpleNamespace(candles_1m=[], candles_15m=[], microstructure={})
    assert g.evaluate_from_signal(sig, snap) is None
