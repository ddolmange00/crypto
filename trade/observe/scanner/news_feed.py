"""Multi-source crypto news ingestion (read-only) — CRYPTO_PROJECT.

Standalone news collector for the daily retro + (later) live decision/management
context. Merges:
  - Finnhub  (free key, FINNHUB_API_KEY env)  GET /api/v1/news?category=crypto
  - Direct RSS (Coindesk / Cointelegraph / Decrypt, no key)  via feedparser
  - cryptocurrency.cv (no key, supplementary)  GET /api/news

All items are normalized to NewsItem and **sanitized** (control-char strip,
length cap) so downstream LLM consumers treat them as UNTRUSTED data, never
instructions (prompt-injection guard). This module does NOT change any live
trading behavior — it only fetches + normalizes. Wiring into entry capture (N1)
and management LLM context (N2) is done separately.

Network failures degrade to empty lists (never raise). Mainnet/exchange public
GET is not involved here — these are public news endpoints.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

_TIMEOUT = 12
_UA = {"User-Agent": "CryptoProject/1.0"}

# symbol -> match keywords (lowercased). Strip quote suffix + add common names.
_SYMBOL_ALIASES: Dict[str, List[str]] = {
    "BTC": ["btc", "bitcoin"],
    "ETH": ["eth", "ethereum", "ether"],
    "SOL": ["sol", "solana"],
    "BNB": ["bnb", "binance coin"],
    "XRP": ["xrp", "ripple"],
    "DOGE": ["doge", "dogecoin"],
    "ADA": ["ada", "cardano"],
    "AVAX": ["avax", "avalanche"],
    "LINK": ["link", "chainlink"],
    "MATIC": ["matic", "polygon"],
}
_RSS_FEEDS = (
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
)
_FINNHUB_URL = "https://finnhub.io/api/v1/news?category=crypto&token="
_CV_URL = "https://cryptocurrency.cv/api/news"

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS_RE = re.compile(r"\s+")


@dataclass
class NewsItem:
    ts: str                 # ISO8601 UTC
    source: str             # outlet
    provider: str           # finnhub | rss | cryptocurrency.cv
    headline: str
    summary: str = ""
    url: str = ""
    symbols: List[str] = field(default_factory=list)  # matched base symbols

    def as_dict(self) -> Dict[str, object]:
        return {
            "ts": self.ts, "source": self.source, "provider": self.provider,
            "headline": self.headline, "summary": self.summary, "url": self.url,
            "symbols": self.symbols,
        }


def sanitize(text: object, cap: int = 400) -> str:
    """Strip control chars, collapse whitespace, cap length. Treat news as
    untrusted: this neutralizes hidden control sequences before any LLM sees it.
    (The LLM prompt boundary must additionally label it as data, not instruction.)"""
    s = "" if text is None else str(text)
    s = _CTRL_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    return s[:cap]


def _base_symbol(symbol: str) -> str:
    s = symbol.upper()
    for q in ("USDT", "USDC", "BUSD", "USD"):
        if s.endswith(q):
            return s[: -len(q)]
    return s


def _match_symbols(text: str, wanted: Optional[Sequence[str]]) -> List[str]:
    low = text.lower()
    matched = []
    bases = [_base_symbol(s) for s in wanted] if wanted else list(_SYMBOL_ALIASES.keys())
    for base in bases:
        kws = _SYMBOL_ALIASES.get(base, [base.lower()])
        if any(kw in low for kw in kws):
            matched.append(base)
    return matched


def _to_iso(value) -> str:
    """unix sec/ms or parseable string -> ISO8601 UTC; '' on failure."""
    if value is None:
        return ""
    try:
        if isinstance(value, (int, float)):
            v = float(value)
            if v > 1e12:  # ms
                v /= 1000.0
            return datetime.fromtimestamp(v, tz=timezone.utc).isoformat()
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return ""


def _get(url: str) -> Optional[bytes]:
    try:
        req = urllib.request.Request(url, headers=_UA)
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return resp.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None


def _finnhub_keys() -> List[str]:
    """Finnhub 키 목록(primary + 보조). 무료티어 60 calls/min 제한 → rate-limit 시 다음 키로 폴백.

    우선순위: FINNHUB_API_KEY → FINNHUB_API_KEY_2/_3 → FINNHUB_API_KEYS(csv). 중복 제거·순서 보존.
    """
    keys: List[str] = []
    for name in ("FINNHUB_API_KEY", "FINNHUB_API_KEY_2", "FINNHUB_API_KEY_3"):
        v = (os.getenv(name) or "").strip()
        if v and v not in keys:
            keys.append(v)
    for v in (os.getenv("FINNHUB_API_KEYS") or "").split(","):
        v = v.strip()
        if v and v not in keys:
            keys.append(v)
    return keys


def fetch_finnhub(limit: int = 60) -> List[NewsItem]:
    keys = _finnhub_keys()
    if not keys:
        return []
    # 키 순차 시도: rate-limit/에러(_get→None)면 다음 키로 폴백. 성공(raw 有)하면 사용.
    raw = None
    for key in keys:
        raw = _get(_FINNHUB_URL + key)
        if raw:
            break
    if not raw:
        return []
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return []
    items = []
    for it in (data or [])[:limit]:
        headline = sanitize(it.get("headline"))
        if not headline:
            continue
        items.append(NewsItem(
            ts=_to_iso(it.get("datetime")),
            source=sanitize(it.get("source"), 60) or "finnhub",
            provider="finnhub",
            headline=headline,
            summary=sanitize(it.get("summary")),
            url=str(it.get("url") or "")[:500],
        ))
    return items


def fetch_rss(feeds: Sequence[str] = _RSS_FEEDS, per_feed: int = 30) -> List[NewsItem]:
    try:
        import feedparser  # type: ignore
    except ImportError:
        return []
    items = []
    for feed in feeds:
        raw = _get(feed)
        if not raw:
            continue
        try:
            parsed = feedparser.parse(raw)
        except Exception:
            continue
        outlet = sanitize(getattr(parsed.feed, "title", ""), 60) or "rss"
        for e in parsed.entries[:per_feed]:
            headline = sanitize(getattr(e, "title", ""))
            if not headline:
                continue
            ts = getattr(e, "published", "") or getattr(e, "updated", "")
            items.append(NewsItem(
                ts=_to_iso(ts),
                source=outlet,
                provider="rss",
                headline=headline,
                summary=sanitize(getattr(e, "summary", "")),
                url=str(getattr(e, "link", "") or "")[:500],
            ))
    return items


def fetch_cryptocurrency_cv(limit: int = 50) -> List[NewsItem]:
    raw = _get(_CV_URL)
    if not raw:
        return []
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return []
    rows = data.get("items") or data.get("news") or data if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    items = []
    for it in rows[:limit]:
        if not isinstance(it, dict):
            continue
        headline = sanitize(it.get("title") or it.get("headline"))
        if not headline:
            continue
        items.append(NewsItem(
            ts=_to_iso(it.get("pubDate") or it.get("published") or it.get("datetime")),
            source=sanitize(it.get("source"), 60) or "cryptocurrency.cv",
            provider="cryptocurrency.cv",
            headline=headline,
            summary=sanitize(it.get("description") or it.get("summary")),
            url=str(it.get("link") or it.get("url") or "")[:500],
        ))
    return items


def get_recent_news(
    symbols: Optional[Sequence[str]] = None,
    *,
    use_finnhub: bool = True,
    use_rss: bool = True,
    use_cv: bool = False,
    limit: int = 40,
) -> List[NewsItem]:
    """Merge sources, tag matched symbols, dedup by headline, newest first.

    ``use_cv`` defaults False (supplementary/untrusted single-maintainer source).
    """
    pool: List[NewsItem] = []
    if use_finnhub:
        pool += fetch_finnhub()
    if use_rss:
        pool += fetch_rss()
    if use_cv:
        pool += fetch_cryptocurrency_cv()

    seen, out = set(), []
    for it in pool:
        key = it.headline.lower()[:120]
        if key in seen:
            continue
        seen.add(key)
        it.symbols = _match_symbols(it.headline + " " + it.summary, symbols)
        if symbols and not it.symbols:
            continue
        out.append(it)
    out.sort(key=lambda x: x.ts or "", reverse=True)
    return out[:limit]


# ── 모듈레벨 TTL 캐시 (per-symbol-key) ─────────────────────────────────────────
# get_recent_news() 는 호출마다 네트워크 fetch(내부 캐시 없음) → 스캔당 심볼별 호출 시 fetch 폭주.
# 라이브 소비처(N1 스냅샷/N2 관리LLM)는 반드시 본 캐시 경유. 키=(symbols, limit, flags), TTL 기본 180s.
_news_cache: Dict[Tuple, Tuple[float, List["NewsItem"]]] = {}
_news_cache_lock = threading.Lock()
_NEWS_CACHE_MAX = 64  # 키 폭주 가드(심볼조합 다양성 상한)


def _persist_news_pool(pool: List["NewsItem"]) -> None:
    """대시보드 '주요 뉴스' 패널용 스냅샷 영속(data/state/news_feed.json).

    전역 pool 이 새로 fetch 될 때(캐시 miss)에만 호출 → **추가 네트워크 0**, TTL(기본 180s)당
    최대 1회. 표시 전용·fail-soft·주문/전략 무영향. CRYPTO_NEWS_FEED_PERSIST_ENABLED=0 이면 비활성.
    """
    if os.getenv("CRYPTO_NEWS_FEED_PERSIST_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        from pathlib import Path as _Path
        from config.settings import PROJECT_ROOT as _ROOT
        try:
            _cap = int(os.getenv("CRYPTO_NEWS_FEED_PERSIST_LIMIT", "30"))
        except (TypeError, ValueError):
            _cap = 30
        payload = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "items": [it.as_dict() for it in (pool or [])[:_cap]],
        }
        p = _Path(_ROOT) / "data" / "state" / "news_feed.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:  # noqa: BLE001 — 표시용 영속 실패는 라이브 흐름 무영향
        pass


def get_recent_news_cached(
    symbols: Optional[Sequence[str]] = None,
    *,
    use_finnhub: bool = True,
    use_rss: bool = True,
    use_cv: bool = False,
    limit: int = 40,
    ttl_sec: float = 180.0,
) -> List["NewsItem"]:
    """get_recent_news() 의 TTL 캐시 래퍼 — fail-soft(fetch 예외 시 stale 또는 []).

    Codex S2 fanout 차단: 뉴스 소스(finnhub/rss)는 *전역*(심볼 무관 fetch 후 필터)이므로, 심볼별로
    캐시하면 첫 miss 시 심볼 수만큼 같은 소스를 중복 fetch. → **전역 pool 1회 fetch 캐시 + 심볼 in-memory
    필터**(스캔당 N심볼 → 1 fetch). 예외 흡수(stale 또는 []). flags 별로만 pool 키 분리."""
    pool_key = (None, bool(use_finnhub), bool(use_rss), bool(use_cv))
    now = time.time()
    pool: Optional[List["NewsItem"]] = None
    with _news_cache_lock:
        hit = _news_cache.get(pool_key)
        if hit is not None and (now - hit[0]) < ttl_sec:
            pool = hit[1]
    if pool is None:
        try:
            # 전역 pool(심볼=None → 모든 alias 매칭). limit 넉넉히(심볼별 필터 후 limit 적용).
            pool = get_recent_news(None, use_finnhub=use_finnhub, use_rss=use_rss,
                                   use_cv=use_cv, limit=200)
        except Exception:  # noqa: BLE001 — 네트워크/파싱 실패는 흡수(라이브 흐름 무영향)
            with _news_cache_lock:
                stale = _news_cache.get(pool_key)
            pool = stale[1] if stale is not None else []
        else:
            with _news_cache_lock:
                _news_cache[pool_key] = (now, pool)
            _persist_news_pool(pool)   # 대시보드 스냅샷(fetch 직후 1회·표시 전용)
    if not symbols:
        return pool[:limit]
    bases = {_base_symbol(s) for s in symbols}
    out = [it for it in pool if bases & set(it.symbols or ())]  # 요청 심볼 매칭만
    return out[:limit]


def _main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Crypto news ingestion (read-only)")
    ap.add_argument("--symbol", action="append", help="filter symbol (repeatable), e.g. BTCUSDT")
    ap.add_argument("--cv", action="store_true", help="also use cryptocurrency.cv (supplementary)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    news = get_recent_news(args.symbol, use_cv=args.cv)
    if args.json:
        print(json.dumps([n.as_dict() for n in news], ensure_ascii=False, indent=2))
    else:
        by_provider: Dict[str, int] = {}
        for n in news:
            by_provider[n.provider] = by_provider.get(n.provider, 0) + 1
        print(f"news items: {len(news)} | providers: {by_provider}")
        for n in news[:12]:
            print(f"  [{n.ts[:16]}] ({n.provider}/{n.source}) {n.symbols} {n.headline[:90]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
