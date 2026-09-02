"""I-2 snapshot call-site (observe.capture) contract tests."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import parse_qsl, urlsplit

import pytest

from auto_trade.observe.builder import coherent_watermark
from auto_trade.observe.capture import (
    MARK_FIELD,
    assert_no_weapon_owned_freshness_requirements,
    build_symbol_frame,
    builder_requirements,
)
from auto_trade.observe.health import DataHealthState, FieldRequirement
from auto_trade.observe.models import BookLevel, MarketOverlay, OrderBookSnapshot, Timeframe
from auto_trade.observe.orderbook_imbalance import REASON_DERIVATION_FAILED
from auto_trade.observe.sources.binance_rest import (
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
    assert depth_requests == [{"symbol": "BTCUSDT", "limit": "100"}]
    assert snapshot.orderbook_imbalance is not None
    assert snapshot.orderbook_imbalance.usable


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
        "auto_trade.observe.capture.classify_market_conditions", _raise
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

    from auto_trade.observe.sources.binance_rest import KLINES_PATH as _KLINES_PATH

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
    from auto_trade.observe.event_window import (
        EventSchedulePublication,
        grade_event_window,
    )
    from auto_trade.observe.macro_calendar import SCHEDULE_DIGEST, all_events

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
