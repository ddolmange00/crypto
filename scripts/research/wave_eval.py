"""WAVE-9 평가 단계 (2026-10-22) — 전략 코어는 scripts/research/minimax_wave.py.

phases: scan(패밀리×파라미터) · exit(청산 규칙) · mix(조합×사이징) · lam · myz(내 리지드 z) · final(최종+견고성)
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
from minimax_wave import (DAY, DISCOVERY, F_LIST, FAMILIES, L_MAX, M_IMP, P_LIST, RISK, SYMBOLS,
                          US, VALIDATION, WIN_2026, OOS, build_trades, my_features, my_z_scores,
                          rows_to_portfolio, scan_symbol)

def scan(panel):
    variants = {}
    for f_ret in F_LIST:
        for p_bars in P_LIST:
            for m_imp in M_IMP:
                for fams in (("W1",), ("W1", "W2"), ("W1", "W2", "W3"), ("W1", "W2", "W4"),
                             ("W1", "W2", "W3", "W4"), ("W4",)):
                    for gate_on in (True, False):
                        nm = f"f{f_ret:.2f}_P{p_bars}_m{m_imp}_{'+'.join(fams)}_g{'Y' if gate_on else 'N'}"
                        variants[nm] = build_trades(panel, f_ret, p_bars, m_imp, fams, gate_on)
    out = []
    for nm, rows in variants.items():
        if not rows:
            continue
        df = pl.DataFrame(rows)
        disc = df.filter((pl.col("t") >= DISCOVERY[0]) & (pl.col("t") < DISCOVERY[1]))
        val = df.filter((pl.col("t") >= VALIDATION[0]) & (pl.col("t") < VALIDATION[1]))
        out.append(dict(변형=nm, 패밀리=nm.split("_")[3], 건수=df.height,
                        발견n=disc.height, 발견R=float(disc["net"].mean()) if disc.height else None,
                        확인n=val.height, 확인R=float(val["net"].mean()) if val.height else None,
                        전체R=float(df["net"].mean()), 승률=float((df["net"] > 0).mean()),
                        R합=float(df["net"].sum())))
    df = pl.DataFrame(out).sort("R합", descending=True)
    df.write_csv(os.path.join(E.OUT, "mmx_wave_scan.csv"))
    print(df.head(30))
    return df, variants


def parse_variant(nm):
    """변형 이름 → (f_ret, p_bars, m_imp, families, gate_on)."""
    import re
    f_ret = float(re.search(r"f([\d.]+)_", nm).group(1))
    p_bars = int(re.search(r"_P(\d+)_", nm).group(1))
    m_imp = float(re.search(r"_m([\d.]+)_", nm).group(1))
    fams = tuple(re.search(r"_(W[1-4](?:\+W[1-4])*)_g", nm).group(1).split("+"))
    gate_on = nm.endswith("_gY")
    return f_ret, p_bars, m_imp, fams, gate_on


def top_phase(panel_oos, panel_2026, n=8):
    """스캔 상위 변형만 다시 만들어 포트폴리오로 평가 (전체 재계산 회피)."""
    df = pl.read_csv(os.path.join(E.OUT, "mmx_wave_scan.csv"))
    df = df.with_columns(pl.col("R합").cast(pl.Float64)).sort("R합", descending=True)
    names = [x for x in df["변형"].to_list()[:n]]
    vo, v26 = {}, {}
    for nm in names:
        args = parse_variant(nm)
        vo[nm] = build_trades(panel_oos, *args)
        v26[nm] = build_trades(panel_2026, *args)
        print(f"  {nm}: {len(vo[nm])}건 / 2026 {len(v26[nm])}건")
    return portfolio(panel_oos, panel_2026, vo, v26, pick=names)


def exit_phase(panel_oos, panel_2026, sig_variants=None, top_n=3):
    """청산 규칙 비교 — 저장소가 검증한 '고정 2ATR·3R·무트레일' vs 내가 만든 구조적 손절·볼 트레일."""
    if sig_variants is None:
        df = pl.read_csv(os.path.join(E.OUT, "mmx_wave_scan.csv"))
        df = df.with_columns(pl.col("R합").cast(pl.Float64)).sort("R합", descending=True)
        sig_variants = df["변형"].to_list()[:top_n]
    out = []
    for nm in sig_variants:
        args = parse_variant(nm)
        for exit_kind in ("struct", "atr2"):
            for trail_on in (True, False):
                r1 = build_trades(panel_oos, *args, exit_kind=exit_kind, trail_on=trail_on)
                r2 = build_trades(panel_2026, *args, exit_kind=exit_kind, trail_on=trail_on)
                p1 = rows_to_portfolio(r1, panel_oos)
                p2 = rows_to_portfolio(r2, panel_2026)
                fr = PE.frontier_rows(p1, p2, RISK)
                d1 = pl.DataFrame(r1); d2 = pl.DataFrame(r2)
                disc = d1.filter((pl.col("t") >= DISCOVERY[0]) & (pl.col("t") < DISCOVERY[1])) if d1.height else d1
                val = d1.filter((pl.col("t") >= VALIDATION[0]) & (pl.col("t") < VALIDATION[1])) if d1.height else d1
                row = dict(변형=nm, 청산=f"{exit_kind}/trail={'Y' if trail_on else 'N'}", 건수=d1.height,
                           발견R=float(disc["net"].mean()) if d1.height and disc.height else None,
                           확인R=float(val["net"].mean()) if d1.height and val.height else None,
                           R합=float(d1["net"].sum()) if d1.height else 0.0)
                if fr:
                    row.update(수익=fr[0]["수익"], 낙폭=fr[0]["낙폭"], 배율=fr[0]["배율"],
                               y2026=fr[0]["y2026"], 낙폭2026=fr[0]["낙폭2026"])
                out.append(row)
                print(row)
    df = pl.DataFrame(out)
    df.write_csv(os.path.join(E.OUT, "mmx_wave_exits.csv"))
    return df


def lam_phase(panel_oos, panel_2026, top_n=2):
    """물량 배율 λ 스윕 — TIDE9 정합도 배수가 얼마나 사이징을 dragged 하는지."""
    df = pl.read_csv(os.path.join(E.OUT, "mmx_wave_scan.csv"))
    df = df.with_columns(pl.col("R합").cast(pl.Float64)).sort("R합", descending=True)
    names = df["변형"].to_list()[:top_n]
    out = []
    for nm in names:
        args = parse_variant(nm)
        r1 = build_trades(panel_oos, *args, exit_kind="atr2", trail_on=False)
        r2 = build_trades(panel_2026, *args, exit_kind="atr2", trail_on=False)
        for lam in (0.0, 1.0, 2.0, 3.0, 5.0):
            p1 = rows_to_portfolio(r1, panel_oos, lam=lam)
            p2 = rows_to_portfolio(r2, panel_2026, lam=lam)
            fr = PE.frontier_rows(p1, p2, RISK)
            if not fr:
                continue
            f = fr[0]
            row = dict(변형=nm, λ=lam, 배율=f["배율"], 수익=f["수익"], 낙폭=f["낙폭"],
                       y2026=f["y2026"], 낙폭2026=f["낙폭2026"])
            out.append(row)
            print(row)
    pl.DataFrame(out).write_csv(os.path.join(E.OUT, "mmx_wave_lambda.csv"))
    return out


def mix_phase(panel_oos, panel_2026, f_ret=0.5, p_bars=12, m_imp=1.6):
    """패밀리 조합 × 사이징 형태(연속 mult / z 분산) × λ — 다각화와 사이징 축의 효과."""
    combos = [("W1+W2+W4", ("W1", "W2", "W4")), ("W1+W2+W4+W5", ("W1", "W2", "W4", "W5")),
              ("W1+W2+W5", ("W1", "W2", "W5")), ("W4+W5", ("W4", "W5"))]
    out = []
    for nm, fams in combos:
        r1 = build_trades(panel_oos, f_ret, p_bars, m_imp, fams, True, exit_kind="atr2", trail_on=False)
        TP.set_window("2026-05-15", "2026-10-19")
        r2 = build_trades(panel_2026, f_ret, p_bars, m_imp, fams, True, exit_kind="atr2", trail_on=False,
                          pat_tag="_2026")
        TP.set_window("2022-08-01", "2025-03-26")
        d1 = pl.DataFrame(r1) if r1 else None
        for mode, lams in (("mult", (1.0, 2.0, 3.0, 4.0)), ("z", (0.25, 0.5, 1.0, 1.5))):
            for lam in lams:
                p1 = rows_to_portfolio(r1, panel_oos, lam=lam, mode=mode)
                p2 = rows_to_portfolio(r2, panel_2026, lam=lam, mode=mode)
                fr = PE.frontier_rows(p1, p2, RISK)
                if not fr:
                    continue
                f = fr[0]
                row = dict(조합=nm, 사이징=mode, λ=lam, 건수=len(r1), 거래수2026=len(r2), 배율=f["배율"],
                           수익=f["수익"], 낙폭=f["낙폭"], y2026=f["y2026"], 낙폭2026=f["낙폭2026"],
                           R합=float(d1["net"].sum()) if d1 is not None else 0.0)
                out.append(row)
                print(row)
    pl.DataFrame(out).write_csv(os.path.join(E.OUT, "mmx_wave_mix.csv"))
    return out


def myz_phase(panel_oos, panel_2026, f_ret=0.5, p_bars=12, m_imp=1.6, fams=("W1", "W2", "W4", "W5")):
    """내 리지드 z 로 WAVE 북을 사이징한다 — 피처 집합별(9축만 / +CFTC / +기본19) 비교."""
    r1 = build_trades(panel_oos, f_ret, p_bars, m_imp, fams, True, exit_kind="atr2", trail_on=False)
    TP.set_window("2026-05-15", "2026-10-19")
    r2 = build_trades(panel_2026, f_ret, p_bars, m_imp, fams, True, exit_kind="atr2", trail_on=False,
                      pat_tag="_2026")
    TP.set_window("2022-08-01", "2025-03-26")
    sets = {"9축만": dict(use_base=False, use_new=False),
            "9축+CFTC8": dict(use_base=False, use_new=True),
            "9축+CFTC8+기본19": dict(use_base=True, use_new=True)}
    out = []
    for label, fk in sets.items():
        z1 = my_z_scores(r1, panel_oos, feat_kw=fk)
        z2 = my_z_scores(r2, panel_2026, frozen_until=US("2025-03-27"), train=r1, train_panel=panel_oos,
                         feat_kw=fk)
        for lab, rr, zz in (("OOS", r1, z1), ("2026", r2, z2)):
            if not zz:
                continue
            xs, ys = [], []
            for gi, r in enumerate(rr):
                k = (r["sym"], int(r["t"]), r.get("fam", "W"), gi)
                if k in zz:
                    xs.append(zz[k]); ys.append(r["net"])
            if len(xs) > 30:
                print(f"  [{label}] {lab}: z-결과 상관 {np.corrcoef(xs, ys)[0, 1]:+.3f} (n={len(xs)})")
        p1 = rows_to_portfolio(r1, panel_oos, lam=1.0, mode="myz", zmap=z1)
        p2 = rows_to_portfolio(r2, panel_2026, lam=1.0, mode="myz", zmap=z2)
        for lam in (0.5, 1.0, 1.5, 2.0, 3.0):
            p1 = rows_to_portfolio(r1, panel_oos, lam=lam, mode="myz", zmap=z1)
            p2 = rows_to_portfolio(r2, panel_2026, lam=lam, mode="myz", zmap=z2)
            fr = PE.frontier_rows(p1, p2, RISK)
            if not fr:
                continue
            f = fr[0]
            row = dict(피처=label, λ=lam, 배율=f["배율"], 수익=f["수익"], 낙폭=f["낙폭"],
                       y2026=f["y2026"], 낙폭2026=f["낙폭2026"])
            out.append(row)
            print(row)
    pl.DataFrame(out).write_csv(os.path.join(E.OUT, "mmx_wave_myz.csv"))
    return out


def paired_bootstrap(book_a, book_b, k_a, k_b, n=400, seed=20261022):
    """시간 분기 블록 짝지음 부트스트랩 — 두 북(서로 다른 거래집합)을 같은 분기 선택으로 재표본."""
    q0 = US("2023-02-01")
    qs = [(q0 + i * 91 * DAY, q0 + (i + 1) * 91 * DAY) for i in range(8)]
    def by_q(rows):
        out = []
        for a, b in qs:
            out.append([r for r in rows if a <= r["t"] < b])
        return [x for x in out if x]
    A, B = by_q(book_a), by_q(book_b)
    rng = np.random.default_rng(seed)
    ra, rb = [], []
    for _ in range(n):
        pa = rng.integers(0, len(A), len(A)); pb = rng.integers(0, len(B), len(B))
        sa = [r for i in pa for r in A[i]]
        sb = [r for i in pb for r in B[i]]
        ea, _, _, _ = PE.sim_rows(sa, {a: b * k_a for a, b in PE.RISK_BASE.items()})
        eb, _, _, _ = PE.sim_rows(sb, {a: b * k_b for a, b in RISK.items()})
        ra.append((ea - 1) * 100); rb.append((eb - 1) * 100)
    ra, rb = np.array(ra), np.array(rb)
    return {"기준 (기록)": dict(p10=float(np.percentile(ra, 10)), p50=float(np.percentile(ra, 50)),
                                 p90=float(np.percentile(ra, 90)), 손실확률=float((ra <= 0).mean())),
            "WAVE-9": dict(p10=float(np.percentile(rb, 10)), p50=float(np.percentile(rb, 50)),
                           p90=float(np.percentile(rb, 90)), 손실확률=float((rb <= 0).mean())),
            "차이 p50": float(np.percentile(rb - ra, 50))}


def final_phase(panel_oos, panel_2026, f_ret=0.5, p_bars=12, m_imp=1.6,
                fams=("W1", "W2", "W4", "W5"), lam=0.5, feat_kw=None):
    """최종 구성: WAVE 북 + 내 리지드 z(9축+CFTC8+기본19). 부트스트랩·반기·k곡선."""
    feat_kw = feat_kw or dict(use_base=True, use_new=True)
    r1 = build_trades(panel_oos, f_ret, p_bars, m_imp, fams, True, exit_kind="atr2", trail_on=False)
    TP.set_window("2026-05-15", "2026-10-19")
    r2 = build_trades(panel_2026, f_ret, p_bars, m_imp, fams, True, exit_kind="atr2", trail_on=False,
                      pat_tag="_2026")
    TP.set_window("2022-08-01", "2025-03-26")
    z1 = my_z_scores(r1, panel_oos, feat_kw=feat_kw)
    z2 = my_z_scores(r2, panel_2026, frozen_until=US("2025-03-27"), train=r1, train_panel=panel_oos,
                     feat_kw=feat_kw)
    p1 = rows_to_portfolio(r1, panel_oos, lam=lam, mode="myz", zmap=z1)
    p2 = rows_to_portfolio(r2, panel_2026, lam=lam, mode="myz", zmap=z2)
    base_rows, base_rows26 = PE.base_rows()
    fb = PE.frontier_rows(base_rows, base_rows26, PE.RISK_BASE)[0]
    fs = PE.frontier_rows(p1, p2, RISK)[0]
    print("\n=== 기준(기록) vs WAVE-9(내 전략) ===")
    print("기준:", {k: round(float(v), 1) for k, v in fb.items()})
    print("WAVE:", {k: round(float(v), 1) for k, v in fs.items()})
    print("\n=== 분기 블록 부트스트랩(400회, 시간 분기 짝지음) ===")
    bs = paired_bootstrap(base_rows, p1, fb["배율"], fs["배율"])
    print(json.dumps(bs, ensure_ascii=False, indent=2))
    json.dump(bs, open(os.path.join(E.OUT, "mmx_wave_bootstrap.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print("\n=== 반기별 ===")
    hy = wave_half_year(base_rows, p1, base_rows26, p2)
    print(hy)
    hy.write_csv(os.path.join(E.OUT, "mmx_wave_halfyear.csv"))
    print("\n=== k 스윕 ===")
    kc = wave_k_curve(base_rows, p1, base_rows26, p2)
    kc.write_csv(os.path.join(E.OUT, "mmx_wave_kcurve.csv"))
    print(kc.filter(pl.col("k") >= 0.4))
    return bs, hy, kc


def wave_half_year(rows_base, rows_smr, rows26_base, rows26_smr):
    """반기별 성과 (WAVE 북은 별도 리스크 맵 사용)."""
    out = []
    for a, b in [("2023-02-01", "2023-07-01"), ("2023-07-01", "2024-01-01"), ("2024-01-01", "2024-07-01"),
                 ("2024-07-01", "2025-01-01"), ("2025-01-01", "2025-03-26")]:
        ua, ub = US(a), US(b)
        sb = [r for r in rows_base if ua <= r["t"] < ub]
        ss = [r for r in rows_smr if ua <= r["t"] < ub]
        e1, m1, _, _ = PE.sim_rows(sb, PE.RISK_BASE)
        e2, m2, _, _ = PE.sim_rows(ss, RISK)
        t26b = [r for r in rows26_base if ua <= r["t"] < ub]
        t26s = [r for r in rows26_smr if ua <= r["t"] < ub]
        e3, m3, _, _ = PE.sim_rows(t26b, PE.RISK_BASE)
        e4, m4, _, _ = PE.sim_rows(t26s, RISK)
        out.append(dict(구간=f"{a[:7]}~{b[:7]}", 건수=len(sb), 기준수익=(e1 - 1) * 100, 기준낙폭=m1 * 100,
                        WAVE수익=(e2 - 1) * 100, WAVE낙폭=m2 * 100,
                        y2026기준=(e3 - 1) * 100, y2026WAVE=(e4 - 1) * 100))
    return pl.DataFrame(out)


def wave_k_curve(rows_base, rows_smr, rows26_base, rows26_smr):
    out = []
    for k in np.round(np.arange(0.2, 4.01, 0.1), 2):
        rb = {a: b * k for a, b in PE.RISK_BASE.items()}
        rw = {a: b * k for a, b in RISK.items()}
        eb, mb, _, _ = PE.sim_rows(rows_base, rb)
        es, ms, _, _ = PE.sim_rows(rows_smr, rw)
        e2b, _, _, _ = PE.sim_rows(rows26_base, rb)
        e2s, _, _, _ = PE.sim_rows(rows26_smr, rw)
        out.append(dict(k=k, 기준수익=(eb - 1) * 100, 기준낙폭=mb * 100, WAVE수익=(es - 1) * 100,
                        WAVE낙폭=ms * 100, y2026기준=(e2b - 1) * 100, y2026WAVE=(e2s - 1) * 100))
    return pl.DataFrame(out)


def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "all"
    p_oos = os.path.join(E.OUT, "mmx_tide_panel.parquet")
    p_26 = os.path.join(E.OUT, "mmx_tide_panel_2026.parquet")
    if phase in ("scan", "all"):
        df, variants = scan(pl.read_parquet(p_oos))
    if phase in ("top",):
        top_phase(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("exit",):
        exit_phase(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("lam",):
        lam_phase(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("mix",):
        mix_phase(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("myz",):
        myz_phase(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("final",):
        final_phase(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("portfolio", "all"):
        top_phase(pl.read_parquet(p_oos), pl.read_parquet(p_26))


if __name__ == "__main__":
    main()



