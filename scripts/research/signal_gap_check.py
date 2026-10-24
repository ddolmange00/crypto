"""Desk signal catalog on the untouched gap window (2026-10-24, pre-registered).

The catalog (signal_catalog.py) kept signals positive in 2022-08..2023-12, 2024-01..2025-03-26 and
2026-05-15..10-19 — it never looked at 2025-04-01..2026-05-15. The 10-22 forward audit already ran
`signal_mgmt.py` on that gap (MGMT_IDS = 6 strong + 3 short, MGMT_TP3_ONLY=1 ->
data/research_v3/edge_scan/signal_mgmt_gap.parquet) but only reported it pooled inside the ASIG
sleeve (-0.055R, z=0). This prints each signal alone, with the catalog's own stop rule (cross = ATR2,
others = BASE) and 3R exit, next to its catalog windows. No sizing, no TIDE, no z.

Pre-registered reading (fixed before running): a signal "holds" on the gap when n >= 10 and mean net
R > 0. Signals with n < 10 are "unjudged", not "holds".

Usage: py -3.12 scripts/research/signal_gap_check.py
"""
import json
import math
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

GAP_FILE = os.path.join(E.OUT, "signal_mgmt_gap.parquet")
CATALOG = os.path.join(E.ROOT, "data", "research_v3", "signal_catalog.json")


def stats(x: np.ndarray) -> tuple[int, float, float, float]:
    x = x[np.isfinite(x)]
    n = len(x)
    if n == 0:
        return 0, math.nan, math.nan, math.nan
    sd = x.std(ddof=1) if n > 1 else 0.0
    t = x.mean() / (sd / math.sqrt(n)) if sd > 0 else math.nan
    return n, float((x > 0).mean()), float(x.mean()), float(t)


def main() -> None:
    if not os.path.exists(GAP_FILE):
        sys.exit(f"missing {GAP_FILE} — run the 10-22 gap step first: EDGE_START=2025-04-01 EDGE_END=2026-05-15 "
                 "EDGE_TAG=_gap MGMT_IDS=<ids> MGMT_TP3_ONLY=1 py -3.12 scripts/research/signal_mgmt.py")
    gap = pl.read_parquet(GAP_FILE)
    cat = {s["id"]: s for s in json.load(open(CATALOG, encoding="utf-8"))["signals"]}
    print(f"gap trades {gap.height} | ids {gap['id'].n_unique()} | modes {gap['mode'].unique().to_list()}")
    rows = []
    for sid, g in gap.group_by("id"):
        sid = sid[0] if isinstance(sid, tuple) else sid
        stop = "ATR2" if "골든데드크로스" in sid else "BASE"
        sub = g.filter((pl.col("stop") == stop) & (pl.col("mode") == "TP3"))
        n, win, r, t = stats(sub["first"].to_numpy().astype(float))
        c = cat.get(sid, {}).get("stats", {})
        verdict = "unjudged" if n < 10 else ("holds" if r > 0 else "fails")
        rows.append(dict(id=sid, name=cat.get(sid, {}).get("name", "?"), stop=stop,
                         cat_front=c.get("앞", {}).get("r"), cat_back=c.get("뒤", {}).get("r"), cat_2026=c.get("2026", {}).get("r"),
                         gap_n=n, gap_win=win, gap_r=r, gap_t=t, verdict=verdict))
    df = pl.DataFrame(rows).sort("gap_r", descending=True, nulls_last=True)
    with pl.Config(tbl_rows=-1, tbl_cols=-1, tbl_width_chars=220, fmt_str_lengths=40, float_precision=3):
        print(df)
    held = df.filter(pl.col("verdict") == "holds").height
    judged = df.filter(pl.col("verdict") != "unjudged").height
    print(f"\nholds {held} / judged {judged} (n>=10). Gap = 2025-04-01..2026-05-15, never used to pick these signals.")


if __name__ == "__main__":
    main()
