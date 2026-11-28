"""TERDIEN V2 큰 움직임 직전 연구 (2026-10-25, 정민님 "평균 이상 변화가 나오기 직전 어떤 데이터가 어떻게 변했는지, 뭘로
예측했으면 잡을 수 있었는지 쫙 학습"). 패널 = terdien_v2_panel.py (TV2_TF=240: 4시간 봉, 패턴 특성 포함).

사건: 기준 봉 i 마감 뒤 FWD 봉 종가 변화 |f_ret| ≥ BIG × ATR(i) — 위 = 큰 상승, 아래 = 큰 하락. '시작점' = 직전 FWD 봉 안에
  같은 방향 사건이 없던 첫 봉(이미 진행 중인 움직임의 중간 봉을 빼기 위해).
1) 직전 변화: 특성마다 시작점 직전 0..6봉의 평균을 전체 봉 평균과 비교(표준화 차이 d = (평균_사건 − 평균_전체)/표준편차_전체).
   한 특성의 단독 판별력 = AUC(사건 대 나머지). 표 = 상위 특성과 시차별 경로.
2) 예측: 3분류(큰 상승 / 큰 하락 / 없음) HistGradientBoosting, 분기 워크포워드(purge = FWD 봉 + 1일). 확신 상위 몇 %만
   골랐을 때 실제로 큰 움직임이었던 비율(정밀도)과 전체 큰 움직임 중 잡은 비율(재현율).
출력: data/research_v3/terdien_v2/study_<FWD>.parquet(특성별 표) · 콘솔 표 · trials.jsonl 에 1행.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_study.py [FWD] [BIG]
"""
import os
import sys

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_panel as P

FWD = int(sys.argv[1]) if len(sys.argv) > 1 else 12
BIG = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0  # ATR 배수 — 4H ATR × 3 ≈ 2일 안 4~6 % # unverified initial
LAGS = range(0, 7)


def events(d):
    r = d[f"f_ret{FWD}"].to_numpy(); s = d["sym"].to_numpy()
    up = r >= BIG; dn = r <= -BIG
    on_up = up.copy(); on_dn = dn.copy()
    for k in range(1, FWD + 1):  # 같은 종목 직전 FWD 봉에 같은 방향 사건이 있으면 시작점 아님
        same = np.r_[np.zeros(k, bool), s[k:] == s[:-k]]
        on_up &= ~(np.r_[np.zeros(k, bool), up[:-k]] & same)
        on_dn &= ~(np.r_[np.zeros(k, bool), dn[:-k]] & same)
    valid = np.isfinite(r)
    return on_up & valid, on_dn & valid, valid


def precursor_table(d, feats, on_up, on_dn, valid):
    rows = []
    s = d["sym"].to_numpy()
    for f in feats:
        x = d[f].cast(pl.Float64).to_numpy(); ok = valid & np.isfinite(x)
        if ok.sum() < 1000:
            continue
        mu, sd = x[ok].mean(), x[ok].std()
        if not sd > 0:
            continue
        rec = dict(feat=f)
        for nm, ev in (("up", on_up), ("dn", on_dn)):
            prof = []
            for lag in LAGS:  # 사건 시작 봉에서 lag 봉 전의 값
                idx = np.nonzero(ev)[0] - lag
                idx = idx[(idx >= 0)]
                idx = idx[s[idx] == s[idx + lag]]
                xv = x[idx]; xv = xv[np.isfinite(xv)]
                prof.append((xv.mean() - mu) / sd if len(xv) else np.nan)
            rec[f"{nm}_d0"] = prof[0]; rec[f"{nm}_path"] = [round(float(p), 3) for p in prof]
            e = ev[ok]
            rec[f"{nm}_auc"] = float(roc_auc_score(e, x[ok])) if 0 < e.sum() < len(e) else np.nan
        rows.append(rec)
    return pl.DataFrame(rows)


def predict(d, feats, on_up, on_dn, valid):
    y = np.where(on_up, 1, np.where(on_dn, 2, 0)).astype(np.int8)
    X = d.select(feats).cast(pl.Float64).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    t = d["t"].to_numpy(); P_ = np.full((len(d), 3), np.nan)
    purge = FWD * P.BAR * 60 * 10**6 + V.DAY
    for lo, hi in V.quarters(int(t.max())):
        tr = (t < lo - purge) & valid; te = (t >= lo) & (t < hi)
        if tr.sum() < 20000 or not te.any():
            continue
        cols = np.isfinite(X[tr]).sum(0) >= 100
        m = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=200, class_weight=None)).fit(X[tr][:, cols], y[tr])
        P_[te] = m.predict_proba(X[te][:, cols])
    out = {}
    for k, nm in ((1, "큰 상승"), (2, "큰 하락")):
        ok = np.isfinite(P_[:, k]) & valid
        pk, yk = P_[ok, k], (y[ok] == k)
        base = yk.mean(); o = np.argsort(-pk); res = []
        for cov in (0.005, 0.01, 0.02, 0.05, 0.1):
            n = max(1, int(len(o) * cov)); hit = yk[o[:n]]
            res.append(dict(coverage=cov, n=n, precision=float(hit.mean()), lift=float(hit.mean() / base), recall=float(hit.sum() / yk.sum())))
        out[nm] = dict(base=float(base), auc=float(roc_auc_score(yk, pk)), table=res)
    return out, P_


def main():
    d = V.load("dev")
    d = d.filter(pl.col(f"f_ret{FWD}").is_not_null())
    feats = V.features(d)
    if os.environ.get("TV2_FEATS") == "dyn":  # 변화 특성만(순간 수준값 제외) + 시각
        feats = [f for f in feats if f.startswith("dy_")] + ["dow", "hour"]
    print(f"특성 {len(feats)}개 ({os.environ.get('TV2_FEATS', 'all')})")
    on_up, on_dn, valid = events(d)
    print(f"4H 봉 {valid.sum():,} · 종목 {d['sym'].n_unique()} · 큰 상승 시작점 {on_up.sum():,} ({on_up.sum()/valid.sum()*100:.1f}%) · "
          f"큰 하락 시작점 {on_dn.sum():,} ({on_dn.sum()/valid.sum()*100:.1f}%) · 기준 {FWD}봉 안 |종가 변화| ≥ {BIG} ATR")
    tab = precursor_table(d, feats, on_up, on_dn, valid)
    tab.write_parquet(os.path.join(P.OUT, f"study_{P.TAG}{FWD}{os.environ.get('TV2_FEATS', '')}.parquet"))
    for nm in ("up", "dn"):
        top = tab.with_columns(s=(pl.col(f"{nm}_auc") - 0.5).abs()).sort("s", descending=True).head(25)
        print(f"\n## {'큰 상승' if nm == 'up' else '큰 하락'} 직전 — 단독 판별력 상위 25 (AUC · 직전 0봉 d · 0→6봉 전 경로 d)")
        for r in top.iter_rows(named=True):
            print(f"  {r['feat']:18s} AUC {r[f'{nm}_auc']:.3f}  d0 {r[f'{nm}_d0']:+.2f}  경로 {r[f'{nm}_path']}")
    res, pr = predict(d, feats, on_up, on_dn, valid)
    keep = [c for c in d.columns if c.startswith(("yl_", "ys_", "f_"))]
    oos = d.select("sym", "t", "c", "atr", "entry", *keep).with_columns(p_up=pl.Series(pr[:, 1]), p_dn=pl.Series(pr[:, 2]))
    oos.write_parquet(os.path.join(P.OUT, f"oos_big_{P.TAG}{FWD}{os.environ.get('TV2_FEATS', '')}.parquet"))
    # 매매로 본 값: 상승 확률 − 하락 확률 상위 구간의 실제 다음 FWD 봉 변화(ATR)와 손절 2 · 목표 4 ATR 결과
    o = oos.filter(pl.col("p_up").is_not_nan()).with_columns(edge=pl.col("p_up") - pl.col("p_dn"))
    for nm, side in (("롱", 1), ("숏", -1)):
        q = o.sort("edge", descending=(side > 0))
        for cov in (0.005, 0.01, 0.02, 0.05):
            k = int(q.height * cov); g = q.head(k)
            y = (g["yl_2p0_4p0"] if side > 0 else g["ys_2p0_4p0"]).to_numpy()
            r = (side * g[f"f_ret{FWD}"]).to_numpy()
            print(f"  {nm} 상위 {cov*100:.1f}% n={k:,}  다음 {FWD}봉 평균 {np.nanmean(r):+.2f} ATR · 목표4/손절2 성공 {(y == 1).mean()*100:.1f}% 손절 {(y == -1).mean()*100:.1f}%")
    for nm, r in res.items():
        print(f"\n## 예측 {nm}: 기본 비율 {r['base']*100:.2f}% · AUC {r['auc']:.3f}")
        for x in r["table"]:
            print(f"  상위 {x['coverage']*100:>4.1f}%  n={x['n']:>5,}  정밀도 {x['precision']*100:5.1f}%  (기본의 {x['lift']:.1f}배)  재현율 {x['recall']*100:4.1f}%")
    V.record_trial("study", dict(fwd=FWD, big=BIG, tf=P.BAR, feats=len(feats), syms=d["sym"].n_unique()),
                   {k: dict(auc=v["auc"], top1=v["table"][1]["precision"]) for k, v in res.items()})


if __name__ == "__main__":
    main()
