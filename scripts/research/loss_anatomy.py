"""Why do the trades lose? (2026-10-21, 정민님 "손실 날 때 왜 손실 났는지, 뭘 놓쳤는지").
Sleeves: A (score_wf_oos trades: next 1m open, 2·ATR4H stop, 3R target) and the 4H failed-breakout fade
(sr_scenarios_tf240, buffer 2.0, half at 1R + break-even + 3-bar trail), the fade restricted to one
open position per symbol (first come). For every trade the path from entry to exit is re-read from 1m
bars: maximum favourable excursion (MFE, in R) before the exit, and minutes to exit.
Losers are classed: 즉시 역행 (MFE < 0.3R) · 조금 갔다 역행 (0.3 ≤ MFE < 1R) · 1R 이상 갔다가 손실 (MFE ≥ 1R).
Then winners vs losers: standardized mean difference of each entry feature, and the share of losers
against the BTC daily trend / by year-quarter."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SR_TF", "240")
import edge_scan as E
from sr_2026 import dedup
from dd_analysis import btc_daily_trend
from score_model import FEATS as A_FEATS
from sr_report import FEATS as F_FEATS

SLIP = 0.0005


def one_per_symbol(rows):
    keep, busy = [], {}
    for r in sorted(rows, key=lambda r: r["t"]):
        if r["t"] < busy.get(r["sym"], 0):
            continue
        busy[r["sym"]] = r["t_exit"]; keep.append(r)
    return keep


def mfe_paths(rows, kind):
    out = []
    for sym in E.SYMBOLS:
        sel = [r for r in rows if r["sym"] == sym]
        if not sel:
            continue
        m1 = E.load_1m(sym); t, o, h, l = (m1[x].to_numpy() for x in ("t", "o", "h", "l"))
        b = E.resample(m1, 240); bct = b["close_t"].to_numpy(); a4 = E.wilder_atr(b)
        for r in sel:
            i = np.searchsorted(t, r["t"] if kind == "A" else r["t_entry"], side="left"); j = np.searchsorted(t, r["t_exit"], side="left")
            if i >= len(t) or j <= i:
                continue
            L = r["long"]
            k = np.searchsorted(bct, t[i], side="right") - 1
            if kind == "A":
                R = 2 * a4[np.searchsorted(bct, r["t"], side="right") - 1]
            else:
                R = r["R_atr"] * a4[k]
            entry = o[i] * (1 + SLIP) if L else o[i] * (1 - SLIP)
            seg_h, seg_l = h[i:j + 1], l[i:j + 1]
            mfe = ((seg_h.max() - entry) if L else (entry - seg_l.min())) / R
            mae = ((entry - seg_l.min()) if L else (seg_h.max() - entry)) / R
            out.append(dict(r, mfe=float(mfe), mae=float(mae), hold_h=float((t[j] - t[i]) / 3.6e9)))
    return out


def report(rows, name, feats):
    d = pl.DataFrame(rows, infer_schema_length=None)
    los = d.filter(pl.col("net") <= 0); win = d.filter(pl.col("net") > 0)
    print(f"== {name}: {d.height}건, 승률 {win.height / d.height:.0%}, 평균 {d['net'].mean():+.3f}R")
    cls = los.with_columns(c=pl.when(pl.col("mfe") < 0.3).then(pl.lit("1 즉시 역행 (0.3R도 못 감)"))
                           .when(pl.col("mfe") < 1.0).then(pl.lit("2 조금 갔다 역행 (0.3~1R)")).otherwise(pl.lit("3 1R 이상 갔다가 손실")))
    print(cls.group_by("c").agg(n=pl.len(), 비중=pl.len() / los.height, 평균손실=pl.col("net").mean(), 보유시간=pl.col("hold_h").median()).sort("c"))
    print(f"   이긴 거래 MFE 중앙 {win['mfe'].median():.2f}R · 진 거래 MAE 중앙 {los['mae'].median():.2f}R")
    print(f"   BTC 일봉 역행 비중: 진 거래 {los['anti'].mean():.0%} / 이긴 거래 {win['anti'].mean():.0%}")
    res = []
    for f in feats:
        if f not in d.columns:
            continue
        x = d[f].cast(pl.Float64, strict=False)
        if x.null_count() > 0.5 * d.height:
            continue
        a = win[f].cast(pl.Float64, strict=False).drop_nulls().drop_nans().to_numpy(); b = los[f].cast(pl.Float64, strict=False).drop_nulls().drop_nans().to_numpy()
        sd = np.nanstd(np.concatenate([a, b]))
        if sd > 0 and len(a) > 20 and len(b) > 20:
            res.append(dict(지표=f, 이긴평균=float(a.mean()), 진평균=float(b.mean()), 차이_표준화=float((a.mean() - b.mean()) / sd)))
    r = pl.DataFrame(res).with_columns(abs=pl.col("차이_표준화").abs()).sort("abs", descending=True).drop("abs").head(10)
    print("   승패를 가장 크게 가른 지표 10 (표준화 차이, +면 이긴 쪽이 큼):"); print(r)
    print("   분기별 승률·평균:")
    print(d.with_columns(q=pl.from_epoch(pl.col("t"), time_unit="us").dt.strftime("%Y-Q") + (pl.from_epoch(pl.col("t"), time_unit="us").dt.quarter()).cast(pl.Utf8))
          .group_by("q").agg(n=pl.len(), win=(pl.col("net") > 0).mean(), e=pl.col("net").mean(), 롱비중=pl.col("long").cast(pl.Float64).mean()).sort("q"))


def main():
    pl.Config.set_tbl_rows(30); pl.Config.set_tbl_width_chars(200); pl.Config.set_float_precision(3)
    ct, tr = btc_daily_trend()
    def anti(r):
        j = np.searchsorted(ct, r["t"], side="right") - 1
        return bool(j >= 0 and tr[j] != 0 and tr[j] != (1 if r["long"] else -1))
    a = pl.read_parquet(os.path.join(E.OUT, "score_wf_oos.parquet")).to_dicts()
    for r in a:
        r["anti"] = anti(r)
    report(mfe_paths(a, "A"), "A안 (학습 안 쓴 2023-02~2025-03)", [f for f in A_FEATS if f != "is_vol"] + ["z", "trend_age", "stretch", "range_atr", "fund7", "room90"])
    f = dedup(pl.read_parquet(os.path.join(E.OUT, "sr_scenarios_tf240.parquet")))
    f = f.filter((pl.col("scn") == "FAIL_FADE") & (pl.col("b") == 2.0) & (pl.col("mode") == "절반익절+본절+1H추적") & (pl.col("t_entry") >= E.us if False else True))
    f = [dict(r, t=r["t_entry"]) for r in f.to_dicts()]
    f = one_per_symbol(f)
    for r in f:
        r["anti"] = anti(r)
    report(mfe_paths(f, "F"), "돌파실패 반대 진입, 심볼당 1개 (2022-08~2025-03)", F_FEATS + ["R_atr"])


if __name__ == "__main__":
    main()
