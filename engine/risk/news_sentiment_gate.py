"""IMP-C3 (2026-05-25) — News / Sentiment 게이트.

뉴스 키워드 매칭 + impact score 누적. high-impact 이벤트 ±N분 진입 차단.

설계 단순화:
    1. ``register_event(headline, ts, [symbol], [explicit_score])`` 으로 직접
       이벤트 푸시.
    2. ``ingest_social_events(...)`` 는 기존 ``SocialMonitorClient`` 출력
       (NewsAPI / CryptoPanic / Nitter RSS)을 gate 이벤트로 변환한다.
    3. 키워드 자동 분류:
        - "hack", "exploit", "stolen"            → impact 80 (extreme)
        - "SEC", "lawsuit", "regulat", "ban"     → impact 60
        - "halt", "outage", "downtime"           → impact 70
        - "approve", "approval", "ETF"           → impact 50  (긍정 신호도 변동성↑)
        - "delist", "bankruptcy"                 → impact 75
    4. ``should_block_entry(ts, symbol=None)`` → window 안 high-impact 이벤트 있으면 True.
       window 는 카테고리별 차등(_CATEGORY_WINDOW_MIN — 변동성 회복시간 논리: hack/delist=open-ended,
       macro=point-in-time). caller 가 window_min 명시 시 그것 우선(시그니처 계약 불변).
    5. [방향 재설계 2026-06-15, 도리#6] enable 토글 없음 — 게이트 항상 활성(데이터=항상 ingest).
       mainnet 실거래만 차단. news=방향무관 안전 레인(롱·숏 무관 변동성 차단, 도리#1 enforce 허용).

env (수치만 — enable 토글 아님):
    CRYPTO_NEWS_BLOCK_WINDOW_MIN    (default 30, 카테고리 미매칭 fallback)
    CRYPTO_NEWS_MIN_IMPACT          (default 50)
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = int(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def get_block_window_min() -> int:
    return _env_int("CRYPTO_NEWS_BLOCK_WINDOW_MIN", 30)


def get_min_impact() -> int:
    return _env_int("CRYPTO_NEWS_MIN_IMPACT", 50)


# 카테고리별 차단 window(분) — 변동성 회복시간 *논리* 추정(데이터-게이팅 아님, 도리#2; 수치조정
# 허용, 도리#6). point-in-time(macro/approval=발표직후 집중) vs open-ended(hack/delist=유동성
# 영구증발, 시간~일). 미매칭 카테고리(external "social" 등)는 get_block_window_min() fallback.
# caller 가 should_block_entry(window_min=...) 명시 시 그것이 우선(시그니처 계약 불변).
_CATEGORY_WINDOW_MIN = {
    "hack": 240,
    "delist": 240,
    "halt": 120,
    "regulation": 120,
    "macro": 30,
    "approval": 30,
}

# 중복 dedup TTL(초) — 동일 normalized headline+symbol 재푸시(매 스캔 ingest)가 새 이벤트로 쌓여
# block window 를 무한 연장하는 것 차단(특히 timestamp 누락→_coerce_event_ts 가 time.time() 으로
# 매 스캔 달라지는 경우, Codex S2 2026-06-15 — ingest 항상-on 전환의 신뢰성 가드). 매칭 시 *최초*
# occurrence 의 ts 보존(window=최초 발생 기준). max 카테고리 window(240분)보다 길게(6h).
_DEDUP_TTL_SEC = 6 * 3600


# Impact 키워드 매핑 — 순서 중요 (먼저 매칭되는 카테고리 우선)
_KEYWORD_IMPACT: List[Tuple[re.Pattern, int, str]] = [
    (re.compile(r"\b(hack|exploit|stolen|drained)\b", re.IGNORECASE), 80, "hack"),
    (re.compile(r"\b(delist|delisting|bankruptcy|insolvency)\b", re.IGNORECASE), 75, "delist"),
    (re.compile(r"\b(halt|outage|downtime|suspend)\b", re.IGNORECASE), 70, "halt"),
    (re.compile(r"\b(SEC|lawsuit|regulat\w*|ban\b|crackdown)\b", re.IGNORECASE), 60, "regulation"),
    (re.compile(r"\b(approve|approval|ETF\b)\b", re.IGNORECASE), 50, "approval"),
    (re.compile(r"\b(FOMC|CPI|NFP)\b", re.IGNORECASE), 55, "macro"),
]


def classify_headline(headline: str) -> Tuple[int, str]:
    """헤드라인 → (impact_score, category). 미매칭 시 (0, "none")."""
    if not headline:
        return 0, "none"
    text = headline.strip()
    for pat, score, cat in _KEYWORD_IMPACT:
        if pat.search(text):
            return score, cat
    return 0, "none"


@dataclass
class NewsEvent:
    """푸시된 뉴스 이벤트."""
    headline: str
    ts: float                       # epoch sec
    impact: int                     # 0~100
    category: str                   # hack/regulation/halt/approval/macro/none
    symbol: Optional[str] = None    # 특정 심볼 한정 이벤트 (None=전체)


class NewsSentimentGate:
    """뉴스 이벤트 저장소 + window 기반 진입 차단 게이트.

    Thread-safe. ring-buffer 100 events (memory cap).
    """

    def __init__(self, *, max_events: int = 100) -> None:
        self._lock = threading.Lock()
        self._events: List[NewsEvent] = []
        self._max_events = max_events

    def register_event(
        self,
        headline: str,
        ts: Optional[float] = None,
        symbol: Optional[str] = None,
        explicit_impact: Optional[int] = None,
        explicit_category: Optional[str] = None,
    ) -> NewsEvent:
        if ts is None:
            ts = time.time()
        impact, category = classify_headline(headline)
        if explicit_impact is not None:
            impact = int(explicit_impact)
        if explicit_category is not None:
            category = explicit_category
        normalized_headline = " ".join(str(headline or "").split())[:200]
        normalized_symbol = symbol.upper() if symbol else None
        ev = NewsEvent(
            headline=normalized_headline,
            ts=float(ts),
            impact=impact,
            category=category,
            symbol=normalized_symbol,
        )
        with self._lock:
            for existing in reversed(self._events[-50:]):
                if (
                    existing.headline == ev.headline
                    and existing.symbol == ev.symbol
                    and abs(existing.ts - ev.ts) < _DEDUP_TTL_SEC
                ):
                    return existing   # 최초 occurrence 보존(window 연장 차단)
            self._events.append(ev)
            if len(self._events) > self._max_events:
                # 오래된 이벤트 trim (FIFO)
                self._events = self._events[-self._max_events:]
        if impact >= get_min_impact():
            logger.warning(
                "[news_gate] high-impact event registered: %s (impact=%d category=%s sym=%s)",
                headline[:80], impact, category, symbol or "ALL",
            )
        return ev

    def should_block_entry(
        self,
        now_ts: Optional[float] = None,
        symbol: Optional[str] = None,
        *,
        window_min: Optional[int] = None,
        min_impact: Optional[int] = None,
    ) -> Tuple[bool, Optional[NewsEvent]]:
        """진입 차단 여부. window 안 high-impact 이벤트 있으면 True.

        Args:
            now_ts: 현재 epoch sec. None 이면 time.time().
            symbol: 특정 심볼 한정 (None=전체). 이벤트 symbol 매칭 또는 None(전체) 이벤트.

        Returns:
            (block: bool, triggering_event: Optional[NewsEvent])
        """
        if now_ts is None:
            now_ts = time.time()
        threshold = min_impact if min_impact is not None else get_min_impact()
        target_sym = symbol.upper() if symbol else None
        # 최근 이벤트 우선 (역순 스캔)
        with self._lock:
            evs = list(self._events)
        for ev in reversed(evs):
            age = now_ts - ev.ts
            if age < -60:
                continue
            if age < 0:
                age = 0
            # 카테고리별 차단 window(분→초). caller override(window_min) 우선, 없으면 category map,
            # 미매칭 카테고리는 get_block_window_min() fallback.
            ev_win_sec = (
                window_min if window_min is not None
                else _CATEGORY_WINDOW_MIN.get(ev.category, get_block_window_min())
            ) * 60
            if age > ev_win_sec:
                continue
            if ev.impact < threshold:
                continue
            # symbol 매칭: 이벤트 symbol=None (전체 영향) 또는 target_sym 일치
            if ev.symbol is not None and target_sym is not None and ev.symbol != target_sym:
                continue
            return True, ev
        return False, None

    def recent_events(self, *, limit: int = 10) -> List[NewsEvent]:
        with self._lock:
            return list(self._events[-limit:])

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    @property
    def event_count(self) -> int:
        with self._lock:
            return len(self._events)


# ── module-level singleton (bot.py 단일 인스턴스) ────────────────────────

_default_gate: Optional[NewsSentimentGate] = None
_default_lock = threading.Lock()


def get_default_gate() -> NewsSentimentGate:
    global _default_gate
    if _default_gate is None:
        with _default_lock:
            if _default_gate is None:
                _default_gate = NewsSentimentGate()
    return _default_gate


def ingest_social_events(
    events: List[dict],
    *,
    gate: Optional[NewsSentimentGate] = None,
) -> int:
    """Ingest `SocialMonitorClient.get_social_events()` output into news gate.

    Existing social/news API clients use impact 1-5, while NewsSentimentGate
    uses 0-100. We normalize 1-5 scores by multiplying by 20 and keep headline
    keyword classification as an additional floor.
    """
    target = gate or get_default_gate()
    added = 0
    for raw in events or []:
        if not isinstance(raw, dict):
            continue
        headline = str(raw.get("headline") or raw.get("title") or "").strip()
        if not headline:
            continue
        classified_impact, classified_category = classify_headline(headline)
        impact = max(classified_impact, _normalize_external_impact(raw.get("impact")))
        if impact < get_min_impact():
            continue
        category = (
            classified_category
            if classified_category != "none"
            else str(raw.get("topic") or raw.get("source") or "social")
        )
        before = target.event_count
        target.register_event(
            headline,
            ts=_coerce_event_ts(raw.get("timestamp")),
            symbol=_extract_symbol(raw),
            explicit_impact=impact,
            explicit_category=category,
        )
        if target.event_count > before:
            added += 1
    return added


def _normalize_external_impact(value: object) -> int:
    try:
        impact = float(value or 0)
    except (TypeError, ValueError):
        return 0
    if impact <= 0:
        return 0
    if impact <= 5:
        return int(round(impact * 20))
    return int(round(min(100.0, impact)))


def _coerce_event_ts(value: object) -> float:
    if value is None:
        return time.time()
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return time.time()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        normalized = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return time.time()


def _extract_symbol(event: dict) -> Optional[str]:
    for key in ("symbol", "ticker"):
        value = event.get(key)
        if value:
            return str(value).upper()
    currency = event.get("currency") or event.get("currencies")
    if isinstance(currency, str) and currency.strip():
        token = currency.split(",")[0].strip().upper()
        return token if token.endswith("USDT") else f"{token}USDT"
    if isinstance(currency, (list, tuple)) and currency:
        first = currency[0]
        if isinstance(first, dict):
            token = str(first.get("code") or first.get("symbol") or "").strip().upper()
        else:
            token = str(first or "").strip().upper()
        if token:
            return token if token.endswith("USDT") else f"{token}USDT"
    return None


__all__ = (
    "NewsEvent",
    "NewsSentimentGate",
    "classify_headline",
    "ingest_social_events",
    "get_block_window_min",
    "get_min_impact",
    "get_default_gate",
)
