"""AB-0033 — capitulation 진입 컨텍스트 관측 라벨 (engine_profile, observe/record-only).

_build_decision_context 가 capitulation_1h(1h RSI<30+vol≥2x+급락) 라벨을 진입 ctx 에 기록하는지
검증. record-only(진입 결정·conviction·attribution 무관). flag OFF → 미기록(byte-identical).
"""
from __future__ import annotations

import types

from engine.decide.signal import engine_profile as ep


def _candles(n, close=100.0, vol=10.0):
    return [
        types.SimpleNamespace(open=close, high=close, low=close, close=close, volume=vol)
        for _ in range(n)
    ]


def _snap(c1h=None):
    return types.SimpleNamespace(
        candles_1h=c1h if c1h is not None else _candles(30),
        candles_4h=_candles(30),
        candles_15m=_candles(30),
        mark_price=100.0,
        news=(),
    )


# ─── flag ────────────────────────────────────────────────────────────────────
def test_capitulation_observe_flag_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", raising=False)
    assert ep._capitulation_observe_enabled() is True


def test_capitulation_observe_flag_off(monkeypatch):
    for v in ("0", "false", "no", "off"):
        monkeypatch.setenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", v)
        assert ep._capitulation_observe_enabled() is False


# ─── label injection ─────────────────────────────────────────────────────────
def test_capitulation_label_present_when_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", raising=False)
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT")
    assert "capitulation_1h" in ctx
    # 평탄 캔들 → capitulation 아님(False), 단 키는 존재(관측 라벨).
    assert ctx["capitulation_1h"] is False


def test_capitulation_label_absent_when_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", "0")
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT")
    assert "capitulation_1h" not in ctx  # byte-identical 기존 동작


def test_capitulation_label_failsoft_short_candles(monkeypatch):
    # candles_1h<25 → detect_capitulation_breakdown False, 예외 없이 라벨 False(키 present).
    monkeypatch.delenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", raising=False)
    ctx = ep._build_decision_context(_snap(c1h=_candles(10)), regime="down_trend", symbol="BTCUSDT")
    assert "capitulation_1h" in ctx and ctx["capitulation_1h"] is False


def test_capitulation_label_failsoft_on_exception(monkeypatch):
    # detect 가 예외를 던져도 키는 present + False (qa 감사: None 모호성 제거).
    import engine.execute.execution.support_resistance_gate as srg

    def _boom(snapshot):
        raise RuntimeError("boom")

    monkeypatch.setattr(srg, "detect_capitulation_breakdown", _boom)
    monkeypatch.delenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", raising=False)
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT")
    assert "capitulation_1h" in ctx and ctx["capitulation_1h"] is False


def test_capitulation_label_does_not_break_existing_ctx(monkeypatch):
    # 기존 ctx 필드(regime/rvol_15m 등)는 capitulation 추가와 무관하게 유지.
    monkeypatch.delenv("CRYPTO_CAPITULATION_OBSERVE_ENABLED", raising=False)
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT")
    assert ctx["regime"] == "down_trend"
    assert "rvol_15m" in ctx  # 평탄 30캔들 → rvol 산출됨(1.0 부근)
