"""Build Kraken manifest + inventory + comparison (read-only sources).

Reads:  research/lab/Kraken_OHLCVT.zip (read-only, never modified)
        data/auto_trade_runtime/candle_history.sqlite3 (mode=ro)
Writes: research/lab/strategy_campaign_bt/data/kraken/*.json (new files only)

No strategy, no tuning, no backtest. Run from repo root:
  .venv-win/Scripts/python.exe scripts/research/kraken_build_manifest.py
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from research.lab.strategy_campaign_bt.data import kraken_archive as ka  # noqa: E402
from research.lab.strategy_campaign_bt.data import kraken_compare as kc  # noqa: E402
from research.lab.strategy_campaign_bt.data import kraken_dataset as kd  # noqa: E402
from research.lab.strategy_campaign_bt.data import kraken_inventory as ki  # noqa: E402
from research.lab.strategy_campaign_bt.data import kraken_resample as kr  # noqa: E402

OUT_DIR = (ROOT / "research" / "lab" / "strategy_campaign_bt" / "data" / "kraken")
STORE = ROOT / "data" / "auto_trade_runtime" / "candle_history.sqlite3"

ASSETS = ("BTC", "ETH", "XRP", "SOL")
QUOTE_PRIORITY = ("USD", "USDT")  # canonical USD first, USDT second
STORE_SYMBOL = {"BTC": "BTCUSDT", "ETH": "ETHUSDT",
                "XRP": "XRPUSDT", "SOL": "SOLUSDT"}


def _pair_for(asset: str, quote: str) -> str:
    base = {"BTC": "XBT", "ETH": "ETH", "XRP": "XRP", "SOL": "SOL"}[asset]
    return f"{base}{quote}"


def _iso(ts: int | None) -> str | None:
    if ts is None:
        return None
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    archive = ka.ARCHIVE_PATH
    print(f"archive: {archive} ({archive.stat().st_size} bytes)", flush=True)

    print("hashing archive (read-only)…", flush=True)
    archive_sha = ka.calculate_archive_sha256(archive)
    stat = ka.archive_stat(archive)
    print(f"archive_sha256={archive_sha}", flush=True)

    members = ka.list_data_members(archive)
    listing_hash = ka.calculate_listing_hash(members)
    by_name = {m.arcname: m for m in members}
    print(f"members={len(members)} listing_hash={listing_hash[:16]}…", flush=True)

    acquisition = ka.build_acquisition_metadata(
        archive_sha, stat.size_bytes, listing_hash, len(members))

    inventory: dict[str, dict] = {}
    identities: list[dict] = []
    for asset in ASSETS:
        for quote in QUOTE_PRIORITY:
            pair = _pair_for(asset, quote)
            for tf in ka.NATIVE_TF_MINUTES:
                arcname = f"master_q4/{pair}_{tf}.csv"
                if arcname not in by_name:
                    inventory[f"{pair}_{tf}"] = {"absent": True}
                    continue
                print(f"inventory {arcname}…", flush=True)
                res = ki.inventory_member(arcname, tf, path=archive)
                entry = ki.summarize(res)
                entry.update({"first_iso": _iso(res.first_ts),
                              "last_iso": _iso(res.last_ts),
                              "member_sha256": res.byte_sha256,
                              "arcname": arcname})
                inventory[f"{pair}_{tf}"] = entry
                if res.first_ts is not None:
                    identities.append(json.loads(kd.build_identity(
                        pair=pair, timeframe_minutes=tf,
                        timeframe_kind="native",
                        base_timeframe_minutes=None,
                        valid_from=res.first_ts, valid_to=res.last_ts,
                        rows=res.rows, gaps=res.missing_bars or 0,
                        source_hash=archive_sha,
                        output_hash=res.byte_sha256 or "",
                        output_hash_scope="member_bytes").canonical()))

    # Resampled-TF identities (deterministic builders, materialized on demand).
    for asset in ASSETS:
        pair = _pair_for(asset, "USD")
        base_key = f"{pair}_1"
        base = inventory.get(base_key, {})
        if not base or base.get("absent") or base.get("first_ts") is None:
            continue
        for tf in ka.RESAMPLED_TF_MINUTES:
            step = tf * 60
            first = (base["first_ts"] // step) * step
            last = (base["last_ts"] // step) * step
            expected = (last - first) // step + 1 if last >= first else 0
            identities.append(json.loads(kd.build_identity(
                pair=pair, timeframe_minutes=tf, timeframe_kind="resampled",
                base_timeframe_minutes=1, valid_from=first, valid_to=last,
                rows=expected, gaps=0, source_hash=archive_sha,
                output_hash="(materialize via kraken_resample "
                            f"{kr.TRANSFORM_VERSION} from {pair}_1)",
                output_hash_scope="canonical_rows").canonical()))

    manifest = {"acquisition": acquisition,
                "transform_version": kr.TRANSFORM_VERSION,
                "canonical_pairs": ka.CANONICAL_PAIRS,
                "note": ("native output_hash = raw member bytes; resampled "
                         "output_hash is fixed on materialization via the "
                         "pinned transform version"),
                "datasets": identities}
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2))
    (OUT_DIR / "inventory.json").write_text(json.dumps(inventory, indent=2))
    print(f"wrote {OUT_DIR / 'manifest.json'} + inventory.json", flush=True)

    comparison = build_comparison(inventory)
    (OUT_DIR / "comparison.json").write_text(json.dumps(comparison, indent=2))
    print(f"wrote {OUT_DIR / 'comparison.json'}", flush=True)
    print("archive untouched: "
          f"{ka.archive_stat(archive) == stat}", flush=True)


def build_comparison(inventory: dict[str, dict]) -> dict:
    out: dict[str, dict] = {"overlap": {}, "divergence_15m": {},
                            "note": ("kraken=spot vs store=perp/spot venue "
                                     "mix — reported only, never stitched")}
    con = sqlite3.connect(f"file:{STORE}?mode=ro", uri=True)
    store_meta = {(s, t): (n, mn, mx) for s, t, n, mn, mx in con.execute(
        "select symbol, tf, count(*), min(open_time_ms), max(open_time_ms)"
        " from candle_history_v1 group by symbol, tf")}
    for asset in ASSETS:
        sym = STORE_SYMBOL[asset]
        kraken_key = f"{_pair_for(asset, 'USD')}_15"
        k = inventory.get(kraken_key, {})
        s15 = store_meta.get((sym, "15m"))
        entry: dict = {"kraken_15m": {kk: k.get(kk) for kk in
                                      ("rows", "first_ts", "last_ts",
                                       "first_iso", "last_iso", "missing_bars",
                                       "duplicate_ts", "malformed_rows")},
                       "store_15m": None, "overlap": None}
        if s15 is not None:
            n, mn, mx = s15
            entry["store_15m"] = {"rows": n, "first_ts": mn // 1000,
                                  "last_ts": mx // 1000,
                                  "first_iso": _iso(mn // 1000),
                                  "last_iso": _iso(mx // 1000)}
            if k.get("first_ts") is not None:
                w = kc.calculate_overlap(k["first_ts"], k["last_ts"],
                                         mn // 1000, mx // 1000)
                entry["overlap"] = {"start_ts": w.start_ts, "end_ts": w.end_ts,
                                    "start_iso": _iso(w.start_ts),
                                    "end_iso": _iso(w.end_ts),
                                    "empty": w.empty}
        out["overlap"][asset] = entry
        # Divergence sample over the overlap on 15m closes (kraken USD spot
        # vs store USDT series — different quote AND venue; expect deviation).
        if entry["overlap"] and not entry["overlap"]["empty"]:
            out["divergence_15m"][asset] = sample_divergence(
                con, asset, sym, entry["overlap"])
    con.close()
    return out


def sample_divergence(con: sqlite3.Connection, asset: str, symbol: str,
                      overlap: dict) -> dict:
    start, end = overlap["start_ts"], overlap["end_ts"]
    store_rows = con.execute(
        "select open_time_ms, open, high, low, close, volume"
        " from candle_history_v1 where symbol=? and tf='15m'"
        " and open_time_ms between ? and ? order by open_time_ms",
        (symbol, start * 1000, end * 1000)).fetchall()
    store = {r[0] // 1000: kc.BarPoint(r[0] // 1000, r[1], r[2], r[3], r[4], r[5])
             for r in store_rows}
    pair = _pair_for(asset, "USD")
    kraken: dict[int, kc.BarPoint] = {}
    with zipfile.ZipFile(ka.ARCHIVE_PATH, "r") as zf:
        with zf.open(f"master_q4/{pair}_15.csv", "r") as f:
            for raw in f:
                try:
                    ts, o, h, low, c, v, _t = ki.parse_kraken_row(
                        raw.decode())
                except ValueError:
                    continue
                if start <= ts <= end:
                    kraken[ts] = kc.BarPoint(ts, o, h, low, c, v)
    # Venue/quote boundary first: cross-venue merge must refuse.
    try:
        kc.assert_no_stitch("kraken", "spot", "store", "mixed")
        stitch_refused = False
    except ValueError:
        stitch_refused = True
    div = kc.compare_bar_sets(kraken, store)
    return {"kraken_bars": len(kraken), "store_bars": len(store),
            "both": div.both, "kraken_only": div.kraken_only,
            "store_only": div.store_only,
            "close_abs_median": div.close_abs_median,
            "close_abs_p90": div.close_abs_p90,
            "close_abs_max": div.close_abs_max,
            "volume_abs_median": div.volume_abs_median,
            "volume_abs_max": div.volume_abs_max,
            "stitch_refused": stitch_refused}


if __name__ == "__main__":
    main()
