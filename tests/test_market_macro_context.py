"""MarketMacroContext 빌더 테스트 — compute_macro_bias(네트워크)는 monkeypatch, 빌더
매핑·fail-soft·session·conflict 로직만 검증. 관측 foundation(비행동)이라 행동 단언 없음."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import trade.observe.macro_bias as macro_bias_mod
from trade.observe.analysis.market_macro_context import (
    MarketMacroContext,
    build_macro_context,
)


def _snap(us=None, news=None, social=None):
    return SimpleNamespace(
        us_indices=us or {}, news_sentiment=news,
        social_events=social or (),
    )


def _patch_bias(monkeypatch, regime="ON", source="live"):
    monkeypatch.setattr(macro_bias_mod, "compute_macro_bias",
                        lambda **kw: {"risk_regime": regime, "source": source})


def test_bullish_direction_from_risk_on(monkeypatch):
    _patch_bias(monkeypatch, "ON")
    ctx = build_macro_context(_snap(us={"nasdaq_change_pct": 2.0, "sp500_change_pct": 1.5, "vix_level": 14}))
    assert ctx.macro_direction == "bullish"
    assert ctx.macro_strength > 0
    assert ctx.nasdaq_pct == 2.0 and ctx.risk_regime == "ON"


def test_bearish_direction_from_risk_off(monkeypatch):
    _patch_bias(monkeypatch, "OFF")
    ctx = build_macro_context(_snap(us={"sp500_change_pct": -2.0, "vix_level": 30}))
    assert ctx.macro_direction == "bearish" and ctx.macro_strength > 0


def test_neutral_zero_strength(monkeypatch):
    _patch_bias(monkeypatch, "NEUTRAL")
    ctx = build_macro_context(_snap(us={"sp500_change_pct": 2.0}))
    assert ctx.macro_direction == "neutral" and ctx.macro_strength == 0.0


def test_all_none_graceful(monkeypatch):
    _patch_bias(monkeypatch, "NEUTRAL", source="degraded")
    ctx = build_macro_context(_snap())
    assert ctx.macro_direction == "neutral" and ctx.nasdaq_pct is None


def test_failsoft_on_scorer_exception(monkeypatch):
    def _boom(**kw):
        raise RuntimeError("yfinance down")
    monkeypatch.setattr(macro_bias_mod, "compute_macro_bias", _boom)
    ctx = build_macro_context(_snap(us={"nasdaq_change_pct": 2.0}))
    # 스코어러 실패 → neutral degrade(비행동), 단 raw index 는 노출
    assert ctx.macro_direction == "neutral"
    assert ctx.nasdaq_pct == 2.0


def test_conflicts_with():
    bull = MarketMacroContext(macro_direction="bullish")
    bear = MarketMacroContext(macro_direction="bearish")
    neut = MarketMacroContext(macro_direction="neutral")
    assert bull.conflicts_with("short") is True
    assert bull.conflicts_with("long") is False
    assert bear.conflicts_with("long") is True
    assert bear.conflicts_with("short") is False
    assert neut.conflicts_with("short") is False
    assert neut.conflicts_with("long") is False


def test_session_us_open(monkeypatch):
    _patch_bias(monkeypatch, "ON")
    # 2026-06-08 is a Monday; 15:00 UTC = US 정규장 / 02:00 UTC = 마감
    open_dt = datetime(2026, 6, 8, 15, 0, tzinfo=timezone.utc)
    closed_dt = datetime(2026, 6, 8, 2, 0, tzinfo=timezone.utc)
    assert build_macro_context(_snap(us={"sp500_change_pct": 1.0}), now=open_dt).session_us_open is True
    assert build_macro_context(_snap(us={"sp500_change_pct": 1.0}), now=closed_dt).session_us_open is False


def test_top_news_extracted(monkeypatch):
    _patch_bias(monkeypatch, "ON")
    social = ({"headline": "Fed signals rate cut", "speaker": "powell"},
              {"topic": "crypto_news", "speaker": "trump"})
    ctx = build_macro_context(_snap(us={"sp500_change_pct": 1.0}, social=social))
    assert len(ctx.top_news) == 2 and "Fed signals rate cut" in ctx.top_news[0]
