"""자리 × 국면 × 조건 조합 규칙 채굴 (2026-10-25, 정민님 "큰 TF·하위 TF 고점·저점·그 근처·변곡점에서 방향을 예측하는 모든
신호·지표·국면·거시·미시·심볼 데이터·변화율·다이버전스를 몇 개씩 묶어 테스트 — 어떨 땐 이 조합, 어떨 땐 저 조합 — 신호 강도·확률").
하나의 큰 모델이 아니라 '이 자리 · 이 국면에서 이 두 조건이 같이 켜지면 롱(숏) 목표 먼저 확률 몇 %' 를 전수로 센다.

사전 등록(실행 전 고정, 이 docstring 이 정본):
  봉 = 4H, 40종목에서 채굴, 판정은 메이저. 정답 = 패널 yl_/ys_1p5_3p0(손절 1.5 · 목표 3 ATR · 48봉, 1분 경로).
    R = 목표 먼저 +2 · 손절 먼저 −1 · 만료 0, 비용 R = COST ÷ (1.5·ATR/종가) 를 뺀다. 손익분기 승률 ≈ 33 % + 비용.
  자리(배타, 위 우선) = TF(w1 → d1 → h4 → h1)마다 ① 형성 중 극값: dc20 ≥ +0.45 고점 / ≤ −0.45 저점
    ② 확정 피벗 재시험: |d_swh| ≤ 0.5 ATR 고점 / |d_swl| ≤ 0.5 저점(피벗은 K=3 봉 뒤 확정 → 실제 꼭지가 아니라 옛 고·저 재시험)
    ③ 어디도 아님 = 중간. TF 안에서는 ①→② 우선, TF끼리는 겹침 허용(큰 TF 자리가 작은 TF 자리를 가리지 않게). 총 17자리.
  국면 = 상승 추세(d1_e50 > 0 · d1_adx ≥ 20) · 하락 추세(d1_e50 < 0 · d1_adx ≥ 20) · 비추세(d1_adx < 20). 칸 = 자리 × 국면 51개.
  조건 = 연속 특성은 종목별 직전 60일(360봉) 롤링 분위 하위 20 % / 상위 20 %(그 시각까지 아는 값만), 패턴 3값 특성
    (다이버전스·BOS·CHoCH·쌍봉·깃발·추세선 돌파·구조 등)은 값 = ±1 그대로. 규칙 = 칸 안에서 조건 1개 또는 2개 동시.
  창 = 채굴 2021-08 ~ 2023-12(2021 고점 · 2022 하락 · 2023 회복 포함) · 확인 2024-01 ~ 2025-09-11 · 최근(2026-05~)은 보고만.
  통계 단위 = 8일 달력 블록(종목 합산) 군집 강건 t. 표본 문 = 사건 ≥ 200 · 블록 ≥ 30.
  다중 비교 = 각 종목 R 열을 48봉 이상 무작위 원형 이동한 순열 NPERM 회. 문턱 사다리(t 3 ~ 6)마다 실제 생존 수 대비
    순열 평균 생존 수 = 거짓 발견률 추정. 거짓 발견률 ≤ 20 % 가 되는 가장 낮은 문턱을 채굴 문턱으로 쓴다.
  확인 문 = 메이저 확인 창에서 같은 부호 · 군집 t ≥ 2 · 비용 후 평균 > 0, 그리고 채굴 창 2021·2022·2023 각 연도 평균 ≥ 0
    (사건 20 건 미만 연도는 판정 제외).
  실매매 시험(통과 규칙만) = 봉마다 롱·숏 각각 맞는 규칙 수 = 신호 강도, 큰 쪽으로 진입(동률 제외), 종목당 1포지션,
    손절 1.5 · 목표 3 ATR · 8일, 1분 경로. 합격선 = 메이저 확인 창 비용 후 t > 2(선별에 쓴 창이라 참고) · 최근 창 평균 > 0.
  2차(1차 결과: 모든 문턱에서 거짓 발견률 33~40 % 평평 → 사전 문턱 미달. 순열 간 생존 수 편차가 커 시장 전체 방향(2022 하락 등)이
    규칙처럼 보이는 것으로 판단): TV2_RULES_DEMEAN=1 = R 에서 같은 8일 블록 40종목 평균 R 을 뺀다(그 주 시장 전체 방향 제거 →
    '그 주 다른 종목보다 나았는가' 를 본다). 문턱 사다리 · 거짓 발견률 20 % · 확인 문은 그대로. 별도 시도로 기록.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_rules.py [mine|trade]
"""
import json
import os
import sys
import time

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P

MINE = ("2021-08-01", "2024-01-01"); CONF = ("2024-01-01", "2025-09-12")
PAIR, SLM, RR, Q, WIN = "1p5_3p0", 1.5, 2.0, 0.20, 360
MIN_N, MIN_B, NPERM, FDR = 200, 30, 20, 0.20
LADDER = (4.0, 4.5, 5.0, 5.5, 6.0, 7.0)  # 2차: 3 · 3.5 단은 후보가 220만 개라 뺌(판정은 4 이상)
BLOCK = 8 * V.DAY
OUT = os.path.join(P.OUT, "rules")
DROP_PRE = ("yl_", "ys_", "tl_", "ts_", "f_", "raw_")
DROP = {"t", "sym", "sym_id", "o", "h", "l", "c", "atr", "entry", "mfe", "mae", "close_t", "hour", "dow"}
TFS = ("w1", "d1", "h4", "h1")
LOC = ["중간"] + [f"{tf}_{k}" for tf in TFS for k in ("극값고", "극값저", "재시험고", "재시험저")]
REG = ["상승추세", "하락추세", "비추세"]


def us(s):
    return int(np.datetime64(s).astype("datetime64[us]").astype(np.int64))


def location(d):
    """TF마다 자리 0(없음)·1 극값고·2 극값저·3 재시험고·4 재시험저(TF 안에서는 위 우선). TF끼리는 겹칠 수 있다."""
    out = {}
    for k, tf in enumerate(TFS):
        dc = d[f"{tf}_dc20"].to_numpy(); sh = np.abs(d[f"{tf}_d_swh"].to_numpy()); sl = np.abs(d[f"{tf}_d_swl"].to_numpy())
        loc = np.zeros(d.height, np.int8); done = np.zeros(d.height, bool)
        for v, m in enumerate((dc >= 0.45, dc <= -0.45, sh <= 0.5, sl <= 0.5), 1):
            m = np.nan_to_num(m.astype(float)) > 0
            loc[m & ~done] = v; done |= m
        out[f"loc{k}"] = loc
    return out


def member(b, L):
    """자리 L(LOC 순번)에 속하는 봉. 0 = 어느 TF 자리에도 없음."""
    if L == 0:
        return np.all([b[f"loc{k}"].to_numpy() == 0 for k in range(len(TFS))], axis=0)
    return b[f"loc{(L - 1) // 4}"].to_numpy() == (L - 1) % 4 + 1


def regime(d):
    e = d["d1_e50"].to_numpy(); a = d["d1_adx"].to_numpy()
    return np.where(a < 20, 2, np.where(e > 0, 0, 1)).astype(np.int16)


def conditions(d):
    """조건 행렬(bool, 행 = 봉, 열 = 조건)과 이름. 연속 = 종목별 직전 360봉 롤링 분위(현재 봉 포함 = 그 시각에 아는 값)."""
    cols = [c for c in d.columns if c not in DROP and not c.startswith(DROP_PRE) and d[c].dtype.is_numeric()]
    names, mats = [], []
    samp = d.select(cols).head(20000)
    for c in cols:
        u = samp[c].drop_nulls().drop_nans().unique() if samp[c].dtype.is_float() else samp[c].drop_nulls().unique()
        if len(u) <= 7:  # 패턴 3값·불리언
            x = d[c].to_numpy().astype(np.float32)
            for v in sorted(set(np.round(u.to_numpy(), 3).tolist()) - {0.0}):
                names.append(f"{c}={v:g}"); mats.append(np.abs(x - v) < 1e-6)
            continue
        q = d.select(lo=pl.col(c).rolling_quantile(Q, window_size=WIN, min_samples=WIN // 2).over("sym"),
                     hi=pl.col(c).rolling_quantile(1 - Q, window_size=WIN, min_samples=WIN // 2).over("sym"))
        x = d[c].to_numpy(); lo = q["lo"].to_numpy(); hi = q["hi"].to_numpy()
        with np.errstate(invalid="ignore"):
            names += [f"{c}↓", f"{c}↑"]; mats += [x <= lo, x >= hi]
    return np.column_stack(mats), names


def outcome(d, side):
    y = d[f"{'yl' if side == 'l' else 'ys'}_{PAIR}"].to_numpy()
    cost_r = V.COST / (SLM * d["atr"].to_numpy() / d["c"].to_numpy())
    r = np.where(y > 0, RR, np.where(y < 0, -1.0, 0.0)) - cost_r
    return np.where(np.isfinite(y), r, np.nan)


def build(seg):
    fn = os.path.join(OUT, f"base_{seg}.parquet")
    if os.path.exists(fn):
        b = pl.read_parquet(fn); C = np.load(os.path.join(OUT, f"cond_{seg}.npy")); names = json.load(open(os.path.join(OUT, "names.json"), encoding="utf-8"))
        return b, C, names
    os.makedirs(OUT, exist_ok=True)
    d = V.load(seg, P.CORE + P.ALTS).sort("sym", "t")
    t0 = time.time(); C, names = conditions(d); print(f"[{seg}] 조건 {len(names)}개 · 봉 {d.height:,} · {time.time()-t0:.0f}s", flush=True)
    if seg == "dev":
        json.dump(names, open(os.path.join(OUT, "names.json"), "w", encoding="utf-8"), ensure_ascii=False)
    else:  # 최근 창은 개발 창 조건 이름 순서에 맞춘다
        ref = json.load(open(os.path.join(OUT, "names.json"), encoding="utf-8")); ix = {n: i for i, n in enumerate(names)}
        C = np.column_stack([C[:, ix[n]] if n in ix else np.zeros(d.height, bool) for n in ref]); names = ref
    b = d.select("sym", "t", "c", "atr", "d1_e50").with_columns(**{k: pl.Series(v) for k, v in location(d).items()}, reg=pl.Series(regime(d)),
                                                                rl=pl.Series(outcome(d, "l")), rs=pl.Series(outcome(d, "s")),
                                                                blk=(pl.col("t") // BLOCK).cast(pl.Int32))
    b.write_parquet(fn); np.save(os.path.join(OUT, f"cond_{seg}.npy"), C)
    return b, C, names


def cluster_t(r, blk):
    n = len(r); m = r.mean(); ub, inv = np.unique(blk, return_inverse=True)
    s = np.bincount(inv, weights=r - m); v = (s ** 2).sum() / n ** 2
    return m, (m / np.sqrt(v) if v > 0 else 0.0), len(ub)


def screen(C, b, r, cells, t_min):
    """칸마다 조건 쌍(대각 = 단일) 사건 수·합·제곱합을 행렬곱으로 → 단순 t ≥ t_min 후보 → 군집 t. 반환 (칸, i, j, n, 평균, 군집 t, 블록)."""
    out = []; blk = b["blk"].to_numpy()
    for cell, rows in cells:
        rr = r[rows]; ok = np.isfinite(rr); rows = rows[ok]; rr = rr[ok]
        if len(rows) < MIN_N:
            continue
        X = C[rows].astype(np.float32)
        n = X.T @ X; s = X.T @ (X * rr[:, None]); ss = X.T @ (X * (rr ** 2)[:, None])
        with np.errstate(invalid="ignore", divide="ignore"):
            m = s / n; tt = m / np.sqrt(np.maximum(ss / n - m ** 2, 1e-9) / n)
        ii, jj = np.nonzero(np.triu((n >= MIN_N) & (tt >= t_min)))
        for i, j in zip(ii, jj):
            sel = X[:, i].astype(bool) & X[:, j].astype(bool)
            mm, ct, nb = cluster_t(rr[sel], blk[rows][sel])
            if nb >= MIN_B:
                out.append((cell, int(i), int(j), int(sel.sum()), float(mm), float(ct), nb))
    return out


def in_cell(b, cell):
    return member(b, cell // 10) & (b["reg"].to_numpy() == cell % 10)


def cells_of(b, mask):
    return [(L * 10 + g, np.nonzero(in_cell(b, L * 10 + g) & mask)[0]) for L in range(len(LOC)) for g in range(len(REG))]


def permuted(b, r, mask, rng):
    """종목별로 채굴 창 R 열을 48봉 이상 원형 이동(자기상관 보존, 특성과의 관계만 끊음)."""
    out = r.copy(); sym = b["sym"].to_numpy()
    for s in np.unique(sym):
        ix = np.nonzero((sym == s) & mask)[0]
        if len(ix) > 200:
            out[ix] = np.roll(r[ix], rng.integers(48, len(ix) - 48))
    return out


def rule_mask(C, b, cell, i, j):
    return in_cell(b, cell) & C[:, i] & C[:, j]


DEMEAN = os.environ.get("TV2_RULES_DEMEAN") == "1"


def demean(b):
    return b.with_columns([(pl.col(c) - pl.col(c).fill_nan(None).mean().over("blk")).alias(c) for c in ("rl", "rs")]) if DEMEAN else b


def mine():
    b, C, names = build("dev"); b = demean(b)
    t = b["t"].to_numpy(); mm = (t >= us(MINE[0])) & (t < us(MINE[1])); cm = (t >= us(CONF[0])) & (t < us(CONF[1]))
    maj = b["sym"].is_in(P.MAJOR).to_numpy(); cells = cells_of(b, mm)
    print(f"채굴 봉 {mm.sum():,} · 칸 {len(cells)} · 조건 {len(names)} · 검정 수 ≈ {len(cells) * 2 * len(names) * (len(names) + 1) // 2:,}", flush=True)
    real = {}
    for side, col in (("l", "rl"), ("s", "rs")):
        t0 = time.time(); real[side] = screen(C, b, b[col].to_numpy(), cells, LADDER[0]); print(f"  실제 {side} 후보 {len(real[side]):,} · {time.time()-t0:.0f}s", flush=True)
    rng = np.random.default_rng(20261025); perm = []
    for k in range(NPERM):
        cnt = np.zeros(len(LADDER))
        for side, col in (("l", "rl"), ("s", "rs")):
            res = screen(C, b, permuted(b, b[col].to_numpy(), mm, rng), cells, LADDER[0])
            ct = np.array([x[5] for x in res]) if res else np.zeros(0)
            cnt += [(ct >= L).sum() for L in LADDER]
        perm.append(cnt); print(f"  순열 {k+1}/{NPERM}: {cnt.astype(int).tolist()}", flush=True)
    pl.DataFrame([dict(side=sd, loc=LOC[x[0] // 10], reg=REG[x[0] % 10], a=names[x[1]], b=names[x[2]] if x[2] != x[1] else "", n=x[3], ev=x[4], t=x[5])
                  for sd in real for x in real[sd] if x[5] >= 4.0]).write_parquet(os.path.join(OUT, f"cand{'_dm' if DEMEAN else ''}.parquet"))
    perm = np.array(perm); ct_real = np.array([x[5] for s in real for x in real[s]])
    n_real = np.array([(ct_real >= L).sum() for L in LADDER]); fdr = perm.mean(0) / np.maximum(n_real, 1)
    print("\n문턱 | 실제 생존 | 순열 평균 | 거짓 발견률")
    for L, a, p_, f in zip(LADDER, n_real, perm.mean(0), fdr):
        print(f"  t ≥ {L:.1f} | {a:>7,} | {p_:>8.1f} | {f*100:5.1f}%")
    ok = [L for L, f in zip(LADDER, fdr) if f <= FDR]
    thr = ok[0] if ok else None
    print(f"채굴 문턱 = {thr}")
    rows = []
    for side, col in (("l", "rl"), ("s", "rs")):
        r = b[col].to_numpy()
        for cell, i, j, n, m_, ct, nb in real[side]:
            if thr is None or ct < thr:
                continue
            msk = rule_mask(C, b, cell, i, j) & np.isfinite(r)
            yrs = {}
            for y in (2021, 2022, 2023):
                ym = msk & (t >= us(f"{y}-01-01")) & (t < us(f"{y+1}-01-01")) & mm
                yrs[y] = float(r[ym].mean()) if ym.sum() >= 20 else None
            cf = msk & cm & maj; ca = msk & cm
            m2, t2, b2 = cluster_t(r[cf], b["blk"].to_numpy()[cf]) if cf.sum() >= 30 else (np.nan, np.nan, 0)
            m3, t3, _ = cluster_t(r[ca], b["blk"].to_numpy()[ca]) if ca.sum() >= 30 else (np.nan, np.nan, 0)
            p_tp = float((r[msk & mm] > 1).mean())
            rows.append(dict(side=side, loc=LOC[cell // 10], reg=REG[cell % 10], cell=cell, i=i, j=j, a=names[i], b=names[j] if j != i else "",
                             n=n, blocks=nb, ev=m_, t=ct, p_tp=p_tp, n_cf=int(cf.sum()), ev_cf=m2, t_cf=t2, ev_cf_all=m3, t_cf_all=t3,
                             y21=yrs[2021], y22=yrs[2022], y23=yrs[2023], per_yr=float(msk.sum() / ((t.max() - t.min()) / (365 * V.DAY)))))
    R = pl.DataFrame(rows, infer_schema_length=None) if rows else pl.DataFrame()
    if R.height:
        R = R.with_columns(stable=pl.all_horizontal([pl.col(c).is_null() | (pl.col(c) >= 0) for c in ("y21", "y22", "y23")]),
                           passed=(pl.col("t_cf") >= 2) & (pl.col("ev_cf") > 0))
        R = R.with_columns(gate=pl.col("stable") & pl.col("passed") & (pl.col("blocks") >= MIN_B))
        R.write_parquet(os.path.join(OUT, f"rules{'_dm' if DEMEAN else ''}.parquet"))
        print(f"\n채굴 생존 {R.height} · 연도 안정 {R['stable'].sum()} · 확인 통과 {R['passed'].sum()} · 전부 통과 {R['gate'].sum()}")
    V.record_trial("rules_mine", dict(demean=DEMEAN, cells=len(cells), conds=len(names), ladder=LADDER, nperm=NPERM, thr=thr,
                                      n_real=n_real.tolist(), perm_mean=perm.mean(0).tolist(), pair=PAIR, q=Q, win=WIN),
                   dict(n_rules=int(R.height) if R.height else 0, n_gate=int(R["gate"].sum()) if R.height else 0))


def trade():
    fn = os.path.join(OUT, f"rules{'_dm' if DEMEAN else ''}.parquet")
    if not os.path.exists(fn):
        print("통과 규칙 없음(채굴 문턱 미달) — 실매매 시험 생략"); return
    R = pl.read_parquet(fn).filter(pl.col("gate"))
    print(f"통과 규칙 {R.height}")
    res = {}
    for seg in ("dev", "recent"):
        b, C, names = build(seg)
        sc = {"l": np.zeros(b.height), "s": np.zeros(b.height)}
        for r in R.iter_rows(named=True):
            sc[r["side"]] += rule_mask(C, b, r["cell"], r["i"], r["j"])
        long = sc["l"] > sc["s"]; st = np.maximum(sc["l"], sc["s"])
        x = b.with_columns(strength=pl.Series(st), long=pl.Series(long)).filter((pl.col("strength") > 0) & (sc["l"] != sc["s"]) & pl.col("sym").is_in(P.MAJOR))
        if seg == "dev":
            x = x.filter(pl.col("t") >= us(CONF[0]))
        rows = []
        for sym in x["sym"].unique().to_list():
            s = x.filter(pl.col("sym") == sym).sort("t")
            E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
            mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
            a = s["atr"].to_numpy(); z = np.zeros(len(a))
            tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), a, SLM, SLM * RR, P.HORIZON_BARS * 240,
                                                0, 1.0, 0.0, 0.0, 0, z, z, 0.0)
            dd = np.where(s["long"].to_numpy(), 1.0, -1.0); risk = SLM * a / pin
            rows.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(te),
                                       net=pl.Series(((pout - pin) / pin * dd - V.COST) / risk), stop_pct=pl.Series(risk),
                                       sl=pl.Series(pin - dd * SLM * a), tp=pl.Series(pin + dd * SLM * RR * a)).filter(pl.col("taken")))
        tr = pl.concat(rows).sort("t")
        nm = "확인 창(선별에 씀 — 참고)" if seg == "dev" else "최근 창(표본 밖)"
        res[seg] = V.summarize(tr, f"[{nm}] 규칙 강도 ≥ 1")
        for L in (True, False):
            g = tr.filter(pl.col("long") == L); print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R")
        for k in (1, 2, 3):
            g = tr.filter(pl.col("strength") >= k)
            if g.height:
                print(f"     강도 ≥ {k}: n={g.height} 평균 {g['net'].mean():+.3f}R 승률 {(g['net'] > 0).mean()*100:.0f}%")
        print(f"     연 {tr.height / ((tr['t'].max() - tr['t'].min()) / (365 * V.DAY)):.0f}건")
        tr.with_columns(p=pl.col("strength")).write_parquet(os.path.join(P.OUT, f"trades_rules_{seg}.parquet"))
    V.record_trial("rules_trade", dict(n_rules=R.height), res)


def scores(b, C, R):
    """봉마다 켜진 통과 규칙 수(롱 · 숏). 자리·국면 칸 마스크는 칸마다 한 번만."""
    sc = {"l": np.zeros(b.height, np.float32), "s": np.zeros(b.height, np.float32)}; cache = {}
    for r in R.iter_rows(named=True):
        if r["cell"] not in cache:
            cache[r["cell"]] = in_cell(b, r["cell"])
        sc[r["side"]] += cache[r["cell"]] & C[:, r["i"]] & C[:, r["j"]]
    return sc["l"], sc["s"]


def sim_trades(x, seg):
    rows = []
    for sym in x["sym"].unique().to_list():
        s = x.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]; m = E.load_1m(sym)
        mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        a = s["atr"].to_numpy(); z = np.zeros(len(a))
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), s["long"].to_numpy(), a, SLM, SLM * RR, P.HORIZON_BARS * 240,
                                            0, 1.0, 0.0, 0.0, 0, z, z, 0.0)
        dd = np.where(s["long"].to_numpy(), 1.0, -1.0); risk = SLM * a / pin
        rows.append(s.with_columns(taken=pl.Series(tk), entry=pl.Series(pin), exit_px=pl.Series(pout), why=pl.Series(why), t_exit=pl.Series(te),
                                   net=pl.Series(((pout - pin) / pin * dd - V.COST) / risk), stop_pct=pl.Series(risk),
                                   sl=pl.Series(pin - dd * SLM * a), tp=pl.Series(pin + dd * SLM * RR * a)).filter(pl.col("taken")))
    return pl.concat(rows).sort("t")


TOP2 = 0.10


def trade2():
    """2차 실매매 시험(사전 등록, 1회). 규칙 = 상대 R(시장 방향 제거) 채굴 통과분(NaN 판정 결함 고친 재판정, rules_dm_gated).
    순 점수 = 롱 규칙 수 − 숏 규칙 수. 메이저 봉 중 |순 점수| 가 직전 60일 메이저 분포 상위 TOP2 이고 0 이 아니면 그 부호 방향 진입.
    변형 A = 전부 · B = 추세 일치만(롱은 d1_e50 > 0, 숏은 < 0 — 상대 신호는 종목 고르기, 방향은 추세).
    B 첫 실행: 순 점수 부호가 대부분 역추세라 추세 일치가 64건만 남음(설계 결함) → B' = 방향은 d1_e50 부호로 먼저 정하고
    강도 = 그 방향 규칙 수(롱이면 롱 규칙 수), 상위 TOP2. 별도 시도로 기록. 손절 1.5 · 목표 3 ATR · 8일, 종목당 1포지션.
    합격선 = 최근 창(표본 밖) 비용 후 평균 > 0 · t > 2, 확인 창(상대 R 로 선별에 씀, 원래 R 은 미사용)은 참고."""
    R = pl.read_parquet(os.path.join(OUT, "rules_dm_gated.parquet"))
    print(f"통과 규칙 {R.height:,}")
    res = {}
    for seg in ("dev", "recent"):
        b, C, names = build(seg); t0 = time.time(); l_, s_ = scores(b, C, R); print(f"[{seg}] 점수 {time.time()-t0:.0f}s", flush=True)
        up = b["d1_e50"].to_numpy() > 0
        sets = {"A 전부(순 점수 부호)": (l_ - s_, None), "B' 추세 방향 + 그 방향 규칙 수": (np.where(up, l_, -s_), None)}
        for nm, (sc, _) in sets.items():
            x = b.with_columns(net_sc=pl.Series(sc), n_l=pl.Series(l_), n_s=pl.Series(s_)).filter(pl.col("sym").is_in(P.MAJOR)).sort("t")
            tt = x["t"].to_numpy(); v = np.abs(x["net_sc"].to_numpy()); keep = np.zeros(len(x), bool); lo = 0
            for i in range(len(x)):
                while tt[lo] < tt[i] - 60 * V.DAY:
                    lo += 1
                if i - lo >= 500 and v[i] > 0:
                    keep[i] = v[i] >= np.quantile(v[lo:i], 1 - TOP2)
            x = x.filter(pl.Series(keep)).with_columns(long=pl.col("net_sc") > 0)
            if seg == "dev":
                x = x.filter(pl.col("t") >= us(CONF[0]))
            tr = sim_trades(x, seg)
            lab = "확인 창 2024-01~2025-09(참고)" if seg == "dev" else "최근 창(표본 밖)"
            res[f"{seg}_{nm[0]}"] = V.summarize(tr, f"[{lab}] {nm}")
            for L in (True, False):
                g = tr.filter(pl.col("long") == L)
                if g.height:
                    print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R 승률 {(g['net'] > 0).mean()*100:.0f}%")
            yrs = (tr["t"].max() - tr["t"].min()) / (365 * V.DAY)
            print(f"     연 {tr.height / yrs:.0f}건 · 종목당 연 {tr.height / yrs / tr['sym'].n_unique():.0f}건")
            tr.with_columns(p=pl.col("net_sc").abs()).write_parquet(os.path.join(P.OUT, f"trades_rules{nm[0]}_{seg}.parquet"))
    V.record_trial("rules_trade2", dict(n_rules=R.height, top=TOP2, variants=["A all", "B' trend dir + same-side rule count"], label="demeaned-mined"), res)


if __name__ == "__main__":
    {"mine": mine, "trade": trade, "trade2": trade2, "build": lambda: (build("dev"), build("recent"))}[sys.argv[1] if len(sys.argv) > 1 else "mine"]()
