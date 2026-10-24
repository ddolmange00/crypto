"""2R 고정익절 + 1R 본절 실험 (2026-10-22, 정민님 요청).

기준 행 = exit_overlap_lab 최종 후보 (TIDE DVOL 수정 + 점시간 겹침 α=1, 48h·1.5 %).
각 거래의 1분봉 경로에서 손절은 원래 손절폭 그대로 두고 익절/본절만 바꾼다.
  - +1R 도달 → 다음 봉부터 손절을 진입가(0R)로 올린다.
  - +2R 도달 → 익절.
  - 같은 봉에서 손절과 익절이 모두 닿으면 손절 먼저(보수적).
  - 같은 봉에서 +1R 과 손절이 모두 닿으면 손절 먼저(본절은 다음 봉부터).
  - 보유 한도 = 원래 청산과 7일(1H 는 3일) 중 긴 쪽.
비용 = 왕복 2·COST (펀딩 제외 — 원래 행 net 은 펀딩 포함이라 '원래 청산'은 원래 net).
대조군 = 고정 2R(본절 없음). 본절의 효과만 분리한다.

Usage: py -3.12 scripts/research/exit_tp2_be1_lab.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exit_overlap_lab as L
import portfolio_eval as PE
from trend_scan2 import COST

H = 3600 * 10**6
DAY = 24 * H
HOLD = {"H1SIG": 3 * DAY}  # 보유 한도: 원래 청산과 이 값 중 긴 쪽 (기본 7일)
HOLD_DEFAULT = 7 * DAY
SLEEVES = ("A_TP3", "ASIG", "H1SIG", "SHU")


def rule_paths(rows, B, tp, be_at):
    """고정 tp R 익절 + be_at R 본절. 손절은 원래 -1R 그대로."""
    out = []
    for r in rows:
        if r["sl"] not in PE.RISK_BASE:
            out.append(r)
            continue
        a = B[r["sym"]]
        n = len(a["t"])
        i0 = min(int(np.searchsorted(a["t"], r["t"])), n - 1)
        t_end = max(r["t_exit"], r["t"] + HOLD.get(r["sl"], HOLD_DEFAULT))
        i1 = max(i0 + 1, min(int(np.searchsorted(a["t"], t_end)), n))
        px = float(a["o"][i0])
        sp = r["stop_pct"]
        is_long = bool(r.get("long", True))
        cost = 2 * COST / sp
        stop = -1.0
        exit_r = None
        exit_t = None
        for i in range(i0, i1):
            if is_long:
                fav = (float(a["h"][i]) / px - 1) / sp
                adv = (1 - float(a["l"][i]) / px) / sp
            else:
                fav = (1 - float(a["l"][i]) / px) / sp
                adv = (float(a["h"][i]) / px - 1) / sp
            if adv >= -stop:  # 손절 먼저 (같은 봉이면 손절 우선)
                exit_r, exit_t = stop, int(a["t"][i])
                break
            if fav >= tp:
                exit_r, exit_t = tp, int(a["t"][i])
                break
            if be_at is not None and fav >= be_at:
                stop = 0.0
        if exit_r is None:
            cl = float(a["c"][i1 - 1])
            exit_r = ((cl / px - 1) if is_long else (1 - cl / px)) / sp
            exit_t = int(a["t"][i1 - 1])
        out.append(dict(r, net=float(exit_r - cost), t_exit=max(int(exit_t) + 60 * 10**6, r["t"] + 1),
                        be_exit=bool(stop == 0.0 and exit_r == 0.0)))
    return out


def avg_r(rows):
    xs = [r["net"] for r in rows if r["sl"] in PE.RISK_BASE]
    return float(np.mean(xs)), len(xs)


def show(name, rows, rows26, caps=(0.5, 0.6), k_same=0.6, by_sleeve=False):
    out = []
    a1, n1 = avg_r(rows)
    a2, n2 = avg_r(rows26)
    print(f"{name}: avgR OOS {a1:+.3f} (n={n1}) | 2026 {a2:+.3f} (n={n2})", flush=True)
    if by_sleeve:
        for sl in SLEEVES:
            x1 = [r["net"] for r in rows if r["sl"] == sl]
            x2 = [r["net"] for r in rows26 if r["sl"] == sl]
            print(f"  {sl:6s}: OOS {np.mean(x1):+.3f} (n={len(x1)}) | 2026 {np.mean(x2):+.3f} (n={len(x2)})",
                  flush=True)
    for cap in caps:
        fr = PE.frontier_rows(rows, rows26, PE.RISK_BASE, caps=(cap,))
        if not fr:
            continue
        f = fr[0]
        print(f"  cap {cap:.0%}: OOS {f['수익']:,.0f}% DD {f['낙폭']:.1f}% | "
              f"2026 {f['y2026']:,.0f}% DD26 {f['낙폭2026']:.1f}% | k {f['배율']}", flush=True)
        out.append(dict(구성=name, 상한=cap, **f))
    # 같은 리스크 배율에서 비교 (원래 청산의 k=0.6)
    rk = {a: b * k_same for a, b in PE.RISK_BASE.items()}
    e1, d1, _, _ = PE.sim_rows(rows, rk)
    e2, d2, _, _ = PE.sim_rows(rows26, rk)
    print(f"  same k={k_same}: OOS {(e1 - 1) * 100:,.0f}% DD {d1 * 100:.1f}% | "
          f"2026 {(e2 - 1) * 100:,.0f}% DD26 {d2 * 100:.1f}%", flush=True)
    out.append(dict(구성=name, 상한=f"same_k_{k_same}", 수익=(e1 - 1) * 100, 낙폭=d1 * 100,
                    y2026=(e2 - 1) * 100, 낙폭2026=d2 * 100))
    return out


def main():
    rows, rows26 = PE.base_rows()
    q0, q26 = L.panels("_dvfix")
    t1, t2 = L.tide_rows(rows, rows26, q0, q26)
    B, B26 = L.load_bars("oos"), L.load_bars("2026")
    c1 = L.apply_overlap(t1, L.clusters(t1, B, 48, 0.015), 1.0)
    c2 = L.apply_overlap(t2, L.clusters(t2, B26, 48, 0.015), 1.0)
    print(f"trades OOS {sum(1 for r in c1 if r['sl'] in PE.RISK_BASE)} | "
          f"2026 {sum(1 for r in c2 if r['sl'] in PE.RISK_BASE)}", flush=True)

    res = []
    res += show("original", c1, c2, by_sleeve=True)
    v2r1 = rule_paths(c1, B, 2.0, None)
    v2r2 = rule_paths(c2, B26, 2.0, None)
    vbe1 = rule_paths(c1, B, 2.0, 1.0)
    vbe2 = rule_paths(c2, B26, 2.0, 1.0)
    for tag, vb, v2 in (("OOS", vbe1, v2r1), ("2026", vbe2, v2r2)):
        ids = [i for i, r in enumerate(vb) if r.get("be_exit")]
        opp = [v2[i]["net"] for i in ids]
        if not ids:
            print(f"{tag} BE exits: 0", flush=True)
            continue
        print(f"{tag} BE exits: {len(ids)} / {sum(1 for r in vb if r['sl'] in PE.RISK_BASE)} | "
              f"those trades under fixed 2R: mean {np.mean(opp):+.3f}R (total {np.sum(opp):+.1f}R)", flush=True)
    res += show("fixed 2R", v2r1, v2r2)
    res += show("fixed 3R (control)", rule_paths(c1, B, 3.0, None), rule_paths(c2, B26, 3.0, None))
    res += show("2R + BE 1R", vbe1, vbe2, by_sleeve=True)

    print("block bootstrap (same k=0.6, OOS quarters, 400x, paired):", flush=True)
    boot = PE.block_bootstrap(c1, [("original", c1, 0.6), ("fixed 2R", v2r1, 0.6), ("2R+BE1R", vbe1, 0.6)], n=400)
    for k, v in boot.items():
        print(f"  {k:10s}: p10 {v['p10']:,.0f}% p50 {v['p50']:,.0f}% p90 {v['p90']:,.0f}% | "
              f"vs original {v['차이p50']:+,.0f}%p | beat {v['기준보다좋을확률']:.1%} | lose {v['손실확률']:.1%}",
              flush=True)
    pl.DataFrame(res).write_csv(os.path.join(L.OUT, "exit_tp2_be1_lab.csv"))


if __name__ == "__main__":
    main()
