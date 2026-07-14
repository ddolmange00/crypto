"""slice3(2026-07-13) — 1h chop 억제 primitive 회귀 안전망.

htf_chop = EMA20/50 분리 < min_sep_atr×1h ATR = 약추세(chop). 돌파/모멘텀 엔진이 chop서 발화하던
fail-open 근본수정. ATR-상대 임계(0-A 정합)·env 가역.
"""
from __future__ import annotations

from types import SimpleNamespace as _C

from trade.strategy.engines.multi_tf._common import htf_chop, htf_chop_enabled


def _mk(seq):
    return [_C(high=h, low=l, close=c, volume=100.0) for (h, l, c) in seq]


def test_chop_detected_on_flat_range():
    # 횡보(EMA20≈EMA50, 분리 작음) → chop=True(억제)
    chop = [(100 + 0.3 * ((i % 4) - 1.5), 99 + 0.3 * ((i % 4) - 1.5), 100 + 0.3 * ((i % 4) - 1.5))
            for i in range(60)]
    assert htf_chop(_mk(chop)) is True


def test_clear_trend_not_chop():
    # 명확 상승(EMA 분리 큼) → chop=False(허용)
    trend = [(100 + i * 0.5, 99 + i * 0.5, 100 + i * 0.5) for i in range(60)]
    assert htf_chop(_mk(trend)) is False


def test_insufficient_data_fail_open():
    # < slow(50)봉 → None(fail-open, 억제 안 함 — 데이터부재 시 보수)
    short = [(100, 99, 100) for _ in range(30)]
    assert htf_chop(_mk(short)) is None
    assert htf_chop([]) is None


def test_threshold_env_tunable(monkeypatch):
    # 임계를 크게 올리면 명확추세도 chop 판정(prior=env 가역 확인)
    trend = [(100 + i * 0.5, 99 + i * 0.5, 100 + i * 0.5) for i in range(60)]
    assert htf_chop(_mk(trend)) is False
    monkeypatch.setenv("CRYPTO_HTF_CHOP_MIN_SEP_ATR", "100.0")
    assert htf_chop(_mk(trend)) is True


def test_gate_enabled_default_on_reversible(monkeypatch):
    assert htf_chop_enabled() is True
    monkeypatch.setenv("CRYPTO_HTF_CHOP_GATE_ENABLED", "0")
    assert htf_chop_enabled() is False
