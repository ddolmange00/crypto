"""반대 신호 본절·겹침 물량 배분·TIDE 결합 실험 (2026-10-22, 정민님 "이거 돌려보고 minimax 결과 참고해 수익률 극대화").

실험 축(전부 사전 선언, 시험 셀 수는 실행 로그에 남긴다):
  T0  재현     minimax TIDE9×슬리브별 5/1 전체(+98,036%) 를 그대로 다시 계산.
  T0f DVOL 수정 options/dvol_btc 의 at_us 는 1시간 봉 '시작' 시각 → 값은 at_us+1h 에야 안다. +1h 밀어 패널 재생성.
  T1  반대 신호 본절: 같은 종목에서 반대 방향 신호가 진입하는 순간 기존 포지션이 이익 ≥ θR 이면 손절을 진입가로 당긴다.
      이후 1분봉이 진입가에 닿으면 그 자리에서 청산(수수료·슬리피지만큼 손실), 원래 청산이 먼저면 원래 결과 그대로.
  T2  겹침 배분: 같은 종목·같은 방향 신호가 첫 신호부터 h시간 안·진입가 x% 안이면 묶음.
      점시간 배분(apply_overlap): 묶음 누적 위험 = 지금까지 최대 × m^α (α=0 하나만큼 / 1 매번 최대 크기). SUM = 기존 합산.
      (첫 판은 묶음 전체를 보고 앞 신호 물량을 정해 미래 누출이 있었다 → 폐기, 점시간 판만 결과로 쓴다.)
평가기 = portfolio_eval.sim_rows / frontier_rows (기록 +16,328% 와 같은 조건: 고립 증거금, 낙폭 50 % 상한, k 스윕).

Usage: py -3.12 scripts/research/exit_overlap_lab.py [repro|dvfix|be|overlap|final]
"""
import json
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import portfolio_eval as PE
import tide_panel as TP
import minimax_tide as MT
from trend_scan2 import COST

H = 3600 * 10**6
DAY = 24 * H
SCALL = ("A_TP3", "ASIG", "H1SIG", "SHU")
OUT = E.OUT


def tide_rows(rows, rows26, p_oos, p_26, lam9=5.0, lams=1.0, scope=SCALL):
    """minimax 최종 구성: wmul = TIDE9(λ=5) × 슬리브별 TIDE(λ=1), 전 슬리브."""
    shocks = TP.macro_shocks()
    R0 = MT.attach_terms(rows, p_oos, shocks)
    R26 = MT.attach_terms(rows26, p_26, shocks)
    f9 = MT.tide_mult(lam9, scope, terms="tide")
    fs = MT.tide_mult(lams, scope, terms="tide_s")
    return ([dict(r, wmul=f9(r) * fs(r)) for r in R0], [dict(r, wmul=f9(r) * fs(r)) for r in R26])


def show(label, r1, r2, caps=(0.5,)):
    out = []
    for cap in caps:
        fr = PE.frontier_rows(r1, r2, PE.RISK_BASE, caps=(cap,))
        if fr:
            f = fr[0]
            print(f"{label:42s} 상한{cap:.0%} k{f['배율']:>4} OOS {f['수익']:>11,.0f}% DD {f['낙폭']:>5.1f}% | "
                  f"2026 {f['y2026']:>8,.0f}% DD26 {f['낙폭2026']:>5.1f}%", flush=True)
            out.append(dict(구성=label, **f))
    return out


def panels(tag=""):
    return (pl.read_parquet(os.path.join(OUT, f"mmx_tide_panel{tag}.parquet")),
            pl.read_parquet(os.path.join(OUT, f"mmx_tide_panel_2026{tag}.parquet")))


# --------------------------------------------------------------------------- T0f DVOL 시각 수정
def build_dvfix():
    orig = TP.dvol_series

    def shifted():
        return orig()  # 10-25: tide_panel.dvol_series 가 이미 +1h(F.dvol_series) — 여기서 또 밀면 2h 지연

    TP.dvol_series = shifted
    TP.build_panels((MT.DISCOVERY[0], MT.OOS[1]), "_dvfix")
    TP.set_window("2026-05-15", "2026-10-19")
    TP.build_panels(MT.WIN_2026, "_2026_dvfix")


# --------------------------------------------------------------------------- 1분봉
def load_bars(window):
    if window == "2026":
        E.START, E.END = "2026-05-15", "2026-10-21"
    elif window == "gap":
        E.START, E.END = "2025-04-01", "2026-05-15"
    else:
        E.START, E.END = "2023-01-01", "2025-03-27"
    out = {}
    for s in ("BTC", "ETH", "SOL", "XRP"):
        m = E.load_1m(s)
        out[s] = {k: m[k].to_numpy() for k in ("t", "o", "h", "l", "c")}
    return out


# --------------------------------------------------------------------------- T1 반대 신호 본절
def apply_be(rows, B, theta, trigger="any"):
    """반대 방향 신호(같은 종목)가 진입하는 시각에 이익 ≥ θR 인 열린 포지션의 손절을 진입가로.
    trigger: any = 모든 슬리브 신호 / big = H1SIG 제외(1시간 신호는 잡음이 많다는 가설)
             / scale = 반대 신호의 손절폭 ≥ 내 손절폭일 때만(같거나 큰 시간틀의 반전만 인정)."""
    idx_by_sym = {}
    for i, r in enumerate(rows):
        idx_by_sym.setdefault(r["sym"], []).append(i)
    out = [dict(r) for r in rows]
    n_set = n_hit = 0
    d_r = []
    for s, ids in idx_by_sym.items():
        a = B[s]
        ids = sorted(ids, key=lambda i: rows[i]["t"])
        opp_t = {True: [], False: []}  # 반대 신호 진입 시각 (방향별)
        opp_s = {True: [], False: []}  # 그 신호의 손절폭
        for i in ids:
            r = rows[i]
            if trigger == "big" and r["sl"] == "H1SIG":
                continue
            opp_t[bool(r.get("long", True))].append(r["t"]); opp_s[bool(r.get("long", True))].append(r["stop_pct"])
        for L in opp_t:
            o = np.argsort(opp_t[L], kind="stable")
            opp_t[L] = np.array(opp_t[L], np.int64)[o]; opp_s[L] = np.array(opp_s[L], float)[o]
        for i in ids:
            r = rows[i]
            L = bool(r.get("long", True))
            ot = opp_t[not L]; os_ = opp_s[not L]
            j = int(np.searchsorted(ot, r["t"], side="right"))
            if j >= len(ot) or ot[j] >= r["t_exit"]:
                continue
            i0 = min(int(np.searchsorted(a["t"], r["t"])), len(a["t"]) - 1)
            i1 = min(int(np.searchsorted(a["t"], r["t_exit"])), len(a["t"]) - 1)
            px = float(a["o"][i0])
            # 첫 반대 신호에서 이익 ≥ θR 이 아니면 다음 반대 신호(보유 중)를 본다
            k_set = None
            while j < len(ot) and ot[j] < r["t_exit"]:
                if trigger == "scale" and os_[j] < r["stop_pct"]:  # 내 포지션보다 작은 시간틀의 반대 신호는 무시
                    j += 1
                    continue
                ik = min(int(np.searchsorted(a["t"], ot[j])), len(a["t"]) - 1)
                cur = float(a["o"][ik])
                gain_r = ((cur / px - 1) if L else (1 - cur / px)) / r["stop_pct"]
                if gain_r >= theta:
                    k_set = ik
                    break
                j += 1
            if k_set is None or k_set >= i1:
                continue
            n_set += 1
            seg = a["l"][k_set:i1] if L else a["h"][k_set:i1]
            hit = np.nonzero(seg <= px)[0] if L else np.nonzero(seg >= px)[0]
            if not len(hit):
                continue
            n_hit += 1
            new_net = -2 * COST / r["stop_pct"]  # 진입가 청산 = 왕복 비용만 손실
            d_r.append(new_net - r["net"])
            out[i]["net"] = new_net
            out[i]["t_exit"] = max(int(a["t"][k_set + hit[0]]) + 60 * 10**6, r["t"] + 1)
    return out, dict(본절설정=n_set, 본절청산=n_hit, R변화합=float(np.sum(d_r)) if d_r else 0.0,
                     R변화평균=float(np.mean(d_r)) if d_r else 0.0)


# --------------------------------------------------------------------------- T2 겹침 배분
def clusters(rows, B, hours=24, px_tol=0.01):
    """같은 종목·같은 방향, 첫 신호부터 hours 안·진입가 px_tol 안인 신호 묶음."""
    by = {}
    for i, r in enumerate(rows):
        if r["sl"] in PE.RISK_BASE:  # 평가에 안 쓰는 슬리브는 묶지 않는다
            by.setdefault((r["sym"], bool(r.get("long", True))), []).append(i)
    lab = np.full(len(rows), -1)
    cid = 0
    for (s, L), ids in by.items():
        a = B[s]
        ids = sorted(ids, key=lambda i: rows[i]["t"])
        px = {i: float(a["o"][min(int(np.searchsorted(a["t"], rows[i]["t"])), len(a["t"]) - 1)]) for i in ids}
        k = 0
        while k < len(ids):
            i0 = ids[k]; grp = [i0]; m = k + 1
            while m < len(ids) and rows[ids[m]]["t"] - rows[i0]["t"] <= hours * H:
                if abs(px[ids[m]] / px[i0] - 1) <= px_tol:
                    grp.append(ids[m])
                m += 1
            for g in grp:
                if lab[g] < 0:
                    lab[g] = cid
            cid += 1
            k += 1
            while k < len(ids) and lab[ids[k]] >= 0:
                k += 1
    return lab


def base_w(r):
    w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
    return w * float(r.get("wmul", 1.0)) * PE.RISK_BASE[r["sl"]]


def apply_overlap(rows, lab, alpha, cap=None, gate=False):
    """점시간 배분: 묶음의 m번째 신호가 들어오는 순간 아는 것(앞선 신호들)만 쓴다.
    묶음 누적 위험 목표 = (지금까지 최대 기본 위험) × m^α, 이번 신호 = max(0, 목표 − 이미 배분한 합).
    α=0 → 묶음 합 = 최대 하나만큼(겹침 무시), α=1 → 매 신호가 최대 크기로 채움(합의 = 더 크게), SUM = 기존."""
    if alpha == "SUM":
        return rows
    groups = {}
    for i, c in enumerate(lab):
        if c >= 0:
            groups.setdefault(int(c), []).append(i)
    out = [dict(r) for r in rows]
    for ids in groups.values():
        if len(ids) < 2:
            continue
        ids = sorted(ids, key=lambda i: rows[i]["t"])
        mx = 0.0; done = 0.0
        for m, i in enumerate(ids, 1):
            w = base_w(rows[i]); mx = max(mx, w)
            alloc = max(0.0, mx * m ** alpha - done)
            if alloc > w and gate and float(rows[i].get("tide", 0.0)) <= 0:
                alloc = w
            if cap is not None:
                alloc = min(alloc, cap * w)
            done += alloc
            out[i]["wmul"] = float(rows[i].get("wmul", 1.0)) * (alloc / w if w > 0 else 0.0)
    return out


def main():
    ph = sys.argv[1] if len(sys.argv) > 1 else "repro"
    rows, rows26 = PE.base_rows()
    if ph == "dvfix":
        build_dvfix()
        return
    show("기록(기준)", rows, rows26)
    p0, p26 = panels("")
    t1, t2 = tide_rows(rows, rows26, p0, p26)
    show("minimax TIDE9×슬리브별 5/1 (원본 패널)", t1, t2, caps=(0.5, 0.6))
    if ph == "repro":
        return
    tag = "_dvfix" if os.path.exists(os.path.join(OUT, "mmx_tide_panel_dvfix.parquet")) else ""
    if tag:
        q0, q26 = panels(tag)
        t1, t2 = tide_rows(rows, rows26, q0, q26)
        show("TIDE (DVOL 시각 수정)", t1, t2, caps=(0.5, 0.6))
    B, B26 = load_bars("oos"), load_bars("2026")
    if ph == "be":
        res = []
        for base_name, b1, b2 in (("기록", rows, rows26), ("TIDE", t1, t2)):
            show(f"{base_name} 기준", b1, b2, caps=(0.5, 0.6))
            for trig in ("any", "big", "scale"):
                for th in (0.0, 0.5, 1.0, 2.0):
                    x1, s1 = apply_be(b1, B, th, trig); x2, s2 = apply_be(b2, B26, th, trig)
                    lab = f"{base_name} 본절 θ={th} {trig}"
                    print(f"  {lab}: OOS {s1} | 2026 {s2}")
                    res += show(lab, x1, x2, caps=(0.5, 0.6))
        pl.DataFrame(res).write_csv(os.path.join(OUT, "exit_overlap_be.csv"))
    if ph == "overlap":
        res = []
        for hours, tol in ((24, 0.01), (48, 0.015), (72, 0.02)):
            l1 = clusters(rows, B, hours, tol); l2 = clusters(rows26, B26, hours, tol)
            n1 = int(sum(np.bincount(l1[l1 >= 0]) >= 2)); n2 = int(sum(np.bincount(l2[l2 >= 0]) >= 2))
            print(f"묶음({hours}h·{tol:.0%}): OOS {n1}개 / 2026 {n2}개")
            for base_name, b1, b2 in (("기록", rows, rows26), ("TIDE", t1, t2)):
                for mode in ("SUM", 0.0, 0.5, 1.0):
                    res += show(f"{base_name} 겹침 α={mode} {hours}h/{tol:.1%}", apply_overlap(b1, l1, mode), apply_overlap(b2, l2, mode), caps=(0.5, 0.6))
        pl.DataFrame(res).write_csv(os.path.join(OUT, "exit_overlap_overlap.csv"))
    if ph == "ddfix":
        l1 = clusters(t1, B, 48, 0.015); l2 = clusters(t2, B26, 48, 0.015)
        c1 = apply_overlap(t1, l1, 1.0); c2 = apply_overlap(t2, l2, 1.0)
        rk = {a: b * 0.8 for a, b in PE.RISK_BASE.items()}  # 643,359 % 판 (낙폭 상한 60 %, k=0.8)
        dd_anatomy(c1, rk, l1, t1, "OOS k0.8"); dd_anatomy(c2, rk, l2, t2, "2026 k0.8")
        res = []
        for nm, kw in (("α1 기준", {}), ("배율상한3", dict(cap=3.0)), ("배율상한4", dict(cap=4.0)),
                       ("TIDE동의시만", dict(gate=True)), ("TIDE동의+상한4", dict(gate=True, cap=4.0))):
            res += show(nm, apply_overlap(t1, l1, 1.0, **kw), apply_overlap(t2, l2, 1.0, **kw), caps=(0.5, 0.6))
        pl.DataFrame(res).write_csv(os.path.join(OUT, "exit_overlap_ddfix.csv"))
    if ph == "final":
        final_check(rows, rows26, t1, t2, B, B26)


def sim_trace(rows, risk):
    """sim_rows 와 같은 계산 + 청산마다 (시각, 자산, 행 번호, 손익률) 기록."""
    from combo_lab import CAP
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] +
                [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = 1.0; opn = {}; mg = 0.0; tr = []
    for t, k, i in ev:
        r = rows[i]
        if k == 1:
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            if r.get("wmul") is not None:
                w *= float(r["wmul"])
            amt = eq * risk[r["sl"]] * w
            if amt <= 0:
                continue
            m = amt / r["stop_pct"] / CAP[r["sym"]]; free = eq - mg
            if m > free:
                if free <= 0:
                    continue
                amt *= free / m; m = free
            opn[i] = (amt, m); mg += m
        elif i in opn:
            amt, m = opn.pop(i); mg -= m
            pnl = amt * r["net"]; tr.append((t, eq, i, pnl / eq)); eq = max(1e-9, eq + pnl)
    return tr, eq


def dd_anatomy(rows, risk, lab, base, label):
    """최대 낙폭 구간(고점→저점)의 손실을 종목·슬리브·묶음 확대 여부로 나눈다."""
    tr, _ = sim_trace(rows, risk)
    eqs = np.array([x[1] for x in tr] + [tr[-1][1] * (1 + tr[-1][3])])
    pk = np.maximum.accumulate(eqs); ddv = 1 - eqs / pk; j = int(ddv.argmax()); i0 = int(eqs[:j + 1].argmax())
    fmt = lambda u: str(np.datetime64(int(u), "us"))[:16]
    print(f"\n[{label}] 최대 낙폭 {ddv[j]:.1%}: {fmt(tr[i0][0])} → {fmt(tr[min(j, len(tr) - 1)][0])} (청산 {j - i0}건)")
    recs = []
    for t, e, i, pr in tr[i0:j]:
        r = rows[i]; up = float(r.get("wmul", 1.0)) / max(float(base[i].get("wmul", 1.0)), 1e-12)
        recs.append(dict(sym=r["sym"], sl=r["sl"], dir="롱" if r.get("long", True) else "숏",
                         grp="확대" if up > 1.2 else "그대로", day=fmt(t)[:10], lr=float(np.log1p(pr))))
    d = pl.DataFrame(recs)
    tot = d["lr"].sum()
    for keys in (["sym", "dir"], ["sl", "grp"], ["day"]):
        g = d.group_by(keys).agg(pl.len().alias("n"), (pl.col("lr").sum() / tot * 100).round(0).alias("낙폭기여%")).sort("낙폭기여%", descending=True)
        print(g.head(8))


def final_check(rows, rows26, t1, t2, B, B26, hours=48, tol=0.015):
    """최종 후보 = TIDE(DVOL 수정) + 점시간 겹침 α=1 (48h/1.5%). 부트스트랩·반기·거래소 재생."""
    import exchange_sim as X
    l1 = clusters(t1, B, hours, tol); l2 = clusters(t2, B26, hours, tol)
    c1 = apply_overlap(t1, l1, 1.0); c2 = apply_overlap(t2, l2, 1.0)
    g1 = apply_overlap(rows, clusters(rows, B, hours, tol), 1.0); g2 = apply_overlap(rows26, clusters(rows26, B26, hours, tol), 1.0)
    cands = [("기록", rows, rows26), ("TIDE(DVOL 수정)", t1, t2), ("기록+겹침α1", g1, g2), ("TIDE+겹침α1", c1, c2)]
    variants = []
    for n, a, b in cands:
        f = show(n, a, b, caps=(0.5, 0.6))
        variants.append((n, a, f[0]["배율"]))
    bs = PE.block_bootstrap(rows, variants)
    print(json.dumps(bs, ensure_ascii=False, indent=1))
    print(PE.half_year_table(t1, c1, t2, c2))
    for n, a, b in cands:
        k = [v[2] for v in variants if v[0] == n][0]
        risk = {s: v * k for s, v in PE.RISK_BASE.items()}
        for mode in ("ISO_MAX", "CROSS"):
            e, m, lq, pm = X.replay(a, B, risk, mode); e2, m2, lq2, pm2 = X.replay(b, B26, risk, mode)
            print(f"거래소 재생 {n:16s} k{k} {mode:8s} OOS {(e - 1) * 100:>11,.0f}% DD {m * 100:.0f}% 강제청산 {lq} 최대증거금 {pm:.2f} | "
                  f"2026 {(e2 - 1) * 100:>8,.0f}% DD {m2 * 100:.0f}% 강제청산 {lq2}", flush=True)


if __name__ == "__main__":
    main()
