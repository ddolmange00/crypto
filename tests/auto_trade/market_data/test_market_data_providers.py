"""Provider shape, causality, evidence identity and actual durable-store round trips."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json

import pytest

from auto_trade.storage.source_availability import SourceAvailabilityStore
from auto_trade.storage.analytics_transport import AnalyticsRequest, AnalyticsTransport
from auto_trade.market_data.models import eligible_for_decision
from auto_trade.market_data.sources.coinglass_source import (
    coinglass_identity, normalize_coinglass_heatmap,
)
from auto_trade.market_data.sources.onchain_source import (
    UnsupportedSourceMetric, normalize_onchain_metric, onchain_identity,
)
from auto_trade.market_data.sources.provider_models import (
    ParsedSourceMetric, ProviderPayloadError, unavailable_source_metric,
)

UTC = timezone.utc
START = datetime(2026, 9, 10, tzinfo=UTC)
NOW = START + timedelta(days=1, hours=2)
SEAL = NOW + timedelta(seconds=1)
KST = timezone(timedelta(hours=9))


def raw(value):
    return json.dumps(value, separators=(",", ":")).encode()


def heatmap():
    # Shape comes from the official model1 reference. The reference shows truncated
    # axes with illustrative out-of-range indices; this fixture supplies a valid grid.
    return {"code": "0", "msg": "success", "data": {
        "y_axis": [90, 100, 110],
        "liquidation_leverage_data": [[0, 1, 0], [1, 2, 12.5]],
        "price_candlesticks": [[int(START.timestamp()), "100", "110", "90", "105", "20"],
                               [int(START.timestamp()) + 300, "105", "110", "90", "100", "30"]],
    }}


def cg_id(**updates):
    kwargs = dict(asset="BTC", symbol="BTCUSDT", exchange="Binance", range="24h", period="5m")
    kwargs.update(updates)
    return coinglass_identity(**kwargs)


def cg(document=None, **updates):
    kwargs = dict(identity=cg_id(), received_at=NOW, available_at=SEAL, receipt_id="cg-receipt",
                  request_parameters={"symbol": "BTCUSDT", "exchange": "Binance", "range": "24h"})
    kwargs.update(updates)
    return normalize_coinglass_heatmap(raw(heatmap() if document is None else document), **kwargs)


def oc_id(provider="glassnode", metric="exchange_netflow", **updates):
    kwargs = dict(provider=provider, metric=metric, asset="BTC", chain="bitcoin",
                  population_version="documented-label-set-1", period="24h" if provider == "glassnode" else "day",
                  venue="aggregated" if "exchange" in metric else None)
    kwargs.update(updates)
    return onchain_identity(**kwargs)


def oc(document=None, *, identity=None, **updates):
    kwargs = dict(identity=identity or oc_id(), received_at=NOW, available_at=SEAL,
                  receipt_id="oc-receipt", expected_timestamps=(START,))
    kwargs.update(updates)
    return normalize_onchain_metric(raw([{"t": int(START.timestamp()), "v": -5}] if document is None else document), **kwargs)


def cq(value, *, key="netflow_total", date="2026-09-10", window="day"):
    return {"status": {"code": 200, "message": "success"},
            "result": {"window": window, "data": [{"date": date, key: value}]}}


def test_exact_heatmap_sparse_cells_are_null_and_explicit_zero_survives():
    result = cg()
    assert result.value["amounts"] == ((None, 0.0, None), (None, None, 12.5))
    assert result.coverage_domain["missing_cells"] == ((0, 0), (0, 2), (1, 0), (1, 1))
    a = result.availability
    assert (a.coverage_numerator, a.coverage_denominator, a.exhaustive) == (2, 6, False)
    assert a.evidence_kind == "model" and a.identity.unit == "vendor_liquidation_leverage"
    assert a.model_issued_at is a.published_at is a.measurement_end is None
    assert a.computation_admissibility == "unusable" and a.historical_visibility == "received_only"
    assert not eligible_for_decision(a, SEAL + timedelta(days=1))


def test_heatmap_candle_clock_cannot_invent_vendor_model_clock():
    document = heatmap()
    document["data"]["model_issued_at"] = int(START.timestamp())
    document["data"]["published_at"] = int(START.timestamp())
    result = cg(document)
    assert result.availability.model_issued_at is None
    assert result.availability.published_at is None
    assert not eligible_for_decision(result.availability, SEAL)


@pytest.mark.parametrize("cell", [[-1, 0, 1], [2, 0, 1], [0, 3, 1], [True, 0, 1],
                                  [0, 1.0, 1], ["0", 0, 1], [0, 0], [0, 0, -1],
                                  [0, 0, float("nan")], [0, 0, float("inf")], [0, 0, True]])
def test_heatmap_rejects_malformed_indices_and_amounts(cell):
    document = heatmap()
    document["data"]["liquidation_leverage_data"] = [cell]
    with pytest.raises(ProviderPayloadError):
        cg(document)


@pytest.mark.parametrize("mutation", ["duplicate_cell", "duplicate_time", "unsorted_time", "bool_time",
                                      "duplicate_price", "unsorted_price", "bad_ohlc", "negative_volume",
                                      "missing_array", "actual_liquidations", "numeric_code"])
def test_heatmap_rejects_wrong_shapes_and_never_accepts_liquidation_prints(mutation):
    document = heatmap()
    d = document["data"]
    if mutation == "duplicate_cell":
        d["liquidation_leverage_data"].append(d["liquidation_leverage_data"][0])
    elif mutation == "duplicate_time":
        d["price_candlesticks"][1][0] = d["price_candlesticks"][0][0]
    elif mutation == "unsorted_time":
        d["price_candlesticks"].reverse()
    elif mutation == "bool_time":
        d["price_candlesticks"][0][0] = True
    elif mutation == "duplicate_price":
        d["y_axis"][1] = d["y_axis"][0]
    elif mutation == "unsorted_price":
        d["y_axis"].reverse()
    elif mutation == "bad_ohlc":
        d["price_candlesticks"][0][1] = "1000"
    elif mutation == "negative_volume":
        d["price_candlesticks"][0][5] = "-1"
    elif mutation == "missing_array":
        del d["y_axis"]
    elif mutation == "actual_liquidations":
        document["data"] = [{"symbol": "BTCUSDT", "price": 100, "quantity": 1}]
    else:
        document["code"] = 0
    with pytest.raises(ProviderPayloadError):
        cg(document)


@pytest.mark.parametrize("payload", [b'{"code":"0","code":"0"}', b'{"x":1e999}',
                                    b'{"api_key":"fixture-sensitive"}', b'\xff', b'{}' * 1_048_577],
                         ids=["duplicate-key", "overflow", "credential-field", "invalid-utf8", "oversized"])
def test_shared_decoder_rejects_ambiguous_secret_nonfinite_or_oversized_json(payload):
    with pytest.raises(ProviderPayloadError) as exc:
        normalize_coinglass_heatmap(payload, identity=cg_id(), received_at=NOW,
                                   available_at=SEAL, receipt_id="bad",
                                   request_parameters={"symbol": "BTCUSDT", "exchange": "Binance", "range": "24h"})
    assert "fixture-sensitive" not in str(exc.value)


def test_heatmap_grid_allocation_is_bounded(monkeypatch):
    monkeypatch.setattr("auto_trade.market_data.sources.coinglass_source.MAX_MODEL_CELLS", 5)
    with pytest.raises(ProviderPayloadError, match="grid_size"):
        cg()


def test_common_payload_thaws_without_mutating_frozen_result_or_digests():
    result = cg()
    assert type(result) is ParsedSourceMetric
    args = result.append_arguments()
    assert type(args["value"]) is dict and type(args["value"]["amounts"]) is list
    assert type(args["coverage_domain"]["missing_cells"]) is list
    assert args["availability"] is result.availability and args["raw_payload"] is result.raw_payload
    canonical = json.dumps(args["coverage_domain"], sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(canonical).hexdigest() == result.availability.coverage_domain_digest
    args["value"]["amounts"][0][1] = 999
    args["coverage_domain"]["missing_cells"].clear()
    assert result.append_arguments()["value"]["amounts"][0][1] == 0
    assert len(result.coverage_domain["missing_cells"]) == 4
    with pytest.raises(TypeError):
        result.value["new"] = 1
    with pytest.raises(ValueError, match="digest"):
        replace(result, raw_payload=b"changed")
    with pytest.raises(ValueError, match="domain"):
        replace(result, coverage_domain={"basis": "changed"})


def test_heatmap_real_store_round_trip_retains_raw_and_null_grid_but_denies_model(tmp_path):
    result = cg()
    path = tmp_path / "providers.db"
    store = SourceAvailabilityStore(path, clock=lambda: SEAL)
    saved = store.append(**result.append_arguments())
    assert saved.raw_digest == result.availability.raw_digest
    assert saved.coverage_domain_digest == result.availability.coverage_domain_digest
    store.close()
    reopened = SourceAvailabilityStore(path, clock=lambda: SEAL)
    assert reopened.latest(result.availability.identity, decision_at=NOW).status == "missing"
    read = reopened.latest(result.availability.identity, decision_at=SEAL)
    assert read.status == "unknown" and read.value is None
    with reopened.read_only_connection() as con:
        assert bytes(con.execute("SELECT raw_payload FROM source_raw").fetchone()[0]) == result.raw_payload
        row = con.execute("SELECT value_json,coverage_domain_json FROM source_revisions").fetchone()
        assert json.loads(row[0]) == result.append_arguments()["value"]
        assert json.loads(row[1]) == result.append_arguments()["coverage_domain"]


def test_glassnode_received_only_history_does_not_gain_past_visibility():
    result, = oc()
    assert result.value == -5 and result.availability.historical_visibility == "received_only"
    assert result.availability.measurement_end == START + timedelta(days=1)
    assert result.availability.published_at is None
    assert not eligible_for_decision(result.availability, NOW)
    assert eligible_for_decision(result.availability, SEAL)
    assert not eligible_for_decision(result.availability, START + timedelta(days=2))


def test_glassnode_pit_computed_at_is_not_publication_or_local_availability():
    computation = START + timedelta(days=1, minutes=1)
    result, = oc([{"t": int(START.timestamp()), "v": 7, "computed_at": int(computation.timestamp())}],
                 identity=oc_id(pit=True))
    a = result.availability
    assert a.historical_visibility == "pit_archive" and a.computed_at == computation
    assert a.published_at is None and a.available_at == SEAL and a.received_at == NOW
    assert not eligible_for_decision(a, computation + timedelta(seconds=1))
    assert eligible_for_decision(a, SEAL)
    no_clock, = oc(identity=oc_id(pit=True))
    assert no_clock.availability.historical_visibility == "received_only"


def test_model_and_onchain_future_clocks_cannot_enter_current_decision():
    future = NOW + timedelta(days=1)
    result, = oc([{"t": int(START.timestamp()), "v": 7, "computed_at": int(future.timestamp())}],
                 identity=oc_id(pit=True))
    assert not eligible_for_decision(result.availability, SEAL)
    future_start = START + timedelta(days=1)
    result, = oc([{"t": int(future_start.timestamp()), "v": 7}], expected_timestamps=(future_start,))
    assert not eligible_for_decision(result.availability, SEAL)


@pytest.mark.parametrize("metric,key,value,unit", [
    ("exchange_netflow", "netflow_total", "-2.5", "BTC"),
    ("exchange_reserve", "reserve", "1000", "BTC"),
    ("exchange_whale_ratio", "exchange_whale_ratio", "0.8", "ratio"),
    ("total_supply", "supply_total", "19000000", "BTC"),
    ("new_supply", "supply_new", "450", "BTC"),
])
def test_cryptoquant_definition_and_unit_are_bound_to_exact_field(metric, key, value, unit):
    result, = oc(cq(value, key=key), identity=oc_id("cryptoquant", metric))
    assert result.value == float(value) and result.availability.identity.unit == unit
    assert result.availability.historical_visibility == "received_only"
    assert eligible_for_decision(result.availability, SEAL)
    if metric == "exchange_whale_ratio":
        assert result.availability.evidence_kind == "proxy"
        assert result.availability.proxy_definition_digest


def test_reserve_usd_is_native_vendor_field_not_synthetic_price_conversion():
    document = cq(20, key="reserve")
    document["result"]["data"][0]["reserve_usd"] = 1234
    result, = oc(document, identity=oc_id("cryptoquant", "exchange_reserve", currency="usd"))
    assert result.value == 1234 and result.availability.identity.unit == "USD"


def test_glassnode_whale_count_and_cryptoquant_whale_ratio_never_share_identity():
    gn, = oc([{"t": int(START.timestamp()), "v": 123}], identity=oc_id(metric="whale_entity_count"))
    cq_result, = oc(cq(0.2, key="exchange_whale_ratio"), identity=oc_id("cryptoquant", "exchange_whale_ratio"))
    assert gn.availability.identity.unit == "entities"
    assert cq_result.availability.identity.unit == "ratio"
    assert gn.availability.identity.population != cq_result.availability.identity.population


@pytest.mark.parametrize("provider,metric,value", [
    ("glassnode", "exchange_reserve", -1), ("glassnode", "circulating_supply", -1),
    ("glassnode", "whale_entity_count", 1.5), ("glassnode", "exchange_netflow", True),
    ("glassnode", "exchange_netflow", "2"), ("glassnode", "exchange_netflow", float("nan")),
    ("cryptoquant", "exchange_whale_ratio", 1.1), ("cryptoquant", "exchange_reserve", "-1"),
    ("cryptoquant", "exchange_netflow", "NaN"), ("cryptoquant", "exchange_netflow", "Infinity"),
])
def test_invalid_onchain_numbers_are_rejected(provider, metric, value):
    key = {"exchange_reserve": "reserve", "exchange_whale_ratio": "exchange_whale_ratio"}.get(metric, "netflow_total")
    document = [{"t": int(START.timestamp()), "v": value}] if provider == "glassnode" else cq(value, key=key)
    with pytest.raises(ProviderPayloadError):
        oc(document, identity=oc_id(provider, metric))


@pytest.mark.parametrize("changes", [{"unit": "USDT"}, {"method_version": "another"},
                                     {"query_definition_digest": "forged"}, {"population": "all_trades"}])
def test_caller_cannot_relabel_provider_metric(changes):
    with pytest.raises(ProviderPayloadError):
        oc(identity=replace(oc_id(), **changes))


@pytest.mark.parametrize("changes", [{"asset": "ETH", "chain": "ethereum"}, {"pit": True},
                                     {"period": "block"}, {"currency": "usd"}])
def test_unsupported_cryptoquant_contract_is_explicit(changes):
    with pytest.raises(UnsupportedSourceMetric):
        oc_id("cryptoquant", **changes)


def test_stablecoin_chain_and_label_version_change_series_without_cross_chain_sum():
    eth = oc_id(metric="circulating_supply", asset="USDT", chain="ethereum")
    tron = oc_id(metric="circulating_supply", asset="USDT", chain="tron")
    assert eth.digest != tron.digest
    assert replace(eth, population_version="labels-2").digest != eth.digest
    with pytest.raises(UnsupportedSourceMetric, match="single_chain"):
        oc_id(asset="USDT", chain="aggregated")


def test_gaps_are_null_and_inhibit_continuous_metrics_even_with_fresh_receipt():
    earlier = START - timedelta(days=1)
    a, b = oc(expected_timestamps=(earlier, START))
    assert a.value is None and a.availability.status == "missing"
    assert b.value == -5 and b.availability.computation_admissibility == "partial"
    assert b.availability.coverage_numerator == 1 and b.availability.coverage_denominator == 2
    assert not eligible_for_decision(b.availability, SEAL)
    assert a.availability.receipt_id != b.availability.receipt_id
    no_domain, = oc(expected_timestamps=None)
    assert no_domain.availability.coverage_denominator is None
    assert no_domain.availability.computation_admissibility == "unknown"


def test_same_coverage_ratio_different_gap_locations_have_different_domain_digest():
    earlier = START - timedelta(days=1)
    _, left = oc(expected_timestamps=(earlier, START))
    right, _ = oc([{"t": int(earlier.timestamp()), "v": 1}], expected_timestamps=(earlier, START))
    assert left.availability.coverage_numerator == right.availability.coverage_numerator == 1
    assert left.availability.coverage_domain_digest != right.availability.coverage_domain_digest


@pytest.mark.parametrize("rows", [
    [{"t": int(START.timestamp()), "v": 1}] * 2,
    [{"t": int(START.timestamp()), "v": 1}, {"t": int(START.timestamp()) - 86400, "v": 2}],
    [{"t": True, "v": 1}], [{"t": int(START.timestamp()) + 1, "v": 1}],
    [{"t": int(START.timestamp()), "o": {"v": 1}}],
])
def test_onchain_malformed_time_or_scalar_contract_rejected(rows):
    with pytest.raises(ProviderPayloadError):
        oc(rows)


def test_all_onchain_points_append_and_reopen_without_receipt_collision(tmp_path):
    earlier = START - timedelta(days=1)
    rows = [{"t": int(earlier.timestamp()), "v": 0}, {"t": int(START.timestamp()), "v": -5}]
    metrics = oc(rows, expected_timestamps=(earlier, START))
    path = tmp_path / "providers.db"
    store = SourceAvailabilityStore(path, clock=lambda: SEAL)
    for metric in metrics:
        store.append(**metric.append_arguments())
    store.close()
    reopened = SourceAvailabilityStore(path, clock=lambda: SEAL)
    result = reopened.latest(oc_id(), decision_at=SEAL)
    assert result.value == -5 and result.status == "current"
    assert reopened.latest(oc_id(), decision_at=NOW).status == "missing"
    with reopened.read_only_connection() as con:
        assert con.execute("SELECT COUNT(*) FROM source_raw").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM source_receipts").fetchone()[0] == 2


def test_repeated_receipt_and_unordered_revision_remain_honest_after_reopen(tmp_path):
    path = tmp_path / "providers.db"
    clock = [SEAL]
    store = SourceAvailabilityStore(path, clock=lambda: clock[0])
    first, = oc()
    store.append(**first.append_arguments())
    store.append(**first.append_arguments())
    repeated, = oc(received_at=NOW + timedelta(seconds=2), available_at=SEAL + timedelta(seconds=2), receipt_id="refetch")
    assert repeated.availability.revision_id == first.availability.revision_id
    clock[0] += timedelta(seconds=2)
    store.append(**repeated.append_arguments())
    changed, = oc([{"t": int(START.timestamp()), "v": 100}], receipt_id="revision")
    assert changed.availability.revision_order is None
    store.append(**changed.append_arguments())
    store.close()
    reopened = SourceAvailabilityStore(path, clock=lambda: clock[0])
    assert reopened.latest(oc_id(), decision_at=SEAL).value == -5
    result = reopened.latest(oc_id(), decision_at=clock[0])
    assert result.status == "unknown" and result.reason == "incomparable_maximal_revisions"


def test_same_expected_instant_utc_and_kst_keeps_observation_and_domain_identity():
    a, = oc()
    b, = oc(expected_timestamps=(START.astimezone(KST),))
    assert a.availability.observation_key == b.availability.observation_key
    assert a.availability.coverage_domain_digest == b.availability.coverage_domain_digest


@pytest.mark.parametrize("status", ["auth_required", "unsupported", "rate_limited", "invalid", "error"])
def test_unavailable_is_explicit_null_never_a_zero_metric(status):
    result = unavailable_source_metric(oc_id(), status=status, received_at=NOW,
                                       available_at=SEAL, receipt_id="no-access")
    assert result.value is None and result.availability.status == status
    assert result.availability.coverage_denominator is None
    assert not eligible_for_decision(result.availability, SEAL)


def test_transport_original_bytes_normalize_append_and_reopen(tmp_path):
    # Whitespace must survive HTTP decoding, normalization and durable capture.
    body = b' [ { "t": ' + str(int(START.timestamp())).encode() + b', "v": -5 } ]\n'
    class Response(io.BytesIO):
        status = 200
        headers = {"Content-Length": str(len(body))}

        def geturl(self):
            return self.url

    response = Response(body)
    calls = []

    def opener(request, timeout):
        calls.append(request.full_url)
        response.url = request.full_url
        return response

    request = AnalyticsRequest("glassnode", "/v1/metrics/transactions/transfers_volume_exchanges_net",
                               {"a": "BTC", "i": "24h", "c": "native", "e": "aggregated"},
                               api_key="fixture-only-provider-key")
    wire = AnalyticsTransport(opener=opener, clock=lambda: (NOW, 0.0)).get(request)
    assert wire.status == "ok" and wire.raw_payload == body and response.closed
    assert len(calls) == 1 and "fixture-only-provider-key" not in calls[0]
    metric, = normalize_onchain_metric(wire.raw_payload, identity=oc_id(),
        received_at=wire.received_at, available_at=SEAL, receipt_id="wire",
        expected_timestamps=(START,))
    path = tmp_path / "wire.db"
    store = SourceAvailabilityStore(path, clock=lambda: SEAL)
    store.append(**metric.append_arguments())
    store.close()
    reopened = SourceAvailabilityStore(path, clock=lambda: SEAL)
    actual = reopened.latest(oc_id(), decision_at=SEAL)
    assert actual.value == -5 and actual.status == "current"
    assert actual.availability.raw_digest == hashlib.sha256(body).hexdigest()
    assert actual.availability.coverage_domain_digest == metric.availability.coverage_domain_digest


def test_transport_missing_key_persists_auth_required_without_network(tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("missing-key request must not open a connection")

    request = AnalyticsRequest("coinglass", "/api/futures/liquidation/heatmap/model1", {})
    wire = AnalyticsTransport(opener=forbidden, clock=lambda: (NOW, 0.0)).get(request)
    assert wire.status == "auth_required" and wire.raw_payload == b""
    metric = unavailable_source_metric(cg_id(), status=wire.status, received_at=wire.received_at,
                                       available_at=SEAL, receipt_id="no-key-wire")
    store = SourceAvailabilityStore(tmp_path / "no-key.db", clock=lambda: SEAL)
    store.append(**metric.append_arguments())
    actual = store.latest(cg_id(), decision_at=SEAL)
    assert actual.status == "auth_required" and actual.value is None


@pytest.mark.parametrize("changes", [{"population": "actual_liquidations"},
                                     {"population_version": "invented"},
                                     {"query_definition_digest": "forged"}])
def test_heatmap_identity_must_match_actual_request_definition(changes):
    with pytest.raises(ProviderPayloadError, match="wrong_heatmap_metric_definition"):
        cg(identity=replace(cg_id(), **changes))


def test_empty_shared_supply_response_has_distinct_metric_receipts(tmp_path):
    document = {"status": {"code": 200}, "result": {"window": "day", "data": []}}
    store = SourceAvailabilityStore(tmp_path / "empty.db", clock=lambda: SEAL)
    for name in ("total_supply", "new_supply"):
        metric, = oc(document, identity=oc_id("cryptoquant", name),
                     expected_timestamps=None, receipt_id="same-http-delivery")
        store.append(**metric.append_arguments())
        assert store.latest(metric.availability.identity, decision_at=SEAL).status == "missing"
    with store.read_only_connection() as con:
        assert con.execute("SELECT COUNT(*) FROM source_receipts").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM source_raw").fetchone()[0] == 1


def test_reformatted_same_point_preserves_usable_revision_and_both_raw_receipts(tmp_path):
    first, = oc()
    body = json.dumps([{ "v": -5, "t": int(START.timestamp()) }], indent=2).encode()
    second, = normalize_onchain_metric(body, identity=oc_id(), received_at=NOW,
        available_at=SEAL, receipt_id="reformatted", expected_timestamps=(START,))
    assert first.value == second.value
    assert first.availability.coverage_domain_digest == second.availability.coverage_domain_digest
    assert first.availability.raw_digest != second.availability.raw_digest
    assert first.availability.revision_id == second.availability.revision_id
    store = SourceAvailabilityStore(tmp_path / "revision-limit.db", clock=lambda: SEAL)
    for metric in (first, second):
        store.append(**metric.append_arguments())
    store.close()
    reopened = SourceAvailabilityStore(store.path, clock=lambda: SEAL)
    actual = reopened.latest(oc_id(), decision_at=SEAL)
    assert actual.status == "current" and actual.value == -5
    assert actual.availability.raw_digest == first.availability.raw_digest
    assert actual.availability.expires_at == first.availability.expires_at
    with reopened.read_only_connection() as con:
        raws = {bytes(row[0]) for row in con.execute("SELECT raw_payload FROM source_raw")}
        assert raws == {first.raw_payload, second.raw_payload}
        assert con.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0] == 1


def test_changed_other_point_does_not_revise_unchanged_onchain_point_after_reopen(tmp_path):
    earlier = START - timedelta(days=1)
    axis = (earlier, START)
    first = oc([{"t": int(earlier.timestamp()), "v": 1}, {"t": int(START.timestamp()), "v": -5}],
               expected_timestamps=axis)
    later = oc([{"t": int(earlier.timestamp()), "v": 9}, {"t": int(START.timestamp()), "v": -5}],
               expected_timestamps=axis, receipt_id="other-point-revised", received_at=SEAL,
               available_at=SEAL + timedelta(seconds=1))
    assert first[1].availability.revision_id == later[1].availability.revision_id
    clock = [SEAL]
    store = SourceAvailabilityStore(tmp_path / "other-point.db", clock=lambda: clock[0])
    for metric in first:
        store.append(**metric.append_arguments())
    clock[0] += timedelta(seconds=1)
    for metric in later:
        store.append(**metric.append_arguments())
    store.close()
    reader = SourceAvailabilityStore(store.path, read_only=True)
    result = reader.latest(oc_id(), decision_at=clock[0])
    assert result.status == "current" and result.value == -5
    assert result.availability.available_at == SEAL
    assert result.availability.expires_at == first[1].availability.expires_at
    assert reader.history(oc_id(), decision_at=clock[0])[0].status == "unknown"


def test_partial_response_domain_cannot_alias_complete_point_and_hide_coverage_gap(tmp_path):
    earlier = START - timedelta(days=1)
    axis = (earlier, START)
    complete = oc([{"t": int(earlier.timestamp()), "v": 1}, {"t": int(START.timestamp()), "v": -5}],
                  expected_timestamps=axis)
    partial = oc([{"t": int(START.timestamp()), "v": -5}], expected_timestamps=axis,
                 receipt_id="partial-response")
    assert complete[1].value == partial[1].value
    assert complete[1].availability.coverage_domain_digest != partial[1].availability.coverage_domain_digest
    assert complete[1].availability.revision_id != partial[1].availability.revision_id
    store = SourceAvailabilityStore(tmp_path / "partial.db", clock=lambda: SEAL)
    for metric in (*complete, *partial):
        store.append(**metric.append_arguments())
    store.close()
    result = SourceAvailabilityStore(store.path, read_only=True).latest(oc_id(), decision_at=SEAL)
    assert result.status == "unknown" and result.value is None
