"""Deterministic crypto news severity — the JUDGMENT plane for headlines (2026-07-22).

WHY THIS IS DETERMINISTIC AND NOT AN LLM. Headlines reach a *sizing* decision here, so the mapping
from text to severity must be reproducible, auditable, and replayable: the same headline at the same
instant must always yield the same severity, in a backtest and in production alike. An LLM
interpretation of the news is display-only and lives elsewhere — it never reaches an order. This is
the standing split 대표님 approved: deterministic classifiers feed trading, LLM prose feeds the eye.

WHAT IT MEASURES. Not sentiment, not direction — **hazard**. A headline is scored by whether it
describes the kind of event that historically precedes a violent, gap-prone repricing where our
stop geometry stops being trustworthy (an exchange failing, a large exploit, an enforcement action,
a stablecoin losing its peg). We deliberately do NOT try to infer "bullish/bearish": direction from
headline text is exactly the sort of guess that produces confident nonsense. Hazard is the honest,
narrow question a keyword classifier can actually answer, and hazard is what sizing needs.

HOW IT IS CONSUMED. ``severity`` shrinks the entry notional through the SAME lever the macro event
axis uses (``RiskLimits.target_notional_fraction``) — see ``app/entry_execution``. Under the
inverted sizing this is the correct lever: shrinking the notional widens the stop for a given risk
budget, which is what you want going into a violent tape. It never flips direction and never blocks
an exit — hazard makes us SMALLER, never trapped.

PRECISION DISCIPLINE. Matching is on word boundaries over a normalized string, so "hackathon" does
not match "hack" and "banking" does not match "ban" — substring matching on a headline feed is a
false-positive machine, and a false CRITICAL silently halves every order. Phrases that only carry
hazard in combination (e.g. "SEC" alone is routine) require a co-occurring hazard verb.

FRESHNESS. Only headlines published within ``max_age`` count: a three-day-old exploit story is
history, not a live hazard. Freshness uses the vendor's ``published_at``, and the caller must have
already applied the point-in-time ``observed_at <= as_of`` ceiling when reading the store.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Iterable, Optional, Sequence, Tuple


class NewsSeverity(str, Enum):
    """How hazardous the current headline tape is. Ordered: NONE < ELEVATED < CRITICAL."""

    NONE = "none"
    ELEVATED = "elevated"
    CRITICAL = "critical"


_SEVERITY_RANK = {NewsSeverity.NONE: 0, NewsSeverity.ELEVATED: 1, NewsSeverity.CRITICAL: 2}


# CRITICAL — events that have historically produced immediate, gap-prone repricing in crypto.
# Each entry is a tuple of alternatives; a headline matches the group if ANY alternative appears.
_CRITICAL_TERMS: Tuple[str, ...] = (
    "hacked",
    "hack",
    "exploit",
    "exploited",
    "breach",
    "stolen",
    "insolvent",
    "insolvency",
    "bankruptcy",
    "bankrupt",
    "halts withdrawals",
    "halted withdrawals",
    "depeg",
    "depegs",
    "depegged",
    "collapse",
    "collapsed",
    "liquidations",
    "flash crash",
)

# ELEVATED — regulatory / structural headlines. Real, but they price in over hours-to-days rather
# than in the next candle, so they warrant caution, not the CRITICAL response.
_ELEVATED_TERMS: Tuple[str, ...] = (
    "lawsuit",
    "sues",
    "sued",
    "subpoena",
    "indicted",
    "indictment",
    "investigation",
    "probe",
    "crackdown",
    "sanctions",
    "delisting",
    "delisted",
    "etf",
    "outage",
)

# Terms that are hazardous ONLY next to a hazard verb — a bare mention is routine coverage.
# ("SEC weighs in on staking" is noise; "SEC sues <exchange>" is not.)
_QUALIFIED_TERMS: Tuple[str, ...] = ("sec", "cftc", "doj", "regulator", "ban")
_QUALIFIER_TERMS: Tuple[str, ...] = (
    "sues",
    "sued",
    "lawsuit",
    "charges",
    "enforcement",
    "fine",
    "fined",
    "indicted",
    "halts",
    "halted",
    "rejects",
    "rejected",
    "approves",
    "approved",
)

_DEFAULT_MAX_AGE = timedelta(hours=6)
_WORD_SPLIT = re.compile(r"[^a-z0-9]+")

# -- RELEVANCE (2026-07-22 라이브 오탐 교정) -----------------------------------
# A hazard word alone is NOT enough to move our size. Live proof: "Movement Labs files for Chapter 11
# bankruptcy" matched CRITICAL and halved the notional on every entry — but Movement Labs is a small
# project we do not trade, and its failure says nothing about BTC/ETH. Sizing was being cut on an
# unrelated event, which is a real cost (forgone position) paid for no information.
#
# So a headline earns a severity only if it plausibly touches OUR book. Two ways it can:
#   1. it names an asset we trade (or a major whose move drags the whole market), or
#   2. it is SYSTEMIC — venues, stablecoins, regulators, macro, the asset class itself — the class of
#      event that reprices everything regardless of which ticker is in the headline.
# Anything else is recorded and displayed but never sized on (표시는 하되 매매에는 안 닿는다).
#
# Fail-QUIET direction is deliberate: an ambiguous headline yields NO size cut. A genuine market-wide
# shock (an exchange failing, a major depegging, a Fed surprise) always names one of these terms, so
# the miss risk is small — whereas unrelated altcoin drama is constant, and treating it as hazard
# would keep the book permanently and pointlessly halved.
_ASSET_TERMS: Tuple[str, ...] = (
    "bitcoin", "btc",
    "ethereum", "eth", "ether",
    "solana", "sol",
    "xrp", "ripple",
    "bnb",
    "dogecoin", "doge",
)
_SYSTEMIC_TERMS: Tuple[str, ...] = (
    # the asset class / market as a whole
    "crypto", "cryptocurrency", "crypto market", "digital asset", "digital assets",
    "altcoin", "altcoins",
    # venues + shared infrastructure whose failure is everyone's problem. NOTE "protocol"/"token"
    # are deliberately NOT here: every isolated project is also a "protocol with a token", so adding
    # them would re-open the exact false positive this gate exists to close.
    "exchange", "binance", "coinbase", "okx", "bybit", "kraken",
    "bridge", "defi",
    # settlement rails
    "stablecoin", "tether", "usdt", "usdc",
    # policy / macro that reprices risk assets wholesale
    "federal reserve", "fed", "fomc", "cpi", "inflation", "rate cut", "rate hike",
    "etf", "sec", "cftc", "regulator", "regulators",
)


@dataclass(frozen=True)
class NewsSeverityConfig:
    """Validated tuning for the classifier (fails closed on a malformed value)."""

    max_age: timedelta = _DEFAULT_MAX_AGE
    # How many independent ELEVATED headlines stack into CRITICAL. A single regulatory story is
    # caution; a tape where several land at once is a regime, and the correlated hazard is real.
    elevated_escalation_count: int = 3

    def __post_init__(self) -> None:
        if not isinstance(self.max_age, timedelta) or self.max_age <= timedelta(0):
            raise ValueError("max_age must be a positive timedelta")
        count = self.elevated_escalation_count
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError("elevated_escalation_count must be an integer of at least one")


@dataclass(frozen=True)
class NewsAssessment:
    """The classifier's verdict for one instant — the record that justifies any sizing change."""

    resolved_at: datetime
    severity: NewsSeverity
    # The headline that drove the verdict (empty when NONE) — so a size reduction is always
    # explainable to 대표님 by pointing at the exact text that caused it.
    driver_headline: str
    driver_source: str
    matched_terms: Tuple[str, ...]
    considered_count: int

    @property
    def is_hazardous(self) -> bool:
        return self.severity is not NewsSeverity.NONE


def _tokens(text: str) -> frozenset:
    return frozenset(t for t in _WORD_SPLIT.split(text.lower()) if t)


def _matches(tokens: frozenset, normalized: str, terms: Iterable[str]) -> Tuple[str, ...]:
    """Word-boundary match. Multi-word terms are checked as phrases on the normalized string."""
    hits = []
    for term in terms:
        if " " in term:
            if term in normalized:
                hits.append(term)
        elif term in tokens:
            hits.append(term)
    return tuple(hits)


def headline_is_relevant(headline: str, summary: str = "") -> bool:
    """Whether this headline can plausibly move the book we actually hold.

    True when it names a traded/major asset, or describes a SYSTEMIC event (venue, stablecoin,
    regulator, macro, the asset class itself). False for an isolated project's news — recorded and
    shown, but never allowed to change position size. See ``_ASSET_TERMS`` / ``_SYSTEMIC_TERMS``.
    """
    text = f"{headline} {summary}".strip()
    normalized = " ".join(_WORD_SPLIT.split(text.lower())).strip()
    tokens = _tokens(text)
    return bool(
        _matches(tokens, normalized, _ASSET_TERMS)
        or _matches(tokens, normalized, _SYSTEMIC_TERMS)
    )


def classify_headline(
    headline: str, summary: str = ""
) -> Tuple[NewsSeverity, Tuple[str, ...]]:
    """Score ONE headline. Pure, total, and case/punctuation insensitive.

    The summary is included in the matched text because vendors often put the operative fact
    ("...lost $200M in an exploit") in the summary while the headline stays vague.
    """
    text = f"{headline} {summary}".strip()
    normalized = " ".join(_WORD_SPLIT.split(text.lower())).strip()
    tokens = _tokens(text)

    critical = _matches(tokens, normalized, _CRITICAL_TERMS)
    if critical:
        return NewsSeverity.CRITICAL, critical

    qualified = _matches(tokens, normalized, _QUALIFIED_TERMS)
    if qualified and _matches(tokens, normalized, _QUALIFIER_TERMS):
        return NewsSeverity.ELEVATED, qualified + _matches(
            tokens, normalized, _QUALIFIER_TERMS
        )

    elevated = _matches(tokens, normalized, _ELEVATED_TERMS)
    if elevated:
        return NewsSeverity.ELEVATED, elevated

    return NewsSeverity.NONE, ()


def classify_news(
    rows: Sequence,
    *,
    as_of: datetime,
    config: Optional[NewsSeverityConfig] = None,
) -> NewsAssessment:
    """Aggregate the fresh headline tape into one severity verdict.

    ``rows`` are ``NewsObservationRow``-shaped (``published_at`` epoch seconds, ``headline``,
    ``source``, ``summary``). The caller supplies rows already ceilinged by ``observed_at <= as_of``
    (the point-in-time guard) — this function additionally drops anything older than ``max_age``,
    and anything published in the FUTURE relative to ``as_of`` (a vendor clock artifact must never
    become a live hazard signal).

    Escalation: any CRITICAL headline wins outright; otherwise ``elevated_escalation_count``
    independent ELEVATED headlines stack into CRITICAL. Returns NONE with an empty driver when the
    tape is quiet or empty — an absent feed is NOT a hazard (fail-quiet), because a news outage must
    never silently shrink every order.
    """
    settings = config or NewsSeverityConfig()
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")

    ceiling = as_of.timestamp()
    floor = (as_of - settings.max_age).timestamp()

    best_severity = NewsSeverity.NONE
    best_headline = ""
    best_source = ""
    best_terms: Tuple[str, ...] = ()
    elevated_count = 0
    considered = 0

    for row in rows:
        published = float(getattr(row, "published_at", 0.0))
        if not (floor <= published <= ceiling):
            continue
        considered += 1
        headline_text = str(getattr(row, "headline", ""))
        summary_text = str(getattr(row, "summary", ""))
        # RELEVANCE GATE: an unrelated project's hazard word must not size our book down. Skipped
        # rows still count as CONSIDERED — the tape was read, it simply carried nothing that bears
        # on what we hold.
        if not headline_is_relevant(headline_text, summary_text):
            continue
        severity, terms = classify_headline(headline_text, summary_text)
        if severity is NewsSeverity.ELEVATED:
            elevated_count += 1
        if _SEVERITY_RANK[severity] > _SEVERITY_RANK[best_severity]:
            best_severity = severity
            best_headline = str(getattr(row, "headline", ""))
            best_source = str(getattr(row, "source", ""))
            best_terms = terms

    if (
        best_severity is NewsSeverity.ELEVATED
        and elevated_count >= settings.elevated_escalation_count
    ):
        best_severity = NewsSeverity.CRITICAL

    return NewsAssessment(
        resolved_at=as_of,
        severity=best_severity,
        driver_headline=best_headline,
        driver_source=best_source,
        matched_terms=best_terms,
        considered_count=considered,
    )


__all__ = [
    "NewsAssessment",
    "NewsSeverity",
    "NewsSeverityConfig",
    "classify_headline",
    "headline_is_relevant",
    "classify_news",
]
