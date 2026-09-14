"""Source catalog runtime wiring with temporary stores and no collector loops."""

from __future__ import annotations

import hashlib
import logging
import socket
import threading
import urllib.request
from types import SimpleNamespace

import pytest

from auto_trade.app import bootstrap
from auto_trade.storage.config import APP_SCAN_INTERVAL_KEY
from auto_trade.storage.notify import TelegramNotifier
from auto_trade.market_data.source_fields import mark_max_age_for_scan_cadence
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource, OPEN_INTEREST_PATH
from auto_trade.market_data.sources.binance_streams import StreamBackedPublicSource
from auto_trade.research.replay.clock import VirtualClock
from tests.auto_trade.app.test_bootstrap_runtime import FakeRuntimeTransport, _config
from tests.auto_trade.scan_fixtures import BASE


@pytest.fixture(autouse=True)
def offline_runtime(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("source catalog bootstrap test attempted network or collector startup")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(threading.Thread, "start", forbidden)
    # Bypass credential lookup entirely; do not read or mutate real environment keys.
    monkeypatch.setattr(bootstrap, "build_telegram_notifier_from_env", lambda **kwargs:
                        TelegramNotifier(token=None, chat_id=None, background=False))
    monkeypatch.setattr(bootstrap, "build_telegram_desk_from_env", lambda **kwargs:
                        SimpleNamespace(configured=False))
    monkeypatch.setattr(bootstrap, "build_macro_collector", lambda *args, **kwargs:
                        SimpleNamespace(collect_and_record=forbidden))


@pytest.fixture
def catalog_spy(monkeypatch):
    catalogs = []
    real_catalog = bootstrap.BinanceSourceCatalog

    class RecordingCatalog(real_catalog):
        def __init__(self, store, **kwargs):
            self.bootstrap_store = store
            self.bootstrap_arguments = kwargs.copy()
            self.captured_responses = []
            super().__init__(store, **kwargs)
            catalogs.append(self)

        def capture_response(self, path, parameters, response):
            self.captured_responses.append((path, dict(parameters), response))
            return super().capture_response(path, parameters, response)

    monkeypatch.setattr(bootstrap, "BinanceSourceCatalog", RecordingCatalog)
    return catalogs


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("cadence", [15.0, 45.0])
def test_catalog_bound_before_first_request_and_captures_once(
    tmp_path, monkeypatch, catalog_spy, native, cadence,
):
    clock = VirtualClock(BASE)
    bindings = []
    returned_responses = []
    real_bind = BinancePublicRestSource.set_response_sink
    real_scan = bootstrap.ScanPipeline

    class RecordingScan(real_scan):
        def __init__(self, **kwargs):
            self.catalog_from_bootstrap = kwargs["source_catalog"]
            super().__init__(**kwargs)

    monkeypatch.setattr(bootstrap, "ScanPipeline", RecordingScan)

    def bind(source, callback):
        assert not bindings
        real_bind(source, callback)
        bindings.append((source, callback))

    class OrderedTransport(FakeRuntimeTransport):
        def fetch(self, request):
            assert len(bindings) == 1, "the sink must already exist at the first GET"
            assert bindings[0][1].__self__ is catalog_spy[0]
            response = super().fetch(request)
            returned_responses.append(response)
            return response

    monkeypatch.setattr(BinancePublicRestSource, "set_response_sink", bind)
    transport = OrderedTransport()
    if native:
        monkeypatch.setattr(bootstrap, "UrllibPublicRestTransport", lambda **kwargs: transport)
    config = _config(**{APP_SCAN_INTERVAL_KEY: cadence})
    assembled = bootstrap.build_runtime(
        config, base_path=tmp_path, transport=None if native else transport, clock=clock,
    )
    try:
        catalog = assembled.source_catalog
        store = assembled.source_availability_store
        assert len(catalog_spy) == len(bindings) == 1
        assert catalog is catalog_spy[0] and catalog.bootstrap_store is store
        assert assembled.ticks._scan_pipeline.catalog_from_bootstrap is catalog
        assert isinstance(assembled.source, StreamBackedPublicSource)
        assert bindings[0][0] is assembled.source
        assert store.path == tmp_path / "source_availability.sqlite3"
        assert store.path.is_file()
        assert catalog.bootstrap_arguments == {
            "symbols": config.symbols,
            "clock": clock.now,
            "snapshot_max_age_seconds": mark_max_age_for_scan_cadence(cadence),
            "provenance": "native_rest" if native else "injected_transport",
        }
        # The durable seal and catalog reads use the exact same advancing clock.
        assert store._clock == clock.now
        clock.advance(1)
        assert store._clock() == catalog.bootstrap_arguments["clock"]() == clock.now()
        before_requests = len(transport.requests)
        before_captures = len(catalog.captured_responses)
        fields = assembled.source.open_interest_field("BTCUSDT")
        assert fields["open_interest"].value is not None
        assert len(transport.requests) == before_requests + 1
        assert len(catalog.captured_responses) == before_captures + 1
        path, params, response = catalog.captured_responses[-1]
        assert path == OPEN_INTEREST_PATH and params == {"symbol": "BTCUSDT"}
        assert response is returned_responses[-1]
        # Receipt time precedes the real post-commit seal by the clock advance.
        # Catalog metadata must not become visible at the earlier receipt cutoff.
        assert catalog.availability_for("BTCUSDT", decision_at=BASE) == ()
        facts = catalog.availability_for("BTCUSDT", decision_at=clock.now())
        assert isinstance(facts, tuple) and len(facts) == 1
        fact = facts[0]
        assert fact.identity.metric == "open_interest_quantity"
        assert fact.received_at == BASE and fact.available_at == clock.now()
        assert fact.raw_digest == hashlib.sha256(response.body.encode("utf-8")).hexdigest()
        provenance = "native_rest" if native else "injected_transport"
        assert fact.identity.method_version == f"native_catalog_v1:{provenance}"
        assert fact.computation_admissibility == ("usable" if native else "unusable")
        reading = store.latest(fact.identity, decision_at=clock.now())
        assert reading.availability == fact
        assert reading.value == (12345.6 if native else None)
        diagnostics = catalog.diagnostics()
        assert diagnostics["store_available"] is True
        assert diagnostics["provenance"] == provenance
        assert diagnostics["last_sealed_at"] == clock.now()
        assert diagnostics["counts"]["raw_responses_sealed"] == 1
        assert diagnostics["counts"]["responses_seen"] == 1
        assert diagnostics["counts"].get("capture_failures", 0) == 0
        assert all(health.completed_ticks == 0 for health in assembled.workers.loop_health().values())
    finally:
        assembled.close()


def test_catalog_store_close_follows_tick_quiescence(tmp_path, monkeypatch):
    closed = []
    actual_store = bootstrap.SourceAvailabilityStore

    class RecordingStore(actual_store):
        def close(self):
            closed.append(self)
            return super().close()

    monkeypatch.setattr(bootstrap, "SourceAvailabilityStore", RecordingStore)
    assembled = bootstrap.build_runtime(
        _config(), base_path=tmp_path, transport=FakeRuntimeTransport(), clock=VirtualClock(BASE),
    )
    actual_tick_close = assembled.ticks.close

    def tick_close():
        closed.append("ticks")
        actual_tick_close()

    monkeypatch.setattr(assembled.ticks, "close", tick_close)
    assembled.close()
    assert closed == ["ticks", assembled.source_availability_store]
    assert (tmp_path / "source_availability.sqlite3").is_file()


def test_store_init_failure_preserves_runtime_and_catalog_without_raw_logs(
    tmp_path, monkeypatch, caplog, catalog_spy,
):
    private_error = "fixture-private-error-not-for-logs"

    def broken_store(*args, **kwargs):
        raise OSError(private_error)

    monkeypatch.setattr(bootstrap, "SourceAvailabilityStore", broken_store)
    with caplog.at_level(logging.WARNING, logger=bootstrap.__name__):
        assembled = bootstrap.build_runtime(
            _config(), base_path=tmp_path, transport=FakeRuntimeTransport(), clock=VirtualClock(BASE),
        )
    try:
        assert assembled.source_availability_store is None
        assert assembled.source_catalog is catalog_spy[0]
        assert catalog_spy[0].bootstrap_store is None
        assert not (tmp_path / "source_availability.sqlite3").exists()
        fields = assembled.source.open_interest_field("BTCUSDT")
        assert fields["open_interest"].value is not None
        assert len(catalog_spy[0].captured_responses) == 1
        diagnostics = assembled.source_catalog.diagnostics()
        assert diagnostics["store_available"] is False
        assert diagnostics["provenance"] == "injected_transport"
        assert diagnostics["last_reason"] == "store_unavailable"
        assert diagnostics["counts"]["store_unavailable"] == 1
        assert diagnostics["counts"].get("raw_responses_sealed", 0) == 0
        warning = [record for record in caplog.records if record.getMessage() ==
                   "source availability store unavailable; catalog persistence disabled"]
        assert len(warning) == 1 and warning[0].exc_info is None and not warning[0].args
        assert private_error not in caplog.text
    finally:
        assembled.close()


def test_store_close_failure_has_static_warning_and_does_not_raise(tmp_path, monkeypatch, caplog):
    assembled = bootstrap.build_runtime(
        _config(), base_path=tmp_path, transport=FakeRuntimeTransport(), clock=VirtualClock(BASE),
    )
    closed = []
    private_error = "fixture-private-close-error-not-for-logs"

    def broken_close():
        closed.append(True)
        raise RuntimeError(private_error)

    monkeypatch.setattr(assembled.source_availability_store, "close", broken_close)
    with caplog.at_level(logging.WARNING, logger=bootstrap.__name__):
        assembled.close()
    assert closed == [True]
    warning = [record for record in caplog.records if record.getMessage() ==
               "source availability store close failed during runtime teardown"]
    assert len(warning) == 1 and warning[0].exc_info is None and not warning[0].args
    assert private_error not in caplog.text
