"""Social media and news shock monitor.

Tracks market-moving statements from key figures (Trump, Elon Musk, Fed Chair)
and crypto-relevant news headlines.

Data sources (prioritized by reliability):
1. NewsAPI (free tier: 100 req/day developer — set NEWS_API_KEY env var)
2. Nitter RSS feeds for Twitter (set NITTER_BASE_URL for custom instance)
3. CryptoPanic API (free tier — set CRYPTOPANIC_API_KEY for better coverage)

Returns events in the format expected by engine.observe.analysis.market_bias.social_bias:
    {
        "speaker": str,          # "trump" | "elon musk" | "powell" | ""
        "author": str,
        "topic": str,
        "direction": str,        # "risk_on" | "risk_off" | ""
        "sentiment": float,      # -1.0 to 1.0
        "impact": int,           # 1-5
        "timestamp": str,        # ISO-8601
        "headline": str,
        "source": str,
        "ttl_minutes": int,
    }
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

_DEFAULT_TIMEOUT = 8

# NewsAPI endpoint
_NEWSAPI_BASE = "https://newsapi.org/v2/everything"

# CryptoPanic endpoint
_CRYPTOPANIC_BASE = "https://cryptopanic.com/api/v1/posts"

# Nitter public instances (try in order)
_NITTER_INSTANCES = [
    "https://nitter.net",
    "https://nitter.privacydev.net",
    "https://nitter.poast.org",
]

# Accounts to monitor via Nitter RSS
_TWITTER_ACCOUNTS = {
    "realDonaldTrump": "trump",
    "elonmusk": "elon musk",
    "federalreserve": "powell",
}

# Keywords that indicate crypto-relevant content
# Refs: #89 SEC/CFTC 규제, #90 Fed speech calendar — 키워드 확장 (Step 19b)
_BULLISH_KEYWORDS = frozenset([
    "bitcoin", "btc", "crypto", "strategic reserve", "crypto friendly",
    "rate cut", "fed pivot", "stimulus", "deregulation", "pro crypto",
    "hodl", "moon", "bull", "doge",
    # SEC/규제 우호 키워드 (#89)
    "sec approve", "etf approval", "bitcoin etf", "crypto etf",
    "sab 121 repeal", "clarity act", "fit21",
    # Fed 비둘기파 키워드 (#90)
    "powell dovish", "rate pause", "qe", "balance sheet expansion",
    "soft landing",
])

_BEARISH_KEYWORDS = frozenset([
    "ban crypto", "crypto ban", "tariff", "sanction", "rate hike",
    "crackdown", "regulate crypto", "sec crypto", "cftc", "cbdc ban",
    "inflation", "recession", "bear",
    # SEC/규제 적대 키워드 (#89)
    "sec lawsuit", "sec enforcement", "wells notice", "sec sue",
    "cftc fine", "cease and desist",
    # Fed 매파 키워드 (#90)
    "powell hawkish", "higher for longer", "qt", "balance sheet runoff",
    "fed minutes hawkish", "fomc hike",
])

_HIGH_IMPACT_TOPICS = frozenset([
    "exchange_halt", "stablecoin_depeg", "major_hack", "regulatory_ban",
])


class SocialMonitorClient:
    """Monitors social media and news for market-moving crypto events.

    All sources are optional — the client degrades gracefully if keys are
    absent or network fails. Results are cached for 5 minutes.
    """

    def __init__(self, cache_ttl_seconds: int = 300) -> None:
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self._news_api_key: Optional[str] = os.getenv("NEWS_API_KEY")
        self._cryptopanic_key: Optional[str] = os.getenv("CRYPTOPANIC_API_KEY")
        self._nitter_base: str = os.getenv("NITTER_BASE_URL", "")

    def get_social_events(self, lookback_hours: int = 2) -> List[Dict[str, Any]]:
        """Return recent social/news events within lookback_hours."""
        key = f"social:{lookback_hours}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached

        events: List[Dict[str, Any]] = []

        if self._news_api_key:
            events.extend(self._fetch_newsapi(lookback_hours))

        if self._cryptopanic_key:
            events.extend(self._fetch_cryptopanic())

        # Nitter RSS (no key required, but instance may be down)
        nitter_events = self._fetch_nitter_rss(lookback_hours)
        events.extend(nitter_events)

        # Deduplicate by headline similarity
        events = _deduplicate(events)

        # TTL 만료 필터링: timestamp 기준으로 ttl_minutes 초과 이벤트 제거
        now_utc = datetime.now(timezone.utc)
        valid_events = []
        for e in events:
            ts = _parse_iso(e.get("timestamp"))
            if ts is None:
                valid_events.append(e)
                continue
            age_minutes = (now_utc - ts).total_seconds() / 60
            ttl = e.get("ttl_minutes", 90)
            if 0 <= age_minutes <= ttl:   # 미래 timestamp(음수 age=clock오차/오기록) 제외 — lookahead 차단
                valid_events.append(e)
        events = valid_events

        self._set_cache(key, events)
        return events

    # ------------------------------------------------------------------
    # NewsAPI
    # ------------------------------------------------------------------

    def _fetch_newsapi(self, lookback_hours: int) -> List[Dict[str, Any]]:
        if not self._news_api_key:
            return []
        query = (
            "bitcoin OR ethereum OR crypto OR BTC OR ETH OR "
            "\"federal reserve\" OR \"rate decision\" OR "
            "\"Trump crypto\" OR \"Elon Musk bitcoin\""
        )
        params = urllib.parse.urlencode({
            "q": query,
            "language": "en",
            "sortBy": "publishedAt",
            "pageSize": "20",
            "apiKey": self._news_api_key,
        })
        url = f"{_NEWSAPI_BASE}?{params}"
        raw = self._http_get(url)
        if not raw or "articles" not in raw:
            return []

        events: List[Dict[str, Any]] = []
        now = datetime.now(timezone.utc)
        for article in raw["articles"][:20]:
            published = _parse_iso(article.get("publishedAt"))
            if published is None:
                continue
            age_hours = (now - published).total_seconds() / 3600
            if age_hours > lookback_hours:
                continue
            headline = article.get("title") or ""
            speaker, direction, sentiment, impact = _classify_headline(headline)
            if direction == "" and abs(sentiment) < 0.3:
                continue
            events.append({
                "speaker": speaker,
                "author": article.get("source", {}).get("name", ""),
                "topic": _extract_topic(headline),
                "direction": direction,
                "sentiment": round(sentiment, 2),
                "impact": impact,
                "timestamp": published.isoformat(),
                "headline": headline[:200],
                "source": "newsapi",
                "ttl_minutes": 90,
            })
        return events

    # ------------------------------------------------------------------
    # CryptoPanic
    # ------------------------------------------------------------------

    def _fetch_cryptopanic(self) -> List[Dict[str, Any]]:
        if not self._cryptopanic_key:
            return []
        params = urllib.parse.urlencode({
            "auth_token": self._cryptopanic_key,
            "filter": "important",
            "currencies": "BTC,ETH",
            "public": "true",
        })
        url = f"{_CRYPTOPANIC_BASE}/?{params}"
        raw = self._http_get(url)
        if not raw or "results" not in raw:
            return []

        events: List[Dict[str, Any]] = []
        now = datetime.now(timezone.utc)
        for post in raw["results"][:15]:
            published = _parse_iso(post.get("published_at") or post.get("created_at"))
            if published is None:
                continue
            age_hours = (now - published).total_seconds() / 3600
            if age_hours > 2:
                continue
            headline = post.get("title") or ""
            votes = post.get("votes") or {}
            bullish = int(votes.get("positive", 0) or 0)
            bearish = int(votes.get("negative", 0) or 0)
            total = bullish + bearish
            if total > 0:
                sentiment = (bullish - bearish) / total
            else:
                _, _, sentiment, _ = _classify_headline(headline)
            direction = "risk_on" if sentiment > 0.3 else ("risk_off" if sentiment < -0.3 else "")
            impact = 4 if post.get("kind") == "news" and total > 10 else 2
            if direction == "":
                continue
            events.append({
                "speaker": "",
                "author": "CryptoPanic",
                "topic": "crypto_news",
                "direction": direction,
                "sentiment": round(sentiment, 2),
                "impact": impact,
                "timestamp": published.isoformat(),
                "headline": headline[:200],
                "source": "cryptopanic",
                "currencies": _extract_cryptopanic_currencies(post),
                "ttl_minutes": 90,
            })
        return events

    # ------------------------------------------------------------------
    # Nitter RSS (Twitter scraping)
    # ------------------------------------------------------------------

    def _fetch_nitter_rss(self, lookback_hours: int) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        base = self._nitter_base or self._find_live_nitter()
        if not base:
            return events

        now = datetime.now(timezone.utc)
        for username, speaker_name in _TWITTER_ACCOUNTS.items():
            url = f"{base}/{username}/rss"
            xml = self._http_get_raw(url)
            if not xml:
                continue
            items = _parse_rss_items(xml)
            for item in items[:10]:
                published = _parse_iso(item.get("pubDate"))
                if published is None:
                    continue
                age_hours = (now - published).total_seconds() / 3600
                if age_hours > lookback_hours:
                    continue
                headline = _strip_html(item.get("title") or item.get("description") or "")
                _, direction, sentiment, impact = _classify_headline(headline)
                if direction == "" and speaker_name not in {"trump", "elon musk"}:
                    continue
                # Trump and Elon always get logged even if classification is neutral
                if speaker_name in {"trump", "elon musk"} and direction == "":
                    direction = ""
                    sentiment = 0.0
                    impact = 3
                events.append({
                    "speaker": speaker_name,
                    "author": f"@{username}",
                    "topic": _extract_topic(headline),
                    "direction": direction,
                    "sentiment": round(sentiment, 2),
                    "impact": impact,
                    "timestamp": published.isoformat(),
                    "headline": headline[:200],
                    "source": "nitter",
                    "ttl_minutes": 90,
                })

        return events

    def _find_live_nitter(self) -> Optional[str]:
        for instance in _NITTER_INSTANCES:
            raw = self._http_get_raw(f"{instance}/elonmusk/rss", timeout=4)
            if raw and b"<rss" in raw:
                return instance
        return None

    # ------------------------------------------------------------------
    # HTTP helpers
    # ------------------------------------------------------------------

    def _http_get(self, url: str) -> Any:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "CryptoProject/1.0"},
            )
            with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT) as resp:
                return json.loads(resp.read().decode())
        except Exception:  # noqa: BLE001
            return None

    def _http_get_raw(self, url: str, timeout: int = _DEFAULT_TIMEOUT) -> Optional[bytes]:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "CryptoProject/1.0"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception:  # noqa: BLE001
            return None

    def _get_cache(self, key: str) -> Any:
        entry = self._cache.get(key)
        if entry is None:
            return None
        ts, value = entry
        if time.monotonic() - ts > self._cache_ttl:
            del self._cache[key]
            return None
        return value

    def _set_cache(self, key: str, value: Any) -> None:
        self._cache[key] = (time.monotonic(), value)


# ------------------------------------------------------------------
# Classification helpers
# ------------------------------------------------------------------

def _classify_headline(text: str) -> Tuple[str, str, float, int]:
    """Returns (speaker, direction, sentiment, impact)."""
    lower = text.lower()
    speaker = ""
    if "trump" in lower:
        speaker = "trump"
    elif "elon musk" in lower or "@elonmusk" in lower:
        speaker = "elon musk"
    elif "powell" in lower or "federal reserve" in lower or "fed chair" in lower:
        speaker = "powell"

    bullish_hits = sum(1 for kw in _BULLISH_KEYWORDS if kw in lower)
    bearish_hits = sum(1 for kw in _BEARISH_KEYWORDS if kw in lower)
    total_hits = bullish_hits + bearish_hits

    if total_hits == 0:
        return speaker, "", 0.0, 2

    sentiment = (bullish_hits - bearish_hits) / total_hits
    direction = ""
    if sentiment >= 0.3:
        direction = "risk_on"
    elif sentiment <= -0.3:
        direction = "risk_off"

    is_major = speaker in {"trump", "elon musk", "powell"}
    impact = 4 if is_major else (3 if total_hits >= 3 else 2)

    return speaker, direction, round(sentiment, 2), impact


def _extract_topic(text: str) -> str:
    lower = text.lower()
    for topic in _HIGH_IMPACT_TOPICS:
        if topic.replace("_", " ") in lower or topic in lower:
            return topic
    if "trump" in lower:
        return "trump_tweet"
    if "musk" in lower or "elon" in lower:
        return "musk_tweet"
    if "powell" in lower or "fed" in lower:
        return "fed_speech"
    if "cpi" in lower or "inflation" in lower:
        return "cpi"
    if "fomc" in lower or "rate decision" in lower:
        return "fomc"
    return "crypto_news"


def _extract_cryptopanic_currencies(post: Dict[str, Any]) -> str:
    currencies = post.get("currencies")
    if not isinstance(currencies, list):
        return ""
    codes: List[str] = []
    for row in currencies:
        if isinstance(row, dict):
            code = str(row.get("code") or row.get("symbol") or "").strip().upper()
        else:
            code = str(row or "").strip().upper()
        if code and code not in codes:
            codes.append(code)
    return ",".join(codes)


def _parse_iso(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    # Handle RFC 2822 dates from RSS (e.g. "Thu, 15 May 2025 12:00:00 +0000")
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)   # 무offset RFC2822→aware 강제(naive 빼기 TypeError 차단)
    except Exception:
        pass
    try:
        normalized = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_rss_items(xml: bytes) -> List[Dict[str, str]]:
    """Very lightweight RSS item parser — no external dependencies."""
    text = xml.decode("utf-8", errors="replace")
    items: List[Dict[str, str]] = []
    for item_match in re.finditer(r"<item>(.*?)</item>", text, re.DOTALL):
        item_text = item_match.group(1)
        item: Dict[str, str] = {}
        for tag in ("title", "description", "pubDate", "link"):
            m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", item_text, re.DOTALL)
            if m:
                item[tag] = m.group(1).strip()
        if item:
            items.append(item)
    return items


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", text).strip()


def _deduplicate(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: List[str] = []
    unique: List[Dict[str, Any]] = []
    for event in events:
        headline = (event.get("headline") or "")[:80].lower()
        is_dup = any(
            _headline_similarity(headline, s) > 0.7 for s in seen
        )
        if not is_dup:
            seen.append(headline)
            unique.append(event)
    return unique


def _headline_similarity(a: str, b: str) -> float:
    words_a = set(a.split())
    words_b = set(b.split())
    if not words_a or not words_b:
        return 0.0
    intersection = words_a & words_b
    union = words_a | words_b
    return len(intersection) / len(union)
