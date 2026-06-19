"""IMP-255: setup_quality 독립 게이트 (자연흐름 untangle Step 2).

독립 게이트: cond_sat(EngineProfile 검증조건 동일가중, side-neutral) ≥ cond_min AND rr ≥ rr_min.
가중치 합성 0(직관 트랩 회피). 검증 프로필 보유 엔진만 적용, 그 외 legacy(무회귀).
"""
from __future__ import annotations

import inspect

import engine.execute.execution.setup_quality_gate as sq
from engine.execute.execution.setup_quality_gate import (
    compute_rr,
    evaluate_setup_quality,
    has_verified_profile,
    setup_quality_gate_enabled,
)


class _Sig:
    def __init__(self, side, engine_name, entry, sl, tp1, score=20, symbol="BTCUSDT"):
        self.side = side
        self.engine_name = engine_name
        self.entry_price = entry
        self.stop_loss = sl
        self.take_profit_1 = tp1
        self.analysis_score = score
        self.symbol = symbol


class _Snap:
    candles_1h = ()
    candles_15m = ()


def test_compute_rr_long():
    # entry100 sl98(risk2) tp1 104(reward4) → rr 2.0
    assert compute_rr(_Sig("long", "Breakdown", 100, 98, 104)) == 2.0


def test_compute_rr_short():
    # short entry100 sl102(risk2) tp1 96(reward4) → rr 2.0
    assert compute_rr(_Sig("short", "Breakdown", 100, 102, 96)) == 2.0


def test_compute_rr_inverted_zero():
    assert compute_rr(_Sig("long", "Breakdown", 100, 101, 104)) == 0.0  # sl>entry


def test_has_verified_profile():
    assert has_verified_profile("Breakdown") is True
    # IMP-267 (심화 배치5): CrowdedSqueeze 전용 프리미티브로 legacy 탈출 → verified
    assert has_verified_profile("CrowdedSqueeze") is True
    assert has_verified_profile("") is False


def test_has_verified_profile_step2_deepening():
    """IMP-258: Step 2 심화 — 검증 프로필 확장(전부 evaluate() re-read 근거)."""
    for eng in (
        "VolatilityContraction", "FibonacciPullback", "VWAPReclaim", "FundingFlow",
        "DonchianVolumeBreakout", "SessionRangeBreakout", "CVDDivergence", "Scalp1mAlma",
        "FundingContrarian", "LongShortRatioExtreme", "FearGreedExtreme", "ElliottWave",
        # IMP-263 (심화 배치5): engine-emitted spring-bar 프리미티브로 legacy 탈출
        "WyckoffSpring", "WyckoffUTAD",
        # IMP-264 (심화 배치5): MR-band 프리미티브로 legacy 탈출
        "KeltnerRSI",
        # IMP-265 (심화 배치5): swing-failure 프리미티브로 legacy 탈출(死 RSI 필터 제거 포함)
        "HTFSwingFailure",
        # IMP-266 (심화 배치5): liquidation 프리미티브로 legacy 탈출
        "LiquidationRecover",
        # IMP-267 (심화 배치5): crowded-squeeze 프리미티브로 legacy 탈출
        "CrowdedSqueeze",
        # IMP-268 (심화 배치5): FVG gap + OBI 중앙 프리미티브로 legacy 탈출
        # ⚠️ 런타임 engine_name="FVGSignal"(fvg_signal.py:347 실측) — 프로필 키도 FVGSignal
        "FVGSignal", "LiquidityGap",
    ):
        assert has_verified_profile(eng) is True, eng
    # "FVG" 는 코드에 없는 이름(엔진은 engine_name="FVGSignal") → 미등록이 정상(잘못된 키 방지).
    assert has_verified_profile("FVG") is False
    # 배치5 완료 — generic-추출 불가 legacy 0종(전 엔진 profiled 또는 generic 커버).
    assert has_verified_profile("NoSuchEngine") is False


def test_eval_passes_good(monkeypatch):
    monkeypatch.setattr(sq, "condition_satisfaction", lambda s, sn: 0.8)
    r = evaluate_setup_quality(_Sig("short", "Breakdown", 100, 102, 96), _Snap())
    assert r.passes and r.reason == "ok" and r.cond_sat == 0.8 and r.rr == 2.0


def test_eval_rr_too_low(monkeypatch):
    monkeypatch.setattr(sq, "condition_satisfaction", lambda s, sn: 0.9)
    # entry100 sl98(risk2) tp1 101(reward1) → rr 0.5 < 1.0
    r = evaluate_setup_quality(_Sig("long", "Breakdown", 100, 98, 101), _Snap())
    assert not r.passes and r.reason == "rr_too_low"


def test_eval_cond_blocked(monkeypatch):
    monkeypatch.setattr(sq, "condition_satisfaction", lambda s, sn: 0.3)
    r = evaluate_setup_quality(_Sig("long", "Breakdown", 100, 98, 104), _Snap())
    assert not r.passes and r.reason == "setup_quality_blocked" and r.cond_sat == 0.3


def test_flag_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_SETUP_QUALITY_GATE_ENABLED", raising=False)
    assert setup_quality_gate_enabled() is True
    monkeypatch.setenv("CRYPTO_SETUP_QUALITY_GATE_ENABLED", "0")
    assert setup_quality_gate_enabled() is False


def test_executor_wires_setup_quality():
    # R2-B (2026-06-13): setup_quality gate 가 _apply_setup_quality_gate 로 추출 — 호출 배선 + 메서드 내부 검증.
    from engine.execute.execution import executor as ex
    helper_src = inspect.getsource(ex.Executor._build_initial_entry_gate_stages)
    runner_src = inspect.getsource(ex.Executor._run_initial_entry_gates)
    execute_src = inspect.getsource(ex.Executor._execute_signal_locked)
    assert "_apply_setup_quality_gate" in helper_src              # 호출 배선
    assert "state.q_cutoff = q_cutoff" in helper_src
    assert "_build_initial_entry_gate_stages" in runner_src
    assert "entry_score_min=int(round(state.q_cutoff))" in runner_src  # q_cutoff downstream 사용
    gate_src = inspect.getsource(ex.Executor._apply_setup_quality_gate)
    assert '"block_layer": "setup_quality_v2"' in gate_src
