"""crypto_etl.sources.text_feeds + crypto_etl.text_events (PLAN I38-d): RSS/Atom parsing (stdlib XML only, no
network), CORE-symbol tagging, dedupe-on-append. No network calls in this file."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from crypto_etl import text_events
from crypto_etl.sources.text_feeds import FeedSource, RawTextEvent, TextFeedError, parse_feed

RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
<item>
  <title>Bitcoin ETF sees record inflow</title>
  <link>https://example.com/a</link>
  <guid>https://example.com/a</guid>
  <pubDate>Mon, 01 Sep 2026 12:30:00 GMT</pubDate>
  <description>BTC ETF inflows hit a new high this week.</description>
</item>
<item>
  <title>Local weather report</title>
  <link>https://example.com/b</link>
  <pubDate>Mon, 01 Sep 2026 13:00:00 GMT</pubDate>
  <description>No crypto content here.</description>
</item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
<entry>
  <title>FOMC statement released</title>
  <link href="https://example.com/fomc"/>
  <published>2026-09-01T18:00:00Z</published>
  <summary>The Federal Reserve held rates steady.</summary>
</entry>
</feed>"""


def test_parse_rss_items() -> None:
    events = parse_feed(FeedSource("test", "https://example.com/rss", "CRYPTO"), RSS)
    assert len(events) == 2
    assert events[0].headline == "Bitcoin ETF sees record inflow"
    assert events[0].url == "https://example.com/a"
    expected = int(dt.datetime(2026, 9, 1, 12, 30, tzinfo=dt.timezone.utc).timestamp() * 1_000_000)
    assert events[0].published_at_us == expected


def test_parse_atom_entries() -> None:
    events = parse_feed(FeedSource("test", "https://example.com/atom", "MACRO"), ATOM)
    assert len(events) == 1
    assert events[0].headline == "FOMC statement released"
    assert events[0].url == "https://example.com/fomc"


def test_malformed_xml_raises_text_feed_error() -> None:
    try:
        parse_feed(FeedSource("test", "https://example.com/bad", "CRYPTO"), b"not xml <<<")
    except TextFeedError:
        return
    raise AssertionError("expected TextFeedError")


def test_tag_instrument_ids_matches_whole_words_only() -> None:
    assert text_events.tag_instrument_ids("Bitcoin ETF inflow", "BTC price up") == ["BTC"]
    assert text_events.tag_instrument_ids("Ethereum and Solana rally", "") == ["ETH", "SOL"]
    assert text_events.tag_instrument_ids("Nothing relevant here", "") == []
    # "sol" must not match inside another word (e.g. "solution").
    assert text_events.tag_instrument_ids("A solution to the problem", "") == []


def test_append_events_dedupes_by_url(tmp_path: Path) -> None:
    lake_root = tmp_path / "lake"
    event = RawTextEvent("coindesk", "CRYPTO", "Bitcoin news", "BTC summary", "https://example.com/a", 1_000_000)
    path, sha1, added1 = text_events.append_events(lake_root, [event], now_us=2_000_000)
    assert added1 == 1
    _, sha2, added2 = text_events.append_events(lake_root, [event], now_us=3_000_000)
    assert added2 == 0
    assert sha1 == sha2
    document = text_events.read_artifact(lake_root)
    assert len(document["events"]) == 1
    assert document["events"][0]["instrument_ids"] == ["BTC"]
    assert path.exists()


def test_finnhub_error_never_carries_the_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error
    import urllib.request

    from crypto_etl.sources import text_feeds

    def refuse(request, timeout):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(text_feeds.TextFeedError) as caught:
        text_feeds.fetch_finnhub_news("crypto", "SECRET-KEY-123")
    assert "SECRET-KEY-123" not in str(caught.value)
