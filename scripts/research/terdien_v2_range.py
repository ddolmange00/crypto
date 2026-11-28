"""박스권 왕복 연구 (2026-10-25, 정민님 "박스권에서도 박스 하단에서 위아래 먹는 거는 안 되나").
메이저 12종 4시간. 박스 = 직전 48봉(현재 봉 제외) 고가·저가. 박스 폭 3~12 ATR, 현재 봉이 박스 안에서 마감(돌파 아님).
롱: 이번 봉 저가가 하단 구역(하단 + 0.15·폭) 안에 처음 닿고(직전 봉은 구역 밖) 종가가 하단 위 → 다음 봉 시가 진입.
숏: 상단의 거울상. 손절 = 박스 밖 0.5 ATR(최소 0.5 ATR). 목표 = 박스 중간(mid) 또는 반대편 구역 끝(far, 반대편 − 0.1·폭).
최대 보유 48봉(8일), 추적 없음. 비용 = 왕복 0.18 %(시장가) — 지정가 대기면 0.11 %(별도 표기).
수치 상수 전부 # unverified initial. 모델·학습 없음(규칙 그대로) — 시도 수는 trials.jsonl 에 남긴다.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_range.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P

N, ZONE, W_MIN, W_MAX, HOLD = 48, 0.15, 3.0, 12.0, 48
SL_OUT = float(os.environ.get("TV2_SL_OUT", 0.5))
CONFIRM = os.environ.get("TV2_CONFIRM") == "1"
TF = int(os.environ.get("TV2_RANGE_TF", 240))  # 박스 시간봉(분) — 240·60·15. 1분봉에서 직접 만든다(패널 불필요)  # 1 = 닿은 다음 봉이 구역 밖(박스 안쪽)으로 마감했을 때 진입(반등 확인)


def bars(sym, seg):
    """메이저 한 종목의 TF 봉 — t = 봉 마감 시각(판단 시각). 준비 구간(창 시작 전) 행은 사건에서 뺀다."""
    E.START, E.END = P.SEGS[seg]
    b = P.resample(E.load_1m(sym), TF)
    h, l, c = (b[k].to_numpy().astype(float) for k in ("h", "l", "c"))
    ax, _ = P.adx(h, l, c)
    lo = int(np.datetime64(P.SEGS[seg][0]).astype("datetime64[us]").astype(np.int64))
    return b.select("h", "l", "c", t="close_t").with_columns(sym=pl.lit(sym), atr=pl.Series(E.wilder_atr(b, 14)), adx=pl.Series(ax),
                                                           pre=pl.col("t") < lo)


def range_events(d):
    """한 종목 패널(시간순) → 박스 끝 닿음 사건."""
    h, l, c, a = (d[k].to_numpy() for k in ("h", "l", "c", "atr"))
    adx = d["adx"].to_numpy()
    pre = d["pre"].to_numpy(); rows = []
    for i in range(N + 1, len(d)):
        if pre[i]:
            continue
        H = h[i - N:i].max(); L = l[i - N:i].min(); W = H - L
        if not (a[i] > 0) or not (W_MIN <= W / a[i] <= W_MAX) or not (L < c[i] < H):
            continue
        lo_z, hi_z = L + ZONE * W, H - ZONE * W
        if CONFIRM:
            Hp = h[i - 1 - N:i - 1].max() if i - 1 - N >= 0 else H; Lp = l[i - 1 - N:i - 1].min() if i - 1 - N >= 0 else L
            if l[i - 1] <= Lp + ZONE * (Hp - Lp) and c[i - 1] >= Lp and c[i] > lo_z and c[i] > c[i - 1]:  # 직전 봉 하단 닿음 → 이번 봉 반등 마감
                rows.append((i, True, min(L, l[i - 1]) - SL_OUT * a[i], L + 0.5 * W, H - 0.1 * W, W / a[i], adx[i]))
            if h[i - 1] >= Hp - ZONE * (Hp - Lp) and c[i - 1] <= Hp and c[i] < hi_z and c[i] < c[i - 1]:
                rows.append((i, False, max(H, h[i - 1]) + SL_OUT * a[i], H - 0.5 * W, L + 0.1 * W, W / a[i], adx[i]))
            continue
        if l[i] <= lo_z and l[i - 1] > lo_z:  # 하단 첫 닿음
            rows.append((i, True, L - SL_OUT * a[i], L + 0.5 * W, H - 0.1 * W, W / a[i], adx[i]))
        if h[i] >= hi_z and h[i - 1] < hi_z:  # 상단 첫 닿음
            rows.append((i, False, H + SL_OUT * a[i], H - 0.5 * W, L + 0.1 * W, W / a[i], adx[i]))
    if not rows:
        return None
    idx = np.array([r[0] for r in rows])
    return d[idx].select("sym", "t", "c", "atr").with_columns(
        long=pl.Series([r[1] for r in rows]), stop=pl.Series([r[2] for r in rows]), mid=pl.Series([r[3] for r in rows]),
        far=pl.Series([r[4] for r in rows]), wid=pl.Series([r[5] for r in rows]), adx=pl.Series([r[6] for r in rows]))


def trade(ev, seg, target):
    out = []
    for sym in ev["sym"].unique().to_list():
        s = ev.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]
        m = E.load_1m(sym); mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        c = s["c"].to_numpy(); lg = s["long"].to_numpy(); d = np.where(lg, 1.0, -1.0)
        sd = np.maximum((c - s["stop"].to_numpy()) * d, 0.5 * s["atr"].to_numpy())   # 신호 종가 기준 거리(체결가는 다음 시가)
        td = np.maximum((s[target].to_numpy() - c) * d, 0.1 * s["atr"].to_numpy())
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), lg, s["atr"].to_numpy(), 2.0, 4.0,
                                            HOLD * TF, 0, 1.0, 0.0, 0.0, 0, sd, td)
        ret = (pout - pin) / pin * d
        out.append(s.with_columns(taken=pl.Series(tk), ret=pl.Series(ret), risk=pl.Series(sd / pin), why=pl.Series(why),
                                  rr=pl.Series(td / sd)).filter(pl.col("taken")))
    tr = pl.concat(out).with_columns(net=(pl.col("ret") - V.COST) / pl.col("risk"), net_lim=(pl.col("ret") - V.COST_LIMIT) / pl.col("risk"))
    return tr


def show(tr, label):
    n = tr.height; x = tr["net"].to_numpy(); t_ = x.mean() / (x.std() / np.sqrt(n))
    print(f"{label}: {n:,}건 · 승률 {(x > 0).mean()*100:.1f}% · 평균 {x.mean():+.3f}R · t {t_:.2f} · 지정가 비용이면 {tr['net_lim'].mean():+.3f}R · "
          f"평균 손익비 {tr['rr'].median():.2f} · 롱 {tr.filter(pl.col('long'))['net'].mean():+.3f}R / 숏 {tr.filter(~pl.col('long'))['net'].mean():+.3f}R")
    return dict(n=n, avgR=float(x.mean()), t=float(t_))


def main():
    res = {}
    for seg in ("dev", "recent"):
        ev = pl.concat([e for s in P.MAJOR if (e := range_events(bars(s, seg))) is not None])
        print(f"\n[{seg}] {TF}분 박스 끝 닿음 사건 {ev.height:,}")
        for target in ("mid", "far"):
            tr = trade(ev, seg, target)
            res[f"{seg}_{target}"] = show(tr, f"  목표 {target}")
            res[f"{seg}_{target}_adx20"] = show(tr.filter(pl.col("adx") < 20), f"  목표 {target} · ADX<20")
            if seg == "dev" and target == "mid":
                y = tr.with_columns(yr=pl.from_epoch("t", time_unit="us").dt.year()).group_by("yr").agg(n=pl.len(), r=pl.col("net").mean().round(3)).sort("yr")
                print("   연도별", [(r["yr"], r["n"], r["r"]) for r in y.iter_rows(named=True)])
                print("   종목별", [(r["sym"], r["n"], r["r"]) for r in tr.group_by("sym").agg(n=pl.len(), r=pl.col("net").mean().round(2)).sort("r").iter_rows(named=True)])
            tr.write_parquet(os.path.join(P.OUT, f"trades_range_{TF}_{seg}_{target}.parquet"))
    V.record_trial("range", dict(tf=TF, confirm=CONFIRM, n=N, zone=ZONE, w=(W_MIN, W_MAX), sl_out=SL_OUT, hold=HOLD, univ="major"), res)


if __name__ == "__main__":
    main()
