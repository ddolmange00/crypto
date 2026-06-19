"""News / Sentiment 게이트 단위 테스트.

[방향 재설계 2026-06-15, 도리#6] enable 토글(CRYPTO_NEWS_GATE_ENABLED) 폐기 → 게이트 항상 활성.
카테고리별 차단 window(_CATEGORY_WINDOW_MIN: hack/delist=240·halt/regulation=120·macro/approval=30분).
caller 가 window_min 명시 시 그것 우선(시그니처 계약 불변).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from engine.risk.risk.news_sentiment_gate import (
    NewsSentimentGate,
    classify_headline,
    get_default_gate,
    ingest_social_events,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_NEWS_BLOCK_WINDOW_MIN",
        "CRYPTO_NEWS_MIN_IMPACT",
    ):
        monkeypatch.delenv(key, raising=False)
    get_default_gate().clear()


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


# ── should_block_entry (게이트 항상 활성) ────────────────────────────────

def test_block_active_by_default():
    """[도리#6] enable 토글 폐기 — 이벤트 등록되면 항상 평가/차단(과거 default OFF 반전)."""
    g = NewsSentimentGate()
    g.register_event("Massive hack")
    blocked, ev = g.should_block_entry()
    assert blocked is True
    assert ev is not None


def test_block_high_impact_within_window():
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Major hack reported", ts=now - 60)  # 1분 전
    blocked, ev = g.should_block_entry(now_ts=now)
    assert blocked is True
    assert ev is not None
    assert "hack" in (ev.headline or "").lower()


# ── 카테고리별 window (변동성 회복시간 차등) ───────────────────────────────

def test_category_window_hack_open_ended():
    """hack=240분 window: 200분 경과 여전히 차단, 250분 경과 해제."""
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Exchange hack", ts=now - 200 * 60)
    assert g.should_block_entry(now_ts=now)[0] is True
    g.clear()
    g.register_event("Exchange hack", ts=now - 250 * 60)
    assert g.should_block_entry(now_ts=now)[0] is False


def test_category_window_halt():
    """halt=120분 window(disaster): 60분 경과 차단, 130분 경과 해제."""
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Exchange halt trading", ts=now - 60 * 60)
    assert g.should_block_entry(now_ts=now)[0] is True
    g.clear()
    g.register_event("Exchange halt trading", ts=now - 130 * 60)
    assert g.should_block_entry(now_ts=now)[0] is False


def test_non_disaster_categories_never_block():
    """[재설계 2026-06-15] regulation/macro/approval(비-disaster)은 진입차단 안 함 — 게이트=재난전용.
    (이들 변동성은 daily_bias VIX/FOMC stand-down + 추세/관리 소비자가 다룸.)"""
    g = NewsSentimentGate()
    now = time.time()
    for cat in ("regulation", "macro", "approval", "social", "none"):
        g.clear()
        g.register_event("x", ts=now - 60, explicit_impact=80, explicit_category=cat)
        assert g.should_block_entry(now_ts=now)[0] is False, cat


def test_dedup_within_ttl_preserves_first_ts():
    """[Codex S2 2026-06-15] 동일 headline+symbol 재푸시(ts 다름)는 *최초* occurrence 흡수 →
    block window 무한연장 차단(ts 누락→매스캔 새 이벤트 가드). 항상-on ingest 신뢰성."""
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("BTC hack", ts=now - 100 * 60, symbol="BTCUSDT")   # 최초: 100분 전
    g.register_event("BTC hack", ts=now, symbol="BTCUSDT")              # 재푸시(현재 ts)
    assert g.event_count == 1                                           # 중복 흡수(새 이벤트 X)
    # 최초 ts(100분 전) 보존 → window(hack 240분)는 최초 기준: +60분=160분<240 차단, +150분=250분>240 해제
    assert g.should_block_entry(now_ts=now + 60 * 60, symbol="BTCUSDT")[0] is True
    assert g.should_block_entry(now_ts=now + 150 * 60, symbol="BTCUSDT")[0] is False


def test_small_future_clock_skew_still_blocks():
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Major hack", ts=now + 0.2)
    blocked, _ = g.should_block_entry(now_ts=now)
    assert blocked is True


def test_no_block_low_impact_event():
    g = NewsSentimentGate()
    g.register_event("Regular market update", explicit_impact=10)
    blocked, _ = g.should_block_entry()
    assert blocked is False


def test_symbol_specific_event_blocks_only_symbol():
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("ETHUSDT hack", ts=now - 60, symbol="ETHUSDT")
    assert g.should_block_entry(now_ts=now, symbol="ETHUSDT")[0] is True
    assert g.should_block_entry(now_ts=now, symbol="BTCUSDT")[0] is False


def test_global_event_blocks_all_symbols():
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Major exchange hack drains funds", ts=now - 60)  # symbol=None, disaster
    assert g.should_block_entry(now_ts=now, symbol="ETHUSDT")[0] is True
    assert g.should_block_entry(now_ts=now, symbol="BTCUSDT")[0] is True


def test_explicit_window_override():
    """caller 의 window_min 명시는 카테고리 map 보다 우선(시그니처 계약 불변)."""
    g = NewsSentimentGate()
    now = time.time()
    g.register_event("Hack", ts=now - 50 * 60)   # category hack(240분) → 기본 차단
    assert g.should_block_entry(now_ts=now)[0] is True
    # 명시적 5분 window → category map 무시, out of range
    assert g.should_block_entry(now_ts=now, window_min=5)[0] is False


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


def test_ingest_social_events_disaster_registers_and_blocks():
    g = NewsSentimentGate()
    now = time.time()
    added = ingest_social_events(
        [
            {
                "headline": "Major crypto exchange hacked, funds stolen",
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
    assert ev.impact >= 70 and ev.category == "hack"


def test_ingest_skips_non_disaster_fp():
    """[FP 근본해소 2026-06-15] 외부 relevance 높은 *일반/비-disaster* 뉴스는 게이트 미등록 → 진입 무차단.
    과거 max(severity, relevance×20) 가 "Starlink"(relevance5→100)·"SEC lawsuit"(regulation) 를
    차단하던 FP 제거. severity(키워드)만, disaster(hack/delist/halt) 카테고리만 등록."""
    g = NewsSentimentGate()
    now = time.time()
    added = ingest_social_events(
        [
            {"headline": "Starlink connecting schools on remote islands", "impact": 5,
             "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat()},
            {"headline": "SEC files lawsuit against major crypto exchange", "impact": 5,
             "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat()},   # regulation=비-disaster
            {"headline": "BTC ETF approval imminent", "impact": 5,
             "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat()},   # approval=비-disaster
        ],
        gate=g,
    )
    assert added == 0                                   # 비-disaster 전부 미등록
    assert g.event_count == 0
    assert g.should_block_entry(now_ts=now)[0] is False  # 진입 무차단(FP 해소)


def test_ingest_social_events_deduplicates_cached_scan_payload():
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


# ── bot.py runtime hook (게이트 항상 활성) ───────────────────────────────

def test_bot_news_gate_helper_blocks_registered_event():
    import bot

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


def test_bot_ingests_snapshot_social_events_into_news_gate():
    import bot

    gate = get_default_gate()
    gate.clear()
    now = time.time()
    added = bot._ingest_news_gate_events_from_snapshots(
        [
            SimpleNamespace(
                social_events=(
                    {
                        "headline": "ETH protocol exploited, funds drained",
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
    assert "news_gate:hack" in reason   # "exploited/drained" = hack(disaster)


def test_bot_news_gate_helper_allows_other_symbol():
    import bot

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


def test_bot_news_gate_helper_fail_closed(monkeypatch):
    """[도리#6] enable 토글 폐기 후 — 평가실패는 무조건 fail-CLOSED(안전 레인)."""
    import bot
    import engine.risk.risk.news_sentiment_gate as ng

    class _BrokenGate:
        def should_block_entry(self, **kwargs):  # noqa: ANN001, ARG002
            raise RuntimeError("boom")

    monkeypatch.setattr(ng, "get_default_gate", lambda: _BrokenGate())
    blocked, reason = bot._evaluate_news_entry_gate(SimpleNamespace(symbol="BTCUSDT"))
    assert blocked is True
    assert reason == "news_gate_error:RuntimeError"
