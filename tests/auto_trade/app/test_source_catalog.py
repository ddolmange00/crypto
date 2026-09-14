"""Small offline response fixtures; only temporary source databases are opened."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import socket
from urllib.parse import parse_qs, urlsplit

import pytest

from auto_trade.app.source_catalog import BinanceSourceCatalog
from auto_trade.storage.source_availability import SourceAvailabilityStore
from auto_trade.market_data.capture import build_symbol_frame
from auto_trade.market_data.models import Timeframe, eligible_for_decision
from auto_trade.market_data.sources.base import CooldownRequired, TransportResponse
from auto_trade.market_data.sources.binance_rest import (
    BinancePublicRestSource, PREMIUM_INDEX_PATH, OPEN_INTEREST_PATH, GLOBAL_LSR_PATH,
    TOP_LSR_PATH, TOP_ACCOUNT_LSR_PATH, TAKER_RATIO_PATH, FUNDING_RATE_HISTORY_PATH,
    FUNDING_RATE_INFO_PATH, KLINES_PATH, DEPTH_PATH, AGG_TRADES_PATH, BOOK_TICKER_PATH,
)

NOW = datetime(2026, 9, 11, 12, tzinfo=timezone.utc)
MS = int(NOW.timestamp() * 1000)


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("source catalog fixture attempted network access")
    monkeypatch.setattr(socket, "create_connection", fail)
    monkeypatch.setattr(socket.socket, "connect", fail)


class Clock:
    def __init__(self, now=NOW):
        self.value = now

    def __call__(self):
        self.value += timedelta(milliseconds=1)
        return self.value


def wire(value=None, *, body=None, status=200, now=NOW, headers=()):
    return TransportResponse(status, json.dumps(value) if body is None else body, headers, now, 100.0)


def premium():
    return {"symbol": "BTCUSDT", "time": MS, "markPrice": "101", "indexPrice": "100",
            "lastFundingRate": "-0.001", "nextFundingTime": MS + 8 * 3600_000}


@pytest.fixture
def setup(tmp_path):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "source.sqlite3", clock=clock)
    catalog = BinanceSourceCatalog(store, symbols=("BTCUSDT", "ETHUSDT"), clock=clock)
    return clock, store, catalog


def readings(catalog, *, cutoff=None, symbol="BTCUSDT"):
    return {read.availability.identity.metric: read for read in catalog.readings_for(
        symbol, decision_at=cutoff or NOW + timedelta(seconds=1)) if read.availability is not None}


def test_response_sink_one_request_same_parse_immutable_params_and_cooldown(caplog):
    response = wire(premium())
    class Transport:
        calls = 0
        def fetch(self, request):
            self.calls += 1
            return response
    transport = Transport()
    seen = []
    def sink(path, params, actual):
        seen.append((path, params, actual))
        with pytest.raises(TypeError):
            params["symbol"] = "ETHUSDT"
    source = BinancePublicRestSource(transport, response_sink=sink)
    actual = source.premium_index_fields("BTCUSDT")
    reference = BinancePublicRestSource(Transport()).premium_index_fields("BTCUSDT")
    assert actual == reference and transport.calls == 1
    assert seen[0][2] is response
    with pytest.raises(ValueError, match="already bound"):
        source.set_response_sink(sink)
    response = wire(status=429, body="do-not-log-this-body", headers=(("Retry-After", "3"),))
    def broken(*args):
        raise RuntimeError("do-not-log-this-exception")
    source = BinancePublicRestSource(transport, response_sink=broken)
    with pytest.raises(CooldownRequired):
        source.premium_index_fields("BTCUSDT")
    assert transport.calls == 2
    assert "do-not-log" not in caplog.text


def test_raw_commits_before_parser_and_capture_cutoff_then_reopens(setup, monkeypatch):
    clock, store, catalog = setup
    from auto_trade.app import source_catalog as module
    decode = module._decode_payload
    def inspect_raw(raw):
        with store.read_only_connection() as con:
            assert con.execute("SELECT raw_payload FROM source_raw").fetchone()[0] == raw
            assert con.execute("SELECT COUNT(*) FROM source_visibility").fetchone()[0] == 1
        return decode(raw)
    monkeypatch.setattr(module, "_decode_payload", inspect_raw)
    response = wire(body=json.dumps(premium(), indent=2) + "\n")
    catalog.capture_response(PREMIUM_INDEX_PATH, {"symbol": "BTCUSDT"}, response)
    assert catalog.availability_for("BTCUSDT", decision_at=NOW) == ()
    captured = clock()
    facts = catalog.availability_for("BTCUSDT", decision_at=captured)
    assert len(facts) == 5 and all(NOW < fact.available_at <= captured for fact in facts)
    assert all(fact.raw_digest == hashlib.sha256(response.body.encode()).hexdigest() for fact in facts)
    store.close()
    reopened = BinanceSourceCatalog(SourceAvailabilityStore(store.path, clock=clock),
                                    symbols=("BTCUSDT",), clock=clock)
    values = readings(reopened, cutoff=captured)
    assert values["mark_price"].value == 101
    assert values["index_price"].value == 100
    assert values["basis_fraction"].value == pytest.approx(.01)
    assert values["funding_rate_snapshot"].value == -.001
    schedule = values["funding_schedule_snapshot"].availability
    assert schedule.measurement_end == NOW and schedule.forecast_target_end is None
    assert eligible_for_decision(schedule, captured)


def test_identical_response_preserves_revision_first_visibility_and_expiry_on_restart(setup):
    clock, store, catalog = setup
    response = wire({"symbol": "BTCUSDT", "time": MS, "openInterest": "0"})
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"}, response)
    first = readings(catalog)["open_interest_quantity"]
    clock.value = NOW + timedelta(seconds=30)
    store.close()
    catalog = BinanceSourceCatalog(SourceAvailabilityStore(store.path, clock=clock), symbols=("BTCUSDT",), clock=clock)
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"},
                             replace(response, received_time=clock.value, received_monotonic=130.0))
    repeated = readings(catalog, cutoff=clock())["open_interest_quantity"]
    assert repeated.value == 0 and repeated.availability.identity.unit == "BTC"
    assert repeated.availability.revision_id == first.availability.revision_id
    assert repeated.availability.available_at == first.availability.available_at
    assert repeated.availability.received_at == first.availability.received_at
    assert repeated.availability.expires_at == first.availability.expires_at
    with store.read_only_connection() as con:
        assert con.execute("SELECT COUNT(*) FROM source_raw").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM source_receipts").fetchone()[0] == 4


@pytest.mark.parametrize("code,status", [(401, "auth_required"), (403, "auth_required"),
    (418, "rate_limited"), (429, "rate_limited"), (500, "error")])
def test_http_failures_preserve_actual_body_and_explicit_metric_status(setup, code, status):
    _, store, catalog = setup
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"}, wire(body="HTTP failure", status=code))
    result = readings(catalog)["open_interest_quantity"]
    assert result.status == status and result.value is None
    with store.read_only_connection() as con:
        assert con.execute("SELECT raw_payload FROM source_raw").fetchone()[0] == b"HTTP failure"


@pytest.mark.parametrize("body", ["", "{", '{"openInterest":"NaN","time":1789128000000}',
                                    '{"openInterest":-1,"time":1789128000000}',
                                    '{"time":1789128000000,"time":1789128000001}'])
def test_bad_or_empty_payload_is_raw_evidence_not_a_numeric_zero(setup, body):
    _, store, catalog = setup
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"}, wire(body=body))
    result = readings(catalog)["open_interest_quantity"]
    assert result.value is None and result.status in {"invalid", "missing"}
    with store.read_only_connection() as con:
        assert con.execute("SELECT raw_payload FROM source_raw").fetchone()[0] == body.encode()


def test_actual_future_source_does_not_become_a_forecast(setup):
    clock, _, catalog = setup
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"},
        wire({"symbol": "BTCUSDT", "time": MS + 60000, "openInterest": "12"}))
    result = readings(catalog)["open_interest_quantity"]
    assert result.value is None and result.status == "missing"
    assert result.availability.evidence_kind == "observation"
    assert result.availability.forecast_target_start is None
    assert not eligible_for_decision(result.availability, clock())


def test_funding_snapshot_actual_settlement_and_untimestamped_adjustment_are_distinct(setup):
    _, _, catalog = setup
    catalog.capture_response(PREMIUM_INDEX_PATH, {"symbol": "BTCUSDT"}, wire(premium()))
    catalog.capture_response(FUNDING_RATE_HISTORY_PATH, {"symbol": "BTCUSDT", "limit": 2},
        wire([{"symbol": "BTCUSDT", "fundingTime": MS - 8 * 3600_000, "fundingRate": ".002", "markPrice": "99"}]))
    catalog.capture_response(FUNDING_RATE_INFO_PATH, {}, wire([]))
    result = readings(catalog)
    snapshot = result["funding_rate_snapshot"]
    settled = result["funding_settlement_history"]
    assert snapshot.value == -.001 and settled.value[0]["fundingRate"] == .002
    assert snapshot.availability.identity.population != settled.availability.identity.population
    assert snapshot.availability.measurement_end == NOW
    assert settled.availability.measurement_end == NOW - timedelta(hours=8)
    assert result["funding_interval_adjustment_snapshot"].value is None
    assert result["funding_interval_adjustment_snapshot"].status == "missing"


@pytest.mark.parametrize("path,key,metric", [(GLOBAL_LSR_PATH, "longShortRatio", "global_account_long_short_ratio"),
    (TOP_LSR_PATH, "longShortRatio", "top_position_long_short_ratio"),
    (TOP_ACCOUNT_LSR_PATH, "longShortRatio", "top_account_long_short_ratio"),
    (TAKER_RATIO_PATH, "buySellRatio", "taker_buy_sell_volume_ratio")])
def test_ratio_definition_period_and_latest_point_are_preserved(setup, path, key, metric):
    _, _, catalog = setup
    for period in ("5m", "15m"):
        catalog.capture_response(path, {"symbol": "BTCUSDT", "period": period, "limit": 2},
            wire([{"timestamp": MS - 300000, key: "1"}, {"timestamp": MS, key: "2"}]))
    facts = catalog.readings_for("BTCUSDT", decision_at=NOW + timedelta(seconds=1))
    assert len(facts) == 2
    assert all(read.value == 2 and read.availability.identity.metric == metric for read in facts)
    assert {read.availability.identity.period for read in facts} == {"5m", "15m"}


def candle(start):
    return [start, "100", "102", "99", "101", "5", start + 59999, "500", 3, "2", "200", "0"]


def test_klines_keep_closed_base_quote_flow_and_gap_domain(setup):
    _, store, catalog = setup
    catalog.capture_response(KLINES_PATH, {"symbol": "BTCUSDT", "interval": "1m", "limit": 3},
        wire([candle(MS - 180000), candle(MS - 60000), candle(MS)]))
    result = readings(catalog)["ohlcv_window"]
    assert result.status == "unknown" and result.value is None
    with store.read_only_connection() as con:
        row = con.execute("SELECT value_json, coverage_domain_json FROM source_revisions WHERE series_digest=?",
                          (result.availability.identity.digest,)).fetchone()
    values, domain = json.loads(row[0]), json.loads(row[1])
    assert len(values) == 2 and values[0]["base_volume"] == 5
    assert values[0]["quote_volume"] == 500 and values[0]["taker_buy_quote_volume"] == 200
    assert len(domain["missing_intervals"]) == 1 and domain["forming_bars_excluded"] == 1
    assert result.availability.measurement_end <= NOW


@pytest.mark.parametrize("path,payload", [
    (DEPTH_PATH, {"lastUpdateId": 3, "T": MS, "bids": [["99", "3"]], "asks": [["101", "4"]]}),
    (BOOK_TICKER_PATH, {"time": MS, "bidPrice": "99", "askPrice": "101", "bidQty": "3", "askQty": "4"}),
    (AGG_TRADES_PATH, [{"a": 1, "T": MS, "p": "100", "q": "2", "m": False}]),
])
def test_other_existing_public_responses_have_distinct_domains(setup, path, payload):
    _, _, catalog = setup
    params = {"symbol": "BTCUSDT"}
    if path in {DEPTH_PATH, AGG_TRADES_PATH}:
        params["limit"] = 10
    catalog.capture_response(path, params, wire(payload))
    result, = catalog.readings_for("BTCUSDT", decision_at=NOW + timedelta(seconds=1))
    assert result.availability.measurement_end == NOW
    assert not result.availability.exhaustive


def test_injected_and_replay_provenance_cannot_claim_native_actual(setup):
    clock, store, catalog = setup
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"},
        wire({"time": MS, "openInterest": "1"}, headers=(("x-auto-trade-source", "replay"),)))
    assert readings(catalog)["open_interest_quantity"].value is None
    injected = BinanceSourceCatalog(store, symbols=("BTCUSDT",), clock=clock, provenance="injected_transport")
    injected.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"}, wire({"time": MS, "openInterest": "1"}))
    assert readings(injected)["open_interest_quantity"].value is None
    assert injected.diagnostics()["counts"]["non_native_responses"] == 1


def test_store_failure_diagnostics_do_not_change_returned_fields_or_leak_errors(tmp_path, caplog):
    clock = Clock()
    catalog = BinanceSourceCatalog(None, symbols=("BTCUSDT",), clock=clock)
    catalog.capture_response(PREMIUM_INDEX_PATH, {"symbol": "BTCUSDT"}, wire(premium()))
    assert catalog.diagnostics()["last_reason"] == "store_unavailable"
    assert catalog.availability_for("BTCUSDT", decision_at=clock()) == ()
    class BrokenStore(SourceAvailabilityStore):
        def append(self, *args, **kwargs):
            raise OSError("secret-looking-fixture-error")
    catalog = BinanceSourceCatalog(BrokenStore(tmp_path / "broken.db", clock=clock), symbols=("BTCUSDT",), clock=clock)
    catalog.capture_response(PREMIUM_INDEX_PATH, {"symbol": "BTCUSDT"}, wire(premium()))
    assert catalog.diagnostics()["counts"]["capture_failures"] == 1
    assert "secret-looking" not in caplog.text + str(catalog.diagnostics())


def test_reopen_same_base_different_quote_does_not_mix_series(tmp_path):
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "quotes.db", clock=clock)
    catalog = BinanceSourceCatalog(store, symbols=("BTCUSDT", "BTCUSDC"), clock=clock)
    for symbol in ("BTCUSDT", "BTCUSDC"):
        catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": symbol}, wire({"symbol": symbol, "time": MS, "openInterest": "2"}))
    catalog = BinanceSourceCatalog(store, symbols=("BTCUSDT", "BTCUSDC"), clock=clock)
    assert len(catalog.availability_for("BTCUSDT", decision_at=clock())) == 1
    assert len(catalog.availability_for("BTCUSDC", decision_at=clock())) == 1


def test_small_capture_then_lead_snapshot_projection_has_no_duplicate_requests(tmp_path):
    from tests.auto_trade.scan_fixtures import FakeScanTransport, BASE
    clock = Clock(BASE)
    store = SourceAvailabilityStore(tmp_path / "frame.db", clock=clock)
    catalog = BinanceSourceCatalog(store, symbols=("BTCUSDT",), clock=clock)
    transport = FakeScanTransport()
    source = BinancePublicRestSource(transport, response_sink=catalog.capture_response)
    snapshot = build_symbol_frame(source, "BTCUSDT", clock=lambda: (clock(), 100.0),
                                  fetch_limits={Timeframe.M3: 2})
    count = len(transport.requests)
    projected = replace(snapshot, source_availability=catalog.availability_for(
        "BTCUSDT", decision_at=snapshot.captured_at))
    assert projected.source_availability
    assert all(item.available_at <= snapshot.captured_at for item in projected.source_availability)
    assert len(transport.requests) == count == catalog.diagnostics()["counts"]["responses_seen"]
    assert projected.fields == snapshot.fields and projected.candles == snapshot.candles


def test_regressed_seal_clock_cannot_publish_later_revision_into_past_after_reopen(tmp_path):
    stamp = [NOW + timedelta(seconds=10)]
    store = SourceAvailabilityStore(tmp_path / "regression.db", clock=lambda: stamp[0])
    catalog = BinanceSourceCatalog(store, symbols=("BTCUSDT",), clock=lambda: stamp[0])
    params = {"symbol": "BTCUSDT"}
    catalog.capture_response(OPEN_INTEREST_PATH, params, wire({"time": MS, "openInterest": "1"}))
    cutoff = NOW + timedelta(seconds=6)
    assert catalog.availability_for("BTCUSDT", decision_at=cutoff) == ()
    stamp[0] = NOW + timedelta(seconds=5)
    catalog.capture_response(OPEN_INTEREST_PATH, params, wire({"time": MS, "openInterest": "2"}))
    assert catalog.diagnostics()["counts"]["capture_failures"] == 1
    assert catalog.availability_for("BTCUSDT", decision_at=cutoff) == ()
    store.close()
    reopened = BinanceSourceCatalog(SourceAvailabilityStore(store.path, clock=lambda: stamp[0]),
                                     symbols=("BTCUSDT",), clock=lambda: stamp[0])
    assert reopened.availability_for("BTCUSDT", decision_at=cutoff) == ()
    assert readings(reopened, cutoff=NOW + timedelta(seconds=10))["open_interest_quantity"].value == 1
    with store.read_only_connection() as con:
        # Later raw committed but could not seal; no later metric was published.
        assert con.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0] == 3
        assert con.execute("SELECT COUNT(*) FROM source_visibility").fetchone()[0] == 2


def test_clock_failure_between_raw_and_metric_seals_retains_raw_but_not_partial_metadata(tmp_path):
    calls = [0]
    def clock():
        calls[0] += 1
        if calls[0] == 1:
            return NOW + timedelta(seconds=10)
        return NOW + timedelta(seconds=5)
    store = SourceAvailabilityStore(tmp_path / "between.db", clock=clock)
    catalog = BinanceSourceCatalog(store, symbols=("BTCUSDT",), clock=clock)
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"}, wire({"time": MS, "openInterest": "1"}))
    assert catalog.availability_for("BTCUSDT", decision_at=NOW + timedelta(seconds=20)) == ()
    with store.read_only_connection() as con:
        assert con.execute("SELECT COUNT(*) FROM source_raw").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM source_visibility").fetchone()[0] == 1
    assert catalog.diagnostics()["counts"]["capture_failures"] == 1


def test_lead_read_only_store_and_recorded_value_keep_catalog_metadata_causal(setup):
    clock, store, catalog = setup
    catalog.capture_response(OPEN_INTEREST_PATH, {"symbol": "BTCUSDT"}, wire({"time": MS, "openInterest": "2"}))
    readonly = SourceAvailabilityStore(store.path, read_only=True)
    catalog = BinanceSourceCatalog(readonly, symbols=("BTCUSDT",), clock=clock)
    assert catalog.availability_for("BTCUSDT", decision_at=NOW) == ()
    result, = catalog.readings_for("BTCUSDT", decision_at=NOW + timedelta(hours=1))
    assert result.status == "stale" and result.value is None and result.recorded_value == 2
    assert not eligible_for_decision(result.availability, NOW + timedelta(hours=1))


def test_five_symbol_native_fixture_coverage_is_fifteen_original_gets(tmp_path):
    symbols = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")
    clock = Clock()
    store = SourceAvailabilityStore(tmp_path / "core5.db", clock=clock)
    catalog = BinanceSourceCatalog(store, symbols=symbols, clock=clock)
    class PublicFixture:
        def __init__(self):
            self.calls = []

        def fetch(self, request):
            self.calls.append(request)
            parts = urlsplit(request.url)
            symbol = parse_qs(parts.query)["symbol"][0]
            assert request.method == "GET" and not request.headers
            if parts.path == PREMIUM_INDEX_PATH:
                return wire({**premium(), "symbol": symbol})
            if parts.path == OPEN_INTEREST_PATH:
                return wire({"symbol": symbol, "time": MS, "openInterest": "2"})
            assert parts.path == GLOBAL_LSR_PATH
            return wire([{"symbol": symbol, "timestamp": MS, "longShortRatio": "1.5"}])

    transport = PublicFixture()
    source = BinancePublicRestSource(transport, response_sink=catalog.capture_response)
    for symbol in symbols:
        source.premium_index_fields(symbol)
        source.open_interest_field(symbol)
        source.long_short_ratio_field(symbol)
    cutoff = clock()
    for symbol in symbols:
        facts = catalog.availability_for(symbol, decision_at=cutoff)
        assert len(facts) == 7 and all(eligible_for_decision(fact, cutoff) for fact in facts)
        assert all(fact.identity.asset == symbol[:-4] for fact in facts)
        assert all(fact.received_at <= fact.available_at <= cutoff for fact in facts)
    diagnostics = catalog.diagnostics()
    assert len(transport.calls) == diagnostics["counts"]["responses_seen"] == 15
    assert diagnostics["responses_by_endpoint"] == {
        PREMIUM_INDEX_PATH: 5, OPEN_INTEREST_PATH: 5, GLOBAL_LSR_PATH: 5,
    }
    assert diagnostics["series_by_symbol"] == {symbol: 7 for symbol in symbols}
    assert diagnostics["counts"].get("capture_failures", 0) == 0
    assert diagnostics["counts"].get("parse_failures", 0) == 0


def test_real_scan_publishes_catalog_metadata_at_capture_cutoff_with_two_bar_fixture(tmp_path):
    from auto_trade.app.loops.scan_loop import ScanPipeline
    from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
    from auto_trade.storage.config import RuntimeConfig, RuntimeMode
    from auto_trade.market_data.quality import FreshnessPolicy
    from tests.auto_trade.scan_fixtures import BASE, FakeScanTransport, fake_materializing_assembly
    clock = Clock(BASE)
    store = SourceAvailabilityStore(tmp_path / "scan-catalog.db", clock=clock)
    catalog = BinanceSourceCatalog(store, symbols=("BTCUSDT",), clock=clock)
    transport = FakeScanTransport()
    source = BinancePublicRestSource(transport, response_sink=catalog.capture_response)
    registry = CoherentSnapshotRegistry(FreshnessPolicy(90.0, 90.0))
    pipeline = ScanPipeline(
        source=source, source_catalog=catalog, assembly=fake_materializing_assembly(),
        config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",)),
        clock=lambda: (clock(), 100.0), snapshot_registry=registry,
    )
    # Bound this plumbing fixture to two bars and one synchronous symbol; no loop/thread.
    pipeline._fetch_limits = {Timeframe.M3: 2}
    pipeline._scan_symbol_sync("BTCUSDT")
    snapshot = registry.latest()["BTCUSDT"]
    assert snapshot.source_availability
    assert snapshot.source_availability == catalog.availability_for("BTCUSDT", decision_at=snapshot.captured_at)
    assert snapshot.market_evidence is not None
    assert all(item.available_at <= snapshot.captured_at for item in snapshot.source_availability)
    assert catalog.availability_for("BTCUSDT", decision_at=BASE) == ()
    assert len(transport.requests) == catalog.diagnostics()["counts"]["responses_seen"]


@pytest.mark.parametrize("partial", [False, True])
def test_native_unchanged_point_survives_other_field_change_or_partial_response_after_reopen(setup, partial):
    clock, store, catalog = setup
    first_body = json.dumps(premium())
    catalog.capture_response(PREMIUM_INDEX_PATH, {"symbol": "BTCUSDT"}, wire(body=first_body))
    original = readings(catalog)["mark_price"].availability
    funding_identity = readings(catalog)["funding_rate_snapshot"].availability.identity
    clock.value = NOW + timedelta(seconds=2)
    payload = ({"symbol": "BTCUSDT", "time": MS, "markPrice": "101"} if partial else
               {**premium(), "lastFundingRate": ".002"})
    later_body = json.dumps(payload, indent=2)
    catalog.capture_response(PREMIUM_INDEX_PATH, {"symbol": "BTCUSDT"},
                             wire(body=later_body, now=clock.value))
    store.close()
    readonly = SourceAvailabilityStore(store.path, read_only=True)
    reopened = BinanceSourceCatalog(readonly, symbols=("BTCUSDT",), clock=clock)
    current = readings(reopened, cutoff=clock())
    assert current["mark_price"].status == "current" and current["mark_price"].value == 101
    assert current["mark_price"].availability == original
    funding = readonly.latest(funding_identity, decision_at=clock())
    assert funding.value is None
    assert funding.status == ("invalid" if partial else "unknown")
    with readonly.read_only_connection() as con:
        assert {bytes(row[0]) for row in con.execute("SELECT raw_payload FROM source_raw")} == {
            first_body.encode(), later_body.encode(),
        }
        assert con.execute("SELECT COUNT(*) FROM source_revisions WHERE series_digest=?",
                           (original.identity.digest,)).fetchone()[0] == 1


def test_native_latest_ratio_point_does_not_inherit_other_row_revision(setup):
    clock, store, catalog = setup
    params = {"symbol": "BTCUSDT", "period": "5m", "limit": 2}
    for earlier_value in ("1", "9"):
        clock.value += timedelta(seconds=1)
        catalog.capture_response(GLOBAL_LSR_PATH, params, wire([
            {"timestamp": MS - 300000, "longShortRatio": earlier_value},
            {"timestamp": MS, "longShortRatio": "2"},
        ], now=clock.value))
    actual = readings(catalog, cutoff=clock())["global_account_long_short_ratio"]
    assert actual.status == "current" and actual.value == 2
    assert actual.availability.received_at == NOW + timedelta(seconds=1)
    with store.read_only_connection() as con:
        assert con.execute("SELECT COUNT(*) FROM source_revisions WHERE series_digest=?",
                           (actual.availability.identity.digest,)).fetchone()[0] == 1
