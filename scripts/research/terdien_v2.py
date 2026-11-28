"""TERDIEN V2 방향 모델 (2026-10-25, 정민님 "모든 변동성 시작지점에서 정확하게 롱/숏 맞추는지 … 틀리면 왜 틀렸는지 분석하면서
세부수치 다듬고"). 패널 = terdien_v2_panel.py (1시간 봉, 그 봉 마감에 알 수 있는 특성 + 1분 경로 라벨).

사건(변동성 시작점): 1시간 봉 범위 ≥ ONSET_RANGE × ATR, 또는 수축(볼린저 폭 백분위 < SQZ) 직후 20봉 돈치안 끝 돌파.
정답: 진입(다음 1분 시가) 뒤 +M·ATR 과 −M·ATR 중 먼저 닿은 쪽(1분 경로, 같은 1분 = 불리 처리). 시간 만료 행은 방향 판정에서 제외.
모델: HistGradientBoostingClassifier(P(위로 먼저)), 전 종목 풀링. 분기 워크포워드 — 각 분기 시작 전에 라벨이 끝난 행만
  학습(purge = 라벨 최대 보유 48h + embargo 24h). 하이퍼파라미터는 사전 고정(아래 HGB), 시도 횟수는 trials.jsonl 에 누적.
보고: 정확도는 '확신도 상위 몇 %만 낼 때'의 곡선으로만(한 숫자 금지), 종목·연도별, 그리고 매매 결과(sim_book).
사용: py -3.12 scripts/research/terdien_v2.py wf            # 개발 창 워크포워드 → oos_dev.parquet + trials.jsonl
"""
import json
import os
import sys
import time

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2_panel as P

H = 3600 * 10**6
DAY = 24 * H
M_TAG = os.environ.get("TV2_M", "1p5")  # 정답 거리 태그 — 패널 PAIRS 중 하나(대칭 "1p5", 비대칭 "1p5_3p0")
ONSET_RANGE = 1.8  # 봉 범위 / ATR14 — 평소 봉(중앙값 ≈ 1.0)의 약 2배 # unverified initial
SQZ = 0.25  # 볼린저 폭 백분위 — 하위 25 % = 수축 # unverified initial
PURGE = P.HORIZON_BARS * P.BAR * 60 * 10**6 + DAY
FOLD0 = "2022-08-01"  # 첫 시험 분기 — 그 전 1년 = 첫 학습분
HGB = dict(max_iter=400, learning_rate=0.04, max_leaf_nodes=31, min_samples_leaf=300, l2_regularization=1.0,
           max_features=0.6, early_stopping=False, random_state=20261025)
TRIALS = os.path.join(P.OUT, "trials.jsonl")
DROP = {"sym", "t", "o", "h", "l", "c", "atr", "entry", "mfe", "mae", "close_t", "sym_id"}  # sym_id: 구간마다 번호가 달라질 수 있음


def load(seg, syms=None):
    pre = f"panel_{P.TAG}{seg}_"
    files = sorted(f for f in os.listdir(P.OUT) if f.startswith(pre) and f.endswith(".parquet") and f[len(pre):-8].isalpha())
    if syms is None and os.environ.get("TV2_UNIV", "major") == "major":
        syms = P.MAJOR
    if syms:
        files = [f for f in files if f[len(pre):-8] in syms]
    d = pl.concat([pl.read_parquet(os.path.join(P.OUT, f)) for f in files], how="diagonal_relaxed")
    if os.environ.get("TV2_EXTRA") == "1":  # 새 정보원 4H 특성(terdien_v2_extra — 메이저만 값이 있음)
        import terdien_v2_extra as XF
        d = XF.join(d, seg)
    bp = P.BP
    prev_bbp = pl.col(f"{bp}_bbp").shift(1).over("sym")
    # 시장 폭(같은 마감 시각의 전 종목 단면 — 그 시각에 모두 알려진 값): 돌파 방향 평균·일봉 추세 위 비율·12봉 수익 평균
    if os.environ.get("TV2_BREADTH", "1") == "1":
        br = d.group_by("t").agg(br_brk=pl.col("brk48").cast(pl.Float64).mean(), br_trend=(pl.col("d1_e50") > 0).cast(pl.Float64).mean(),
                                 br_r12=pl.col(f"{bp}_r12").mean(), br_n=pl.len())
        d = d.join(br, on="t", how="left")
    d = d.sort(["sym", "t"]).with_columns(
        sym_id=pl.col("sym").cast(pl.Categorical).to_physical().cast(pl.Int16),
        onset=((pl.col(f"{bp}_range") >= ONSET_RANGE) | ((prev_bbp < SQZ) & (pl.col(f"{bp}_dc20").abs() >= 0.49))).fill_null(False))
    return d


def features(d):
    """학습 특성 — 라벨·가격 원값 제외, 값의 절반 이상이 비어 있는 열(예: 주봉 120봉 창) 제외."""
    out = []
    for c in d.columns:
        if c in DROP or c.startswith(("yl_", "ys_", "tl_", "ts_", "f_", "raw_")) or c == "onset" or d[c].dtype == pl.Utf8:
            continue
        col = d[c].cast(pl.Float64)
        if (col.is_null() | col.is_nan()).mean() <= 0.5:
            out.append(c)
    return out


def label(d):
    """+1 = 위가 먼저(롱 정답), 0 = 아래가 먼저(숏 정답), NaN = 시간 만료."""
    y = d[f"yl_{M_TAG}"].to_numpy()
    return np.where(y == 1, 1.0, np.where(y == -1, 0.0, np.nan))


def quarters(t_max):
    out, a = [], np.datetime64(FOLD0, "M")
    while True:
        b = a + np.timedelta64(3, "M")
        lo, hi = int(a.astype("datetime64[us]").astype(np.int64)), int(b.astype("datetime64[us]").astype(np.int64))
        if lo >= t_max:
            return out
        out.append((lo, min(hi, t_max + 1)))
        a = b


def walk_forward(d, feats, only_onset_train=False):
    X = d.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan; y = label(d); t = d["t"].to_numpy()
    on = d["onset"].to_numpy(); p = np.full(len(d), np.nan)
    for lo, hi in quarters(int(t.max())):
        tr = (t < lo - PURGE) & np.isfinite(y) & (on if only_onset_train else True)
        te = (t >= lo) & (t < hi)
        if tr.sum() < 5000 or not te.any():
            continue
        cols = np.isfinite(X[tr]).sum(0) >= 100
        m = HistGradientBoostingClassifier(**HGB).fit(X[tr][:, cols], y[tr])
        p[te] = m.predict_proba(X[te][:, cols])[:, 1]
        print(f"  fold {str(np.datetime64(lo, 'us'))[:10]} train {tr.sum():,} test {te.sum():,}", flush=True)
    return p


def coverage_table(p, y, mask, cov=(1.0, 0.5, 0.2, 0.1, 0.05, 0.02)):
    """확신도(|p − 0.5|) 상위 비율별 방향 적중률. 시간 만료(NaN) 행은 빼고 센다."""
    ok = mask & np.isfinite(p) & np.isfinite(y)
    conf = np.abs(p[ok] - 0.5); hit = ((p[ok] > 0.5) == (y[ok] == 1)).astype(float)
    o = np.argsort(-conf); out = []
    for c in cov:
        k = max(1, int(len(o) * c)); h = hit[o[:k]]
        out.append(dict(coverage=c, n=k, acc=float(h.mean()), se=float(h.std() / np.sqrt(k)), thr=float(conf[o[k - 1]] + 0.5)))
    return out


def record_trial(kind, cfg, metrics):
    os.makedirs(P.OUT, exist_ok=True)
    with open(TRIALS, "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(at=int(time.time()), kind=kind, cfg=cfg, metrics=metrics), ensure_ascii=False) + "\n")


def run_wf():
    d = load("dev"); feats = features(d)
    print(f"패널 {d.height:,}행 · 종목 {d['sym'].n_unique()} · 특성 {len(feats)} · 변동성 시작점 {int(d['onset'].sum()):,}", flush=True)
    p = walk_forward(d, feats)
    y = label(d); on = d["onset"].to_numpy(); t = d["t"].to_numpy()
    res = {}
    for name, mask in (("전체 봉", np.ones(len(d), bool)), ("변동성 시작점", on)):
        ok = mask & np.isfinite(p) & np.isfinite(y)
        res[name] = dict(auc=float(roc_auc_score(y[ok], p[ok])), base_up=float(y[ok].mean()), table=coverage_table(p, y, mask))
        print(f"\n## {name}: AUC {res[name]['auc']:.3f} · 표본 {ok.sum():,} · 위 먼저 비율 {res[name]['base_up']:.3f}")
        for r in res[name]["table"]:
            print(f"  상위 {r['coverage']*100:>4.0f}%  n={r['n']:>7,}  적중 {r['acc']*100:5.1f}% ± {r['se']*100:.1f}  (p≥{r['thr']:.3f})")
    out = d.select("sym", "t", "c", "atr", "entry", "onset", "mfe", "mae", *[c for c in d.columns if c.startswith(("yl_", "ys_", "tl_", "ts_"))]).with_columns(p=pl.Series(p))
    out.write_parquet(os.path.join(P.OUT, f"oos_dev_{M_TAG}.parquet"))
    record_trial("wf", dict(m=M_TAG, onset_range=ONSET_RANGE, sqz=SQZ, hgb=HGB, feats=len(feats), syms=d["sym"].unique().to_list()),
                 {k: dict(auc=v["auc"], top10=v["table"][3]["acc"], top2=v["table"][5]["acc"]) for k, v in res.items()})


# ------------------------------------------------------------------ 매매 시뮬레이션 (1분 경로)
COST = 0.0004 * 2 + 0.0005 * 2  # 왕복 수수료 테이커 0.04 %×2 + 슬리피지 0.05 %×2(진입·청산) — 진입가 대비
COST_LIMIT = 0.0002 + 0.0004 + 0.0005  # 지정가 진입(메이커 0.02 %, 슬리피지 0) + 시장가 청산


from numba import njit  # noqa: E402


@njit(cache=True)
def simulate(mt, mo, mh, ml, mc, t_sig, long, atr, sl_m, tp_m, max_min, cut_min, cut_r, trail_m, pull_m, fill_min, sl_dist, tp_dist, trail_long=0.0):
    """종목 하나의 신호들(시간순)을 1분 경로로 체결. 종목당 1포지션(열려 있으면 새 신호 건너뜀).
    손절 = 진입 ∓ sl_m·ATR · 익절 = ± tp_m·ATR · 빠른 손절: cut_min 분 안에 +cut_r R 에 못 닿으면 그 분 종가로 청산 ·
    추적 손절: 최고 유리 가격에서 trail_m·ATR(0 = 끔) · 최대 보유 max_min 분. 같은 1분에 손절·익절 = 손절.
    pull_m > 0 = 지정가 진입: 신호 가격에서 pull_m·ATR 되돌린 가격에 fill_min 분 동안 대기, 안 닿으면 신호 취소.
    체결된 그 1분부터 손절을 검사한다(보수)."""
    n = len(t_sig); t_exit = np.zeros(n, np.int64); px_in = np.full(n, np.nan); px_out = np.full(n, np.nan)
    why = np.zeros(n, np.int8); taken = np.zeros(n, np.bool_); busy_until = -1
    j = 0
    for i in range(n):
        if t_sig[i] < busy_until:
            continue
        while j < len(mt) and mt[j] < t_sig[i]:
            j += 1
        if j >= len(mt) or mt[j] != t_sig[i] or not (atr[i] > 0):
            continue
        a = atr[i]; d = 1.0 if long[i] else -1.0
        if pull_m > 0:
            lim = mo[j] - d * pull_m * a; f_end = min(j + fill_min, len(mt)); jf = -1
            for q in range(j, f_end):
                if (ml[q] <= lim) if d > 0 else (mh[q] >= lim):
                    jf = q; break
            if jf < 0:
                continue
            e = lim; j = jf
        else:
            e = mo[j]
        sd = sl_dist[i] if sl_dist[i] > 0 else sl_m * a  # 구조 손절 거리(가격) — 없으면 sl_m·ATR
        sl = e - d * sd; tp = e + d * (tp_dist[i] if tp_dist[i] > 0 else tp_m * a); best = e; reached = False  # 구조 목표 거리(가격)
        end = min(j + max_min, len(mt)); k = j; out = np.nan; w = 0
        while k < end:
            lo_hit = (ml[k] <= sl) if d > 0 else (mh[k] >= sl)
            tp_hit = (mh[k] >= tp) if d > 0 else (ml[k] <= tp)
            if lo_hit:
                out = sl; w = 1; break
            if tp_hit:
                out = tp; w = 2; break
            fav = mh[k] if d > 0 else ml[k]
            if (fav - best) * d > 0:
                best = fav
            if (best - e) * d >= cut_r * sd:
                reached = True
            tm = trail_long if (trail_long > 0 and d > 0) else trail_m  # 롱만 다른 추적 폭(비대칭)
            if tm > 0 and reached:
                ns = best - d * tm * a
                if (ns - sl) * d > 0:
                    sl = ns
            if cut_min > 0 and not reached and k - j + 1 >= cut_min:
                out = mc[k]; w = 3; break
            k += 1
        if w == 0:
            k = end - 1; out = mc[k]; w = 4
        taken[i] = True; px_in[i] = e; px_out[i] = out; why[i] = w; t_exit[i] = mt[k] + 60_000_000; busy_until = t_exit[i]
    return taken, px_in, px_out, why, t_exit


EXIT = dict(sl_m=1.5, tp_m=3.0, max_h=48, cut_h=0, cut_r=0.5, trail_m=0.0, pull_m=0.0, fill_h=24)  # v0 — 차트로 다듬는다 # unverified initial
WHY = {1: "손절", 2: "익절", 3: "빠른 손절", 4: "시간 만료"}


def run_trades(p_file=None, conf=0.15, onset_only=True, exit_cfg=None, seg="dev", out_name="trades_dev.parquet"):
    """확신도 |p − 0.5| ≥ conf 인 신호(기본: 변동성 시작점만)를 체결해 trades 파일로."""
    x = EXIT | (exit_cfg or {})
    o = pl.read_parquet(p_file or os.path.join(P.OUT, f"oos_{seg}_{M_TAG}.parquet")).filter(pl.col("p").is_not_nan())
    if "brk48" in o.columns and conf < 0:  # 상대 순위: conf = −(상위 비율)
        sig = rank_filter(o, top=-conf).with_columns(long=pl.col("brk48") > 0)
    elif "brk48" in o.columns:  # 돌파 지속 모델: 방향 = 돌파 쪽, conf = P(목표 먼저) 하한
        sig = o.filter(pl.col("p") >= conf).with_columns(long=pl.col("brk48") > 0)
    else:
        sig = o.filter(((pl.col("p") - 0.5).abs() >= conf) & (pl.col("onset") if onset_only else True)).with_columns(long=pl.col("p") > 0.5)
    rows = []
    for sym in sig["sym"].unique().to_list():
        s = sig.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]
        m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        a_ = s["atr"].to_numpy()
        if x.get("struct") and "brk_dist" in s.columns:  # 돌파 경계 − 0.25 ATR 밖(최소 0.75·최대 sl_m ATR)
            sdist = np.clip((s["brk_dist"].to_numpy() + 0.25) * a_, 0.75 * a_, x["sl_m"] * a_)
        else:
            sdist = np.zeros(len(a_))
        tk, pin, pout, why, te = simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), s["atr"].to_numpy(),
                                          x["sl_m"], x["tp_m"], int(x["max_h"] * 60), int(x["cut_h"] * 60), x["cut_r"], x["trail_m"],
                                          x["pull_m"], int(x["fill_h"] * 60), sdist, np.zeros(len(a_)), float(x.get("trail_long", 0.0)))
        d = np.where(s["long"].to_numpy(), 1.0, -1.0); a = s["atr"].to_numpy()
        risk = np.where(sdist > 0, sdist, x["sl_m"] * a) / pin
        net = ((pout - pin) / pin * d - (COST_LIMIT if x["pull_m"] > 0 else COST)) / risk
        rows.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why),
                                   t_exit=pl.Series(te), net=pl.Series(net), stop_pct=pl.Series(risk),
                                   sl=pl.Series(pin - d * risk * pin), tp=pl.Series(pin + d * x["tp_m"] * a)).filter(pl.col("taken")))
    tr = pl.concat(rows).sort("t")
    tr.write_parquet(os.path.join(P.OUT, out_name))
    return tr, x


def summarize(tr, label=""):
    n = tr.height; net = tr["net"].to_numpy()
    w = (net > 0).mean(); t_ = net.mean() / (net.std() / np.sqrt(n)) if n > 1 else np.nan
    by = tr.group_by("why").agg(pl.len().alias("n"), pl.col("net").mean().alias("avgR")).sort("why")
    print(f"{label} 거래 {n:,} · 승률 {w*100:.1f}% · 평균 {net.mean():+.3f}R · t {t_:.2f} · 합 {net.sum():+.0f}R · 롱 {int(tr['long'].sum())} / 숏 {int((~tr['long']).sum())}")
    print("   " + " · ".join(f"{WHY[r['why']]} {r['n']}건 {r['avgR']:+.2f}R" for r in by.iter_rows(named=True)))
    return dict(n=n, win=float(w), avgR=float(net.mean()), t=float(t_))


# ------------------------------------------------------------------ 구조 돌파 지속 모델
DIRECTIONAL = ("br_brk", "br_r12", "_r1", "_r3", "_r12", "_body", "_clv", "_e20", "_e50", "_e200", "_e20s", "_di", "_dc20", "_dc55", "tk1", "tk4", "tk24",
               "vwap24", "m15_r", "btc_r1", "btc_r12", "btc_h4_r3", "btc_d1_r3", "btc_h4_e50", "btc_d1_e50", "rs12", "fund", "fund_z",
               "top_ls_c24", "g_ls_z")
DY_DIR_SRC = ("px", "btc", "tbr", "fund", "top_ls", "g_ls", "rsi")  # 부호가 방향을 뜻하는 변화 원천
# 부호가 방향을 뜻하는 패턴 특성(terdien_v2_patterns): +1 = 상방 신호. 돌파 방향과 곱해 '돌파 쪽에 유리한가'로 맞춘다
PATTERN_SIGNED = ("_div_rsi", "_div_macd", "_div_cvd", "_struct", "_bos", "_tl_brk", "_dbl", "_flag", "_macd_h", "_macd_x", "_obv_div",
                  "_d_swh", "_d_swl", "_tl_res", "_tl_sup")
BRK_PAIR = os.environ.get("TV2_BRK", "1p5_3p0")  # (손절 1.5, 목표 3.0) ATR — 매매와 같은 비대칭 # unverified initial


def aligned(d):
    """돌파 방향(side = ±1)으로 방향성 특성의 부호를 맞춘 사본 — '돌파 쪽으로 유리한가'를 한 축으로."""
    side = pl.col("brk48").cast(pl.Float64)
    cols = [c for c in d.columns if not c.startswith(("dy_", "raw_")) and (c.endswith(DIRECTIONAL) or c in DIRECTIONAL or c.endswith(PATTERN_SIGNED))]
    rsi = [c for c in d.columns if c.endswith("_rsi") and "div_" not in c and not c.startswith("dy_")]
    half = [c for c in d.columns if c.endswith(("_stoch",))]  # 0..1 → 0.5 기준
    extra = [((pl.col("br_trend") - 0.5) * side).alias("a_br_trend")] if "br_trend" in d.columns else []
    # 변화 특성(terdien_v2_dynamics): 방향성 원천의 변화·가속·이례성·기울기·연속·모양은 돌파 방향으로, 상대 위치는 0.5 기준
    dyn_dir = [c for c in d.columns if c.startswith("dy_") and any(f"_{s}_" in c + "_" for s in DY_DIR_SRC)
               and c.startswith(("dy_chg_", "dy_acc_", "dy_z_", "dy_slope_", "dy_streak_"))] +               [c for c in d.columns if c.startswith(("dy_sh_ret_", "dy_sh_tbr_"))]
    dyn_rk = [c for c in d.columns if c.startswith("dy_rk_") and any(f"_{s}_" in c for s in DY_DIR_SRC)]
    extra += [(pl.col(c) * side).alias(f"a_{c}") for c in d.columns if c.startswith("xd_")]  # 새 정보원 방향성 특성
    extra += [(pl.col(c) * side).alias(f"a_{c}") for c in dyn_dir] + [((pl.col(c) - 0.5) * side).alias(f"a_{c}") for c in dyn_rk]
    return d.with_columns([(pl.col(c) * side).alias(f"a_{c}") for c in cols] + [((pl.col(c) - 50) * side).alias(f"a_{c}") for c in rsi]
                          + [((pl.col(c) - 0.5) * side).alias(f"a_{c}") for c in half] + extra)


def select_top(X, y, k, max_corr=0.9):
    """단일 특성 AUC 의 |AUC − 0.5| 순으로 k 개. 이미 고른 것과 상관 > max_corr 이면 건너뜀(같은 정보 중복 방지)."""
    from scipy.stats import rankdata
    n, m = X.shape; score = np.zeros(m)
    pos = y == 1; npos, nneg = pos.sum(), (~pos).sum()
    for j in range(m):
        x = X[:, j]; ok = np.isfinite(x)
        if ok.sum() < 500:
            continue
        r = rankdata(x[ok]); p_ = pos[ok]
        auc = (r[p_].sum() - p_.sum() * (p_.sum() + 1) / 2) / max(p_.sum() * (~p_).sum(), 1)
        score[j] = abs(auc - 0.5)
    keep = np.zeros(m, bool); chosen = []
    Z = np.where(np.isfinite(X), X, np.nan)
    for j in np.argsort(-score):
        if len(chosen) >= k or score[j] == 0:
            break
        dup = False
        for c in chosen:
            a, b_ = Z[:, j], Z[:, c]; ok = np.isfinite(a) & np.isfinite(b_)
            if ok.sum() > 100 and abs(np.corrcoef(a[ok], b_[ok])[0, 1]) > max_corr:
                dup = True; break
        if not dup:
            chosen.append(j); keep[j] = True
    return keep


def brk_label(d):
    """돌파 방향으로 목표 먼저 = 1, 손절 먼저 = 0, 시간 만료 = NaN."""
    yl, ys = d[f"yl_{BRK_PAIR}"].to_numpy(), d[f"ys_{BRK_PAIR}"].to_numpy(); s = d["brk48"].to_numpy()
    y = np.where(s > 0, yl, ys)
    return np.where(y == 1, 1.0, np.where(y == -1, 0.0, np.nan))


def run_brk():
    d = load("dev").filter(pl.col("brk48") != 0)
    d = aligned(d); feats = features(d)
    if os.environ.get("TV2_FEATS") == "compact":
        feats = compact(feats)
    elif os.environ.get("TV2_FEATS") == "hyp":
        feats = hyp(feats)
    elif os.environ.get("TV2_FEATS") in ("dyn", "dyn+compact"):
        feats = dynamic(feats, with_compact=os.environ["TV2_FEATS"] == "dyn+compact")
    print(f"특성 {len(feats)}개 ({os.environ.get('TV2_FEATS', 'all')})", flush=True)
    if os.environ.get("TV2_NOPAT") == "1":  # 비교용: 지표·패턴 특성 전부 제외
        pat = ("div_", "tl_", "struct", "bos", "choch", "dbl", "tri", "flag", "sqz", "macd", "stoch", "obv", "vdry", "d_sw")
        feats = [f for f in feats if not any(p in f for p in pat)]
    y = brk_label(d); t = d["t"].to_numpy()
    X = d.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    p = np.full(len(d), np.nan)
    for lo, hi in quarters(int(t.max())):
        tr = (t < lo - PURGE) & np.isfinite(y); te = (t >= lo) & (t < hi)
        if tr.sum() < int(os.environ.get("TV2_MIN_TRAIN", 3000)) or not te.any():
            continue
        cols = np.isfinite(X[tr]).sum(0) >= 100  # 이 분기 학습분에 값이 거의 없는 열(초기 구간 장기 창)은 제외
        if os.environ.get("TV2_SELECT"):  # 이 분기 학습분만으로 단일 특성 판별력 상위 K개(시험 구간 정보 없음)
            cols &= select_top(X[tr], y[tr], int(os.environ["TV2_SELECT"]))
        cfg = dict(HGB_BRK)
        if os.environ.get("TV2_MONO", "1") == "1":
            cfg["monotonic_cst"] = [MONO.get(f, 0) for f, k in zip(feats, cols) if k]
        p[te] = HistGradientBoostingClassifier(**cfg).fit(X[tr][:, cols], y[tr]).predict_proba(X[te][:, cols])[:, 1]
    ok = np.isfinite(p) & np.isfinite(y)
    sl, tp = (float(x.replace("p", ".")) for x in BRK_PAIR.split("_"))
    print(f"돌파 사건 {d.height:,} · 시험 {ok.sum():,} · 기본 성공률 {y[ok].mean()*100:.1f}% (손절 {sl}·목표 {tp} ATR, 손익분기 {sl/(sl+tp)*100:.1f}%) · AUC {roc_auc_score(y[ok], p[ok]):.3f}")
    o = np.argsort(-p[ok]); yy = y[ok][o]; res = []
    for c in (1.0, 0.5, 0.3, 0.2, 0.1, 0.05):
        k = max(1, int(len(o) * c)); w = yy[:k].mean(); er = (w * tp - (1 - w) * sl) / sl
        res.append(dict(coverage=c, n=k, win=float(w), exp_r=float(er)))
        print(f"  상위 {c*100:>3.0f}%  n={k:>6,}  성공 {w*100:5.1f}% ± {yy[:k].std()/np.sqrt(k)*100:.1f}  기대 {er:+.3f}R(비용 전)")
    out = d.select("sym", "t", "c", "atr", "entry", "brk48", *[c for c in d.columns if c.startswith(("yl_", "ys_"))]).with_columns(
        p=pl.Series(p), onset=pl.lit(True))
    out.write_parquet(os.path.join(P.OUT, f"oos_brk_{P.TAG}{BRK_PAIR}.parquet"))
    record_trial("brk", dict(pair=BRK_PAIR, hgb=HGB_BRK, feats=len(feats), syms=d["sym"].n_unique()),
                 dict(auc=float(roc_auc_score(y[ok], p[ok])), table=res))


HGB_BRK = dict(HGB, min_samples_leaf=150, max_iter=300)
# 단조 제약(돌파 쪽 정렬 특성): 진 거래·이긴 거래 비교(2026-10-25 1차 모델 표본 밖 거래 685건)와 변동성 수축 돌파 문헌이
# 같은 방향을 가리키는 축만 — 몸통·테이커 매수세·주봉 추세는 클수록, 수축 비율·박스 폭은 작을수록 유리. 크기는 모델이 정한다.
MONO = {"a_h4_body": 1, "a_tk4": 1, "a_w1_e20": 1, "a_d1_e50": 1, "h4_atr_ratio": -1, "box48": -1}


# ------------------------------------------------------------------ 최종 1회 시험 (VAL-V3-01)
FINAL = dict(pair="2p0_4p0", p_min=0.5, long_needs_d1_trend=True,
             exit=dict(sl_m=2.0, tp_m=20, max_h=384, trail_m=4.0, cut_r=1.0))  # 2026-10-25 개발 창에서 고정


PASS = "VAL 거래 평균 R > 0 이고 t ≥ 2.0 · 숏 평균 R > 0 · sim_book 위험 1 % 시가평가 낙폭 < 50 %"  # 실행 전 등록


def run_final(seg="test"):
    """개발 창 전체 돌파 사건으로 학습한 모델 1개를 seg 돌파 사건에 그대로 적용. seg = test(VAL-V3-01, 단 1회) · recent(리허설).
    사양 = FINAL(개발 창에서 고정, 이 함수 안에서 바꾸지 않는다). 합격 기준 = PASS(실행 전 기록). 결과는 trials.jsonl 에."""
    assert P.BAR == 240 and BRK_PAIR == FINAL["pair"]
    flag = os.path.join(P.OUT, "final_val_opened.json")
    if seg == "test":
        if os.path.exists(flag) and json.load(open(flag, encoding="utf-8")).get("state") == "done":
            raise SystemExit("VAL-V3-01 은 이미 1회 열렸다 — 재실행 금지(" + flag + ")")
        n_trials = sum(1 for _ in open(TRIALS, encoding="utf-8"))
        with open(flag, "w", encoding="utf-8") as fh:
            json.dump(dict(state="started", at=int(time.time()), spec=FINAL, hgb=HGB_BRK, mono=MONO, pass_rule=PASS,
                           trials_before=n_trials), fh, ensure_ascii=False)
        E.OPENED_VALIDATION.add("VAL-V3-01")
    syms = P.CORE + [a for a in P.ALTS if os.path.isdir(os.path.join(E.ALT_LAKE, a))]
    mkt = P.market_series()
    for s in ["BTC"] + [x for x in syms if x != "BTC"]:
        P.build(s, seg, mkt)
    P.add_btc_relative(seg, syms)
    dev = aligned(load("dev").filter(pl.col("brk48") != 0)); te = aligned(load(seg).filter(pl.col("brk48") != 0))
    feats = [f for f in features(dev) if f in te.columns]
    y = brk_label(dev); ok = np.isfinite(y)
    X = dev.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    cfg = dict(HGB_BRK, monotonic_cst=[MONO.get(f, 0) for f in feats])
    m = HistGradientBoostingClassifier(**cfg).fit(X[ok], y[ok])
    Xt = te.select(feats).to_numpy().astype(np.float32); Xt[~np.isfinite(Xt)] = np.nan
    p = m.predict_proba(Xt)[:, 1]
    oos = te.select("sym", "t", "c", "atr", "entry", "brk48", "d1_e50", *[c for c in te.columns if c.startswith(("yl_", "ys_"))]).with_columns(
        p=pl.Series(p), onset=pl.lit(True))
    yt = brk_label(te); okt = np.isfinite(yt)
    print(f"[{seg}] 돌파 사건 {te.height:,} · 판정 가능 {okt.sum():,} · 기본 성공률 {yt[okt].mean()*100:.1f}% · AUC {roc_auc_score(yt[okt], p[okt]):.3f}")
    for th in (0.4, 0.5, 0.6):
        s = okt & (p >= th)
        print(f"  p≥{th}: n={s.sum():,} 성공 {yt[s].mean()*100:.1f}%")
    sel = oos.filter(~((pl.col("brk48") > 0) & (pl.col("d1_e50") <= 0)))  # 롱은 일봉 추세 위에서만
    fn = f"oos_final_{seg}.parquet"; sel.write_parquet(os.path.join(P.OUT, fn))
    tr, x = run_trades(p_file=os.path.join(P.OUT, fn), conf=FINAL["p_min"], exit_cfg=FINAL["exit"], seg=seg, out_name=f"trades_{seg}.parquet")
    r = summarize(tr, f"[{seg}] 고정 사양")
    for L in (False, True):
        g = tr.filter(pl.col("long") == L)
        if g.height:
            print(f"   {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R 승률 {(g['net'] > 0).mean()*100:.1f}%")
    import portfolio_eval as PE
    for s_ in tr["sym"].unique().to_list():
        PE.CAP.setdefault(s_, 10)
    rows = [dict(sl="ASIG", sym=q["sym"], t=q["t"], t_exit=q["t_exit"], net=q["net"], z=0.0, stop_pct=q["stop_pct"], long=q["long"])
            for q in tr.iter_rows(named=True)]
    a0, b0 = P.SEGS[seg]
    syms_t = tr["sym"].unique().to_list()
    bars = PE.load_mtm_bars(syms_t, a0, b0); adv = PE.load_adv(syms_t, a0, b0)
    for risk in (0.005, 0.01):
        o = PE.sim_book(rows, {"ASIG": risk}, bars=bars, adv=adv)
        r[f"book_{risk}"] = dict(eq=o["eq"], mdd_mtm=o["mdd_mtm"])
        print(f"   위험 {risk*100:.1f}%: {o['eq']:.2f}배 · 시가평가 낙폭 {o['mdd_mtm']*100:.1f}% · 실현 낙폭 {o['mdd']*100:.1f}% · 거래 {o['n']}")
    print("   (창 끝에 열려 있던 거래는 창 마지막 분 종가로 닫힘)")
    record_trial(f"final_{seg}", dict(spec=FINAL, pass_rule=PASS), r)
    if seg == "test":
        st = json.load(open(flag, encoding="utf-8")); st.update(state="done", done_at=int(time.time()), result=r)
        json.dump(st, open(flag, "w", encoding="utf-8"), ensure_ascii=False, default=float)


# ------------------------------------------------------------------ 압축 특성 · 상대 순위 기준 (2026-10-25 2차)
# 압축 세트: 개별 판별력·비교 실험(지표·패턴 89개 제외 시 상위 10 % 43.4 → 47.2 %)에서 남은 축만. 이름 앞부분으로 고른다.
COMPACT = ("a_h4_r3", "a_h4_r12", "a_h4_body", "a_h4_e50", "a_h4_dc55", "a_d1_r3", "a_d1_r12", "a_d1_e50", "a_d1_dc20", "a_d1_dc55",
           "a_d1_di", "a_w1_r1", "a_w1_r3", "a_w1_body", "a_w1_e20", "a_w1_dc20", "a_h1_r12", "a_tk4", "a_tk24", "tk24", "a_fund_z",
           "oi_c24", "oi_z", "a_g_ls_z", "a_btc_r12", "a_btc_h4_e50", "btc_h4_e50", "a_br_brk", "br_brk", "box48", "brk_dist",
           "brk_prev", "h4_atr_ratio", "h4_range", "d1_bbp", "w1_atr_ratio", "dvol", "dvol_c24", "dow", "hour", "h4_vz")


def compact(feats):
    return [f for f in feats if f in COMPACT]


def compact_x(feats):
    """압축 41개 + 새 정보원(돌파 방향 정렬 a_xd_* · 방향 없는 xn_*)."""
    return compact(feats) + [f for f in feats if f.startswith(("a_xd_", "xn_"))]


# 가설 변화 특성(2026-10-25, 정민님 "기간 동안의 등락율·패턴"): 덤프 360개 대신 시장 구조 가설별 하나씩 압축 41개에 더한다.
# 압축 41개도 이미 대부분 기간 변화(r3·r12·oi_c24·dvol_c24·tk4/24·z)다 — 여기서는 그 밖의 관계·가속·모양만.
HYP = ("dy_rel_px_oi_3", "dy_rel_px_oi_12",   # 가격·OI 4분면(+1 = 같은 방향 = 새 포지션 유입, −1 = 청산·되돌림)
       "a_dy_acc_fund_6",                       # 펀딩 가속(돌파 쪽 쏠림이 빨라지는가)
       "a_dy_z_tbr_3",                          # 테이커 매수 비율 3봉 변화의 이례성(돌파 쪽)
       "dy_chg_bbw_6", "dy_rk_bbw_120",         # 변동성 압축 → 확장(볼린저 폭 6봉 변화 · 120봉 안 위치)
       "dy_z_vol_3",                            # 거래량 3봉 변화 이례성
       "a_dy_sh_ret_1", "a_dy_sh_ret_2",        # 돌파 직전 두 봉 모양(돌파 쪽 등락, ATR)
       "dy_z_oi_12", "dy_chg_dvol_6")           # OI 12봉 변화 이례성 · DVOL 6봉 변화


def hyp(feats):
    return compact(feats) + [f for f in feats if f in HYP]


EVENT = ("dow", "hour", "box48", "brk_dist", "brk_prev", "a_br_brk", "br_brk")  # 사건 자체의 모양·시각


def dynamic(feats, with_compact=False):
    """변화 특성만(순간 수준값 제외): 정렬된 방향성 변화(a_dy_*) + 비방향 변화(dy_ 중 원천이 vol·oi·dvol·atrp·bbw) + 사건 모양."""
    nondir = [f for f in feats if f.startswith("dy_") and not any(f"_{s}_" in f + "_" for s in DY_DIR_SRC)
              and not f.startswith(("dy_sh_ret_", "dy_sh_tbr_"))]
    out = [f for f in feats if f.startswith("a_dy_")] + nondir + [f for f in feats if f in EVENT]
    if with_compact:
        out += [f for f in compact(feats) if f not in out]
    return out


def rank_filter(o, top=0.3, win_days=60, min_n=30):
    """각 사건의 p 가 직전 win_days 일 동안의 돌파 사건 p 분포에서 상위 top 안이면 신호(그 시각에 알려진 값만)."""
    o = o.sort("t"); t = o["t"].to_numpy(); p = o["p"].to_numpy(); keep = np.zeros(len(o), bool)
    lo = 0
    for i in range(len(o)):
        while t[lo] < t[i] - win_days * DAY:
            lo += 1
        hist = p[lo:i]; hist = hist[np.isfinite(hist)]
        if len(hist) >= min_n and np.isfinite(p[i]):
            keep[i] = p[i] >= np.quantile(hist, 1 - top)
    return o.filter(pl.Series(keep))


if __name__ == "__main__":
    if sys.argv[1] == "trades":
        conf = float(sys.argv[2]) if len(sys.argv) > 2 else 0.15
        src = sys.argv[3] if len(sys.argv) > 3 else None  # oos 파일 이름(P.OUT 안)
        cfg = json.loads(sys.argv[4]) if len(sys.argv) > 4 else None
        tr, x = run_trades(p_file=os.path.join(P.OUT, src) if src else None, conf=conf, exit_cfg=cfg)
        record_trial("trades", dict(m=M_TAG, conf=conf, exit=x), summarize(tr, f"conf {conf}"))
    else:
        if sys.argv[1] == "final":
            run_final(sys.argv[2] if len(sys.argv) > 2 else "test")
        else:
            {"wf": run_wf, "brk": run_brk}[sys.argv[1]]()
