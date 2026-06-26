"""tests/test_zone_aux_gates.py — zone fire-time 보조게이트(alt/micro/adx) 종류별 거동 고정.

[방향 재설계 2026-06-15, 도리#1/#6 + S4b score-ensemble 2026-06-26] 핀:
- 품질/추세강도(adx·alt liquidity/rvol/score/grade) = **score_penalty 감점**(S4b: binary 하드블록 폐기 → 합류).
- 방향성(alt btc_misalign/orderflow/squeeze/funding · micro opposite-orderflow) = 기록만(감점 X, 도리#1).
- reversal(source_engine ∉ _TREND_FOLLOWING) → adx/micro 면제. source_engine 사용(engine_name 함정).
- fail-OPEN. BTC alt no-op(alt_gate 내부).
"""
from types import SimpleNamespace

import engine.execute.execution.zone_entry_quality as zq
from engine.execute.execution.regime_side_gate import _TREND_FOLLOWING

_TF_ENGINE = sorted(_TREND_FOLLOWING)[0]   # 추세추종 엔진 1개


def _sig(symbol="BTCUSDT", side="long", source_engine=_TF_ENGINE):
    return SimpleNamespace(symbol=symbol, side=side, source_engine=source_engine,
                           engine_name="ZoneScenario", analysis_score=60)


def _snap(symbol="BTCUSDT"):
    return SimpleNamespace(symbol=symbol, candles_15m=[], microstructure={"obi": 0.0}, mark_price=100.0)


def _patch_gates(monkeypatch, *, alt_block=False, alt_kind="score_low", alt_reason=None,
                 micro_block=False, adx_block=False):
    monkeypatch.setattr(zq, "_is_trend_following", lambda e: e in _TREND_FOLLOWING)
    import engine.decide.signal.alt_gate as ag
    import engine.decide.signal.tiered_micro_scorer as ms
    import engine.decide.signal.tier_entry_filter as tf
    _reason = alt_reason if alt_reason is not None else alt_kind   # 기본 reason=kind
    monkeypatch.setattr(ag, "evaluate_alt_gate",
                        lambda s, sn, btc: SimpleNamespace(passed=not alt_block,
                                                           block_reason=(_reason if alt_block else ""),
                                                           block_kind=(alt_kind if alt_block else "")))
    monkeypatch.setattr(ms, "check_micro_hard_block", lambda micro, tier, side: micro_block)
    monkeypatch.setattr(tf, "check_adx_tier", lambda snap, tier: (adx_block, 0, "adx_x" if adx_block else ""))


def _gates_in_breakdown(r):
    return [b["gate"] for b in (r.get("penalty_breakdown") or [])]


def test_adx_quality_penalizes(monkeypatch):
    """[S4b] adx 추세강도(품질, side 무관) — 추세추종 + 하드블록 → binary veto 폐기·score_penalty 합류.
    block 은 항상 False, penalty>0, breakdown 에 adx."""
    _patch_gates(monkeypatch, adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(), _snap(), _snap())
    assert r["block"] is False
    assert r["score_penalty"] > 0
    assert "adx" in _gates_in_breakdown(r)


def test_alt_quality_kind_penalizes(monkeypatch):
    """[S4b] alt 품질종류(score_low/liquidity/rvol_low/grade_c) → block 폐기, score_penalty 합류."""
    for kind in ("score_low", "liquidity", "rvol_low", "grade_c"):
        _patch_gates(monkeypatch, alt_block=True, alt_kind=kind)
        r = zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT"), _snap("SOLUSDT"), _snap())
        assert r["block"] is False, kind
        assert r["score_penalty"] > 0, kind
        assert any(g.startswith("alt") for g in _gates_in_breakdown(r)), kind


def test_alt_directional_kind_records_only(monkeypatch):
    """alt 방향종류(squeeze/btc_misalign/orderflow_opposite/funding_extreme) → 기록만(penalty X, 도리#1)."""
    for kind in ("squeeze", "btc_misalign", "orderflow_opposite", "funding_extreme", "other"):
        _patch_gates(monkeypatch, alt_block=True, alt_kind=kind)
        r = zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT"), _snap("SOLUSDT"), _snap())
        assert r["block"] is False, kind
        assert r["score_penalty"] == 0, kind         # 방향성 → 감점도 안 함(도리#1)
        wb = {g["gate"]: g["would_block"] for g in r["observe"]}
        assert wb["alt"] is True, kind               # would_block 은 기록(cohort 용)


def test_alt_directional_leak_via_quality_kind_no_penalty(monkeypatch):
    """⭐ Codex S1 2026-06-15 — 방향성분이 품질 kind 껍데기로 새는 reason 은 감점 제외(도리#1).
    ① btc_misaligned+low_score → kind=score_low 껍데기. ② liquidation_risk(side) → kind=liquidity 껍데기."""
    _patch_gates(monkeypatch, alt_block=True, alt_kind="score_low",
                 alt_reason="btc_misaligned(down) + low_score(45.0)")
    r = zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT"), _snap("SOLUSDT"), _snap())
    assert r["block"] is False and r["score_penalty"] == 0   # 방향 veto 누수 → 감점도 안 함
    _patch_gates(monkeypatch, alt_block=True, alt_kind="liquidity",
                 alt_reason="phase_2d_hard_gate: liquidation_risk 5000 >= 3000 side=long signal=long")
    r2 = zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT"), _snap("SOLUSDT"), _snap())
    assert r2["block"] is False and r2["score_penalty"] == 0


def test_alt_pure_quality_still_penalizes(monkeypatch):
    """순수 품질 reason(방향성 토큰 없음)은 정상 감점 — 이중 가드가 정당 감점을 죽이지 않음."""
    _patch_gates(monkeypatch, alt_block=True, alt_kind="score_low",
                 alt_reason="entry_score_min: 45.0 < 55.0")
    assert zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT"), _snap("SOLUSDT"), _snap())["score_penalty"] > 0
    _patch_gates(monkeypatch, alt_block=True, alt_kind="liquidity",
                 alt_reason="spread_too_wide: 0.1500% > 0.1000%")
    assert zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT"), _snap("SOLUSDT"), _snap())["score_penalty"] > 0


def test_micro_directional_records_only(monkeypatch):
    """micro opposite-orderflow = side 의존 방향성 → 기록만(penalty X, 도리#1). soft=confluence.score."""
    _patch_gates(monkeypatch, micro_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(), _snap(), _snap())
    assert r["block"] is False and r["score_penalty"] == 0    # micro 는 감점 안 함
    wb = {g["gate"]: g["would_block"] for g in r["observe"]}
    assert wb["micro"] is True                        # would_block 기록은 유지


def test_reversal_exempt_adx_micro(monkeypatch):
    """reversal source_engine(_TREND_FOLLOWING 밖) → adx/micro 면제(would-block 무시, penalty 0)."""
    _patch_gates(monkeypatch, micro_block=True, adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(source_engine="WyckoffSpring"), _snap(), _snap())
    assert r["block"] is False and r["score_penalty"] == 0   # 면제 → 감점 안 함
    reasons = {g["gate"]: g["reason"] for g in r["observe"]}
    assert reasons["adx"] == "exempt:counter_trend" and reasons["micro"] == "exempt:counter_trend"


def test_uses_source_engine_not_engine_name(monkeypatch):
    """⭐ source_engine 사용 검증 — engine_name='ZoneScenario' 를 _is_trend_following 에 넘기면
    전 zone 거짓면제(adx 무력화). 추세추종 source_engine 은 면제 안 됨 → adx 감점 적용."""
    _patch_gates(monkeypatch, adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(source_engine=_TF_ENGINE), _snap(), _snap())
    assert r["trend_follow"] is True and r["score_penalty"] > 0   # engine_name 이었다면 면제→0 였을 것


def test_alt_evaluated_for_reversal_source(monkeypatch):
    """alt 품질종류는 polarity 무관 — reversal source 여도 평가/감점(방향/구조 무관 품질)."""
    _patch_gates(monkeypatch, alt_block=True, alt_kind="liquidity")
    r = zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT", source_engine="WyckoffSpring"), _snap("SOLUSDT"), _snap())
    assert r["block"] is False and r["score_penalty"] > 0
    assert any(g.startswith("alt") for g in _gates_in_breakdown(r))


def test_gate_raises_fail_open(monkeypatch):
    """게이트 예외 → fail-OPEN(no-block, loud). 진입 정지 금지."""
    monkeypatch.setattr(zq, "_is_trend_following", lambda e: True)
    import engine.decide.signal.tier_entry_filter as tf

    def _boom(snap, tier):
        raise RuntimeError("boom")
    monkeypatch.setattr(tf, "check_adx_tier", _boom)
    r = zq.evaluate_zone_aux_gates(_sig(), _snap(), _snap())
    assert r["block"] is False   # fail-open


def test_penalty_stacks_alt_quality_plus_adx(monkeypatch):
    """[S4b soft-AND] alt 품질 + adx 동시 발화(추세추종) → penalty 합산(2×, last-wins 아님).
    deep-review cov-penalty-stacking: += vs = 회귀가 multi-miss penalty 를 절반으로 죽이는 것 방지."""
    _patch_gates(monkeypatch, alt_block=True, alt_kind="rvol_low", adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT", source_engine=_TF_ENGINE), _snap("SOLUSDT"), _snap())
    pen = zq._quality_penalty()
    assert r["score_penalty"] == 2 * pen          # 합산: alt + adx
    bd_gates = [b["gate"] for b in r["penalty_breakdown"]]
    assert any(g.startswith("alt") for g in bd_gates) and "adx" in bd_gates


def test_quality_penalty_env_override_and_fallback(monkeypatch):
    """[S4b] _quality_penalty env override + 음수/inf/bad 값 → default 폴백(footgun 가드)."""
    monkeypatch.setenv("CRYPTO_ENTRY_QUALITY_PENALTY", "15")
    assert zq._quality_penalty() == 15.0
    for bad in ("-5", "inf", "nan", "abc"):
        monkeypatch.setenv("CRYPTO_ENTRY_QUALITY_PENALTY", bad)
        assert zq._quality_penalty() == zq._ENTRY_QUALITY_PENALTY_DEFAULT, bad
