from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.hyperliquid_observations import (
    HyperliquidCaptureReceipt,
    SqliteHyperliquidObservationStore,
)
from auto_trade.market_data.sources.hyperliquid_source import (
    WalletCandidate,
    aggregate_consensus,
    parse_clearinghouse_state,
)

ADDRESS = "0x" + "12" * 20


def _state(wallet_id=ADDRESS):
    return parse_clearinghouse_state(
        {
            "marginSummary": {"accountValue": "1000000"},
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "2",
                        "positionValue": "120000",
                        "markPx": "60000",
                    }
                }
            ],
        },
        wallet_id=wallet_id,
        entity_id=wallet_id,
        address=ADDRESS,
        dex="",
    )


def _member(address=ADDRESS):
    return WalletCandidate(
        address=address,
        leaderboard_alias=None,
        account_value=1_000_000,
        all_time_pnl=500_000,
        all_time_roi=0.5,
        all_time_volume=50_000_000,
        month_pnl=100_000,
        month_roi=0.1,
        month_volume=12_000_000,
        week_pnl=20_000,
        week_roi=0.02,
        week_volume=8_000_000,
        month_turnover=12,
        positive_windows=3,
        selection_score=1,
        cohorts=("proven_trader", "whale"),
    )


def test_capture_is_atomic_idempotent_and_pit_readable(tmp_path) -> None:
    store = SqliteHyperliquidObservationStore(tmp_path / "hl.sqlite3")
    now = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
    state = _state()
    kwargs = dict(
        capture_id="capture-1",
        captured_at=now,
        cohort_digest="a" * 64,
        attempted_wallets=1,
        capture_span_seconds=3.5,
        receipts=[HyperliquidCaptureReceipt("capture-1", ADDRESS, True)],
        members=[_member()],
        states=[state],
        consensus=aggregate_consensus([state]),
    )

    assert store.record_capture(**kwargs) is True
    assert store.record_capture(**kwargs) is False
    assert store.latest_consensus_as_of(now - timedelta(seconds=1)) == []
    rows = store.latest_consensus_as_of(now)
    assert len(rows) == 1
    assert rows[0].asset == "BTC"
    assert rows[0].successful_wallets == 1
    assert rows[0].capture_span_seconds == 3.5
    assert rows[0].payload["long_notional"] == 120000.0


def test_partial_failure_is_preserved_in_coverage(tmp_path) -> None:
    store = SqliteHyperliquidObservationStore(tmp_path / "hl.sqlite3")
    now = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
    state = _state()
    store.record_capture(
        capture_id="capture-partial",
        captured_at=now,
        cohort_digest="b" * 64,
        attempted_wallets=2,
        capture_span_seconds=9,
        receipts=[
            HyperliquidCaptureReceipt("capture-partial", ADDRESS, True),
            HyperliquidCaptureReceipt(
                "capture-partial", "0x" + "34" * 20, False, "HTTP_429"
            ),
        ],
        members=[_member(), _member("0x" + "34" * 20)],
        states=[state],
        consensus=aggregate_consensus([state]),
    )
    row = store.latest_consensus_as_of(now)[0]
    assert row.attempted_wallets == 2
    assert row.successful_wallets == 1


def test_receipt_state_mismatch_fails_before_any_write(tmp_path) -> None:
    store = SqliteHyperliquidObservationStore(tmp_path / "hl.sqlite3")
    now = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        store.record_capture(
            capture_id="bad",
            captured_at=now,
            cohort_digest="c" * 64,
            attempted_wallets=1,
            capture_span_seconds=1,
            receipts=[HyperliquidCaptureReceipt("bad", "wallet1", False, "BAD")],
            members=[_member()],
            states=[_state()],
            consensus=[],
        )
    assert store.latest_consensus_as_of(now) == []
