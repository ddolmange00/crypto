"""일봉 추세선 돌파 학습 선별 (2026-10-25, 루프 13회차 — 4H 돌파는 지속 모델 선별로 +0.34R 이 됐다 → 같은 방식을 일봉 추세선 사건에).
사전 등록(1회): 사건 = 일봉 종류 5(40종목), 특성 = levels.FEATS(선 모양·사건) + 4H 패널 압축·가설 변화(levels.joined 와 같은 as-of 결합),
  정답 = 비용 후 독립 라벨 net > 0, 분기 워크포워드(정화 21일), 최근 창 = 개발 전체 학습 1개.
  선별 = 직전 180일 메이저 사건 p 분포의 중앙값 이상(상위 50 %, 그 시각까지 아는 값만, 30건 미만이면 통과).
  매매 = 메이저 · 종목당 1포지션 · 목표 2R(§17-3 과 같은 청산). 합격선 = 개발 2022-08~ 거래당 R 이 선별 없는 판(+0.167R)보다 크고 t > 2,
  최근 평균 > 0, 사양 c 포트폴리오 같은 낙폭 개선.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_tlsel.py
"""
import os
import sys

os.environ["TV2_LV_TFS"] = "1440"
import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import portfolio_eval as PE
import terdien_v2 as V
import terdien_v2_levels as LV
import terdien_v2_panel as P

LO = int(np.datetime64("2022-08-01").astype("datetime64[us]").astype(np.int64))
WIN = 180 * V.DAY


def select(x):
    x = x.filter(pl.col("sym").is_in(P.MAJOR) & pl.col("p").is_not_nan()).sort("t")
    t = x["t"].to_numpy(); p = x["p"].to_numpy(); keep = np.ones(len(x), bool); lo = 0
    for i in range(len(x)):
        while t[lo] < t[i] - WIN:
            lo += 1
        if i - lo >= 30:
            keep[i] = p[i] >= np.median(p[lo:i])
    return x.filter(pl.Series(keep))


def trade(ev, seg):
    rows = []
    for sym in ev["sym"].unique().to_list():
        s = ev.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        lg = s["d"].to_numpy() > 0; sd = s["sd"].to_numpy(); td = s["td"].to_numpy()
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), lg, sd.copy(), 1.0, 1.0, 20 * 1440, 0, 1.0, 0.0, 0.0, 0, sd, td, 0.0)
        dd = np.where(lg, 1.0, -1.0); risk = sd / pin
        rows.append(s.select("sym", "t", "p").with_columns(long=pl.Series(lg), taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout),
                    why=pl.Series(why), t_exit=pl.Series(te), net=pl.Series(((pout - pin) / pin * dd - V.COST) / risk), stop_pct=pl.Series(risk),
                    sl=pl.Series(pin - dd * sd), tp=pl.Series(pin + dd * td)).filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


def main():
    dev = LV.joined("dev").filter(pl.col("kind") == 5); rc = LV.joined("recent").filter(pl.col("kind") == 5)
    pan = [f for f in V.features(dev) if f not in LV.FEATS and f not in ("px", "sd", "td", "ret", "why", "gross", "net", "brk48", "d", "lv_tf") and not f.startswith("mtf_")]
    fs = LV.FEATS + [f for f in V.hyp(pan) if f in rc.columns]
    print(f"사건 개발 {dev.height:,} · 최근 {rc.height:,} · 특성 {len(fs)}")
    X = dev.select(fs).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan; y = (dev["net"].to_numpy() > 0).astype(int); t = dev["t"].to_numpy()
    p = np.full(len(dev), np.nan)
    for lo_, hi_ in V.quarters(int(t.max())):
        tr = t < lo_ - 21 * V.DAY; te = (t >= lo_) & (t < hi_)
        if tr.sum() < 500 or not te.any():
            continue
        p[te] = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=60)).fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    m = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=60)).fit(X, y)
    Xr = rc.select(fs).to_numpy().astype(np.float32); Xr[~np.isfinite(Xr)] = np.nan
    res = {}
    for seg, x in (("dev", dev.with_columns(p=pl.Series(p))), ("recent", rc.with_columns(p=pl.Series(m.predict_proba(Xr)[:, 1])))):
        sel = select(x)
        if seg == "dev":
            sel = sel.filter(pl.col("t") >= LO)
        tr = trade(sel, seg)
        print(f"\n[{seg}] 선별 사건 {sel.height}")
        res[seg] = V.summarize(tr, "  일봉 추세선 · 학습 선별 상위 50%")
        if seg == "dev":
            yy = tr.with_columns(yr=pl.from_epoch("t", time_unit="us").dt.year()).group_by("yr").agg(n=pl.len(), r=pl.col("net").mean()).sort("yr")
            print("   연도별:", " · ".join(f"{a} n{b} {c:+.2f}R" for a, b, c in yy.iter_rows()))
        tr.write_parquet(os.path.join(P.OUT, f"trades_d1tlsel_{seg}.parquet"))
    V.record_trial("tl_select", dict(feats=len(fs), top=0.5, win_d=180), res)


if __name__ == "__main__":
    main()
