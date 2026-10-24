"""Alt expansion on the current best portfolio (2026-10-22, 정민님 "필요하면 다른 알트에도 해보고").
Strong signals were chosen on the core 4; DOGE/ADA/AVAX/LINK are new symbols (research copy, never traded). Pre-registered:
alt strong-signal rows (signal_mgmt_alt / _2026alt, family stop, 3R target, one per symbol per signal) as sleeve ALTSIG
(z = 0, size 1×), signal set = those with a positive alt discovery-window (t < 2024) mean ("앞+") or all six ("전체").
Judged with combo_lab.frontier against the current best (A 1 % + score-sized strong 1 % + 1H 0.5 % + up-regime shorts 1 %)."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_lab as C
from combo_lab import E, best_rows, frontier, show, LO, HI
from sig_portfolio import sig_rows, STRONG

for s in ("DOGE", "ADA", "AVAX", "LINK"):
    C.CAP[s] = 10.0
FWD_POS = ["90일신고가|4H|롱", "D1_LONG", "PIS_LONG", "쌍바닥쌍봉|1D|롱"]
Z = pl.concat([pl.read_parquet(os.path.join(E.OUT, "sig_score_oos.parquet")), pl.read_parquet(os.path.join(E.OUT, "sig_score_2026.parquet"))])
ZMAP = {(r["sym"], r["t_in"]): r["z"] for r in Z.to_dicts()}


def core(tag):
    out = []
    for r in best_rows(tag):
        if r["sl"] in ("SIG_CLEAR", "SIG_REST"):
            r = dict(r, sl="ASIG", z=ZMAP.get((r["sym"], r["t"])) or 0.0)
        out.append(r)
    return out


def alt(tag, ids):
    rows = sig_rows("signal_mgmt_alt.parquet", LO, HI, ids, True) if not tag else sig_rows("signal_mgmt_2026alt.parquet", ids=ids, per_signal=True)
    return [dict(r, sl="ALTSIG") for r in rows]


RISK = {"A_TP3": 0.01, "ASIG": 0.01, "H1SIG": 0.005, "SHU": 0.01}

if __name__ == "__main__":
    base, base26 = core(""), core("_2026")
    res = [dict(조합="현재 최선", **frontier(base, base26, RISK)[0])]
    for name, ids in (("앞+", FWD_POS), ("전체", STRONG)):
        a, a26 = alt("", ids), alt("_2026", ids)
        for ra in (0.005, 0.01):
            res.append(dict(조합=f"+알트 {name} {ra:.1%}", **frontier(base + a, base26 + a26, dict(RISK, ALTSIG=ra))[0]))
    pl.Config.set_tbl_width_chars(240); pl.Config.set_float_precision(1); print(pl.DataFrame(res))
