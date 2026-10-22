"""Portfolio with TERDIEN scores (2026-10-22): A sized by terdien_a_* z (current files), strong signals sized by
sig_score_*{SIG_TAG} z, 1H signals and up-regime shorts as in combo_lab. Prints combo_lab.frontier (DD ≤ 50 %) for the
base weights and the 1.5 % strong / short weights. Usage: py terdien_combo.py <sig_tag> [<label>]"""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from combo_lab import frontier, E, best_rows

RISK = {"A_TP3": 0.01, "ASIG": 0.01, "H1SIG": 0.005, "SHU": 0.01}
RISK15 = dict(RISK, ASIG=0.015, SHU=0.015)


def zmap_a():
    Z = {}
    for n in ("oos", "2026"):
        for r in pl.read_parquet(os.path.join(E.OUT, f"terdien_a_{n}.parquet")).to_dicts():
            Z[(r["sym"], r["t"])] = r["z"]
    return Z


def zmap_sig(tag):
    Z = pl.concat([pl.read_parquet(os.path.join(E.OUT, f"sig_score_{n}{tag}.parquet")) for n in ("oos", "2026")])
    return {(r["sym"], r["t_in"]): r["z"] for r in Z.to_dicts()}


def build(window, za, zs):
    out = []
    for r in best_rows(window):
        if r["sl"] in ("SIG_CLEAR", "SIG_REST"):
            r = dict(r, sl="ASIG", z=zs.get((r["sym"], r["t"])) or 0.0)
        elif r["sl"] == "A_TP3" and za is not None:
            r = dict(r, z=za[(r["sym"], r["t"])])
        out.append(r)
    return out


if __name__ == "__main__":
    st = sys.argv[1] if len(sys.argv) > 1 else ""; za = zmap_a(); zs = zmap_sig(st)
    for rk in (RISK, RISK15):
        f = frontier(build("", za, zs), build("_2026", za, zs), rk, ks=np.round(np.arange(0.2, 4.01, 0.1), 2))[0]
        print(sys.argv[2] if len(sys.argv) > 2 else st, rk["ASIG"], {k: round(float(v), 1) for k, v in f.items() if k in ("배율", "수익", "낙폭", "y2026", "낙폭2026")})
