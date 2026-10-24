"""Walk-forward score for the strong-signal sleeve (2026-10-22). Same recipe as A (score_wf): the 25 point-in-time features of
feature_scan.features_for at each signal close + signal one-hot, ridge on net R (clipped −1.5..3.5), refitted each quarter on
the trades closed before it (expanding), z standardized by the training scores; the 2026 window is frozen on all research
trades closed before 2025-03-27. Trades = signal_mgmt strong signals under the family stop rule with the 3R target.
Output: sig_score_oos.parquet / sig_score_2026.parquet (sym, id, t_in, z)."""
import json, os, sys
import numpy as np, polars as pl, duckdb
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from feature_scan import features_for, load_json_rows, series, LAKE
from score_model import FEATS as BASE_FEATS
from score_wf import QUARTERS, us
from sig_portfolio import STRONG

CROSS = ["골든데드크로스|4H|롱"]
SIG_NEW = [x for x in os.environ.get("SIG_NEW", "").split(",") if x]  # unused-data factors (new_data_scan, side-aligned)
FEATS = [f for f in BASE_FEATS if f not in ("is_vol", "fvg_with", "crowd", "oi_up", "rsi_hot")] + [f"id_{i}" for i in range(len(STRONG))] + [f"n_{x}" for x in SIG_NEW]
OUT_TAG = os.environ.get("SIG_TAG", "")


def rows_for(path):
    D = pl.read_parquet(os.path.join(E.OUT, path))
    D = D.filter(pl.col("id").is_in(STRONG) & (pl.col("mode") == "TP3") & (((pl.col("id").is_in(CROSS)) & (pl.col("stop") == "ATR2")) | ((~pl.col("id").is_in(CROSS)) & (pl.col("stop") == "BASE"))))
    return D.select(["sym", "id", "t", "t_in", "t_exit", "first", "long"]).rename({"first": "net"}).with_columns(signal=pl.col("id"))


def featurize(D, ext, con):
    out = []
    for s in E.SYMBOLS:
        tr = D.filter(pl.col("sym") == s).to_dicts()
        if tr:
            out += features_for(s, tr, con, ext)
    for r in out:
        for i, sid in enumerate(STRONG):
            r[f"id_{i}"] = r["id"] == sid
    if SIG_NEW:
        from score_wf import attach_new
        attach_new(out, "new_data_scan_2026.parquet" if E.TAG or E.START.startswith("2026") else "new_data_scan.parquet", SIG_NEW)
    return out


def X(rows):
    return np.array([[float(r[f]) if r.get(f) is not None else np.nan for f in FEATS] for r in rows])


def main():
    dv = load_json_rows(os.path.join(LAKE, "options", "dvol_btc.v1.json")); fg = load_json_rows(os.path.join(LAKE, "sentiment", "fear_greed.v1.json"))
    st = load_json_rows(os.path.join(LAKE, "liquidity", "stablecoin_supply.v1.json")); mc = json.load(open(os.path.join(LAKE, "macro", "macro_calendar.v1.json")))["events"]
    ext = {}
    ext["dvol_t"], ext["dvol_v"] = series(dv, "at_us", "close_e8"); ext["fg_t"], ext["fg_v"] = series(fg, "at_us", "value", avail="available_at_us")
    ext["st_t"], ext["st_v"] = series(st, "at_us", "total_circulating_usd_e8", avail="available_at_us")
    ext["macro_t"] = np.sort(np.array([e.get("release_at_us") or e.get("at_us") for e in mc if (e.get("release_at_us") or e.get("at_us"))], dtype=np.int64))
    con = duckdb.connect()
    R = featurize(rows_for("signal_mgmt.parquet"), ext, con)
    R = sorted(R, key=lambda r: r["t"]); Xr = X(R); y = np.clip([r["net"] for r in R], -1.5, 3.5); te = np.array([r["t_exit"] for r in R]); t = np.array([r["t"] for r in R])
    oos = []
    for q0, q1 in zip(QUARTERS[:-1], QUARTERS[1:]):
        a, b = us(q0), us(q1); tr = te < a
        if tr.sum() < 60:
            continue
        mu = np.nanmean(Xr[tr], 0); sd = np.nanstd(Xr[tr], 0); sd[~(sd > 0)] = 1; Z = np.nan_to_num((Xr - mu) / sd)
        m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(Z[tr], y[tr]); s_tr = m.predict(Z[tr]); smu, ssd = s_tr.mean(), s_tr.std() or 1
        for i in np.nonzero((t >= a) & (t < b))[0]:
            oos.append(dict(sym=R[i]["sym"], id=R[i]["id"], t_in=R[i]["t_in"], net=R[i]["net"], z=float((m.predict(Z[i:i + 1])[0] - smu) / ssd)))
    O = pl.DataFrame(oos); O.write_parquet(os.path.join(E.OUT, f"sig_score_oos{OUT_TAG}.parquet"))
    print(f"학습 안 쓴 구간 {O.height}건 · 점수-결과 상관 {np.corrcoef(O['z'], O['net'])[0, 1]:+.3f}")
    print(O.with_columns(q=pl.col("z").qcut(3, labels=["하", "중", "상"])).group_by("q").agg(n=pl.len(), e=pl.col("net").mean()).sort("q"))
    # 2026 frozen
    os.environ["EDGE_START"] = "2026-05-15"
    import importlib; importlib.reload(E)
    E.START, E.END = "2026-05-15", "2026-10-19"
    T = featurize(rows_for("signal_mgmt_2026.parquet"), ext, con)
    tr = te < us("2025-03-27"); mu = np.nanmean(Xr[tr], 0); sd = np.nanstd(Xr[tr], 0); sd[~(sd > 0)] = 1
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xr[tr] - mu) / sd), y[tr]); s_tr = m.predict(np.nan_to_num((Xr[tr] - mu) / sd))
    p = m.predict(np.nan_to_num((X(T) - mu) / sd))
    if SIG_NEW:  # 데스크 TERDIEN 피드가 쓰는 고정 모델(2025-03-27 이전 거래로 학습)
        D26 = [r["net"] for r in T]
        json.dump(dict(feats=FEATS, ids=STRONG, new=SIG_NEW, mu=np.nan_to_num(mu).tolist(), sd=sd.tolist(), coef=m.coef_.tolist(), intercept=float(m.intercept_),
                       smu=float(s_tr.mean()), ssd=float(s_tr.std()), trained_until="2025-03-27", n_train=int(tr.sum())),
                  open(os.path.join(E.ROOT, "data", "research_v3", "terdien_sig_model.json"), "w", encoding="utf-8"), ensure_ascii=False)
    Y = pl.DataFrame([dict(sym=r["sym"], id=r["id"], t_in=r["t_in"], net=r["net"], z=float((v - s_tr.mean()) / s_tr.std())) for r, v in zip(T, p)])
    Y.write_parquet(os.path.join(E.OUT, f"sig_score_2026{OUT_TAG}.parquet"))
    print(f"2026 {Y.height}건 · 상관 {np.corrcoef(Y['z'], Y['net'])[0, 1]:+.3f}")
    print(Y.with_columns(q=pl.col("z").qcut(3, labels=["하", "중", "상"])).group_by("q").agg(n=pl.len(), e=pl.col("net").mean()).sort("q"))


if __name__ == "__main__":
    main()
