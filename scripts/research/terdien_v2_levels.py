"""정식 박스·추세선 사건 + 학습 (2026-10-25, 정민님 "박스 횡보·지지선·빗각, 진짜 트레이더들이 쓰는 걸 전부 수집해서 정교화해서 학습").
수집 근거(세션 문서 §14 주장 표): Bulkowski 사각형·추세선 통계, Lo·Mamaysky·Wang 극값 정의, Osler 2000·2003, Chung·Bellotti,
크립토 실무(레인지 이탈→복귀·EQ·하위 TF 확인), 국내 유튜브(접점 3번째부터 유효·짧은 간격 반복 시험은 약해짐·겹침 자리).

4시간 봉(1분봉에서 생성), 피벗 = 좌우 3봉 프랙탈(확정 시점부터만 사용 — terdien_v2_patterns.confirmed_pivots).
박스(정식): 확정 피벗이 고·저 번갈아 5개 이상, 고점들은 평균 ± TOL·ATR 안, 저점들도 같음, 최저 고점 > 최고 저점, 높이 3~15 ATR.
  RH = 고점 최댓값, RL = 저점 최솟값, EQ = 가운데. 종가가 박스 밖 0.5 ATR 을 넘으면 박스 끝.
사건 종류(kind):
  1 이탈 복귀  : 박스 밖으로 0.1 ATR 넘게 꼬리 → 같은 봉 또는 3봉 안 종가 박스 안 복귀. 손절 = 이탈 극값 − 0.1 ATR, 목표 = 반대편 끝 − 0.1·높이.
  2 끝 반등    : 이탈 없이 끝 구역(0.15·높이) 첫 닿음 + 봉 종가가 봉 범위 위쪽 절반(거부). 손절 = 끝 밖 0.5 ATR, 목표 = 반대편 끝.
  3 부분 스윙 돌파: 마지막 확정 고점이 RH − 0.25·높이 아래에서 꺾인 뒤 종가가 RL 아래 0.1 ATR(숏). 손절 = RL + 1 ATR, 목표 = 높이만큼.
  4 추세선 반등: 피벗 2개로 그은 선(접점 ≥ 3, 확정 피벗만), 종가가 선을 깬 적 없음, 선 0.2 ATR 안 닿고 선 위 마감. 손절 = 선 − 0.3 ATR, 목표 3R.
  5 추세선 돌파: 같은 선을 종가가 0.25 ATR 넘게 깨고 몸통 ≥ 0.5 ATR → 깬 방향. 손절 = 선 반대쪽 0.5 ATR, 목표 2R.
  손절 거리 최소 0.75 ATR(비용/R 을 0.1 아래로). 최대 보유 48봉(8일).
라벨 = 사건 하나하나 독립 체결(1분 경로, 같은 분 손절·목표 = 손절) 순 R. 학습 = 분기 워크포워드 HGB, 40종목 학습·메이저 평가.
사전 등록 합격선(실행 전 고정): 개발 창 메이저 선별 거래 비용 전 평균 > 0 이고 비용 후 t > 3. 최근 창은 일관성 확인만.
수치 상수 # unverified initial (출처 수치를 4H 크립토로 옮긴 값).
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_levels.py [build|learn]
"""
import os
import sys

import numpy as np
import polars as pl
from numba import njit
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P
import terdien_v2_patterns as PT

TF = int(os.environ.get("TV2_LV_TF", 240))  # 박스·추세선을 그리는 시간봉(분): 60 · 240 · 1440 (정민님 "일봉·1시간봉 등 더 추가")
HOLD_OF = {60: 48, 240: 48, 720: 30, 1440: 20, 10080: 10}  # 최대 보유 봉 수: 1H 2일 · 4H 8일 · 12H 15일 · 1D 20일 · 1W 10주 # unverified initial
K, TOL, H_MIN, H_MAX, ZONE, HOLD, SL_FLOOR = 3, 0.5, 3.0, 15.0, 0.15, HOLD_OF[TF], 0.75
EV_NAME = lambda seg, tf=None: f"events_{seg}.parquet" if (tf or TF) == 240 else f"events_{tf or TF}_{seg}.parquet"
LINE_LOOK, LINE_TOUCH, LINE_MIN_TOUCH = 300, 0.3, 3
OUT = os.path.join(P.OUT, "levels")
KIND = {1: "이탈복귀", 2: "끝반등", 3: "부분스윙돌파", 4: "추세선반등", 5: "추세선돌파"}


@njit(cache=True)
def label(mt, mo, mh, ml, mc, t_sig, d, sd, td, max_min):
    """사건마다 독립 체결: 신호 시각 다음 1분 시가 진입, 손절·목표·최대 보유."""
    n = len(t_sig); ret = np.full(n, np.nan); why = np.zeros(n, np.int8)
    for i in range(n):
        j = np.searchsorted(mt, t_sig[i])
        if j >= len(mt):
            continue
        e = mo[j]; sl = e - d[i] * sd[i]; tp = e + d[i] * td[i]; end = min(j + max_min, len(mt)); k = j; w = 0; out = np.nan
        while k < end:
            if (ml[k] <= sl) if d[i] > 0 else (mh[k] >= sl):
                out = sl; w = 1; break
            if (mh[k] >= tp) if d[i] > 0 else (ml[k] <= tp):
                out = tp; w = 2; break
            k += 1
        if w == 0:
            out = mc[end - 1]; w = 4
        ret[i] = (out - e) / e * d[i]; why[i] = w
    return ret, why


def bars(sym, seg):
    E.START, E.END = P.SEGS[seg]
    m1 = E.load_1m(sym)
    b = P.resample(m1, TF)
    lo = int(np.datetime64(P.SEGS[seg][0]).astype("datetime64[us]").astype(np.int64))
    return m1, b, lo


def events(sym, seg):
    m1, b, lo = bars(sym, seg)
    o, h, l, c, v, tb = (b[k].to_numpy().astype(float) for k in ("o", "h", "l", "c", "v", "tb"))
    t = b["close_t"].to_numpy(); a = E.wilder_atr(b, 14); n = len(c)
    ema = E.ema(c, 300); ax, _ = P.adx(h, l, c)
    lv = np.log(np.maximum(v, 1e-12)); vz = (lv - P.roll(lv, 120, "mean")) / np.maximum(P.roll(lv, 120, "std"), 1e-9)
    ph_at, pl_at = PT.confirmed_pivots(h, l, K)
    piv = []  # 확정 순서 (봉 위치, +1 고점 / −1 저점, 가격) — 같은 종류 연속이면 더 극단 값만 남김
    box = None; rows = []; lines = []  # lines: dict(side, j0, j1, slope, touches, last_touch)
    last_ph_inside = None

    def add(i, kind, d, stop, target, extra):
        sd = max((c[i] - stop) * d, SL_FLOOR * a[i]); td = max((target - c[i]) * d, 0.1 * a[i])
        rows.append(dict(sym=sym, t=int(t[i]), px=c[i], kind=kind, d=d, sd=sd, td=td, rr=td / sd, atrp=a[i] / c[i],
                         trend=float(np.sign(c[i] - ema[i]) * d), adx=ax[i], vz=vz[i], tk=(tb[i] / max(v[i], 1e-12) - 0.5) * d,
                         clv=((c[i] - l[i]) / max(h[i] - l[i], 1e-12) - 0.5) * d, body=(c[i] - o[i]) / a[i] * d,
                         r3=(c[i] - c[max(i - 3, 0)]) / a[i] * d, r12=(c[i] - c[max(i - 12, 0)]) / a[i] * d, **extra))

    for i in range(1, n):
        if not (a[i] > 0):
            continue
        for at, sgn, px in ((ph_at[i], 1, h), (pl_at[i], -1, l)):
            if at >= 0:
                if piv and piv[-1][1] == sgn:
                    if (px[at] - piv[-1][2]) * sgn > 0:
                        piv[-1] = (at, sgn, px[at])
                else:
                    piv.append((at, sgn, px[at]))
                if sgn > 0 and box is not None:
                    last_ph_inside = px[at]
                if sgn < 0 and box is not None:
                    box["last_pl"] = px[at]
                # 추세선: 새 확정 저점(상승선) / 고점(하락선) 과 직전 LINE_LOOK 봉 안 같은 종류 피벗을 잇는다
                for q in piv[:-1][::-1]:
                    if q[1] != sgn or at - q[0] > LINE_LOOK:
                        continue
                    if (px[at] - q[2]) * (-sgn) <= 0:  # 상승선: 새 저점이 더 높아야 / 하락선: 새 고점이 더 낮아야
                        continue
                    slope = (px[at] - q[2]) / (at - q[0])
                    seg_ = np.arange(q[0], i + 1); line_v = q[2] + slope * (seg_ - q[0])
                    if np.any((c[seg_] - line_v) * (-sgn) < -0.3 * a[i]):  # 종가가 이미 선을 깼으면 무효
                        continue
                    tch = sum(1 for p in piv if p[1] == sgn and q[0] <= p[0] <= at and abs(p[2] - (q[2] + slope * (p[0] - q[0]))) <= LINE_TOUCH * a[i])
                    lines.append(dict(side=-sgn, j0=q[0], p0=q[2], slope=slope, touches=tch, last=at, born=i))
        # 정식 박스 갱신(마지막 5개 이상 번갈아 피벗)
        if box is None and len(piv) >= 5:
            last = piv[-5:]
            tops = [p[2] for p in last if p[1] > 0]; bots = [p[2] for p in last if p[1] < 0]
            if tops and bots:
                tol = TOL * a[i]
                if (max(abs(x - np.mean(tops)) for x in tops) <= tol and max(abs(x - np.mean(bots)) for x in bots) <= tol
                        and min(tops) > max(bots) and H_MIN <= (max(tops) - min(bots)) / a[i] <= H_MAX):
                    box = dict(RH=max(tops), RL=min(bots), start=last[0][0], born=i, ntop=len(tops), nbot=len(bots), dev_lo=None, dev_hi=None,
                               last_pl=None)
                    last_ph_inside = None
        if box is not None:
            RH, RL = box["RH"], box["RL"]; Hh = RH - RL; EQ = (RH + RL) / 2
            if c[i] > RH + 0.5 * a[i] or c[i] < RL - 0.5 * a[i]:
                box = None; piv = piv[-1:]; continue
            ex = dict(height=Hh / a[i], age=i - box["start"], touches=box["ntop"] + box["nbot"], pos=(c[i] - EQ) / Hh,
                      t_len=0.0, slope=0.0, partial=0.0)
            # 1 이탈 복귀
            if l[i] < RL - 0.1 * a[i]:
                box["dev_lo"] = (i, min(l[i], box["dev_lo"][1]) if box["dev_lo"] and i - box["dev_lo"][0] <= 3 else l[i])
            if h[i] > RH + 0.1 * a[i]:
                box["dev_hi"] = (i, max(h[i], box["dev_hi"][1]) if box["dev_hi"] and i - box["dev_hi"][0] <= 3 else h[i])
            if box["dev_lo"] and i - box["dev_lo"][0] <= 3 and c[i] > RL and c[i] < EQ:
                add(i, 1, 1, box["dev_lo"][1] - 0.1 * a[i], RH - 0.1 * Hh, dict(ex, dev=(RL - box["dev_lo"][1]) / a[i])); box["dev_lo"] = None
            if box["dev_hi"] and i - box["dev_hi"][0] <= 3 and c[i] < RH and c[i] > EQ:
                add(i, 1, -1, box["dev_hi"][1] + 0.1 * a[i], RL + 0.1 * Hh, dict(ex, dev=(box["dev_hi"][1] - RH) / a[i])); box["dev_hi"] = None
            # 2 끝 반등(이탈 없음, 거부 봉)
            z_lo, z_hi = RL + ZONE * Hh, RH - ZONE * Hh
            if l[i] <= z_lo and l[i - 1] > z_lo and l[i] >= RL - 0.1 * a[i] and c[i] > (h[i] + l[i]) / 2:
                add(i, 2, 1, RL - 0.5 * a[i], RH - 0.1 * Hh, dict(ex, dev=0.0))
            if h[i] >= z_hi and h[i - 1] < z_hi and h[i] <= RH + 0.1 * a[i] and c[i] < (h[i] + l[i]) / 2:
                add(i, 2, -1, RH + 0.5 * a[i], RL + 0.1 * Hh, dict(ex, dev=0.0))
            # 3 부분 스윙 → 돌파(Bulkowski partial rise/decline)
            if last_ph_inside is not None and last_ph_inside < RH - 0.25 * Hh and c[i] < RL - 0.1 * a[i] and c[i - 1] >= RL - 0.1 * a[i]:
                add(i, 3, -1, RL + 1.0 * a[i], RL - Hh, dict(ex, dev=0.0, partial=1.0))
            if box["last_pl"] is not None and box["last_pl"] > RL + 0.25 * Hh and c[i] > RH + 0.1 * a[i] and c[i - 1] <= RH + 0.1 * a[i]:
                add(i, 3, 1, RH - 1.0 * a[i], RH + Hh, dict(ex, dev=0.0, partial=1.0))
        # 4·5 추세선
        best = {}
        keep = []
        for ln in lines:
            lv_ = ln["p0"] + ln["slope"] * (i - ln["j0"]); s = ln["side"]  # s=+1 상승선(지지), −1 하락선(저항)
            if i - ln["last"] > LINE_LOOK:
                continue
            if (c[i] - lv_) * s < -0.25 * a[i]:  # 종가로 깸 → 돌파 사건(접점 충분, 몸통 큼)
                if ln["touches"] >= LINE_MIN_TOUCH and (c[i] - o[i]) * (-s) >= 0.5 * a[i]:
                    k_ = (5, -s)
                    if k_ not in best or ln["touches"] > best[k_][0]["touches"]:
                        best[k_] = (ln, lv_)
                continue
            keep.append(ln)
            near = (l[i] - lv_ <= 0.2 * a[i]) if s > 0 else (lv_ - h[i] <= 0.2 * a[i])
            prev = (l[i - 1] - (lv_ - ln["slope"]) > 0.2 * a[i]) if s > 0 else ((lv_ - ln["slope"]) - h[i - 1] > 0.2 * a[i])
            if ln["touches"] >= LINE_MIN_TOUCH and near and prev and (c[i] - lv_) * s > 0 and i > ln["born"]:
                k_ = (4, s)
                if k_ not in best or ln["touches"] > best[k_][0]["touches"]:
                    best[k_] = (ln, lv_)
        lines = keep[-400:]
        for (kind, d), (ln, lv_) in best.items():
            ex = dict(height=0.0, age=0, touches=ln["touches"], pos=0.0, t_len=float(i - ln["j0"]), slope=ln["slope"] / a[i] * d, partial=0.0, dev=0.0)
            if kind == 4:
                stop = lv_ - d * 0.3 * a[i]; sd = max((c[i] - stop) * d, SL_FLOOR * a[i]); add(i, 4, d, stop, c[i] + d * 3 * sd, ex)
            else:
                stop = lv_ - d * 0.5 * a[i]; sd = max((c[i] - stop) * d, SL_FLOOR * a[i]); add(i, 5, d, stop, c[i] + d * 2 * sd, ex)
    if not rows:
        return None
    ev = pl.DataFrame(rows).filter(pl.col("t") >= lo)
    if ev.is_empty():
        return None
    mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[k].to_numpy() for k in ("o", "h", "l", "c"))
    ret, why = label(mt, mo, mh, ml, mc, ev["t"].to_numpy(), ev["d"].to_numpy().astype(float), ev["sd"].to_numpy(), ev["td"].to_numpy(), HOLD * TF)
    risk = ev["sd"].to_numpy() / ev["px"].to_numpy()  # R 단위 = 손절 거리 / 신호 종가
    return ev.with_columns(ret=pl.Series(ret), why=pl.Series(why), gross=pl.Series(ret / risk), net=pl.Series((ret - V.COST) / risk))


def build():
    os.makedirs(OUT, exist_ok=True)
    for seg in ("dev", "recent"):
        parts = []
        for s in P.CORE + P.ALTS:
            if not os.path.isdir(os.path.join(E.ALT_LAKE, s)) and s not in P.CORE:
                continue
            try:
                e = events(s, seg)
            except Exception as ex:  # 자료 부족(상장 폐지 등)
                print(s, seg, "건너뜀", type(ex).__name__, flush=True); continue
            if e is not None:
                parts.append(e); print(s, seg, e.height, flush=True)
        pl.concat(parts, how="diagonal_relaxed").with_columns(lv_tf=pl.lit(TF)).write_parquet(os.path.join(OUT, EV_NAME(seg)))


FEATS = ["kind", "d", "rr", "trend", "adx", "vz", "tk", "clv", "body", "r3", "r12", "height", "age", "touches", "pos", "t_len", "slope",
         "partial", "dev", "atrp"]
PURGE = HOLD * TF * 60 * 10**6 + V.DAY


def describe(x, label_):
    """종류별 · 방향별 기본 성적(학습 전) — 비용 전·후."""
    g = x.group_by("kind", "d").agg(n=pl.len(), gross=pl.col("gross").mean().round(3), net=pl.col("net").mean().round(3),
                                     t=(pl.col("net").mean() / (pl.col("net").std() / pl.len().sqrt())).round(2),
                                     win=(pl.col("net") > 0).mean().round(3)).sort("kind", "d")
    print(f"\n## {label_} 사건 기본 성적")
    for r in g.iter_rows(named=True):
        print(f"  {KIND[r['kind']]:8s} {'롱' if r['d'] > 0 else '숏'}  n={r['n']:>6,}  비용 전 {r['gross']:+.3f}R  비용 후 {r['net']:+.3f}R  t {r['t']:+.2f}  승률 {r['win']*100:.1f}%")


def learn():
    dev = pl.read_parquet(os.path.join(OUT, "events_dev.parquet")).filter(pl.col("net").is_finite()).sort("t")
    rc = pl.read_parquet(os.path.join(OUT, "events_recent.parquet")).filter(pl.col("net").is_finite()).sort("t")
    maj = pl.col("sym").is_in(P.MAJOR)
    describe(dev.filter(maj), "개발 창 메이저"); describe(rc.filter(maj), "최근 창 메이저")
    X = dev.select(FEATS).to_numpy().astype(np.float32); y = (dev["net"].to_numpy() > 0).astype(int); t = dev["t"].to_numpy()
    p = np.full(len(dev), np.nan)
    for lo_, hi_ in V.quarters(int(t.max())):
        tr = t < lo_ - PURGE; te = (t >= lo_) & (t < hi_)
        if tr.sum() < 3000 or not te.any():
            continue
        p[te] = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=200)).fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    m = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=200)).fit(X, y)
    pr = m.predict_proba(rc.select(FEATS).to_numpy().astype(np.float32))[:, 1]
    res = {}
    for seg, x, pp in (("dev", dev, p), ("recent", rc, pr)):
        x = x.with_columns(p=pl.Series(pp)).filter(pl.col("p").is_not_nan() & maj)
        ok = x["p"].to_numpy(); yy = (x["net"].to_numpy() > 0)
        print(f"\n## [{seg}] 학습 선별(메이저, 표본 밖) · AUC {roc_auc_score(yy, ok):.3f} · 사건 {x.height:,}")
        for top in (1.0, 0.3, 0.15, 0.05):
            q = np.quantile(ok, 1 - top) if top < 1 else -1
            g = x.filter(pl.col("p") >= q); nn = g["net"].to_numpy()
            tt = nn.mean() / (nn.std() / np.sqrt(len(nn)))
            print(f"  상위 {top*100:>3.0f}%  n={len(nn):>6,}  비용 전 {g['gross'].mean():+.3f}R  비용 후 {nn.mean():+.3f}R  t {tt:+.2f}  "
                  f"종류 {dict(g.group_by('kind').len().sort('kind').iter_rows())}")
            res[f"{seg}_{top}"] = dict(n=len(nn), gross=float(g["gross"].mean()), net=float(nn.mean()), t=float(tt))
    imp = sorted(zip(FEATS, m.feature_importances_ if hasattr(m, "feature_importances_") else [0] * len(FEATS)), key=lambda z: -z[1])
    V.record_trial("levels", dict(tol=TOL, k=K, zone=ZONE, hold=HOLD, sl_floor=SL_FLOOR, line_min_touch=LINE_MIN_TOUCH, feats=FEATS, univ_eval="major", train="all40"), res)


if __name__ == "__main__":
    if (sys.argv[1] if len(sys.argv) > 1 else "build") != "learn_all":
        {"build": build, "learn": learn}[sys.argv[1] if len(sys.argv) > 1 else "build"]()


# ------------------------------------------------------------------ 2차: 닿는 순간 + 지표·수급·맥락 종합 (정민님 "닿을 때 그거만 보지 말고 지표들이랑 종합해서")
MTF_SRC = [f"{p}_{k}" for p in ("h1", "d1", "w1") for k in ("rsi", "adx", "di", "e20", "e50", "bbw", "dc20", "dc55", "atr_ratio", "vz")]
MTF_LAG = (1, 6, 42)  # 4H 패널 행 기준 4시간 · 1일 · 1주 전 대비 변화


def joined(seg):
    """사건(1H·4H·1D 박스·추세선)에 그 시각까지 알려진 4H 패널 행(as-of, 40종목)을 붙인다. 패널에는 1H·4H·1D·1W 지표·패턴,
    4H 변화율, 수급·맥락이 있고, 여기서 1H·1D·1W 지표의 4시간·1일·1주 변화(mtf_)를 더한다. 방향성 특성은 사건 방향으로 정렬."""
    evs = []
    for tf in [int(x) for x in os.environ.get("TV2_LV_TFS", "60,240,1440").split(",")]:  # 1H 는 비용/R 이 커서 빼고 볼 수 있게
        fn = os.path.join(OUT, EV_NAME(seg, tf))
        if os.path.exists(fn):
            e = pl.read_parquet(fn)
            evs.append(e.with_columns(lv_tf=pl.lit(tf)) if "lv_tf" not in e.columns else e)
    ev = pl.concat(evs, how="diagonal_relaxed").filter(pl.col("net").is_finite()).sort("t")
    pan = V.load(seg, P.CORE + P.ALTS)
    pan = pan.drop([c for c in pan.columns if c.startswith(("yl_", "ys_", "tl_", "ts_", "f_"))] + ["brk48"], strict=False).sort("sym", "t")
    src = [c for c in MTF_SRC if c in pan.columns]
    pan = pan.with_columns([(pl.col(c) - pl.col(c).shift(k)).over("sym").alias(f"mtf_{c}_{k}") for c in src for k in MTF_LAG]).sort("t")
    x = ev.join_asof(pan, on="t", by="sym", strategy="backward", suffix="_pan").with_columns(brk48=pl.col("d").cast(pl.Int8))
    # 방향성 변화(지표 차이 중 RSI·DI·EMA 거리·돈치안 위치)는 사건 방향으로
    dirc = [c for c in x.columns if c.startswith("mtf_") and any(k in c for k in ("_rsi_", "_di_", "_e20_", "_e50_", "_dc20_", "_dc55_"))]
    x = x.with_columns([(pl.col(c) * pl.col("d")).alias(c) for c in dirc])
    return V.aligned(x).sort("t")


def learn_all():
    dev = joined("dev"); rc = joined("recent")
    pan_feats = [f for f in V.features(dev) if f not in FEATS and f not in ("px", "sd", "td", "ret", "why", "gross", "net", "brk48", "d")
                 and not f.startswith("mtf_") and f != "lv_tf"]
    mtf = [f for f in dev.columns if f.startswith("mtf_")]
    sets = {"닿음만(20)": FEATS,
            "닿음+압축지표·수급(41+11)": FEATS + [f for f in V.hyp(pan_feats) if f in rc.columns],
            "닿음+전체(지표·패턴·변화·수급·맥락)": FEATS + [f for f in pan_feats if f in rc.columns],
            "닿음+전체+다중TF 변화+선 TF": FEATS + ["lv_tf"] + [f for f in pan_feats if f in rc.columns] + mtf}
    if os.environ.get("TV2_LV_SETS") == "last":
        sets = dict(list(sets.items())[-1:])
    maj = pl.col("sym").is_in(P.MAJOR); t = dev["t"].to_numpy(); y = (dev["net"].to_numpy() > 0).astype(int)
    res = {}
    for nm, fs in sets.items():
        X = dev.select(fs).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
        p = np.full(len(dev), np.nan)
        for lo_, hi_ in V.quarters(int(t.max())):
            tr = t < lo_ - 21 * V.DAY; te = (t >= lo_) & (t < hi_)  # purge = 최장 보유(1D 20일) + 1일
            if tr.sum() < 3000 or not te.any():
                continue
            cols = np.isfinite(X[tr]).sum(0) >= 100
            p[te] = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=200)).fit(X[tr][:, cols], y[tr]).predict_proba(X[te][:, cols])[:, 1]
        m = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=200)).fit(X, y)
        Xr = rc.select(fs).to_numpy().astype(np.float32); Xr[~np.isfinite(Xr)] = np.nan
        pr = m.predict_proba(Xr)[:, 1]
        print(f"\n######## {nm} · 특성 {len(fs)}개")
        for seg, x, pp in (("dev", dev, p), ("recent", rc, pr)):
            x = x.with_columns(p=pl.Series(pp)).filter(pl.col("p").is_not_nan() & maj)
            ok = x["p"].to_numpy(); yy = x["net"].to_numpy() > 0
            print(f"  [{seg}] AUC {roc_auc_score(yy, ok):.3f} · 메이저 사건 {x.height:,}")
            for top in (1.0, 0.15, 0.05):
                q = np.quantile(ok, 1 - top) if top < 1 else -1
                g = x.filter(pl.col("p") >= q); nn = g["net"].to_numpy(); tt = nn.mean() / (nn.std() / np.sqrt(len(nn)))
                kinds = {f"{KIND[k]}·{tf}": v for k, tf, v in g.group_by("kind", "lv_tf").len().sort("kind", "lv_tf").iter_rows() if v >= max(3, len(nn) // 20)}
                print(f"    상위 {top*100:>3.0f}%  n={len(nn):>6,}  비용 전 {g['gross'].mean():+.3f}R  비용 후 {nn.mean():+.3f}R  t {tt:+.2f}  {kinds}")
                res[f"{nm}_{seg}_{top}"] = dict(n=len(nn), net=float(nn.mean()), t=float(tt))
            for tf in sorted(x["lv_tf"].unique().to_list()):  # 선 시간봉별 상위 15 %(그 시간봉 사건 안 순위)
                g0 = x.filter(pl.col("lv_tf") == tf); q = np.quantile(g0["p"].to_numpy(), 0.85); g = g0.filter(pl.col("p") >= q)
                nn = g["net"].to_numpy()
                print(f"    선 {tf}분 상위 15%  n={len(nn):>5,}  비용 전 {g['gross'].mean():+.3f}R  비용 후 {nn.mean():+.3f}R  t {nn.mean() / (nn.std() / np.sqrt(len(nn))):+.2f}"
                      f"  (전체 {g0.height:,}건 비용 후 {g0['net'].mean():+.3f}R)")
            if seg == "dev":
                x.select("sym", "t", "kind", "d", "lv_tf", "p", "net", "gross").write_parquet(os.path.join(OUT, f"oos_{len(fs)}.parquet"))
    V.record_trial("levels_all", dict(sets={k: len(v) for k, v in sets.items()}, univ_eval="major", train="all40"), res)


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "learn_all":
    learn_all()
