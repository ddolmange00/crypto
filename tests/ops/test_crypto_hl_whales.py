"""Aggregation and throttle for scripts/ops/crypto_hl_whales.py (no network)."""
import importlib.util
import json
from pathlib import Path
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ops/crypto_hl_whales.py"
SPEC = importlib.util.spec_from_file_location("crypto_hl_whales", SCRIPT)
hl = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = hl
SPEC.loader.exec_module(hl)

A = "0x" + "a" * 39 + "1"
B = "0x" + "b" * 39 + "2"


def pos(coin, szi, value, entry, lev=5, upnl=0, liq=None):
    return {"position": {"coin": coin, "szi": str(szi), "positionValue": str(value), "entryPx": str(entry), "markPx": None,
                         "unrealizedPnl": str(upnl), "liquidationPx": None if liq is None else str(liq), "leverage": {"type": "cross", "value": lev}}}


def state(addr, positions):
    payload = {"marginSummary": {"accountValue": "1000000"}, "assetPositions": positions}
    return hl.parse_clearinghouse_state(payload, wallet_id=addr, entity_id=addr, address=addr, dex="")


@pytest.fixture
def states():
    return [
        state(A, [pos("BTC", 2, 200_000, 90_000, lev=10, upnl=20_000, liq=50_000), pos("ETH", -10, 40_000, 4_200), pos("HYPE", 1000, 999_999, 40), pos("SOL", 0, 0, 0)]),
        state(B, [pos("BTC", 1, 100_000, 99_000), pos("BTC", -0.5, 50_000, 101_000)]),
    ]


def test_per_symbol(states):
    ps = hl.compute_per_symbol(states)
    assert set(ps) == {"BTC", "ETH", "SOL", "XRP", "BNB"}
    btc = ps["BTC"]
    assert btc["long_usd"] == 300_000 and btc["short_usd"] == 50_000 and btc["net_usd"] == 250_000
    assert btc["n_long"] == 2 and btc["n_short"] == 1
    assert btc["avg_entry_long"] == pytest.approx((2 * 90_000 + 1 * 99_000) / 3)
    assert btc["avg_entry_short"] == pytest.approx(101_000)
    assert btc["top1_share"] == pytest.approx(200_000 / 350_000, abs=1e-4)
    assert ps["ETH"]["short_usd"] == 40_000 and ps["ETH"]["n_long"] == 0 and ps["ETH"]["avg_entry_long"] is None
    assert ps["SOL"] == {"long_usd": 0.0, "short_usd": 0.0, "n_long": 0, "n_short": 0, "avg_entry_long": None, "avg_entry_short": None, "net_usd": 0.0, "top1_share": None}


def test_top_and_privacy(states):
    feed = hl.build_feed(states, 1_700_000_000, n_attempted=3)
    top = feed["top"]
    assert [r["size_usd"] for r in top] == [200_000, 100_000, 50_000, 40_000]  # HYPE dropped, sorted by size
    assert top[0] == {"addr_short": "0xaaaa…aaa1", "coin": "BTC", "side": "long", "size_usd": 200_000, "entry": 90_000, "lev": 10,
                      "upnl_usd": 20_000, "liq_px": 50_000}
    assert feed["n_wallets"] == 2
    text = json.dumps(feed)
    assert A not in text and B not in text


def test_select_wallets_drops_market_makers_and_inactive():
    rows = [["0x1", 60e6, 37e9, 8e9],   # turnover ~600× → market maker
            ["0x2", 5e6, 50e6, 1e6],
            ["0x3", 9e6, 1e6, 0.0],      # month volume below activity floor
            ["0x4", 2e6, 10e6, 1e6],
            ["0x5", 0.5e6, 10e6, 1e6]]   # below whale size
    assert hl.select_wallets(rows, 40) == ["0x2", "0x4"]
    assert hl.select_wallets(rows, 1) == ["0x2"]


def test_throttle(tmp_path):
    f = tmp_path / "hl_whales.json"
    assert not hl.is_feed_fresh(f, 1000.0)
    f.write_text(json.dumps({"at": 1000}), encoding="utf-8")
    assert hl.is_feed_fresh(f, 1000.0 + 14 * 60)
    assert not hl.is_feed_fresh(f, 1000.0 + 16 * 60)
