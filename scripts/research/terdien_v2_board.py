"""메이저 현황판 (2026-10-25, 정민님 "ㄱㄱ" — §18 결론: 방향 단독 확률은 안 맞고(AUC 0.52), 시점(큰 움직임 임박)과 돌파 뒤 지속은 맞는다).
종목마다 4H 마지막 마감 봉 기준 세 가지:
  ① 큰 움직임 임박: P(다음 12봉(2일) 안 종가 변화 |Δ| ≥ 3 ATR) — 40종목 개발 창 학습, 확률은 개발 표본 밖 예측으로 보정(등위 회귀).
  ② 선: 위 = 직전 48봉 고가 최대, 아래 = 저가 최소(사양 a 돌파선), 지금 가격에서 ATR 거리.
  ③ 선을 깨면 이어질 확률: 닿는 순간 모델(terdien_v2_touch — 직전 봉 마감 특성으로 미리 매긴 점수) 위·아래 각각,
     개발 표본 밖 p → 실제 +4 ATR 먼저 비율로 보정. 사양 a 진입 문턱 = 개발 메이저 닿음 사건 p 상위 15 %.
  행동: 위 돌파 시 롱 후보 = 위 점수 ≥ 문턱 이고 일봉 EMA50 위 · 아래 이탈 시 숏 후보 = 아래 점수 ≥ 문턱 · 그 밖 = 대기.
판단 근거의 한계: 시점 모델 AUC 는 아래 출력, 지속 모델 AUC 0.570(§18). 방향 자체는 가격이 선을 깨야 정해진다.
출력: data/research_v3/terdien_v2/board_now.parquet · 콘솔 표.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_board.py   (현재 구간 패널 = terdien_v2_panel.py live)
"""
import os
import sys

os.environ["TV2_TF"] = "240"; os.environ["TV2_UNIV"] = "all"; os.environ["TV2_EXTRA"] = "0"

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_panel as P
import terdien_v2_touch as T
import terdien_v2_xtest as XT

os.environ["TV2_EXTRA"] = "0"
FWD, BIG, TOP = 12, 3.0, 0.15
H4 = 240 * 60 * 10**6
CFG = dict(max_iter=300, learning_rate=0.04, max_leaf_nodes=31, min_samples_leaf=500, l2_regularization=1.0, max_features=0.5,
           early_stopping=False, random_state=20261025)


def big_label(d):
    r = (pl.col("c").shift(-FWD).over("sym") - pl.col("c")).abs() / pl.col("atr")
    return d.with_columns(f_big=pl.when(r.is_null()).then(None).otherwise((r >= BIG).cast(pl.Float64)))


def vol_model(dev, feats):
    y = dev["f_big"].to_numpy().astype(float); t = dev["t"].to_numpy(); X = XT.mat(dev, feats); p = np.full(len(dev), np.nan)
    gap = FWD * H4 + V.DAY
    for lo, hi in V.quarters(int(t.max())):
        tr = (t < lo - gap) & np.isfinite(y); te = (t >= lo) & (t < hi)
        if tr.sum() < 20000 or not te.any():
            continue
        cols = np.isfinite(X[tr]).sum(0) >= 1000
        p[te] = HistGradientBoostingClassifier(**CFG).fit(X[tr][:, cols], y[tr]).predict_proba(X[te][:, cols])[:, 1]
    mj = dev["sym"].is_in(P.MAJOR).to_numpy(); ok = np.isfinite(p) & np.isfinite(y) & mj
    print(f"① 큰 움직임 임박(2일 안 ≥ {BIG} ATR) 개발 표본 밖 AUC {roc_auc_score(y[ok], p[ok]):.3f} · 기본 비율 {y[ok].mean()*100:.1f}%", flush=True)
    cal = IsotonicRegression(out_of_bounds="clip").fit(p[ok], y[ok])
    okf = np.isfinite(y); m = HistGradientBoostingClassifier(**CFG).fit(X[okf], y[okf])
    return m, cal, float(y[ok].mean()), np.quantile(cal.predict(p[ok]), [0.5, 0.8, 0.95])


def touch_model(feats_fn):
    every = P.CORE + P.ALTS
    ev = V.aligned(T.events("dev", every)); feats = feats_fn(ev)
    p = T.oos(ev, feats); y = ev["y"].to_numpy(); mj = ev["sym"].is_in(P.MAJOR).to_numpy(); ok = np.isfinite(p) & np.isfinite(y) & mj
    print(f"③ 선 깬 뒤 지속(+4 ATR 이 −2 ATR 보다 먼저) 개발 표본 밖 AUC(메이저) {roc_auc_score(y[ok], p[ok]):.3f} · 기본 {y[ok].mean()*100:.1f}%", flush=True)
    cal = IsotonicRegression(out_of_bounds="clip").fit(p[ok], y[ok]); thr = float(np.quantile(p[ok], 1 - TOP))
    okf = np.isfinite(y); m = XT.fit(XT.mat(ev, feats)[okf], y[okf], feats)
    return m, cal, thr, feats, float(y[ok].mean())


def main():
    every = P.CORE + P.ALTS
    dev = big_label(V.load("dev", every).sort(["sym", "t"]))
    vf = [f for f in V.features(dev) if not f.startswith("dy_") and f not in ("brk48", "f_big")]
    vm, vcal, vbase, vq = vol_model(dev, vf)
    tm, tcal, thr, tf, tbase = touch_model(lambda ev: V.compact(V.features(ev)))
    live = V.load("live", every).sort(["sym", "t"])
    last = live.group_by("sym").agg(pl.all().sort_by("t").last()).filter(pl.col("sym").is_in(P.MAJOR)).sort("sym")
    pv = vcal.predict(vm.predict_proba(XT.mat(last, vf))[:, 1])
    rows = []
    for dd, nm in ((1, "up"), (-1, "dn")):
        a = V.aligned(last.with_columns(brk48=pl.lit(dd, pl.Int8)))
        raw = tm.predict_proba(XT.mat(a, tf))[:, 1]
        rows.append((nm, raw, tcal.predict(raw)))
    hi48 = live.group_by("sym").agg(pl.col("h").sort_by("t").tail(48).max().alias("hi")).sort("sym")
    lo48 = live.group_by("sym").agg(pl.col("l").sort_by("t").tail(48).min().alias("lo")).sort("sym")
    b = last.select("sym", "t", "c", "atr", "d1_e50").join(hi48, on="sym").join(lo48, on="sym").sort("sym").with_columns(
        vol=pl.Series(pv), up_raw=pl.Series(rows[0][1]), up_p=pl.Series(rows[0][2]), dn_raw=pl.Series(rows[1][1]), dn_p=pl.Series(rows[1][2]))
    b = b.with_columns(up_dist=(pl.col("hi") - pl.col("c")) / pl.col("atr"), dn_dist=(pl.col("c") - pl.col("lo")) / pl.col("atr"),
                       long_ok=(pl.col("up_raw") >= thr) & (pl.col("d1_e50") > 0), short_ok=pl.col("dn_raw") >= thr)
    b = b.with_columns(action=pl.when(pl.col("long_ok") & pl.col("short_ok")).then(pl.lit("위 돌파 롱 · 아래 이탈 숏 둘 다 후보"))
                       .when(pl.col("long_ok")).then(pl.lit("위 돌파 시 롱 후보")).when(pl.col("short_ok")).then(pl.lit("아래 이탈 시 숏 후보"))
                       .otherwise(pl.lit("대기")),
                       vol_lvl=pl.when(pl.col("vol") >= vq[2]).then(pl.lit("매우 높음")).when(pl.col("vol") >= vq[1]).then(pl.lit("높음"))
                       .when(pl.col("vol") >= vq[0]).then(pl.lit("보통")).otherwise(pl.lit("낮음")))
    b.write_parquet(os.path.join(P.OUT, "board_now.parquet"))
    print(f"\n현황(4H 마감 {str(np.datetime64(int(b['t'].max()), 'us'))[:16]} UTC) · 큰 움직임 기본 {vbase*100:.0f}% · 지속 기본 {tbase*100:.0f}% · 진입 문턱 = 점수 상위 {TOP*100:.0f}%")
    for r in b.iter_rows(named=True):
        print(f"  {r['sym']:<5} {r['c']:>10.4g} | 임박 {r['vol']*100:3.0f}% {r['vol_lvl']:<5} | 위 선 +{r['up_dist']:.1f} ATR 지속 {r['up_p']*100:3.0f}%"
              f" | 아래 선 −{r['dn_dist']:.1f} ATR 지속 {r['dn_p']*100:3.0f}% | 일봉 50 {'위' if r['d1_e50'] > 0 else '아래'} | {r['action']}")


if __name__ == "__main__":
    main()
