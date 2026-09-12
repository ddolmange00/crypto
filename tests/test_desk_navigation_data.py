"""Navigation projection contracts, with every source replaced by local fixtures."""
import threading

import pytest

from scripts.ops import desk_data


@pytest.fixture
def market_sources(monkeypatch):
    monkeypatch.setattr(desk_data, "_CACHE", {})
    monkeypatch.setattr(desk_data, "_CACHE_REASONS", {})
    monkeypatch.setattr(desk_data, "desk_lane_freshness", lambda lane: {})
    monkeypatch.setattr(desk_data, "_calendar", lambda: [])
    monkeypatch.setattr(desk_data, "_us_indices", lambda: [])
    monkeypatch.setattr(desk_data, "_crypto_board", lambda: [])
    monkeypatch.setattr(desk_data, "_btc_dominance", lambda: {})
    monkeypatch.setattr(desk_data, "bot_news", lambda reader: None)
    monkeypatch.setattr(desk_data, "_news", lambda: [])


def test_saved_news_skips_rss_and_preserves_full_items(market_sources, monkeypatch):
    news = [{"title": "saved", "seq": 12, "ts": "2026-09-10T00:00:00Z", "impact": {"score": 2}}]
    monkeypatch.setattr(desk_data, "bot_news", lambda reader: news)
    def unused():
        pytest.fail("RSS must not run when saved news is usable")
    monkeypatch.setattr(desk_data, "_news", unused)
    payload = desk_data.markets_payload(object())
    assert payload["news"] == news
    assert "section_failures" not in payload


def test_empty_saved_news_uses_rss_and_failure_reason(market_sources, monkeypatch):
    monkeypatch.setattr(desk_data, "_news", lambda: [{"title": "RSS"}])
    assert desk_data.markets_payload(object())["news"] == [{"title": "RSS"}]
    desk_data._CACHE.clear()
    def failed():
        raise OSError("fixture RSS unavailable")
    monkeypatch.setattr(desk_data, "_news", failed)
    payload = desk_data.markets_payload(object())
    assert payload["news"] is None
    assert "fixture RSS unavailable" in payload["section_failures"]["news"]


def test_independent_quotes_join_before_return_with_section_failures(market_sources, monkeypatch):
    barrier = threading.Barrier(3)
    # Cache striping can intentionally serialize colliding keys. Distinct test
    # locks exercise orchestration independently of randomized Python hashes.
    locks = {key: threading.RLock() for key in ("us_indices", "crypto_board", "btc_dominance", "news", "macro_calendar")}
    monkeypatch.setattr(desk_data, "_cache_key_lock", locks.__getitem__)
    def quote(value, error=False):
        barrier.wait(timeout=3)
        if error:
            raise OSError("fixture global unavailable")
        return value
    monkeypatch.setattr(desk_data, "_us_indices", lambda: quote([{"source_time": "US"}]))
    monkeypatch.setattr(desk_data, "_crypto_board", lambda: quote([{"source_time": "crypto"}]))
    monkeypatch.setattr(desk_data, "_btc_dominance", lambda: quote(None, True))
    payload = desk_data.markets_payload(object())
    assert payload["us_indices"] == [{"source_time": "US"}]
    assert payload["crypto"] == [{"source_time": "crypto"}]
    assert payload["global"] is None
    assert "fixture global unavailable" in payload["section_failures"]["global"]
