"""Pure ring/sum logic of the desk liquidation relay (no network, no files)."""
import importlib.util
from pathlib import Path
import sys

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ops/crypto_liq_relay.py"
SPEC = importlib.util.spec_from_file_location("crypto_liq_relay", SCRIPT)
relay = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = relay
SPEC.loader.exec_module(relay)

H = 3600 * 1000
NOW = 1_792_520_000_000


def okx(ts, pos_side, side, px, sz):
    return {"ts": str(ts), "time": ts, "posSide": pos_side, "side": side, "bkPx": str(px), "sz": str(sz), "bkLoss": "0"}


def test_okx_side_and_notional_use_position_side_and_ct_val():
    long_liq = relay.parse_okx_detail(okx(NOW, "long", "sell", 80000, 2.5), 0.01)
    assert long_liq == [NOW, "long", 80000.0, 0.025, 2000.0]
    assert relay.parse_okx_detail(okx(NOW, "short", "buy", 2.0, 3), 100)[1] == "short"
    # no posSide (net mode): order side sell closes a long → long liquidated
    assert relay.parse_okx_detail(okx(NOW, "", "sell", 100, 1), 1)[1] == "long"
    assert relay.parse_okx_detail(okx(NOW, "", "buy", 100, 1), 1)[1] == "short"
    assert relay.parse_okx_detail({"ts": "x"}, 1) is None
    assert relay.parse_okx_detail(okx(NOW, "long", "sell", 0, 1), 1) is None


def test_merge_dedupes_and_prune_keeps_24h_and_count_cap():
    ring = [[NOW - 2 * H, "long", 1.0, 1.0, 1.0]]
    new = [[NOW - 2 * H, "long", 1.0, 1.0, 1.0], [NOW - H, "short", 2.0, 1.0, 2.0], [NOW - H, "short", 2.0, 1.0, 2.0]]
    assert relay.merge_prints(ring, new) == 1
    assert [p[0] for p in ring] == [NOW - 2 * H, NOW - H]
    old = [[NOW - 25 * H, "long", 1.0, 1.0, 1.0], [NOW - 24 * H, "long", 1.0, 1.0, 1.0], [NOW - 23 * H, "long", 1.0, 1.0, 1.0]]
    assert [p[0] for p in relay.prune(old + ring, NOW)] == [NOW - 23 * H, NOW - 2 * H, NOW - H]
    capped = relay.prune([[NOW - i * 1000, "long", 1.0, 1.0, 1.0] for i in range(50)], NOW, max_n=10)
    assert len(capped) == 10 and capped[-1][0] == NOW


def test_summarize_buckets_big_and_recent():
    prints = [
        [NOW - 30 * 60_000, "long", 1.0, 1.0, 150_000.0],  # h1 h4 h24, big
        [NOW - 2 * H, "short", 1.0, 1.0, 5_000.0],  # h4 h24
        [NOW - 10 * H, "long", 1.0, 1.0, 200_000.0],  # h24, big
        [NOW - 25 * H, "short", 1.0, 1.0, 999_999.0],  # outside 24h: ignored everywhere
    ]
    out = relay.summarize(sorted(prints), NOW)
    assert out["sums"]["h1"] == {"long": 150_000.0, "short": 0.0, "n": 1}
    assert out["sums"]["h4"] == {"long": 150_000.0, "short": 5_000.0, "n": 2}
    assert out["sums"]["h24"] == {"long": 350_000.0, "short": 5_000.0, "n": 3}
    assert [b["usd"] for b in out["big"]] == [150_000.0, 200_000.0]  # newest first
    assert out["recent"][0]["t"] == NOW - 30 * 60_000 and len(out["recent"]) == 3
    many = [[NOW - i * 1000, "short", 1.0, 1.0, 10.0] for i in range(100, 0, -1)]
    assert len(relay.summarize(many, NOW)["recent"]) == relay.RECENT_N
    feed = relay.build_feed("BTC", many, NOW, NOW - 24 * H)
    assert feed["source"] == "okx" and feed["s"] == "BTC" and set(feed["sums"]) == {"h1", "h4", "h24"}
