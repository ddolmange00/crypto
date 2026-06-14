"""IMP-254: regime 기반 방향대칭 품질 게이트 (자연흐름 untangle Step 1).

추세추종 엔진 + 레짐정렬 신호는 favorability(롱=score / 숏=100−score)로 품질 측정 →
하락장 숏이 long-bias score 때문에 죽는 구조적 차단 교정. 역추세/contrarian/regime미상은
legacy(현행 score) 유지(무회귀). classify_regime_cell 을 mock 해 게이트 로직만 격리 검증.
"""
from __future__ import annotations

import inspect

import engine.regime.regime_cell as rc
from engine.execution.regime_side_gate import (
    evaluate_regime_side,
    regime_side_gate_enabled,
)

_CUTOFF = 50.0


class _Sig:
    def __init__(self, side, engine_name, score, symbol="BTCUSDT"):
        self.side = side
        self.engine_name = engine_name
        self.analysis_score = score
        self.symbol = symbol


class _Snap:
    candles_1h = ()


class _ZoneSig:
    """Phase 1-2: zone scenario fire 신호 — engine_name=ZoneScenario, 원엔진은 source_engine."""
    def __init__(self, side, source_engine, score=55, symbol="BTCUSDT"):
        self.side = side
        self.engine_name = "ZoneScenario"
        self.source_engine = source_engine
        self.sl_basis = "zone_scenario"
        self.analysis_score = score
        self.symbol = symbol


def _mock_trend(monkeypatch, cell):
    monkeypatch.setattr(rc, "classify_regime_cell", lambda snap: (cell, "mock"))


# 1. down_trend + 추세숏 + 낮은 long-bias score → 신규: 적격 (favorability 100−15=85)
def test_downtrend_trend_short_eligible(monkeypatch):
    _mock_trend(monkeypatch, "down_trend")
    r = evaluate_regime_side(_Sig("short", "Breakdown", 15), _Snap(), cutoff=_CUTOFF)
    assert r.eligible and r.reason == "ok"
    assert r.effective_score == 85.0  # 100 − 15


# 2. up_trend + 추세롱 → 적격
def test_uptrend_trend_long_eligible(monkeypatch):
    _mock_trend(monkeypatch, "up_trend")
    r = evaluate_regime_side(_Sig("long", "TrendPullback", 55), _Snap(), cutoff=_CUTOFF)
    assert r.eligible and r.effective_score == 55.0


# 3. down_trend + 추세롱(레짐 반대) → side_permission_blocked
def test_downtrend_trend_long_side_blocked(monkeypatch):
    _mock_trend(monkeypatch, "down_trend")
    r = evaluate_regime_side(_Sig("long", "TrendPullback", 70), _Snap(), cutoff=_CUTOFF)
    assert not r.eligible and r.reason == "side_permission_blocked"


# 4. up_trend + 추세숏(레짐 반대) → side_permission_blocked
def test_uptrend_trend_short_side_blocked(monkeypatch):
    _mock_trend(monkeypatch, "up_trend")
    r = evaluate_regime_side(_Sig("short", "Breakdown", 15), _Snap(), cutoff=_CUTOFF)
    assert r.reason == "side_permission_blocked"


# 5. contrarian 엔진(역추세) → legacy 경로 (raw score 유지) → 무회귀 (가장 중요)
def test_contrarian_short_uptrend_legacy_no_regression(monkeypatch):
    _mock_trend(monkeypatch, "up_trend")
    r = evaluate_regime_side(_Sig("short", "FundingContrarian", 60), _Snap(), cutoff=_CUTOFF)
    assert r.polarity == "legacy"
    assert r.effective_score == 60.0  # raw 유지 (100−score 반전 안 함)
    assert r.eligible  # 60 ≥ 50 → 현행대로 통과


# 6. flat/chop + 추세숏 → 반대 아님 → favorability (100−20=80)
def test_flat_trend_short_favorability(monkeypatch):
    _mock_trend(monkeypatch, "flat_chop")
    r = evaluate_regime_side(_Sig("short", "Breakdown", 20), _Snap(), cutoff=_CUTOFF)
    assert r.effective_score == 80.0 and r.eligible


# 7. regime 미상 → 추세추종이어도 legacy(raw) 폴백
def test_regime_unknown_falls_back_legacy(monkeypatch):
    _mock_trend(monkeypatch, "unknown")
    r = evaluate_regime_side(_Sig("short", "Breakdown", 15), _Snap(), cutoff=_CUTOFF)
    assert r.trend is None and r.effective_score == 15.0 and not r.eligible


# 8. snapshot None → legacy 폴백 (안전)
def test_snapshot_none_legacy(monkeypatch):
    r = evaluate_regime_side(_Sig("short", "Breakdown", 15), None, cutoff=_CUTOFF)
    assert r.effective_score == 15.0 and not r.eligible


# 9. flag default ON (정합성 수정) / 명시 OFF 롤백
def test_flag_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_REGIME_SIDE_GATE_ENABLED", raising=False)
    assert regime_side_gate_enabled() is True
    monkeypatch.setenv("CRYPTO_REGIME_SIDE_GATE_ENABLED", "0")
    assert regime_side_gate_enabled() is False


# 10. executor 배선 검증 — regime_side_gate 가 grade gate 앞에서 호출되고 effective_score 사용
#     (R2-B 2026-06-13: gate 가 _apply_regime_side_gate 로 추출됨 — 호출 배선 + 메서드 내부로 검증).
def test_executor_wires_regime_side_before_grade():
    from engine.execution import executor as _ex
    src = inspect.getsource(_ex.Executor._execute_signal_locked)
    # R2-B: regime_side gate 호출이 grade 앞에 배선되고 effective gate_score 를 grade 로 전달
    assert "_apply_regime_side_gate" in src
    assert "_gate_score" in src
    assert "int(round(_gate_score))" in src   # classify_grade 가 raw 아닌 effective score 받음
    assert '"block_layer": "setup_quality"' in src   # setup_quality 는 아직 인라인
    # gate 내부 로직은 추출 메서드에 보존(side_permission_blocked + regime_side block_layer)
    gate_src = inspect.getsource(_ex.Executor._apply_regime_side_gate)
    assert "side_permission_blocked" in gate_src
    assert '"block_layer": "regime_side"' in gate_src


# ── Phase 1-2 (2026-06-14): zone scenario 는 원엔진(source_engine) polarity 로 판정 ──

# 11. zone 진입이라도 원엔진이 추세추종+역추세면 차단 (engine_name=ZoneScenario 우회 봉합)
def test_zone_trend_following_counter_blocked(monkeypatch):
    _mock_trend(monkeypatch, "up_trend")
    r = evaluate_regime_side(_ZoneSig("short", "Breakdown", 55), _Snap(), cutoff=_CUTOFF)
    assert not r.eligible and r.reason == "side_permission_blocked"
    assert r.polarity == "trend_following"  # 원엔진(Breakdown)으로 판정됨


# 12. zone 정렬 진입은 placeholder score(55) favorability 변환 skip → 거짓차단 방지
def test_zone_aligned_no_favorability_distortion(monkeypatch):
    _mock_trend(monkeypatch, "down_trend")
    r = evaluate_regime_side(_ZoneSig("short", "Breakdown", 55), _Snap(), cutoff=_CUTOFF)
    assert r.eligible and r.reason == "ok"
    assert r.effective_score == 55.0  # 100−55=45 변환 안 함(변환했으면 45<50 차단=회귀)


# 13. zone 진입 원엔진이 반등/역추세(SupportDip)면 legacy=무차단 (반등보존, 블루프린트 정합)
def test_zone_reversal_engine_preserved(monkeypatch):
    _mock_trend(monkeypatch, "down_trend")
    r = evaluate_regime_side(_ZoneSig("long", "SupportDipLong", 55), _Snap(), cutoff=_CUTOFF)
    assert r.polarity == "legacy"
    assert r.eligible  # down_trend 롱이라도 반등엔진 → 차단 안 함(반등보존)


# 14. 회귀: source_engine 없는 일반 신호는 engine_name 으로 판정 (기존 favorability 그대로)
def test_non_zone_unchanged_when_source_engine_empty(monkeypatch):
    _mock_trend(monkeypatch, "down_trend")
    r = evaluate_regime_side(_Sig("short", "Breakdown", 15), _Snap(), cutoff=_CUTOFF)
    assert r.effective_score == 85.0 and r.eligible  # favorability 100−15=85 유지


# 15. cov: is_zone 의 sl_basis-단독 arm(engine_name≠ZoneScenario·source_engine 빈값) — 정렬 zone favorability skip
def test_is_zone_via_sl_basis_only_branch(monkeypatch):
    _mock_trend(monkeypatch, "down_trend")

    class _S:
        side = "short"
        engine_name = "Breakdown"     # ≠ ZoneScenario
        source_engine = ""            # → eng=Breakdown(trend_following)
        sl_basis = "zone_scenario"    # → is_zone True (sl_basis arm)
        analysis_score = 55
        symbol = "BTCUSDT"

    r = evaluate_regime_side(_S(), _Snap(), cutoff=_CUTOFF)
    # down_trend short=정렬, is_zone → favorability(100−55=45) skip → eff=raw 55 통과
    assert r.eligible and r.effective_score == 55.0
