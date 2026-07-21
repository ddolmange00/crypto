"""O6 macro collector (Stage 1) — assemble + journal, fail-soft, DEAD fault injection."""

from __future__ import annotations

import pytest

from datetime import datetime, timedelta, timezone

from auto_trade.infra.macro_observations import SqliteMacroObservationStore
from auto_trade.observe.macro_collector import (
    MacroContextCollector,
    build_macro_collector,
    env_macro_credentials,
)
from auto_trade.observe.sources.base import TransportNetworkError, TransportResponse
from auto_trade.observe.sources.macro_sources import (
    EtfQuote,
    FinnhubQuoteSource,
    FredObservation,
    FredSeriesSource,
)
from auto_trade.observe.sources.macro_transport import MacroRestRequest
from auto_trade.observe.us_session import MacroFreshness, UsSessionState


NOW = datetime(2026, 7, 22, 15, 0, tzinfo=timezone.utc)  # Wed regular session


class _StubQuoteSource:
    """Stub Finnhub quote source: symbol -> EtfQuote, or raise for a 'dead' symbol."""

    def __init__(self, dead: set = frozenset()) -> None:
        self._dead = set(dead)

    def fetch(self, symbol: str) -> EtfQuote:
        from auto_trade.observe.sources.macro_sources import MacroFetchError

        symbol = symbol.upper()
        if symbol in self._dead:
            raise MacroFetchError(f"{symbol}: injected dead feed")
        return EtfQuote(
            symbol=symbol, price=100.0, change_pct=0.5, prev_close=99.5,
            event_time=NOW - timedelta(seconds=30),
        )


class _StubFredSource:
    def __init__(self, dead: set = frozenset()) -> None:
        self._dead = set(dead)

    def fetch_latest(self, series_id: str) -> FredObservation:
        from auto_trade.observe.sources.macro_sources import MacroFetchError

        series_id = series_id.upper()
        if series_id in self._dead:
            raise MacroFetchError(f"{series_id}: injected dead feed")
        return FredObservation(
            series_id=series_id, value=4.57, event_time=NOW - timedelta(days=2)
        )


def _collector(tmp_path, *, dead_etf=frozenset(), dead_fred=frozenset()):
    store = SqliteMacroObservationStore(tmp_path / "macro.sqlite3")
    return (
        MacroContextCollector(
            quote_source=_StubQuoteSource(dead_etf),
            fred_source=_StubFredSource(dead_fred),
            store=store,
            clock=lambda: NOW,
            etf_symbols=("SPY", "QQQ"),
            fred_series=("DGS10",),
        ),
        store,
    )


def test_collect_assembles_and_journals(tmp_path) -> None:
    collector, store = _collector(tmp_path)
    ctx = collector.collect_and_record()
    assert ctx.us_market.session_state is UsSessionState.REGULAR
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH
    assert ctx.us_market.field("DGS10").freshness is MacroFreshness.FRESH
    assert not ctx.us_market.any_dead
    # Journaled with per-field event_time.
    rows = store.latest_as_of(NOW)
    assert {(r.kind, r.symbol) for r in rows} == {("etf", "SPY"), ("etf", "QQQ"), ("fred", "DGS10")}
    spy = next(r for r in rows if r.symbol == "SPY")
    assert spy.event_time == (NOW - timedelta(seconds=30)).timestamp()


def test_one_dead_etf_does_not_sink_the_others(tmp_path) -> None:
    collector, store = _collector(tmp_path, dead_etf={"QQQ"})
    ctx = collector.collect_and_record()
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH
    assert ctx.us_market.field("QQQ").freshness is MacroFreshness.DEAD
    assert ctx.us_market.dead_fields == ("QQQ",)
    # The dead field is still journaled (auditable outage).
    rows = store.latest_as_of(NOW)
    qqq = next(r for r in rows if r.symbol == "QQQ")
    assert qqq.freshness == "DEAD"
    assert qqq.value is None


def test_fred_dead_feed_is_dead_not_silent(tmp_path) -> None:
    # The V2 FRED silent-death regression proof: a dead FRED feed surfaces DEAD, not neutral.
    collector, store = _collector(tmp_path, dead_fred={"DGS10"})
    ctx = collector.collect_and_record()
    assert ctx.us_market.field("DGS10").freshness is MacroFreshness.DEAD


def test_fault_injection_transport_failure_becomes_dead(tmp_path) -> None:
    # Design Stage-2-entry criterion #3: a broken transport (bad host / revoked key) must
    # surface DEAD, the structural antidote to the FRED NXDOMAIN silent-death.
    class _ExplodingTransport:
        def fetch(self, request: MacroRestRequest) -> TransportResponse:
            raise TransportNetworkError("https://finnhub.io/api/v1/quote?token=***", reason="dns")

    store = SqliteMacroObservationStore(tmp_path / "macro.sqlite3")
    transport = _ExplodingTransport()
    collector = MacroContextCollector(
        quote_source=FinnhubQuoteSource(transport),
        fred_source=FredSeriesSource(transport),
        store=store,
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=("DGS10",),
    )
    ctx = collector.collect_and_record()
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.DEAD
    assert ctx.us_market.field("DGS10").freshness is MacroFreshness.DEAD
    assert ctx.us_market.any_dead


def test_weekend_holds_last_close_session_closed(tmp_path) -> None:
    # Completion criterion: on a weekend the ETF quote (last Friday close) grades SESSION_CLOSED.
    saturday = datetime(2026, 7, 25, 15, 0, tzinfo=timezone.utc)
    from auto_trade.observe.us_session import last_regular_close

    class _FridayCloseSource:
        def fetch(self, symbol: str) -> EtfQuote:
            return EtfQuote(
                symbol=symbol.upper(), price=100.0, change_pct=0.0, prev_close=100.0,
                event_time=last_regular_close(saturday),
            )

    store = SqliteMacroObservationStore(tmp_path / "macro.sqlite3")
    collector = MacroContextCollector(
        quote_source=_FridayCloseSource(),
        fred_source=_StubFredSource(),
        store=store,
        clock=lambda: saturday,
        etf_symbols=("SPY",),
        fred_series=("DGS10",),
    )
    ctx = collector.collect_and_record()
    assert ctx.us_market.session_state is UsSessionState.CLOSED_WEEKEND
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.SESSION_CLOSED
    assert not ctx.us_market.field("SPY").is_dead


def test_build_macro_collector_with_fake_transport(tmp_path) -> None:
    # Composition helper wires env-keyed transport; here inject a fake so no network/key is used.
    class _FakeTransport:
        def fetch(self, request: MacroRestRequest) -> TransportResponse:
            stamp = int((NOW - timedelta(seconds=10)).timestamp())
            if request.host_key == "finnhub":
                body = '{"c":100,"dp":0.5,"pc":99.5,"t":%d}' % stamp
            elif request.host_key == "yahoo":
                # Yahoo chart shape: the level + a previous close (change is derived from the two).
                body = (
                    '{"chart":{"error":null,"result":[{"meta":'
                    '{"regularMarketPrice":17.05,"chartPreviousClose":18.65,'
                    '"regularMarketTime":%d}}]}}' % stamp
                )
            else:
                body = '{"observations":[{"date":"2026-07-20","value":"4.5"}]}'
            return TransportResponse(
                status_code=200, body=body, headers=(), received_time=NOW, received_monotonic=1.0
            )

    collector = build_macro_collector(tmp_path, transport=_FakeTransport(), clock=lambda: NOW)
    ctx = collector.collect_and_record()
    # Default universe: 5 ETFs + 2 FRED series + 2 index LEVELS (^VIX/^TNX via Yahoo).
    assert len(ctx.us_market.fields) == 9
    assert not ctx.us_market.any_dead
    # The index feed carries the LEVEL the ETF proxies structurally cannot express.
    vix = ctx.us_market.field("^VIX")
    assert vix.kind == "index"
    assert vix.value == pytest.approx(17.05)
    # …and a previous-session change derived from the two levels (sign must follow the real move).
    assert vix.change_pct == pytest.approx((17.05 - 18.65) / 18.65 * 100.0)


def test_env_credentials_reads_expected_vars(monkeypatch) -> None:
    monkeypatch.setenv("FINNHUB_API_KEY", "fk")
    monkeypatch.setenv("FRED_API_KEY", "rk")
    assert env_macro_credentials("finnhub") == "fk"
    assert env_macro_credentials("fred") == "rk"
    assert env_macro_credentials("unknown") is None


def test_context_sink_receives_the_assembled_context(tmp_path) -> None:
    # B4 plumbing: an injected sink receives every assembled MarketContext for the manage-tick read.
    store = SqliteMacroObservationStore(tmp_path / "macro.sqlite3")
    published = []
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=store,
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=("DGS10",),
        context_sink=published.append,
    )
    ctx = collector.collect_and_record()
    assert published == [ctx]


def test_context_sink_error_never_sinks_the_cycle(tmp_path) -> None:
    # A sink that raises must not abort the collection cycle (fail-soft publish).
    store = SqliteMacroObservationStore(tmp_path / "macro.sqlite3")

    def _boom(_ctx):
        raise RuntimeError("sink down")

    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=store,
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=("DGS10",),
        context_sink=_boom,
    )
    ctx = collector.collect_and_record()  # does not raise
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH


# --- display-only news lane (2026-07-22) ----------------------------------------------


class _StubNewsSource:
    """Returns a fixed article set, or raises to simulate a feed outage."""

    def __init__(self, *, boom: bool = False) -> None:
        self._boom = boom
        self.calls = 0

    def fetch(self, *, limit: int = 20):
        self.calls += 1
        if self._boom:
            raise RuntimeError("news feed exploded")
        from auto_trade.observe.sources.macro_sources import NewsArticle

        return [
            NewsArticle(
                article_id="n1",
                headline="BTC does a thing",
                source="CoinDesk",
                url="https://x/1",
                summary="s",
                published_at=NOW - timedelta(minutes=10),
            )
        ]


def _news_collector(tmp_path, *, boom=False, store_boom=False):
    from auto_trade.infra.news_observations import SqliteNewsObservationStore

    news_store = SqliteNewsObservationStore(tmp_path / "news.sqlite3")
    if store_boom:
        class _BoomStore:
            def record(self, **_kw):
                raise RuntimeError("store exploded")

        news_store = _BoomStore()
    source = _StubNewsSource(boom=boom)
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(frozenset()),
        fred_source=_StubFredSource(frozenset()),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=("DGS10",),
        news_source=source,
        news_store=news_store,
    )
    return collector, news_store, source


def test_news_is_recorded_alongside_the_macro_cycle(tmp_path) -> None:
    collector, news_store, _ = _news_collector(tmp_path)
    ctx = collector.collect_and_record()

    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH  # macro unaffected
    rows = news_store.recent(NOW)
    assert [r.headline for r in rows] == ["BTC does a thing"]


def test_news_feed_outage_never_sinks_the_macro_cycle(tmp_path) -> None:
    """THE ISOLATION LOCK. The news lane is display-only, so its failure must not cost the
    MarketContext that the manage tick's risk_score depends on."""
    collector, _, source = _news_collector(tmp_path, boom=True)

    ctx = collector.collect_and_record()  # must NOT raise

    assert source.calls == 1
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH
    assert not ctx.us_market.any_dead


def test_news_store_fault_never_sinks_the_macro_cycle(tmp_path) -> None:
    collector, _, _ = _news_collector(tmp_path, store_boom=True)
    ctx = collector.collect_and_record()  # must NOT raise
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH


def test_collector_without_news_wiring_is_unchanged(tmp_path) -> None:
    """Keyless / unwired deploys keep the pre-news behaviour exactly (no lane, no calls)."""
    collector, _store = _collector(tmp_path)
    ctx = collector.collect_and_record()
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH


def test_bond_index_close_is_not_mis_graded_as_a_dead_feed(tmp_path) -> None:
    """채권은 15:00 ET 마감 — 주식(16:00) 기준 30분 허용치를 그대로 쓰면 정상 종가가 DEAD 가 된다.

    라이브 실측(2026-07-22 ~17:00 ET): ^TNX 가 14:59 ET 프린트로 DEAD 판정됐고 ^VIX 는 16:15 ET 라
    통과했다. 피드 고장이 아니라 시장 구조(마감 1시간 차이)이므로 인덱스 전용 허용치로 분리했다.
    """
    from dataclasses import replace as _replace

    from auto_trade.observe.macro_collector import _INDEX_CLOSED_TOLERANCE_SECONDS
    from auto_trade.observe.sources.macro_sources import EtfQuote
    from auto_trade.observe.us_session import last_regular_close

    after_close = datetime(2026, 7, 21, 21, 30, tzinfo=timezone.utc)  # 17:30 ET
    bond_close = last_regular_close(after_close) - timedelta(hours=1)  # 15:00 ET 채권 마감

    class _BondIndexSource:
        def fetch(self, symbol: str) -> EtfQuote:
            return EtfQuote(
                symbol=symbol, price=4.628, change_pct=0.65, prev_close=4.598,
                event_time=bond_close,
            )

    class _StubQuotes:
        def fetch(self, symbol: str) -> EtfQuote:
            return EtfQuote(
                symbol=symbol, price=100.0, change_pct=0.0, prev_close=100.0,
                event_time=last_regular_close(after_close),
            )

    collector = MacroContextCollector(
        quote_source=_StubQuotes(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "m.sqlite3"),
        clock=lambda: after_close,
        etf_symbols=("SPY",),
        fred_series=(),
        index_source=_BondIndexSource(),
        index_symbols=("^TNX",),
    )
    ctx = collector.collect_and_record()

    tnx = ctx.us_market.field("^TNX")
    assert tnx.freshness is MacroFreshness.SESSION_CLOSED  # DEAD 아님
    assert not tnx.is_dead
    # 허용치가 실제 구조 차이(1시간)를 덮는다.
    assert _INDEX_CLOSED_TOLERANCE_SECONDS >= 3600
