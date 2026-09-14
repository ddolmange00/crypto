"""O6 macro collector (Stage 1) — assemble + journal, fail-soft, DEAD fault injection."""

from __future__ import annotations

import pytest

from datetime import datetime, timedelta, timezone

from auto_trade.storage.macro_observations import SqliteMacroObservationStore
from auto_trade.market_data.macro_collector import (
    MacroContextCollector,
    build_macro_collector,
    env_macro_credentials,
    macro_source_capabilities,
)
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse
from auto_trade.market_data.sources.macro_sources import (
    EtfQuote,
    FinnhubQuoteSource,
    FredObservation,
    FredSeriesSource,
)
from auto_trade.market_data.sources.macro_transport import MacroRestRequest
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState


NOW = datetime(2026, 7, 22, 15, 0, tzinfo=timezone.utc)  # Wed regular session


class _StubQuoteSource:
    """Stub Finnhub quote source: symbol -> EtfQuote, or raise for a 'dead' symbol."""

    def __init__(self, dead: set = frozenset()) -> None:
        self._dead = set(dead)

    def fetch(self, symbol: str) -> EtfQuote:
        from auto_trade.market_data.sources.macro_sources import MacroFetchError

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
        from auto_trade.market_data.sources.macro_sources import MacroFetchError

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


def test_macro_rows_are_pit_visible_only_after_fetch_completion(tmp_path) -> None:
    cycle_started = NOW
    fetch_finished = NOW + timedelta(seconds=7)
    market_event = NOW - timedelta(seconds=30)
    wall = [cycle_started]

    class _AdvancingQuoteSource:
        def fetch(self, symbol: str) -> EtfQuote:
            wall[0] = fetch_finished
            return EtfQuote(
                symbol=symbol,
                price=100.0,
                change_pct=0.5,
                prev_close=99.5,
                event_time=market_event,
            )

    store = SqliteMacroObservationStore(tmp_path / "macro.sqlite3")
    collector = MacroContextCollector(
        quote_source=_AdvancingQuoteSource(),
        fred_source=None,
        store=store,
        clock=lambda: wall[0],
        etf_symbols=("SPY",),
        fred_series=(),
    )

    context = collector.collect_and_record()

    # The source event remains market provenance. Knowledge availability is the later
    # post-fetch instant, so a historical/replay read during the fetch must see nothing.
    assert context.resolved_at == fetch_finished
    field = context.us_market.field("SPY")
    assert field is not None
    assert field.received_at == fetch_finished
    assert field.available_at == fetch_finished
    assert store.latest_as_of(cycle_started + timedelta(seconds=1)) == []
    rows = store.latest_as_of(fetch_finished)
    assert len(rows) == 1
    assert rows[0].observed_at == fetch_finished.timestamp()
    assert rows[0].event_time == market_event.timestamp()
    assert rows[0].source == "unstamped"
    assert rows[0].received_at == fetch_finished.timestamp()
    assert rows[0].available_at == fetch_finished.timestamp()
    assert rows[0].reception_status == "delivered"
    assert rows[0].coverage == "point"
    assert rows[0].calculation_version == "raw_v1"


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
    assert qqq.source == "finnhub_quote"
    assert qqq.reception_status == "missing"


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
    from auto_trade.market_data.us_session import last_regular_close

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

    collector = build_macro_collector(
        tmp_path,
        credential_provider=lambda _host: "test-key",
        transport=_FakeTransport(),
        clock=lambda: NOW,
        # The options lane has its OWN key-less transport, so it must be faked too — otherwise this
        # unit test would reach the live Deribit endpoints.
        gamma_transport=_FakeDeribitTransport(),
    )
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


def test_build_macro_collector_keeps_keyless_index_lane_without_vendor_keys(tmp_path) -> None:
    requested_hosts = []

    class _KeylessTransport:
        def fetch(self, request: MacroRestRequest) -> TransportResponse:
            requested_hosts.append(request.host_key)
            assert request.host_key == "yahoo"
            stamp = int((NOW - timedelta(seconds=10)).timestamp())
            body = (
                '{"chart":{"error":null,"result":[{"meta":'
                '{"regularMarketPrice":17.05,"chartPreviousClose":18.65,'
                '"regularMarketTime":%d}}]}}' % stamp
            )
            return TransportResponse(
                status_code=200,
                body=body,
                headers=(),
                received_time=NOW,
                received_monotonic=1.0,
            )

    collector = build_macro_collector(
        tmp_path,
        credential_provider=lambda _host: None,
        transport=_KeylessTransport(),
        gamma_transport=_FakeDeribitTransport(),
        clock=lambda: NOW,
    )
    context = collector.collect_and_record()

    assert set(context.us_market.fields) == {"^VIX", "^TNX"}
    assert requested_hosts == ["yahoo", "yahoo"]
    assert collector.source_capabilities == {
        "finnhub": "missing_credential",
        "fred": "missing_credential",
        "yahoo": "keyless_available",
        "deribit": "keyless_available",
    }


def test_macro_capability_status_never_exposes_secret_material() -> None:
    secret = "super-secret-token-value"
    capabilities = macro_source_capabilities(
        lambda host: secret if host == "finnhub" else None
    )
    assert capabilities == {
        "finnhub": "configured",
        "fred": "missing_credential",
        "yahoo": "keyless_available",
        "deribit": "keyless_available",
    }
    assert secret not in repr(capabilities)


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
        from auto_trade.market_data.sources.macro_sources import NewsArticle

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
    from auto_trade.storage.news_observations import SqliteNewsObservationStore

    # Retention must share the scenario clock. Using the host wall clock makes this fixture
    # delete its just-inserted July headline once the real calendar moves beyond 14 days.
    news_store = SqliteNewsObservationStore(
        tmp_path / "news.sqlite3", wall_clock=lambda: NOW
    )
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


def test_news_rows_are_pit_visible_only_after_fetch_completion(tmp_path) -> None:
    from auto_trade.storage.news_observations import SqliteNewsObservationStore

    fetch_finished = NOW + timedelta(seconds=7)
    wall = [NOW]

    class _AdvancingNewsSource(_StubNewsSource):
        def fetch(self, *, limit: int = 20):
            wall[0] = fetch_finished
            return super().fetch(limit=limit)

    news_store = SqliteNewsObservationStore(
        tmp_path / "news.sqlite3", wall_clock=lambda: wall[0]
    )
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=None,
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: wall[0],
        etf_symbols=("SPY",),
        fred_series=(),
        news_source=_AdvancingNewsSource(),
        news_store=news_store,
    )

    context = collector.collect_and_record()

    assert news_store.recent(NOW + timedelta(seconds=1)) == []
    rows = news_store.recent(fetch_finished)
    assert len(rows) == 1 and rows[0].observed_at == fetch_finished.timestamp()
    assert context.news is not None and context.news.resolved_at == fetch_finished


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

    from auto_trade.market_data.macro_collector import _INDEX_CLOSED_TOLERANCE_SECONDS
    from auto_trade.market_data.sources.macro_sources import EtfQuote
    from auto_trade.market_data.us_session import last_regular_close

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


# --- INN-1 dealer-gamma (GEX) lane, record-only ----------------------------------------

_GEX_EXPIRY_MS = 1785052800000  # 2026-07-26 08:00Z (a real Deribit expiry stamp)


def _deribit_bodies(*, stamp_ms: int):
    """Trimmed VERBATIM field sets from the live Deribit public endpoints (probed 2026-07-26)."""
    from auto_trade.storage.deribit_endpoints import (
        BOOK_SUMMARY_PATH,
        INDEX_PRICE_PATH,
        INSTRUMENTS_PATH,
    )

    return {
        INDEX_PRICE_PATH: {"result": {"index_price": 64340.63}},
        INSTRUMENTS_PATH: {
            "result": [
                {
                    "instrument_name": "BTC-26JUL26-58000-P",
                    "option_type": "put",
                    "strike": 58000.0,
                    "expiration_timestamp": _GEX_EXPIRY_MS,
                    "contract_size": 1.0,
                },
                {
                    "instrument_name": "BTC-26JUL26-70000-C",
                    "option_type": "call",
                    "strike": 70000.0,
                    "expiration_timestamp": _GEX_EXPIRY_MS,
                    "contract_size": 1.0,
                },
            ]
        },
        BOOK_SUMMARY_PATH: {
            "result": [
                {
                    "instrument_name": "BTC-26JUL26-58000-P",
                    "open_interest": 400.0,
                    "mark_iv": 41.2,
                    "underlying_price": 64566.4,
                    "interest_rate": 0.0,
                    "creation_timestamp": stamp_ms,
                },
                {
                    "instrument_name": "BTC-26JUL26-70000-C",
                    "open_interest": 900.0,
                    "mark_iv": 39.7,
                    "underlying_price": 64566.4,
                    "interest_rate": 0.0,
                    "creation_timestamp": stamp_ms,
                },
            ]
        },
    }


class _FakeDeribitTransport:
    """Key-less options transport stand-in: canned payloads + a request counter."""

    def __init__(self, *, stamp: datetime = None, fail: bool = False) -> None:
        self._stamp_ms = int(((stamp or (NOW - timedelta(seconds=30)))).timestamp() * 1000)
        self._fail = fail
        self.calls = 0

    def fetch(self, request) -> TransportResponse:
        import json as _json

        self.calls += 1
        if self._fail:
            raise TransportNetworkError("https://www.deribit.com/x", reason="injected outage")
        body = _deribit_bodies(stamp_ms=self._stamp_ms)[request.path]
        return TransportResponse(
            status_code=200, body=_json.dumps(body), headers=(),
            received_time=NOW, received_monotonic=1.0,
        )


def _gamma_collector(tmp_path, *, transport=None, currencies=("BTC",), refresh=300.0):
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource

    options_transport = transport if transport is not None else _FakeDeribitTransport()
    gex_store = SqliteGexObservationStore(tmp_path / "gex.sqlite3")
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=(),
        gamma_source=DeribitOptionChainSource(options_transport),
        gamma_store=gex_store,
        gamma_currencies=currencies,
        gamma_refresh_seconds=refresh,
    )
    return collector, gex_store, options_transport


def test_gamma_lane_publishes_a_reading_and_journals_it(tmp_path) -> None:
    collector, gex_store, _transport = _gamma_collector(tmp_path)
    ctx = collector.collect_and_record()

    profile = ctx.gamma_profile("btc")
    assert profile is not None
    assert profile.currency == "BTC"
    assert profile.spot == pytest.approx(64340.63)
    assert profile.instrument_count == 2
    assert profile.sign_convention == "dealer_long_call_short_put"
    # Journaled to the DEDICATED gamma plane with the chain's own source stamp.
    rows = gex_store.latest_as_of(NOW)
    assert [row.currency for row in rows] == ["BTC"]
    assert rows[0].freshness == MacroFreshness.FRESH.value
    assert rows[0].gex_total == pytest.approx(profile.gex_total)
    assert rows[0].snapshot_at == profile.snapshot_at.timestamp()
    # The macro journal is untouched by the options lane (separate planes).
    assert {(r.kind, r.symbol) for r in _macro_rows(collector)} == {("etf", "SPY")}


def _macro_rows(collector):
    return collector._store.latest_as_of(NOW)  # noqa: SLF001 - plane isolation assertion


def test_gamma_lane_is_absent_when_unwired_and_the_cycle_is_unchanged(tmp_path) -> None:
    collector, _store = _collector(tmp_path)
    ctx = collector.collect_and_record()
    assert dict(ctx.option_gamma) == {}
    assert ctx.gamma_profile("BTC") is None
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH


def test_an_options_feed_outage_is_dead_and_never_sinks_the_macro_cycle(tmp_path) -> None:
    collector, gex_store, _transport = _gamma_collector(
        tmp_path, transport=_FakeDeribitTransport(fail=True)
    )
    ctx = collector.collect_and_record()  # does not raise
    # Macro fields are untouched…
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH
    # …and the outage is published as NO READING, not as a measured zero.
    assert ctx.gamma_profile("BTC") is None
    row = gex_store.latest_as_of(NOW)[0]
    assert row.freshness == MacroFreshness.DEAD.value
    assert row.gex_total is None


def test_a_gamma_store_fault_never_sinks_the_cycle(tmp_path) -> None:
    collector, _gex_store, _transport = _gamma_collector(tmp_path)

    class _BrokenStore:
        def record(self, **_kwargs):
            raise RuntimeError("gamma store down")

    collector._gamma_store = _BrokenStore()  # noqa: SLF001 - fault injection
    ctx = collector.collect_and_record()  # does not raise
    assert ctx.gamma_profile("BTC") is not None


def test_the_slow_sub_cadence_reuses_the_cached_chain_between_refreshes(tmp_path) -> None:
    """Three GETs per refresh — a second cycle inside the window must add none."""
    collector, _gex_store, transport = _gamma_collector(tmp_path, refresh=300.0)
    collector.collect_and_record(NOW)
    first_calls = transport.calls
    assert first_calls == 3

    ctx = collector.collect_and_record(NOW + timedelta(seconds=120))
    assert transport.calls == first_calls  # cached, no re-fetch
    assert ctx.gamma_profile("BTC") is not None

    collector.collect_and_record(NOW + timedelta(seconds=301))
    assert transport.calls == first_calls + 3  # window elapsed -> refreshed


def test_a_stale_chain_stamp_is_journaled_but_dropped_from_the_reading(tmp_path) -> None:
    collector, gex_store, _transport = _gamma_collector(
        tmp_path, transport=_FakeDeribitTransport(stamp=NOW - timedelta(hours=9))
    )
    ctx = collector.collect_and_record()
    assert ctx.gamma_profile("BTC") is None  # no reading — a 9h-old chain is not an observation
    row = gex_store.latest_as_of(NOW)[0]
    assert row.freshness == MacroFreshness.DEAD.value
    assert row.gex_total is not None  # the computed value is still auditable in the journal


def test_one_dead_currency_does_not_cost_the_other(tmp_path) -> None:
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource
    from auto_trade.market_data.sources.macro_sources import MacroFetchError

    class _EthDown:
        def __init__(self) -> None:
            self._inner = DeribitOptionChainSource(_FakeDeribitTransport())

        def fetch_chain(self, currency: str):
            if currency.upper() == "ETH":
                raise MacroFetchError("ETH: injected outage")
            return self._inner.fetch_chain(currency)

    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=(),
        gamma_source=_EthDown(),
        gamma_store=SqliteGexObservationStore(tmp_path / "gex.sqlite3"),
        gamma_currencies=("BTC", "ETH"),
    )
    ctx = collector.collect_and_record()
    assert ctx.gamma_profile("BTC") is not None
    assert ctx.gamma_profile("ETH") is None


_GAMMA_LANE_LAYERS = ("strategy", "scenario", "entry", "risk", "execute", "manage", "weapons")
_GAMMA_LANE_MODULES = ("option_gamma", "gex_observations", "deribit_options", "deribit_transport")
# TYPE tokens, not module names. An import-name scan alone is bypassable: a decision layer could
# reach the very same signed object through any module that RE-EXPORTS it (``MarketContext``
# already carries ``option_gamma`` profiles), and the import line would name an innocent module.
# Banning the type's own spelling closes that route regardless of how it is reached.
_GAMMA_LANE_TOKENS = ("GammaProfile", "GammaWall", "OptionChain", "OptionQuote", "gex_total")


def _gamma_lane_root():
    from pathlib import Path

    return Path(__file__).resolve().parents[3] / "00_auto_trade" / "src" / "auto_trade"


def test_the_gamma_lane_reaches_no_judgment_module(tmp_path) -> None:
    """Record-only lock: the gamma plane must not be imported by any decision layer."""
    import ast

    root = _gamma_lane_root()
    offenders = []
    for layer in _GAMMA_LANE_LAYERS:
        for path in (root / layer).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.ImportFrom):
                    names.append(node.module or "")
                elif isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                for name in names:
                    if any(watched_name in name for watched_name in _GAMMA_LANE_MODULES):
                        offenders.append(f"{path}:{node.lineno}:{name}")
    assert not offenders, offenders


def test_no_judgment_module_names_a_gamma_lane_type(tmp_path) -> None:
    """Re-export bypass lock: the signed gamma TYPES may not be named in a decision layer at all.

    The import scan above is keyed on module names, so a layer could obtain a ``GammaProfile`` (and
    with it ``gex_total`` / ``sign_convention``, the UNMEASURED dealer-side assumption) from any
    module that re-exports one — ``observe/market_context`` already hangs them on ``MarketContext``
    — while every import line still looks innocent. Scanning for the identifiers themselves is what
    makes the INN-1b boundary hold under re-export. The sanctioned crossing is the sign-free
    ``observe/gamma_fact.GammaPinFact``, which by construction carries none of these.
    """
    import ast

    root = _gamma_lane_root()
    watched = frozenset(_GAMMA_LANE_TOKENS)
    offenders = []
    for layer in _GAMMA_LANE_LAYERS:
        for path in (root / layer).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                # IDENTIFIERS ONLY (AST, not text): prose may name the boundary it describes —
                # this test bans USING the symbol, in any of the forms that would reach one.
                used = []
                if isinstance(node, ast.Name):
                    used.append(node.id)
                elif isinstance(node, ast.Attribute):
                    used.append(node.attr)
                elif isinstance(node, ast.alias):
                    used.extend(item for item in (node.name, node.asname) if item)
                elif isinstance(node, ast.keyword) and node.arg:
                    used.append(node.arg)
                elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    used.append(node.name)
                elif isinstance(node, ast.arg):
                    used.append(node.arg)
                for name in used:
                    if name in watched:
                        offenders.append(f"{path}:{node.lineno}:{name}")
    assert not offenders, offenders


# --- INN-1 hardening: budget, ordering, retry, post-fetch stamping ---------------------


class _SlowDeribitTransport(_FakeDeribitTransport):
    """Serves payloads but burns ``cost_seconds`` of the injected monotonic clock per request."""

    def __init__(self, elapsed: list, *, cost_seconds: float, **kwargs) -> None:
        super().__init__(**kwargs)
        self._elapsed = elapsed
        self._cost = float(cost_seconds)

    def fetch(self, request):
        self._elapsed[0] += self._cost
        return super().fetch(request)


def test_a_stalling_options_vendor_cannot_spend_the_gamma_lane_budget_on_every_currency(
    tmp_path,
) -> None:
    """The wall-clock ceiling cuts the round off; the second currency is skipped, not attempted."""
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource

    elapsed = [0.0]
    transport = _SlowDeribitTransport(elapsed, cost_seconds=6.0)  # 3 GETs = 18s per currency
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=(),
        gamma_source=DeribitOptionChainSource(transport),
        gamma_store=SqliteGexObservationStore(tmp_path / "gex.sqlite3"),
        gamma_currencies=("BTC", "ETH"),
        gamma_budget_seconds=12.0,
        monotonic=lambda: elapsed[0],
    )
    ctx = collector.collect_and_record()
    # First currency consumed 18s > the 12s ceiling, so the second is never even requested.
    assert transport.calls == 3
    assert ctx.gamma_profile("BTC") is not None
    assert ctx.gamma_profile("ETH") is None
    # The macro lane is completely unaffected by the options stall.
    assert ctx.us_market.field("SPY").freshness is MacroFreshness.FRESH


def test_a_budget_skipped_currency_retries_on_the_next_cycle(tmp_path) -> None:
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource

    elapsed = [0.0]
    transport = _SlowDeribitTransport(elapsed, cost_seconds=6.0)
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=(),
        gamma_source=DeribitOptionChainSource(transport),
        gamma_store=SqliteGexObservationStore(tmp_path / "gex.sqlite3"),
        gamma_currencies=("BTC", "ETH"),
        gamma_budget_seconds=12.0,
        monotonic=lambda: elapsed[0],
    )
    collector.collect_and_record(NOW)
    assert transport.calls == 3
    # Next macro tick (inside the 300s refresh window): BTC is stamped and skipped, ETH was NEVER
    # stamped, so it is the one retried — a spent budget must not seal a currency for a window.
    ctx = collector.collect_and_record(NOW + timedelta(seconds=120))
    assert transport.calls == 6
    assert ctx.gamma_profile("ETH") is not None


def test_the_judgment_bearing_context_is_published_before_any_options_io(tmp_path) -> None:
    """A slow options vendor must not delay the frame the manage tick reads."""
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource

    published = []
    order = []

    class _OrderingTransport(_FakeDeribitTransport):
        def fetch(self, request):
            order.append(("fetch", len(published)))
            return super().fetch(request)

    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=(),
        context_sink=published.append,
        gamma_source=DeribitOptionChainSource(_OrderingTransport()),
        gamma_store=SqliteGexObservationStore(tmp_path / "gex.sqlite3"),
        gamma_currencies=("BTC",),
    )
    ctx = collector.collect_and_record()
    # Every options GET happened AFTER the first publish had already landed.
    assert order and all(count >= 1 for _label, count in order)
    # First publish carries the macro readings with no gamma; the enrichment follows.
    assert dict(published[0].option_gamma) == {}
    assert published[0].us_market.field("SPY").freshness is MacroFreshness.FRESH
    assert published[-1].gamma_profile("BTC") is not None
    assert published[-1].resolved_at == published[0].resolved_at
    assert ctx.gamma_profile("BTC") is not None


def test_a_dead_options_feed_does_not_trigger_a_redundant_second_publish(tmp_path) -> None:
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource

    published = []
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=(),
        context_sink=published.append,
        gamma_source=DeribitOptionChainSource(_FakeDeribitTransport(fail=True)),
        gamma_store=SqliteGexObservationStore(tmp_path / "gex.sqlite3"),
        gamma_currencies=("BTC",),
    )
    collector.collect_and_record()
    assert len(published) == 1  # nothing changed, so nothing is re-published


def test_an_options_outage_does_not_seal_the_currency_for_a_whole_refresh_window(tmp_path) -> None:
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource
    from auto_trade.market_data.sources.macro_sources import MacroFetchError

    class _FailsOnce:
        def __init__(self) -> None:
            self.calls = 0
            self._inner = DeribitOptionChainSource(_FakeDeribitTransport())

        def fetch_chain(self, currency: str):
            self.calls += 1
            if self.calls == 1:
                raise MacroFetchError("injected first-cycle outage")
            return self._inner.fetch_chain(currency)

    source = _FailsOnce()
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: NOW,
        etf_symbols=("SPY",),
        fred_series=(),
        gamma_source=source,
        gamma_store=SqliteGexObservationStore(tmp_path / "gex.sqlite3"),
        gamma_currencies=("BTC",),
        gamma_refresh_seconds=300.0,
    )
    assert collector.collect_and_record(NOW).gamma_profile("BTC") is None
    # 60s later — well inside the 300s window. A failure must NOT have been stamped as a refresh.
    ctx = collector.collect_and_record(NOW + timedelta(seconds=60))
    assert source.calls == 2
    assert ctx.gamma_profile("BTC") is not None


def test_observed_at_is_stamped_after_the_fetch_not_at_the_cycle_start(tmp_path) -> None:
    """Back-dating to the cycle start would claim we knew the chain earlier than we did."""
    from auto_trade.storage.gex_observations import SqliteGexObservationStore
    from auto_trade.market_data.sources.deribit_options import DeribitOptionChainSource

    wall = [NOW]
    fetch_finished = NOW + timedelta(seconds=7)

    class _AdvancingTransport(_FakeDeribitTransport):
        def fetch(self, request):
            wall[0] = fetch_finished  # the fetch took real time
            return super().fetch(request)

    gex_store = SqliteGexObservationStore(tmp_path / "gex.sqlite3")
    collector = MacroContextCollector(
        quote_source=_StubQuoteSource(),
        fred_source=_StubFredSource(),
        store=SqliteMacroObservationStore(tmp_path / "macro.sqlite3"),
        clock=lambda: wall[0],
        etf_symbols=("SPY",),
        fred_series=(),
        gamma_source=DeribitOptionChainSource(_AdvancingTransport()),
        gamma_store=gex_store,
        gamma_currencies=("BTC",),
    )
    collector.collect_and_record(NOW)
    row = gex_store.latest_as_of(fetch_finished)[0]
    assert row.observed_at == fetch_finished.timestamp()
    assert row.observed_at > NOW.timestamp()


def test_a_repeatedly_reused_profile_ages_out_instead_of_being_republished_forever(
    tmp_path,
) -> None:
    """Reuse is re-graded every cycle, so a stuck lane degrades to no reading, not a stale one."""
    collector, _gex_store, transport = _gamma_collector(tmp_path, refresh=1e9)
    assert collector.collect_and_record(NOW).gamma_profile("BTC") is not None
    assert transport.calls == 3
    # An enormous refresh window means the profile is reused forever — until it ages past DEAD.
    assert collector.collect_and_record(NOW + timedelta(minutes=10)).gamma_profile("BTC") is not None
    aged = collector.collect_and_record(NOW + timedelta(hours=5))
    assert aged.gamma_profile("BTC") is None
    assert transport.calls == 3  # no re-fetch happened; the drop came from re-grading


def test_the_context_holder_refuses_to_move_backwards_in_time() -> None:
    """Two publishes per cycle + overlapping cycles make ordering real; older frames are refused."""
    from auto_trade.market_data.latest_context import LatestMarketContextHolder

    holder = LatestMarketContextHolder()

    def _ctx(at: datetime):
        from auto_trade.market_data.macro_calendar import resolve_event_context
        from auto_trade.market_data.market_context import MarketContext, UsMarketContext

        return MarketContext(
            resolved_at=at,
            us_market=UsMarketContext(
                resolved_at=at, session_state=UsSessionState.REGULAR, fields={}
            ),
            events=resolve_event_context(at),
        )

    newer = _ctx(NOW)
    holder.publish(newer)
    holder.publish(_ctx(NOW - timedelta(seconds=30)))  # a slow earlier cycle finishing late
    assert holder.latest_within(NOW, 600.0) is newer  # the older frame was refused
    # Same instant = the same cycle's gamma enrichment, which MUST be accepted.
    enriched = _ctx(NOW)
    holder.publish(enriched)
    assert holder.latest_within(NOW, 600.0) is enriched
