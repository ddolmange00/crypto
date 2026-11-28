"""새 정보원 시험 (2026-10-25, 정민님 "새 정보원 추가해도 좋다 · 수단방법 가리지 마"): 사양 a 돌파 지속 모델에 새 4H 특성을 더하면 나아지는가.
사전 등록(단계마다 1회 — 단계 = 그때까지 받은 원천, TV2_X_STAGE 로 기록):
  A = 사양 a 그대로(압축 41개, 40종목 학습 · 메이저 매매, 분기 워크포워드 표본 밖), B = A + 새 특성(a_xd_* · xn_*, 메이저만 값 있음).
  두 팔 모두 같은 코드 · 같은 학습 · 같은 매매(추세 규칙 1 · 직전 60일 상위 15 % · 손절 2 / +1R 뒤 4 ATR 추적 / 목표 20 ATR / 16일).
  재현 확인 = A 의 개발 표본 밖 p 가 oos_brk_compact.parquet 와 같아야 한다.
  합격선 = 개발 앞 절반(2021-08~2023-12) · 뒤 절반(2024-01~2025-09) 모두 B 거래당 R ≥ A 이고 t ≥ A,
           그리고 2022-08 이후 포트폴리오(위험 2 %)가 B 수익 > A · 시가평가 낙폭 ≤ A + 5 %p. 최근 창은 서술만(20회+ 본 창).
사용: TV2_TF=240 TV2_UNIV=all TV2_BRK=2p0_4p0 TV2_X_STAGE=<이름> python/.venv/Scripts/python.exe scripts/research/terdien_v2_xtest.py
"""
import os
import sys

os.environ.setdefault("TV2_TF", "240"); os.environ.setdefault("TV2_UNIV", "all"); os.environ.setdefault("TV2_BRK", "2p0_4p0")
os.environ["TV2_EXTRA"] = "1"

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_eval as EV
import terdien_v2_panel as P

TOP, RULE, R_BASE = 0.15, "1", 0.02
HALF = int(np.datetime64("2024-01-01").astype("datetime64[us]").astype(np.int64))
LO_BOOK = "2022-08-01"
STAGE_ONLY = {"spot": ("xd_basis", "xd_scvd", "xd_pcvd", "xd_cvd_div", "xn_spot_share")}


def fit(X, y, feats):
    return HistGradientBoostingClassifier(**dict(V.HGB_BRK, monotonic_cst=[V.MONO.get(f, 0) for f in feats])).fit(X, y)


def mat(d, feats):
    X = d.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    return X


def dev_oos(d, feats):
    """V.run_brk 와 같은 분기 워크포워드(학습분 값이 100개 미만인 열은 그 분기에서 제외)."""
    y = V.brk_label(d); t = d["t"].to_numpy(); X = mat(d, feats); p = np.full(len(d), np.nan)
    for lo, hi in V.quarters(int(t.max())):
        tr = (t < lo - V.PURGE) & np.isfinite(y); te = (t >= lo) & (t < hi)
        if tr.sum() < 3000 or not te.any():
            continue
        cols = np.isfinite(X[tr]).sum(0) >= 100
        p[te] = fit(X[tr][:, cols], y[tr], [f for f, k in zip(feats, cols) if k]).predict_proba(X[te][:, cols])[:, 1]
    return p


def frame(d, p):
    return d.select("sym", "t", "c", "atr", "entry", "brk48", *EV.CTX, *[c for c in d.columns if c.startswith(("yl_", "ys_"))]).with_columns(
        p=pl.Series(p), onset=pl.lit(True))


def trades(o, seg, tag):
    o = EV.trend_rule(o.filter(pl.col("sym").is_in(P.MAJOR)), RULE)
    fn = f"oos_x{tag}_{seg}.parquet"; o.write_parquet(os.path.join(P.OUT, fn))
    tr, _ = V.run_trades(p_file=os.path.join(P.OUT, fn), conf=-TOP, exit_cfg=EV.EXIT, seg=seg, out_name=f"trades_x{tag}_{seg}.parquet")
    return tr


def stat(tr):
    n = tr["net"].to_numpy()
    return dict(n=len(n), avgR=float(n.mean()) if len(n) else np.nan, t=float(n.mean() / n.std() * np.sqrt(len(n))) if len(n) > 1 else np.nan)


def book(tr, seg):
    a0, b0 = P.SEGS[seg]; a0 = LO_BOOK if seg == "dev" else a0
    tr = tr.filter(pl.col("t") >= int(np.datetime64(a0).astype("datetime64[us]").astype(np.int64)))
    syms = tr["sym"].unique().to_list()
    for s in syms:
        PE.CAP.setdefault(s, 10)
    rows = [dict(sl="BASE", sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"]) for q in tr.iter_rows(named=True)]
    o = PE.sim_book(sorted(rows, key=lambda r: r["t"]), {"BASE": R_BASE}, bars=PE.load_mtm_bars(syms, a0, b0), adv=PE.load_adv(syms, a0, b0), one_per_sym=False)
    yrs = (np.datetime64(b0) - np.datetime64(a0)).astype(int) / 365
    return dict(eq=float(o["eq"]), cagr=float(o["eq"] ** (1 / yrs) - 1), mdd=float(o["mdd_mtm"]))


def main():
    stage = os.environ.get("TV2_X_STAGE", "unnamed")
    every = P.CORE + P.ALTS
    dev = V.aligned(V.load("dev", every).filter(pl.col("brk48") != 0)); rc = V.aligned(V.load("recent").filter(pl.col("brk48") != 0))
    fa = V.compact(V.features(dev)); fb = fa + [c for c in dev.columns if c.startswith(("a_xd_", "xn_"))]  # 메이저만 값 → features() 의 절반 비움 제외 규칙을 거치지 않음
    if stage in STAGE_ONLY:  # 받기가 끝난 원천의 특성만(받는 중인 원천이 일부 기간에만 섞이지 않게)
        fb = [f for f in fb if f in fa or any(k in f for k in STAGE_ONLY[stage])]
    xs = [f for f in fb if f not in fa]
    cov = dev.filter(pl.col("sym").is_in(P.MAJOR)).select([pl.col(f).is_not_null().mean().alias(f) for f in xs]).row(0, named=True)
    print(f"[{stage}] 특성 A {len(fa)} · B {len(fb)} (+{len(xs)}) — 메이저 돌파 사건 값 채움률: " + " · ".join(f"{k} {v*100:.0f}%" for k, v in cov.items()), flush=True)
    y = V.brk_label(dev); res = dict(stage=stage, extra=xs)
    ref = pl.read_parquet(os.path.join(P.OUT, "oos_brk_compact.parquet")).select("sym", "t", p_ref="p")
    for tag, feats in (("A", fa), ("B", fb)):
        p = dev_oos(dev, feats); ok = np.isfinite(p) & np.isfinite(y); mj = dev["sym"].is_in(P.MAJOR).to_numpy() & ok
        o = frame(dev, p)
        if tag == "A":
            j = o.join(ref, on=["sym", "t"], how="inner").filter(pl.col("p").is_not_nan() & pl.col("p_ref").is_not_nan())
            print(f"  재현 확인(A ↔ 사양 a 파일): {j.height:,}행 최대 차이 {(j['p'] - j['p_ref']).abs().max():.2e}", flush=True)
        tr = trades(o, "dev", tag)
        m = np.isfinite(y) & ok
        r = dict(auc_all=float(roc_auc_score(y[m], p[m])), auc_major=float(roc_auc_score(y[mj], p[mj])), dev=stat(tr),
                 first=stat(tr.filter(pl.col("t") < HALF)), second=stat(tr.filter(pl.col("t") >= HALF)), book_dev=book(tr, "dev"))
        okd = np.isfinite(y)  # 최근 창: 개발 창 전체로 한 번 학습한 모델
        model = fit(mat(dev, feats)[okd], y[okd], feats)
        rc_feats = [f for f in feats if f in rc.columns]
        assert rc_feats == feats, f"최근 창에 없는 특성 {set(feats) - set(rc_feats)}"
        tr_r = trades(frame(rc, model.predict_proba(mat(rc, feats))[:, 1]), "recent", tag)
        r |= dict(recent=stat(tr_r), book_recent=book(tr_r, "recent"))
        res[tag] = r
        print(f"  {tag}: AUC 전체 {r['auc_all']:.3f} · 메이저 {r['auc_major']:.3f} | 개발 {r['dev']['n']}건 {r['dev']['avgR']:+.3f}R t {r['dev']['t']:.2f}"
              f" | 앞 {r['first']['n']}건 {r['first']['avgR']:+.3f}R t {r['first']['t']:.2f} · 뒤 {r['second']['n']}건 {r['second']['avgR']:+.3f}R t {r['second']['t']:.2f}"
              f" | 2022-08~ 위험 2 % {r['book_dev']['eq']:.2f}배 연 {r['book_dev']['cagr']*100:+.0f}% 낙폭 {r['book_dev']['mdd']*100:.1f}%"
              f" | 최근(서술) {r['recent']['n']}건 {r['recent']['avgR']:+.3f}R · {r['book_recent']['eq']:.2f}배", flush=True)
    a, b = res["A"], res["B"]
    ok = all(b[h]["avgR"] >= a[h]["avgR"] and b[h]["t"] >= a[h]["t"] for h in ("first", "second")) and \
        b["book_dev"]["eq"] > a["book_dev"]["eq"] and b["book_dev"]["mdd"] <= a["book_dev"]["mdd"] + 0.05
    res["pass"] = bool(ok)
    print(f"  판정: {'합격' if ok else '불합격'}")
    V.record_trial("xtest", dict(stage=stage, top=TOP, rule=RULE, r_base=R_BASE, extra=xs), res)


if __name__ == "__main__":
    main()
