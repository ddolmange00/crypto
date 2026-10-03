"""Entry-accuracy diagnosis of a kernel standalone run (read only).

Reads `replay --stage kernel` campaign lines (card + trail fields) and the lake 1m bars, and
writes one row per filled campaign: entry average, opening stop E0, 1R price distance, T1_near
distance, MFE/MAE while held (R units), stop path (last stop vs entry), and what price did after
the exit (T1_near reached / entry revisited within the card horizon). Optionally joins the
scenario-stage card outcomes to compare triggered cards that filled against those that did not.

Usage: python scripts/research/entry_diag.py <run_dir> [--scenario <scenario.jsonl>] --out <parquet>
"""
from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

LAKE = Path("data/lake/binance_um")
US_MIN = 60_000_000
STF_US = {"H1": 3_600_000_000, "H4": 14_400_000_000}


def load_bars(symbol: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    q = f"""
        select epoch_us(open_time) as t, arg_max(high_e8, revision) as h, arg_max(low_e8, revision) as l
        from read_parquet('{LAKE / symbol / 'bars_1m'}/**/*.parquet', hive_partitioning=true)
        where year between 2021 and 2025
        group by 1 order by 1
    """
    df = duckdb.sql(q).fetchnumpy()
    return df["t"].astype(np.int64), df["h"].astype(np.float64), df["l"].astype(np.float64)


def read_campaigns(run_dir: Path) -> list[dict]:
    rows = []
    for path in sorted(glob.glob(str(run_dir / "run_*.jsonl"))):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if 'kernel_replay.campaign.v1"' in line:
                    rows.append(json.loads(line))
    return rows


def excursion(side: str, entry: float, r_px: float, hi: np.ndarray, lo: np.ndarray) -> tuple[float, float]:
    if hi.size == 0:
        return 0.0, 0.0
    if side == "LONG":
        return (hi.max() - entry) / r_px, (entry - lo.min()) / r_px
    return (entry - lo.min()) / r_px, (hi.max() - entry) / r_px


def first_touch(side: str, level: float, favourable: bool, hi: np.ndarray, lo: np.ndarray) -> bool:
    if hi.size == 0:
        return False
    up = (side == "LONG") == favourable
    return bool(hi.max() >= level) if up else bool(lo.min() <= level)


def build_row(c: dict, bars: tuple[np.ndarray, np.ndarray, np.ndarray]) -> dict | None:
    card, trail = c.get("card"), c.get("trail") or []
    if not c["filled"] or card is None:
        return None
    t, h, l = bars
    side = c["side"]
    entries = [e["payload"] for e in trail if e["kind"] == "FillObserved" and not e["payload"]["reduce"]]
    exits = [e["payload"] for e in trail if e["kind"] == "FillObserved" and e["payload"]["reduce"]]
    stops = [e["payload"]["realtime_stop_e8"] for e in trail if e["kind"].startswith("Protection")]
    qty = sum(p["qty_e8"] for p in entries)
    entry = sum(p["px_e8"] * p["qty_e8"] for p in entries) / qty
    e0, e_last = float(stops[0]), float(stops[-1])
    r_px = abs(entry - e0)
    exit_px = sum(p["px_e8"] * p["qty_e8"] for p in exits) / max(1, sum(p["qty_e8"] for p in exits))
    t1 = float(card["targets"]["t1_near"])
    sgn = 1.0 if side == "LONG" else -1.0
    opened, closed = c["opened_at_us"], c["closed_at_us"]
    held = (t >= opened - opened % US_MIN) & (t < closed)
    mfe, mae = excursion(side, entry, r_px, h[held], l[held])
    horizon = card["ttl_bars"] * STF_US[card["scenario_tf"]]
    after = (t >= closed) & (t < closed + horizon)
    geom = card["pinned_geometry"] or {}
    zone_lo, zone_hi = card["anchor_zone"]["lo"], card["anchor_zone"]["hi"]
    return {
        "symbol": c["symbol"], "campaign_id": c["campaign_id"], "card_id": card["card_id"], "side": side, "stf": c["stf"],
        "alignment": c["alignment"], "rank": c["rank"],
        "exit": c["exit"] if isinstance(c["exit"], str) else json.dumps(c["exit"], sort_keys=True),
        "kind": card["kind"], "variant": card["variant"], "role": card["structural_role"],
        "bias_source": card["map_bias_source"], "approach": card["approach_character"],
        "evidence_score": card["evidence_score_f64"], "net_room_r": card["net_room_r"] / 1e8,
        "n_support": len(card["supporting_evidence"]), "n_conflict": len(card["conflicting_evidence"]),
        "zone_w_a": (zone_hi - zone_lo) / geom["a_f64"] * 1e0 if geom.get("a_f64") else np.nan,
        "r_px_a": r_px / geom["a_f64"] if geom.get("a_f64") else np.nan,
        "stages": ",".join(c["stages_filled"] or []), "n_entries": len(entries),
        "opened_at_us": opened, "closed_at_us": closed, "hold_h": (closed - opened) / 3.6e9,
        "r_plan": (c["r_plan_e8"] or 0) / 1e8,
        "exit_r": sgn * (exit_px - entry) / r_px,
        "t1_r": sgn * (t1 - entry) / r_px,
        "mfe_r": mfe, "mae_r": mae,
        "stop_moved": e_last != e0, "last_stop_r": sgn * (e_last - entry) / r_px,
        "post_t1": first_touch(side, t1, True, h[after], l[after]),
        "post_entry": first_touch(side, entry, True, h[after], l[after]),
        # Control for post_t1: the level as far beyond the exit against the trade as T1_near is
        # beyond it in favour (a random walk reaches either at the same rate).
        "post_mirror": first_touch(side, exit_px - (t1 - exit_px), False, h[after], l[after]),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--scenario", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    campaigns = read_campaigns(args.run_dir)
    rows = []
    for symbol in sorted({c["symbol"] for c in campaigns}):
        bars = load_bars(symbol)
        rows += [r for c in campaigns if c["symbol"] == symbol if (r := build_row(c, bars))]
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_parquet(args.out)
    print(f"campaign rows {len(df)} -> {args.out}")
    if args.scenario:
        out = []
        with open(args.scenario, encoding="utf-8") as fh:
            for line in fh:
                if 'scenario_replay.outcome.v1"' in line:
                    out.append(json.loads(line))
        sc = pl.DataFrame(out, infer_schema_length=None)
        sc = sc.with_columns(filled=pl.col("card_id").is_in(df["card_id"].to_list()))
        sc.write_parquet(args.out.with_name(args.out.stem + "_cards.parquet"))
        print(f"card rows {len(sc)}")


if __name__ == "__main__":
    main()
