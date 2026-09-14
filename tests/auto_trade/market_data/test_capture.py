"""I-2 snapshot call-site (observe.capture) contract tests."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import parse_qsl, urlsplit

import pytest

from auto_trade.market_data.builder import coherent_watermark
from auto_trade.market_data.capture import (
    MARK_FIELD,
    assert_no_weapon_owned_freshness_requirements,
    build_symbol_frame,
    builder_requirements,
    dropped_field_reasons,
)
from auto_trade.market_data.health import DataHealthState, FieldRequirement
from auto_trade.market_data.models import BookLevel, MarketOverlay, OrderBookSnapshot, Timeframe
from auto_trade.market_data.orderbook_imbalance import OBI_DEPTH_LIMIT, REASON_DERIVATION_FAILED
from auto_trade.market_data.sources.binance_rest import (
    BinancePublicRestSource,
    WEAPON_OWNED_FRESHNESS_FIELDS,
)

from tests.auto_trade.scan_fixtures import (
    BASE,
    SCAN_FETCH_LIMITS,
    FakeScanTransport,
    GLOBAL_LSR_PATH,
    KLINES_PATH,
    TAKER_RATIO_PATH,
    TOP_LSR_PATH,
    clock,
    fake_source,
)


# ── weapon-owned freshness guard (binance_rest.py:65-93 obligation) ──


@pytest.mark.parametrize("field_name", WEAPON_OWNED_FRESHNESS_FIELDS)
def test_weapon_owned_field_rejected_as_builder_requirement(field_name) -> None:
    requirements = (
        FieldRequirement(MARK_FIELD, 90, 90),
        FieldRequirement(field_name, 900, 900),
    )
    with pytest.raises(ValueError, match="weapon-owned freshness fields"):
        assert_no_weapon_owned_freshness_requirements(requirements)


def test_builder_requirements_are_mark_only_and_pass_the_guard() -> None:
    requirements = builder_requirements()
    assert tuple(requirement.name for requirement in requirements) == (MARK_FIELD,)
    assert requirements[0].required is True
    # Does not raise — the produced requirement set is guard-clean.
    assert_no_weapon_owned_freshness_requirements(requirements)


def test_builder_mark_age_accepts_derived_value_but_rejects_above_policy_cap() -> None:
    requirement = builder_requirements(30.0)[0]
    assert requirement.max_transport_age_seconds == 30.0
    assert requirement.max_cache_age_seconds == 30.0
    with pytest.raises(ValueError, match="policy ceiling"):
        builder_requirements(91.0)


# ── field-name reconciliation (producer mark_price -> canonical mark) ──


def test_producer_mark_price_is_stored_under_canonical_mark_key() -> None:
    snapshot = build_symbol_frame(fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)
    assert MARK_FIELD in snapshot.fields
    assert "mark_price" not in snapshot.fields
    assert snapshot.fields[MARK_FIELD].value == pytest.approx(64000.0)


def test_cold_force_order_reader_reports_coverage_gap_without_capture_exception(caplog):
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))
    # BASE is a minute boundary: a connection born exactly now did not observe
    # the preceding closed minute. The real producer must not raise and become
    # indistinguishable from an unwired collector in capture's exception handler.
    collector._covered_since_wall = BASE.timestamp()
    snapshot = build_symbol_frame(
        fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS,
        force_order_reader=collector.read,
    )
    assert MarketOverlay.LIQUIDATION_CASCADE not in snapshot.market_conditions.overlays
    assert "liquidation_cascade coverage=feed_gap(minute_unobserved)" in snapshot.market_conditions.evidence
    assert "force-order read failed" not in caplog.text


def test_same_capture_preserves_typed_liquidation_revision_in_frame_identity(monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone
    from auto_trade.market_data.models import condition_witnesses_from_json
    from auto_trade.market_data.sources import binance_ws

    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return BASE.astimezone(tz or timezone.utc)

    monkeypatch.setattr(binance_ws, "datetime", ReceiptClock)
    collector = binance_ws.ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (BASE - timedelta(seconds=30)).timestamp()

    def capture():
        return build_symbol_frame(fake_source(), "BTCUSDT", clock=clock,
                                  fetch_limits=SCAN_FETCH_LIMITS, force_order_reader=collector.read)

    first = capture()
    collector._ingest(json.dumps({"e": "forceOrder", "E": int((BASE - timedelta(seconds=10)).timestamp() * 1000),
        "o": {"s": "BTCUSDT", "S": "SELL", "l": "3",
        "ap": "100", "T": int((BASE - timedelta(seconds=10)).timestamp() * 1000)}}))
    second = capture()
    assert first.coherent_watermark == second.coherent_watermark
    assert first.captured_at == second.captured_at
    assert first.frame_id != second.frame_id
    assert second.frame_id == capture().frame_id
    fact = second.market_conditions.liquidation_cascade
    assert not fact.usable and fact.reason == "feed_gap(minute_partially_observed)"
    raw = fact.observation
    assert raw.closed_long_liq_notional == 300 and raw.closed_short_liq_notional == 0
    assert raw.bucket_received_at == BASE
    assert raw.connection_started_at == BASE - timedelta(seconds=30)
    assert raw.exhaustive is False
    assert raw.calculation_version == "force_order_closed_minute_v4"
    assert raw.notional_semantics == "proportional_capped_l_times_ap_proxy"
    assert raw.uncapped_long_proxy_usdt == "300" and raw.uncapped_short_proxy_usdt == "0"
    assert len(raw.snapshots) == 1 and raw.snapshots[0].first_received_at == BASE
    restored = condition_witnesses_from_json(second.market_conditions.witnesses_json())
    assert restored["liquidation_cascade"] == fact
    assert restored["liquidation_cascade"].observation.evidence_id == raw.evidence_id
    assert first.market_conditions.revision == second.market_conditions.revision

    # The real capture witness crosses the strict parser with original raw evidence.
    # Mutations must fail there, before the existing store/replay consumers use it.
    from copy import deepcopy
    from dataclasses import FrozenInstanceError
    encoded = json.loads(second.market_conditions.witnesses_json())
    observation = encoded["liquidation_cascade"]["observation"]
    assert observation["snapshots"][0]["raw_json"] == raw.snapshots[0].raw_json
    assert observation["snapshots"][0]["first_received_at"] == BASE.isoformat()
    with pytest.raises(FrozenInstanceError):
        raw.snapshots[0].duplicate_count = 7
    mutations = [
        ("uncapped_long_proxy_usdt", "301"),
        ("closed_long_liq_notional", 301.0),
        ("bucket_received_at", (BASE - timedelta(microseconds=1)).isoformat()),
        ("snapshots", observation["snapshots"] * 2),
    ]
    for field, value in mutations:
        tampered = deepcopy(encoded)
        tampered["liquidation_cascade"]["observation"][field] = value
        with pytest.raises(ValueError):
            condition_witnesses_from_json(json.dumps(tampered))
    for field, value in [
        ("first_received_at", (BASE + timedelta(microseconds=1)).isoformat()),
        ("last_received_at", (BASE + timedelta(microseconds=1)).isoformat()),
        ("duplicate_count", True),
        ("duplicate_count", -1),
        ("raw_json", raw.snapshots[0].raw_json.replace('"BTCUSDT"', '"ETHUSDT"')),
        ("raw_json", raw.snapshots[0].raw_json.replace('"l": "3"', '"l": true')),
    ]:
        tampered = deepcopy(encoded)
        tampered["liquidation_cascade"]["observation"]["snapshots"][0][field] = value
        with pytest.raises(ValueError):
            condition_witnesses_from_json(json.dumps(tampered))


# ── O5 wiring contract: watermark-truncated closed H1, fixed window, fraction ──


def test_h1_handed_to_o5_is_watermark_truncated_and_matches_stored_h1() -> None:
    # The synthetic klines end in a still-forming bar (close_time > captured_at). If the
    # wiring passed it to classify_market_conditions the O5 lookahead guard would raise;
    # a successful HEALTHY snapshot whose stored H1 excludes the forming bar proves the
    # truncation happens before the classifier (and matches what the snapshot stores).
    snapshot = build_symbol_frame(fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)
    stored_h1 = snapshot.candles[Timeframe.H1]
    assert stored_h1  # non-empty
    assert all(candle.close_time <= snapshot.captured_at for candle in stored_h1)
    # forming bar (open_time == captured_at) was truncated out.
    assert all(candle.open_time < snapshot.captured_at for candle in stored_h1)
    assert snapshot.data_health.state is DataHealthState.HEALTHY


def test_fixed_length_window_fetches_exactly_the_injected_limits() -> None:
    # capture is strategy-layer-agnostic: it fetches exactly the injected fetch_limits
    # window (derived by ScanPipeline from the arsenal), every frame, one GET per timeframe.
    transport = FakeScanTransport()
    source = BinancePublicRestSource(transport=transport)
    build_symbol_frame(source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)
    kline_limits = {}
    for request in transport.requests:
        from urllib.parse import parse_qsl, urlsplit

        split = urlsplit(request.url)
        if split.path == KLINES_PATH:
            params = dict(parse_qsl(split.query))
            kline_limits[params["interval"]] = int(params["limit"])
    assert kline_limits[Timeframe.H1.value] == SCAN_FETCH_LIMITS[Timeframe.H1]
    assert set(kline_limits) == {tf.value for tf in SCAN_FETCH_LIMITS}
    assert kline_limits == {tf.value: limit for tf, limit in SCAN_FETCH_LIMITS.items()}


def test_capture_omits_unused_top_lsr_point_but_keeps_divergence_history() -> None:
    transport = FakeScanTransport()
    build_symbol_frame(
        BinancePublicRestSource(transport),
        "BTCUSDT",
        clock=clock,
        fetch_limits=SCAN_FETCH_LIMITS,
    )
    top_requests = [
        dict(parse_qsl(urlsplit(request.url).query))
        for request in transport.requests
        if urlsplit(request.url).path == TOP_LSR_PATH
    ]
    assert [int(params["limit"]) for params in top_requests] == [288]


def test_capture_samples_depth_once_for_unbiased_obi_census() -> None:
    transport = FakeScanTransport()
    snapshot = build_symbol_frame(
        BinancePublicRestSource(transport),
        "BTCUSDT",
        clock=clock,
        fetch_limits=SCAN_FETCH_LIMITS,
    )

    depth_requests = [
        dict(parse_qsl(urlsplit(request.url).query))
        for request in transport.requests
        if urlsplit(request.url).path == "/fapi/v1/depth"
    ]
    # D-1: the census depth tier is OBI_DEPTH_LIMIT, asserted through the constant rather than
    # a literal so the request and the band-coverage predicate can never drift apart.
    assert depth_requests == [{"symbol": "BTCUSDT", "limit": str(OBI_DEPTH_LIMIT)}]
    assert snapshot.orderbook_imbalance is not None
    assert snapshot.orderbook_imbalance.usable
    assert snapshot.orderbook_imbalance.requested_limit == OBI_DEPTH_LIMIT
    # 출처 기록(2026-09-05): REST 경로로 측정했으면 그렇게 적힌다 — 소비자가 레벨 수로 추정하지 않는다.
    assert snapshot.orderbook_imbalance.source == "rest_depth"


def test_optional_obi_derivation_failure_does_not_abort_mark_frame(monkeypatch) -> None:
    source = fake_source()
    huge_book = OrderBookSnapshot(
        last_update_id=99,
        bids=(BookLevel(1.0e200, 1.0e200),),
        asks=(BookLevel(1.0001e200, 1.0e200),),
        received_at=BASE,
    )
    monkeypatch.setattr(source, "depth", lambda _symbol, _limit: huge_book)

    snapshot = build_symbol_frame(
        source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )

    assert snapshot.data_health.state is DataHealthState.HEALTHY
    fact = snapshot.orderbook_imbalance
    assert fact is not None and not fact.usable
    assert fact.reason == REASON_DERIVATION_FAILED
    assert fact.last_update_id == 99 and fact.received_at == BASE


def test_extreme_funding_fraction_fires_derivative_dislocation() -> None:
    snapshot = build_symbol_frame(
        fake_source(funding=0.005),
        "BTCUSDT",
        clock=clock,
        fetch_limits=SCAN_FETCH_LIMITS,
    )
    assert MarketOverlay.DERIVATIVE_DISLOCATION in snapshot.market_conditions.overlays


def test_normal_funding_fraction_does_not_fire_overlay() -> None:
    # 0.0001 is below the 0.003 enter threshold; if the wiring scaled the fraction (e.g.
    # x100 -> 0.01) this would false-positive. Absence proves the raw fraction is passed.
    snapshot = build_symbol_frame(
        fake_source(funding=0.0001),
        "BTCUSDT",
        clock=clock,
        fetch_limits=SCAN_FETCH_LIMITS,
    )
    assert MarketOverlay.DERIVATIVE_DISLOCATION not in snapshot.market_conditions.overlays


# ── failed uncontracted fields are dropped, not fatal ──


def test_failed_positioning_fields_are_dropped_and_snapshot_stays_healthy() -> None:
    # LSR + taker endpoints fail -> those fields must not ride along as None-time
    # placeholders (which would force UNUSABLE via the builder temporal guard); mark is
    # still VALID so the snapshot stays HEALTHY and only the failed fields go missing.
    source = BinancePublicRestSource(
        transport=FakeScanTransport(fail_paths=frozenset({GLOBAL_LSR_PATH, TAKER_RATIO_PATH}))
    )
    snapshot = build_symbol_frame(source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)
    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert "long_short_ratio" not in snapshot.fields
    assert "taker_buy_sell_ratio" not in snapshot.fields
    assert MARK_FIELD in snapshot.fields


def test_clock_is_read_once_after_fetches_for_a_single_watermark() -> None:
    snapshot = build_symbol_frame(fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)
    assert snapshot.captured_at == BASE
    assert snapshot.coherent_watermark <= snapshot.captured_at


def test_capture_watermark_rederivation_matches_builder_stored_watermark() -> None:
    # Latent-coupling lock (retained after the watermark SSOT was unified into
    # builder.coherent_watermark — double drift-defense): the H1 the O5 classifier sees is
    # truncated against the coherent watermark, which must equal the watermark the builder
    # stamps into the snapshot. Re-deriving from the shared SSOT here must match; if the
    # builder ever stopped using coherent_watermark this fails loudly.
    snapshot = build_symbol_frame(fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)
    assert snapshot.coherent_watermark == coherent_watermark(
        snapshot.fields, builder_requirements(), snapshot.captured_at
    )


def test_o5_classifier_guard_raise_propagates_and_is_not_swallowed(monkeypatch) -> None:
    # The wiring must not swallow the O5 lookahead guard (conditions.py Guard 1). If a
    # wiring mistake ever fed un-truncated candles, the classifier raises and the capture
    # call-site must surface it (the scan lane then isolates it into an error outcome).
    def _raise(**_kwargs):
        raise ValueError("candle close_time must not exceed captured_at (lookahead guard)")

    monkeypatch.setattr(
        "auto_trade.market_data.capture.classify_market_conditions", _raise
    )
    with pytest.raises(ValueError, match="lookahead guard"):
        build_symbol_frame(fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)


# ── F1: forming-bar repaint guard (kline receipt precedes the single capture clock) ──


def test_forming_bar_between_kline_receipt_and_capture_clock_is_not_promoted() -> None:
    # F1: klines are fetched BEFORE the single capture clock is read. A bar still forming when the
    # kline window was RECEIVED must not be promoted to a closed bar by the later capture clock
    # (stale-prefix repaint). Here the last CLOSED synthetic bar closes exactly at the capture clock
    # (BASE) but the klines were received one second earlier, so it must be excluded. Before the fix
    # the builder admitted it on ``close_time <= watermark`` alone.
    from dataclasses import replace
    from datetime import timedelta
    from urllib.parse import urlsplit

    from auto_trade.market_data.sources.binance_rest import KLINES_PATH as _KLINES_PATH

    class _EarlyKlineReceiptTransport:
        """Delegate to FakeScanTransport but stamp the KLINES response receive clock one second
        BEFORE the capture clock (BASE)."""

        def __init__(self) -> None:
            self._inner = FakeScanTransport()
            self.requests = self._inner.requests

        def fetch(self, request):
            response = self._inner.fetch(request)
            if urlsplit(request.url).path == _KLINES_PATH:
                return replace(response, received_time=BASE - timedelta(seconds=1))
            return response

    source = BinancePublicRestSource(transport=_EarlyKlineReceiptTransport())
    snapshot = build_symbol_frame(source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS)

    stored_h1 = snapshot.candles[Timeframe.H1]
    assert stored_h1  # earlier genuinely-closed bars survive
    receipt = BASE - timedelta(seconds=1)
    # every stored bar had already closed by the kline receipt; the BASE-closing bar (still forming
    # at receipt) is excluded even though it is <= the capture-clock watermark.
    assert all(candle.close_time <= receipt for candle in stored_h1)
    assert all(candle.close_time != BASE for candle in stored_h1)
    assert snapshot.data_health.state is DataHealthState.HEALTHY


# ── P2-O6: the frame carries the injected EVENT_WINDOW fact (never resolves its own) ──


def test_injected_event_window_fact_lands_on_the_frame() -> None:
    """capture 는 사실을 받아 싣기만 한다 — 심볼별로 스스로 해석하면 한 tick 안에서 두 심볼이
    서로 다른 매크로 창을 볼 수 있다(V2 IMP-361 드리프트의 재현)."""
    from auto_trade.market_data.event_window import (
        EventSchedulePublication,
        grade_event_window,
    )
    from auto_trade.market_data.macro_calendar import SCHEDULE_DIGEST, all_events

    fact = grade_event_window(
        EventSchedulePublication(
            published_at=BASE,
            schedule=all_events(),
            schedule_digest=SCHEDULE_DIGEST,
            source="local_schedule",
        ),
        available_at=BASE,
        revision=42,
    )
    snapshot = build_symbol_frame(
        fake_source(),
        "BTCUSDT",
        clock=clock,
        fetch_limits=SCAN_FETCH_LIMITS,
        event_window=fact,
    )

    evidence = next(
        item
        for item in snapshot.market_conditions.evidence
        if item.startswith("event_window")
    )
    assert f"event_window={fact.label}" in evidence
    assert "revision=42" in evidence


def test_absent_event_window_keeps_the_frame_byte_identical() -> None:
    """주입 없음 = 이전과 동일한 프레임 + 정직한 coverage 한 줄(측정된 '이벤트 없음' 아님)."""
    snapshot = build_symbol_frame(
        fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )
    assert MarketOverlay.EVENT_WINDOW not in snapshot.market_conditions.overlays
    assert (
        "event_window=unpublished coverage=no_event_window_fact"
        in snapshot.market_conditions.evidence
    )


# ── D-2: one GET per ratio endpoint per symbol per tick ──


def _requests_for(transport, path):
    return [
        dict(parse_qsl(urlsplit(request.url).query))
        for request in transport.requests
        if urlsplit(request.url).path == path
    ]


def test_crowd_lsr_endpoint_is_requested_exactly_once_per_tick() -> None:
    # Before D-2 this endpoint was hit TWICE per symbol per tick — limit=1 for the
    # ``long_short_ratio`` field and limit=288 for the divergence window — for the same bucket,
    # because the limit=1 row IS rows[-1] of the 288 window. Counting the REQUESTS (not just
    # asserting the field value) is what makes the de-duplication provable: a re-introduced
    # second fetch would still produce a correct value and would still pass a value-only test.
    transport = FakeScanTransport()
    build_symbol_frame(
        BinancePublicRestSource(transport),
        "BTCUSDT",
        clock=clock,
        fetch_limits=SCAN_FETCH_LIMITS,
    )
    crowd = _requests_for(transport, GLOBAL_LSR_PATH)
    assert [params["limit"] for params in crowd] == ["288"]
    assert [params["limit"] for params in _requests_for(transport, TOP_LSR_PATH)] == ["288"]


def test_shared_crowd_fetch_produces_the_same_lsr_value_as_the_single_row_path() -> None:
    # The de-duplication must be a routing change, not a semantic one: the value the snapshot
    # carries has to equal what the dedicated limit=1 producer grades from the same feed.
    transport = FakeScanTransport()
    source = BinancePublicRestSource(transport)
    snapshot = build_symbol_frame(
        source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )
    single_row = source.long_short_ratio_field("BTCUSDT")["long_short_ratio"]

    assert snapshot.fields["long_short_ratio"].value == pytest.approx(single_row.value)
    assert snapshot.fields["long_short_ratio"].meta.event_time == single_row.meta.event_time
    assert snapshot.fields["long_short_ratio"].meta.quality is single_row.meta.quality


def test_a_top_leg_failure_does_not_poison_the_crowd_lsr_field() -> None:
    # The divergence pair is atomic (it genuinely needs both legs) but ``long_short_ratio`` reads
    # only the crowd endpoint. Sharing one fetch must not widen the atomic drop to the crowd
    # field — that would turn a smart-money outage into a crowd-data outage.
    source = BinancePublicRestSource(
        transport=FakeScanTransport(fail_paths=frozenset({TOP_LSR_PATH}))
    )
    snapshot = build_symbol_frame(
        source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )
    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert snapshot.fields["long_short_ratio"].value == pytest.approx(1.6)
    assert "crowd_top_divergence" not in snapshot.fields
    assert "crowd_top_divergence_z" not in snapshot.fields


# ── D-5: a dropped field names itself instead of vanishing ──


def test_dropped_fields_are_named_with_a_reason_and_do_not_change_health() -> None:
    # A failed positioning endpoint used to leave NO trace but the field's absence, which reads
    # downstream as "no opinion" rather than "never observed". The census must name the field and
    # why — and must not touch the health grade while doing it.
    source = BinancePublicRestSource(
        transport=FakeScanTransport(fail_paths=frozenset({GLOBAL_LSR_PATH, TAKER_RATIO_PATH}))
    )
    snapshot = build_symbol_frame(
        source, "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )

    produced = {}
    produced.update(source.premium_index_fields("BTCUSDT"))
    produced.update(source.taker_buy_sell_ratio_field("BTCUSDT"))
    produced.update(source.positioning_fields("BTCUSDT"))
    reasons = dict(dropped_field_reasons(produced, captured_at=BASE))

    assert "long_short_ratio" in reasons and reasons["long_short_ratio"]
    assert "taker_buy_sell_ratio" in reasons and reasons["taker_buy_sell_ratio"]
    # The reason is a real diagnosis, not a placeholder: the transport returned HTTP 500.
    assert "500" in reasons["long_short_ratio"]
    # Health is UNCHANGED — instrumenting a failure must not become a new way to fail.
    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert "long_short_ratio" not in snapshot.fields


def test_the_census_reports_exactly_the_dropped_fields_and_never_a_healthy_one() -> None:
    # Built by hand rather than from the fixture so the contract is stated directly: a VALID field
    # is never named, and each non-VALID cause (bad grade / null value / unknown event time) is.
    from auto_trade.market_data.quality import FieldMeta, FieldQuality as _Q, Observed

    def _observed(value, quality, event_time):
        return Observed(
            value,
            FieldMeta(
                source="test",
                event_time=event_time,
                received_time=BASE,
                received_monotonic=1.0,
                sequence=None,
                quality=quality,
                errors=() if quality is _Q.VALID else ("synthetic_reason",),
            ),
        )

    produced = {
        "open_interest": _observed(10.0, _Q.VALID, BASE),
        "long_short_ratio": _observed(None, _Q.UNAVAILABLE, None),
        "taker_buy_sell_ratio": _observed(1.05, _Q.INVALID, BASE),
        "crowd_top_divergence": _observed(0.1, _Q.VALID, None),
    }
    reasons = dict(dropped_field_reasons(produced, captured_at=BASE))

    assert "open_interest" not in reasons  # healthy fields are never named
    assert set(reasons) == {
        "long_short_ratio",
        "taker_buy_sell_ratio",
        "crowd_top_divergence",
    }
    assert all(reason for reason in reasons.values())  # every drop carries a WHY


# ── D-4: a frozen H1 window holds its label and SAYS it is frozen ──


def test_a_fresh_h1_window_emits_no_stale_evidence() -> None:
    snapshot = build_symbol_frame(
        fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )
    assert not [
        line for line in snapshot.market_conditions.evidence if line.startswith("stale_h1")
    ]


def test_a_frozen_h1_feed_holds_the_regime_label_and_records_stale_h1() -> None:
    # Feed the classifier a window whose newest closed bar is far older than one H1 cadence while
    # the admission bound advances (a live receive clock over a dead tape). The label must be the
    # SAME one the identical window produces at its own time — held, not UNKNOWN, because
    # UNKNOWN would silence every weapon on a feed hiccup — and the frame must say it is stale.
    from datetime import timedelta

    from auto_trade.market_data.conditions import classify_market_conditions

    fresh_now = BASE
    frozen_now = BASE + timedelta(hours=6)
    candles = _h1_window(count=200, newest_close=BASE)

    fresh = classify_market_conditions(
        candles_1h=candles, funding=None, captured_at=fresh_now, h1_observed_at=fresh_now
    )
    frozen = classify_market_conditions(
        candles_1h=candles, funding=None, captured_at=frozen_now, h1_observed_at=frozen_now
    )

    assert frozen.primary_regime is fresh.primary_regime  # label HELD, not UNKNOWN
    stale = [line for line in frozen.evidence if line.startswith("stale_h1")]
    assert len(stale) == 1
    assert "basis=admission_bound" in stale[0]
    assert "regime_label=held" in stale[0]
    assert not [line for line in fresh.evidence if line.startswith("stale_h1")]


def test_staleness_is_measured_from_the_admission_bound_not_the_capture_clock() -> None:
    # The capture clock is read AFTER every later field GET, so measuring from it would charge the
    # frame's own assembly latency to the feed. A window observed on time but assembled slowly is
    # NOT stale.
    from datetime import timedelta

    from auto_trade.market_data.conditions import classify_market_conditions

    candles = _h1_window(count=200, newest_close=BASE)
    conditions = classify_market_conditions(
        candles_1h=candles,
        funding=None,
        captured_at=BASE + timedelta(hours=6),
        h1_observed_at=BASE + timedelta(seconds=30),
    )
    assert not [line for line in conditions.evidence if line.startswith("stale_h1")]


def test_capture_hands_the_classifier_the_h1_admission_bound(monkeypatch) -> None:
    # Wiring lock: the bound the classifier judges freshness against must be the SAME bound that
    # decided which bars the snapshot carries, or the two answer different questions.
    import auto_trade.market_data.capture as capture_module

    real = capture_module.classify_market_conditions
    seen = {}

    def _spy(**kwargs):
        seen.update(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(capture_module, "classify_market_conditions", _spy)
    snapshot = build_symbol_frame(
        fake_source(), "BTCUSDT", clock=clock, fetch_limits=SCAN_FETCH_LIMITS
    )

    assert seen["h1_observed_at"] == snapshot.candle_observed_at(Timeframe.H1)


def _h1_window(*, count: int, newest_close):
    """``count`` contiguous closed H1 bars ending at ``newest_close`` (gently trending)."""
    from datetime import timedelta

    from auto_trade.market_data.models import CandleBar

    step = timedelta(hours=1)
    bars = []
    for index in range(count):
        close_time = newest_close - step * (count - 1 - index)
        open_time = close_time - step
        base_price = 60000.0 + 10.0 * index
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=close_time,
                open=base_price,
                high=base_price + 25.0,
                low=base_price - 25.0,
                close=base_price + 5.0,
                volume=100.0,
            )
        )
    return tuple(bars)
