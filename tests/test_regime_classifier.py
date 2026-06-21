"""regime_classifier.classify_momentum_verdict (engine/observe/analysis/regime_classifier.py) + observe 배선.

핀: §Part 2 block 트리거(up_chop/mid_rvol/tf_mixed/funding_neg) 각각 발화 · allow 조건(aligned∩
   OI_up∩(high_rvol∨funding_flat)) · block 우선 precedence · 버킷 경계(analyze_conditional_ev 동일) ·
   전 입력 미상 → None · engine_profile 배선 byte-identical(default OFF) / ON 기록.
임계는 SYSTEM_DIAGNOSIS §Part 2-2/2-3 실측치(직관 아님).
"""
from __future__ import annotations

import types

from engine.observe.regime.regime_classifier import (
    classify_momentum_verdict,
    funding_sign,
    oi_sign,
    rvol_bucket,
    trend_align,
)
from engine.decide.signal import engine_profile as ep


# ── 버킷 경계 (analyze_conditional_ev._features 와 동일) ──────────────────────────
def test_funding_sign_edges():
    assert funding_sign(0.0) == "flat"
    assert funding_sign(-0.0) == "flat"
    assert funding_sign(0.0001) == "pos"
    assert funding_sign(-0.0001) == "neg"
    assert funding_sign(0.00004) == "flat"     # ≤ +0.00005 경계
    assert funding_sign(None) == "?"
    assert funding_sign("x") == "?"


def test_oi_sign_edges():
    assert oi_sign(0.6) == "up"
    assert oi_sign(-0.6) == "down"
    assert oi_sign(0.0) == "flat"
    assert oi_sign(0.5) == "flat"              # 경계 미포함(>0.5)
    assert oi_sign(None) == "?"


def test_rvol_bucket_edges():
    assert rvol_bucket(0.79) == "low"
    assert rvol_bucket(0.8) == "mid"           # [0.8,1.5) = mid(chop)
    assert rvol_bucket(1.49) == "mid"
    assert rvol_bucket(1.5) == "high"
    assert rvol_bucket(None) == "?"


def test_trend_align():
    assert trend_align("bullish", "bullish") == "aligned"
    assert trend_align("bearish", "bearish") == "aligned"
    assert trend_align("bullish", "bearish") == "mixed"
    assert trend_align(None, "bullish") == "?"
    assert trend_align("bullish", None) == "?"
    assert trend_align(None, None) == "?"


# ── block 트리거 (§2-2 손실 sink) — 각각 발화 ──────────────────────────────────────
def test_block_up_chop():
    r = classify_momentum_verdict(regime_label="up_chop")
    assert r["momentum_verdict"] == "block"
    assert "up_chop" in r["block_reasons"]


def test_block_mid_rvol():
    r = classify_momentum_verdict(rvol_15m=1.0)            # mid(횡보) = −0.31R
    assert r["momentum_verdict"] == "block"
    assert r["block_reasons"] == ["mid_rvol"]


def test_block_tf_mixed():
    r = classify_momentum_verdict(trend_1h="bullish", trend_4h="bearish")
    assert r["momentum_verdict"] == "block"
    assert "tf_mixed" in r["block_reasons"]


def test_block_funding_neg():
    r = classify_momentum_verdict(funding_rate=-0.0002)    # neg = −0.36R
    assert r["momentum_verdict"] == "block"
    assert "funding_neg" in r["block_reasons"]


# ── allow (§2-3 좋은 환경) ─────────────────────────────────────────────────────────
def test_allow_high_rvol_path():
    # trend_aligned ∩ OI_up ∩ high_rvol → allow (down_trend 라벨은 block 아님).
    r = classify_momentum_verdict(regime_label="down_trend", trend_1h="bearish", trend_4h="bearish",
                        rvol_15m=2.0, funding_rate=0.0, oi_change_pct=1.0)
    assert r["momentum_verdict"] == "allow"
    assert r["block_reasons"] == []
    assert r["allow_conditions_met"] is True


def test_allow_funding_flat_path():
    # trend_aligned ∩ OI_up ∩ funding_flat (rvol low=비-block) → allow.
    r = classify_momentum_verdict(regime_label="down_trend", trend_1h="bullish", trend_4h="bullish",
                        rvol_15m=0.5, funding_rate=0.0, oi_change_pct=1.0)
    assert r["momentum_verdict"] == "allow"
    assert r["block_reasons"] == []


# ── precedence: block 우선(allow 조건 동시성립이어도 block) ─────────────────────────
def test_block_precedence_over_allow_via_funding_neg():
    # aligned ∩ OI_up ∩ high_rvol (=allow 조건) 이지만 funding_neg → block 우선.
    r = classify_momentum_verdict(regime_label="down_trend", trend_1h="bullish", trend_4h="bullish",
                        rvol_15m=2.0, funding_rate=-0.0003, oi_change_pct=1.0)
    assert r["momentum_verdict"] == "block"
    assert "funding_neg" in r["block_reasons"]
    assert r["allow_conditions_met"] is True       # would-be-allow 정보 보존


def test_block_precedence_over_allow_via_up_chop():
    r = classify_momentum_verdict(regime_label="up_chop", trend_1h="bullish", trend_4h="bullish",
                        rvol_15m=2.0, funding_rate=0.0, oi_change_pct=1.0)
    assert r["momentum_verdict"] == "block"
    assert "up_chop" in r["block_reasons"]
    assert r["allow_conditions_met"] is True


# ── neutral / None ────────────────────────────────────────────────────────────────
def test_neutral_when_no_block_no_allow():
    # aligned 이지만 OI flat → allow 아님, block 조건 없음 → neutral.
    r = classify_momentum_verdict(regime_label="down_trend", trend_1h="bullish", trend_4h="bullish",
                        rvol_15m=0.5, funding_rate=0.0, oi_change_pct=0.0)
    assert r["momentum_verdict"] == "neutral"
    assert r["block_reasons"] == []
    assert r["allow_conditions_met"] is False


def test_none_when_all_inputs_missing():
    assert classify_momentum_verdict() is None
    assert classify_momentum_verdict(regime_label=None, trend_1h=None, trend_4h=None,
                           rvol_15m=None, funding_rate=None, oi_change_pct=None) is None
    assert classify_momentum_verdict(regime_label="?") is None    # '?' 미상 라벨


def test_none_when_all_inputs_malformed():
    # malformed scalar(문자열 등) → 버킷 '?' → 의미입력 0 → None (Codex S3 robustness).
    assert classify_momentum_verdict(funding_rate="garbage", oi_change_pct="x", rvol_15m="y") is None


def test_usable_with_only_label():
    r = classify_momentum_verdict(regime_label="down_trend")
    assert r is not None
    assert r["momentum_verdict"] == "neutral"           # down_trend 비-block + allow 미충족
    assert r["regime_label"] == "down_trend"


def test_inputs_recorded():
    r = classify_momentum_verdict(regime_label="down_trend", trend_1h="bullish", trend_4h="bullish",
                        rvol_15m=2.0, funding_rate=0.0001, oi_change_pct=1.0)
    assert r["inputs"] == {"trend_align": "aligned", "rvol_bucket": "high",
                           "funding_sign": "pos", "oi_sign": "up"}


# ── 배선(engine_profile) observe ──────────────────────────────────────────────────
def _candles(n, close=100.0, vol=10.0):
    return [types.SimpleNamespace(open=close, high=close, low=close, close=close, volume=vol,
                                  timestamp=0) for _ in range(n)]


def _full_snap():
    return types.SimpleNamespace(
        candles_15m=_candles(30), candles_1h=_candles(30), candles_4h=_candles(30),
        candles_1d=(), mark_price=100.0, funding_rate=None, open_interest_change_pct=None,
        long_short_ratio=None, long_short_ratio_pct=None, fear_greed_index=None,
        relative_strength=None, sector_strength=None, news=())


def test_observe_flag_default_on(monkeypatch):
    # 검증완료 record-only → default ON(testnet=검증환경 도리, CHARTER default-OFF 금지).
    monkeypatch.delenv("CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED", raising=False)
    assert ep._regime_engine_observe_enabled() is True


def test_observe_flag_off(monkeypatch):
    for v in ("0", "false", "no", "off"):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED", v)
        assert ep._regime_engine_observe_enabled() is False


def test_wiring_disabled_byte_identical(monkeypatch):
    # 명시적 OFF(=0) → regime_* 키 미기록(byte-identical). 기존 'regime' 키는 유지(verdict 키만 부재).
    monkeypatch.setenv("CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED", "0")
    ctx = ep._build_decision_context(_full_snap(), regime="up_chop", symbol="BTCUSDT")
    assert ctx["regime"] == "up_chop"               # 기존 키 보존
    assert "regime_verdict" not in ctx
    assert "regime_label" not in ctx
    assert "regime_block_reasons" not in ctx


def test_wiring_enabled_records_keys(monkeypatch):
    monkeypatch.setenv("CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED", "1")
    ctx = ep._build_decision_context(_full_snap(), regime="up_chop", symbol="BTCUSDT")
    assert ctx["regime_verdict"] == "block"         # up_chop 라벨 → block
    assert "up_chop" in ctx["regime_block_reasons"]
    assert ctx["regime_label"] == "up_chop"


def test_wiring_enabled_failsoft(monkeypatch):
    # classify_momentum_verdict 이 예외를 던져도 진입 ctx 산출은 무영향(키 미기록, 예외 흡수).
    monkeypatch.setenv("CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED", "1")
    import engine.observe.regime.regime_classifier as rc

    def _boom(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(rc, "classify_momentum_verdict", _boom)
    ctx = ep._build_decision_context(_full_snap(), regime="up_chop", symbol="BTCUSDT")
    assert "regime_verdict" not in ctx
    assert ctx["regime"] == "up_chop"               # 기존 동작 무영향


# ── 슬라이스 E-2 — classify_trend_range (ADX+Hurst 형식적 trend-vs-range 축) ──────────────────
from engine.observe.regime.regime_classifier import classify_trend_range as _ctr  # noqa: E402


def _series(closes):
    return [c + 0.3 for c in closes], [c - 0.3 for c in closes], list(closes)


def test_trend_range_monotone_is_trend():
    h, l, c = _series([100 + i * 0.5 for i in range(120)])   # 단조 추세 → ADX 높음
    r = _ctr(h, l, c)
    assert r is not None and r["trend_range"] == "trend"
    assert r["adx"] > 25.0


def test_trend_range_oscillation_is_range():
    h, l, c = _series([100 + (2 if i % 2 else -2) for i in range(120)])   # 진동 → ADX 낮음
    r = _ctr(h, l, c)
    assert r is not None and r["trend_range"] == "range"
    assert r["adx"] < 20.0


def test_trend_range_insufficient_data_none():
    assert _ctr([100], [99], [100]) is None
    assert _ctr([], [], []) is None


def test_trend_range_keys_present():
    h, l, c = _series([100 + i * 0.3 for i in range(120)])
    r = _ctr(h, l, c)
    # 2축(원) + M-1 record-only VR/ER 축(2026-06-22)
    assert set(r.keys()) == {"trend_range", "adx", "hurst", "vr", "er", "vr_state", "er_state", "trend_range_4ax"}
    assert r["trend_range"] in ("trend", "range", "transition")


def test_trend_range_single_axis_when_hurst_none():
    # 단조 데이터는 Hurst R/S 가 None 일 수 있음 → ADX 단일축으로도 판정(None 아님)
    h, l, c = _series([100 + i * 0.5 for i in range(120)])
    r = _ctr(h, l, c)
    assert r is not None and r["trend_range"] == "trend"   # ADX 단독으로 trend


def test_trend_range_hurst_fires_on_100_bars():
    """Codex S2: live 100봉에서 Hurst 실가동(adaptive max_lag). None 아님."""
    import math
    c = [100.0]
    seed = 777
    for _ in range(99):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        c.append(c[-1] + (seed % 200 - 100) / 100.0)
    r = _ctr([x + 0.3 for x in c], [x - 0.3 for x in c], c)
    assert r is not None and r["hurst"] is not None and math.isfinite(r["hurst"])


def test_trend_range_nan_candle_guard():
    """Codex S2: NaN 캔들 → adx nan 차단(None), 결과 finite(JSONL NaN 오염 방지)."""
    import math
    r = _ctr([100, float("nan"), 102] * 40, [99] * 120, [100, 101, 102] * 40)
    if r is not None and r["adx"] is not None:
        assert math.isfinite(r["adx"])
    if r is not None and r["hurst"] is not None:
        assert math.isfinite(r["hurst"])
