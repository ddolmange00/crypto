"""O6 macro-context collector (assemble, journal, and publish typed context).

One :meth:`MacroContextCollector.collect_and_record` cycle:

  1. reads the current instant + US session state,
  2. fetches each ETF-proxy quote and each FRED daily series (FAIL-SOFT per field — one
     dead feed never sinks the others, and never raises out of the cycle),
  3. grades every field's freshness against the session state (intraday) or the daily
     cadence (FRED), so "market closed" is SESSION_CLOSED (normal) and a broken feed is
     DEAD (alert) — never a silent neutral,
  4. resolves the macro-event window (FOMC/CPI/NFP) and the schedule-exhaustion alert,
  5. on its OWN slower sub-cadence, pulls the Deribit option chains and scores dealer gamma
     (INN-1: gex_total / gamma_flip_level / max_pain / OI walls) into their own durable plane,
  6. assembles a :class:`MarketContext` and appends every field to the durable store WITH
     its source ``event_time`` (point-in-time provenance),
  7. logs DEAD feeds and an exhausting calendar.

Manage/risk use bounded shrink-only priors. N5 now projects the same frame into a raw
``MacroAlignmentFact`` carried to strategy detectors, but no active weapon declares that evidence
yet; relation direction and weapon promotion remain gated on the persisted forward census.
The whole cycle is wrapped so a caller loop can never be killed by a macro outage
(matching the scan lane's isolation discipline).

WIRING: production ``app/bootstrap.py`` always composes the keyless Yahoo/Deribit lanes and adds
Finnhub/FRED independently when each credential exists. ``app/worker_group.py`` runs it as the NON-critical ``macro``
loop on a SLOW cadence (minutes — NOT the scan lane); the loop is non-critical so a persistently
dead feed shows up in ``loop_health`` and logs rather than in a kill trip.
"""

from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import replace
from types import MappingProxyType
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Sequence

from auto_trade.storage.gex_observations import SqliteGexObservationStore
from auto_trade.storage.macro_observations import SqliteMacroObservationStore
from auto_trade.storage.news_observations import SqliteNewsObservationStore
from auto_trade.market_data.level_regime import classify_level_regime
from auto_trade.market_data.macro_calendar import EventContext, resolve_event_context
from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.market_data.news_severity import classify_news
from auto_trade.market_data.option_gamma import (
    SIGN_CONVENTION,
    GammaProfile,
    build_gamma_profile,
    grade_chain_freshness,
)
from auto_trade.market_data.quality import ReceptionStatus
from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource
from auto_trade.market_data.sources.deribit_transport import DeribitPublicRestTransport
from auto_trade.market_data.sources.macro_sources import (
    FinnhubNewsSource,
    YahooIndexSource,
    FinnhubQuoteSource,
    FredSeriesSource,
    MacroFetchError,
)
from auto_trade.market_data.sources.macro_transport import MacroRestTransport
from auto_trade.market_data.us_session import (
    MacroFreshness,
    MacroFreshnessPolicy,
    UsSessionState,
    grade_daily_freshness,
    grade_freshness,
    is_trading_day,
    session_state,
)


logger = logging.getLogger(__name__)


def grade_fred_freshness(
    *, event_time: Optional[datetime], now: datetime,
) -> MacroFreshness:
    """:func:`grade_daily_freshness` plus the US trading calendar.

    A FRED daily series (DGS10, VIXCLS) can only publish on a US trading day. When the whole span
    from the observation to the read instant contains **no trading day at all** — a weekend, a US
    market holiday, or a holiday weekend — the series is not stale, the market was shut: the
    correct grade is ``SESSION_CLOSED`` (normal), not ``DEGRADED``/``DEAD`` (alert). That is the
    same distinction the intraday grader already draws; the daily grader had no session concept, so
    a long closure aged into an alert nobody could act on.

    What this deliberately does NOT do is soften a real outage. ``event_time is None`` (the fetch
    failed, the V2 FRED NXDOMAIN case) is DEAD here exactly as before, and any span that contains
    even one trading day is graded by :func:`grade_daily_freshness` unchanged — a feed that is down
    is down across trading days by definition, so it can never reach the closure branch.
    """
    if event_time is None:
        return MacroFreshness.DEAD  # a failed fetch is a dead feed, never a closed session
    grade = grade_daily_freshness(event_time=event_time, now=now)
    if grade in (MacroFreshness.FRESH, MacroFreshness.SESSION_CLOSED):
        return grade
    if _trading_days_between(event_time, now) == 0:
        return MacroFreshness.SESSION_CLOSED
    return grade


def _trading_days_between(event_time: datetime, now: datetime) -> int:
    """US trading days in ``(event_time, now]``, counted in New York local dates.

    Stops at the first one: the caller only asks whether the market opened at all, so walking an
    unbounded span to count a dead feed's weeks would make a dead feed expensive to report. A span
    longer than :data:`_FRED_CLOSURE_SCAN_DAYS` necessarily contains trading days (the longest US
    market closure on record is a handful of days), so it is reported as "trading days passed" and
    keeps its DEGRADED/DEAD grade rather than being scanned.
    """
    start = _new_york_date(event_time)
    end = _new_york_date(now)
    if (end - start).days > _FRED_CLOSURE_SCAN_DAYS:
        return 1
    day = start + timedelta(days=1)
    while day <= end:
        if is_trading_day(day):
            return 1
        day += timedelta(days=1)
    return 0


def _new_york_date(moment: datetime) -> date:
    """The NYSE calendar date of an instant.

    ``us_session`` keeps its own guarded ``ZoneInfo`` but as a module-private name, so the zone is
    resolved here the same guarded way rather than reaching into it. Without tzdata the UTC date is
    used, which can only shift the scan window by one day — and a one-day shift cannot turn a span
    containing a trading day into one that does not, because the scan runs to ``end`` inclusive.
    """
    if _NEW_YORK is None:
        return moment.astimezone(timezone.utc).date()
    return moment.astimezone(_NEW_YORK).date()


try:  # pragma: no cover - exercised only when tzdata is present (the normal case)
    from zoneinfo import ZoneInfo as _ZoneInfo

    _NEW_YORK = _ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - tzdata absent
    _NEW_YORK = None

#: How far the closure scan walks before it stops asking (see :func:`_trading_days_between`).
_FRED_CLOSURE_SCAN_DAYS = 21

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

MACRO_OBSERVATIONS_DB_FILENAME = "macro_observations.sqlite3"
_NEWS_DB_FILENAME = "news_observations.sqlite3"
_GEX_DB_FILENAME = "gex_observations.sqlite3"

# Option currencies whose Deribit chains carry real open interest (probed 2026-07-26: BTC 721
# instruments with OI across 12 expiries). Empty tuple = the lane is off and the collector is
# byte-identical to before it existed.
DEFAULT_GAMMA_CURRENCIES = ("BTC", "ETH")
# The gamma lane runs on its OWN, SLOWER sub-cadence inside the macro cycle (which itself ticks
# every ~120s). Reasons this must not ride the macro cadence: an option chain is ~0.4-0.8 MB per
# currency per round and open interest only changes on trades/settlement, so re-pulling it every
# macro tick would triple the process's egress for no new information. 300s keeps the whole feed at
# ~6 GETs / 5 min (0.02 req/s) — deliberately far below any plausible public budget, because
# Deribit's rate-limit documentation page is a JS app whose exact unauthenticated credit budget we
# could NOT read (unverified), so the cadence is set by margin of safety rather than by a number we
# would be guessing. Between refreshes the last profile is reused verbatim (with its original
# ``snapshot_at``), and every reuse is re-graded so the age of what is reported stays honest.
_GAMMA_REFRESH_SECONDS = 300.0
# HARD wall-clock ceiling, checked BEFORE STARTING each currency, so a stall cannot multiply by the
# number of currencies. Derivation: one currency is 3 GETs at the transport's 8s timeout = 24s worst
# case, so the worst total is ``budget + 24s`` (the currency already in flight when the ceiling is
# reached). At 10s that is ~34s worst — well inside the macro worker's 90s per-tick timeout, whose
# firing would ALSO cost this cycle's macro journal/publish. The healthy round is far below the
# ceiling (measured live 2026-07-26: 24 samples, median < 0.6s per call, so a full BTC+ETH round is
# a few seconds), while a single stalled currency (24s > 10s) ends the round instead of dragging the
# next one down with it. A skipped currency is NOT stamped, so it is retried on the next macro tick.
_GAMMA_BUDGET_SECONDS = 10.0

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


def macro_source_capabilities(
    credential_provider: Callable[[str], Optional[str]] = env_macro_credentials,
) -> Mapping[str, str]:
    """Secret-free composition capability for every macro lane.

    Values deliberately expose configuration class only — never the key, its length,
    prefix, or vendor response.  ``keyless_available`` means the lane can be composed
    without a credential; it is not a claim that the remote host is currently healthy.
    """

    return MappingProxyType(
        {
            "finnhub": (
                "configured" if bool(credential_provider("finnhub")) else "missing_credential"
            ),
            "fred": "configured" if bool(credential_provider("fred")) else "missing_credential",
            "yahoo": "keyless_available",
            "deribit": "keyless_available",
        }
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MacroContextCollector:
    """Assemble, journal and publish one :class:`MarketContext` per cycle (fail-soft)."""

    def __init__(
        self,
        *,
        quote_source: Optional[FinnhubQuoteSource],
        index_source: Optional["YahooIndexSource"] = None,
        fred_source: Optional[FredSeriesSource],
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
        gamma_source: Optional["DeribitOptionChainSource"] = None,
        gamma_store: Optional["SqliteGexObservationStore"] = None,
        gamma_currencies: Sequence[str] = (),
        gamma_refresh_seconds: float = _GAMMA_REFRESH_SECONDS,
        gamma_budget_seconds: float = _GAMMA_BUDGET_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        source_capabilities: Optional[Mapping[str, str]] = None,
    ) -> None:
        self._quote_source = quote_source
        self._source_capabilities = MappingProxyType(dict(source_capabilities or {}))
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
        # manage/scan ticks read. None keeps the collector a pure journal lane. Publishing is
        # fail-soft so a sink error never sinks the collection cycle.
        self._context_sink = context_sink
        # DISPLAY-ONLY news lane (2026-07-22). Both None on any deploy without the credential, which
        # keeps this collector byte-identical to before. The articles never enter MarketContext and
        # nothing on a judgment path reads them — they exist purely so the dashboard's briefing panel
        # can show real headlines instead of a "생산자 미배선" placeholder.
        self._news_source = news_source
        self._news_store = news_store
        self._news_limit = int(news_limit)
        # INN-1 dealer-gamma (GEX) lane — RECORD-ONLY. Both None / no currencies on any deploy that
        # does not wire it, which keeps this collector byte-identical to before. Nothing on a
        # judgment path reads the profiles: they are journaled to their own sqlite plane and hung
        # on MarketContext purely so the operator surfaces can show them while the distribution is
        # measured (weapon promotion = INN-1b, and only after the crypto dealer sign is measured
        # from taker flow rather than inherited from the equity-index convention).
        self._gamma_source = gamma_source
        self._gamma_store = gamma_store
        self._gamma_currencies = tuple(
            currency.strip().upper() for currency in gamma_currencies if currency.strip()
        )
        if not math.isfinite(gamma_refresh_seconds) or gamma_refresh_seconds < 0:
            raise ValueError("gamma_refresh_seconds must be finite and non-negative")
        self._gamma_refresh_seconds = float(gamma_refresh_seconds)
        if not math.isfinite(gamma_budget_seconds) or gamma_budget_seconds <= 0:
            raise ValueError("gamma_budget_seconds must be finite and positive")
        self._gamma_budget_seconds = float(gamma_budget_seconds)
        # Monotonic source for the wall-clock budget (injected so a test can advance it without
        # sleeping). Monotonic, not the wall clock, because a budget must not be affected by a
        # clock step.
        self._monotonic = monotonic
        # Last profile per currency, and the cycle instant of each currency's last SUCCESSFUL fetch.
        # Keyed per currency and stamped only on success so one currency's outage neither seals the
        # other's refresh nor puts the failing one to sleep for a whole window. A reused profile
        # keeps its ORIGINAL ``snapshot_at`` and is re-graded on every publish, so reuse can never
        # present an aged chain as a live reading.
        self._gamma_cache: Dict[str, GammaProfile] = {}
        self._gamma_refreshed_at: Dict[str, datetime] = {}

    @property
    def source_capabilities(self) -> Mapping[str, str]:
        """The secret-free lane-composition fact surfaced at boot and on the desk."""

        return self._source_capabilities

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
        # ``now`` is the cycle/fetch start. It is useful for source calls, but it is not the
        # knowledge-availability instant: no field may become PIT-visible before every judgment-
        # bearing fetch that contributes to the frame has returned.
        state = session_state(now)
        fields: Dict[str, MacroField] = {}

        if self._quote_source is not None:
            for symbol in self._etf_symbols:
                fields[symbol] = self._etf_field(symbol, now, state)
        if self._index_source is not None:
            for symbol in self._index_symbols:
                fields[symbol] = self._index_field(symbol, now, state)
        if self._fred_source is not None:
            for series_id in self._fred_series:
                fields[series_id] = self._fred_field(series_id, now)

        # The news lane now feeds a JUDGMENT (severity -> entry sizing), so it must be polled and
        # classified BEFORE the context is assembled rather than appended after it. Its fail-soft
        # contract is unchanged and is what makes that safe: ``_news_assessment`` swallows every
        # failure and returns ``None``, which ``MarketContext.news_severity`` reads as NONE. A news
        # outage therefore leaves sizing exactly as it was — an absent feed is not a hazard.
        news = self._news_assessment(now)
        resolved_at = self._completion_time(now)
        state = session_state(resolved_at)
        fields = self._regrade_fields(fields, resolved_at, state)
        events = self._event_resolver(resolved_at)
        us_market = UsMarketContext(
            resolved_at=resolved_at, session_state=state, fields=fields
        )
        level_regimes = self._level_regimes(fields, resolved_at)
        context = MarketContext(
            resolved_at=resolved_at,
            us_market=us_market,
            events=events,
            news=news,
            level_regimes=level_regimes,
            # Whatever the options lane last produced. It is NOT refreshed yet: see below.
            option_gamma=MappingProxyType(dict(self._gamma_cache)),
        )

        # JUDGMENT-BEARING CONTEXT IS JOURNALED AND PUBLISHED FIRST, BEFORE ANY OPTIONS I/O.
        # ``news``/``events``/``level_regimes`` are what the manage tick reads through the holder, so
        # their publication must not queue behind an external options vendor: if the gamma refresh
        # below stalled long enough for the worker's per-tick timeout to fire, an ordering where
        # gamma came first would cost this cycle's macro journal AND its publish. Ordering plus the
        # wall-clock budget inside the refresh are two independent guards on the same hazard.
        self._journal(context)
        self._alert(context)
        self._publish(context)

        # Now the record-only options lane, and a SECOND publish carrying its result. Same
        # ``resolved_at``, so the holder's monotonic guard accepts it as an enrichment of this cycle
        # rather than as an older frame.
        refreshed = self._gamma_profiles(resolved_at)
        if refreshed != context.option_gamma:
            context = replace(context, option_gamma=refreshed)
            self._publish(context)
        return context

    def _completion_time(self, started_at: datetime) -> datetime:
        """Return an aware post-fetch availability time, never before ``started_at``.

        ``started_at`` remains the requested market/as-of instant. The wall clock is read only
        after the fetches return and becomes the knowledge coordinate used by PIT storage. The
        clamp preserves deterministic injected clocks and prevents a backwards host-clock step
        from back-dating an observation.
        """

        completed_at = self._clock()
        if completed_at.tzinfo is None or completed_at.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return max(started_at, completed_at)

    def _regrade_fields(
        self,
        fields: Mapping[str, MacroField],
        resolved_at: datetime,
        state: UsSessionState,
    ) -> Dict[str, MacroField]:
        """Grade source event times against the same post-fetch instant the frame publishes."""

        regraded: Dict[str, MacroField] = {}
        for name, field in fields.items():
            if field.kind == "fred":
                freshness = grade_fred_freshness(
                    event_time=field.event_time, now=resolved_at
                )
            else:
                policy = self._index_policy if field.kind == "index" else self._policy
                freshness = grade_freshness(
                    event_time=field.event_time,
                    now=resolved_at,
                    policy=policy,
                    state=state,
                )
            # A custom/test source may implement the legacy value-only contract. Published fields
            # still get an honest knowledge clock: never earlier than collection completion. A
            # failed fetch is also learned only at completion, not at the cycle-start argument.
            failed = field.reception_status is not ReceptionStatus.DELIVERED
            regraded[name] = replace(
                field,
                freshness=freshness,
                received_at=(
                    resolved_at if failed or field.received_at is None else field.received_at
                ),
                available_at=(
                    resolved_at if failed or field.available_at is None else field.available_at
                ),
            )
        return regraded

    def _news_assessment(self, now: datetime):
        """Poll + journal headlines, then classify them. ``None`` on ANY failure or absent lane.

        Returning ``None`` rather than a NONE-severity assessment keeps "we have no news evidence"
        distinguishable from "we looked and the tape is quiet" — the dashboard can say which, and
        neither one shrinks an order.
        """
        try:
            resolved_at = self._collect_news(now)
            if self._news_store is None:
                return None
            rows = self._news_store.recent(
                resolved_at, limit=max(self._news_limit, 20)
            )
            return classify_news(rows, as_of=resolved_at)
        except Exception:  # noqa: BLE001 - a headline must never break the macro cycle
            logger.exception("news severity lane failed (isolated; sizing unchanged)")
            return None

    def _gamma_profiles(self, now: datetime):
        """Refresh (or reuse) the dealer-gamma profiles for this cycle. FULLY fail-soft.

        Runs on the slow ``_GAMMA_REFRESH_SECONDS`` sub-cadence, under a HARD wall-clock budget that
        is checked before every currency: a stalled vendor costs at most one currency's transport
        timeouts and the rest of the round is skipped, so this lane can never spend the macro
        worker's per-tick allowance (the transport timeout is sized so 3 GETs fit inside the budget).

        Only HEALTHY readings (FRESH/DEGRADED) are published. A DEAD chain is journaled as a DEAD row
        (so the outage is auditable) and DROPPED from the mapping, because an absent entry must read
        as "no reading" rather than as a measured neutral. Every cached profile is RE-GRADED against
        ``now`` on the way out, so a profile that keeps being reused (repeated budget skips, or a
        currency whose refresh keeps failing) ages out instead of being republished forever.
        """
        if self._gamma_source is None or not self._gamma_currencies:
            return MappingProxyType({})
        deadline = self._monotonic() + self._gamma_budget_seconds
        for currency in self._gamma_currencies:
            if not self._needs_gamma_refresh(currency, now):
                continue
            if self._monotonic() >= deadline:
                # Budget spent. Do NOT stamp the skipped currencies — they retry next cycle, and
                # their cached profiles are re-graded below so a persistent skip cannot masquerade
                # as a live reading.
                logger.warning(
                    "gamma lane wall-clock budget (%.0fs) spent; skipping %s this round",
                    self._gamma_budget_seconds,
                    currency,
                )
                break
            try:
                self._refresh_gamma(currency, now)
            except Exception:  # noqa: BLE001 - an options feed must never sink the macro cycle
                logger.exception("gamma profile lane failed for %s (isolated)", currency)
        return self._published_gamma(now)

    def _published_gamma(self, now: datetime):
        """The cached profiles that are still fresh enough to be called a reading, re-graded now."""
        published = {}
        for currency, profile in list(self._gamma_cache.items()):
            grade = grade_chain_freshness(snapshot_at=profile.snapshot_at, now=now)
            if grade is MacroFreshness.DEAD:
                logger.warning(
                    "cached gamma profile for %s aged out (snapshot %s) — dropped from the reading",
                    currency,
                    profile.snapshot_at.isoformat(),
                )
                self._gamma_cache.pop(currency, None)
                continue
            published[currency] = profile
        return MappingProxyType(published)

    def _needs_gamma_refresh(self, currency: str, now: datetime) -> bool:
        """True unless this currency was SUCCESSFULLY fetched inside the refresh window.

        Keyed per currency and stamped only on success, so one currency's outage neither seals the
        other's refresh nor puts the failing one to sleep for a whole window.
        """
        last = self._gamma_refreshed_at.get(currency)
        if last is None:
            return True
        return (now - last).total_seconds() >= self._gamma_refresh_seconds

    def _refresh_gamma(self, currency: str, now: datetime) -> None:
        """Fetch + score one currency's chain, journal it, and (if healthy) cache the reading."""
        try:
            fetched = self._gamma_source.fetch_chain(currency)
        except MacroFetchError as exc:
            # NOT stamped: an outage must not seal this currency for a whole refresh window.
            logger.warning("options chain %s DEAD: %s", currency, exc)
            self._gamma_cache.pop(currency, None)
            self._journal_gamma(currency, self._clock(), None, MacroFreshness.DEAD)
            return
        # The observation instant is read AFTER the fetch returns, never the cycle-start ``now``:
        # back-dating it would both claim we knew the chain earlier than we did and turn our own
        # cycle latency into a fake "venue clock anomaly" when the snapshot is graded.
        observed_at = self._clock()
        self._gamma_refreshed_at[currency] = now
        if fetched.skipped_rows:
            # Split on purpose: ``unjoined`` is the expected expiry-roll skew (a settled series the
            # book still lists), while the remainder is a real parse concern. Logging one number
            # would make a benign roll look like a data-quality incident.
            logger.info(
                "options chain %s: %d parsed, %d dropped (%d unjoined at an expiry roll, "
                "%d malformed)",
                currency,
                len(fetched.chain.quotes),
                fetched.skipped_rows,
                fetched.unjoined_rows,
                fetched.skipped_rows - fetched.unjoined_rows,
            )
        profile = build_gamma_profile(fetched.chain, now=observed_at)
        if profile is None:
            # "No usable option in the chain" is an absence of information, not a gamma-flat
            # market — it is journaled as DEAD and published as no reading.
            logger.warning("options chain %s held no usable option (no reading)", currency)
            self._gamma_cache.pop(currency, None)
            self._journal_gamma(currency, observed_at, None, MacroFreshness.DEAD)
            return
        freshness = grade_chain_freshness(snapshot_at=profile.snapshot_at, now=observed_at)
        self._journal_gamma(currency, observed_at, profile, freshness)
        if freshness is MacroFreshness.DEAD:
            logger.warning(
                "options chain %s snapshot stamp is implausible vs the post-fetch clock "
                "(snapshot %s, observed %s) — dropped from the reading",
                currency,
                profile.snapshot_at.isoformat(),
                observed_at.isoformat(),
            )
            self._gamma_cache.pop(currency, None)
            return
        self._gamma_cache[currency] = profile
        # Convention-FREE readings lead: the unsigned notional and the flip level survive the open
        # question of which side the dealer holds, while the signed total does not — so it trails,
        # always next to the label that says which assumption produced it.
        logger.info(
            "gex %s: notional=%.4g flip=%s max_pain=%s walls=%s (%d instruments, %d expiries) | "
            "signed_total=%.4g under %s",
            currency,
            profile.gamma_notional_total,
            profile.gamma_flip_level,
            profile.max_pain,
            (profile.put_wall, profile.call_wall),
            profile.instrument_count,
            profile.expiry_count,
            profile.gex_total,
            profile.sign_convention,
        )

    def _journal_gamma(
        self,
        currency: str,
        observed_at: datetime,
        profile: Optional[GammaProfile],
        freshness: MacroFreshness,
    ) -> None:
        """Append one gamma row. ``observed_at`` is the POST-FETCH instant, not the cycle start."""
        if self._gamma_store is None:
            return
        try:
            if profile is None:
                self._gamma_store.record(
                    observed_at=observed_at,
                    currency=currency,
                    sign_convention=SIGN_CONVENTION,
                    freshness=freshness.value,
                )
                return
            self._gamma_store.record(
                observed_at=observed_at,
                currency=profile.currency,
                sign_convention=profile.sign_convention,
                freshness=freshness.value,
                spot=profile.spot,
                gex_total=profile.gex_total,
                gamma_notional_total=profile.gamma_notional_total,
                gamma_flip_level=profile.gamma_flip_level,
                max_pain=profile.max_pain,
                max_pain_expiry=profile.max_pain_expiry,
                max_pain_open_interest=profile.max_pain_open_interest,
                call_wall=profile.call_wall,
                put_wall=profile.put_wall,
                walls=[
                    {
                        "strike": wall.strike,
                        "call_oi": wall.call_open_interest,
                        "put_oi": wall.put_open_interest,
                        "gamma_notional": wall.gamma_notional,
                    }
                    for wall in profile.walls
                ],
                instrument_count=profile.instrument_count,
                expiry_count=profile.expiry_count,
                snapshot_at=profile.snapshot_at,
            )
        except Exception:  # noqa: BLE001 - a journal write must never abort the cycle
            logger.exception("gamma observation journal write failed for %s", currency)

    def _etf_field(self, symbol: str, now: datetime, state: UsSessionState) -> MacroField:
        try:
            quote = self._quote_source.fetch(symbol)
        except MacroFetchError as exc:
            logger.warning("macro ETF feed %s DEAD: %s", symbol, exc)
            return MacroField(
                name=symbol, kind="etf", value=None, event_time=None, freshness=MacroFreshness.DEAD,
                source="finnhub_quote", received_at=now, available_at=now,
                reception_status="missing", coverage="point",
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
            source=quote.source,
            received_at=quote.received_at,
            available_at=quote.available_at,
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
                source="yahoo_index", received_at=now, available_at=now,
                reception_status="missing", coverage="point",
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
            source=quote.source,
            received_at=quote.received_at,
            available_at=quote.available_at,
        )

    def _fred_field(self, series_id: str, now: datetime) -> MacroField:
        try:
            observation = self._fred_source.fetch_latest(series_id)
        except MacroFetchError as exc:
            logger.warning("macro FRED feed %s DEAD: %s", series_id, exc)
            return MacroField(
                name=series_id, kind="fred", value=None, event_time=None, freshness=MacroFreshness.DEAD,
                source="fred_series", received_at=now, available_at=now,
                reception_status="missing", coverage="latest_release",
            )
        freshness = grade_fred_freshness(event_time=observation.event_time, now=now)
        return MacroField(
            name=series_id,
            kind="fred",
            value=observation.value,
            event_time=observation.event_time,
            freshness=freshness,
            source=observation.source,
            received_at=observation.received_at,
            available_at=observation.available_at,
            coverage="latest_release",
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
                    source=field.source,
                    received_at=field.received_at,
                    available_at=field.available_at,
                    reception_status=field.reception_status.value,
                    coverage=field.coverage,
                    calculation_version=field.calculation_version,
                )
            except Exception:  # noqa: BLE001 - a journal write must never abort the cycle
                logger.exception("macro observation journal write failed for %s", field.name)

    def _collect_news(self, fetch_started_at: datetime) -> datetime:
        """Poll + journal crypto headlines (display-only, fully fail-soft).

        Isolated from every macro field: a feed outage, a vendor error, or a store fault is logged
        and swallowed here, because a headline the dashboard shows is worth exactly zero risk to the
        collection cycle that feeds the manage tick. Idempotent by ``article_id`` in the store, so
        re-polling the same recent articles each cycle inserts each headline once.
        """
        if self._news_source is None or self._news_store is None:
            return fetch_started_at
        try:
            articles = self._news_source.fetch(limit=self._news_limit)
        except Exception:  # noqa: BLE001 - display-only lane, never aborts the cycle
            logger.warning("crypto news feed unavailable this cycle", exc_info=True)
            return self._completion_time(fetch_started_at)
        observed_at = self._completion_time(fetch_started_at)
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
        return observed_at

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
    gamma_transport: Optional[DeribitPublicRestTransport] = None,
) -> MacroContextCollector:
    """Compose a live macro collector at a runtime data-dir (env-keyed, durable store).

    ``transport`` is injectable as a fake under test; production builds the env-keyed
    :class:`MacroRestTransport`. The store lives on the DEDICATED ``macro_observations.sqlite3``
    file at ``base_path`` (isolated from every trading-critical sqlite plane). ``context_sink``
    (optional) receives each assembled MarketContext for the B4 manage/N5 scan read; None keeps the
    collector journal-only.

    ``gamma_transport`` is the INN-1 options lane's own KEY-LESS transport (Deribit public GET). It
    is a separate injection point from ``transport`` because the two surfaces have different
    credential contracts — a test that fakes one must fake the other rather than silently reaching
    the network on the un-faked half.
    """
    base = Path(base_path)
    base.mkdir(parents=True, exist_ok=True)
    macro_transport = transport or MacroRestTransport(credential_provider)
    options_transport = gamma_transport or DeribitPublicRestTransport()
    capabilities = macro_source_capabilities(credential_provider)
    has_finnhub = capabilities["finnhub"] == "configured"
    has_fred = capabilities["fred"] == "configured"
    logger.info(
        "macro source capabilities: finnhub=%s fred=%s yahoo=%s deribit=%s",
        capabilities["finnhub"],
        capabilities["fred"],
        capabilities["yahoo"],
        capabilities["deribit"],
    )
    store = SqliteMacroObservationStore(base / MACRO_OBSERVATIONS_DB_FILENAME)
    return MacroContextCollector(
        quote_source=FinnhubQuoteSource(macro_transport) if has_finnhub else None,
        etf_symbols=DEFAULT_ETF_SYMBOLS if has_finnhub else (),
        # Index LEVELS (^VIX / ^TNX) via the key-less Yahoo feed — the regime information the ETF
        # proxies structurally cannot carry. Unofficial vendor: every failure degrades to DEAD and
        # is dropped from scoring, so this can never block or distort a cycle.
        index_source=YahooIndexSource(macro_transport),
        index_symbols=DEFAULT_INDEX_SYMBOLS,
        fred_source=FredSeriesSource(macro_transport) if has_fred else None,
        fred_series=DEFAULT_FRED_SERIES if has_fred else (),
        store=store,
        clock=clock,
        context_sink=context_sink,
        # Display-only news lane on the SAME allowlisted transport/credential the quote source
        # already uses — no new host, no new secret, no trading consumer.
        news_source=FinnhubNewsSource(macro_transport) if has_finnhub else None,
        news_store=(
            SqliteNewsObservationStore(base / _NEWS_DB_FILENAME)
            if has_finnhub
            else None
        ),
        # INN-1 dealer-gamma lane: key-less Deribit public GETs on their OWN allowlist/transport,
        # journaled to their OWN sqlite plane, on their own slow sub-cadence. Record-only — no
        # judgment consumer exists, and the sign convention is declared-not-proven (option_gamma).
        gamma_source=DeribitOptionChainSource(options_transport),
        gamma_store=SqliteGexObservationStore(base / _GEX_DB_FILENAME),
        gamma_currencies=DEFAULT_GAMMA_CURRENCIES,
        source_capabilities=capabilities,
    )


__all__ = [
    "DEFAULT_ETF_SYMBOLS",
    "DEFAULT_GAMMA_CURRENCIES",
    "DEFAULT_INDEX_SYMBOLS",
    "DEFAULT_FRED_SERIES",
    "MACRO_OBSERVATIONS_DB_FILENAME",
    "MacroCollectionError",
    "MacroContextCollector",
    "build_macro_collector",
    "env_macro_credentials",
    "macro_source_capabilities",
]
