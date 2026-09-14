"""U4 청산 프린트 — WS fold 경로에서의 스테이징·검증 일치·버킷 불변·배수 회수.

The in-memory 1-minute buckets are enough to JUDGE a cascade and nothing at all to STUDY one: the
PRICE each liquidation printed at dies with the process. These tests lock the staging seam that
makes the prints durable without touching a single existing number.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.models import ForceOrderSnapshot, LiquidationPrint
from auto_trade.market_data.sources import binance_ws
from auto_trade.market_data.sources.binance_ws import ForceOrderCollector

BASE = datetime(2026, 9, 13, 12, 0, 0, tzinfo=timezone.utc)


def _event(
    *,
    side: str = "SELL",
    quantity: str = "3",
    price: str = "64000",
    offset_seconds: int = 10,
    symbol: str = "BTCUSDT",
    status: str = "FILLED",
) -> str:
    stamp = int((BASE - timedelta(seconds=offset_seconds)).timestamp() * 1000)
    return json.dumps(
        {
            "e": "forceOrder",
            "E": stamp,
            "o": {"s": symbol, "S": side, "l": quantity, "ap": price, "T": stamp, "X": status},
        }
    )


@pytest.fixture()
def collector(monkeypatch) -> ForceOrderCollector:
    class ReceiptClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return BASE.astimezone(tz or timezone.utc)

    monkeypatch.setattr(binance_ws, "datetime", ReceiptClock)
    instance = ForceOrderCollector(("BTCUSDT",))
    instance._covered_since_wall = (BASE - timedelta(minutes=5)).timestamp()
    return instance


def test_print_fields_and_proxy_fields_share_one_validator() -> None:
    snapshot = ForceOrderSnapshot(_event(quantity="3", price="64000"), BASE, BASE)
    symbol, side, trade_ms, price, quantity, status = snapshot.print_fields()
    proxy_symbol, proxy_side, proxy_ms, proxy = snapshot.proxy_fields()
    assert (symbol, side, trade_ms) == (proxy_symbol, proxy_side, proxy_ms)
    # The durable plane stores the two measured LEGS; the bucket sums their product.
    assert price * quantity == pytest.approx(float(proxy))
    assert status == "FILLED"


def test_a_body_that_fails_the_strict_parse_is_never_staged(collector) -> None:
    # ``ap`` of zero is not a measurable price: the same validator that refuses to let it
    # contribute notional must refuse to let it become a durable print.
    collector._ingest(_event(price="0"))
    assert collector.pending_prints("BTCUSDT") == ()


def test_a_valid_event_is_staged_with_its_measured_legs(collector) -> None:
    collector._ingest(_event(side="SELL", quantity="3", price="64000"))
    prints = collector.pending_prints("BTCUSDT")
    assert len(prints) == 1
    printed = prints[0]
    assert isinstance(printed, LiquidationPrint)
    assert printed.symbol == "BTCUSDT" and printed.side == "SELL"
    assert printed.price == 64000.0 and printed.quantity == 3.0
    assert printed.notional_usdt == pytest.approx(192000.0)
    assert printed.liquidated_side == "long"
    assert printed.received_at == BASE
    assert printed.order_status == "FILLED"


def test_a_peek_leaves_the_batch_until_it_is_released(collector) -> None:
    """A3 #5: the batch is the writer's only copy, so it leaves the queue on CONFIRMATION."""
    collector._ingest(_event())
    assert len(collector.pending_prints("BTCUSDT")) == 1
    # Peeking again still shows it — nothing has confirmed the durable write yet.
    assert len(collector.pending_prints("BTCUSDT")) == 1
    assert collector.release_prints("BTCUSDT", 1) == 1
    assert collector.pending_prints("BTCUSDT") == ()
    # Releasing more than is staged is not an error; it releases what exists.
    assert collector.release_prints("BTCUSDT", 5) == 0


def test_an_unconfigured_symbol_is_neither_folded_nor_staged(collector) -> None:
    collector._ingest(_event(symbol="ETHUSDT"))
    assert collector.pending_prints("BTCUSDT") == ()


def test_staging_does_not_change_the_bucket_arithmetic_the_classifier_reads(collector) -> None:
    collector._ingest(_event(side="SELL", quantity="3", price="100"))
    collector._ingest(_event(side="BUY", quantity="2", price="100", offset_seconds=11))
    read = collector.read("BTCUSDT", BASE)
    assert read.closed_long_liq_notional == 300
    assert read.closed_short_liq_notional == 200
    # Draining is a pure handoff: the classifier's input is identical afterwards.
    collector.release_prints("BTCUSDT", len(collector.pending_prints("BTCUSDT")))
    again = collector.read("BTCUSDT", BASE)
    assert again.closed_long_liq_notional == 300
    assert again.closed_short_liq_notional == 200


def test_a_redelivered_body_stages_once_per_fold_and_dedups_durably(collector) -> None:
    body = _event()
    collector._ingest(body)
    collector._ingest(body)
    prints = collector.pending_prints("BTCUSDT")
    # The fold collapses the duplicate body into one retained snapshot, so only one print is staged;
    # the store's UNIQUE(symbol, event_time_ms, side, price, quantity) is the durable backstop.
    assert len(prints) == 1
    assert len({(p.symbol, p.event_time_ms, p.side, p.price, p.quantity) for p in prints}) == 1


def test_the_pending_queue_is_bounded_and_counts_what_it_dropped(collector, monkeypatch) -> None:
    monkeypatch.setattr(binance_ws, "_PENDING_PRINT_LIMIT", 2)
    for index in range(5):
        collector._ingest(_event(quantity=str(index + 1), offset_seconds=10 + index))
    prints = collector.pending_prints("BTCUSDT")
    assert len(prints) == 2
    # A dropped print is missing EVIDENCE and is counted; it is never a silent absence.
    assert collector.dropped_print_count("BTCUSDT") == 3


def test_dropped_counter_is_zero_when_nothing_overflowed(collector) -> None:
    collector._ingest(_event())
    assert collector.dropped_print_count("BTCUSDT") == 0
