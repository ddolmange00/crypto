"""Pre-registered slice scan over edge_scan events (2026-10-21). Gate: discovery n>=500, mean
net>0, t>3 (COMMON §6-2); validation same sign, t>2. Every tested cell is counted (N)."""
import sys, itertools, numpy as np, polars as pl
sys.path.insert(0, "scripts/research"); import edge_scan as E
df = E.load_events().filter(pl.col("stop_k") == 1.0)
df = df.with_columns(
    volq=pl.col("vol_ratio").qcut(5, labels=[f"v{i}" for i in range(5)], allow_duplicates=True).cast(pl.Utf8),
    atrq=pl.col("atr_pct").qcut(3, labels=["lowvol", "midvol", "hivol"], allow_duplicates=True).cast(pl.Utf8),
    flow=pl.when(pl.col("buy_ratio") > 0.55).then(pl.lit("buyers")).when(pl.col("buy_ratio") < 0.45).then(pl.lit("sellers")).otherwise(pl.lit("mixed")),
    dir=pl.when(pl.col("long")).then(pl.lit("LONG")).otherwise(pl.lit("SHORT")),
    kindg=pl.col("kind").str.replace(r"_[HL]$", ""),
    t3=pl.concat_str([pl.col("with4h").cast(pl.Utf8), pl.col("with1d").cast(pl.Utf8), pl.col("with24").cast(pl.Utf8)], separator="/"),
    flow_dir=pl.when(pl.col("buy_ratio") > 0.55).then(pl.col("long")).when(pl.col("buy_ratio") < 0.45).then(~pl.col("long")).otherwise(None),
)
dims = ["kindg", "dir", "with4h", "with1d", "with24", "session", "volq", "atrq", "flow", "sym", "t3"]
exits = ["tp1", "tp2", "tp3", "half_be", "runner"]
cells = []
for method in df["method"].unique().to_list():
    d = df.filter(pl.col("method") == method)
    for r in (1, 2):
        for combo in itertools.combinations(dims, r):
            g = d.group_by(list(combo) + ["window"]).agg(
                n=pl.len(), p1=pl.col("hit1").mean(), p2=pl.col("hit2").mean(), p3=pl.col("hit3").mean(),
                **{f"m_{x}": pl.col(f"net_{x}").mean() for x in exits},
                **{f"s_{x}": pl.col(f"net_{x}").std() for x in exits})
            for x in exits:
                g2 = g.with_columns(t=(pl.col(f"m_{x}") / (pl.col(f"s_{x}") / pl.col("n").sqrt())))
                disc = g2.filter(pl.col("window") == "disc").drop("window")
                val = g2.filter(pl.col("window") == "val").drop("window")
                j = disc.join(val, on=list(combo), suffix="_v")
                for row in j.iter_rows(named=True):
                    cells.append(dict(method=method, cell=" & ".join(f"{k}={row[k]}" for k in combo), exit=x,
                        n=row["n"], p1=row["p1"], p2=row["p2"], p3=row["p3"], e=row[f"m_{x}"], t=row["t"],
                        n_v=row["n_v"], p1_v=row["p1_v"], e_v=row[f"m_{x}_v"], t_v=row["t_v"]))
c = pl.DataFrame(cells)
print("cells tested N =", len(c))
pas = c.filter((pl.col("n") >= 500) & (pl.col("e") > 0) & (pl.col("t") > 3))
print("discovery pass:", len(pas))
both = pas.filter((pl.col("e_v") > 0) & (pl.col("t_v") > 2))
print("discovery + validation pass:", len(both))
pl.Config.set_tbl_rows(80); pl.Config.set_tbl_width_chars(260); pl.Config.set_fmt_str_lengths(80); pl.Config.set_float_precision(3)
print(both.sort("t_v", descending=True).head(60))
print("top discovery (any val):")
print(pas.sort("t", descending=True).head(30))
c.write_parquet("data/research_v3/edge_scan/slices_stop1.parquet")
