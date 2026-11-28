"""4H 마감 전 이른 진입 (2026-10-25, 정민님 "ㄱㄱㄱ" — §18: 15분 확인 대기는 진입가를 0.13~0.16 ATR 나쁘게, 눌림 없이 달린 돌파가 최고).
돌파를 4H 종가로 확인하지 않고, 봉 안에서 직전 48봉 고가(저가)를 1분 고가(저가)가 넘는 그 순간 역지정가로 진입한다.
선택은 그 봉이 시작될 때(직전 봉 마감 t₀) 이미 알려진 값만으로:
  사건 = 봉 i 안에서 선 L(봉 i−48..i−1 고가 최대 / 저가 최소)에 닿음. 특성 = 봉 i−1 마감 행(사양 a 압축 41개, 닿은 방향으로 정렬).
  진입가 = 닿은 1분의 시가가 이미 선 밖이면 시가, 아니면 L(역지정가 체결) · 비용 = 사양 a 와 같은 COST.
  정답 = 진입부터 48봉 안에 +4 ATR 이 −2 ATR 보다 먼저(사양 a 와 같은 2p0_4p0, ATR = 봉 i−1 마감 4H ATR).
  모델 = 사양 a 와 같은 HGB · 단조 제약 · 40종목 분기 워크포워드(표본 밖). 매매 = 메이저 · 롱은 봉 i−1 일봉 EMA50 위 ·
  직전 60일 닿음 사건 점수 상위 15 % · 청산 = 사양 a(손절 2 · +1R 뒤 4 ATR 추적 · 목표 20 ATR · 16일) · 종목당 1포지션.
사전 등록(1회): T1 = 위 그대로, T0 = 점수 없이 추세 규칙만(참고).
  합격선 = 개발 앞(2021-08~2023-12)·뒤(2024-01~2025-09) 둘 다 T1 거래당 R ≥ 사양 a · t ≥ 사양 a,
           2022-08~ 포트폴리오(위험 2 %) 수익 > 사양 a · 낙폭 ≤ 사양 a + 5 %p. 최근 창은 서술만.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_touch.py
"""
import os
import sys

os.environ.setdefault("TV2_TF", "240"); os.environ.setdefault("TV2_UNIV", "all")

import numpy as np
import polars as pl
from numba import njit
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P
import terdien_v2_xtest as XT

os.environ["TV2_EXTRA"] = "0"  # xtest 가 켠 새 정보원 결합을 끈다(사양 a 특성만)
LOOK, SL_M, TP_LBL, TP_M, TRAIL, MAX_MIN, TOP = 48, 2.0, 4.0, 20.0, 4.0, 384 * 60, 0.15
BAR_US = 240 * 60 * 10**6


@njit(cache=True)
def touch(mt, mo, mh, ml, t0, lv, d):
    """t0(직전 봉 마감)부터 4H 안에서 선 lv 에 처음 닿는 1분 → (인덱스, 체결가). 없으면 −1."""
    n = len(t0); jj = np.full(n, -1, np.int64); px = np.full(n, np.nan)
    for i in range(n):
        j = np.searchsorted(mt, t0[i]); end = np.searchsorted(mt, t0[i] + BAR_US)
        while j < end:
            if d[i] > 0 and mh[j] >= lv[i]:
                jj[i] = j; px[i] = max(lv[i], mo[j]); break
            if d[i] < 0 and ml[j] <= lv[i]:
                jj[i] = j; px[i] = min(lv[i], mo[j]); break
            j += 1
    return jj, px


@njit(cache=True)
def label(mh, ml, jj, px, d, a):
    n = len(jj); y = np.full(n, np.nan)
    for i in range(n):
        if jj[i] < 0:
            continue
        sl = px[i] - d[i] * SL_M * a[i]; tp = px[i] + d[i] * TP_LBL * a[i]
        for k in range(jj[i], min(jj[i] + LOOK * 240, len(mh))):
            if (ml[k] <= sl) if d[i] > 0 else (mh[k] >= sl):
                y[i] = 0.0; break
            if (mh[k] >= tp) if d[i] > 0 else (ml[k] <= tp):
                y[i] = 1.0; break
    return y


@njit(cache=True)
def trade(mt, mh, ml, mc, jj, px, d, a):
    """사양 a 청산(종목당 1포지션, 시간순). 체결된 그 1분부터 손절 검사(보수)."""
    n = len(jj); out = np.full(n, np.nan); tx = np.zeros(n, np.int64); busy = -1
    for i in range(n):
        if jj[i] < 0 or mt[jj[i]] < busy:
            continue
        e = px[i]; sl = e - d[i] * SL_M * a[i]; tp = e + d[i] * TP_M * a[i]; best = e; reached = False
        end = min(jj[i] + MAX_MIN, len(mt)); k = jj[i]; x = np.nan
        while k < end:
            if (ml[k] <= sl) if d[i] > 0 else (mh[k] >= sl):
                x = sl; break
            if (mh[k] >= tp) if d[i] > 0 else (ml[k] <= tp):
                x = tp; break
            fav = mh[k] if d[i] > 0 else ml[k]
            if (fav - best) * d[i] > 0:
                best = fav
            if (best - e) * d[i] >= SL_M * a[i]:
                reached = True
            if reached:
                ns = best - d[i] * TRAIL * a[i]
                if (ns - sl) * d[i] > 0:
                    sl = ns
            k += 1
        if np.isnan(x):
            k = end - 1; x = mc[k]
        out[i] = x; tx[i] = mt[k] + 60_000_000; busy = tx[i]
    return out, tx


def events(seg, syms):
    """닿음 사건(직전 봉 마감 행 특성 + 진입 시각·가격·정답)."""
    d0 = V.load(seg, syms).sort(["sym", "t"]); rows = []
    for sym in d0["sym"].unique().to_list():
        s = d0.filter(pl.col("sym") == sym)
        h = s["h"].to_numpy(); l = s["l"].to_numpy()
        hh = pl.Series(h).rolling_max(LOOK).to_numpy(); ll = pl.Series(l).rolling_min(LOOK).to_numpy()  # 이 행(봉 i−1)까지 — 다음 봉의 선
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        if m.is_empty():
            continue
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        t0 = s["t"].to_numpy(); a = s["atr"].to_numpy()
        for dd, lv in ((1.0, hh), (-1.0, ll)):
            dv = np.full(len(t0), dd)
            jj, px = touch(mt, mo, mh, ml, t0, np.nan_to_num(lv, nan=np.inf * dd), dv)
            ok = (jj >= 0) & np.isfinite(lv) & (a > 0)
            y = label(mh, ml, jj, px, dv, a)
            rows.append(s.filter(pl.Series(ok)).with_columns(brk48=pl.lit(int(dd), pl.Int8), j_in=pl.Series(jj[ok]), e_in=pl.Series(px[ok]),
                                                            t_in=pl.Series(mt[jj[ok]]), y=pl.Series(y[ok])))
    ev = pl.concat(rows, how="diagonal_relaxed").sort(["sym", "t_in"])
    return ev.unique(["sym", "t"], keep="first")  # 한 봉에서 위·아래 둘 다 닿으면 먼저 닿은 쪽 # 정렬 후 첫 행 = 이른 t_in


def oos(dev, feats):
    y = dev["y"].to_numpy(); t = dev["t"].to_numpy(); X = XT.mat(dev, feats); p = np.full(len(dev), np.nan)
    for lo, hi in V.quarters(int(t.max())):
        tr = (t < lo - V.PURGE) & np.isfinite(y); te = (t >= lo) & (t < hi)
        if tr.sum() < 3000 or not te.any():
            continue
        cols = np.isfinite(X[tr]).sum(0) >= 100
        p[te] = XT.fit(X[tr][:, cols], y[tr], [f for f, k in zip(feats, cols) if k]).predict_proba(X[te][:, cols])[:, 1]
    return p


def book_trades(ev, seg, use_p=True):
    o = ev.filter(pl.col("sym").is_in(P.MAJOR) & ~((pl.col("brk48") > 0) & (pl.col("d1_e50") <= 0)))
    if use_p:
        o = V.rank_filter(o.filter(pl.col("p").is_not_nan()), top=TOP)
    rows = []
    for sym in o["sym"].unique().to_list():
        s = o.filter(pl.col("sym") == sym).sort("t_in")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mh, ml, mc = (m[k].to_numpy() for k in ("h", "l", "c"))
        jj = np.searchsorted(mt, s["t_in"].to_numpy()); px = s["e_in"].to_numpy(); d = s["brk48"].to_numpy().astype(float); a = s["atr"].to_numpy()
        x, tx = trade(mt, mh, ml, mc, jj, px, d, a)
        risk = SL_M * a / px
        rows.append(s.with_columns(t_sig=pl.col("t"), t=pl.col("t_in"), long=pl.col("brk48") > 0, t_exit=pl.Series(tx),
                                   net=pl.Series(((x - px) / px * d - V.COST) / risk), stop_pct=pl.Series(risk)).filter(pl.col("net").is_finite()))
    return pl.concat(rows).sort("t")


def main():
    every = P.CORE + P.ALTS
    dev = V.aligned(events("dev", every)); rc = V.aligned(events("recent", P.MAJOR))
    feats = V.compact(V.features(dev))
    print(f"닿음 사건 개발 {dev.height:,}(메이저 {dev.filter(pl.col('sym').is_in(P.MAJOR)).height:,}) · 최근 {rc.height:,} · 특성 {len(feats)}", flush=True)
    dev = dev.with_columns(p=pl.Series(oos(dev, feats)))
    y = dev["y"].to_numpy(); p = dev["p"].to_numpy(); ok = np.isfinite(y) & np.isfinite(p)
    print(f"  표본 밖 AUC {roc_auc_score(y[ok], p[ok]):.3f} · 기본 성공률 {y[ok].mean()*100:.1f}%")
    okd = np.isfinite(y)
    model = XT.fit(XT.mat(dev, feats)[okd], y[okd], feats)
    rc = rc.with_columns(p=pl.Series(model.predict_proba(XT.mat(rc, feats))[:, 1]))
    res = {}
    for seg, ev in (("dev", dev), ("recent", rc)):
        base = pl.read_parquet(os.path.join(P.OUT, f"trades_base_{seg}.parquet"))
        print(f"\n[{seg}]")
        for nm, tr in (("사양 a(4H 마감 진입)", base), ("T1 닿는 순간 진입", book_trades(ev, seg)), ("T0 점수 없이(참고)", book_trades(ev, seg, False))):
            r = dict(all=XT.stat(tr), first=XT.stat(tr.filter(pl.col("t") < XT.HALF)), second=XT.stat(tr.filter(pl.col("t") >= XT.HALF)), book=XT.book(tr, seg))
            res[f"{seg}_{nm[:2]}"] = r
            print(f"  {nm}: {r['all']['n']}건 {r['all']['avgR']:+.3f}R t {r['all']['t']:.2f} | 앞 {r['first']['avgR']:+.3f}R t {r['first']['t']:.2f}"
                  f" · 뒤 {r['second']['avgR']:+.3f}R t {r['second']['t']:.2f} | 위험 2 % {r['book']['eq']:.2f}배 연 {r['book']['cagr']*100:+.0f}% 낙폭 {r['book']['mdd']*100:.1f}%", flush=True)
            if nm.startswith("T1"):
                tr.write_parquet(os.path.join(P.OUT, f"trades_touch_{seg}.parquet"))
    a, b = res["dev_사양"], res["dev_T1"]
    ok = all(b[h]["avgR"] >= a[h]["avgR"] and b[h]["t"] >= a[h]["t"] for h in ("first", "second")) and \
        b["book"]["eq"] > a["book"]["eq"] and b["book"]["mdd"] <= a["book"]["mdd"] + 0.05
    print(f"\n판정: {'합격' if ok else '불합격'}")
    res["pass"] = bool(ok)
    V.record_trial("touch", dict(look=LOOK, sl=SL_M, tp_lbl=TP_LBL, tp=TP_M, trail=TRAIL, top=TOP), res)


if __name__ == "__main__":
    main()
