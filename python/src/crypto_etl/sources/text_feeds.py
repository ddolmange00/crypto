"""Free, legitimate forward text-event sources (PLAN I38-d): official RSS/Atom feeds and the Finnhub news
endpoint. GET-only, read-only, no scraping of pages that forbid it — every source below is the outlet's own
officially published distribution feed, not a page scrape.

**Sources** (:data:`OFFICIAL_FEEDS`): CoinDesk, Cointelegraph, Decrypt (crypto news outlets' own RSS) · the Federal
Reserve's press-release RSS (FOMC statements land here) · the SEC's press-release RSS (enforcement/rulemaking
notices relevant to crypto regulation, STRATEGY §18-1 "규제"). Finnhub (:func:`fetch_finnhub_news`) reuses the
``FINNHUB_API_KEY`` env var already read by Arm A's macro collector (``00_auto_trade/.../macro_endpoints.py``
``/api/v1/news``); the key is never logged or returned.

**Parsing**: stdlib ``xml.etree.ElementTree`` only (RSS 2.0 ``<item>`` and Atom ``<entry>``), no template
rendering of untrusted content. A malformed feed raises :class:`TextFeedError` for that source only — one bad
feed does not stop the others (module-level :func:`collect_all` catches per-source).
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

USER_AGENT = "crypto-etl-text/0.1 (research; read-only; contact: local)"
REQUEST_TIMEOUT_S = 15.0
_MAX_RESPONSE_BYTES = 5_000_000

ATOM_NS = "{http://www.w3.org/2005/Atom}"


class TextFeedError(RuntimeError):
    """A single source's fetch or parse failed."""


@dataclass(frozen=True)
class FeedSource:
    source_id: str
    url: str
    market: str  # "CRYPTO" | "MACRO"


#: Official outlet feeds only (module doc). `# unverified initial` URLs, re-verify if a source 404s.
OFFICIAL_FEEDS: tuple[FeedSource, ...] = (
    FeedSource("coindesk", "https://www.coindesk.com/arc/outboundfeeds/rss/", "CRYPTO"),
    FeedSource("cointelegraph", "https://cointelegraph.com/rss", "CRYPTO"),
    FeedSource("decrypt", "https://decrypt.co/feed", "CRYPTO"),
    FeedSource("fed_press", "https://www.federalreserve.gov/feeds/press_all.xml", "MACRO"),
    FeedSource("sec_press", "https://www.sec.gov/news/pressreleases.rss", "MACRO"),
)


@dataclass(frozen=True)
class RawTextEvent:
    source_id: str
    market: str
    headline: str
    summary: str
    url: str
    published_at_us: int | None  # None = the feed gave no parseable date


def _get(url: str, *, label: str, headers: dict[str, str] | None = None) -> bytes:
    """`label` names the request in every error instead of `url` (a Finnhub URL carries the API key)."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_S) as response:
            body = response.read(_MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise TextFeedError(f"{label}: HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise TextFeedError(f"{label}: {type(error).__name__}: {error}") from None
    if len(body) > _MAX_RESPONSE_BYTES:
        raise TextFeedError(f"{label}: response exceeded {_MAX_RESPONSE_BYTES} bytes")
    return body


def _parse_date(text: str | None) -> int | None:
    if not text:
        return None
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return int(parsed.astimezone(dt.timezone.utc).timestamp() * 1_000_000)


def _text(node: ET.Element | None) -> str:
    return (node.text or "").strip() if node is not None else ""


def parse_feed(source: FeedSource, body: bytes) -> list[RawTextEvent]:
    """RSS 2.0 ``<item>`` or Atom ``<entry>`` (module doc); raises :class:`TextFeedError` on malformed XML."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as error:
        raise TextFeedError(f"{source.source_id}: malformed XML: {error}") from None
    events: list[RawTextEvent] = []
    items = root.findall(".//item")
    if items:
        for item in items:
            link = _text(item.find("link")) or _text(item.find("guid"))
            events.append(
                RawTextEvent(
                    source_id=source.source_id,
                    market=source.market,
                    headline=_text(item.find("title")),
                    summary=_text(item.find("description")),
                    url=link,
                    published_at_us=_parse_date(_text(item.find("pubDate"))),
                )
            )
        return events
    for entry in root.findall(f"{ATOM_NS}entry"):
        link_node = entry.find(f"{ATOM_NS}link")
        link = link_node.get("href", "") if link_node is not None else ""
        published = _text(entry.find(f"{ATOM_NS}published")) or _text(entry.find(f"{ATOM_NS}updated"))
        events.append(
            RawTextEvent(
                source_id=source.source_id,
                market=source.market,
                headline=_text(entry.find(f"{ATOM_NS}title")),
                summary=_text(entry.find(f"{ATOM_NS}summary")),
                url=link,
                published_at_us=_parse_date(published),
            )
        )
    return events


def fetch_feed(source: FeedSource) -> list[RawTextEvent]:
    return parse_feed(source, _get(source.url, label=source.url))


def fetch_finnhub_news(category: str, api_key: str) -> list[RawTextEvent]:
    """``GET https://finnhub.io/api/v1/news?category=<category>&token=<key>`` (module doc); ``category`` is
    ``"crypto"`` or ``"general"``. The key is read by the caller from ``FINNHUB_API_KEY`` and never logged."""
    if category not in ("crypto", "general"):
        raise TextFeedError(f"unsupported Finnhub news category {category!r}")
    url = "https://finnhub.io/api/v1/news?" + urllib.parse.urlencode({"category": category, "token": api_key})
    try:
        document = json.loads(_get(url, label=f"finnhub {category}"))
    except json.JSONDecodeError as error:
        raise TextFeedError(f"finnhub {category}: invalid JSON: {error}") from None
    if not isinstance(document, list):
        raise TextFeedError(f"finnhub {category}: expected a JSON array")
    market = "CRYPTO" if category == "crypto" else "MACRO"
    events = []
    for row in document:
        if not isinstance(row, dict):
            continue
        published = row.get("datetime")
        published_at_us = int(published) * 1_000_000 if isinstance(published, (int, float)) else None
        events.append(
            RawTextEvent(
                source_id=f"finnhub_{category}",
                market=market,
                headline=str(row.get("headline") or ""),
                summary=str(row.get("summary") or ""),
                url=str(row.get("url") or ""),
                published_at_us=published_at_us,
            )
        )
    return events


__all__ = [
    "OFFICIAL_FEEDS",
    "FeedSource",
    "RawTextEvent",
    "TextFeedError",
    "collect_all",
    "fetch_feed",
    "fetch_finnhub_news",
    "parse_feed",
]


def collect_all(*, finnhub_api_key: str | None) -> tuple[list[RawTextEvent], dict[str, str]]:
    """Every official feed plus Finnhub (crypto + general) if a key is given; ``(events, errors by source)`` — one
    source's failure does not stop the others (module doc)."""
    events: list[RawTextEvent] = []
    errors: dict[str, str] = {}
    for source in OFFICIAL_FEEDS:
        try:
            events.extend(fetch_feed(source))
        except TextFeedError as error:
            errors[source.source_id] = str(error)
    if finnhub_api_key:
        for category in ("crypto", "general"):
            try:
                events.extend(fetch_finnhub_news(category, finnhub_api_key))
            except TextFeedError as error:
                errors[f"finnhub_{category}"] = str(error)
    return events, errors
