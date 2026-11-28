"""단기·중기·장기 방향 확률 (2026-10-25, 정민님 "데이터 지표들 현황 보고 롱숏 확률 판단 안 되나, 단·중·장기적 판단").
4H 봉 마감마다 그 시각에 알려진 특성(4H 패널 전 열, 변화 dy_ 제외)으로 P(H 뒤 종가 > 지금 종가)를 낸다. H = 1일(6봉) · 1주(42봉) · 1개월(180봉).
학습 = 40종목 분기 워크포워드(학습 행은 시험 분기 시작 − H − 1일 이전만 = 정답 기간 겹침 차단), 판정 = 메이저 12종.
보는 것(사전 등록 1회): ① AUC ② 확률 구간별 실제 상승 비율(보정) ③ 상위·하위 20 % 의 H 뒤 수익(겹치지 않게 H 봉 간격 표본, 종목·시각 블록 t).
  쓸모 기준 = 개발 표본 밖 AUC ≥ 0.55 이고 상위 20 % − 하위 20 % 수익 차의 t > 3, 앞(~2023)·뒤(2024~) 같은 부호. 최근 창은 서술.
현재 판단: 개발 + 최근(정답이 있는 행) 전체로 학습한 모델을 최근 패널 마지막 봉(메이저)에 적용.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_dirprob.py
"""
import os
import sys

os.environ["TV2_TF"] = "240"; os.environ["TV2_UNIV"] = "all"; os.environ["TV2_EXTRA"] = "0"

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_panel as P

HORIZONS = {"1일": 6, "1주": 42, "1개월": 180}
HALF = int(np.datetime64("2024-01-01").astype("datetime64[us]").astype(np.int64))
H4 = 240 * 60 * 10**6
CFG = dict(max_iter=300, learning_rate=0.04, max_leaf_nodes=31, min_samples_leaf=500, l2_regularization=1.0, max_features=0.5,
           early_stopping=False, random_state=20261025)


def prep(seg, syms):
    d = V.load(seg, syms).sort(["sym", "t"])
    return d.with_columns([(pl.col("c").shift(-h).over("sym") / pl.col("c") - 1).alias(f"f_ret{h}") for h in HORIZONS.values()])


def feats_of(d):
    return [f for f in V.features(d) if not f.startswith("dy_") and f not in ("brk48",)]


def mat(d, feats):
    X = d.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    return X


def oos(d, feats, h):
    r = d[f"f_ret{h}"].to_numpy(); y = np.where(np.isfinite(r), (r > 0).astype(float), np.nan); t = d["t"].to_numpy()
    X = mat(d, feats); p = np.full(len(d), np.nan); gap = h * H4 + V.DAY
    for lo, hi in V.quarters(int(t.max())):
        tr = (t < lo - gap) & np.isfinite(y); te = (t >= lo) & (t < hi)
        if tr.sum() < 20000 or not te.any():
            continue
        cols = np.isfinite(X[tr]).sum(0) >= 1000
        p[te] = HistGradientBoostingClassifier(**CFG).fit(X[tr][:, cols], y[tr]).predict_proba(X[te][:, cols])[:, 1]
    return p


def judge(d, p, h, label):
    r = d[f"f_ret{h}"].to_numpy(); mj = d["sym"].is_in(P.MAJOR).to_numpy(); ok = mj & np.isfinite(p) & np.isfinite(r)
    y = (r > 0).astype(float)
    auc = roc_auc_score(y[ok], p[ok])
    q = pl.DataFrame(dict(p=p[ok], up=y[ok], r=r[ok]))
    cal = q.with_columns(b=(pl.col("p") * 10).floor().clip(2, 7) / 10).group_by("b").agg(n=pl.len(), p=pl.col("p").mean(), up=pl.col("up").mean(), r=pl.col("r").mean()).sort("b")
    # 겹치지 않는 표본: 종목마다 h 봉 간격, 상위·하위 20 % 는 같은 시각 단면이 아니라 표본 밖 p 의 기간 전체 분위
    s = d.with_columns(p=pl.Series(p)).filter(pl.col("sym").is_in(P.MAJOR) & pl.col("p").is_not_nan() & pl.col(f"f_ret{h}").is_not_nan())
    s = s.with_columns(k=pl.int_range(pl.len()).over("sym")).filter(pl.col("k") % h == 0)
    hi, lo = s["p"].quantile(0.8), s["p"].quantile(0.2)
    out = dict(auc=float(auc))
    for nm, part in (("전체", s), ("앞", s.filter(pl.col("t") < HALF)), ("뒤", s.filter(pl.col("t") >= HALF))):
        a = part.filter(pl.col("p") >= hi)[f"f_ret{h}"].to_numpy(); b = part.filter(pl.col("p") <= lo)[f"f_ret{h}"].to_numpy()
        if len(a) < 5 or len(b) < 5:
            out[nm] = None; continue
        diff = a.mean() - b.mean(); se = np.sqrt(a.var() / len(a) + b.var() / len(b))
        out[nm] = dict(n_hi=len(a), n_lo=len(b), hi=float(a.mean()), lo=float(b.mean()), diff=float(diff), t=float(diff / se), base=float(part[f"f_ret{h}"].mean()))
    print(f"  [{label} {h}봉] AUC {auc:.3f}")
    print("    확률 구간 → 실제 상승 비율: " + " · ".join(f"{b:.1f}대 {u*100:.0f}%({n:,})" for b, n, _, u, _ in cal.iter_rows()))
    for nm in ("전체", "앞", "뒤"):
        o = out[nm]
        if o:
            print(f"    {nm}: 상위 20 % {o['hi']*100:+.2f}% ({o['n_hi']}) · 하위 20 % {o['lo']*100:+.2f}% ({o['n_lo']}) · 차 {o['diff']*100:+.2f}%p t {o['t']:.2f} · 평균 {o['base']*100:+.2f}%")
    out["cal"] = cal.to_dicts()
    return out


def main():
    every = P.CORE + P.ALTS
    dev = prep("dev", every); rc = prep("recent", P.MAJOR)
    feats = [f for f in feats_of(dev) if f in rc.columns]
    print(f"개발 {dev.height:,}행 · 최근 {rc.height:,}행 · 특성 {len(feats)}", flush=True)
    res = {}; now = []
    last = rc.group_by("sym").agg(pl.all().sort_by("t").last())
    for name, h in HORIZONS.items():
        print(f"\n== {name} 뒤 방향 ==", flush=True)
        p = oos(dev, feats, h)
        r = dict(dev=judge(dev, p, h, "개발 표본 밖"))
        y = np.where(np.isfinite(dev[f"f_ret{h}"].to_numpy()), (dev[f"f_ret{h}"].to_numpy() > 0).astype(float), np.nan); ok = np.isfinite(y)
        m = HistGradientBoostingClassifier(**CFG).fit(mat(dev, feats)[ok], y[ok])
        r["recent"] = judge(rc, m.predict_proba(mat(rc, feats))[:, 1], h, "최근(서술)")
        both = pl.concat([dev, rc], how="diagonal_relaxed"); yb = both[f"f_ret{h}"].to_numpy(); okb = np.isfinite(yb)
        mb = HistGradientBoostingClassifier(**CFG).fit(mat(both, feats)[okb], (yb[okb] > 0).astype(float))
        now.append(last.select("sym", "t", "c").with_columns(pl.Series(name, mb.predict_proba(mat(last, feats))[:, 1])))
        res[name] = r
    cur = now[0]
    for x in now[1:]:
        cur = cur.join(x.select("sym", *[c for c in x.columns if c in HORIZONS]), on="sym")
    print(f"\n== 현재 판단(최근 패널 마지막 봉 {str(np.datetime64(int(cur['t'].max()), 'us'))[:16]} UTC) ==")
    for row in cur.sort("sym").iter_rows(named=True):
        print("  " + row["sym"].ljust(5) + " · ".join(f"{k} 상승 {row[k]*100:.0f}%" for k in HORIZONS))
    cur.write_parquet(os.path.join(P.OUT, "dirprob_now.parquet"))
    V.record_trial("dirprob", dict(horizons=HORIZONS, cfg=CFG, feats=len(feats)), {k: {s: {kk: vv for kk, vv in v.items() if kk != "cal"} for s, v in r.items()} for k, r in res.items()})


if __name__ == "__main__":
    main()
