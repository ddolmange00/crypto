"""Support/resistance applied to the current final candidate (2026-10-22).

Pre-registered tests, fixed before looking at results:
  Base = exit_overlap_lab final candidate (TIDE DVOL fix + overlap alpha=1, 48h/1.5%).
  S/R = desk multi-TF zones from sr_zone_study (FAM stop, family R).  The zone
        distance `room_R` and `clear_pivot` are point-in-time (pivots confirmed
        before the signal close; no future bars).
  T1 filter  : drop active ASIG entries with room_R < theta, theta in {1,2,3}.
               Primary comparison at the original k=0.6.  Random-drop control
               with the same number of active ASIG rows (20 seeds) is reported.
  T1b clear  : keep only ASIG entries whose pivot-based room is >= 3R
               (`clear_pivot=True`); this is the old "no resistance" condition
               used as a filter, not as a 2x size rule.
  T2 target  : replace ASIG exits with ZONE_TP (take profit just before the
               next resistance zone when room_R >= 1.5, else 3R).  Control is
               the same re-simulation with TP3 (should equal the original net).
Diagnostics only (not tests): mean R by room_R bucket, per-trade paired diff.

No other thresholds, sleeves, or targets are tested here.  No engine/desk/bot
change.  `sr_zone_study` uses family stop and includes funding, so its TP3 net
matches the final ASIG rows exactly (checked in `decorate`).

Usage: py -3.12 scripts/research/sr_final_lab.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exit_overlap_lab as L
import portfolio_eval as PE

K_SAME = 0.6
THETAS = (1.0, 2.0, 3.0)
SEEDS = 20
BUCKETS = ((-np.inf, 1.0, "<1R"), (1.0, 2.0, "1-2R"), (2.0, 3.0, "2-3R"),
           (3.0, 98.0, ">=3R"), (98.0, np.inf, "none"))
OUT = L.OUT


def load_final():
    rows, rows26 = PE.base_rows()
    q0, q26 = L.panels("_dvfix")
    t1, t2 = L.tide_rows(rows, rows26, q0, q26)
    B, B26 = L.load_bars("oos"), L.load_bars("2026")
    c1 = L.apply_overlap(t1, L.clusters(t1, B, 48, 0.015), 1.0)
    c2 = L.apply_overlap(t2, L.clusters(t2, B26, 48, 0.015), 1.0)
    return c1, c2


def load_sr(window):
    fn = "sr_zone_study_2026.parquet" if window == "2026" else "sr_zone_study.parquet"
    z = pl.read_parquet(os.path.join(OUT, fn)).filter(pl.col("stop") == "FAM")
    tp3 = z.filter(pl.col("target") == "TP3").to_dicts()
    ztp = z.filter(pl.col("target") == "ZONE_TP").to_dicts()
    by_key = {}
    for r in tp3:
        key = (r["sym"], int(r["t"]), bool(r["long"]), round(float(r["net"]), 9), int(r["t_exit"]))
        by_key.setdefault(key, []).append(r)
    ztp_map = {(r["sym"], int(r["t"]), bool(r["long"]), r["id"]): r for r in ztp}
    return by_key, ztp_map


def decorate(rows, by_key, ztp_map):
    out = []
    n_match = n_unmatch = n_ztp = 0
    for r in rows:
        rr = dict(r)
        if rr["sl"] != "ASIG":
            out.append(rr)
            continue
        key = (rr["sym"], int(rr["t"]), bool(rr.get("long", True)), round(float(rr["net"]), 9), int(rr["t_exit"]))
        cands = by_key.get(key, [])
        if not cands:
            n_unmatch += 1
            out.append(rr)
            continue
        zr = min(cands, key=lambda x: float(x["room_R"]))
        rr["sr_room"] = float(zr["room_R"])
        rr["sr_clear"] = bool(zr["clear_pivot"])
        rr["sr_id"] = zr["id"]
        rr["sr_tp3_net"] = float(zr["net"])
        rr["sr_tp3_t_exit"] = int(zr["t_exit"])
        zt = ztp_map.get((rr["sym"], int(rr["t"]), bool(rr.get("long", True)), zr["id"]))
        if zt is not None:
            rr["sr_ztp_net"] = float(zt["net"])
            rr["sr_ztp_t_exit"] = int(zt["t_exit"])
            n_ztp += 1
        n_match += 1
        out.append(rr)
    return out, dict(matched=n_match, unmatched=n_unmatch, ztp=n_ztp,
                     asig=sum(1 for r in rows if r["sl"] == "ASIG"))


def active_asig(rows):
    return [i for i, r in enumerate(rows)
            if r["sl"] == "ASIG" and float(r.get("wmul", 1.0)) > 0]


def zero_rows(rows, idxs):
    out = [dict(r) for r in rows]
    for i in idxs:
        out[i]["wmul"] = 0.0
    return out


def filter_theta(rows, theta):
    idxs = [i for i in active_asig(rows)
            if rows[i].get("sr_room") is not None and float(rows[i]["sr_room"]) < theta]
    return zero_rows(rows, idxs), len(idxs)


def filter_clear(rows):
    idxs = [i for i in active_asig(rows) if rows[i].get("sr_clear") is False]
    return zero_rows(rows, idxs), len(idxs)


def target_rows(rows, field):
    out = []
    for r in rows:
        rr = dict(r)
        if rr["sl"] == "ASIG" and f"{field}_net" in rr:
            rr["net"] = rr[f"{field}_net"]
            rr["t_exit"] = max(int(rr[f"{field}_t_exit"]), int(rr["t"]) + 1)
        out.append(rr)
    return out


def same_k(rows, rows26, k=K_SAME):
    risk = {a: b * k for a, b in PE.RISK_BASE.items()}
    e1, d1, _, _ = PE.sim_rows(rows, risk)
    e2, d2, _, _ = PE.sim_rows(rows26, risk)
    return (e1 - 1) * 100, d1 * 100, (e2 - 1) * 100, d2 * 100


def frontier(rows, rows26, caps=(0.5, 0.6)):
    return PE.frontier_rows(rows, rows26, PE.RISK_BASE, caps=caps)


def avg_r(rows):
    xs = [float(r["net"]) for r in rows if r["sl"] in PE.RISK_BASE]
    return float(np.mean(xs)), len(xs)


def random_pair(rows, rows26, n1, n2):
    a1, a2 = active_asig(rows), active_asig(rows26)
    if n1 > len(a1) or n2 > len(a2):
        return None
    rng = np.random.default_rng(20261022)
    r1, r2, d1s, d2s = [], [], [], []
    for _ in range(SEEDS):
        p1 = rng.choice(a1, n1, replace=False) if n1 else np.array([], dtype=int)
        p2 = rng.choice(a2, n2, replace=False) if n2 else np.array([], dtype=int)
        a, da, b, db = same_k(zero_rows(rows, p1), zero_rows(rows26, p2))
        r1.append(a); d1s.append(da); r2.append(b); d2s.append(db)
    return dict(oos_mean=float(np.mean(r1)), oos_p10=float(np.percentile(r1, 10)),
                oos_p90=float(np.percentile(r1, 90)), dd_mean=float(np.mean(d1s)),
                y26_mean=float(np.mean(r2)), y26_p10=float(np.percentile(r2, 10)),
                y26_p90=float(np.percentile(r2, 90)), dd26_mean=float(np.mean(d2s)))


def bucket_stats(rows, window):
    out = []
    asig = [r for r in rows if r["sl"] == "ASIG" and r.get("sr_room") is not None]
    for lo, hi, name in BUCKETS:
        g = [r for r in asig if lo <= float(r["sr_room"]) < hi]
        if not g:
            continue
        tp3 = np.mean([float(r["net"]) for r in g])
        zt = [float(r["sr_ztp_net"]) for r in g if "sr_ztp_net" in r]
        out.append(dict(window=window, bucket=name, n=len(g), tp3=float(tp3),
                        ztp=float(np.mean(zt)) if zt else None,
                        ztp_minus_tp3=float(np.mean(zt) - tp3) if zt else None,
                        n_ztp=len(zt)))
    return out


def print_line(name, rows, rows26, res):
    a, da, b, db = same_k(rows, rows26)
    ar, n = avg_r(rows)
    ar2, n2 = avg_r(rows26)
    print(f"{name:34s} same k={K_SAME}: OOS {a:>12,.0f}% DD {da:>5.1f}% (n={n}) | "
          f"2026 {b:>8,.0f}% DD26 {db:>5.1f}% (n={n2}) | avgR {ar:+.3f}/{ar2:+.3f}", flush=True)
    res.append(dict(test=name, variant="same_k", k=K_SAME, oos=a, dd=da, y2026=b, dd26=db,
                    avg_r_oos=ar, avg_r_2026=ar2, n_oos=n, n_2026=n2))
    for f in frontier(rows, rows26, caps=(0.5, 0.6)):
        print(f"    cap {f['낙폭상한']:.0%}: k {f['배율']} OOS {f['수익']:,.0f}% DD {f['낙폭']:.1f}% | "
              f"2026 {f['y2026']:,.0f}% DD26 {f['낙폭2026']:.1f}%", flush=True)
        res.append(dict(test=name, variant=f"cap_{f['낙폭상한']:.2f}", k=f["배율"], oos=f["수익"],
                        dd=f["낙폭"], y2026=f["y2026"], dd26=f["낙폭2026"], avg_r_oos=ar,
                        avg_r_2026=ar2, n_oos=n, n_2026=n2))


def main():
    c1, c2 = load_final()
    k1, z1 = load_sr("oos")
    k2, z2 = load_sr("2026")
    d1, s1 = decorate(c1, k1, z1)
    d2, s2 = decorate(c2, k2, z2)
    print("decorate OOS", s1, "| 2026", s2, flush=True)
    print("active ASIG OOS", len(active_asig(d1)), "| 2026", len(active_asig(d2)), flush=True)

    # exactness check: sr_zone_study TP3 must equal final ASIG net when matched
    e1 = [abs(float(r["net"]) - float(r["sr_tp3_net"])) for r in d1 if "sr_tp3_net" in r]
    e2 = [abs(float(r["net"]) - float(r["sr_tp3_net"])) for r in d2 if "sr_tp3_net" in r]
    print(f"TP3 exactness max diff OOS {max(e1) if e1 else None} | 2026 {max(e2) if e2 else None}", flush=True)

    res = []
    print_line("original", d1, d2, res)

    print("\n-- T1: room_R filter (drop active ASIG < theta) --", flush=True)
    for th in THETAS:
        f1, n1 = filter_theta(d1, th)
        f2, n2 = filter_theta(d2, th)
        print(f"theta {th:.1f}R: dropped active OOS {n1} / 2026 {n2}", flush=True)
        print_line(f"filter room<{th:.1f}R", f1, f2, res)
        rc = random_pair(d1, d2, n1, n2)
        if rc:
            print(f"    random-drop control ({SEEDS}x): OOS mean {rc['oos_mean']:,.0f}% "
                  f"[p10 {rc['oos_p10']:,.0f}, p90 {rc['oos_p90']:,.0f}] | "
                  f"2026 mean {rc['y26_mean']:,.0f}% [p10 {rc['y26_p10']:,.0f}, p90 {rc['y26_p90']:,.0f}]",
                  flush=True)
            res.append(dict(test=f"random_drop_{th:.1f}R", variant="control", k=K_SAME,
                            oos=rc["oos_mean"], dd=rc["dd_mean"], y2026=rc["y26_mean"],
                            dd26=rc["dd26_mean"], avg_r_oos=None, avg_r_2026=None,
                            n_oos=n1, n_2026=n2))
        # per-trade comparison, all ASIG rows (not only active)
        keep = [r for r in d1 if r["sl"] == "ASIG" and r.get("sr_room") is not None and float(r["sr_room"]) >= th]
        drop = [r for r in d1 if r["sl"] == "ASIG" and r.get("sr_room") is not None and float(r["sr_room"]) < th]
        if keep and drop:
            print(f"    per-trade OOS: keep n={len(keep)} avgR {np.mean([float(r['net']) for r in keep]):+.3f} | "
                  f"drop n={len(drop)} avgR {np.mean([float(r['net']) for r in drop]):+.3f}", flush=True)

    print("\n-- T1b: clear pivot filter (keep clear=True) --", flush=True)
    f1, n1 = filter_clear(d1)
    f2, n2 = filter_clear(d2)
    print(f"clear_pivot=False dropped active OOS {n1} / 2026 {n2}", flush=True)
    print_line("filter clear_pivot", f1, f2, res)

    print("\n-- T2: target at next resistance zone (ZONE_TP) vs TP3 --", flush=True)
    t1 = target_rows(d1, "sr_tp3")
    t2 = target_rows(d2, "sr_tp3")
    zt1 = target_rows(d1, "sr_ztp")
    zt2 = target_rows(d2, "sr_ztp")
    print_line("ASIG TP3 control", t1, t2, res)
    print_line("ASIG ZONE_TP", zt1, zt2, res)
    for tag, rows in (("OOS", d1), ("2026", d2)):
        g = [r for r in rows if r["sl"] == "ASIG" and "sr_ztp_net" in r]
        if not g:
            continue
        tp3 = np.array([float(r["net"]) for r in g])
        zt = np.array([float(r["sr_ztp_net"]) for r in g])
        diff = zt - tp3
        print(f"  {tag} ASIG paired: n={len(g)} TP3 {tp3.mean():+.3f}R | ZONE_TP {zt.mean():+.3f}R | "
              f"diff {diff.mean():+.3f}R | better {int((diff > 0).sum())} / worse {int((diff < 0).sum())} | "
              f"room>=1.5 {int(sum(1 for r in g if float(r['sr_room']) >= 1.5))}", flush=True)
        for lo, hi, name in BUCKETS:
            gg = [r for r in g if lo <= float(r["sr_room"]) < hi]
            if not gg:
                continue
            dd = [float(r["sr_ztp_net"]) - float(r["net"]) for r in gg]
            print(f"    {name:5s} n={len(gg):3d} room mean {np.mean([float(r['sr_room']) for r in gg]):6.2f}R | "
                  f"ZONE_TP-TP3 {np.mean(dd):+.3f}R", flush=True)

    print("\n-- diagnostics: mean R by room_R bucket (all ASIG, TP3) --", flush=True)
    for r in bucket_stats(d1, "OOS") + bucket_stats(d2, "2026"):
        print(f"  {r['window']:4s} {r['bucket']:5s} n={r['n']:3d} TP3 {r['tp3']:+.3f}R"
              + (f" ZONE_TP {r['ztp']:+.3f}R diff {r['ztp_minus_tp3']:+.3f}R" if r["ztp"] is not None else ""),
              flush=True)

    print("\n-- block bootstrap OOS, same k=0.6, 400x --", flush=True)
    boot = PE.block_bootstrap(d1, [("TP3", t1, K_SAME), ("ZONE_TP", zt1, K_SAME)], n=400)
    for k, v in boot.items():
        print(f"  {k:8s}: p10 {v['p10']:,.0f}% p50 {v['p50']:,.0f}% p90 {v['p90']:,.0f}% | "
              f"vs TP3 {v['차이p50']:+,.0f}%p | beat {v['기준보다좋을확률']:.1%}", flush=True)

    pl.DataFrame(res).write_csv(os.path.join(OUT, "sr_final_lab.csv"))
    print("\nwrote", os.path.join(OUT, "sr_final_lab.csv"), flush=True)


if __name__ == "__main__":
    main()
