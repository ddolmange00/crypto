"""O6 macro-context collector (Stage 1 — assemble + journal, ZERO trading impact).

One :meth:`MacroContextCollector.collect_and_record` cycle:

  1. reads the current instant + US session state,
  2. fetches each ETF-proxy quote and each FRED daily series (FAIL-SOFT per field — one
     dead feed never sinks the others, and never raises out of the cycle),
  3. grades every field's freshness against the session state (intraday) or the daily
     cadence (FRED), so "market closed" is SESSION_CLOSED (normal) and a broken feed is
     DEAD (alert) — never a silent neutral,
  4. resolves the macro-event window (FOMC/CPI/NFP) and the schedule-exhaustion alert,
  5. assembles a :class:`MarketContext` and appends every field to the durable store WITH
     its source ``event_time`` (point-in-time provenance),
  6. logs DEAD feeds and an exhausting calendar.

NOTHING here is read by detector / materializer / risk. It is a pure observation lane.
The whole cycle is wrapped so a caller loop can never be killed by a macro outage
(matching the scan lane's isolation discipline).

WIRING (Stage 1 -> live, deferred to a 대표님-approved restart): the runtime's clock/worker
group calls ``collect_and_record`` on a SLOW cadence (minutes — NOT the ~2s scan lane; the
macro cadence and external-IO failure modes are distinct). ``build_macro_collector`` is the
one-line composition entry. It is intentionally NOT wired into the in-flight scan/bootstrap
here, so this Stage-1 delivery stays record-only and conflict-free.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from types import MappingProxyType
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence

from auto_trade.infra.macro_observations import SqliteMacroObservationStore
from auto_trade.infra.news_observations import SqliteNewsObservationStore
from auto_trade.observe.level_regime import classify_level_regime
from auto_trade.observe.macro_calendar import EventContext, resolve_event_context
from auto_trade.observe.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.observe.news_severity import classify_news
from auto_trade.observe.sources.macro_sources import (
    FinnhubNewsSource,
    YahooIndexSource,
    FinnhubQuoteSource,
    FredSeriesSource,
    MacroFetchError,
)
from auto_trade.observe.sources.macro_transport import MacroRestTransport
from auto_trade.observe.us_session import (
    MacroFreshness,
    MacroFreshnessPolicy,
    UsSessionState,
    grade_daily_freshness,
    grade_freshness,
    session_state,
)


logger = logging.getLogger(__name__)

# Finnhub ETF proxies (design §2.4 — index symbols are subscription-blocked; ETFs stream).
DEFAULT_ETF_SYMBOLS = ("SPY", "QQQ", "UUP", "TLT", "VIXY")
# Index LEVELS Finnhub cannot serve (probed 2026-07-22: ^VIX/^TNX return empty payloads). The ETF
# proxies above carry the CHANGE but never the LEVEL — VIXY at -2.68% cannot say whether VIX is 15
# or 45 — and the level is what identifies the regime. Empty tuple = feature off (기존 거동).
DEFAULT_INDEX_SYMBOLS = ("^VIX", "^TNX")

# Index feeds need their OWN closed-session tolerance — the ETF policy's 30 min mis-grades them as
# DEAD. The reason is market structure, not a lagging feed: the US BOND market closes at 15:00 ET,
# a full hour before equities at 16:00, so ^TNX's legitimate last print is always ~1h older than an
# equity close. Measured live (2026-07-22, ~17:00 ET): ^VIX stamped 16:15 ET (inside the equity
# tolerance, graded SESSION_CLOSED) while ^TNX stamped 14:59 ET and was wrongly graded DEAD.
# 90 min = the 1h structural close gap + the same 30 min settle allowance equities already get.
# ``MacroFreshnessPolicy`` itself flagged this as a Stage-2 per-symbol dial; this is that dial.
_INDEX_CLOSED_TOLERANCE_SECONDS = 90 * 60.0

# How far back the level-percentile window reaches. 90 days keeps the distribution long enough to
# rank a level meaningfully while still tracking the PREVAILING regime rather than ancient history
# (a 2020-vintage VIX distribution would call today's every reading "calm").
_LEVEL_HISTORY_DAYS = 90
# FRED daily macro series (design §1.1 correct-host probe: DGS10, VIXCLS return HTTP 200).
DEFAULT_FRED_SERIES = ("DGS10", "VIXCLS")

_MACRO_DB_FILENAME = "macro_observations.sqlite3"
_NEWS_DB_FILENAME = "news_observations.sqlite3"

# Env var names — read via os.getenv ONLY, never logged. FINNHUB_API_KEY_2 is a rotation
# spare (Stage 2 rate-budget); Stage 1 uses the primary key.
_FINNHUB_ENV = "FINNHUB_API_KEY"
_FRED_ENV = "FRED_API_KEY"


def env_macro_credentials(host_key: str) -> Optional[str]:
    """Credential provider backed by ``os.getenv`` (secrets never leave this call)."""
    if host_key == "finnhub":
        return os.getenv(_FINNHUB_ENV)
    if host_key == "fred":
        return os.getenv(_FRED_ENV)
    return None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MacroContextCollector:
    """Assemble + journal one :class:`MarketContext` per cycle (record-only, fail-soft)."""

    def __init__(
        self,
        *,
        quote_source: FinnhubQuoteSource,
        index_source: Optional["YahooIndexSource"] = None,
        fred_source: FredSeriesSource,
        store: Optional[SqliteMacroObservationStore],
        clock: Callable[[], datetime] = _utc_now,
        policy: Optional[MacroFreshnessPolicy] = None,
        etf_symbols: Sequence[str] = DEFAULT_ETF_SYMBOLS,
        index_symbols: Sequence[str] = (),
        fred_series: Sequence[str] = DEFAULT_FRED_SERIES,
        event_resolver: Callable[[datetime], EventContext] = resolve_event_context,
        context_sink: Optional[Callable[[MarketContext], None]] = None,
        news_source: Optional["FinnhubNewsSource"] = None,
        news_store: Optional["SqliteNewsObservationStore"] = None,
        news_limit: int = 20,
    ) -> None:
        self._quote_source = quote_source
        # Index level feed (Yahoo). None / empty symbols = OFF, and the collector is then
        # byte-identical to before — an unofficial vendor is never a precondition for a cycle.
        self._index_source = index_source
        self._index_symbols = tuple(index_symbols)
        self._fred_source = fred_source
        self._store = store
        self._clock = clock
        self._policy = policy or MacroFreshnessPolicy()
        # Same policy as the ETFs except for the closed-session tolerance (see the constant).
        self._index_policy = replace(
            self._policy, closed_tolerance_seconds=_INDEX_CLOSED_TOLERANCE_SECONDS
        )
        self._etf_symbols = tuple(etf_symbols)
        self._fred_series = tuple(fred_series)
        self._event_resolver = event_resolver
        # B4 plumbing (optional): publish each assembled MarketContext to a latest-context holder the
        # manage tick reads. None (Stage-1 record-only / every keyless deploy) keeps the collector a
        # pure journal lane — no consumer, byte-identical to before. Publishing is fail-soft so a sink
        # error never sinks the collection cycle.
        self._context_sink = context_sink
        # DISPLAY-ONLY news lane (2026-07-22). Both None on any deploy without the credential, which
        # keeps this collector byte-identical to before. The articles never enter MarketContext and
        # nothing on a judgment path reads them — they exist purely so the dashboard's briefing panel
        # can show real headlines instead of a "생산자 미배선" placeholder.
        self._news_source = news_source
        self._news_store = news_store
        self._news_limit = int(news_limit)

    def collect_and_record(self, now: Optional[datetime] = None) -> MarketContext:
        """Run one collection cycle.

        Per-field feed outages are already isolated to ``MacroFreshness.DEAD`` inside, so the
        normal path never raises for a feed problem. Any UNEXPECTED internal error is caught
        here and re-raised as a single :class:`MacroCollectionError` (not a leaked arbitrary
        exception), which the SLOW macro-worker loop that drives this must swallow — the same
        isolation contract as the scan lane (module docstring). It is deliberately NOT
        swallowed to ``None`` here so the failure stays visible to that loop's logging.
        """
        try:
            return self._collect(now if now is not None else self._clock())
        except Exception:  # noqa: BLE001 - last-resort isolation; the caller loop must swallow this
            logger.exception("macro context collection failed (isolated as MacroCollectionError)")
            raise MacroCollectionError("macro context collection failed") from None

    def _collect(self, now: datetime) -> MarketContext:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        state = session_state(now)
        fields: Dict[str, MacroField] = {}

        for symbol in self._etf_symbols:
            fields[symbol] = self._etf_field(symbol, now, state)
        if self._index_source is not None:
            for symbol in self._index_symbols:
                fields[symbol] = self._index_field(symbol, now, state)
        for series_id in self._fred_series:
            fields[series_id] = self._fred_field(series_id, now)

        events = self._event_resolver(now)
        us_market = UsMarketContext(resolved_at=now, session_state=state, fields=fields)
        level_regimes = self._level_regimes(fields, now)

        # The news lane now feeds a JUDGMENT (severity -> entry sizing), so it must be polled and
        # classified BEFORE the context is assembled rather than appended after it. Its fail-soft
        # contract is unchanged and is what makes that safe: ``_news_assessment`` swallows every
        # failure and returns ``None``, which ``MarketContext.news_severity`` reads as NONE. A news
        # outage therefore leaves sizing exactly as it was — an absent feed is not a hazard.
        news = self._news_assessment(now)
        context = MarketContext(
            resolved_at=now,
            us_market=us_market,
            events=events,
            news=news,
            level_regimes=level_regimes,
        )

        self._journal(context)
        self._alert(context)
        self._publish(context)
        return context

    def _news_assessment(self, now: datetime):
        """Poll + journal headlines, then classify them. ``None`` on ANY failure or absent lane.

        Returning ``None`` rather than a NONE-severity assessment keeps "we have no news evidence"
        distinguishable from "we looked and the tape is quiet" — the dashboard can say which, and
        neither one shrinks an order.
        """
        try:
            self._collect_news(now)
            if self._news_store is None:
                return None
            rows = self._news_store.recent(now, limit=max(self._news_limit, 20))
            return classify_news(rows, as_of=now)
        except Exception:  # noqa: BLE001 - a headline must never break the macro cycle
            logger.exception("news severity lane failed (isolated; sizing unchanged)")
            return None

    def _etf_field(self, symbol: str, now: datetime, state: UsSessionState) -> MacroField:
        try:
            quote = self._quote_source.fetch(symbol)
        except MacroFetchError as exc:
            logger.warning("macro ETF feed %s DEAD: %s", symbol, exc)
            return MacroField(
                name=symbol, kind="etf", value=None, event_time=None, freshness=MacroFreshness.DEAD
            )
        freshness = grade_freshness(
            event_time=quote.event_time, now=now, policy=self._policy, state=state
        )
        return MacroField(
            name=symbol,
            kind="etf",
            value=quote.price,
            event_time=quote.event_time,
            freshness=freshness,
            change_pct=quote.change_pct,
            prev_close=quote.prev_close,
        )

    def _level_regimes(self, fields, now: datetime):
        """Percentile-rank each index LEVEL against its own stored history.

        Reads the SAME durable journal this collector writes, so the ranking distribution is exactly
        what the bot has actually observed — no external reference series, nothing to drift out of
        sync. Returns an empty mapping when there is no store, no index field, or not enough history:
        an ABSENT entry means "no reading", which every consumer must treat as no-op rather than as a
        measured neutral. Fail-soft — a read fault degrades to no reading, never to a fabricated one.
        """
        if self._store is None:
            return MappingProxyType({})
        since = now - timedelta(days=_LEVEL_HISTORY_DAYS)
        regimes = {}
        for name, field in fields.items():
            if field.kind != "index" or field.value is None or not field.is_healthy:
                continue
            try:
                rows = self._store.history("index", name, since, now)
            except Exception:  # noqa: BLE001 - a journal read must never sink the cycle
                logger.exception("level history read failed for %s", name)
                continue
            # (observed_at, value) 쌍 — 랭킹 전에 UTC 일별로 접히므로 폴링 주기가 분포를
            # 오염시키지 않는다(같은 날 재폴링은 새 증거가 아니라 같은 관측이다).
            regime = classify_level_regime(
                name, field.value, [(row.observed_at, row.value) for row in rows]
            )
            if regime is not None:
                regimes[name] = regime
        return MappingProxyType(regimes)

    def _index_field(
        self, symbol: str, now: datetime, state: UsSessionState
    ) -> MacroField:
        """One index LEVEL as a MacroField, graded on the intraday session like an ETF.

        Graded with ``grade_freshness`` (not the daily grader) because these are live intraday
        quotes, not a daily FRED release — outside RTH they land SESSION_CLOSED exactly like the ETF
        proxies. Any fetch failure becomes ``DEAD`` (logged, dropped from scoring): the unofficial
        vendor can degrade without touching the rest of the cycle.
        """
        try:
            quote = self._index_source.fetch(symbol)
        except MacroFetchError as exc:
            logger.warning("macro INDEX feed %s DEAD: %s", symbol, exc)
            return MacroField(
                name=symbol, kind="index", value=None, event_time=None,
                freshness=MacroFreshness.DEAD,
            )
        freshness = grade_freshness(
            event_time=quote.event_time, now=now, policy=self._index_policy, state=state
        )
        return MacroField(
            name=symbol,
            kind="index",
            value=quote.price,
            event_time=quote.event_time,
            freshness=freshness,
            change_pct=quote.change_pct,
            prev_close=quote.prev_close,
        )

    def _fred_field(self, series_id: str, now: datetime) -> MacroField:
        try:
            observation = self._fred_source.fetch_latest(series_id)
        except MacroFetchError as exc:
            logger.warning("macro FRED feed %s DEAD: %s", series_id, exc)
            return MacroField(
                name=series_id, kind="fred", value=None, event_time=None, freshness=MacroFreshness.DEAD
            )
        freshness = grade_daily_freshness(event_time=observation.event_time, now=now)
        return MacroField(
            name=series_id,
            kind="fred",
            value=observation.value,
            event_time=observation.event_time,
            freshness=freshness,
        )

    def _journal(self, context: MarketContext) -> None:
        if self._store is None:
            return
        state = context.us_market.session_state.value
        for field in context.us_market.fields.values():
            try:
                self._store.record(
                    observed_at=context.resolved_at,
                    kind=field.kind,
                    symbol=field.name,
                    value=field.value,
                    event_time=field.event_time,
                    session_state=state,
                    freshness=field.freshness.value,
                    change_pct=field.change_pct,
                    prev_close=field.prev_close,
                )
            except Exception:  # noqa: BLE001 - a journal write must never abort the cycle
                logger.exception("macro observation journal write failed for %s", field.name)

    def _collect_news(self, observed_at: datetime) -> None:
        """Poll + journal crypto headlines (display-only, fully fail-soft).

        Isolated from every macro field: a feed outage, a vendor error, or a store fault is logged
        and swallowed here, because a headline the dashboard shows is worth exactly zero risk to the
        collection cycle that feeds the manage tick. Idempotent by ``article_id`` in the store, so
        re-polling the same recent articles each cycle inserts each headline once.
        """
        if self._news_source is None or self._news_store is None:
            return
        try:
            articles = self._news_source.fetch(limit=self._news_limit)
        except Exception:  # noqa: BLE001 - display-only lane, never aborts the cycle
            logger.warning("crypto news feed unavailable this cycle", exc_info=True)
            return
        inserted = 0
        for article in articles:
            try:
                if self._news_store.record(
                    observed_at=observed_at,
                    published_at=article.published_at,
                    article_id=article.article_id,
                    headline=article.headline,
                    source=article.source,
                    url=article.url,
                    summary=article.summary,
                ):
                    inserted += 1
            except Exception:  # noqa: BLE001 - one bad row must not cost the rest of the feed
                logger.exception("news journal write failed for %s", article.article_id)
        if inserted:
            logger.info("news feed: %d new headline(s) recorded", inserted)

    def _publish(self, context: MarketContext) -> None:
        """Publish the assembled context to the optional latest-context holder (B4, fail-soft)."""
        if self._context_sink is None:
            return
        try:
            self._context_sink(context)
        except Exception:  # noqa: BLE001 - a sink error must never abort the collection cycle
            logger.exception("macro context publish failed")

    def _alert(self, context: MarketContext) -> None:
        dead = context.us_market.dead_fields
        if dead:
            logger.error("macro feeds DEAD (feed down, not market closed): %s", ", ".join(dead))
        if context.events.exhausting:
            logger.error(
                "macro event calendar exhausting: %d days of runway left — refresh the "
                "FOMC/CPI/NFP schedule (macro_calendar.py) before it silently stops detecting events",
                context.events.runway_days,
            )


class MacroCollectionError(Exception):
    """The whole macro collection cycle failed (isolated so a caller loop can swallow it)."""


def build_macro_collector(
    base_path: str | Path,
    *,
    credential_provider: Callable[[str], Optional[str]] = env_macro_credentials,
    clock: Callable[[], datetime] = _utc_now,
    transport: Optional[MacroRestTransport] = None,
    context_sink: Optional[Callable[[MarketContext], None]] = None,
) -> MacroContextCollector:
    """Compose a live macro collector at a runtime data-dir (env-keyed, durable store).

    ``transport`` is injectable as a fake under test; production builds the env-keyed
    :class:`MacroRestTransport`. The store lives on the DEDICATED ``macro_observations.sqlite3``
    file at ``base_path`` (isolated from every trading-critical sqlite plane). ``context_sink``
    (optional) receives each assembled MarketContext for the B4 manage-tick read; None keeps the
    collector record-only.
    """
    base = Path(base_path)
    base.mkdir(parents=True, exist_ok=True)
    macro_transport = transport or MacroRestTransport(credential_provider)
    store = SqliteMacroObservationStore(base / _MACRO_DB_FILENAME)
    return MacroContextCollector(
        quote_source=FinnhubQuoteSource(macro_transport),
        # Index LEVELS (^VIX / ^TNX) via the key-less Yahoo feed — the regime information the ETF
        # proxies structurally cannot carry. Unofficial vendor: every failure degrades to DEAD and
        # is dropped from scoring, so this can never block or distort a cycle.
        index_source=YahooIndexSource(macro_transport),
        index_symbols=DEFAULT_INDEX_SYMBOLS,
        fred_source=FredSeriesSource(macro_transport),
        store=store,
        clock=clock,
        context_sink=context_sink,
        # Display-only news lane on the SAME allowlisted transport/credential the quote source
        # already uses — no new host, no new secret, no trading consumer.
        news_source=FinnhubNewsSource(macro_transport),
        news_store=SqliteNewsObservationStore(base / _NEWS_DB_FILENAME),
    )


__all__ = [
    "DEFAULT_ETF_SYMBOLS",
    "DEFAULT_INDEX_SYMBOLS",
    "DEFAULT_FRED_SERIES",
    "MacroCollectionError",
    "MacroContextCollector",
    "build_macro_collector",
    "env_macro_credentials",
]
