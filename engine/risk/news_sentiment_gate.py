"""News 진입 안전게이트 — **재난-안전 전용**(뉴스 소비모델 재설계 2026-06-15, 대표님 승인).

거래소 해킹·상장폐지·거래중지 같은 *예측불가 점프변동성* 이벤트 발생 시 ±N분 신규진입을 잠시 막는다
(방향무관 안전레인, kill_switch 동급). 진입 시점 뉴스의 *방향* 예측력은 ≈0(priced-in/lag)이라 일반/
긍정/규제/매크로 뉴스로 진입을 막지 않는다 — 호재/악재 *방향* 가치는 추세(daily_bias)·청산(adaptive
exit/LLM 매니저)이 news_classifier 코어를 통해 소비.

설계:
    1. ``register_event(headline, ts, [symbol], [impact])`` 직접 푸시.
    2. ``ingest_social_events(...)`` = SocialMonitorClient(NewsAPI/CryptoPanic/Nitter) 출력 중
       **disaster 카테고리(hack/delist/halt)만** 키워드 severity 로 등록(외부 relevance 미승격 = FP 근본해소).
    3. 키워드 severity 분류(classify_headline): hack 80 · delist/bankruptcy 75 · halt/outage 70
       (= disaster, 진입차단) / regulation 60 · macro 55 · approval 50 (= 비-disaster, 게이트 미등록,
       추세/관리 소비자가 social_events 직접 소비).
    4. ``should_block_entry(ts, symbol=None)`` → window 안 disaster 이벤트 있으면 True.
       window 는 카테고리별 차등(_CATEGORY_WINDOW_MIN: hack/delist 240·halt 120분 — 회복시간 논리).
       caller window_min 명시 시 그것 우선(시그니처 계약 불변).
    5. [도리#6] enable 토글 없음 — 게이트 항상 활성(데이터=항상 ingest). mainnet 실거래만 차단.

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
# disaster(진입차단) 카테고리만 — 비-disaster(regulation/macro/approval)는 게이트 미등록이라 dead.
_CATEGORY_WINDOW_MIN = {
    "hack": 240,
    "delist": 240,
    "halt": 120,
}

# 중복 dedup TTL(초) — 동일 normalized headline+symbol 재푸시(매 스캔 ingest)가 새 이벤트로 쌓여
# block window 를 무한 연장하는 것 차단(특히 timestamp 누락→_coerce_event_ts 가 time.time() 으로
# 매 스캔 달라지는 경우, Codex S2 2026-06-15 — ingest 항상-on 전환의 신뢰성 가드). 매칭 시 *최초*
# occurrence 의 ts 보존(window=최초 발생 기준). max 카테고리 window(240분)보다 길게(6h).
_DEDUP_TTL_SEC = 6 * 3600

# [뉴스 소비모델 재설계 2026-06-15, 대표님 승인] 이 게이트 = **재난-안전 전용**(진입 잠시차단).
# 진입 시점 뉴스 예측력 ≈0(priced-in/lag) → 일반/긍정/규제/매크로 뉴스로 진입차단은 정당성 없음.
# *예측불가 점프변동성* 이벤트(거래소 hack·상장폐지·거래중지)만 신규진입을 잠시 막는다(방향무관 안전레인,
# kill_switch 동급, 도리#1: 방향 veto 아님). 매크로(FOMC/CPI)·규제·승인의 변동성은 daily_bias
# (VIX/FOMC stand-down) + 추세/관리 소비자가 다룬다(news_classifier 코어). 호재/악재 *방향* 가치는
# 진입게이트가 아니라 추세(daily_bias)·청산(adaptive exit/LLM 매니저)에서 소비.
_DISASTER_CATEGORIES = frozenset({"hack", "delist", "halt"})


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
            # 재난-안전 전용(2026-06-15): hack/delist/halt(점프변동성)만 진입차단. ingest 가 이미
            # disaster-only 지만, register_event 직접호출(테스트/외부)이 비-disaster 를 넣어도 차단 안 함.
            if ev.category not in _DISASTER_CATEGORIES:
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
    """Ingest `SocialMonitorClient.get_social_events()` output into the news gate.

    [재설계 2026-06-15] 게이트 = **재난-안전 전용** → *키워드 severity 분류*(classify_headline)가
    disaster 카테고리(hack/delist/halt)로 판정한 이벤트만 등록한다. 외부 relevance(impact 1~5)는
    severity 로 *승격하지 않는다*(과거 max(severity, relevance×20) 가 일반뉴스 "Starlink"(relevance3
    →60)를 차단하던 FP 근본 — 제거). 호재/악재 *방향*·일반뉴스는 게이트를 거치지 않고 소비자(추세
    daily_bias / 관리 adaptive exit·LLM 매니저)가 snapshot.social_events 를 직접 소비한다.
    ⚠️ 알려진 잔여 FN(대표님 승인 trade-off): classify_headline 키워드를 못 맞히는 *novel 표현* 해킹은
    미등록(=미차단). 안전레인이라 FN(놓친 차단)은 진입 허용=기회, 실거래 자금손실 아님(섀도우).
    """
    target = gate or get_default_gate()
    added = 0
    for raw in events or []:
        if not isinstance(raw, dict):
            continue
        headline = str(raw.get("headline") or raw.get("title") or "").strip()
        if not headline:
            continue
        severity, category = classify_headline(headline)   # 키워드 severity 만(외부 relevance 미승격)
        if category not in _DISASTER_CATEGORIES:            # 재난-안전 전용: hack/delist/halt 만 등록
            continue
        if severity < get_min_impact():                     # disaster 는 항상 ≥70≥50, 방어적 floor
            continue
        before = target.event_count
        target.register_event(
            headline,
            ts=_coerce_event_ts(raw.get("timestamp")),
            symbol=_extract_symbol(raw),
            explicit_impact=severity,
            explicit_category=category,
        )
        if target.event_count > before:
            added += 1
    return added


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
