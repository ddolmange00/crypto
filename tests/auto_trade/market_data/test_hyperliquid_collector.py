from __future__ import annotations

import json
from datetime import datetime, timezone

from auto_trade.storage.hyperliquid_observations import (
    SqliteHyperliquidObservationStore,
)
from auto_trade.market_data.hyperliquid_collector import HyperliquidCohortCollector
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.market_data.sources.hyperliquid_source import WalletSelectionPolicy


NOW = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
ADDRESS = "0x" + "12" * 20


def _response(payload, status=200):
    return TransportResponse(status, json.dumps(payload), (), NOW, 1.0)


class _Transport:
    def fetch_leaderboard(self):
        return _response(
            {
                "leaderboardRows": [
                    {
                        "ethAddress": ADDRESS,
                        "accountValue": "1000000",
                        "displayName": "not verified",
                        "windowPerformances": [
                            ["week", {"pnl": "1", "roi": "0.1", "vlm": "8000000"}],
                            ["month", {"pnl": "2", "roi": "0.2", "vlm": "12000000"}],
                            ["allTime", {"pnl": "3", "roi": "0.3", "vlm": "50000000"}],
                        ],
                    }
                ]
            }
        )

    def fetch_info(self, request):
        coin = "BTC" if request.params["dex"] == "" else "xyz:SMSN"
        return _response(
            {
                "marginSummary": {"accountValue": "1000000"},
                "assetPositions": [
                    {
                        "position": {
                            "coin": coin,
                            "szi": "1",
                            "positionValue": "100000",
                            "markPx": "100000",
                        }
                    }
                ],
            }
        )


def test_capture_persists_crypto_and_hip3_consensus(tmp_path) -> None:
    store = SqliteHyperliquidObservationStore(tmp_path / "hl.sqlite3")
    ticks = iter([5.0, 8.5])
    collector = HyperliquidCohortCollector(
        _Transport(),
        store,
        policy=WalletSelectionPolicy(max_candidates=1),
        clock=lambda: NOW,
        monotonic=lambda: next(ticks),
    )

    result = collector.capture()
    rows = store.latest_consensus_as_of(NOW)
    assert result.attempted_wallets == 1
    assert result.successful_wallets == 1
    assert result.capture_span_seconds == 3.5
    assert {row.asset for row in rows} == {"BTC", "xyz:SMSN"}
