"""AB-0025 (2026-06-09) — 뉴스 high-severity → scenario force-refresh 트리거 평가.

주인님 /goal: "시장이 갑자기 급변하거나 뉴스가 발생하면 30분마다 하던걸 바로 시장분석 다시."
AB-0021 이 급변(immediate)·구조전환 force-refresh 메커니즘을 완성했고, 본 모듈이 **뉴스 경로**를
연결한다(IMP-375 동적 시나리오 카탈로그 G-FORCEREFRESH 의 뉴스 갭).

데이터 흐름:
    snapshot.news (N1, CRYPTO_NEWS_FEED_ENABLED — news_feed.NewsItem.as_dict tuple)
      → headline → news_sentiment_gate.classify_headline(severity 0~100)
      → impact >= min_impact 면 force-refresh 트리거 후보
      → per-headline dedup(TTL) 통과분만 반환.

순수 평가 모듈: 트리거 후보를 **반환만** 한다. 실제 부수효과(journal 기록 / orchestrator
``request_scenario_refresh`` 호출)는 bot.py 배선부(``_maybe_news_force_refresh``)가 mode 에 따라
결정한다(reversal_entry_gate / support_resistance_gate 와 동일한 "순수 eval + bot.py 배선" 패턴).

observe-first: default mode=observe → bot.py 가 journal 기록만(행동 무변경). enforce 는 데이터
채점 + Codex + 승인 후에만(codex_delegation §3 관리경로·learning-loop 게이트).

안전 불변:
    - 본 모듈은 진입 게이트(``news_sentiment_gate.should_block_entry``)·``events.py`` 의
      ``news_sentiment`` 도먼트를 건드리지 않는다(읽기 전용 텍스트 분류만).
    - ``request_scenario_refresh``(AB-0021)는 risk-neutral(scenario cache 갱신; 주문/SL/사이징
      무변경) — bot.py 배선부가 enforce 에서만 호출.

env:
    CRYPTO_NEWS_FORCE_REFRESH_MODE     off|observe|enforce  (default observe)
    CRYPTO_NEWS_REFRESH_MIN_IMPACT     int (default 70 = hack80/delist75/halt70 tier;
                                        entry-gate CRYPTO_NEWS_MIN_IMPACT 와 분리)
    CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC  int (default 21600 = 6h 헤드라인 관련성 수명;
                                        구 180s=news_feed 캐시 TTL 과 충돌→매 캐시주기 재발화 버그)
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence

logger = logging.getLogger(__name__)

_DEFAULT_MIN_IMPACT = 70
# dedup TTL: "고심각 헤드라인 1건당 force-refresh 1회"가 목표. 헤드라인은 news_feed 에 수 시간
# 잔존(관측: 동일 헤드라인 3h+ 노출) → TTL 은 *fetch 캐시*(180s)가 아니라 *헤드라인 관련성 수명*에
# 맞춰야 한다. (구 180s = AB-0025 enforce 채점에서 동일 헤드라인 57회/3h 재발화 = TTL≈스캔간격이라
# 매 스캔 만료 → 영구 재발화 버그. enforce 였으면 LLM 폭주. 2026-06-09 observe 가 적발.)
_DEFAULT_DEDUP_TTL_SEC = 21600.0  # 6h — 헤드라인 관련성 수명. 진짜 새 전개는 새 헤드라인=새 키로 재발화.
_SEEN_MAX = 512


def news_refresh_mode() -> str:
    """AB-0025 트리거 모드: off | observe | enforce (default observe)."""
    raw = os.getenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", "observe").strip().lower()
    if raw in ("off", "0", "false", "no", ""):
        return "off"
    if raw == "enforce":
        return "enforce"
    return "observe"


def news_refresh_min_impact() -> int:
    """severity 임계 (default 70). entry-gate CRYPTO_NEWS_MIN_IMPACT 와 별개."""
    raw = os.getenv("CRYPTO_NEWS_REFRESH_MIN_IMPACT")
    if raw is None or raw.strip() == "":
        return _DEFAULT_MIN_IMPACT
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_MIN_IMPACT
    return v if v > 0 else _DEFAULT_MIN_IMPACT


def _negative_filter_enabled() -> bool:
    """defensive-news FP 필터 ON/OFF. 기본 ON(precision 개선, **force-refresh 경로 한정**).

    env ``CRYPTO_NEWS_REFRESH_NEGATIVE_FILTER_ENABLED``. =0 면 기존 동작(필터 없음=byte-identical).
    """
    return os.getenv("CRYPTO_NEWS_REFRESH_NEGATIVE_FILTER_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


# 위협이 *방어/무산/해결*됐음을 시사하는 키워드(고정밀 — FN 최소화 의도로 *좁게* 유지).
# ⚠️ recovered/returns/secured/patched 는 일부러 *제외*: active-exploit 사후 문구("stolen funds
#   recovered", "white hat returns funds after $Xm drained")와 충돌해 FN 을 키운다(독립 감사 2026-06-09).
_DEFENSIVE_PATTERN = re.compile(
    r"\b(rescues?|rescued|white[\s-]?hat|averted|thwart(?:ed|s)?|foil(?:ed|s)?)\b",
    re.IGNORECASE,
)


def is_defensive_news(headline: str) -> bool:
    """헤드라인이 위협 방어/무산 어휘(rescue/white-hat/averted/thwarted/foiled)를 담는가.

    의도: force-refresh FP 제거 — AB-0025 enforce 채점 관측 "Yuga Labs **Rescues** Dozens of
    Ethereum NFTs From **Exploit**" 가 hack/80 FP(라이브 feed precision ~33%, FP 2/3 rescue 패턴).

    ⚠️ **알려진 recall hole(독립 감사 2026-06-09 반증):** 이 어휘는 *방어*만 시사하지 않는다 —
    대형 exploit 의 지배적 표현이 부분복구형("white hat returns $200M but $100M still **drained**",
    "exploit **averted** but $10M already **stolen**")이라 **real loss 인데도 필터됨 = FN**. 즉
    "활성 위협은 이 단어를 안 쓴다"는 전제는 *틀렸다*.

    이 FN 이 허용되는 이유는 필터가 안전해서가 *아니라* **경로가 risk-neutral 이기 때문**:
    본 함수는 **force-refresh(observe) 경로 전용**이고 그 enforce 액션조차 ``request_scenario_refresh``
    (scenario 재분석 worker 기상)뿐 — 주문/SL/포지션 0. 따라서 FN 비용 = *scenario 재분석 지연*뿐.
    엔트리 게이트(``should_block_entry``)는 **공유 ``classify_headline``(미변경)만** 쓰므로 본 필터와
    코드상 무관(= 엔트리 FN 위험은 "이 필터가 안전"이 아니라 "별개 경로"라서 0).

    ⛔ **enforce 승격 전 필수:** M4 회고로 *실제 FP/FN 율*을 채점(이 recall hole 의 실빈도) — 키워드셋
    확장(recovered/returns 류)은 FN 을 키우므로 금물. precision 의 주력 레버는 이 어휘셋이 아니라
    impact≥임계 + dedup TTL 이다.
    """
    return bool(_DEFENSIVE_PATTERN.search(headline or ""))


def _dedup_ttl_sec() -> float:
    raw = os.getenv("CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC")
    if raw is None or raw.strip() == "":
        return _DEFAULT_DEDUP_TTL_SEC
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return _DEFAULT_DEDUP_TTL_SEC
    return v if v > 0 else _DEFAULT_DEDUP_TTL_SEC


@dataclass(frozen=True)
class NewsRefreshTrigger:
    """high-severity 뉴스 트리거 후보 (1 headline)."""
    symbol: Optional[str]      # snapshot.symbol (None=불명)
    headline: str              # 정규화(whitespace collapse)·trim(200) 헤드라인
    impact: int                # classify_headline severity 0~100
    category: str              # hack/delist/halt/regulation/approval/macro
    provider: str              # 뉴스 출처(provider/source)


# ── per-headline dedup seen-set (TTL) — 같은 헤드라인 반복 발화 차단 ──────────
# 스캔은 수 초 주기 + news_feed 가 동일 뉴스를 TTL(180s) 동안 재노출 → dedup 없으면
# 한 헤드라인이 매 스캔마다 재발화. (symbol, headline) 키로 TTL 1회만 통과.
_seen: dict = {}
_seen_lock = threading.Lock()


def reset_dedup() -> None:
    """테스트/재시작용 — seen-set 초기화."""
    with _seen_lock:
        _seen.clear()


def _dedup_check_and_mark(key: str, now_ts: float, ttl: float) -> bool:
    """True 면 최근(≤ttl)에 본 헤드라인(중복) → skip. False 면 신규(등록 완료)."""
    with _seen_lock:
        # bounded growth(하드 캡): cap 초과 시 ① 만료분 prune → ② 그래도 초과면 oldest 축출.
        # ②는 TTL 내 유니크 헤드라인이 cap 초과(비현실적: impact≥임계 헤드라인 512건/TTL)인
        # overflow 에서만 발동. 축출된 헤드라인 재발화는 risk-neutral(force-refresh 트리거뿐)이라 무해.
        if len(_seen) > _SEEN_MAX:
            for k in [k for k, t in _seen.items() if now_ts - t > ttl]:
                _seen.pop(k, None)
            if len(_seen) > _SEEN_MAX:
                for k, _ts in sorted(_seen.items(), key=lambda kv: kv[1])[: len(_seen) - _SEEN_MAX]:
                    _seen.pop(k, None)
        prev = _seen.get(key)
        if prev is not None and (now_ts - prev) <= ttl:
            return True
        _seen[key] = now_ts
        return False


def evaluate_news_triggers(
    snapshots: Sequence[Any],
    *,
    now_ts: Optional[float] = None,
    min_impact: Optional[int] = None,
    dedup: bool = True,
    defensive_filter: Optional[bool] = None,
) -> List[NewsRefreshTrigger]:
    """snapshot.news 에서 high-severity 뉴스 트리거 후보 추출 (순수 평가, 부수효과 없음).

    Args:
        snapshots: MarketSnapshot 시퀀스(.news / .symbol 사용).
        now_ts: 현재 epoch sec(테스트 주입용). None=time.time().
        min_impact: severity 임계 override. None=env(default 70).
        dedup: per-headline TTL dedup 적용 여부(테스트용 False 가능).

    Returns:
        중복 제외 high-severity 트리거 리스트(impact 내림차순).
    """
    from engine.risk.risk.news_sentiment_gate import classify_headline

    if now_ts is None:
        now_ts = time.time()
    threshold = min_impact if min_impact is not None else news_refresh_min_impact()
    ttl = _dedup_ttl_sec()
    apply_defensive = _negative_filter_enabled() if defensive_filter is None else defensive_filter

    triggers: List[NewsRefreshTrigger] = []
    for snap in snapshots or ():
        news_items = getattr(snap, "news", ()) or ()
        sym = str(getattr(snap, "symbol", "") or "").upper() or None
        for item in news_items:
            if not isinstance(item, dict):
                continue
            headline = str(item.get("headline") or "").strip()
            if not headline:
                continue
            impact, category = classify_headline(headline)
            if impact < threshold:
                continue
            # defensive-news FP 필터(force-refresh 전용): 위협 방어/무산/해결 헤드라인은 활성 위협이
            # 아니므로 skip. dedup 前에 둬 FP 가 dedup 슬롯도 안 먹게 한다.
            if apply_defensive and is_defensive_news(headline):
                logger.debug("[news_refresh] defensive-news FP filtered (impact=%d): %s", impact, headline[:80])
                continue
            norm = " ".join(headline.split())[:200]
            if dedup:
                dedup_key = f"{sym or 'ALL'}::{norm}"
                if _dedup_check_and_mark(dedup_key, now_ts, ttl):
                    continue
            provider = str(item.get("provider") or item.get("source") or "").strip()
            triggers.append(NewsRefreshTrigger(
                symbol=sym,
                headline=norm,
                impact=impact,
                category=category,
                provider=provider,
            ))
    triggers.sort(key=lambda t: t.impact, reverse=True)
    return triggers


__all__ = (
    "NewsRefreshTrigger",
    "news_refresh_mode",
    "news_refresh_min_impact",
    "evaluate_news_triggers",
    "is_defensive_news",
    "reset_dedup",
)
