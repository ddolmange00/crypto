"""적응형 시간제한 — RUNNER 보유 연장 판정 검증.

핵심 불변식:
- RUNNER(추세정렬 AND favorable_r≥proof AND giveback작음) → native→엔진 cap 연장.
- 추세 미정렬/미입증/giveback 큼(EXHAUSTION) → native(컷). 초단타/역추세 엔진 cap=0 → 연장 금지.
- hold≥cap → 연장 안 함(무한보유 방지). XRP 시나리오(SCALP favorable+추세) → 연장.
"""
from __future__ import annotations

from engine.execute.execution.adaptive_time_stop import evaluate_time_stop_extension


def _ev(engine="Breakdown", native=60, fav=1.0, peak=1.1, aligned=True, hold=60):
    return evaluate_time_stop_extension(
        engine_name=engine, native_max_hold=native, favorable_r=fav,
        max_favorable_r=peak, trend_aligned=aligned, hold_minutes=hold)


def test_runner_extends_scalp_native():
    # XRP 시나리오: SCALP 진입(native 60) + favorable + 추세정렬 + peak 근처 → 연장.
    d = _ev(engine="Breakdown", native=60, fav=1.0, peak=1.1, aligned=True, hold=60)
    assert d.extended and d.runner and d.effective_max_hold == 240
    assert "runner_extend" in d.reason


def test_not_proven_no_extend():
    # favorable_r < proof(0.5) → 입증 안 됨 → native 컷.
    d = _ev(fav=0.3, peak=0.3)
    assert not d.extended and not d.runner and d.effective_max_hold == 60


def test_trend_not_aligned_no_extend():
    d = _ev(fav=1.0, aligned=False)
    assert not d.extended and d.reason == "trend_not_aligned"


def test_trend_unknown_no_extend():
    d = _ev(fav=1.0, aligned=None)
    assert not d.extended  # 추세 미상 → 보수적 연장 안 함


def test_exhaustion_giveback_no_extend():
    # peak 2.0 인데 현재 fav 1.0 → giveback 1.0 > cap(0.5) = 추세 죽음 → 연장 안 함(컷).
    d = _ev(fav=1.0, peak=2.0, aligned=True)
    assert not d.extended and "exhaustion" in d.reason


def test_scalp1m_engine_no_extend():
    # 초단타 Scalp1m cap=0 → 연장 금지(스캘프 edge 보호).
    d = _ev(engine="Scalp1m", native=2, fav=1.0, peak=1.0, aligned=True, hold=2)
    assert not d.extended and "no_extend" in d.reason


def test_counter_trend_engine_no_extend():
    d = _ev(engine="FundingContrarian", native=60, fav=1.0, peak=1.0, aligned=True)
    assert not d.extended


def test_cap_reached_no_further_extend():
    # 이미 cap(240) 도달 → 연장 안 함(무한보유 방지), runner 이지만 컷.
    d = _ev(engine="Breakdown", native=60, fav=1.0, peak=1.0, aligned=True, hold=240)
    assert not d.extended and d.runner and "cap_reached" in d.reason


def test_swing_engine_extends_to_swing_horizon():
    d = _ev(engine="MTFConfluenceSwing", native=60, fav=1.0, peak=1.0, aligned=True, hold=60)
    assert d.extended and d.effective_max_hold == 1440


def test_env_proof_threshold_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_ATS_PROOF_R", "1.5")
    d = _ev(fav=1.0, peak=1.0, aligned=True)  # 1.0 < 1.5 → 미입증
    assert not d.extended


def test_unregistered_engine_no_extend():
    # Codex S2: 미등재 엔진(allowlist 밖)은 default cap 0 → 연장 금지.
    d = _ev(engine="LiquidityGap", native=60, fav=1.0, peak=1.0, aligned=True, hold=60)
    assert not d.extended and "no_extend" in d.reason


def test_unknown_peak_no_extend():
    # Codex S2: max_favorable_r None(재시작/첫tick) → giveback 과소평가 방지 → 연장 보류.
    d = evaluate_time_stop_extension(
        engine_name="Breakdown", native_max_hold=60, favorable_r=1.0,
        max_favorable_r=None, trend_aligned=True, hold_minutes=60)
    assert not d.extended and d.reason == "unknown_peak"


def test_env_engine_cap_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_ATS_CAP_SCALP1M", "30")
    d = _ev(engine="Scalp1m", native=2, fav=1.0, peak=1.0, aligned=True, hold=2)
    assert d.extended and d.effective_max_hold == 30


# ── S4-b: trade_style 이 engine cap 을 horizon 상한(StyleSpec.extend_cap_min)으로 bound ──

def _ev_style(style, engine="Breakdown", native=60, fav=1.0, peak=1.1, aligned=True, hold=60):
    return evaluate_time_stop_extension(
        engine_name=engine, native_max_hold=native, favorable_r=fav,
        max_favorable_r=peak, trend_aligned=aligned, hold_minutes=hold, trade_style=style)


def test_s4b_none_style_backward_compat():
    """trade_style=None → 기존 engine-only(Breakdown cap 240) 연장."""
    d = _ev_style(None, engine="Breakdown", native=60)
    assert d.extended and d.effective_max_hold == 240


def test_w1_scalp_runner_extends_to_engine_cap():
    """W1(2026-07-07): scalp 스타일 RUNNER 도 engine native cap 까지 연장(default ON).
    S4-b style-0 clamp 이 scalp 연장을 *항상 0* 으로 죽여 dead-code 였던 것 봉합 —
    Breakdown(기본 scalp·engine cap 240) + RUNNER → 240 연장."""
    d = _ev_style("scalp", engine="Breakdown", native=60)
    assert d.extended and d.runner and d.effective_max_hold == 240


def test_w1_scalp_runner_extend_flag_off_rollback(monkeypatch):
    """W1 rollback: CRYPTO_SCALP_RUNNER_EXTEND_ENABLED=0 → 기존 style-0 clamp(scalp 연장 0=native 컷)."""
    monkeypatch.setenv("CRYPTO_SCALP_RUNNER_EXTEND_ENABLED", "0")
    d = _ev_style("scalp", engine="Breakdown", native=60)
    assert not d.extended and d.effective_max_hold == 60


def test_w1_true_scalp_engine_still_no_extend():
    """W1: 진짜 초단타 엔진(Scalp1m engine cap=0)은 scalp-runner 연장 허용돼도 engine cap 0 →
    연장 금지 유지(초단타 edge 보존 — style-0 우회가 engine cap 을 넘지 않음)."""
    d = _ev_style("scalp", engine="Scalp1m", native=2, hold=2)
    assert not d.extended and d.effective_max_hold == 2


def test_s4b_day_style_caps_high_engine():
    """day(extend_cap 240) → 고cap 엔진(Day15m 1440)도 240 으로 bound."""
    d = _ev_style("day", engine="Day15m", native=60)
    assert d.extended and d.effective_max_hold == 240  # min(1440, 240)


def test_s4b_swing_style_allows_full_engine_cap():
    """swing(extend_cap 1440) → 엔진 cap(MTFConfluenceSwing 1440) 그대로."""
    d = _ev_style("swing", engine="MTFConfluenceSwing", native=60)
    assert d.extended and d.effective_max_hold == 1440
