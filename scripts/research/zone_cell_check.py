"""Cross-symbol confirmation of the alt-scan survivors (2026-10-24, pre-registered).

The 4H zone scan on the research alts (DOGE/ADA/AVAX/LINK, first look) left 6 survivors, all
"support touched while the 4H trend is down -> trade the BREAK short". The cells were picked on the
alts; the core symbols (BTC/ETH/SOL/XRP) were scanned before only in aggregate and these cells were
not inspected there. Confirmation rule (fixed now): a cell is confirmed when on the CORE symbols its
4H break-short net R is > 0 in all three windows (DISC, VAL, GAP) with n >= 30 each.
Also prints the parent "support & against -> break" and the alt rows side by side.

Usage: py -3.12 scripts/research/zone_cell_check.py      (needs events_<SYM>_4h.parquet for core and alts)
"""
import os
import sys

os.environ.setdefault("ZS_SCALE", "4h")

import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zone_meta_label as M
import zone_signal_study as Z

CELLS = {
    "support&against (parent)": [],
    "support&against&d1_aligned": ["d1_aligned"],
    "support&against&confluence2": ["confluence2"],
    "support&against&fam_pivot": ["fam_pivot"],
    "support&against&vp_shelf": ["vp_shelf"],
    "support&against&late_capit": ["late_capit"],
    "support&against&climax": ["climax"],
}


def rows_for(df: pl.DataFrame, group: str) -> list[dict]:
    df = df.with_columns([pl.col(p).fill_null(False).cast(pl.Boolean) for p in Z.PREDICATES])
    out = []
    for name, extra in CELLS.items():
        mask = (pl.col("side") == 1) & pl.col("against")
        for p in extra:
            mask = mask & pl.col(p)
        for tp in (2, 3):
            for r in Z.cell_rows(df, name, mask, "break", tp):
                out.append({"group": group, **r})
    return out


def main() -> None:
    core, alt = M.load(M.CORE), M.load(M.ALT)
    res = pl.DataFrame(rows_for(core, "CORE") + rows_for(alt, "ALT"))
    res.write_csv(os.path.join(Z.OUT, "cell_check_4h.csv"))
    view = res.filter(pl.col("tp") == 2).pivot(on="window", index=["group", "cell"], values=["n", "mean_r", "t", "gross_r"])
    Z.show(view.sort("cell", "group"))
    core2 = res.filter((pl.col("group") == "CORE") & (pl.col("tp") == 2))
    print("\nCONFIRMATION on CORE (all three windows net R > 0, n >= 30):")
    for name in CELLS:
        g = core2.filter(pl.col("cell") == name)
        ok = g.height == 3 and bool((g["mean_r"] > 0).all()) and bool((g["n"] >= 30).all())
        print(f"  {'CONFIRMED' if ok else 'not confirmed':14s} {name}")


if __name__ == "__main__":
    main()
