from __future__ import annotations

from datetime import datetime, timezone

from auto_trade.storage.hyperliquid_observations import (
    HyperliquidCaptureReceipt,
    SqliteHyperliquidObservationStore,
)
from auto_trade.market_data.sources.hyperliquid_source import (
    WalletCandidate,
    aggregate_consensus,
    parse_clearinghouse_state,
)
from dashboard.crypto_reader import _read_hyperliquid_cohort


ADDRESS = "0x" + "12" * 20


def test_dashboard_reads_membership_coverage_and_consensus(tmp_path, monkeypatch) -> None:
    path = tmp_path / "hyperliquid.sqlite3"
    monkeypatch.setenv("CRYPTO_V3_HYPERLIQUID_DB", str(path))
    captured = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
    member = WalletCandidate(
        address=ADDRESS,
        leaderboard_alias="not an identity",
        account_value=2_000_000,
        all_time_pnl=500_000,
        all_time_roi=0.5,
        all_time_volume=50_000_000,
        month_pnl=100_000,
        month_roi=0.1,
        month_volume=12_000_000,
        week_pnl=20_000,
        week_roi=0.02,
        week_volume=8_000_000,
        month_turnover=6,
        positive_windows=3,
        selection_score=1,
        cohorts=("proven_trader", "whale"),
    )
    state = parse_clearinghouse_state(
        {
            "marginSummary": {"accountValue": "2000000"},
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "1",
                        "positionValue": "60000",
                    }
                }
            ],
        },
        wallet_id=ADDRESS,
        entity_id=ADDRESS,
        address=ADDRESS,
        dex="",
    )
    SqliteHyperliquidObservationStore(path).record_capture(
        capture_id="capture-1",
        captured_at=captured,
        cohort_digest="a" * 64,
        attempted_wallets=1,
        capture_span_seconds=2,
        receipts=[HyperliquidCaptureReceipt("capture-1", ADDRESS, True)],
        members=[member],
        states=[state],
        consensus=aggregate_consensus([state]),
    )

    result = _read_hyperliquid_cohort(captured)

    assert result["status"] == "OBSERVED"
    assert result["coverage_ratio"] == 1.0
    assert result["cohort_counts"] == {"proven_trader": 1, "whale": 1}
    assert result["members"][0]["address"] == ADDRESS
    assert "leaderboard_alias" not in result["members"][0]
    assert result["rows"][0]["asset"] == "BTC"


def test_dashboard_is_honestly_empty_before_first_capture(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CRYPTO_V3_HYPERLIQUID_DB", str(tmp_path / "missing.sqlite3"))

    result = _read_hyperliquid_cohort()

    assert result["status"] == "EMPTY"
    assert result["rows"] == []
    assert result["reason"]
