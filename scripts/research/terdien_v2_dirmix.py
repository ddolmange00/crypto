"""방향 확률을 돌파 지속 모델에 얹기 (2026-10-25, 정민님 "지표나 데이터로 방향 좀만 예측 더하면 뭔가 될 거 같은데").
단독 방향 확률(terdien_v2_dirprob: 1일 AUC 0.520 · 1주 0.530)은 약하지만, 돌파 방향과 같은 쪽 기울기가 지속 판단에 더해지는지.
사전 등록(1회): 방향 확률 = 40종목 분기 워크포워드 표본 밖 p(1일 6봉 · 1주 42봉, 정답 기간 + 1일 차단) — 최근 창은 개발 전체로 학습한 모델.
  B = 사양 a 압축 41개 + a_dir6 · a_dir42 (= (p − 0.5) × 돌파 방향). A = 사양 a. 학습 · 매매 · 합격선 = terdien_v2_xtest 와 같음.
  주의: 방향 모델의 분기 표본 밖 p 는 돌파 모델의 같은 분기 시험 구간과 같은 학습 경계를 쓴다(둘 다 그 분기 이전 자료로만 학습).
사용: py -3.12 scripts/research/terdien_v2_dirmix.py
"""
import os
import sys

os.environ["TV2_TF"] = "240"; os.environ["TV2_UNIV"] = "all"; os.environ["TV2_BRK"] = "2p0_4p0"

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_dirprob as DP
import terdien_v2_panel as P
import terdien_v2_xtest as XT

os.environ["TV2_EXTRA"] = "0"


def dir_cols(seg_rows, dev, feats):
    """dev: 분기 표본 밖 p, seg_rows(최근): 개발 전체 모델."""
    out_dev = dev.select("sym", "t"); out_rc = seg_rows.select("sym", "t")
    for h in (6, 42):
        out_dev = out_dev.with_columns(pl.Series(f"dir{h}", DP.oos(dev, feats, h)))
        r = dev[f"f_ret{h}"].to_numpy(); ok = np.isfinite(r)
        m = HistGradientBoostingClassifier(**DP.CFG).fit(DP.mat(dev, feats)[ok], (r[ok] > 0).astype(float))
        out_rc = out_rc.with_columns(pl.Series(f"dir{h}", m.predict_proba(DP.mat(seg_rows, feats))[:, 1]))
        print(f"  방향 {h}봉 완료", flush=True)
    return out_dev, out_rc


def main():
    every = P.CORE + P.ALTS
    pd = DP.prep("dev", every); pr = DP.prep("recent", P.MAJOR)
    dfe = [f for f in DP.feats_of(pd) if f in pr.columns]
    ddev, drc = dir_cols(pr, pd, dfe)
    side = pl.col("brk48").cast(pl.Float64)
    add = lambda d, x: d.join(x, on=["sym", "t"], how="left").with_columns(a_dir6=(pl.col("dir6") - 0.5) * side, a_dir42=(pl.col("dir42") - 0.5) * side)
    dev = add(V.aligned(V.load("dev", every).filter(pl.col("brk48") != 0)), ddev)
    rc = add(V.aligned(V.load("recent", P.MAJOR).filter(pl.col("brk48") != 0)), drc)
    fa = V.compact(V.features(dev)); fb = fa + ["a_dir6", "a_dir42"]
    y = V.brk_label(dev); res = {}
    for tag, feats in (("A", fa), ("B", fb)):
        p = XT.dev_oos(dev, feats); ok = np.isfinite(p) & np.isfinite(y) & dev["sym"].is_in(P.MAJOR).to_numpy()
        tr = XT.trades(XT.frame(dev, p), "dev", f"dm{tag}")
        okd = np.isfinite(y); m = XT.fit(XT.mat(dev, feats)[okd], y[okd], feats)
        tr_r = XT.trades(XT.frame(rc, m.predict_proba(XT.mat(rc, feats))[:, 1]), "recent", f"dm{tag}")
        r = dict(auc_major=float(roc_auc_score(y[ok], p[ok])), dev=XT.stat(tr), first=XT.stat(tr.filter(pl.col("t") < XT.HALF)),
                 second=XT.stat(tr.filter(pl.col("t") >= XT.HALF)), book_dev=XT.book(tr, "dev"), recent=XT.stat(tr_r), book_recent=XT.book(tr_r, "recent"))
        res[tag] = r
        print(f"  {tag}: AUC 메이저 {r['auc_major']:.3f} | 개발 {r['dev']['n']}건 {r['dev']['avgR']:+.3f}R t {r['dev']['t']:.2f}"
              f" | 앞 {r['first']['avgR']:+.3f}R t {r['first']['t']:.2f} · 뒤 {r['second']['avgR']:+.3f}R t {r['second']['t']:.2f}"
              f" | 위험 2 % {r['book_dev']['eq']:.2f}배 낙폭 {r['book_dev']['mdd']*100:.1f}% | 최근(서술) {r['recent']['n']}건 {r['recent']['avgR']:+.3f}R {r['book_recent']['eq']:.2f}배", flush=True)
    a, b = res["A"], res["B"]
    ok = all(b[h]["avgR"] >= a[h]["avgR"] and b[h]["t"] >= a[h]["t"] for h in ("first", "second")) and \
        b["book_dev"]["eq"] > a["book_dev"]["eq"] and b["book_dev"]["mdd"] <= a["book_dev"]["mdd"] + 0.05
    print(f"  판정: {'합격' if ok else '불합격'}")
    res["pass"] = bool(ok)
    V.record_trial("dirmix", dict(h=[6, 42]), res)


if __name__ == "__main__":
    main()
