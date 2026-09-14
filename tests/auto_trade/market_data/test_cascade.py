"""B1 — LIQUIDATION_CASCADE: bucket fold, closed-minute read, spec-literal judgment, overlay wiring.

The structural gap this closes (aibrain sweep B1): five fade weapons BLOCK on this overlay but the
producer never existed — so the locks here are (a) the bucket arithmetic is exact, (b) the
classifier is the aibrain §1.6 spec verbatim, (c) blind ≠ measured-quiet at every layer (an
unusable read abstains WITH a reason and never activates), (d) the conditions layer carries the
judgment into the overlay set + coverage the weapons actually consume.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.cascade import (
    LiquidationCascadeFact,
    classify_liquidation_cascade,
)
from auto_trade.market_data.models import CandleBar, MarketOverlay
from auto_trade.market_data.quality import ReceptionStatus
from auto_trade.market_data.sources.binance_ws import (
    BUCKET_NOTIONAL_CAP_USDT,
    ForceOrderRead,
    fold_force_order_event,
)

NOW = datetime(2026, 7, 27, 12, 5, 30, tzinfo=timezone.utc)
CLOSED_MINUTE = datetime(2026, 7, 27, 12, 4, tzinfo=timezone.utc)
MINUTE_MS = int(CLOSED_MINUTE.timestamp() * 1000)


@pytest.fixture
def force_order_clock(monkeypatch):
    from auto_trade.market_data.sources import binance_ws

    clock = [NOW]

    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz) if tz is not None else clock[0].replace(tzinfo=None)

    monkeypatch.setattr(binance_ws, "datetime", ReceiptClock)
    return clock


def _snapshot_body(*, side="SELL", quantity="26", price="100000", event_offset=1000, **changes):
    import json
    payload = {"e": "forceOrder", "E": MINUTE_MS + event_offset, "st": 1,
               "o": {"s": "BTCUSDT", "S": side, "l": quantity, "ap": price,
                     "q": "100", "z": "30", "p": "99999", "T": MINUTE_MS + 1000}}
    payload["o"].update(changes)
    return json.dumps(payload)


def _snapshot_collector():
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector
    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (CLOSED_MINUTE - timedelta(minutes=1)).timestamp()
    return collector


def test_snapshot_duplicate_cannot_cross_floor_and_preserves_first_body(force_order_clock):
    import json
    collector = _snapshot_collector()
    body = _snapshot_body()
    collector._ingest(body)
    collector._ingest(json.dumps(json.loads(body), indent=2, sort_keys=True))
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_long_liq_notional == 2_600_000
    assert _classify(read, bar=_bar()).reason == "below_notional_floor"
    assert len(read.snapshots) == 1
    raw = read.snapshots[0]
    assert raw.raw_json == body and raw.duplicate_count == 1
    assert raw.first_received_at == raw.last_received_at == NOW
    # E is content identity, not a hidden order/trade identity.
    collector._ingest(_snapshot_body(event_offset=1001))
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_long_liq_notional == 5_200_000
    assert len(read.snapshots) == 2
    assert len({s.payload_digest for s in read.snapshots}) == 2


def test_snapshot_cap_projects_uncapped_sums_once_for_every_permutation(force_order_clock):
    from itertools import permutations
    from decimal import Decimal
    bodies = [_snapshot_body(quantity="600", event_offset=1001),
              _snapshot_body(side="BUY", quantity="400", event_offset=1002),
              _snapshot_body(quantity="200", event_offset=1003)]
    results = []
    for ordered in permutations(bodies):
        collector = _snapshot_collector()
        for body in ordered:
            collector._ingest(body)
        read = collector.read("BTCUSDT", NOW)
        assert Decimal(read.uncapped_long_proxy_usdt) == 80_000_000
        assert Decimal(read.uncapped_short_proxy_usdt) == 40_000_000
        results.append((read.closed_long_liq_notional, read.closed_short_liq_notional))
        assert sum(results[-1]) == BUCKET_NOTIONAL_CAP_USDT
        assert results[-1][0] / results[-1][1] == pytest.approx(2)
    assert len(set(results)) == 1


@pytest.mark.parametrize("side", ["SELL", "BUY"])
@pytest.mark.parametrize("field,value", [("l", None), ("ap", None), ("T", None),
    ("l", 0), ("l", "0"), ("ap", 0), ("ap", "0"), ("l", True), ("ap", False),
    ("l", "NaN"), ("ap", "Infinity"), ("l", "-60"), ("ap", "-100000"),
    ("T", True), ("T", MINUTE_MS + 0.5)])
def test_snapshot_invalid_components_are_diagnostic_not_quiet_or_fallback(
    force_order_clock, side, field, value,
):
    import json
    collector = _snapshot_collector()
    payload = json.loads(_snapshot_body(side=side, quantity="60"))
    if value is None:
        del payload["o"][field]
    else:
        payload["o"][field] = value
    body = json.dumps(payload)
    collector._ingest(body)
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_minute_start is None
    assert read.reception_status is ReceptionStatus.MISSING
    assert read.closed_long_liq_notional == read.closed_short_liq_notional == 0
    assert read.snapshot_diagnostic
    assert read.snapshots[0].raw_json == body
    assert not _classify(read, bar=_bar()).usable


def test_snapshot_negative_times_negative_is_not_positive_liquidation(force_order_clock):
    collector = _snapshot_collector()
    collector._ingest(_snapshot_body(quantity="-60", price="-100000"))
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_minute_start is None
    assert not _classify(read, bar=_bar()).active


def test_snapshot_future_duplicate_hides_whole_bucket_without_backdating_raw(force_order_clock):
    collector = _snapshot_collector()
    body = _snapshot_body()
    collector._ingest(body)
    first = collector.read("BTCUSDT", NOW)
    force_order_clock[0] = NOW + timedelta(microseconds=1)
    collector._ingest(body)
    old = collector.read("BTCUSDT", NOW)
    assert old.reception_status is ReceptionStatus.MISSING
    assert old.snapshots == () and old.uncapped_long_proxy_usdt is None
    latest = collector.read("BTCUSDT", force_order_clock[0])
    assert latest.closed_long_liq_notional == first.closed_long_liq_notional == 2_600_000
    assert first.snapshots[0].duplicate_count == 0
    assert latest.snapshots[0].duplicate_count == 1
    assert latest.snapshots[0].first_received_at == NOW
    assert latest.snapshots[0].last_received_at == force_order_clock[0]
    # A backward wall-clock step cannot contradict the already recorded latest receipt.
    force_order_clock[0] = NOW - timedelta(microseconds=1)
    collector._ingest(body)
    after_step = collector.read("BTCUSDT", latest.as_of)
    assert after_step.snapshots[0].first_received_at == NOW
    assert after_step.snapshots[0].last_received_at == latest.as_of
    assert after_step.snapshots[0].duplicate_count == 2


@pytest.mark.parametrize("field,value", [("st", 2), ("st", True), ("st", "1"), ("st", None),
    ("e", None), ("e", "aggTrade"), ("E", None), ("E", True), ("E", "1785153841000")])
def test_snapshot_requires_full_event_identity_and_usdm_type(force_order_clock, field, value):
    import json
    collector = _snapshot_collector()
    payload = json.loads(_snapshot_body())
    if value is None and field != "st":
        del payload[field]
    else:
        payload[field] = value
    body = json.dumps(payload)
    collector._ingest(body)
    read = collector.read("BTCUSDT", NOW)
    assert read.reception_status is ReceptionStatus.MISSING
    assert read.snapshot_diagnostic and read.snapshots[0].raw_json == body
    assert read.uncapped_long_proxy_usdt is None


def test_snapshot_absent_optional_st_preserves_usdm_provenance(force_order_clock):
    import json
    collector = _snapshot_collector()
    payload = json.loads(_snapshot_body())
    del payload["st"]
    body = json.dumps(payload)
    collector._ingest(body)
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_long_liq_notional == 2_600_000
    assert read.snapshots[0].raw_json == body and read.snapshot_diagnostic is None
    assert "st" not in json.loads(read.snapshots[0].raw_json)


@pytest.mark.parametrize("body", [
    _snapshot_body().replace('"l": "26"', '"l": "26", "l": "60"'),
    _snapshot_body().replace('"l": "26"', '"l": NaN'),
    _snapshot_body().replace('"l": "26"', '"l": Infinity'),
])
def test_snapshot_strict_json_rejection_preserves_raw_diagnostic(force_order_clock, body):
    collector = _snapshot_collector()
    collector._ingest(body)
    read = collector.read("BTCUSDT", NOW)
    assert read.reception_status is ReceptionStatus.MISSING
    assert read.snapshots[0].raw_json == body
    assert read.snapshots[0].diagnostic == "invalid_snapshot_json"
    assert ForceOrderRead.from_payload(read.payload()) == read


def test_snapshot_partial_order_average_is_only_proxy_and_keeps_raw_fields(force_order_clock):
    import json
    collector = _snapshot_collector()
    first = _snapshot_body(quantity="2", price="100", q="10", z="2", p="999")
    second = _snapshot_body(quantity="3", price="160", q="10", z="5", p="999", event_offset=1002)
    collector._ingest(first)
    collector._ingest(second)
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_long_liq_notional == 680  # proxy; z*ap=800 is not a replacement sum
    assert read.uncapped_long_proxy_usdt == "680"
    assert read.notional_semantics == "proportional_capped_l_times_ap_proxy"
    assert [s.raw_json for s in read.snapshots] == [first, second]
    assert json.loads(read.snapshots[1].raw_json)["o"]["z"] == "5"
    assert not read.exhaustive


@pytest.mark.parametrize("dominant_side", ["SELL", "BUY"])
def test_snapshot_exact_decimal_dominance_survives_float_projection(force_order_clock, dominant_side):
    from decimal import Decimal, Inexact, localcontext
    collector = _snapshot_collector()
    with localcontext() as context:
        context.prec = 3
        context.traps[Inexact] = True
        collector._ingest(_snapshot_body(side=dominant_side, quantity="1.000000000000000000000001", price="50000000"))
        collector._ingest(_snapshot_body(side="BUY" if dominant_side == "SELL" else "SELL",
                                        quantity="1", price="50000000", event_offset=1002))
        read = collector.read("BTCUSDT", NOW)
    exact = (Decimal(read.uncapped_long_proxy_usdt), Decimal(read.uncapped_short_proxy_usdt))
    projected = (read.closed_long_liq_notional, read.closed_short_liq_notional)
    assert (exact[0] > exact[1]) is (dominant_side == "SELL")
    assert (projected[0] > projected[1]) is (dominant_side == "SELL")
    assert sum(projected) <= BUCKET_NOTIONAL_CAP_USDT
    assert sum(projected) == pytest.approx(BUCKET_NOTIONAL_CAP_USDT, abs=1e-8)


@pytest.mark.parametrize("dominant_side", ["SELL", "BUY"])
def test_snapshot_resolving_float_tie_preserves_exact_five_million_floor(force_order_clock, dominant_side):
    collector = _snapshot_collector()
    collector._ingest(_snapshot_body(side=dominant_side, price="1", quantity="2500000.000000000000000001"))
    collector._ingest(_snapshot_body(side="BUY" if dominant_side == "SELL" else "SELL", price="1",
                                    quantity="2499999.999999999999999999", event_offset=1002))
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_long_liq_notional + read.closed_short_liq_notional == 5_000_000
    assert (read.closed_long_liq_notional > read.closed_short_liq_notional) is (dominant_side == "SELL")
    assert _classify(read, bar=_bar(close=98)).reason != "below_notional_floor"


def test_snapshot_json_numeric_precision_and_overflow_do_not_silently_round_or_zero(force_order_clock):
    from decimal import Decimal
    collector = _snapshot_collector()
    first = _snapshot_body(price="1").replace('"l": "26"', '"l": 1.000000000000000000000001')
    second = first.replace('1.000000000000000000000001', '1.000000000000000000000002')
    collector._ingest(first)
    collector._ingest(second)
    read = collector.read("BTCUSDT", NOW)
    assert len(read.snapshots) == 2
    assert Decimal(read.uncapped_long_proxy_usdt) == Decimal("2.000000000000000000000003")
    collector = _snapshot_collector()
    collector._ingest(_snapshot_body(quantity="1e308", price="1e308"))
    collector._ingest(_snapshot_body(side="BUY", quantity="1e308", price="1e308", event_offset=1002))
    read = collector.read("BTCUSDT", NOW)
    assert Decimal(read.uncapped_long_proxy_usdt) == Decimal("1e616")
    assert read.closed_long_liq_notional == read.closed_short_liq_notional == 25_000_000


def test_snapshot_equivalent_json_numbers_dedup_but_numeric_strings_stay_distinct(force_order_clock):
    from decimal import Inexact, localcontext
    collector = _snapshot_collector()
    first = _snapshot_body().replace('"l": "26"', '"l": 26.0')
    with localcontext() as context:
        context.prec = 1
        context.traps[Inexact] = True
        for number in ("26.0", "26.00", "26", "2.600e1"):
            collector._ingest(first.replace('"l": 26.0', '"l": ' + number))
        read = collector.read("BTCUSDT", NOW)
    assert read.closed_long_liq_notional == 2_600_000
    assert len(read.snapshots) == 1 and read.snapshots[0].duplicate_count == 3
    assert read.snapshots[0].raw_json == first
    for quantity in ("26.0", "26.00"):
        collector._ingest(_snapshot_body(quantity=quantity))
    read = collector.read("BTCUSDT", NOW)
    assert len(read.snapshots) == 3 and read.closed_long_liq_notional == 7_800_000


def test_snapshot_duplicate_path_cannot_discard_a_schema_diagnostic(force_order_clock):
    collector = _snapshot_collector()
    body = _snapshot_body()
    collector._ingest(body)
    collector._ingest(body.replace('"st": 1', '"st": 1.0'))
    read = collector.read("BTCUSDT", NOW)
    assert read.reception_status is ReceptionStatus.MISSING
    assert read.snapshot_diagnostic == "unsupported_snapshot_market_type"


def test_snapshot_retention_limit_is_bounded_diagnostic_and_recovers_next_minute(force_order_clock, monkeypatch):
    from auto_trade.market_data.sources import binance_ws
    monkeypatch.setattr(binance_ws, "FORCE_ORDER_SNAPSHOT_LIMIT", 2)
    collector = _snapshot_collector()
    for offset in (1001, 1002, 1003):
        collector._ingest(_snapshot_body(event_offset=offset))
    read = collector.read("BTCUSDT", NOW)
    assert len(read.snapshots) == 2 and read.dropped_snapshot_count == 1
    assert read.snapshot_diagnostic == "snapshot_retention_limit"
    assert read.reception_status is ReceptionStatus.MISSING
    assert read.uncapped_long_proxy_usdt is None and read.closed_long_liq_notional == 0
    assert ForceOrderRead.from_payload(read.payload()) == read
    later = NOW + timedelta(minutes=1)
    assert collector.read("BTCUSDT", later).reception_status is ReceptionStatus.NO_EVENT


def test_snapshot_oversized_raw_cannot_become_quiet_or_partial_measurement(force_order_clock):
    import json
    from auto_trade.market_data.models import FORCE_ORDER_RAW_LIMIT
    collector = _snapshot_collector()
    payload = json.loads(_snapshot_body())
    payload["unknown_extension"] = "x" * FORCE_ORDER_RAW_LIMIT
    collector._ingest(json.dumps(payload))
    read = collector.read("BTCUSDT", NOW)
    assert read.snapshots == () and read.dropped_snapshot_count == 1
    assert read.snapshot_diagnostic == "snapshot_raw_retention_limit"
    assert read.reception_status is ReceptionStatus.MISSING
    assert ForceOrderRead.from_payload(read.payload()) == read


def test_snapshot_future_event_clock_cannot_hide_in_old_trade_minute(force_order_clock):
    collector = _snapshot_collector()
    future_ms = int(NOW.timestamp() * 1000) + 1
    collector._ingest(_snapshot_body(event_offset=future_ms - MINUTE_MS))
    read = collector.read("BTCUSDT", NOW)
    assert read.reception_status is ReceptionStatus.MISSING and read.snapshots == ()
    later = collector.read("BTCUSDT", NOW + timedelta(milliseconds=1))
    assert later.closed_long_liq_notional == 2_600_000 and len(later.snapshots) == 1


@pytest.mark.parametrize("changes", [{"s": "btcusdt"}, {"T": 253402300800000}])
def test_snapshot_rejected_symbol_or_out_of_domain_clock_never_raises_read(force_order_clock, changes):
    collector = _snapshot_collector()
    body = _snapshot_body(**changes)
    collector._ingest(body)
    read = collector.read("BTCUSDT", NOW)
    assert read.reception_status is ReceptionStatus.MISSING
    assert read.closed_minute_start is None and read.uncapped_long_proxy_usdt is None
    if "s" in changes:
        assert read.snapshot_diagnostic == "invalid_snapshot_symbol"
        assert read.snapshots[0].raw_json == body
        assert ForceOrderRead.from_payload(read.payload()) == read
    else:
        assert read.snapshots == ()  # future raw is not exposed at the earlier cutoff


def test_snapshot_identity_memory_is_evicted_with_its_bucket(force_order_clock):
    import json
    collector = _snapshot_collector()
    first = _snapshot_body()
    collector._ingest(first)
    first_id = collector.read("BTCUSDT", NOW).snapshots[0].payload_digest
    for offset in range(1, 32):
        event_ms = MINUTE_MS + offset * 60000 + 1000
        body = json.loads(_snapshot_body(T=event_ms))
        body["E"] = event_ms
        force_order_clock[0] = NOW + timedelta(minutes=offset)
        collector._ingest(json.dumps(body))
    retained = collector._buckets["BTCUSDT"]
    assert len(retained) == 30
    assert first_id not in {raw.payload_digest for bucket in retained for raw in bucket.snapshots}
    collector._ingest(first)
    assert len(retained) == 30
    assert collector.read("BTCUSDT", NOW).reception_status is ReceptionStatus.MISSING


# ── bucket fold ───────────────────────────────────────────────────────────────────────────────────


def test_fold_attributes_by_minute_splits_sides_and_caps() -> None:
    buckets: deque = deque()
    fold_force_order_event(buckets, side="SELL", notional=1_000_000, event_ms=MINUTE_MS + 1_000)
    fold_force_order_event(buckets, side="SELL", notional=2_000_000, event_ms=MINUTE_MS + 30_000)
    fold_force_order_event(buckets, side="BUY", notional=500_000, event_ms=MINUTE_MS + 45_000)
    # next minute opens a new bucket
    fold_force_order_event(buckets, side="SELL", notional=100_000, event_ms=MINUTE_MS + 61_000)

    assert len(buckets) == 2
    minute, long_liq, short_liq = buckets[0]
    assert minute == MINUTE_MS // 60_000
    assert long_liq == pytest.approx(3_000_000)   # SELL = long liquidation
    assert short_liq == pytest.approx(500_000)    # BUY = short liquidation

    # spec cap: one glitch print cannot saturate the classifier (1분 윈도우 cap 50M)
    fold_force_order_event(
        buckets, side="SELL", notional=1e12, event_ms=MINUTE_MS + 62_000
    )
    assert buckets[-1][1] == pytest.approx(BUCKET_NOTIONAL_CAP_USDT)


def test_fold_drops_out_of_order_and_bounds_history() -> None:
    buckets: deque = deque()
    fold_force_order_event(buckets, side="SELL", notional=1.0, event_ms=MINUTE_MS)
    # an event for an already-rolled-over past minute never rewrites history
    fold_force_order_event(buckets, side="SELL", notional=9.0, event_ms=MINUTE_MS - 60_000)
    assert len(buckets) == 1 and buckets[0][1] == pytest.approx(1.0)
    for offset in range(1, 40):
        fold_force_order_event(
            buckets, side="BUY", notional=1.0, event_ms=MINUTE_MS + offset * 60_000
        )
    assert len(buckets) <= 30
    # garbage side / non-finite notional are ignored, never raise
    fold_force_order_event(buckets, side="??", notional=1.0, event_ms=MINUTE_MS)
    fold_force_order_event(buckets, side="SELL", notional=float("nan"), event_ms=MINUTE_MS)


# ── classifier (aibrain §1.6 literal) ─────────────────────────────────────────────────────────────


def test_restart_restores_only_discard_boundary_and_evidence_identity():
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    previous = _read()
    collector = ForceOrderCollector(("BTCUSDT",), prior_observations={"BTCUSDT": previous})
    restarted = collector.read("BTCUSDT", NOW)
    assert restarted.connected is False and restarted.closed_minute_start is None
    assert restarted.closed_long_liq_notional == restarted.closed_short_liq_notional == 0
    assert restarted.recovered_as_of == previous.as_of
    assert restarted.recovered_evidence_id == previous.evidence_id
    assert restarted.discarded_through_minute == MINUTE_MS // 60_000
    # A new epoch cannot make the closed pre-restart minute fully covered.
    collector._covered_since_wall = NOW.timestamp()
    assert collector.read("BTCUSDT", NOW).reception_status is not ReceptionStatus.NO_EVENT
    assert collector.read("BTCUSDT", NOW - timedelta(seconds=1)).recovered_as_of is None
    later = NOW.replace(second=0, microsecond=0) + timedelta(minutes=2)
    fresh = collector.read("BTCUSDT", later)
    assert fresh.reception_status is ReceptionStatus.NO_EVENT
    assert fresh.connection_started_at == NOW
    assert fresh.coverage_start == later - timedelta(minutes=1)
    assert fresh.recovered_evidence_id == previous.evidence_id
    next_restart = ForceOrderCollector(("BTCUSDT",), prior_observations={"BTCUSDT": fresh})
    assert next_restart.read("BTCUSDT", later).reception_status is not ReceptionStatus.NO_EVENT


def test_connected_collector_cannot_claim_coverage_for_an_unconfigured_symbol():
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector
    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (CLOSED_MINUTE - timedelta(minutes=1)).timestamp()
    assert collector.read("BTCUSDT", NOW).reception_status is ReceptionStatus.NO_EVENT
    with pytest.raises(ValueError, match="configured"):
        collector.read("ETHUSDT", NOW)


def test_representative_snapshot_witness_rejects_exhaustive_claim():
    from dataclasses import replace
    with pytest.raises(ValueError, match="exhaustive"):
        replace(_read(), exhaustive=True)


def _read(*, connected=True, long_liq=6_000_000.0, short_liq=0.0, minute=CLOSED_MINUTE):
    return ForceOrderRead(
        symbol="BTCUSDT",
        as_of=NOW,
        connected=connected,
        closed_minute_start=minute,
        closed_long_liq_notional=long_liq,
        closed_short_liq_notional=short_liq,
        reception_status=(
            ReceptionStatus.DELIVERED if connected else ReceptionStatus.DISCONNECTED
        ),
        coverage_start=minute,
        coverage_end=(None if minute is None else minute + timedelta(minutes=1)),
    )


def _bar(*, open_=100.0, high=101.0, low=95.0, close=99.0, open_time=CLOSED_MINUTE):
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=1),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=1.0,
        quote_volume=1.0,
        trade_count=1,
        taker_buy_volume=0.5,
        taker_buy_quote_volume=0.5,
    )


def _classify(read, *, bar=None, atr=1.0):
    return classify_liquidation_cascade(
        read,
        candles_1m=() if bar is None else (bar,),
        atr_15m=atr,
        captured_at=NOW,
    )


def test_blind_is_never_measured_quiet() -> None:
    # 조용한 폴백 금지: every abstain carries its reason and never activates.
    assert _classify(None, bar=_bar()).reason == "no_feed(collector_unwired)"
    assert _classify(_read(connected=False), bar=_bar()).reason == "feed_down(ws_disconnected)"
    assert _classify(_read(minute=None), bar=_bar()).reason == "feed_gap(minute_unobserved)"
    assert _classify(_read(), bar=None).reason == "window_absent(m1)"
    assert _classify(_read(), bar=_bar(), atr=None).reason == "atr_unavailable(m15)"
    assert (
        _classify(_read(minute=CLOSED_MINUTE - timedelta(minutes=1)), bar=_bar()).reason
        == "clock_mismatch(m1_vs_bucket)"
    )
    for fact in (
        _classify(None, bar=_bar()),
        _classify(_read(connected=False), bar=_bar()),
    ):
        assert fact.usable is False and fact.active is False


def test_spec_gates_fire_in_order_with_measured_reasons() -> None:
    # below the 5M notional floor (gate = the minute's SUM, spec "누계") -> usable, quiet, measured
    below = _classify(_read(long_liq=3_000_000, short_liq=1_999_999), bar=_bar())
    assert (below.usable, below.active, below.reason) == (True, False, "below_notional_floor")
    # range below 2x ATR(15m): bar range 6.0, atr 3.1 -> 6 < 6.2
    tight = _classify(_read(), bar=_bar(), atr=3.1)
    assert tight.reason == "range_below_2x_atr15"
    # long-cascade without a hammer close (close below midpoint 98.0) -> no reversal
    no_rev = _classify(_read(), bar=_bar(close=96.0))
    assert no_rev.reason == "no_reversal_close"


def test_long_liquidation_hammer_activates_and_short_mirrors() -> None:
    # long cascade: forced sells, down-wick bar, close at/above midpoint (98.0)
    active = _classify(_read(), bar=_bar(close=99.0))
    assert active.active is True and active.cascade_side == "long_liquidation"
    assert active.bucket_liq_usdt == pytest.approx(6_000_000)

    # short mirror: forced buys dominate, up-wick bar, close at/below midpoint
    short = _classify(
        _read(long_liq=0.0, short_liq=7_000_000),
        bar=_bar(open_=95.5, high=101.0, low=95.0, close=96.0),
    )
    assert short.active is True and short.cascade_side == "short_liquidation"


def test_an_active_fact_requires_usable_and_side() -> None:
    with pytest.raises(ValueError):
        LiquidationCascadeFact(usable=False, active=True, reason="x")
    with pytest.raises(ValueError):
        LiquidationCascadeFact(usable=True, active=True, reason="x", cascade_side=None)


# ── conditions carriage (the overlay the five fade weapons consume) ──────────────────────────────


def test_conditions_carries_the_judgment_into_overlay_and_coverage() -> None:
    from tests.auto_trade.market_data.test_conditions import _TRANSITION, _candles_from_closes

    from auto_trade.market_data.conditions import classify_market_conditions

    candles = _candles_from_closes(_TRANSITION)

    def conditions(fact):
        return classify_market_conditions(
            candles_1h=candles,
            funding=None,
            captured_at=candles[-1].close_time,
            liquidation_cascade=fact,
        )

    unwired = conditions(None)
    assert MarketOverlay.LIQUIDATION_CASCADE not in unwired.overlays
    assert any(
        "liquidation_cascade coverage=no_feed(collector_unwired)" in line
        for line in unwired.evidence
    )

    active = conditions(
        LiquidationCascadeFact(
            usable=True,
            active=True,
            reason="cascade_measured",
            cascade_side="long_liquidation",
            bucket_liq_usdt=6_000_000.0,
        )
    )
    assert MarketOverlay.LIQUIDATION_CASCADE in active.overlays
    assert any("liquidation_cascade=active" in line for line in active.evidence)

    blind = conditions(
        LiquidationCascadeFact(usable=False, active=False, reason="feed_down(ws_disconnected)")
    )
    assert MarketOverlay.LIQUIDATION_CASCADE not in blind.overlays
    assert any(
        "liquidation_cascade coverage=feed_down(ws_disconnected)" in line
        for line in blind.evidence
    )


def test_the_floor_gates_the_sum_and_dominance_only_labels_the_side() -> None:
    # 퀀트 S2-1 lock: a mixed-liquidation whipsaw minute (2.6M + 2.6M) passes the spec's 누계 5M
    # even though neither side alone does — exactly the minute a fade must not enter.
    mixed = _classify(
        _read(long_liq=2_600_000, short_liq=2_600_000), bar=_bar(close=99.0)
    )
    assert mixed.active is True
    assert mixed.cascade_side == "long_liquidation"  # tie -> long (documented)
    assert mixed.bucket_liq_usdt == pytest.approx(5_200_000)


def test_a_non_btc_quiet_floor_says_it_is_uncalibrated() -> None:
    # 퀀트 S2-5 lock: the 5M floor is the spec's BTC number — a smaller symbol's quiet must not
    # read as "measured quiet forever" without saying the floor is uncalibrated there.
    read = ForceOrderRead(
        symbol="DOGEUSDT",
        as_of=NOW,
        connected=True,
        closed_minute_start=CLOSED_MINUTE,
        closed_long_liq_notional=100_000.0,
        closed_short_liq_notional=0.0,
    )
    fact = classify_liquidation_cascade(
        read, candles_1m=(_bar(),), atr_15m=1.0, captured_at=NOW
    )
    assert fact.reason == "below_notional_floor(uncalibrated_floor)"


def test_collector_read_distinguishes_covered_and_uncovered_minutes(force_order_clock) -> None:
    # 3채널 REFUTE S1 lock (수제 픽스처 착시 방지 — 이 lock은 실제 producer 경로를 사용한다):
    # warmup / reconnect-mid-minute must ABSTAIN; a minute fully covered by the link is measured.
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))

    # link down -> not connected, nothing observed
    down = collector.read("BTCUSDT", NOW)
    assert down.connected is False and down.closed_minute_start is None
    assert down.reception_status is ReceptionStatus.DISCONNECTED

    # link up since AFTER the closed minute began (reconnect mid-minute) -> uncovered -> abstain
    with collector._lock:
        collector._covered_since_wall = CLOSED_MINUTE.timestamp() + 10
    partial = collector.read("BTCUSDT", NOW)
    assert partial.connected is True and partial.closed_minute_start is None
    assert partial.reception_status is ReceptionStatus.CONNECTED

    # link up since BEFORE the minute began -> covered -> measured (quiet zero is now honest)
    with collector._lock:
        collector._covered_since_wall = CLOSED_MINUTE.timestamp() - 5
    covered = collector.read("BTCUSDT", NOW)
    assert covered.connected is True
    assert covered.closed_minute_start == CLOSED_MINUTE
    assert covered.closed_long_liq_notional == 0.0
    assert covered.reception_status is ReceptionStatus.NO_EVENT
    quiet = classify_liquidation_cascade(
        covered, candles_1m=(), atr_15m=None, captured_at=NOW
    )
    assert quiet.usable is True and quiet.active is False
    assert quiet.reason == "no_liquidation_event"
    assert quiet.coverage_start == CLOSED_MINUTE
    assert quiet.source == "binance_usdm_public_ws"
    assert quiet.available_at == NOW

    # A delivered event after a mid-minute reconnect remains visible, but its partial coverage
    # cannot masquerade as a fully observed minute in the cascade classifier.
    import json as _json

    message = _json.dumps(
        {
            "e": "forceOrder", "E": MINUTE_MS + 5_000,
            "o": {
                "s": "BTCUSDT",
                "S": "SELL",
                "l": "2.0",
                "q": "5.0",
                "ap": "100000",
                "T": MINUTE_MS + 5_000,
            }
        }
    )
    collector._ingest(message)
    with collector._lock:
        collector._covered_since_wall = CLOSED_MINUTE.timestamp() + 30
    found = collector.read("BTCUSDT", NOW)
    assert found.closed_minute_start == CLOSED_MINUTE
    # 퀀트 S2-6 lock: notional = LAST-FILLED qty (l) x avg price, not the original qty (q)
    assert found.closed_long_liq_notional == pytest.approx(200_000.0)
    assert found.reception_status is ReceptionStatus.CONNECTED
    assert found.last_received_at is not None
    assert found.coverage_start == CLOSED_MINUTE + timedelta(seconds=30)
    partial_fact = classify_liquidation_cascade(
        found, candles_1m=(_bar(),), atr_15m=1.0, captured_at=NOW
    )
    assert partial_fact.usable is False
    assert partial_fact.reason == "feed_gap(minute_partially_observed)"

    # More observed volume cannot prove the dominant side: the missing segment
    # could contain an even larger liquidation on the opposite side.
    message = _json.dumps(
        {
            "e": "forceOrder", "E": MINUTE_MS + 35_000,
            "o": {
                "s": "BTCUSDT",
                "S": "SELL",
                "l": "60.0",
                "ap": "100000",
                "T": MINUTE_MS + 35_000,
            }
        }
    )
    collector._ingest(message)
    crossed = collector.read("BTCUSDT", NOW)
    assert crossed.reception_status is ReceptionStatus.CONNECTED
    assert crossed.closed_long_liq_notional == pytest.approx(6_200_000.0)
    active = classify_liquidation_cascade(
        crossed, candles_1m=(_bar(),), atr_15m=1.0, captured_at=NOW
    )
    assert active.usable is False and active.active is False
    assert active.reason == "feed_gap(minute_partially_observed)"


def test_force_order_last_receipt_is_scoped_to_its_symbol(force_order_clock) -> None:
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT", "ETHUSDT"))
    import json as _json

    with collector._lock:
        collector._covered_since_wall = CLOSED_MINUTE.timestamp() - 5
    collector._ingest(
        _json.dumps(
            {
                "e": "forceOrder", "E": MINUTE_MS + 5_000,
                "o": {
                    "s": "BTCUSDT",
                    "S": "SELL",
                    "l": "1",
                    "ap": "100000",
                    "T": MINUTE_MS + 5_000,
                }
            }
        )
    )

    assert collector.read("BTCUSDT", NOW).last_received_at is not None
    assert collector.read("ETHUSDT", NOW).last_received_at is None


@pytest.mark.parametrize("connected_at", [
    CLOSED_MINUTE + timedelta(minutes=1), NOW - timedelta(seconds=3),
    NOW + timedelta(seconds=1), CLOSED_MINUTE + timedelta(minutes=1, microseconds=1),
])
def test_force_order_cold_start_has_no_closed_minute_coverage(connected_at):
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = connected_at.timestamp()
    read = collector.read("BTCUSDT", NOW)
    assert read.connected is (connected_at <= NOW)
    assert read.closed_minute_start is None
    assert read.coverage_start is read.coverage_end is None
    assert read.closed_long_liq_notional == read.closed_short_liq_notional == 0.0
    assert read.reception_status is not ReceptionStatus.NO_EVENT
    assert not classify_liquidation_cascade(
        read, candles_1m=(_bar(),), atr_15m=1.0, captured_at=NOW,
    ).usable
    later = NOW.replace(second=0) + timedelta(minutes=2)
    recovered = collector.read("BTCUSDT", later)
    assert recovered.reception_status is ReceptionStatus.NO_EVENT
    assert recovered.coverage_end == later
    assert recovered.coverage_start == later - timedelta(minutes=1)


def test_force_order_coverage_intersection_and_recovery_boundaries():
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))
    end = CLOSED_MINUTE + timedelta(minutes=1)
    collector._covered_since_wall = (end - timedelta(microseconds=1)).timestamp()
    partial = collector.read("BTCUSDT", NOW)
    assert partial.coverage_start == end - timedelta(microseconds=1)
    assert partial.coverage_end == end
    assert partial.closed_minute_start is None
    assert partial.reception_status is ReceptionStatus.CONNECTED
    collector._covered_since_wall = CLOSED_MINUTE.timestamp()
    assert collector.read("BTCUSDT", NOW).reception_status is ReceptionStatus.NO_EVENT
    # Keep this new connection fixed while advancing only the query clock.
    collector._covered_since_wall = (end + timedelta(seconds=10)).timestamp()
    intermediate = collector.read("BTCUSDT", end + timedelta(minutes=1))
    assert intermediate.reception_status is ReceptionStatus.CONNECTED
    assert intermediate.closed_minute_start is None
    assert intermediate.coverage_start == end + timedelta(seconds=10)
    assert intermediate.coverage_end == end + timedelta(minutes=1)
    assert collector.read("BTCUSDT", end + timedelta(minutes=2)).reception_status is ReceptionStatus.NO_EVENT


def test_force_order_future_receipt_cannot_be_backdated_to_capture(force_order_clock):
    import json
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT", "ETHUSDT"))
    collector._covered_since_wall = CLOSED_MINUTE.timestamp() - 5
    force_order_clock[0] = NOW + timedelta(seconds=1)
    collector._ingest(json.dumps({"e": "forceOrder", "E": MINUTE_MS + 5000, "o": {
        "s": "BTCUSDT", "S": "SELL", "l": "60", "ap": "100000", "T": MINUTE_MS + 5000,
    }}))
    before = collector.read("BTCUSDT", NOW)
    assert before.closed_minute_start is None
    assert before.closed_long_liq_notional == 0.0
    assert before.last_received_at is None
    assert before.coverage_start is before.coverage_end is None
    assert before.reception_status is ReceptionStatus.MISSING
    assert not classify_liquidation_cascade(
        before, candles_1m=(_bar(),), atr_15m=1.0, captured_at=NOW,
    ).usable
    assert collector.read("ETHUSDT", NOW).reception_status is ReceptionStatus.NO_EVENT
    # Inclusive receipt boundary: the same real event becomes usable once known.
    after = collector.read("BTCUSDT", force_order_clock[0])
    assert after.closed_long_liq_notional == 6_000_000.0
    assert after.last_received_at == force_order_clock[0]
    assert after.reception_status is ReceptionStatus.DELIVERED


@pytest.mark.parametrize("quantity", [2, 60])
def test_force_order_late_event_without_coverage_keeps_snapshot_proxy(
    force_order_clock, quantity,
):
    import json
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (NOW - timedelta(seconds=3)).timestamp()
    collector._ingest(json.dumps({"e": "forceOrder", "E": MINUTE_MS + 5000, "o": {
        "s": "BTCUSDT", "S": "SELL", "l": str(quantity), "ap": "100000", "T": MINUTE_MS + 5000,
    }}))
    read = collector.read("BTCUSDT", NOW)
    assert read.coverage_start is read.coverage_end is None
    assert read.closed_minute_start == CLOSED_MINUTE
    assert read.closed_long_liq_notional == quantity * 100000
    assert read.reception_status is ReceptionStatus.CONNECTED
    fact = classify_liquidation_cascade(
        read, candles_1m=(_bar(),), atr_15m=1.0, captured_at=NOW,
    )
    assert not fact.usable and not fact.active
    assert fact.reason == "feed_gap(minute_partially_observed)"


def test_open_minute_receipt_does_not_hide_known_closed_minute(force_order_clock):
    import json
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = CLOSED_MINUTE.timestamp() - 5
    for receipt, event_ms in ((NOW, MINUTE_MS + 5000), (NOW + timedelta(seconds=1), MINUTE_MS + 65000)):
        force_order_clock[0] = receipt
        collector._ingest(json.dumps({"e": "forceOrder", "E": event_ms, "o": {
            "s": "BTCUSDT", "S": "SELL", "l": "60", "ap": "100000", "T": event_ms,
        }}))
    read = collector.read("BTCUSDT", NOW)
    assert read.closed_long_liq_notional == 6_000_000
    assert read.last_received_at == NOW
    assert read.reception_status is ReceptionStatus.DELIVERED


@pytest.mark.parametrize("history_case", ["evicted", "late_missing_bucket"])
def test_unretained_force_order_events_cannot_become_measured_quiet(force_order_clock, history_case):
    import json
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))
    collector._covered_since_wall = (CLOSED_MINUTE - timedelta(hours=1)).timestamp()
    if history_case == "evicted":
        minutes = [CLOSED_MINUTE + timedelta(minutes=i - 34) for i in range(35)]
        cutoff = minutes[0] + timedelta(minutes=1)
    else:
        minutes = [CLOSED_MINUTE - timedelta(minutes=1), CLOSED_MINUTE + timedelta(minutes=1), CLOSED_MINUTE]
        cutoff = NOW
    for minute in minutes:
        force_order_clock[0] = max(NOW, minute + timedelta(seconds=20))
        collector._ingest(json.dumps({"e": "forceOrder", "E": int(minute.timestamp() * 1000) + 5000, "o": {
            "s": "BTCUSDT", "S": "SELL", "l": "60", "ap": "100000",
            "T": int(minute.timestamp() * 1000) + 5000,
        }}))
    read = collector.read("BTCUSDT", cutoff)
    if history_case == "evicted":
        assert read.reception_status is ReceptionStatus.MISSING
        assert read.closed_minute_start is None
        assert not classify_liquidation_cascade(
            read, candles_1m=(), atr_15m=None, captured_at=cutoff,
        ).usable
    else:
        # A first late print inside retained history must actually be folded.
        assert read.reception_status is ReceptionStatus.DELIVERED
        assert read.closed_minute_start == CLOSED_MINUTE
        assert read.closed_long_liq_notional == 6_000_000
        assert classify_liquidation_cascade(
            read, candles_1m=(_bar(),), atr_15m=1.0, captured_at=cutoff,
        ).active


def test_partial_dominance_is_not_proved_by_a_notional_lower_bound():
    from dataclasses import replace

    partial = replace(_read(), reception_status=ReceptionStatus.CONNECTED,
                      coverage_start=CLOSED_MINUTE + timedelta(seconds=30))
    missing_opposite_side = replace(_read(), closed_short_liq_notional=7_000_000.0)
    assert not classify_liquidation_cascade(
        partial, candles_1m=(_bar(close=99),), atr_15m=1.0, captured_at=NOW,
    ).usable
    # The unobserved opposite-side volume reverses which wick must retrace.
    full = classify_liquidation_cascade(
        missing_opposite_side, candles_1m=(_bar(close=99),), atr_15m=1.0, captured_at=NOW,
    )
    assert not full.active


def test_cascade_rejects_future_read_before_quiet_shortcut():
    from dataclasses import replace

    future = replace(_read(long_liq=0.0), reception_status=ReceptionStatus.NO_EVENT)
    fact = classify_liquidation_cascade(
        future, candles_1m=(), atr_15m=None, captured_at=NOW - timedelta(seconds=1),
    )
    assert not fact.usable and not fact.active
    assert fact.reason == "feed_future(read_after_capture)"
    assert fact.coverage_start is fact.coverage_end is fact.last_received_at is fact.available_at is None


@pytest.mark.parametrize("field", ["coverage_start", "coverage_end", "last_received_at"])
def test_force_order_read_rejects_metadata_after_cutoff(field):
    from dataclasses import replace

    with pytest.raises(ValueError, match="cannot follow as_of"):
        replace(_read(), **{field: NOW + timedelta(seconds=1)})


def test_collector_ingest_filters_symbols_and_survives_malformed_frames() -> None:
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

    collector = ForceOrderCollector(("BTCUSDT",))
    import json as _json

    collector._ingest(_json.dumps({"o": {"s": "ETHUSDT", "S": "SELL", "l": "1", "ap": "100", "T": MINUTE_MS}}))
    collector._ingest("not-json")
    collector._ingest(_json.dumps({"no_o": True}))
    assert collector._buckets == {}


def test_collector_restarts_after_stop(monkeypatch) -> None:
    # grok S2 lock: a stopped collector must be restartable (a worker-group stop/start cycle must
    # not leave the cascade permanently blind). Replace the loop before starting
    # any thread so this lifecycle test cannot open a real websocket.
    from auto_trade.market_data.sources.binance_ws import ForceOrderCollector
    from threading import Event

    collector = ForceOrderCollector(("BTCUSDT",))
    entered = Event()
    observed = []

    async def local_loop():
        observed.append(collector._stop.is_set())
        entered.set()

    monkeypatch.setattr(collector, "_loop", local_loop)
    collector._stop.set()
    collector.stop()
    assert collector._thread is None
    threads = []
    for _ in range(2):
        entered.clear()
        collector.start()
        try:
            threads.append(collector._thread)
            assert entered.wait(2)
        finally:
            collector.stop()
        assert collector._thread is None
    assert threads[0] is not threads[1]
    assert observed == [False, False]


@pytest.mark.parametrize("termination", ["stream_error", "normal_end", "task_cancel"])
def test_actual_loop_closes_coverage_before_socket_cleanup_and_backoff(monkeypatch, termination):
    import asyncio
    import socket
    import sys
    from types import SimpleNamespace
    from auto_trade.market_data.sources import binance_ws

    async def exercise():
        clock = [CLOSED_MINUTE - timedelta(minutes=1)]
        checks = []
        connections = []
        collector = None
        loop_task = None

        def record(stage, expected):
            read = collector.read("BTCUSDT", clock[0])
            fact = classify_liquidation_cascade(
                read, candles_1m=(), atr_15m=None, captured_at=clock[0],
            )
            checks.append((stage, expected, read, fact))

        class Connection:
            async def __aenter__(self):
                self.epoch = len(connections)
                if self.epoch == 2:
                    clock[0] = CLOSED_MINUTE + timedelta(minutes=1, seconds=10)
                return self

            def __aiter__(self):
                return self

            async def __anext__(self):
                assert collector._buckets == {}  # each actual connect clears raw and dedup state together
                if self.epoch == 2:
                    clock[0] = CLOSED_MINUTE + timedelta(minutes=2)
                    record("reconnected_partial", ReceptionStatus.CONNECTED)
                    clock[0] = CLOSED_MINUTE + timedelta(minutes=3)
                    record("reconnected_full", ReceptionStatus.NO_EVENT)
                    collector.request_stop()
                    raise StopAsyncIteration
                clock[0] = CLOSED_MINUTE + timedelta(microseconds=100000)
                record("connected_full", ReceptionStatus.NO_EVENT)
                clock[0] = CLOSED_MINUTE + timedelta(seconds=59.8)
                collector._ingest(_snapshot_body())
                collector._ingest(_snapshot_body())
                retained = collector._buckets["BTCUSDT"][0].snapshots
                assert len(retained) == 1 and retained[0].duplicate_count == 1
                if termination == "normal_end":
                    raise StopAsyncIteration
                if termination == "task_cancel":
                    asyncio.current_task().cancel()
                    await asyncio.sleep(0)
                    raise AssertionError("iterator cancellation was swallowed")
                raise ConnectionError("fixture: ended before the minute closed")

            async def __aexit__(self, exc_type, exc, tb):
                clock[0] = max(clock[0], CLOSED_MINUTE + timedelta(minutes=1, seconds=0.2))
                record("before_socket_cleanup", ReceptionStatus.DISCONNECTED)
                await asyncio.sleep(0)
                record("during_socket_cleanup", ReceptionStatus.DISCONNECTED)
                return False

            async def close(self):
                raise AssertionError("terminated iterator must cancel the stop watcher")

        def connect(*args, **kwargs):
            connections.append((args, kwargs))
            assert len(connections) <= 2
            return Connection()

        async def controlled_sleep(seconds):
            if asyncio.current_task() is not loop_task:
                await asyncio.Future()  # inert stop watcher, cancelled by actual inner finally
                return
            assert seconds == binance_ws._WATCH_INTERVAL_SECONDS
            record("before_backoff", ReceptionStatus.DISCONNECTED)
            await asyncio.sleep(0)

        def prohibited(*args, **kwargs):
            raise AssertionError("a fake-loop test must not connect a socket")

        # Replace the factory before construction; never call collector.start().
        monkeypatch.setitem(sys.modules, "websockets", SimpleNamespace(connect=connect))
        monkeypatch.setattr(socket.socket, "connect", prohibited)
        monkeypatch.setattr(binance_ws, "time", SimpleNamespace(time=lambda: clock[0].timestamp()))
        class ReceiptClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0].astimezone(tz or timezone.utc)
        monkeypatch.setattr(binance_ws, "datetime", ReceiptClock)
        monkeypatch.setattr(binance_ws, "asyncio", SimpleNamespace(
            ensure_future=asyncio.ensure_future, sleep=controlled_sleep,
        ))
        collector = binance_ws.ForceOrderCollector(("BTCUSDT",))
        record("cold_start", ReceptionStatus.DISCONNECTED)
        loop_task = asyncio.create_task(collector._loop())
        if termination == "task_cancel":
            with pytest.raises(asyncio.CancelledError):
                await loop_task
        else:
            await loop_task
        record("after_loop", ReceptionStatus.DISCONNECTED)
        assert collector._thread is None
        assert len(connections) == (1 if termination == "task_cancel" else 2)
        for stage, expected, read, fact in checks:
            assert read.reception_status is expected, stage
            if expected is ReceptionStatus.DISCONNECTED:
                assert not read.connected and not fact.usable, stage
                assert read.coverage_start is read.coverage_end is None, stage
            elif expected is ReceptionStatus.NO_EVENT:
                assert read.connected and fact.usable and not fact.active, stage
            else:
                assert read.connected and not fact.usable, stage
                assert read.closed_minute_start is None, stage
        stages = [stage for stage, *_ in checks]
        assert ("before_backoff" in stages) is (termination == "stream_error")
        assert ("reconnected_partial" in stages) is (termination != "task_cancel")

    asyncio.run(exercise())
