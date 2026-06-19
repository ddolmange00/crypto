"""engine/observe/scanner/news_classifier.py — 뉴스 선별 + 호재/악재 판단 SSOT (코어, 2026-06-15).

[뉴스 시스템 재설계, 대표님 승인] 흩어진 분류를 단일 진실원으로 수렴:
  - severity/category: ``news_sentiment_gate.classify_headline`` 재사용(키워드 변동성 충격).
  - direction/sentiment/speaker: ``social_monitor_client._classify_headline`` 로직 이식(호재/악재).
  - relevance: 신규 분리축(타깃 관련성 — 과거 severity 와 융합되어 FP[Starlink relevance3→차단] 발생).

핵심 = **relevance(관련성) ⊥ severity(변동성/충격) ⊥ direction(호재/악재) 직교 3축 분리.**

소비자(대표님 모델 — 진입 *방향* 게이트 아님, 도리#1):
  (A) 추세: daily_bias 소프트 맥락(캡, 방향 veto X). (B) 관리: adaptive exit·LLM 매니저 청산타이밍.
진입 안전차단(재난 hack/delist/halt)은 ``news_sentiment_gate`` 가 별도 담당(이 코어는 분류만).

키워드 1차(동기·결정론적). LLM 2차 정교화(S3)는 후속 — 본 코어 출력을 입력으로 받는다.
순수 분류(주문/상태 변경 0).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from engine.risk.risk.news_sentiment_gate import classify_headline

# 호재/악재 방향 키워드 — social_monitor_client._classify_headline 에서 *이식*(SSOT 수렴).
# S2 에서 social_monitor_client 가 본 코어를 사용하도록 전환(중복 제거). 포팅 충실성 = byte-identical.
_BULLISH_KEYWORDS = frozenset([
    "bitcoin", "btc", "crypto", "strategic reserve", "crypto friendly",
    "rate cut", "fed pivot", "stimulus", "deregulation", "pro crypto",
    "hodl", "moon", "bull", "doge",
    "sec approve", "etf approval", "bitcoin etf", "crypto etf",
    "sab 121 repeal", "clarity act", "fit21",
    "powell dovish", "rate pause", "qe", "balance sheet expansion",
    "soft landing",
])
_BEARISH_KEYWORDS = frozenset([
    "ban crypto", "crypto ban", "tariff", "sanction", "rate hike",
    "crackdown", "regulate crypto", "sec crypto", "cftc", "cbdc ban",
    "inflation", "recession", "bear",
    "sec lawsuit", "sec enforcement", "wells notice", "sec sue",
    "cftc fine", "cease and desist",
    "powell hawkish", "higher for longer", "qt", "balance sheet runoff",
    "fed minutes hawkish", "fomc hike",
])
_MAJOR_SPEAKERS = ("trump", "elon musk", "powell")

# 출처 신뢰도 tier (1=tier-1 outlet, 2=aggregator, 3=social/unknown).
_TIER1_SOURCES = frozenset({"reuters", "bloomberg", "coindesk", "theblock", "wsj", "ft"})
_TIER2_SOURCES = frozenset({"newsapi", "cryptopanic", "cointelegraph", "decrypt"})

# 심볼 별칭(relevance 매칭) — 헤드라인은 보통 풀네임("Bitcoin")을 쓴다.
_SYMBOL_ALIASES = {
    "BTC": ("btc", "bitcoin"), "ETH": ("eth", "ethereum"), "SOL": ("sol", "solana"),
    "XRP": ("xrp", "ripple"), "DOGE": ("doge", "dogecoin"), "BNB": ("bnb", "binance coin"),
    "ADA": ("ada", "cardano"), "AVAX": ("avax", "avalanche"),
}


@dataclass(frozen=True)
class NewsAssessment:
    """단일 헤드라인의 직교 다축 평가. 소비자는 필요한 축만 읽는다."""
    headline: str
    direction: str          # "bullish" | "bearish" | "neutral" (호재/악재)
    sentiment: float        # -1.0..1.0 (방향 강도)
    confidence: float       # 0.0..1.0 (분류 신뢰도 = source_tier × hit-strength)
    impact: int             # 0..100 severity (키워드 변동성 충격 — relevance 아님)
    relevance: float        # 0.0..1.0 (타깃 관련성 — severity 와 직교)
    category: str           # hack|delist|halt|regulation|macro|approval|none
    speaker: str            # trump|elon musk|powell|"" (major speaker)
    source_tier: int        # 1|2|3
    symbols: Tuple[str, ...]  # 관련 심볼(있으면)


def _classify_direction(headline: str) -> Tuple[str, str, float, int]:
    """호재/악재 방향 분류 — social_monitor_client._classify_headline 충실 이식.

    반환 (direction[bullish/bearish/neutral], speaker, sentiment[-1..1], hit_count).
    ⚠️ social_monitor_client 출력(risk_on/risk_off)과의 매핑: bullish↔risk_on, bearish↔risk_off.
    """
    lower = (headline or "").lower()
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
        return "neutral", speaker, 0.0, 0
    sentiment = (bullish_hits - bearish_hits) / total_hits
    if sentiment >= 0.3:
        direction = "bullish"
    elif sentiment <= -0.3:
        direction = "bearish"
    else:
        direction = "neutral"
    return direction, speaker, round(sentiment, 2), total_hits


def _source_tier(source: Optional[str]) -> int:
    s = (source or "").strip().lower()
    if not s:
        return 3
    if any(t in s for t in _TIER1_SOURCES):
        return 1
    if any(t in s for t in _TIER2_SOURCES):
        return 2
    return 3


def _relevance(headline: str, symbols: Tuple[str, ...], external_relevance: Optional[float],
               direction_hits: int) -> float:
    """타깃 관련성(0..1) — *severity 와 직교*. 심볼 직접언급 + 외부 relevance + 방향 키워드 hit 수.

    severity(변동성)와 분리 = FP 근본해소(일반뉴스는 relevance 높아도 severity 0 → 안전게이트 미발화).
    """
    lower = (headline or "").lower()
    rel = 0.0
    # 심볼 직접 언급(티커 또는 풀네임 별칭, 예: 'BTC'/'bitcoin') → 강한 관련성
    for sym in symbols:
        base = sym.replace("USDT", "").replace("USD", "").upper()
        aliases = _SYMBOL_ALIASES.get(base, (base.lower(),))
        if any(a and a in lower for a in aliases):
            rel = max(rel, 0.8)
    # 크립토 일반 키워드 hit → 중간 관련성
    if direction_hits > 0:
        rel = max(rel, min(0.6, 0.3 + 0.1 * direction_hits))
    # 외부 제공 relevance(1~5 또는 0~1) 정규화 병합(severity 로 승격 안 함 — relevance 축 전용)
    if external_relevance is not None:
        try:
            ext = float(external_relevance)
            ext = ext / 5.0 if ext > 1.0 else ext      # 1~5 척도면 0~1 로
            rel = max(rel, max(0.0, min(1.0, ext)))
        except (TypeError, ValueError):
            pass
    return round(rel, 2)


def assess_headline(
    headline: str,
    *,
    source: Optional[str] = None,
    external_relevance: Optional[float] = None,
    symbols: Tuple[str, ...] = (),
) -> NewsAssessment:
    """헤드라인 → 직교 다축 NewsAssessment(키워드 1차). 빈 입력도 안전(neutral/0)."""
    headline = str(headline or "")
    severity, category = classify_headline(headline)           # 변동성 충격(키워드)
    direction, speaker, sentiment, hits = _classify_direction(headline)  # 호재/악재
    tier = _source_tier(source)
    relevance = _relevance(headline, symbols, external_relevance, hits)
    # confidence = source 신뢰도(tier1=1.0/tier2=0.7/tier3=0.5) × 방향 hit-strength(0.5~1.0).
    tier_w = {1: 1.0, 2: 0.7, 3: 0.5}.get(tier, 0.5)
    hit_w = 1.0 if hits >= 3 else (0.75 if hits == 2 else (0.55 if hits == 1 else 0.0))
    confidence = round(tier_w * hit_w, 2) if direction != "neutral" else 0.0
    return NewsAssessment(
        headline=headline[:200],
        direction=direction,
        sentiment=sentiment,
        confidence=confidence,
        impact=severity,
        relevance=relevance,
        category=category,
        speaker=speaker,
        source_tier=tier,
        symbols=tuple(symbols),
    )


def assess_batch(items: List[dict]) -> List[NewsAssessment]:
    """dict 리스트(SocialMonitorClient/news_feed 형식) → NewsAssessment 리스트.

    각 item 키: headline/title · source · impact(외부 relevance 1~5) · symbol/symbols/currency.
    누락은 graceful(빈 헤드라인은 neutral assessment). 분류만(필터링/dedup 은 소비자 책임).
    """
    out: List[NewsAssessment] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        headline = str(raw.get("headline") or raw.get("title") or "")
        syms = _extract_symbols(raw)
        out.append(assess_headline(
            headline,
            source=raw.get("source"),
            external_relevance=raw.get("impact"),
            symbols=syms,
        ))
    return out


def _extract_symbols(raw: dict) -> Tuple[str, ...]:
    """item 의 symbol/symbols/currency/currencies 에서 심볼 추출(USDT 정규화)."""
    syms: List[str] = []
    for key in ("symbol", "ticker"):
        v = raw.get(key)
        if v:
            syms.append(_norm_symbol(str(v)))
    for key in ("symbols", "currencies"):
        v = raw.get(key)
        if isinstance(v, (list, tuple)):
            for it in v:
                if isinstance(it, dict):
                    tok = it.get("code") or it.get("symbol")
                else:
                    tok = it
                if tok:
                    syms.append(_norm_symbol(str(tok)))
    cur = raw.get("currency")
    if isinstance(cur, str) and cur.strip():
        syms.append(_norm_symbol(cur))
    # dedup 보존순서
    seen = set()
    uniq = []
    for s in syms:
        if s and s not in seen:
            seen.add(s)
            uniq.append(s)
    return tuple(uniq)


def _norm_symbol(token: str) -> str:
    t = token.strip().upper()
    if not t:
        return ""
    return t if t.endswith(("USDT", "USD")) else f"{t}USDT"


__all__ = ["NewsAssessment", "assess_headline", "assess_batch"]
