"""tests/test_zone_aux_gates.py — B5C zone fire-time 보조게이트(alt/micro/adx) observe v1.

핀: observe=byte-identical(차단 0)·enforce=하드블록 차단·reversal(source_engine) 면제·source_engine
사용(engine_name='ZoneScenario' 함정)·fail-OPEN·BTC alt no-op.
"""
from types import SimpleNamespace

import engine.execution.zone_entry_quality as zq
from engine.execution.regime_side_gate import _TREND_FOLLOWING

_TF_ENGINE = sorted(_TREND_FOLLOWING)[0]   # 추세추종 엔진 1개


def _sig(symbol="BTCUSDT", side="long", source_engine=_TF_ENGINE):
    return SimpleNamespace(symbol=symbol, side=side, source_engine=source_engine,
                           engine_name="ZoneScenario", analysis_score=60)


def _snap(symbol="BTCUSDT"):
    return SimpleNamespace(symbol=symbol, candles_15m=[], microstructure={"obi": 0.0}, mark_price=100.0)


def _patch_gates(monkeypatch, *, alt_block=False, micro_block=False, adx_block=False):
    monkeypatch.setattr(zq, "_is_trend_following", lambda e: e in _TREND_FOLLOWING)
    import engine.signal.alt_gate as ag
    import engine.signal.tiered_micro_scorer as ms
    import engine.signal.tier_entry_filter as tf
    monkeypatch.setattr(ag, "evaluate_alt_gate",
                        lambda s, sn, btc: SimpleNamespace(passed=not alt_block,
                                                           block_reason="alt_x" if alt_block else "",
                                                           block_kind="squeeze" if alt_block else ""))
    monkeypatch.setattr(ms, "check_micro_hard_block", lambda micro, tier, side: micro_block)
    monkeypatch.setattr(tf, "check_adx_tier", lambda snap, tier: (adx_block, 0, "adx_x" if adx_block else ""))


def _env_observe(monkeypatch):
    for k in ("CRYPTO_ZONE_ALT_GATE_MODE", "CRYPTO_ZONE_MICRO_GATE_MODE", "CRYPTO_ZONE_ADX_GATE_MODE"):
        monkeypatch.delenv(k, raising=False)   # default observe


def test_observe_v1_never_blocks(monkeypatch):
    """v1 observe(default) — 모든 게이트 would-block 이어도 block=False(byte-identical)."""
    _env_observe(monkeypatch)
    _patch_gates(monkeypatch, alt_block=True, micro_block=True, adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(), _snap(), _snap())
    assert r["block"] is False
    # would-block 은 observe 에 기록(cohort 용)
    wb = {g["gate"]: g["would_block"] for g in r["observe"]}
    assert wb["alt"] is True and wb["micro"] is True and wb["adx"] is True


def test_enforce_blocks_on_hard(monkeypatch):
    """enforce 모드 + 하드블록 → block=True(추세추종 엔진)."""
    _env_observe(monkeypatch)
    monkeypatch.setenv("CRYPTO_ZONE_ADX_GATE_MODE", "enforce")
    _patch_gates(monkeypatch, adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(), _snap(), _snap())
    assert r["block"] is True and "adx" in r["block_reason"]


def test_reversal_exempt_adx_micro(monkeypatch):
    """reversal source_engine(_TREND_FOLLOWING 밖) → adx/micro 면제(would-block 무시)."""
    _env_observe(monkeypatch)
    monkeypatch.setenv("CRYPTO_ZONE_ADX_GATE_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_ZONE_MICRO_GATE_MODE", "enforce")
    _patch_gates(monkeypatch, micro_block=True, adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(source_engine="WyckoffSpring"), _snap(), _snap())
    assert r["block"] is False           # 면제 → enforce 여도 차단 안 함
    reasons = {g["gate"]: g["reason"] for g in r["observe"]}
    assert reasons["adx"] == "exempt:counter_trend" and reasons["micro"] == "exempt:counter_trend"


def test_uses_source_engine_not_engine_name(monkeypatch):
    """⭐ source_engine 사용 검증 — engine_name='ZoneScenario' 를 _is_trend_following 에 넘기면
    전 zone 거짓면제(게이트 무력화). 추세추종 source_engine 은 면제 안 됨."""
    _env_observe(monkeypatch)
    monkeypatch.setenv("CRYPTO_ZONE_ADX_GATE_MODE", "enforce")
    _patch_gates(monkeypatch, adx_block=True)
    # source_engine 이 추세추종 → adx 적용(면제 X) → enforce 차단
    r = zq.evaluate_zone_aux_gates(_sig(source_engine=_TF_ENGINE), _snap(), _snap())
    assert r["trend_follow"] is True and r["block"] is True   # engine_name 이었다면 면제→False 였을 것


def test_alt_polarity_independent(monkeypatch):
    """alt 는 polarity 무관 — reversal source 여도 평가(방향/구조 리스크)."""
    _env_observe(monkeypatch)
    monkeypatch.setenv("CRYPTO_ZONE_ALT_GATE_MODE", "enforce")
    _patch_gates(monkeypatch, alt_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(symbol="SOLUSDT", source_engine="WyckoffSpring"), _snap("SOLUSDT"), _snap())
    assert r["block"] is True and r["block_reason"].startswith("alt")


def test_gate_raises_fail_open(monkeypatch):
    """게이트 예외 → fail-OPEN(no-block, loud). 진입 정지 금지."""
    _env_observe(monkeypatch)
    monkeypatch.setenv("CRYPTO_ZONE_ADX_GATE_MODE", "enforce")
    monkeypatch.setattr(zq, "_is_trend_following", lambda e: True)
    import engine.signal.tier_entry_filter as tf

    def _boom(snap, tier):
        raise RuntimeError("boom")
    monkeypatch.setattr(tf, "check_adx_tier", _boom)
    r = zq.evaluate_zone_aux_gates(_sig(), _snap(), _snap())
    assert r["block"] is False   # fail-open


def test_gate_off_skips(monkeypatch):
    """mode=off → 해당 게이트 평가 안 함(observe 에 미기록)."""
    _env_observe(monkeypatch)
    monkeypatch.setenv("CRYPTO_ZONE_ALT_GATE_MODE", "off")
    monkeypatch.setenv("CRYPTO_ZONE_MICRO_GATE_MODE", "off")
    monkeypatch.setenv("CRYPTO_ZONE_ADX_GATE_MODE", "off")
    _patch_gates(monkeypatch, alt_block=True, micro_block=True, adx_block=True)
    r = zq.evaluate_zone_aux_gates(_sig(), _snap(), _snap())
    assert r["observe"] == [] and r["block"] is False
