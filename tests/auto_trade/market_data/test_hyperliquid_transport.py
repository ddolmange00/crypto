from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from auto_trade.market_data.sources.hyperliquid_transport import (
    HyperliquidInfoRequest,
    HyperliquidPublicTransport,
)


class _Response:
    status = 200
    headers = {}

    def __init__(self, body: bytes = b"{}") -> None:
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, amount: int = -1) -> bytes:
        return self.body if amount < 0 else self.body[:amount]


def _clock():
    return datetime(2026, 8, 20, tzinfo=timezone.utc), 1.0


def test_info_transport_emits_only_pinned_public_post() -> None:
    seen = []

    def opener(request, timeout):
        seen.append((request, timeout))
        return _Response(b"[]")

    transport = HyperliquidPublicTransport(opener=opener, clock=_clock)
    response = transport.fetch_info(
        HyperliquidInfoRequest(
            "clearinghouseState",
            {"user": "0x" + "12" * 20, "dex": "xyz"},
        )
    )

    request, _timeout = seen[0]
    assert request.full_url == "https://api.hyperliquid.xyz/info"
    assert request.method == "POST"
    assert json.loads(request.data) == {
        "type": "clearinghouseState",
        "user": "0x" + "12" * 20,
        "dex": "xyz",
    }
    assert request.headers.get("Authorization") is None
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("info_type", "params"),
    [
        ("order", {}),
        ("exchange", {}),
        ("clearinghouseState", {"user": "0x" + "12" * 20, "nonce": 1}),
        ("portfolio", {"user": "bad"}),
        ("perpDexs", {"url": "https://evil.example"}),
    ],
)
def test_info_transport_rejects_trading_credentials_and_arbitrary_fields(
    info_type, params
) -> None:
    called = False

    def opener(_request, _timeout):
        nonlocal called
        called = True
        return _Response()

    transport = HyperliquidPublicTransport(opener=opener)
    with pytest.raises(ValueError):
        transport.fetch_info(HyperliquidInfoRequest(info_type, params))
    assert called is False


def test_stats_transport_uses_exact_leaderboard_get() -> None:
    seen = []

    def opener(request, _timeout):
        seen.append(request)
        return _Response(b'{"leaderboardRows":[]}')

    response = HyperliquidPublicTransport(opener=opener).fetch_leaderboard()
    assert seen[0].method == "GET"
    assert seen[0].full_url == (
        "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
    )
    assert response.status_code == 200
