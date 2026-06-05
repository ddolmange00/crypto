"""IMP-C3 — News / Sentiment 게이트 단위 테스트."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from engine.risk.news_sentiment_gate import (
    NewsSentimentGate,
    classify_headline,
    get_default_gate,
    ingest_social_events,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_NEWS_GATE_ENABLED",
        "CRYPTO_NEWS_BLOCK_WINDOW_MIN",
        "CRYPTO_NEWS_MIN_IMPACT",
    ):
        monkeypatch.delenv(key, raising=False)
    get_default_gate().clear()


# ── flag default OFF ────────────────────────────────────────────────────

def test_default_off():
    assert is_enabled() is False


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    assert is_enabled() is True


# ── classify_headline ──────────────────────────────────────────────────

def test_classify_hack():
    impact, cat = classify_headline("Binance reports $10M hack")
    assert impact >= 70
    assert cat == "hack"


def test_classify_sec_regulation():
    impact, cat = classify_headline("SEC files lawsuit against XYZ")
    assert impact == 60
    assert cat == "regulation"


def test_classify_halt():
    impact, cat = classify_headline("Exchange halt trading for 1 hour")
    assert impact == 70
    assert cat == "halt"


def test_classify_approval():
    impact, cat = classify_headline("BTC ETF approval imminent")
    assert impact == 50
    assert cat == "approval"


def test_classify_macro_fomc():
    impact, cat = classify_headline("FOMC meeting minutes released")
    assert impact == 55
    assert cat == "macro"


def test_classify_no_match():
    impact, cat = classify_headline("Random market commentary")
    assert impact == 0
    assert cat == "none"


def test_classify_empty():
    assert classify_headline("") == (0, "none")
    assert classify_headline(None) == (0, "none")  # type: ignore[arg-type]


# ── register_event ─────────────────────────────────────────────────────

def test_register_event_auto_classify():
    g = NewsSentimentGate()
    ev = g.register_event("Major DeFi protocol hack")
    assert ev.impact >= 70
    assert ev.category == "hack"
    assert g.event_count == 1


def test_register_event_explicit_impact_override():
    g = NewsSentimentGate()
    ev = g.register_event("Some news", explicit_impact=99, explicit_category="custom")
    assert ev.impact == 99
    assert ev.category == "custom"


def test_register_event_symbol_normalized():
    g = NewsSentimentGate()
    ev = g.register_event("Some news", symbol="btcusdt")
    assert ev.symbol == "BTCUSDT"


def test_event_ringbuffer_caps_at_max():
    g = NewsSentimentGate(max_events=5)
    for i in range(10):
        g.register_event(f"Event {i}")
    assert g.event_count == 5


# ── should_block_entry ─────────────────────────────────────────────────

def test_block_disabled_by_default():
    g = NewsSentimentGate()
    g.register_event("Massive hack")
    # gate flag OFF → block 안함
    blocked, ev = g.should_block_entry()
    assert blocked is False
    assert ev is None


def test_block_high_impact_within_window(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Major hack reported", ts=now - 60)  # 1분 전
    blocked, ev = g.should_block_entry(now_ts=now)
    assert blocked is True
    assert ev is not None
    assert "hack" in (ev.headline or "").lower()


def test_no_block_after_window(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_NEWS_BLOCK_WINDOW_MIN", "10")
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Major hack", ts=now - 30 * 60)  # 30 min 전 — window 10분 밖
    blocked, _ = g.should_block_entry(now_ts=now)
    assert blocked is False


def test_small_future_clock_skew_still_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Major hack", ts=now + 0.2)
    blocked, _ = g.should_block_entry(now_ts=now)
    assert blocked is True


def test_no_block_low_impact_event(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    g = NewsSentimentGate()
    g.register_event("Regular market update", explicit_impact=10)
    blocked, _ = g.should_block_entry()
    assert blocked is False


def test_symbol_specific_event_blocks_only_symbol(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("ETHUSDT hack", ts=now - 60, symbol="ETHUSDT")
    # ETHUSDT blocked
    blocked_eth, _ = g.should_block_entry(now_ts=now, symbol="ETHUSDT")
    assert blocked_eth is True
    # BTCUSDT not blocked (다른 심볼)
    blocked_btc, _ = g.should_block_entry(now_ts=now, symbol="BTCUSDT")
    assert blocked_btc is False


def test_global_event_blocks_all_symbols(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("SEC ban on all crypto", ts=now - 60)  # symbol=None
    blocked_eth, _ = g.should_block_entry(now_ts=now, symbol="ETHUSDT")
    blocked_btc, _ = g.should_block_entry(now_ts=now, symbol="BTCUSDT")
    assert blocked_eth is True
    assert blocked_btc is True


def test_explicit_window_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_NEWS_BLOCK_WINDOW_MIN", "60")  # default 60min
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Hack", ts=now - 50 * 60)
    # default window OK
    blocked, _ = g.should_block_entry(now_ts=now)
    assert blocked is True
    # 명시적 5분 window → out of range
    blocked2, _ = g.should_block_entry(now_ts=now, window_min=5)
    assert blocked2 is False


def test_default_gate_singleton():
    g1 = get_default_gate()
    g2 = get_default_gate()
    assert g1 is g2


def test_clear_removes_events():
    g = NewsSentimentGate()
    g.register_event("test")
    assert g.event_count == 1
    g.clear()
    assert g.event_count == 0


def test_ingest_social_events_from_existing_news_api_shape(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    g = NewsSentimentGate()
    now = time.time()
    added = ingest_social_events(
        [
            {
                "headline": "SEC files lawsuit against major crypto exchange",
                "impact": 4,
                "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                "source": "newsapi",
            }
        ],
        gate=g,
    )
    assert added == 1
    blocked, ev = g.should_block_entry(now_ts=now)
    assert blocked is True
    assert ev is not None
    assert ev.impact >= 60


def test_ingest_social_events_deduplicates_cached_scan_payload(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    g = NewsSentimentGate()
    now = time.time()
    event = {
        "headline": "CryptoPanic reports important BTC hack update",
        "impact": 4,
        "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat(),
        "source": "cryptopanic",
        "currencies": [{"code": "BTC", "title": "Bitcoin"}],
    }
    assert ingest_social_events([event, event], gate=g) == 1
    assert g.event_count == 1
    blocked, ev = g.should_block_entry(now_ts=now, symbol="BTCUSDT")
    assert blocked is True
    assert ev is not None
    assert ev.symbol == "BTCUSDT"


# ── bot.py runtime hook ─────────────────────────────────────────────────

def test_bot_news_gate_helper_blocks_registered_event(monkeypatch):
    import bot

    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    gate = get_default_gate()
    gate.clear()
    now = time.time()
    gate.register_event("ETHUSDT protocol hack", ts=now - 60, symbol="ETHUSDT")
    blocked, reason = bot._evaluate_news_entry_gate(
        SimpleNamespace(symbol="ETHUSDT"),
        now_ts=now,
    )
    assert blocked is True
    assert "news_gate:hack" in reason
    assert "ETHUSDT" in reason


def test_bot_ingests_snapshot_social_events_into_news_gate(monkeypatch):
    import bot

    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    gate = get_default_gate()
    gate.clear()
    now = time.time()
    added = bot._ingest_news_gate_events_from_snapshots(
        [
            SimpleNamespace(
                social_events=(
                    {
                        "headline": "SEC lawsuit against ETH protocol",
                        "impact": 4,
                        "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                        "source": "newsapi",
                        "currency": "ETH",
                    },
                )
            )
        ]
    )
    assert added == 1
    blocked, reason = bot._evaluate_news_entry_gate(
        SimpleNamespace(symbol="ETHUSDT"),
        now_ts=now,
    )
    assert blocked is True
    assert "news_gate:regulation" in reason


def test_bot_news_gate_helper_allows_other_symbol(monkeypatch):
    import bot

    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    gate = get_default_gate()
    gate.clear()
    now = time.time()
    gate.register_event("ETHUSDT protocol hack", ts=now - 60, symbol="ETHUSDT")
    blocked, reason = bot._evaluate_news_entry_gate(
        SimpleNamespace(symbol="BTCUSDT"),
        now_ts=now,
    )
    assert blocked is False
    assert reason == ""


def test_bot_news_gate_helper_fail_closed_when_enabled(monkeypatch):
    import bot
    import engine.risk.news_sentiment_gate as ng

    class _BrokenGate:
        def should_block_entry(self, **kwargs):  # noqa: ANN001, ARG002
            raise RuntimeError("boom")

    monkeypatch.setenv("CRYPTO_NEWS_GATE_ENABLED", "1")
    monkeypatch.setattr(ng, "get_default_gate", lambda: _BrokenGate())
    blocked, reason = bot._evaluate_news_entry_gate(SimpleNamespace(symbol="BTCUSDT"))
    assert blocked is True
    assert reason == "news_gate_error:RuntimeError"
