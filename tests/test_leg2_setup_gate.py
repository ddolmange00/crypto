"""TRADING_STRATEGY_SYSTEM_DESIGN §8 — SetupValidityGate (Path A ENTER_2 leg2 셋업 재판정).

feedback_scale_in_conditional_not_martingale: 2차 진입(leg2) 체결 前 셋업 유효성 재판정(4H MSS flip +
구조 무효화선 종가이탈) → 무효면 add 보류(leg1 유지, churn 0). SSOT=invalidated_by_scenario(manage 층 동일
소스). fail-open(데이터 부족→차단 안 함). default OFF.
"""
import types

import trade.strategy.scenario.queue as q


def _c(close):
    return types.SimpleNamespace(close=float(close), high=float(close),
                                 low=float(close), open=float(close), volume=1.0)


def _snap(c15_close):
    # candles_4h=None → MSS None(무flip) → close_accept(구조선 이탈) 경로만 격리 검증
    return types.SimpleNamespace(candles_4h=None, candles_15m=[_c(c15_close)])


# ── default OFF ─────────────────────────────────────────────────────────────────
def test_leg2_setup_gate_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_LEG2_SETUP_VALIDITY_ENABLED", raising=False)
    assert q._leg2_setup_gate_enabled() is False


# ── long: 종가가 구조 무효화선(structural_sl) 아래 이탈 → 무효(add 보류) ────────────
def test_leg2_long_close_below_sl_invalid():
    rec = {"side": "long", "scenario_type": "", "structural_sl": 100.0, "symbol": "BTCUSDT"}
    assert q._leg2_setup_still_valid(rec, _snap(99.0), 99.0) is not None    # 종가 100 아래 = support_lost
    assert q._leg2_setup_still_valid(rec, _snap(101.0), 101.0) is None      # SL 안쪽 = 유효


# ── short 미러: 종가가 구조선 위 이탈 → 무효 ──────────────────────────────────────
def test_leg2_short_close_above_sl_invalid():
    rec = {"side": "short", "scenario_type": "", "structural_sl": 100.0, "symbol": "ETHUSDT"}
    assert q._leg2_setup_still_valid(rec, _snap(101.0), 101.0) is not None  # 종가 100 위 = resistance_lost
    assert q._leg2_setup_still_valid(rec, _snap(99.0), 99.0) is None        # SL 안쪽 = 유효


# ── fail-CLOSED: 확인 불가(snapshot/mark 없음) → hold(anti-martingale, quant Claim4) ─────
def test_leg2_gate_fail_closed():
    rec = {"side": "long", "scenario_type": "", "structural_sl": 100.0}
    assert q._leg2_setup_still_valid(rec, None, 99.0) == "setup_unconfirmed"   # snapshot 없음 → 보류
    assert q._leg2_setup_still_valid(rec, _snap(99.0), None) == "setup_unconfirmed"  # mark 없음 → 보류


# ── wick-only 이탈은 종가 회복 시 무효 아님(require_closed_close, 조기컷 방지) ───────
def test_leg2_wick_only_not_invalid():
    # 종가(candles_15m[-1].close)=101 로 SL(100) 안쪽 회복 → mark 가 순간 99 여도 보류 안 함
    rec = {"side": "long", "scenario_type": "", "structural_sl": 100.0}
    assert q._leg2_setup_still_valid(rec, _snap(101.0), 99.0) is None


# ── §8 vol 항(item 3) — vol_expansion_from_snapshot 순수 헬퍼 ─────────────────────
from trade.observe.analysis.position_thesis import vol_expansion_from_snapshot as _ve  # noqa: E402


def _snap_vol(c15_close, cur_vol, prior_vol, n_prior=20):
    def _cv(v):
        return types.SimpleNamespace(close=float(c15_close), high=float(c15_close),
                                     low=float(c15_close), open=float(c15_close), volume=float(v))
    return types.SimpleNamespace(
        candles_4h=None, candles_15m=[_cv(prior_vol) for _ in range(n_prior)] + [_cv(cur_vol)])


def test_vol_expansion_true_false_none():
    assert _ve(_snap_vol(100.0, cur_vol=3.0, prior_vol=1.0), mult=1.5) is True   # 3 ≥ 1×1.5
    assert _ve(_snap_vol(100.0, cur_vol=1.0, prior_vol=1.0), mult=1.5) is False  # 1 < 1.5
    assert _ve(_snap_vol(100.0, cur_vol=3.0, prior_vol=1.0), mult=0.0) is None   # mult≤0 = 유보
    assert _ve(_snap_vol(100.0, cur_vol=3.0, prior_vol=0.0), mult=1.5) is None   # avg 0 = 유보
    # 표본부족(<2 봉) → 유보
    assert _ve(types.SimpleNamespace(candles_15m=[_snap_vol(100, 1, 1).candles_15m[0]]), 1.5) is None
    assert _ve(types.SimpleNamespace(candles_15m=[]), 1.5) is None
    # NaN 거래량 → 유보(<=0 가드 통과 방지, quant S3)
    assert _ve(_snap_vol(100.0, cur_vol=float("nan"), prior_vol=1.0), mult=1.5) is None
    assert _ve(_snap_vol(100.0, cur_vol=3.0, prior_vol=float("nan")), mult=1.5) is None


# ── Path A 게이트에 vol 항 composed — env default 0 = no-op(풀백 과차단 방지) ────────
def test_leg2_gate_vol_noop_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_LEG2_VOL_EXPAND_MULT", raising=False)
    rec = {"side": "long", "scenario_type": "", "structural_sl": 100.0, "symbol": "BTCUSDT"}
    # 구조 유효(종가 101 > SL 100) + 저변동 → vol 항 OFF 라 hold 없음
    assert q._leg2_setup_still_valid(rec, _snap_vol(101.0, cur_vol=0.1, prior_vol=1.0), 101.0) is None


def test_leg2_gate_vol_holds_when_enabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_LEG2_VOL_EXPAND_MULT", "1.5")
    rec = {"side": "long", "scenario_type": "", "structural_sl": 100.0, "symbol": "BTCUSDT"}
    # 구조 유효 + 확신 저변동(cur 0.1 « avg 1×1.5) → vol_insufficient hold
    assert q._leg2_setup_still_valid(
        rec, _snap_vol(101.0, cur_vol=0.1, prior_vol=1.0), 101.0) == "vol_insufficient"
    # 구조 유효 + vol 확장(cur 3 ≥ 1.5) → 유효(hold 없음)
    assert q._leg2_setup_still_valid(
        rec, _snap_vol(101.0, cur_vol=3.0, prior_vol=1.0), 101.0) is None


def test_leg2_gate_structural_breach_priority_over_vol(monkeypatch):
    # 구조 무효(종가 99 < SL 100) 이면 vol 항 도달 전에 구조 사유 우선 반환
    monkeypatch.setenv("CRYPTO_LEG2_VOL_EXPAND_MULT", "1.5")
    rec = {"side": "long", "scenario_type": "", "structural_sl": 100.0, "symbol": "BTCUSDT"}
    r = q._leg2_setup_still_valid(rec, _snap_vol(99.0, cur_vol=3.0, prior_vol=1.0), 99.0)
    assert r is not None and r != "vol_insufficient"
