"""시나리오별 진입·관리·상황 데이터 해석 연구 (2026-10-26, 정민님 "각 상황별 최고의 데이터 조합·데이터 해석·지표 해석 연구해서 넣어놔").
설계 = `pipeline/results/session_20261026_entry_design_reset.md` §1(승인 설계: 구간에서 반등·이탈 두 카드 동시 대기, 하위 TF 즉시 발화,
무효화선 기준 손절, 관리로 이익 키움). 오프라인 연구만.

사전 등록(결과 보기 전 고정, 2026-10-26):
  사건 = zone_v2 구간 터치(메이저 BTC·ETH·SOL·XRP, EDGE_END=2025-09-11 로 다시 만든 것 — 잠금 밖), 사건 특성 = zone_v2 ALL_FEATURES.
  창 = DISC 2022-08-01~2023-12-31 · VAL 2024-01-01~2025-08-30(끝 12일 절단). 2026-05-15 이후는 이 스크립트가 읽지 않는다.
  카드 두 장이 터치 뒤 24시간 대기, 먼저 발화한 하나만 거래:
    거부 카드(지지 터치 → SB 롱 · 저항 터치 → RF 숏): 5분봉 종가가 터치 뒤의 직전 확정 5분 스윙(좌우 3봉, 터치 쪽 반대편 = 지지면 고점)을
      넘으면(성격 전환) 다음 1분 시가. 기준 스윙은 레벨 너머에 있어야 함. 손절 = 터치 뒤 극값 ∓ 0.1·ATR1H(D-44).
    수용 카드(지지 터치 → SX 숏 · 저항 터치 → RB 롱): 15분봉 종가가 레벨을 0.25·ATR1H 넘게 지나면 다음 1분 시가.
      손절 = 레벨 반대편 0.25·ATR1H(레벨을 되찾으면 논지 무효).
    손절폭 0.2~3·ATR1H 밖이면 그 카드는 거래 없음. 비용 = 왕복 0.2 %(taker 0.05 % + 슬리피지 0.05 % 양쪽), 펀딩 제외.
  관리 3종(같은 거래에 각각 적용):
    M1 고정 = 목표 2R · 최대 5일.
    M2 추적 = +1R 닿으면 손절을 진입가로, 그 뒤 손절 = 최고 유리가 − 1.5R · 최대 10일.
    M3 반 익절 + 추적 = 절반 2R 익절, 나머지 M2 · 최대 10일.
  판정(칸 = SB롱 · SX숏 · RB롱 · RF숏 × 관리):
    칸 합격 = DISC 평균 R > 0 이고 VAL 평균 R > 0 · 10일 블록 t ≥ 2 · n ≥ 100(항상 진입 기준).
    지표 해석 = 칸마다 특성 하나씩, 상위 5분위 − 하위 5분위 평균 R 차이가 DISC·VAL 부호 같고 합친 t ≥ 3(Harvey·Liu·Zhu 2016) 이면 '유효 해석'.
    데이터 조합 = 칸마다 DISC 로 학습한 HGB(고정 하이퍼파라미터, 관리 = 그 칸 DISC 최고) → VAL 에서 예측 > 0 만 진입, 항상 진입 대비.
  시행 수 N = 4 칸 × 3 관리 + 조합 모델 4 + 특성 검정(칸 × 특성 수) — 보고에 적는다.
사용: py -3.12 scripts/research/scenario_lab.py [sim|report]
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np
import polars as pl
from numba import njit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["EDGE_END"] = "2025-09-11"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ops"))
import edge_scan as E  # noqa: E402
import zone_v2 as ZV  # noqa: E402

OUT = os.path.join(ROOT, "data", "research_v3", "scenario_lab")
CORE = ("BTC", "ETH", "SOL", "XRP")
US = lambda s: int(np.datetime64(s, "us").astype(np.int64))  # noqa: E731
MIN, DAY = 60 * 10**6, 86400 * 10**6
WIN = {"DISC": (US("2022-08-01"), US("2024-01-01")), "VAL": (US("2024-01-01"), US("2025-09-11") - 12 * DAY)}
TTL = DAY
COST = 0.002
SW_K = 3
CELLS = {("REJ", 1): "SB롱", ("ACC", 1): "SX숏", ("ACC", -1): "RB롱", ("REJ", -1): "RF숏"}  # (카드, 터치 쪽) → 칸


def bars(m1: pl.DataFrame, minutes: int) -> dict:
    step = minutes * MIN
    b = (m1.with_columns((pl.col("t") // step * step).alias("bt")).group_by("bt", maintain_order=True)
         .agg(pl.col("h").max(), pl.col("l").min(), pl.col("c").last()).sort("bt"))
    return {"ct": (b["bt"].to_numpy() + step), "h": b["h"].to_numpy(), "l": b["l"].to_numpy(), "c": b["c"].to_numpy()}


def atr_of(b: dict, n: int = 14) -> np.ndarray:
    h, l, c = b["h"], b["l"], b["c"]
    pc = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    a = np.empty_like(tr); a[0] = tr[0]
    for i in range(1, len(tr)):
        a[i] = a[i - 1] + (tr[i] - a[i - 1]) / n
    return a


def swings(b: dict, k: int = SW_K):
    """확정 스윙: (사용 가능 마감 시각, 가격) — 고점·저점 각각, 시각 오름차순."""
    h, l, ct = b["h"], b["l"], b["ct"]
    hi, lo = [], []
    for i in range(k, len(h) - k):
        if h[i] == h[i - k:i + k + 1].max() and h[i] > h[i - k:i].max():
            hi.append((ct[i + k], h[i]))
        if l[i] == l[i - k:i + k + 1].min() and l[i] < l[i - k:i].min():
            lo.append((ct[i + k], l[i]))
    f = lambda x: (np.array([a for a, _ in x], np.int64), np.array([p for _, p in x]))  # noqa: E731
    return f(hi), f(lo)


@njit(cache=True)
def manage(mh, ml, mc, j, e, d, risk, mode, end):
    """mode 1 고정 2R · 2 본전 후 최고가 − 1.5R 추적 · 3 절반 2R + 나머지 2. 반환 = 가격 수익(진입가 비율, 방향 반영, 비용 전)."""
    sl = e - d * risk; best = e; half_done = False; got = 0.0; w = 1.0
    k = j
    while k < end:
        if (ml[k] <= sl) if d > 0 else (mh[k] >= sl):
            return got + w * (sl - e) * d / e
        if mode == 1 or mode == 3:
            tp = e + d * 2.0 * risk
            if (mh[k] >= tp) if d > 0 else (ml[k] <= tp):
                if mode == 1:
                    return (tp - e) * d / e
                if not half_done:
                    got += 0.5 * (tp - e) * d / e; w = 0.5; half_done = True
        if mode >= 2:
            fav = mh[k] if d > 0 else ml[k]
            if (fav - best) * d > 0:
                best = fav
            if (best - e) * d >= risk:
                ns = best - d * 1.5 * risk
                if (ns - e) * d < 0:
                    ns = e
                if (ns - sl) * d > 0:
                    sl = ns
        k += 1
    return got + w * (mc[end - 1] - e) * d / e


def first_trigger(ts, p, s, b5, sw5, b15, a1):
    """두 카드 중 먼저 발화한 것: (카드, 발화 마감 시각, 손절가) 또는 None."""
    (hi_t, hi_p), (lo_t, lo_p) = sw5
    # 거부 카드 기준 스윙: 지지(s=+1)면 터치 시점까지 확정된 마지막 5분 고점(레벨 위여야 함)
    if s == 1:
        q = np.searchsorted(hi_t, ts, side="right") - 1
        ref = hi_p[q] if q >= 0 and hi_p[q] > p else None
    else:
        q = np.searchsorted(lo_t, ts, side="right") - 1
        ref = lo_p[q] if q >= 0 and lo_p[q] < p else None
    k5 = int(np.searchsorted(b5["ct"], ts, side="right")); k15 = int(np.searchsorted(b15["ct"], ts, side="right"))
    ext = p; acc_lvl = p - s * 0.25 * a1
    while True:
        t5 = b5["ct"][k5] if k5 < len(b5["ct"]) else None
        t15 = b15["ct"][k15] if k15 < len(b15["ct"]) else None
        if t5 is None and t15 is None:
            return None
        if t15 is not None and (t5 is None or t15 <= t5):  # 같은 시각이면 15분(수용) 먼저 검사 — 같은 마감에서 둘 다면 수용 우선(보수)
            if t15 > ts + TTL:
                return None
            if (b15["c"][k15] < acc_lvl) if s == 1 else (b15["c"][k15] > acc_lvl):
                return ("ACC", t15, p + s * 0.25 * a1)
            k15 += 1
            continue
        if t5 > ts + TTL:
            return None
        ext = min(ext, b5["l"][k5]) if s == 1 else max(ext, b5["h"][k5])
        if ref is not None and ((b5["c"][k5] > ref) if s == 1 else (b5["c"][k5] < ref)):
            return ("REJ", t5, ext - s * 0.1 * a1)
        k5 += 1


def sim_symbol(sym: str, ev: pl.DataFrame) -> list[dict]:
    E.START, E.END = "2022-06-01", "2025-09-11"
    E.WARMUP_DAYS = 30
    m1 = E.load_1m(sym)
    mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
    b5, b15, b1h = bars(m1, 5), bars(m1, 15), bars(m1, 60)
    a1h = atr_of(b1h); sw5 = swings(b5)
    rows = []
    for r in ev.iter_rows(named=True):
        ts, p, s = int(r["t"]), float(r["level"]), int(r["side"])
        q = np.searchsorted(b1h["ct"], ts, side="right") - 1
        if q < 20:
            continue
        a1 = float(a1h[q])
        tr = first_trigger(ts, p, s, b5, sw5, b15, a1)
        if tr is None:
            continue
        card, t_fire, stop = tr
        d = s if card == "REJ" else -s
        j = int(np.searchsorted(mt, t_fire, side="left"))
        if j >= len(mt) - 2:
            continue
        e = float(mo[j]); risk = (e - stop) * d
        if not (0.2 * a1 <= risk <= 3.0 * a1):
            continue
        out = dict(sym=sym, t=ts, t_fire=int(t_fire), cell=CELLS[(card, s)], long=d > 0, risk_atr=risk / a1, risk_pct=risk / e)
        for mode, days in ((1, 5), (2, 10), (3, 10)):
            end = min(j + days * 1440, len(mt))
            g = manage(mh, ml, mc, j, e, float(d), risk, mode, end)
            out[f"M{mode}"] = (g - COST) / (risk / e)
        out.update({f: r.get(f) for f in ZV.ALL_FEATURES if f in r})
        rows.append(out)
    return rows


def load_events() -> pl.DataFrame:
    df = ZV.load(CORE)
    return df.filter((pl.col("t") >= WIN["DISC"][0]) & (pl.col("t") < WIN["VAL"][1]))


def sim():
    os.makedirs(OUT, exist_ok=True)
    ev = load_events()
    rows = []
    for s in CORE:
        rows += sim_symbol(s, ev.filter(pl.col("sym") == s) if "sym" in ev.columns else ev)
        print(s, len(rows), flush=True)
    pl.DataFrame(rows, infer_schema_length=None).write_parquet(os.path.join(OUT, "trades.parquet"))


def bt(x: np.ndarray, t: np.ndarray):
    ok = np.isfinite(x); x, t = x[ok], t[ok]
    n = len(x)
    if n < 2:
        return n, math.nan, math.nan
    blk = pl.DataFrame({"b": t // (10 * DAY), "r": x}).group_by("b").agg(pl.col("r").mean())["r"].to_numpy()
    tb = blk.mean() / (blk.std(ddof=1) / math.sqrt(len(blk))) if len(blk) > 1 and blk.std(ddof=1) > 0 else math.nan
    return n, float(x.mean()), float(tb)


def report():
    df = pl.read_parquet(os.path.join(OUT, "trades.parquet"))
    df = df.with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    feats = [f for f in ZV.ALL_FEATURES if f in df.columns]
    print(f"거래 {df.height} · 특성 {len(feats)}")
    print("\n== 1. 칸 × 관리 (항상 진입) — n / 평균 R / 10일 블록 t ==")
    best_mode = {}
    for cell in CELLS.values():
        x = df.filter(pl.col("cell") == cell)
        line = []
        for m in ("M1", "M2", "M3"):
            dd = bt(x.filter(pl.col("win") == "DISC")[m].to_numpy(), x.filter(pl.col("win") == "DISC")["t"].to_numpy())
            vv = bt(x.filter(pl.col("win") == "VAL")[m].to_numpy(), x.filter(pl.col("win") == "VAL")["t"].to_numpy())
            ok = dd[1] > 0 and vv[1] > 0 and (vv[2] or 0) >= 2 and vv[0] >= 100
            line.append(f"{m} DISC {dd[0]:>5} {dd[1]:+.3f} t{dd[2]:+.2f} | VAL {vv[0]:>5} {vv[1]:+.3f} t{vv[2]:+.2f}{' ✔' if ok else ''}")
        best_mode[cell] = max(("M1", "M2", "M3"), key=lambda m: x.filter(pl.col("win") == "DISC")[m].mean() or -9)
        print(f"{cell}\n  " + "\n  ".join(line) + f"\n  DISC 최고 관리 = {best_mode[cell]}")
    print("\n== 2. 지표 해석 — 칸별, 상위 5분위 − 하위 5분위 평균 R(그 칸 DISC 최고 관리), DISC·VAL 같은 부호 & 합친 t ≥ 3 ==")
    tests = 0; found = []
    for cell in CELLS.values():
        x = df.filter(pl.col("cell") == cell); m = best_mode[cell]
        for f in feats:
            v = x[f].cast(pl.Float64).to_numpy(); r = x[m].to_numpy(); w = x["win"].to_numpy()
            ok = np.isfinite(v) & np.isfinite(r)
            if ok.sum() < 200 or np.unique(v[ok]).size < 5:
                continue
            tests += 1
            res = {}
            for win in ("DISC", "VAL", "ALL"):
                sel = ok & ((w == win) if win != "ALL" else True)
                if sel.sum() < 100:
                    break
                q20, q80 = np.quantile(v[sel], [0.2, 0.8])
                top, bot = r[sel & (v >= q80)], r[sel & (v <= q20)]
                if len(top) < 20 or len(bot) < 20:
                    break
                diff = top.mean() - bot.mean(); se = math.sqrt(top.var(ddof=1) / len(top) + bot.var(ddof=1) / len(bot))
                res[win] = (diff, diff / se if se > 0 else 0.0, top.mean(), bot.mean())
            if len(res) == 3 and np.sign(res["DISC"][0]) == np.sign(res["VAL"][0]) and abs(res["ALL"][1]) >= 3:
                found.append((cell, f, res))
    for cell, f, res in sorted(found, key=lambda z: (z[0], -abs(z[2]["ALL"][1]))):
        a = res["ALL"]
        print(f"{cell:<5} {f:<24} 높을수록 {'좋음' if a[0] > 0 else '나쁨'} · 상위 {a[2]:+.3f}R 하위 {a[3]:+.3f}R · t {a[1]:+.2f} "
              f"(DISC {res['DISC'][0]:+.3f} · VAL {res['VAL'][0]:+.3f})")
    print(f"특성 검정 수 = {tests}")
    print("\n== 3. 데이터 조합 — 칸별 HGB(DISC 학습 → VAL), 예측 > 0 만 진입 ==")
    from sklearn.ensemble import HistGradientBoostingRegressor
    for cell in CELLS.values():
        x = df.filter(pl.col("cell") == cell); m = best_mode[cell]
        tr, te = x.filter(pl.col("win") == "DISC"), x.filter(pl.col("win") == "VAL")
        tr = tr.filter(pl.col("t") < WIN["DISC"][1] - 12 * DAY)  # 학습 끝 엠바고
        Xtr = tr.select(feats).cast(pl.Float64).to_numpy(); ytr = tr[m].to_numpy()
        mdl = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=100, random_state=0)
        mdl.fit(Xtr[np.isfinite(ytr)], ytr[np.isfinite(ytr)])
        pr = mdl.predict(te.select(feats).cast(pl.Float64).to_numpy())
        allv = bt(te[m].to_numpy(), te["t"].to_numpy()); sel = bt(te[m].to_numpy()[pr > 0], te["t"].to_numpy()[pr > 0])
        print(f"{cell:<5} {m} 항상 {allv[0]:>5} {allv[1]:+.3f} t{allv[2]:+.2f} | 선별 {sel[0]:>5} {sel[1]:+.3f} t{sel[2]:+.2f}")




# ---------------------------------------------------------------- 2차 사전 등록(2026-10-26, 1차 결과 뒤 — 시행 N 에 포함)
# 1차: 모든 칸 비용 후 음수, 비용 전 ≈ 0(최고 +0.05R), 좁은 하위 TF 손절이라 비용이 0.1~0.3R.
# 2차 가설(문헌: 크립토 추세 지속 — Corbet 2019 · Detzel 2021, 이 저장소 돌파 연구의 이익 원천 = 큰 추세 × 추적):
#   추세 방향 되돌림만 받는다 = 거부 카드(SB롱·RF숏) 중 4H 추세가 반등 쪽(trend_side = +1)이고 일봉도 같은 쪽(d1_aligned).
#   발화 = 1차와 같은 5분 성격 전환(일찍), 수용 카드가 먼저 발화하면 거래 없음(시장이 이탈을 고름).
#   손절 = 터치~발화 극값 ∓ 0.5·ATR4H(4H 구조 — 비용 비중 축소), 관리 = 엔진 BASE 추적(+1R 뒤 4·ATR4H 추적, 상한 20·ATR4H, 16일).
#   합격 = DISC·VAL 둘 다 평균 R > 0, VAL 블록 t ≥ 2, n ≥ 100. 비교 기준 = 48봉 돌파 개발 +0.094R(terdien_v2_early).
def sim2():
    from crypto_terdien_v2 import walk
    ev = load_events().filter(pl.col("trend_side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym)
        mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
        b5, b15, b1h = bars(m1, 5), bars(m1, 15), bars(m1, 60)
        a1h = atr_of(b1h); sw5 = swings(b5)
        for r in ev.filter(pl.col("sym") == sym).iter_rows(named=True):
            ts, p, s, a4 = int(r["t"]), float(r["level"]), int(r["side"]), float(r["atr"])
            q = np.searchsorted(b1h["ct"], ts, side="right") - 1
            if q < 20 or not a4 > 0:
                continue
            tr = first_trigger(ts, p, s, b5, sw5, b15, float(a1h[q]))
            if tr is None or tr[0] != "REJ":
                continue
            ext = tr[2] + s * 0.1 * float(a1h[q])          # 1차 손절에서 패드를 빼면 터치~발화 극값
            stop = ext - s * 0.5 * a4
            j = int(np.searchsorted(mt, tr[1], side="left"))
            if j >= len(mt) - 2:
                continue
            e = float(mo[j]); d = float(s); risk = (e - stop) * d
            if not risk > 0:
                continue
            end = min(j + 16 * 1440, len(mt))
            w, x_, xi, best = walk(mh, ml, mc, j, e, d, risk, 20 * a4, a4, 4.0, 1.0, end)
            rows.append(dict(sym=sym, t=ts, cell=CELLS[("REJ", s)], d1=bool(r["d1_aligned"]), risk_pct=risk / e,
                             r=((x_ - e) / e * d - COST) / (risk / e), best_r=(best - e) * d / risk))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_pullback.parquet"))
    for cell in ("SB롱", "RF숏"):
        for d1 in (True, False):
            x = df.filter((pl.col("cell") == cell) & (pl.col("d1") == d1))
            res = [bt(x.filter(pl.col("win") == w_)["r"].to_numpy(), x.filter(pl.col("win") == w_)["t"].to_numpy()) for w_ in ("DISC", "VAL")]
            ok = res[0][1] > 0 and res[1][1] > 0 and (res[1][2] or 0) >= 2 and res[1][0] >= 100
            print(f"{cell} 일봉{'같음' if d1 else '다름'}: DISC {res[0][0]:>4} {res[0][1]:+.3f} t{res[0][2]:+.2f} | VAL {res[1][0]:>4} {res[1][1]:+.3f} t{res[1][2]:+.2f}"
                  f" · 손절 중앙 {x['risk_pct'].median() * 100:.2f}%{' ✔ 합격' if ok and d1 else ''}")


# ---------------------------------------------------------------- 3차 사전 등록(2026-10-26, 정민님 "알트는 의미 없어, 어차피 비트 무빙 따라간다")
# 비트가 시장을 끈다 → 국면 = BTC 상태. 메이저 4종 지지 반등 롱만, BTC 4H 상승(EMA20 > EMA50 ∧ EMA20 5봉 기울기 > 0) ∧ BTC 일봉 종가 > EMA50 일 때.
# 진입 2종: E1 = 구간 지정가(터치 = 체결, 메이커 0.02 % + 청산 0.1 % = 왕복 0.12 %), 손절 = 레벨 − 0.5·ATR4H
#          E2 = 5분 성격 전환(2차와 같음, 왕복 0.2 %), 손절 = 극값 − 0.5·ATR4H — 이탈 카드가 먼저 발화하면 거래 없음.
# 관리 = 엔진 BASE 추적. 합격 = DISC·VAL 평균 R > 0, VAL 블록 t ≥ 2, n ≥ 100.
def btc_regime(start="2022-01-01", end="2025-09-11"):
    E.START, E.END = start, end; E.WARMUP_DAYS = 120
    m1 = E.load_1m("BTC")
    out = {}
    for mins, key in ((240, "h4"), (1440, "d1")):
        step = mins * MIN
        b = (m1.with_columns((pl.col("t") // step * step).alias("bt")).group_by("bt", maintain_order=True)
             .agg(pl.col("c").last()).sort("bt"))
        c = b["c"].to_numpy(); ct = b["bt"].to_numpy() + step
        e20, e50 = E.ema(c, 20), E.ema(c, 50)
        if key == "h4":
            up = (e20 > e50) & (e20 > np.concatenate([np.full(5, np.nan), e20[:-5]]))
        else:
            up = c > e50
        out[key] = (ct, up)
    return out


def btc_up(reg, ts):
    ok = True
    for key in ("h4", "d1"):
        ct, up = reg[key]; q = np.searchsorted(ct, ts, side="right") - 1
        ok = ok and q >= 0 and bool(up[q])
    return ok


def sim3():
    from crypto_terdien_v2 import walk
    reg = btc_regime()
    ev = load_events().filter(pl.col("side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym)
        mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
        b5, b15, b1h = bars(m1, 5), bars(m1, 15), bars(m1, 60)
        a1h = atr_of(b1h); sw5 = swings(b5)
        for r in ev.filter(pl.col("sym") == sym).iter_rows(named=True):
            ts, p, a4 = int(r["t"]), float(r["level"]), float(r["atr"])
            q = np.searchsorted(b1h["ct"], ts, side="right") - 1
            if q < 20 or not a4 > 0 or not btc_up(reg, ts):
                continue
            # E1 구간 지정가: 터치 분에 레벨 체결, 그 분부터 관리
            j = int(np.searchsorted(mt, ts, side="left"))
            if j < len(mt) - 2:
                stop = p - 0.5 * a4; risk = p - stop
                w, x_, xi, best = walk(mh, ml, mc, j, p, 1.0, risk, 20 * a4, a4, 4.0, 1.0, min(j + 16 * 1440, len(mt)))
                rows.append(dict(sym=sym, t=ts, entry="E1 지정가", risk_pct=risk / p, r=((x_ - p) / p - 0.0012) / (risk / p)))
            tr = first_trigger(ts, p, 1, b5, sw5, b15, float(a1h[q]))
            if tr is None or tr[0] != "REJ":
                continue
            ext = tr[2] + 0.1 * float(a1h[q]); stop = ext - 0.5 * a4
            j = int(np.searchsorted(mt, tr[1], side="left"))
            if j >= len(mt) - 2:
                continue
            e = float(mo[j]); risk = e - stop
            if not risk > 0:
                continue
            w, x_, xi, best = walk(mh, ml, mc, j, e, 1.0, risk, 20 * a4, a4, 4.0, 1.0, min(j + 16 * 1440, len(mt)))
            rows.append(dict(sym=sym, t=ts, entry="E2 5분 발화", risk_pct=risk / e, r=((x_ - e) / e - COST) / (risk / e)))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_btc_regime.parquet"))
    for ent in ("E1 지정가", "E2 5분 발화"):
        x = df.filter(pl.col("entry") == ent)
        res = [bt(x.filter(pl.col("win") == w_)["r"].to_numpy(), x.filter(pl.col("win") == w_)["t"].to_numpy()) for w_ in ("DISC", "VAL")]
        ok = res[0][1] > 0 and res[1][1] > 0 and (res[1][2] or 0) >= 2 and res[1][0] >= 100
        med = [float(np.median(x.filter(pl.col("win") == w_)["r"].to_numpy())) for w_ in ("DISC", "VAL")]
        print(f"{ent}: DISC {res[0][0]:>4} {res[0][1]:+.3f} t{res[0][2]:+.2f} 중앙 {med[0]:+.2f} | VAL {res[1][0]:>4} {res[1][1]:+.3f} t{res[1][2]:+.2f} 중앙 {med[1]:+.2f}"
              f" · 손절 중앙 {x['risk_pct'].median() * 100:.2f}%{' ✔ 합격' if ok else ''}")
        for sym in CORE:
            y = x.filter(pl.col("sym") == sym)
            print(f"   {sym} DISC {y.filter(pl.col('win') == 'DISC')['r'].mean() or 0:+.3f} ({y.filter(pl.col('win') == 'DISC').height}) · VAL {y.filter(pl.col('win') == 'VAL')['r'].mean() or 0:+.3f} ({y.filter(pl.col('win') == 'VAL').height})")


def sim3_serial():
    """3차 E1 사후 확인: 종목당 한 포지션(앞 거래가 끝나기 전 터치는 건너뜀) — 실제 운용과 같은 겹침 없는 표본."""
    from crypto_terdien_v2 import walk
    reg = btc_regime(); ev = load_events().filter(pl.col("side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
        busy = 0
        for r in ev.filter(pl.col("sym") == sym).sort("t").iter_rows(named=True):
            ts, p, a4 = int(r["t"]), float(r["level"]), float(r["atr"])
            if ts < busy or not a4 > 0 or not btc_up(reg, ts):
                continue
            j = int(np.searchsorted(mt, ts))
            if j >= len(mt) - 2:
                continue
            risk = 0.5 * a4
            w, x_, xi, best = walk(mh, ml, mc, j, p, 1.0, risk, 20 * a4, a4, 4.0, 1.0, min(j + 16 * 1440, len(mt)))
            busy = int(mt[xi]) + MIN
            rows.append(dict(sym=sym, t=ts, t_exit=busy, r=((x_ - p) / p - 0.0012) / (risk / p), best=(best - p) / risk, why=w))
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_e1_serial.parquet"))
    for w_ in ("DISC", "VAL"):
        r = np.sort(df.filter(pl.col("win") == w_)["r"].to_numpy()); k = max(1, len(r) // 100)
        print(f"{w_}: n {len(r)} 평균 {r.mean():+.3f}R t {r.mean() / (r.std(ddof=1) / np.sqrt(len(r))):+.2f} 승률 {(r > 0).mean():.0%} "
              f"중앙 {np.median(r):+.2f} 최대 {r.max():+.1f}R · 상위 1 % 빼면 {r[:-k].mean():+.3f}R")


# ---------------------------------------------------------------- 4차 사전 등록(2026-10-26, 정민님 "고정 익절 없애고, 본절 끌어올리기·TP 닿으면 손절을 TP 자리로·트레일,
# 트레이더 사고방식으로 다양하게"). 진입 = 3차 E1(BTC 상승 국면 · 지지 지정가 롱 · 손절 레벨 − 0.5·ATR4H), 종목당 한 포지션, 최대 30일.
# 고정 익절 없음(모든 방식). 방식(실행 전 고정):
#   G0 현행  : +1R 뒤 최고가 − 4·ATR4H 추적(본절 없음)                       — 비교 기준
#   G1 본절+넓은 추적 : +1R 에 손절 = 진입가, 그 뒤 최고가 − 4·ATR4H
#   G2 계단  : +1R 에 본절, 이후 +nR 닿을 때마다 손절 = +(n−1)R               — "TP 닿으면 손절을 그 아래 TP 자리로"
#   G3 1H 스윙: +1R 에 본절, 이후 손절 = 직전 확정 1H 스윙 저점 − 0.1·ATR1H(올리기만)
#   G4 4H 스윙: +1R 에 본절, 이후 손절 = 직전 확정 4H 스윙 저점 − 0.1·ATR4H
#   G5 샹들리에: +1R 에 본절, 이후 최고가 − 3·ATR1H
#   G6 분할  : +1R 본절 · +2R 1/3 익절 · +4R 1/3 익절하고 손절 +2R · 나머지 G4
#   G7 이평 이탈: +1R 에 본절, 이후 4H 종가가 EMA20(4H) 아래면 청산
#   G8 시간 손절: 24시간 안에 +0.5R 못 가면 그 시각 종가 청산, 갔으면 G2
#   G9 빠른 본절: +0.5R 에 손절 = +0.1R(비용 보전), 이후 G2 계단
# 합격 = DISC·VAL 평균 R > 0 · VAL t ≥ 2 · n ≥ 100(종목당 한 포지션 표본). 시행 N 누계에 10 추가.
GN = ("G0 현행(본절 없음)", "G1 본절+4ATR 추적", "G2 계단 손절", "G3 1H 스윙 추적", "G4 4H 스윙 추적", "G5 샹들리에 3ATR1H",
      "G6 분할 1/3·1/3 + 4H 스윙", "G7 4H EMA20 이탈", "G8 24h 시간손절 + 계단", "G9 +0.5R 빠른 본절 + 계단")


@njit(cache=True)
def manage_long(mt, mh, ml, mc, j, e, risk, a4, end, mode, sw1, sw4, at1, at4, ema4c):
    """롱 한 거래. 반환 (수익률 합(진입가 비율, 비용 전), 마지막 인덱스)."""
    sl = e - risk; best = e; w = 1.0; got = 0.0; be = False; p2 = False; p4 = False; step = 1
    k = j
    while k < end:
        if ml[k] <= sl:
            return got + w * (sl - e) / e, k
        if mh[k] > best:
            best = mh[k]
        up = (best - e) / risk
        if mode == 8 and not be and mt[k] - mt[j] >= 86_400_000_000:
            return got + w * (mc[k] - e) / e, k
        if mode == 9:
            if up >= 0.5 and sl < e + 0.1 * risk:
                sl = e + 0.1 * risk; be = True
        elif mode == 8:
            if up >= 0.5:
                be = True
            if up >= 1.0 and sl < e:
                sl = e
        elif mode != 0 and up >= 1.0 and not be:
            be = True
            if sl < e:
                sl = e
        if mode == 0 and up >= 1.0:
            ns = best - 4.0 * a4
            if ns > sl:
                sl = ns
        elif mode == 1 and be:
            ns = best - 4.0 * a4
            if ns > sl:
                sl = ns
        elif mode == 2 or mode == 8 or mode == 9:
            while up >= step + 1:
                step += 1
            if step >= 2 and e + (step - 1) * risk > sl:
                sl = e + (step - 1) * risk
        elif mode == 3 and be:
            ns = sw1[k] - 0.1 * at1[k]
            if ns > sl and ns < mc[k]:
                sl = ns
        elif (mode == 4 or mode == 6) and be:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
        elif mode == 5 and be:
            ns = best - 3.0 * at1[k]
            if ns > sl:
                sl = ns
        elif mode == 7 and be:
            if ema4c[k] == ema4c[k] and mc[k] < ema4c[k]:
                return got + w * (mc[k] - e) / e, k
        if mode == 6:
            if not p2 and mh[k] >= e + 2 * risk:
                got += (1.0 / 3.0) * 2 * risk / e; w -= 1.0 / 3.0; p2 = True
            if not p4 and mh[k] >= e + 4 * risk:
                got += (1.0 / 3.0) * 4 * risk / e; w -= 1.0 / 3.0; p4 = True
                if sl < e + 2 * risk:
                    sl = e + 2 * risk
        k += 1
    return got + w * (mc[end - 1] - e) / e, end - 1


def minute_context(m1):
    """분 단위로 펼친 관리 입력: 직전 확정 1H·4H 스윙 저점, 직전 마감 1H·4H ATR, 4H 마감 분의 EMA20."""
    t = m1["t"].to_numpy()
    out = {}
    for mins, k_sw, key in ((60, 4, "1"), (240, 4, "4")):
        b = bars(m1, mins); a = atr_of(b)
        l, ct = b["l"], b["ct"]
        av, val = [], []
        for i in range(k_sw, len(l) - k_sw):
            if l[i] == l[i - k_sw:i + k_sw + 1].min() and l[i] < l[i - k_sw:i].min():
                av.append(ct[i + k_sw]); val.append(l[i])
        av, val = np.array(av, np.int64), np.array(val)
        q = np.searchsorted(av, t, side="right") - 1
        out["sw" + key] = np.where(q >= 0, val[np.clip(q, 0, None)], -np.inf)
        q2 = np.searchsorted(ct, t, side="right") - 1
        out["at" + key] = np.where(q2 >= 0, a[np.clip(q2, 0, None)], np.nan)
        if key == "4":
            em = E.ema(b["c"], 20)
            ec = np.full(len(t), np.nan)
            idx = np.searchsorted(t, ct - MIN)             # 4H 봉의 마지막 1분
            ok = (idx < len(t)) & (t[np.clip(idx, 0, len(t) - 1)] == ct - MIN)
            ec[idx[ok]] = em[ok]
            out["ema4c"] = ec
    return out


def sim4():
    reg = btc_regime(); ev = load_events().filter(pl.col("side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
        cx = minute_context(m1)
        evs = [(int(r["t"]), float(r["level"]), float(r["atr"])) for r in ev.filter(pl.col("sym") == sym).sort("t").iter_rows(named=True)]
        evs = [x for x in evs if x[2] > 0 and btc_up(reg, x[0])]
        for mode in range(10):
            busy = 0
            for ts, p, a4 in evs:
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                risk = 0.5 * a4
                g, xi = manage_long(mt, mh, ml, mc, j, p, risk, a4, min(j + 30 * 1440, len(mt)), mode,
                                    cx["sw1"], cx["sw4"], cx["at1"], cx["at4"], cx["ema4c"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, mode=mode, t=ts, hold_h=(mt[xi] - mt[j]) / 3.6e9, r=(g - 0.0012) / (risk / p)))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_mgmt.parquet"))
    print("\n방식 | 창 | n · 평균 R · t · 승률 · 중앙 · 평균 이익 · 평균 손실 · 상위 1% 뺀 평균 · 보유 중앙(h) · 합계 R")
    for mode in range(10):
        res = []
        for w_ in ("DISC", "VAL"):
            x = df.filter((pl.col("mode") == mode) & (pl.col("win") == w_)); r = np.sort(x["r"].to_numpy()); kk = max(1, len(r) // 100)
            t_ = r.mean() / (r.std(ddof=1) / np.sqrt(len(r)))
            res.append((len(r), r.mean(), t_))
            print(f"{GN[mode]:<24} {w_:<4} {len(r):>4} · {r.mean():+.3f} · t {t_:+.2f} · {(r > 0).mean():.0%} · {np.median(r):+.2f} · "
                  f"{r[r > 0].mean() if (r > 0).any() else 0:+.2f} · {r[r <= 0].mean():+.2f} · {r[:-kk].mean():+.3f} · {x['hold_h'].median():.0f} · {r.sum():+.0f}")
        ok = res[0][1] > 0 and res[1][1] > 0 and res[1][2] >= 2 and res[1][0] >= 100
        if ok:
            print(f"   ✔ 합격 {GN[mode]}")


# ---------------------------------------------------------------- 5차 사전 등록(2026-10-26, 4차 뒤: 빠른 본절·계단은 큰 추세를 잘라 우위 소멸, 4H 스윙 추적 최고)
# 진입 = 3차 E1 그대로. 방식(실행 전 고정):
#   P1 4H 스윙 · 본절 늦게 : +2R 에 본절(그 전엔 처음 손절), 이후 G4 와 같은 4H 스윙 추적
#   P2 4H 스윙 + 불타기    : G4 + 진입가 위에서 새 4H 스윙 저점(더 높은 저점)이 확정될 때마다 0.5단위 추가(시장가, 최대 2회),
#                            손절은 전체 공통(4H 스윙 − 0.1·ATR4H). 추가분 비용 왕복 0.2 %.
#   P3 순수 구조           : 본절 없이 +1R 뒤 4H 스윙 추적만
# 합격 = 4차와 같음. 시행 N 누계 +3.
PN = ("P1 본절 +2R + 4H 스윙", "P2 4H 스윙 + 불타기 2회", "P3 본절 없이 4H 스윙")


@njit(cache=True)
def manage_long2(mt, mh, ml, mc, j, e, risk, end, mode, sw4, at4):
    """반환 (수익(처음 진입 명목 대비 비율, 비용 포함), 마지막 인덱스)."""
    sl = e - risk; best = e; be = False; trail = False
    adds_px = np.zeros(2); n_add = 0; last_ref = sw4[j]; cost = 0.0012
    k = j
    while k < end:
        if ml[k] <= sl:
            g = (sl - e) / e
            for q in range(n_add):
                g += 0.5 * (sl - adds_px[q]) / adds_px[q]
            return g - cost, k
        if mh[k] > best:
            best = mh[k]
        up = (best - e) / risk
        if mode == 0:
            if up >= 2.0 and sl < e:
                sl = e
            trail = up >= 2.0
        elif mode == 1:
            if up >= 1.0 and sl < e:
                sl = e
            trail = up >= 1.0
        else:
            trail = trail or up >= 1.0
        if trail:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
        if mode == 1 and trail and n_add < 2 and sw4[k] > last_ref and sw4[k] > e:
            last_ref = sw4[k]
            adds_px[n_add] = mc[k]; n_add += 1; cost += 0.5 * 0.002
        k += 1
    g = (mc[end - 1] - e) / e
    for q in range(n_add):
        g += 0.5 * (mc[end - 1] - adds_px[q]) / adds_px[q]
    return g - cost, end - 1


def sim5():
    reg = btc_regime(); ev = load_events().filter(pl.col("side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = minute_context(m1)
        evs = [(int(r["t"]), float(r["level"]), float(r["atr"])) for r in ev.filter(pl.col("sym") == sym).sort("t").iter_rows(named=True)]
        evs = [x for x in evs if x[2] > 0 and btc_up(reg, x[0])]
        for mode in range(3):
            busy = 0
            for ts, p, a4 in evs:
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                risk = 0.5 * a4
                g, xi = manage_long2(mt, mh, ml, mc, j, p, risk, min(j + 30 * 1440, len(mt)), mode, cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, mode=mode, t=ts, hold_h=(mt[xi] - mt[j]) / 3.6e9, r=g / (risk / p)))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_mgmt2.parquet"))
    for mode in range(3):
        res = []
        for w_ in ("DISC", "VAL"):
            x = df.filter((pl.col("mode") == mode) & (pl.col("win") == w_)); r = np.sort(x["r"].to_numpy()); kk = max(1, len(r) // 100)
            t_ = r.mean() / (r.std(ddof=1) / np.sqrt(len(r))); res.append((len(r), r.mean(), t_))
            print(f"{PN[mode]:<22} {w_:<4} {len(r):>4} · {r.mean():+.3f} · t {t_:+.2f} · {(r > 0).mean():.0%} · {np.median(r):+.2f} · "
                  f"{r[r > 0].mean() if (r > 0).any() else 0:+.2f} · {r[r <= 0].mean():+.2f} · {r[:-kk].mean():+.3f} · {x['hold_h'].median():.0f} · {r.sum():+.0f}")
        if res[0][1] > 0 and res[1][1] > 0 and res[1][2] >= 2 and res[1][0] >= 100:
            print(f"   ✔ 합격 {PN[mode]}")


# ---------------------------------------------------------------- 6차 사전 등록(2026-10-26, 정민님 "불타기도 하고 물타기도 해야지")
# 10-13 지시 그대로: 무효화선(손절) 고정 · 총위험 1R 고정 · 구간 안 사다리 지정가(계획된 물타기, 손절 아래 추가 금지) · 손절 공유.
# 진입 국면 = 3차(BTC 상승 · 지지 터치 롱). 다리별 위험 같게 나눔(다리 i 손실 = 1R/다리 수). 미체결 다리는 첫 다리 +1R 도달 때 취소.
# 관리 = P2(체결 평균가 기준 +1R 에 본절 → 4H 스윙 추적 · 더 높은 4H 저점 확정 때 체결 명목의 0.5배 불타기, 최대 2회). 최대 30일.
# 비용 = 다리 진입 메이커 0.02 % · 청산 0.1 % · 불타기 진입·청산 0.2 %.
#   W0 다리 1개 : 레벨, 손절 레벨 − 0.5·ATR4H                               (비교 기준 = 5차 P2 와 같은 구조)
#   W1 다리 2개 : 레벨 · 레벨 − 0.25·ATR4H, 손절 레벨 − 0.5·ATR4H
#   W2 다리 3개 : 레벨 · −0.15 · −0.30 ATR4H, 손절 레벨 − 0.5·ATR4H
#   W3 넓은 구간 3개 : 레벨 · −0.33 · −0.66 ATR4H, 손절 레벨 − 1.0·ATR4H
# 합격 = 4차와 같음. 시행 N 누계 +4.
WN = ("W0 다리 1개", "W1 물타기 2다리", "W2 물타기 3다리", "W3 넓은 구간 3다리(손절 1ATR)")
LADDERS = ((np.array([0.0]), 0.5), (np.array([0.0, 0.25]), 0.5), (np.array([0.0, 0.15, 0.30]), 0.5), (np.array([0.0, 0.33, 0.66]), 1.0))


@njit(cache=True)
def manage_ladder(mt, mh, ml, mc, j, lvl, a4, offs, stop_m, end, sw4, at4):
    """반환 (총손익 R(계획 위험 1 기준, 비용 포함), 마지막 인덱스, 체결 다리 수)."""
    nl = len(offs); px = lvl - offs * a4; stop = lvl - stop_m * a4
    notion = (1.0 / nl) * px / (px - stop)          # 다리 i 명목(계획 위험 단위) — 손절 때 손실 1/nl
    filled = np.zeros(nl, np.bool_); filled[0] = True
    sl = stop; best = lvl; be = False; cancel = False
    add_px = np.zeros(2); add_n = np.zeros(2); n_add = 0; last_ref = sw4[j]
    k = j
    while k < end:
        if not cancel:
            for q in range(1, nl):
                if not filled[q] and ml[k] <= px[q] and px[q] > sl:
                    filled[q] = True
        if ml[k] <= sl:
            x = sl
            break
        if mh[k] > best:
            best = mh[k]
        nf = 0.0; avg_num = 0.0
        for q in range(nl):
            if filled[q]:
                nf += notion[q]; avg_num += notion[q]
        avg = 0.0
        for q in range(nl):
            if filled[q]:
                avg += notion[q] / avg_num * px[q]
        if not cancel and best >= px[0] + (px[0] - stop):
            cancel = True
        if not be and best >= avg + (avg - stop):
            be = True
            if sl < avg:
                sl = avg
        if be:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if n_add < 2 and sw4[k] > last_ref and sw4[k] > avg:
                last_ref = sw4[k]; add_px[n_add] = mc[k]; add_n[n_add] = 0.5 * nf; n_add += 1
        k += 1
    else:
        x = mc[end - 1]; k = end - 1
    g = 0.0; nlegs = 0
    for q in range(nl):
        if filled[q]:
            g += notion[q] * ((x - px[q]) / px[q] - 0.0012); nlegs += 1
    for q in range(n_add):
        g += add_n[q] * ((x - add_px[q]) / add_px[q] - 0.002)
    return g, k, nlegs


def sim6():
    reg = btc_regime(); ev = load_events().filter(pl.col("side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = minute_context(m1)
        evs = [(int(r["t"]), float(r["level"]), float(r["atr"])) for r in ev.filter(pl.col("sym") == sym).sort("t").iter_rows(named=True)]
        evs = [x for x in evs if x[2] > 0 and btc_up(reg, x[0])]
        for mode, (offs, stop_m) in enumerate(LADDERS):
            busy = 0
            for ts, p, a4 in evs:
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                g, xi, nlegs = manage_ladder(mt, mh, ml, mc, j, p, a4, offs, stop_m, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, mode=mode, t=ts, legs=nlegs, hold_h=(mt[xi] - mt[j]) / 3.6e9, r=g))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_ladder.parquet"))
    for mode in range(len(LADDERS)):
        res = []
        for w_ in ("DISC", "VAL"):
            x = df.filter((pl.col("mode") == mode) & (pl.col("win") == w_)); r = np.sort(x["r"].to_numpy()); kk = max(1, len(r) // 100)
            t_ = r.mean() / (r.std(ddof=1) / np.sqrt(len(r))); res.append((len(r), r.mean(), t_))
            print(f"{WN[mode]:<26} {w_:<4} {len(r):>4} · {r.mean():+.3f} · t {t_:+.2f} · 승률 {(r > 0).mean():.0%} · 중앙 {np.median(r):+.2f} · "
                  f"이익 {r[r > 0].mean() if (r > 0).any() else 0:+.2f} · 손실 {r[r <= 0].mean():+.2f} · 상위1%뺌 {r[:-kk].mean():+.3f} · 전다리 체결 {(x['legs'] == len(LADDERS[mode][0])).mean():.0%} · 합 {r.sum():+.0f}")
        if res[0][1] > 0 and res[1][1] > 0 and res[1][2] >= 2 and res[1][0] >= 100:
            print(f"   ✔ 합격 {WN[mode]}")


# ---------------------------------------------------------------- 7차 사전 등록(2026-10-26, 정민님 "닿으면 익절을 1R 로 해") — 터치 뒤 60 %가 먼저 +1R(10장 반대 매매 확인)
# 진입 국면 = 3차(BTC 상승 · 지지 지정가 롱), 종목당 한 포지션, 최대 30일. 비용: 진입 메이커 0.02 % · 익절 지정가 0.02 % · 손절·만료 0.1 %.
#   T1 1R 익절 · 손절 레벨 − 0.5·ATR4H(1R)
#   T2 1R 에서 절반 익절 + 손절 본절 → 나머지 4H 스윙 추적 + 불타기 2회(P2)
#   T3 넓은 구간 3다리(W3: 레벨·−0.33·−0.66 ATR4H, 손절 −1.0 ATR4H) · 체결 평균가 +1R(평균가−손절 거리) 전량 익절
# 합격 = 4차와 같음. 시행 N 누계 +3.
TN = ("T1 1R 익절", "T2 1R 절반 익절 + 나머지 추적·불타기", "T3 넓은 3다리 + 평균가 1R 익절")


@njit(cache=True)
def manage_tp1(mt, mh, ml, mc, j, lvl, a4, mode, end, sw4, at4):
    """반환 (손익 R(계획 위험 1), 마지막 인덱스)."""
    if mode == 2:
        offs = np.array([0.0, 0.33, 0.66]); stop = lvl - 1.0 * a4
    else:
        offs = np.array([0.0]); stop = lvl - 0.5 * a4
    nl = len(offs); px = lvl - offs * a4
    notion = (1.0 / nl) * px / (px - stop)
    filled = np.zeros(nl, np.bool_); filled[0] = True
    sl = stop; best = lvl; half = False; w = 1.0; got = 0.0
    add_px = np.zeros(2); add_n = np.zeros(2); n_add = 0; last_ref = sw4[j]
    k = j
    while k < end:
        if mode == 2:
            for q in range(1, nl):
                if not filled[q] and ml[k] <= px[q] and px[q] > sl:
                    filled[q] = True
        nf = 0.0; avg = 0.0
        for q in range(nl):
            if filled[q]:
                nf += notion[q]
        for q in range(nl):
            if filled[q]:
                avg += notion[q] / nf * px[q]
        tp = avg + (avg - stop)
        if ml[k] <= sl:
            g = got
            for q in range(nl):
                if filled[q]:
                    g += w * notion[q] * ((sl - px[q]) / px[q] - 0.0012)
            for q in range(n_add):
                g += add_n[q] * ((sl - add_px[q]) / add_px[q] - 0.002)
            return g, k
        if mh[k] >= tp and not half:
            if mode == 1:
                for q in range(nl):
                    got += 0.5 * notion[q] * ((tp - px[q]) / px[q] - 0.0004)
                w = 0.5; half = True; sl = avg
            else:
                g = 0.0
                for q in range(nl):
                    if filled[q]:
                        g += notion[q] * ((tp - px[q]) / px[q] - 0.0004)
                return g, k
        if mode == 1 and half:
            if mh[k] > best:
                best = mh[k]
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if n_add < 2 and sw4[k] > last_ref and sw4[k] > avg:
                last_ref = sw4[k]; add_px[n_add] = mc[k]; add_n[n_add] = 0.5 * 0.5 * nf; n_add += 1
        k += 1
    x = mc[end - 1]; g = got
    for q in range(nl):
        if filled[q]:
            g += w * notion[q] * ((x - px[q]) / px[q] - 0.0012)
    for q in range(n_add):
        g += add_n[q] * ((x - add_px[q]) / add_px[q] - 0.002)
    return g, end - 1


def sim7():
    reg = btc_regime(); ev = load_events().filter(pl.col("side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = minute_context(m1)
        evs = [(int(r["t"]), float(r["level"]), float(r["atr"])) for r in ev.filter(pl.col("sym") == sym).sort("t").iter_rows(named=True)]
        evs = [x for x in evs if x[2] > 0 and btc_up(reg, x[0])]
        for mode in range(3):
            busy = 0
            for ts, p, a4 in evs:
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                g, xi = manage_tp1(mt, mh, ml, mc, j, p, a4, mode, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, mode=mode, t=ts, hold_h=(mt[xi] - mt[j]) / 3.6e9, r=g))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_tp1.parquet"))
    for mode in range(3):
        res = []
        for w_ in ("DISC", "VAL"):
            x = df.filter((pl.col("mode") == mode) & (pl.col("win") == w_)); r = np.sort(x["r"].to_numpy()); kk = max(1, len(r) // 100)
            t_ = r.mean() / (r.std(ddof=1) / np.sqrt(len(r))); res.append((len(r), r.mean(), t_))
            print(f"{TN[mode]:<32} {w_:<4} {len(r):>4} · {r.mean():+.3f} · t {t_:+.2f} · 승률 {(r > 0).mean():.0%} · 중앙 {np.median(r):+.2f} · "
                  f"이익 {r[r > 0].mean() if (r > 0).any() else 0:+.2f} · 손실 {r[r <= 0].mean():+.2f} · 상위1%뺌 {r[:-kk].mean():+.3f} · 보유중앙 {x['hold_h'].median():.0f}h · 합 {r.sum():+.0f}")
            for s_ in CORE:
                y = x.filter(pl.col("sym") == s_)["r"].to_numpy()
                print(f"      {s_} {len(y):>4} {y.mean():+.3f}")
        if res[0][1] > 0 and res[1][1] > 0 and res[1][2] >= 2 and res[1][0] >= 100:
            print(f"   ✔ 합격 {TN[mode]}")


# ---------------------------------------------------------------- 8차 사전 등록(2026-10-26, 정민님 "1R 일 때 본절 올리고 나머지 트레일")
# 진입 = 3차(BTC 상승 · 지지 지정가 롱 · 손절 레벨 − 0.5·ATR4H), 종목당 한 포지션, 최대 30일. +1R 닿으면 frac 만큼 지정가 익절 · 손절 = 진입가,
# 나머지는 추적(sw = 4H 또는 1H 확정 스윙 저점 − 0.1·ATR 그 TF), pyr = 더 높은 스윙 저점 확정 때 남은 명목의 0.5배 불타기(최대 2회).
#   U1 1R 절반 익절 · 4H 스윙 추적 · 불타기 없음      U2 1R 1/3 익절 · 4H 스윙 · 불타기 없음
#   U3 1R 절반 익절 · 1H 스윙 추적 · 불타기 없음      U4 1R 1/3 익절 · 4H 스윙 · 불타기 2회
# (7차 T2 = 1R 절반 · 4H 스윙 · 불타기 2회.) 합격 = 4차와 같음. 시행 N 누계 +4.
UN = ("U1 1R 절반·본절·4H 추적", "U2 1R 1/3·본절·4H 추적", "U3 1R 절반·본절·1H 추적", "U4 1R 1/3·본절·4H 추적·불타기")
UCFG = ((0.5, 4, False), (1.0 / 3.0, 4, False), (0.5, 1, False), (1.0 / 3.0, 4, True))


@njit(cache=True)
def manage_be_trail(mt, mh, ml, mc, j, e, risk, frac, sw, at, pyr, end):
    sl = e - risk; half = False; w = 1.0; got = 0.0
    add_px = np.zeros(2); n_add = 0; last_ref = sw[j]
    k = j
    while k < end:
        if ml[k] <= sl:
            g = got + w * ((sl - e) / e - 0.0012)
            for q in range(n_add):
                g += 0.5 * w * ((sl - add_px[q]) / add_px[q] - 0.002)
            return g, k
        if not half and mh[k] >= e + risk:
            got += frac * (risk / e - 0.0004); w = 1.0 - frac; half = True; sl = e
        if half:
            ns = sw[k] - 0.1 * at[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if pyr and n_add < 2 and sw[k] > last_ref and sw[k] > e:
                last_ref = sw[k]; add_px[n_add] = mc[k]; n_add += 1
        k += 1
    x = mc[end - 1]; g = got + w * ((x - e) / e - 0.0012)
    for q in range(n_add):
        g += 0.5 * w * ((x - add_px[q]) / add_px[q] - 0.002)
    return g, end - 1


def sim8():
    reg = btc_regime(); ev = load_events().filter(pl.col("side") == 1)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = minute_context(m1)
        evs = [(int(r["t"]), float(r["level"]), float(r["atr"])) for r in ev.filter(pl.col("sym") == sym).sort("t").iter_rows(named=True)]
        evs = [x for x in evs if x[2] > 0 and btc_up(reg, x[0])]
        for mode, (frac, tf, pyr) in enumerate(UCFG):
            busy = 0
            sw, at = (cx["sw4"], cx["at4"]) if tf == 4 else (cx["sw1"], cx["at1"])
            for ts, p, a4 in evs:
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                risk = 0.5 * a4
                g, xi = manage_be_trail(mt, mh, ml, mc, j, p, risk, frac, sw, at, pyr, min(j + 30 * 1440, len(mt)))
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, mode=mode, t=ts, hold_h=(mt[xi] - mt[j]) / 3.6e9, r=g / (risk / p)))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_be_trail.parquet"))
    for mode in range(len(UCFG)):
        res = []
        for w_ in ("DISC", "VAL"):
            x = df.filter((pl.col("mode") == mode) & (pl.col("win") == w_)); r = np.sort(x["r"].to_numpy()); kk = max(1, len(r) // 100)
            t_ = r.mean() / (r.std(ddof=1) / np.sqrt(len(r))); res.append((len(r), r.mean(), t_))
            print(f"{UN[mode]:<26} {w_:<4} {len(r):>4} · {r.mean():+.3f} · t {t_:+.2f} · 승률 {(r > 0).mean():.0%} · 중앙 {np.median(r):+.2f} · "
                  f"이익 {r[r > 0].mean() if (r > 0).any() else 0:+.2f} · 손실 {r[r <= 0].mean():+.2f} · 상위1%뺌 {r[:-kk].mean():+.3f} · 합 {r.sum():+.0f} · "
                  + " ".join(f"{s_} {x.filter(pl.col('sym') == s_)['r'].mean():+.2f}" for s_ in CORE))
        if res[0][1] > 0 and res[1][1] > 0 and res[1][2] >= 2 and res[1][0] >= 100:
            print(f"   ✔ 합격 {UN[mode]}")


# ---------------------------------------------------------------- 9차 사전 등록(2026-10-26, 정민님 "한쪽 운으로는 안 돼. 상황마다 인지해서 필요한 지표·데이터 보고 판단하고
# 들어가서 포지션 관리하고 나와야 해, 물타기 불타기 다 하면서")
# 국면 = 3차(BTC 상승) · 지지 터치 롱. 상황 3축(트레이더 판단 항목, 경계 = DISC 사건 분위로 실행 전 고정, VAL 은 그 경계 그대로):
#   접근 성격 : 투매 = 24h 최대 1H 거래량 배수(climax24)·24h 낙폭(move24) 둘 다 DISC 상위 1/3 · 질서 하락 = 24h 거래량(rvol24) DISC 하위 1/3 · 그 외 보통
#              (정민님 10-24 원칙 P-3·P-4: 거래량 터지며 급락 = 롱 후보, 거래량 줄며 흘러내림 = 롱 애매)
#   구간 급   : 상위 = 주봉·일봉 피벗 · 전주·전월 고저 · 90일 매물대(POC·가치영역·선반) 중 하나라도 · 하위 = 그 외(4H 피벗·이평·전일·30일 매물대·FVG)
#   포지션 정리: 24h OI 감소(롱 정리됨) vs 증가·미상(결측·이상값은 미상)
# 관리 3종(상황마다 DISC 로 하나 고르고 VAL 로 확인):
#   MA 1R 1/3 익절 → 본절 → 4H 스윙 추적
#   MB MA + 불타기(더 높은 4H 저점 확정 때 남은 명목 0.5배, 2회)
#   MC 물타기 3다리(레벨 · −0.33 · −0.66 ATR4H, 손절 −1.0 ATR4H 공유, 다리별 위험 같게) → 평균가 +1R 1/3 익절 → 본절 → 4H 추적 + 불타기
# 합격(상황별, '한 종목 운' 배제): VAL 평균 R > 0 · VAL 에서 4종목 중 3개 이상 양수 · DISC 도 평균 > 0 · VAL n ≥ 60.
# 시행 N 누계 += 12 상황 × 3 관리 = 36.
MNAME = ("MA 1/3·본절·4H추적", "MB +불타기", "MC 물타기3+불타기")
MCFG = ((np.array([0.0]), 0.5, False), (np.array([0.0]), 0.5, True), (np.array([0.0, 0.33, 0.66]), 1.0, True))


@njit(cache=True)
def manage_full(mt, mh, ml, mc, j, lvl, a4, offs, stop_m, frac, pyr, end, sw4, at4):
    """반환 (손익 R(계획 위험 1, 비용 포함), 마지막 인덱스)."""
    nl = len(offs); px = lvl - offs * a4; stop = lvl - stop_m * a4
    notion = (1.0 / nl) * px / (px - stop)
    filled = np.zeros(nl, np.bool_); filled[0] = True
    sl = stop; part = False; w = 1.0; got = 0.0; cancel = False
    add_px = np.zeros(2); add_n = np.zeros(2); n_add = 0; last_ref = sw4[j]
    k = j
    while k < end:
        if not cancel:
            for q in range(1, nl):
                if not filled[q] and ml[k] <= px[q] and px[q] > sl:
                    filled[q] = True
        nf = 0.0; avg = 0.0
        for q in range(nl):
            if filled[q]:
                nf += notion[q]
        for q in range(nl):
            if filled[q]:
                avg += notion[q] / nf * px[q]
        if ml[k] <= sl:
            g = got
            for q in range(nl):
                if filled[q]:
                    g += w * notion[q] * ((sl - px[q]) / px[q] - 0.0012)
            for q in range(n_add):
                g += add_n[q] * ((sl - add_px[q]) / add_px[q] - 0.002)
            return g, k
        tp = avg + (avg - stop)
        if not part and mh[k] >= tp:
            for q in range(nl):
                if filled[q]:
                    got += frac * notion[q] * ((tp - px[q]) / px[q] - 0.0004)
            w = 1.0 - frac; part = True; cancel = True; sl = avg
        if part:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if pyr and n_add < 2 and sw4[k] > last_ref and sw4[k] > avg:
                last_ref = sw4[k]; add_px[n_add] = mc[k]; add_n[n_add] = 0.5 * w * nf; n_add += 1
        k += 1
    x = mc[end - 1]; g = got
    for q in range(nl):
        if filled[q]:
            g += w * notion[q] * ((x - px[q]) / px[q] - 0.0012)
    for q in range(n_add):
        g += add_n[q] * ((x - add_px[q]) / add_px[q] - 0.002)
    return g, end - 1


HTF_FAM = ("piv_w1", "piv_d1", "per_w", "per_m", "vp90", "vp_shelf")


def situations(ev: pl.DataFrame, ref: pl.DataFrame | None = None) -> pl.DataFrame:
    """경계 = ref(없으면 ev)의 DISC 분위 — 확장 창(EXT)은 원래 DISC 경계를 그대로 쓴다."""
    disc = (ev if ref is None else ref).filter(pl.col("t") < WIN["DISC"][1])
    c67, m67, v33 = (float(disc[c].quantile(q)) for c, q in (("climax24", 2 / 3), ("move24", 2 / 3), ("rvol24", 1 / 3)))
    print(f"상황 경계(DISC 분위, 고정): climax24 >= {c67:.2f} · move24 >= {m67:.2f} ATR1H → 투매 · rvol24 <= {v33:.2f} → 질서 하락")
    oi = pl.col("oi_chg24h")
    return ev.with_columns(
        approach=pl.when((pl.col("climax24") >= c67) & (pl.col("move24") >= m67)).then(pl.lit("투매"))
        .when(pl.col("rvol24") <= v33).then(pl.lit("질서하락")).otherwise(pl.lit("보통")),
        grade=pl.when(pl.any_horizontal([pl.col(f).cast(pl.Boolean) for f in HTF_FAM])).then(pl.lit("상위구간")).otherwise(pl.lit("하위구간")),
        flush=pl.when(oi.is_finite() & (oi.abs() < 0.5) & (oi < 0)).then(pl.lit("OI감소")).otherwise(pl.lit("OI증가·미상")))


def sim9():
    reg = btc_regime()
    ev = load_events().filter(pl.col("side") == 1)
    ev = ev.filter(pl.Series([btc_up(reg, int(t)) for t in ev["t"].to_list()]) & (pl.col("atr") > 0))
    ev = situations(ev)
    rows = []
    for sym in CORE:
        E.START, E.END = "2022-06-01", "2025-09-11"; E.WARMUP_DAYS = 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = minute_context(m1)
        evs = ev.filter(pl.col("sym") == sym).sort("t").select("t", "level", "atr", "approach", "grade", "flush").rows()
        for mode, (offs, stop_m, pyr) in enumerate(MCFG):
            busy = 0
            for ts, p, a4, ap, gr, fl in evs:
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                g, xi = manage_full(mt, mh, ml, mc, j, p, a4, offs, stop_m, 1.0 / 3.0, pyr, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, mode=mode, t=ts, approach=ap, grade=gr, flush=fl, r=g))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    df.write_parquet(os.path.join(OUT, "trades_situation.parquet"))
    kept = []

    def stat(x, m, w_):
        y = x.filter((pl.col("mode") == m) & (pl.col("win") == w_))
        r = y["r"].to_numpy()
        pos = sum(1 for s_ in CORE if (y.filter(pl.col("sym") == s_)["r"].mean() or -1) > 0)
        t_ = r.mean() / (r.std(ddof=1) / np.sqrt(len(r))) if len(r) > 2 and r.std() > 0 else float("nan")
        return len(r), (float(r.mean()) if len(r) else float("nan")), t_, pos

    print("\n상황 | 관리(DISC 최고) | DISC n·평균·양수종목 | VAL n·평균·t·양수종목 | 판정")
    for ap in ("투매", "보통", "질서하락"):
        for gr in ("상위구간", "하위구간"):
            for fl in ("OI감소", "OI증가·미상"):
                x = df.filter((pl.col("approach") == ap) & (pl.col("grade") == gr) & (pl.col("flush") == fl))
                cand = [(m, stat(x, m, "DISC")) for m in range(3)]
                best = max(cand, key=lambda z: z[1][1] if z[1][0] >= 20 else -9)[0]
                d_, v_ = stat(x, best, "DISC"), stat(x, best, "VAL")
                ok = v_[1] > 0 and v_[3] >= 3 and d_[1] > 0 and v_[0] >= 60
                if ok:
                    kept.append((ap, gr, fl, best))
                print(f"{ap}·{gr}·{fl:<8} | {MNAME[best]:<16} | {d_[0]:>4} {d_[1]:+.3f} {d_[3]}/4 | {v_[0]:>4} {v_[1]:+.3f} t{v_[2]:+.2f} {v_[3]}/4 | {'✔ 채택' if ok else '—'}")
    if kept:
        sel = pl.concat([df.filter((pl.col("approach") == a) & (pl.col("grade") == g) & (pl.col("flush") == f) & (pl.col("mode") == m)) for a, g, f, m in kept])
        for w_ in ("DISC", "VAL"):
            r = sel.filter(pl.col("win") == w_)["r"].to_numpy(); k_ = max(1, len(r) // 100); rs = np.sort(r)
            print(f"채택 상황 합계 {w_}: n {len(r)} 평균 {r.mean():+.3f}R t {r.mean() / (r.std(ddof=1) / np.sqrt(len(r))):+.2f} 승률 {(r > 0).mean():.0%} 상위1%뺌 {rs[:-k_].mean():+.3f} · "
                  + " ".join(f"{s_} {sel.filter((pl.col('win') == w_) & (pl.col('sym') == s_))['r'].mean():+.2f}" for s_ in CORE))


# ---------------------------------------------------------------- 10차 사전 등록(2026-10-26, 정민님 "1 ㄱㄱ" = 표본 늘리기 · "물타기도 추가")
# 확장 창 EXT = 지금까지 어떤 선택에도 안 쓴 구간. 잠금(config/v3/holdout_ledger.jsonl) 밖만:
#   BTC 2020-07-01~2022-07-31(바이낸스 USDⓈ-M 1분봉은 2019-12-31부터, HF1-KRAKEN 잠금 = BTC 2018-01-01~2020-01-01 이라 2020-01 부터 읽음, 180일 예열)
#   ETH·SOL·XRP 2021-11-01~2022-07-31(HF1-PERP 잠금이 2021-05/06 까지, 레이크는 2021-08 부터 → 90일 예열)
#   OI 는 2021-12 부터만 있음(바이낸스 metrics 시작) → 그 전 사건은 'OI 미상'.
# 사건·상황 정의·경계·관리 숫자 = 9차 그대로 동결(경계 = 원래 DISC 분위). EXT 는 검증만, 새 선택 없음.
#   A. 9차 채택 상황(질서하락·하위구간·OI감소 + MB) 재현: EXT 에서 OI 있는 사건만. 합격 = 평균 R > 0 · n ≥ 30 · 사건 5건 이상 종목 중 양수 비율 ≥ 3/4.
#   B. 물타기 포함 관리 MC(물타기 3다리 + 불타기)를 접근×구간 6 상황에 고정 적용(OI 축은 EXT 대부분 미상이라 뺌).
#      합격 = EXT 평균 R > 0 · n ≥ 60 · BTC 두 반쪽(2020-07~2021-06 · 2021-07~2022-07) 둘 다 양수 · 상위 1% 빼도 > 0 · BTC 외 3종 합산 평균 > 0.
#   MA·MB 숫자는 참고로만 찍고 판정에 안 쓴다. 시행 N 누계 += 1 + 6 = 7.
EXT = {"BTC": ("2020-07-01", 180), "ETH": ("2021-11-01", 90), "SOL": ("2021-11-01", 90), "XRP": ("2021-11-01", 90)}
EXT_END, EXT_BARS_END, EXT_HALF = "2022-08-01", "2022-09-01", US("2021-07-01")


def build_ext():
    """확장 창 구간 사건(zone_v2.build 그대로, 창만 EXT) → scenario_lab/events_ext_<sym>.parquet."""
    ZV.WINDOWS = {**ZV.WINDOWS, "DISC": (US(EXT["BTC"][0]), US(EXT_END)), "GAP": (US(EXT_END), US(EXT_END))}
    E.START, E.END, E.WARMUP_DAYS = EXT["BTC"][0], EXT_BARS_END, EXT["BTC"][1]
    btc, gctx = ZV.btc_context(), ZV.global_context()
    for sym in CORE:
        E.START, E.WARMUP_DAYS = EXT[sym]
        ZV.WINDOWS["DISC"] = (US(EXT[sym][0]), US(EXT_END))
        df = ZV.build(sym, btc, gctx)
        df.write_parquet(os.path.join(OUT, f"events_ext_{sym}.parquet"))
        print(sym, df.height, flush=True)


def sim10():
    reg0 = btc_regime()
    ref = load_events().filter(pl.col("side") == 1)
    ref = ref.filter(pl.Series([btc_up(reg0, int(t)) for t in ref["t"].to_list()]) & (pl.col("atr") > 0))
    reg = btc_regime(EXT["BTC"][0], EXT_BARS_END)
    ev = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_ext_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    ev = ev.filter((pl.col("side") == 1) & (pl.col("t") < US(EXT_END)))
    ev = ev.filter(pl.Series([btc_up(reg, int(t)) for t in ev["t"].to_list()]) & (pl.col("atr") > 0))
    ev = situations(ev, ref)
    rows = []
    for sym in CORE:
        E.START, E.END, E.WARMUP_DAYS = EXT[sym][0], EXT_BARS_END, 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = minute_context(m1)
        evs = ev.filter(pl.col("sym") == sym).sort("t").select("t", "level", "atr", "approach", "grade", "flush", "oi_chg24h").rows()
        for mode, (offs, stop_m, pyr) in enumerate(MCFG):
            busy = 0
            for ts, p, a4, ap, gr, fl, oi in evs:
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                g, xi = manage_full(mt, mh, ml, mc, j, p, a4, offs, stop_m, 1.0 / 3.0, pyr, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, mode=mode, t=ts, approach=ap, grade=gr, flush=fl, oi_known=oi is not None and math.isfinite(oi), r=g))
        print(sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_ext.parquet"))

    def line(y):
        r = y["r"].to_numpy()
        if len(r) < 3:
            return f"n {len(r)}", False
        k_ = max(1, len(r) // 100); rs = np.sort(r); t_ = r.mean() / (r.std(ddof=1) / np.sqrt(len(r)))
        per = {s_: y.filter(pl.col("sym") == s_)["r"] for s_ in CORE}
        txt = (f"n {len(r):>4} 평균 {r.mean():+.3f}R t {t_:+.2f} 승률 {(r > 0).mean():.0%} 상위1%뺌 {rs[:-k_].mean():+.3f} · "
               + " ".join(f"{s_} {per[s_].mean():+.2f}({len(per[s_])})" if len(per[s_]) else f"{s_} -" for s_ in CORE))
        return txt, (r.mean(), rs[:-k_].mean(), per)

    print("\nA. 9차 채택 상황 재현(질서하락·하위구간·OI감소 · MB, EXT 중 OI 있는 사건)")
    a = df.filter((pl.col("approach") == "질서하락") & (pl.col("grade") == "하위구간") & (pl.col("flush") == "OI감소") & pl.col("oi_known") & (pl.col("mode") == 1))
    txt, st = line(a); print("  ", txt)
    if st:
        elig = [s_ for s_ in CORE if len(st[2][s_]) >= 5]; pos = sum(1 for s_ in elig if st[2][s_].mean() > 0)
        ok = st[0] > 0 and a.height >= 30 and elig and pos / len(elig) >= 0.75
        print(f"   판정: {'✔ 재현' if ok else '✘ 재현 실패'} (양수 종목 {pos}/{len(elig)})")
    print("\nB. 물타기3+불타기(MC) 고정 · 접근×구간 6 상황 · EXT")
    for ap in ("투매", "보통", "질서하락"):
        for gr in ("상위구간", "하위구간"):
            x = df.filter((pl.col("approach") == ap) & (pl.col("grade") == gr))
            y = x.filter(pl.col("mode") == 2); txt, st = line(y)
            ok = False
            if st:
                b = y.filter(pl.col("sym") == "BTC")
                h1, h2 = b.filter(pl.col("t") < EXT_HALF)["r"].mean(), b.filter(pl.col("t") >= EXT_HALF)["r"].mean()
                alt = y.filter(pl.col("sym") != "BTC")["r"].mean()
                ok = st[0] > 0 and y.height >= 60 and (h1 or -1) > 0 and (h2 or -1) > 0 and st[1] > 0 and (alt or -1) > 0
                txt += f" · BTC 반쪽 {h1 if h1 is not None else float('nan'):+.2f}/{h2 if h2 is not None else float('nan'):+.2f} · 나머지3 {alt if alt is not None else float('nan'):+.2f}"
            print(f"{ap}·{gr} MC | {txt} | {'✔ 합격' if ok else '—'}")
            for m in (0, 1):
                print(f"      참고 {MNAME[m]}: {line(x.filter(pl.col('mode') == m))[0]}")


# ---------------------------------------------------------------- 11차 사전 등록(2026-10-26, 정민님 "물타기 하면서 수익도 오를 수 있게, 다양하게")
# 10차 진단: 총위험 1R 고정에서 물타기(MC)는 첫 물량이 MB 의 ~1/6(손절 1 ATR4H · 1/3 배분)이라 바로 튀는 거래를 덜 먹고, 깨지는 거래는 다리가 다 찬다.
# 고치는 트레이더 방식 3축(총위험 1R 고정 그대로):
#   배분 앞쪽(첫 다리 크게) · 확인 물타기(다리 가격 닿은 뒤 15분 종가가 그 가격 위로 되돌아오면 그 종가에 추가, 레벨 위면 추가 안 함 = 떨어지는 칼 안 받음)
#   · 물탄 물량 정리(가격이 레벨로 돌아오면 추가한 다리만 정리 — 아래에서 주운 반등만 챙기고 원물량은 MB 관리 계속).
# 변형 8개: V1 앞쪽 0.5/0.25/0.25 · 0/0.33/0.66 ATR4H · 손절 1.0 · 바로 체결 / V2 V1+정리 / V3 V1 확인 / V4 V3+정리
#           V5 깊은 2다리 0.6/0.4 · 0/0.75 · 손절 1.25 · 바로 / V6 V5+정리 / V7 V5 확인 / V8 V7+정리.  모두 1R 1/3 익절·본절·4H 추적·불타기(MB 와 같음).
# 비교 기준 = MB(물타기 없음, 손절 0.5) · 참고 MC. 사건 = 9·10차와 같은 BTC 상승 · 지지 롱 전체, 종목당 한 포지션, 창 DISC · VAL · EXT.
# 합격(물타기로 수익도 오름): DISC 평균 > MB 인 변형 중 DISC 최고 1개를 고르고, 그것이 VAL·EXT 둘 다 평균 > MB 이고 > 0 ·
#   VAL 4종목 중 3개 이상 양수 · VAL 상위 1 % 뺀 평균 >= MB 의 것. 시행 N 누계 += 8.
VNAME = ("MB 기준", "MC 참고", "V1 앞쪽", "V2 앞쪽+정리", "V3 앞쪽·확인", "V4 앞쪽·확인+정리", "V5 깊은2", "V6 깊은2+정리", "V7 깊은2·확인", "V8 깊은2·확인+정리")
_F, _D = (np.array([0.0, 0.33, 0.66]), np.array([0.5, 0.25, 0.25]), 1.0), (np.array([0.0, 0.75]), np.array([0.6, 0.4]), 1.25)
VCFG = ((np.array([0.0]), np.array([1.0]), 0.5, False, False), (np.array([0.0, 0.33, 0.66]), np.full(3, 1 / 3), 1.0, False, False),
        _F + (False, False), _F + (False, True), _F + (True, False), _F + (True, True),
        _D + (False, False), _D + (False, True), _D + (True, False), _D + (True, True))


@njit(cache=True)
def manage_avg(mt, mh, ml, mc, j, lvl, a4, offs, wts, stop_m, conf, unload, end, sw4, at4):
    """반환 (손익 R(다 차면 위험 1, 비용 포함), 마지막 인덱스). 다리 q 위험 = wts[q]. 지정가 다리 왕복 0.12 % · 확인 다리(시장가) 0.2 %."""
    nl = len(offs); stop = lvl - stop_m * a4; px = lvl - offs * a4
    fpx = px.copy(); notion = np.zeros(nl); cst = np.full(nl, 0.0012)
    filled = np.zeros(nl, np.bool_); alive = np.zeros(nl, np.bool_); armed = np.zeros(nl, np.bool_)
    filled[0] = True; alive[0] = True; notion[0] = wts[0] * px[0] / (px[0] - stop)
    sl = stop; part = False; w = 1.0; got = 0.0; cancel = False; unloaded = False
    add_px = np.zeros(2); add_n = np.zeros(2); n_add = 0; last_ref = sw4[j]
    k = j
    while k < end:
        if not cancel:
            for q in range(1, nl):
                if filled[q]:
                    continue
                if not conf:
                    if ml[k] <= px[q] and px[q] > sl:
                        filled[q] = True; alive[q] = True; notion[q] = wts[q] * px[q] / (px[q] - stop)
                else:
                    if ml[k] <= px[q]:
                        armed[q] = True
                    if armed[q] and (mt[k] + 60000000) % 900000000 == 0 and mc[k] > px[q] and mc[k] < lvl and mc[k] - stop > 0.1 * a4:
                        filled[q] = True; alive[q] = True; fpx[q] = mc[k]; cst[q] = 0.002
                        notion[q] = wts[q] * mc[k] / (mc[k] - stop)
        nf = 0.0; avg = 0.0
        for q in range(nl):
            if alive[q]:
                nf += notion[q]
        for q in range(nl):
            if alive[q]:
                avg += notion[q] / nf * fpx[q]
        if ml[k] <= sl:
            g = got
            for q in range(nl):
                if alive[q]:
                    g += w * notion[q] * ((sl - fpx[q]) / fpx[q] - cst[q])
            for q in range(n_add):
                g += add_n[q] * ((sl - add_px[q]) / add_px[q] - 0.002)
            return g, k
        if unload and not unloaded and not part and mh[k] >= lvl:
            hit = False
            for q in range(1, nl):
                if alive[q]:
                    got += notion[q] * ((lvl - fpx[q]) / fpx[q] - cst[q]); alive[q] = False; hit = True
            if hit:
                unloaded = True; cancel = True
                continue
        tp = avg + (avg - stop)
        if not part and mh[k] >= tp:
            for q in range(nl):
                if alive[q]:
                    got += (1.0 / 3.0) * notion[q] * ((tp - fpx[q]) / fpx[q] - cst[q] / 3.0)
            w = 2.0 / 3.0; part = True; cancel = True; sl = avg
        if part:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if n_add < 2 and sw4[k] > last_ref and sw4[k] > avg:
                last_ref = sw4[k]; add_px[n_add] = mc[k]; add_n[n_add] = 0.5 * w * nf; n_add += 1
        k += 1
    x = mc[end - 1]; g = got
    for q in range(nl):
        if alive[q]:
            g += w * notion[q] * ((x - fpx[q]) / fpx[q] - cst[q])
    for q in range(n_add):
        g += add_n[q] * ((x - add_px[q]) / add_px[q] - 0.002)
    return g, end - 1


def long_events_all():
    """9·10차와 같은 사건(BTC 상승 · 지지 롱) — DISC·VAL 과 EXT 를 창 이름과 함께."""
    reg0 = btc_regime()
    ref = load_events().filter(pl.col("side") == 1)
    ref = ref.filter(pl.Series([btc_up(reg0, int(t)) for t in ref["t"].to_list()]) & (pl.col("atr") > 0))
    a = situations(ref).with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    reg = btc_regime(EXT["BTC"][0], EXT_BARS_END)
    b = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_ext_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    b = b.filter((pl.col("side") == 1) & (pl.col("t") < US(EXT_END)))
    b = b.filter(pl.Series([btc_up(reg, int(t)) for t in b["t"].to_list()]) & (pl.col("atr") > 0))
    b = situations(b, ref).with_columns(win=pl.lit("EXT"))
    cols = ["sym", "t", "level", "atr", "approach", "grade", "flush", "win"]
    return pl.concat([a.select(cols), b.select(cols)])


def run_variants(ev, cfgs, tag):
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            evs = ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "approach", "grade", "flush", "win").rows()
            for v, (offs, wts, stop_m, conf, unl) in enumerate(cfgs):
                busy = 0
                for ts, p, a4, ap, gr, fl, w_ in evs:
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi = manage_avg(mt, mh, ml, mc, j, p, a4, offs, wts, stop_m, conf, unl, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(sym=sym, v=v, t=ts, approach=ap, grade=gr, flush=fl, win=w_, r=g))
        print(tag, sym, len(rows), flush=True)
    return pl.DataFrame(rows)


def vstat(y):
    r = y["r"].to_numpy()
    if len(r) < 3:
        return dict(n=len(r), m=float("nan"), t=float("nan"), top=float("nan"), wr=float("nan"), pos=0, per="")
    rs = np.sort(r); k_ = max(1, len(r) // 100)
    g = y.with_columns(b=pl.col("t") // (10 * DAY)).group_by("b").agg(pl.col("r").sum())["r"].to_numpy()
    per = {s_: y.filter(pl.col("sym") == s_)["r"].mean() for s_ in CORE}
    return dict(n=len(r), m=float(r.mean()), t=float(g.mean() / (g.std(ddof=1) / np.sqrt(len(g)))), top=float(rs[:-k_].mean()),
                wr=float((r > 0).mean()), pos=sum(1 for s_ in CORE if (per[s_] or -1) > 0),
                per=" ".join(f"{s_}{(per[s_] or 0):+.2f}" for s_ in CORE))


def print_variants(df, names, ncfg):
    S = {(v, w_): vstat(df.filter((pl.col("v") == v) & (pl.col("win") == w_))) for v in range(ncfg) for w_ in ("DISC", "VAL", "EXT")}
    print("\n변형 | DISC 평균·t·승률 | VAL 평균·t·상위1%뺌·양수종목 | EXT 평균·t·상위1%뺌 | VAL 종목")
    for v in range(ncfg):
        d, a, e = S[(v, "DISC")], S[(v, "VAL")], S[(v, "EXT")]
        print(f"{names[v]:<18} | {d['m']:+.3f} t{d['t']:+.2f} {d['wr']:.0%} | {a['m']:+.3f} t{a['t']:+.2f} {a['top']:+.3f} {a['pos']}/4 | "
              f"{e['m']:+.3f} t{e['t']:+.2f} {e['top']:+.3f} | {a['per']}")
    return S


def judge(S, names, first):
    base = {w_: S[(0, w_)] for w_ in ("DISC", "VAL", "EXT")}
    cand = [v for v in range(first, len(names)) if S[(v, "DISC")]["m"] > base["DISC"]["m"]]
    if not cand:
        print("\n판정: DISC 에서 MB 를 넘는 변형 없음 → 불합격")
        return
    best = max(cand, key=lambda v: S[(v, "DISC")]["m"])
    a, e = S[(best, "VAL")], S[(best, "EXT")]
    ok = a["m"] > base["VAL"]["m"] and a["m"] > 0 and e["m"] > base["EXT"]["m"] and e["m"] > 0 and a["pos"] >= 3 and a["top"] >= base["VAL"]["top"]
    print(f"\nDISC 선택 = {names[best]} → 판정: {'✔ 합격' if ok else '✘ 확인 실패'}")


def sim11():
    ev = long_events_all()
    df = run_variants(ev, VCFG, "11차")
    df.write_parquet(os.path.join(OUT, "trades_avgdown.parquet"))
    judge(print_variants(df, VNAME, len(VCFG)), VNAME, 2)


# ---------------------------------------------------------------- 14차 사전 등록(2026-10-26, 정민님 "ㄱㄱㄱ" = 다음 지지에 물타기)
# 물타기 다리를 ATR 간격이 아니라 '바로 아래 지지'에 건다: 그 시각에 살아 있는 zone_v2 정적 레벨(피벗·매물대·전일/전주/전월·FVG) 중
#   터치 레벨 아래 0.25~2.0 ATR4H 안에서 가장 가까운 것 = x. 손절 = x − 0.25 ATR4H(그 지지까지 깨지면 논지 무효). x 없는 사건은 이 시험에서 뺀다.
# 변형(총위험 1R, 나머지 관리 = MB): L1 0.5/0.5 · L2 L1+정리(레벨 복귀 때 추가분 청산) · L3 0.6/0.4 · L4 L3+정리. 비교 = 같은 사건의 MB(손절 0.5 ATR4H).
# 합격 = DISC·VAL·EXT 세 창 모두 평균 > MB 이고 합계/낙폭 > MB · VAL 4종목 중 3개 이상 양수. 시행 N 누계 += 4.
LNAME = ("MB 기준", "L1 다음지지 5:5", "L2 5:5+정리", "L3 다음지지 6:4", "L4 6:4+정리")
LCFG = ((np.array([0.5, 0.5]), False), (np.array([0.5, 0.5]), True), (np.array([0.6, 0.4]), False), (np.array([0.6, 0.4]), True))


def levels_of(m1: pl.DataFrame, sym: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """zone_v2.build 와 같은 정적 레벨 목록 → (from_us, until_us, price)."""
    t, h, l, v = (m1[x].to_numpy() for x in ("t", "h", "l", "v"))
    bars_ = {u: ZV.resample(m1, u) for u in ("1h", "4h", "1d", "1w", "1mo")}
    oi_a, oi_v = ZV.Z.load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    P = {u: ZV.tf_panel(bars_[u], oi_a, oi_v) for u in bars_}
    SW = {u: ZV.swing_index(P[u], ZV.SWING_K[u]) for u in ("1h", "4h", "1d", "1w")}
    fine = ZV.daily_fine_hist(t, l, h, v, P["1d"]["close_t"])
    vp30, _ = ZV.profile_levels_v2(fine, bars_["1d"], 30, "vp30")
    vp90, _ = ZV.profile_levels_v2(fine, bars_["1d"], 90, "vp90")
    g1, g4 = ZV.fvg_list(P["1h"], 30 * 24), ZV.fvg_list(P["4h"], 90 * 6)
    lv = (vp30 + vp90 + ZV.pivots(P["1w"], SW["1w"], 365, "piv_w1") + ZV.pivots(P["1d"], SW["1d"], 90, "piv_d1")
          + ZV.pivots(P["4h"], SW["4h"], 30, "piv_4h") + ZV.period_hl(P["1d"], 1, "per_d") + ZV.period_hl(P["1w"], 7, "per_w")
          + ZV.period_hl(P["1mo"], 31, "per_m")
          + [(a_, b_, x, "fvg") for a_, b_, lo_, hi_, _ in g1 + g4 for x in (lo_, hi_)])
    a = np.array([r[0] for r in lv], np.int64); b = np.array([r[1] for r in lv], np.int64); p = np.array([r[2] for r in lv])
    return a, b, p


def next_support(lv, ts, p, a4):
    a, b, x = lv
    ok = (a <= ts) & (ts < b) & (x <= p - 0.25 * a4) & (x >= p - 2.0 * a4)
    return float(x[ok].max()) if ok.any() else None


def sim14():
    ev = long_events_all()
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            E.WARMUP_DAYS = 300 if wins[0] == "DISC" else EXT[sym][1]   # 레벨 이력용 예열(잠금·레이크 시작 안쪽)
            lv = levels_of(E.load_1m(sym), sym)
            evs = ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "grade", "win").rows()
            evs = [(ts, p, a4, gr, w_, next_support(lv, ts, p, a4)) for ts, p, a4, gr, w_ in evs]
            evs = [e for e in evs if e[5] is not None]
            for v in range(len(LNAME)):
                busy = 0
                for ts, p, a4, gr, w_, x in evs:
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    if v == 0:
                        offs, wts, stop_m, unl = np.array([0.0]), np.array([1.0]), 0.5, False
                    else:
                        wts, unl = LCFG[v - 1]; d_ = (p - x) / a4
                        offs, stop_m = np.array([0.0, d_]), d_ + 0.25
                    g, xi = manage_avg(mt, mh, ml, mc, j, p, a4, offs, wts, stop_m, False, unl, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(sym=sym, v=v, t=ts, grade=gr, win=w_, dist=(p - x) / a4, r=g))
        print("14차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_nextsup.parquet"))
    S = print_variants(df, LNAME, len(LNAME))
    rd = {}
    for v in range(len(LNAME)):
        for w_ in ("DISC", "VAL", "EXT"):
            c = np.concatenate([[0.0], np.cumsum(df.filter((pl.col("v") == v) & (pl.col("win") == w_)).sort("t")["r"].to_numpy())])
            dd = float(np.max(np.maximum.accumulate(c) - c)); rd[(v, w_)] = c[-1] / dd if dd > 0 else float("nan")
        print(f"{LNAME[v]:<14} 합계/낙폭 " + " ".join(f"{w_} {rd[(v, w_)]:.2f}" for w_ in ("DISC", "VAL", "EXT")))
    print("다음 지지 거리(ATR4H) 중앙:", round(float(df.filter(pl.col("v") == 1)["dist"].median()), 2))
    for v in range(1, len(LNAME)):
        ok = all(S[(v, w_)]["m"] > S[(0, w_)]["m"] and rd[(v, w_)] > rd[(0, w_)] for w_ in ("DISC", "VAL", "EXT")) and S[(v, "VAL")]["pos"] >= 3
        print(f"{LNAME[v]}: {'✔ 합격' if ok else '—'}")


# ---------------------------------------------------------------- 15차 사전 등록(2026-10-26, 정민님 "1" = 위험을 늘리는 물타기)
# 첫 진입 = MB 그대로(레벨 지정가, 손절 레벨 − 0.5 ATR4H, 위험 1R). 손절선은 하나로 고정(물타기해도 안 내림 — 무효화선 그대로).
# 추가(물타기)는 레벨 아래로 0.25 ATR4H 이상 밀린 뒤에만, 같은 손절선을 공유해 평단을 낮춘다. 추가 물량 위험은 1R 위에 얹힌다:
#   E1 바로: 레벨 − 0.25 지정가에 첫 진입과 같은 명목 → 최대 위험 1.5R
#   E2 확인: 레벨 − 0.25 닿은 뒤 15분 종가가 그 위(레벨 아래)로 되돌아오면 그 종가에 같은 명목 → ≤ 1.5R
#   E3 되찾기: 레벨 − 0.25 닿은 뒤 15분 종가가 레벨 위로 되찾으면 그 종가에 같은 명목 → ≈ 2R
#   E4 확인 2배: E2 를 명목 2배로 → ≤ 2R
#   E5 확인+정리: E2 + 가격이 레벨 + 0.5R 에 오면 추가분만 청산(원물량은 MB 관리)
# 나머지 관리 = MB(평단 + 1R 에서 1/3 익절 → 손절 평단 → 4H 스윙 추적 → 불타기 2회).
# 합격('물타기로 수익도 오름') = 세 창(DISC·VAL·EXT) 모두 ① 평균 R(첫 진입 1R 기준) > MB ② 합계/최대낙폭 > MB(낙폭 맞춰도 더 번다)
#   · VAL 4종목 중 3개 이상 양수. 시행 N 누계 += 5.
ENAME = ("MB 기준", "E1 바로 1.5R", "E2 확인 1.5R", "E3 되찾기 2R", "E4 확인 2배", "E5 확인+정리")
ECFG = ((0, 0.0, False), (0, 1.0, False), (1, 1.0, False), (2, 1.0, False), (1, 2.0, False), (1, 1.0, True))   # (방식, 명목 배수, 정리)


@njit(cache=True)
def manage_add(mt, mh, ml, mc, j, lvl, a4, trig, mult, unload, end, sw4, at4):
    """반환 (손익 R(첫 진입 위험 1 기준, 비용 포함), 마지막 인덱스, 추가 체결 여부)."""
    stop = lvl - 0.5 * a4; p1 = lvl - 0.25 * a4
    n0 = lvl / (lvl - stop); px1 = 0.0; n1 = 0.0; c1 = 0.0
    added = False; armed = False; alive1 = False
    sl = stop; part = False; w = 1.0; got = 0.0; cancel = mult == 0.0
    add_px = np.zeros(2); add_n = np.zeros(2); n_add = 0; last_ref = sw4[j]
    k = j
    while k < end:
        if not cancel and not added:
            if trig == 0:
                if ml[k] <= p1:
                    added = True; alive1 = True; px1 = p1; c1 = 0.0012; n1 = mult * n0
            else:
                if ml[k] <= p1:
                    armed = True
                close15 = (mt[k] + 60000000) % 900000000 == 0
                if armed and close15 and ml[k] > sl:
                    if (trig == 1 and mc[k] > p1 and mc[k] < lvl) or (trig == 2 and mc[k] >= lvl):
                        added = True; alive1 = True; px1 = mc[k]; c1 = 0.002; n1 = mult * n0
        nf = n0 + (n1 if alive1 else 0.0)
        avg = (n0 * lvl + (n1 * px1 if alive1 else 0.0)) / nf
        if ml[k] <= sl:
            g = got + w * n0 * ((sl - lvl) / lvl - 0.0012)
            if alive1:
                g += w * n1 * ((sl - px1) / px1 - c1)
            for q in range(n_add):
                g += add_n[q] * ((sl - add_px[q]) / add_px[q] - 0.002)
            return g, k, added
        if unload and alive1 and not part and mh[k] >= lvl + 0.5 * (lvl - stop):
            x = lvl + 0.5 * (lvl - stop)
            got += n1 * ((x - px1) / px1 - c1); alive1 = False; cancel = True
            k += 1
            continue
        tp = avg + (lvl - stop)
        if not part and mh[k] >= tp:
            got += (1.0 / 3.0) * n0 * ((tp - lvl) / lvl - 0.0004)
            if alive1:
                got += (1.0 / 3.0) * n1 * ((tp - px1) / px1 - c1 / 3.0)
            w = 2.0 / 3.0; part = True; cancel = True; sl = avg
        if part:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if n_add < 2 and sw4[k] > last_ref and sw4[k] > avg:
                last_ref = sw4[k]; add_px[n_add] = mc[k]; add_n[n_add] = 0.5 * w * nf; n_add += 1
        k += 1
    x = mc[end - 1]; g = got + w * n0 * ((x - lvl) / lvl - 0.0012)
    if alive1:
        g += w * n1 * ((x - px1) / px1 - c1)
    for q in range(n_add):
        g += add_n[q] * ((x - add_px[q]) / add_px[q] - 0.002)
    return g, end - 1, added


def sim15():
    ev = long_events_all()
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            evs = ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "grade", "win").rows()
            for v, (trig, mult, unl) in enumerate(ECFG):
                busy = 0
                for ts, p, a4, gr, w_ in evs:
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi, ad = manage_add(mt, mh, ml, mc, j, p, a4, trig, mult, unl, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(sym=sym, v=v, t=ts, grade=gr, win=w_, added=ad, r=g))
        print("15차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_addrisk.parquet"))
    S = print_variants(df, ENAME, len(ENAME))
    rd = {}
    for v in range(len(ENAME)):
        for w_ in ("DISC", "VAL", "EXT"):
            y = df.filter((pl.col("v") == v) & (pl.col("win") == w_)).sort("t")
            c = np.concatenate([[0.0], np.cumsum(y["r"].to_numpy())]); dd = float(np.max(np.maximum.accumulate(c) - c))
            rd[(v, w_)] = (c[-1], dd)
        print(f"{ENAME[v]:<12} 추가 체결 {df.filter(pl.col('v') == v)['added'].mean():.0%} | " + " | ".join(
            f"{w_} 합 {rd[(v, w_)][0]:+.0f}R 낙폭 {rd[(v, w_)][1]:.0f}R 비 {rd[(v, w_)][0] / rd[(v, w_)][1]:.2f}" for w_ in ("DISC", "VAL", "EXT")))
    ratio = lambda v, w_: rd[(v, w_)][0] / rd[(v, w_)][1]  # noqa: E731
    for v in range(1, len(ENAME)):
        ok = all(S[(v, w_)]["m"] > S[(0, w_)]["m"] and ratio(v, w_) > ratio(0, w_) for w_ in ("DISC", "VAL", "EXT")) and S[(v, "VAL")]["pos"] >= 3
        print(f"{ENAME[v]}: {'✔ 합격' if ok else '—'} (평균 우위 " + " ".join(f"{S[(v, w_)]['m'] - S[(0, w_)]['m']:+.3f}" for w_ in ("DISC", "VAL", "EXT"))
              + " · 비 우위 " + " ".join(f"{ratio(v, w_) - ratio(0, w_):+.2f}" for w_ in ("DISC", "VAL", "EXT")) + ")")


# ---------------------------------------------------------------- 16차 사전 등록(2026-10-26, 정민님 "물타기 있어야 해, 진입이 병신이든 물타기가 병신이든 둘 중 하나")
# 진단(물타기 지도 `depth_map.parquet`): 지지 터치 뒤 레벨 아래 d(0~1.0 ATR4H)까지 밀린 자리에서 사서 손절 0.5 ATR4H · 목표 레벨 + 0.5 ATR4H 를
#   걸면 깊이마다 기대값이 대부분 양수(세 창 d=0 +0.15 · +0.07 · +0.22R, d=0.75 +0.24 · +0.12 · +0.04R). 11~15차 물타기가 진 이유 = 다리가 손절 하나를
#   공유(첫 물량이 작아지거나 한 번 깨지면 다리 전부 손절). → 계단 분할: 다리마다 따로 손절·따로 목표.
# 첫 다리 = MB 그대로(레벨 지정가, 손절 −0.5, 1R). 물타기 다리 = 같은 사건에서 레벨 − d 지정가, 손절 그 아래 0.5 ATR4H(다리당 1R), 목표 고정,
#   최대 10일. 가격이 먼저 레벨 + 0.5 ATR4H 로 가 버리면 그 다리는 없음(물탈 일이 없었던 것).
#   G1 다리 −0.75 · 목표 레벨 + 0.5 ATR4H / G2 다리 −0.5 · −1.0 · 목표 레벨 + 0.5 / G3 G2 와 같고 목표 = 레벨(빨리 탈출)
# 합격 = 세 창 모두 ① 합계 R > MB ② 합계/최대낙폭 > MB · VAL 4종목 중 3개 이상 양수(사건 합계 기준). 시행 N 누계 += 3.
GNAME = ("MB 기준", "G1 −0.75 한 다리", "G2 −0.5·−1.0", "G3 −0.5·−1.0 레벨 탈출")
GCFG = ((), ((0.75, 0.5),), ((0.5, 0.5), (1.0, 0.5)), ((0.5, 0.0), (1.0, 0.0)))   # (깊이, 목표 = 레벨 + 이것 × ATR4H)


@njit(cache=True)
def ladder_leg(mt, mh, ml, mc, j, lvl, a4, d, tgt_m, end):
    """한 계단 다리: 반환 (R, 체결 여부). 위험 1R = 0.5 ATR4H. 지정가 왕복 0.12 %."""
    ent = lvl - d * a4; stp = ent - 0.5 * a4; tgt = lvl + tgt_m * a4; cost = 0.0012 * ent / (0.5 * a4)
    filled = False; arm_tgt = lvl + 0.5 * a4
    for k in range(j, end):
        if not filled:
            if ml[k] <= ent:
                filled = True
                if ml[k] <= stp:
                    return -1.0 - cost, True
                continue
            if mh[k] >= arm_tgt:
                return 0.0, False
        else:
            if ml[k] <= stp:
                return -1.0 - cost, True
            if mh[k] >= tgt:
                return (tgt - ent) / (0.5 * a4) - cost, True
    if filled:
        return (mc[end - 1] - ent) / (0.5 * a4) - cost, True
    return 0.0, False


def sim16():
    ev = long_events_all()
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            busy = 0
            for ts, p, a4, w_ in ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win").rows():
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                r0, xi, _ = manage_add(mt, mh, ml, mc, j, p, a4, 0, 0.0, False, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN       # 사건 직렬화 = 첫 다리(MB) 기준, 물타기 다리는 같은 사건 안에서만
                for v, legs in enumerate(GCFG):
                    tot, nf = r0, 0
                    for d, tm in legs:
                        g, f = ladder_leg(mt, mh, ml, mc, j, p, a4, d, tm, min(j + 10 * 1440, len(mt)))
                        tot += g; nf += f
                    rows.append(dict(sym=sym, v=v, t=ts, win=w_, legs=nf, r=tot))
        print("16차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_ladder_indep.parquet"))
    S = print_variants(df, GNAME, len(GNAME))
    rd = {}
    for v in range(len(GNAME)):
        for w_ in ("DISC", "VAL", "EXT"):
            y = df.filter((pl.col("v") == v) & (pl.col("win") == w_)).sort("t")
            c = np.concatenate([[0.0], np.cumsum(y["r"].to_numpy())]); rd[(v, w_)] = (c[-1], float(np.max(np.maximum.accumulate(c) - c)))
        print(f"{GNAME[v]:<16} 물타기 다리 체결/사건 {df.filter(pl.col('v') == v)['legs'].mean():.2f} | " + " | ".join(
            f"{w_} 합 {rd[(v, w_)][0]:+.0f}R 낙폭 {rd[(v, w_)][1]:.0f}R 비 {rd[(v, w_)][0] / rd[(v, w_)][1]:.2f}" for w_ in ("DISC", "VAL", "EXT")))
    for v in range(1, len(GNAME)):
        ok = all(rd[(v, w_)][0] > rd[(0, w_)][0] and rd[(v, w_)][0] / rd[(v, w_)][1] > rd[(0, w_)][0] / rd[(0, w_)][1] for w_ in ("DISC", "VAL", "EXT")) \
            and S[(v, "VAL")]["pos"] >= 3
        print(f"{GNAME[v]}: {'✔ 합격' if ok else '—'}")


# ---------------------------------------------------------------- 18차 사전 등록(2026-10-26, 정민님 "상승국면 판단은 뭔데, 하락 국면에도 지지선 롱, 하락하다 유효 지지 닿고
# 반전 증거 보이면 롱, 추세 전환 근거 지표·데이터, 추세 판단 정교하게")
# 사건 = 메이저 4종 지지 터치 롱 전부(국면 필터 없음), 창 DISC · VAL · EXT. 비교 기준 관리 = MB.
# A. 추세 판단 7종(BTC 4H·D1, 마감 봉만): T1 지금(4H EMA20>50 ∧ EMA20 상승 ∧ D1 종가>EMA50) · T2 다우 구조(4H 확정 스윙 고점·저점 둘 다 높아짐=상승, 둘 다 낮아짐=하락)
#    · T3 ADX/DMI(4H 14, ADX>20 에서 +DI/−DI) · T4 슈퍼트렌드(4H 10·3) · T5 D1 EMA200(종가 위 ∧ 20일 기울기 양) · T6 효율비(4H 20봉 ER>0.3 에서 방향)
#    · T7 다중 TF 일치(W1 종가>EMA20 · D1 종가>EMA50 · 4H EMA20>50 셋 다 같은 쪽). 상태 = 상승 / 횡보 / 하락.
#    좋은 판단법 = 세 창 모두 '상승 평균 R − 하락 평균 R' > 0, 그 차이의 DISC 값이 큰 것(VAL·EXT 확인). N += 7.
# B. 하락·횡보(T1 상승 아님) 지지 롱 — 반전 증거 10종(사건 시각 값, zone_v2 특성): RSI·MACD·CVD 다이버전스 1H·4H 깃발, 24h OI 감소(롱 청산),
#    펀딩 음수(숏 쏠림), 투매 거래량(climax24 ≥ DISC 상위 1/3), 1H 구조 돌파(bos_1h>0), 상위 트레이더 롱 비율 하위 1/3(ls_top_pct_side 낮음).
#    합격 = 증거 있음 묶음이 세 창 모두 평균 > 0 이고 없음 묶음보다 큼 · 창마다 n ≥ 30. N += 10.
# C. 하락·횡보 확인 진입(터치 뒤 24시간 안 첫 발화, 발화 종가 시장가 · 왕복 0.2 %): C1 5분 성격 전환(터치 뒤 확정 5분 스윙 고점 돌파)
#    · C2 15분 되찾기(레벨 아래 0.25 ATR4H 이상 쓸고 15분 종가가 레벨 위) · C3 1H 구조 돌파(터치 뒤 확정 1H 스윙 고점 돌파 1H 종가).
#    손절 = 터치 뒤 최저가 − 0.1 ATR4H(0.2~1.5 ATR4H 밖이면 거래 없음) · 관리 = MB(1R 1/3 · 본절 · 4H 추적 · 불타기).
#    합격 = 세 창 모두 평균 > 0 · VAL 3/4 종목 양수 · 창마다 n ≥ 60. N += 3.
TR_NAMES = ("T1 EMA(지금)", "T2 다우 구조", "T3 ADX/DMI", "T4 슈퍼트렌드", "T5 D1 EMA200", "T6 효율비", "T7 다중TF 일치")


def _ema(x, n):
    return E.ema(x, n)


def _bars_ohlc(m1, mins):
    step = mins * MIN
    b = (m1.with_columns((pl.col("t") // step * step).alias("bt")).group_by("bt", maintain_order=True)
         .agg(pl.col("o").first(), pl.col("h").max(), pl.col("l").min(), pl.col("c").last()).sort("bt"))
    return b["bt"].to_numpy() + step, b["o"].to_numpy(), b["h"].to_numpy(), b["l"].to_numpy(), b["c"].to_numpy()


def _wilder(x, n):
    out = np.full(len(x), np.nan); s = np.nan
    for i in range(len(x)):
        if np.isnan(x[i]):
            continue
        s = x[i] if np.isnan(s) else s + (x[i] - s) / n
        out[i] = s
    return out


def btc_trend_states():
    """{이름: (가능 시각 ct, 상태 +1/0/−1)} — BTC 2020-03~2025-09-11, 마감 봉만."""
    E.START, E.END, E.WARMUP_DAYS = "2020-07-01", "2025-09-11", 120
    m1 = E.load_1m("BTC")
    ct4, o4, h4, l4, c4 = _bars_ohlc(m1, 240); ctd, od, hd, ld, cd = _bars_ohlc(m1, 1440); ctw, _, _, _, cw = _bars_ohlc(m1, 10080)
    out = {}
    e20, e50 = _ema(c4, 20), _ema(c4, 50)
    up4 = (e20 > e50) & (e20 > np.concatenate([np.full(5, np.nan), e20[:-5]]))
    d50 = _ema(cd, 50); jd = np.clip(np.searchsorted(ctd, ct4, side="right") - 1, 0, None)
    d_up = cd[jd] > d50[jd]
    out[TR_NAMES[0]] = (ct4, np.where(up4 & d_up, 1, np.where(~up4 & ~d_up, -1, 0)))
    # T2 다우: 확정 스윙(좌우 3봉)
    K = 3; sh, sl_ = [], []
    for i in range(K, len(h4) - K):
        if h4[i] == h4[i - K:i + K + 1].max():
            sh.append((i + K, h4[i]))
        if l4[i] == l4[i - K:i + K + 1].min():
            sl_.append((i + K, l4[i]))
    st = np.zeros(len(c4), np.int8); a = b = 0; H, L_ = [], []
    for k in range(len(c4)):
        while a < len(sh) and sh[a][0] <= k:
            H.append(sh[a][1]); a += 1
        while b < len(sl_) and sl_[b][0] <= k:
            L_.append(sl_[b][1]); b += 1
        if len(H) >= 2 and len(L_) >= 2:
            if H[-1] > H[-2] and L_[-1] > L_[-2]:
                st[k] = 1
            elif H[-1] < H[-2] and L_[-1] < L_[-2]:
                st[k] = -1
    out[TR_NAMES[1]] = (ct4, st)
    # T3 ADX/DMI
    pc = np.concatenate([[c4[0]], c4[:-1]]); ph = np.concatenate([[h4[0]], h4[:-1]]); plo = np.concatenate([[l4[0]], l4[:-1]])
    tr = np.maximum(h4 - l4, np.maximum(abs(h4 - pc), abs(l4 - pc)))
    up_m, dn_m = h4 - ph, plo - l4
    pdm = np.where((up_m > dn_m) & (up_m > 0), up_m, 0.0); mdm = np.where((dn_m > up_m) & (dn_m > 0), dn_m, 0.0)
    atr = _wilder(tr, 14); pdi = 100 * _wilder(pdm, 14) / atr; mdi = 100 * _wilder(mdm, 14) / atr
    dx = 100 * abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12); adx = _wilder(dx, 14)
    out[TR_NAMES[2]] = (ct4, np.where(adx > 20, np.where(pdi > mdi, 1, -1), 0))
    # T4 슈퍼트렌드(10, 3)
    at10 = _wilder(tr, 10); mid = (h4 + l4) / 2; ub = mid + 3 * at10; lb = mid - 3 * at10
    fu, fl = ub.copy(), lb.copy(); dirn = np.ones(len(c4), np.int8)
    for i in range(1, len(c4)):
        fu[i] = ub[i] if (ub[i] < fu[i - 1] or c4[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lb[i] if (lb[i] > fl[i - 1] or c4[i - 1] < fl[i - 1]) else fl[i - 1]
        dirn[i] = 1 if c4[i] > fu[i - 1] else (-1 if c4[i] < fl[i - 1] else dirn[i - 1])
    out[TR_NAMES[3]] = (ct4, dirn)
    # T5 D1 EMA200
    d200 = _ema(cd, 200); sl20 = d200 - np.concatenate([np.full(20, np.nan), d200[:-20]])
    out[TR_NAMES[4]] = (ctd, np.where((cd > d200) & (sl20 > 0), 1, np.where((cd < d200) & (sl20 < 0), -1, 0)))
    # T6 효율비
    n = 20; ch = c4 - np.concatenate([np.full(n, np.nan), c4[:-n]])
    vol = pl.Series(np.abs(np.diff(c4, prepend=c4[0]))).rolling_sum(n).to_numpy()
    er = np.abs(ch) / np.maximum(vol, 1e-12)
    out[TR_NAMES[5]] = (ct4, np.where(er > 0.3, np.sign(ch), 0).astype(np.int8))
    # T7 다중 TF
    w20 = _ema(cw, 20); jw = np.clip(np.searchsorted(ctw, ct4, side="right") - 1, 0, None)
    s_w = np.sign(cw[jw] - w20[jw]); s_d = np.sign(cd[jd] - d50[jd]); s_4 = np.sign(e20 - e50)
    out[TR_NAMES[6]] = (ct4, np.where((s_w > 0) & (s_d > 0) & (s_4 > 0), 1, np.where((s_w < 0) & (s_d < 0) & (s_4 < 0), -1, 0)))
    return out


def state_at(st, ts):
    ct, s = st; q = np.searchsorted(ct, ts, side="right") - 1
    return int(s[q]) if q >= 0 else 0


EVID = ("rsi_divflag_1h", "rsi_divflag_4h", "macd_divflag_1h", "macd_divflag_4h", "cvd_divflag_1h", "cvd_divflag_4h")


def all_long_events():
    """국면 필터 없는 지지 롱 사건 전부 + 반전 증거 특성 — DISC·VAL(zone_v2) · EXT."""
    cols = ["sym", "t", "level", "atr", "climax24", "oi_chg24h", "fund_side", "bos_1h", "ls_top_pct_side", *EVID]
    a = load_events().filter((pl.col("side") == 1) & (pl.col("atr") > 0))
    a = a.with_columns(win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    b = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_ext_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    b = b.filter((pl.col("side") == 1) & (pl.col("t") < US(EXT_END)) & (pl.col("atr") > 0)).with_columns(win=pl.lit("EXT"))
    return pl.concat([a.select(cols + ["win"]), b.select(cols + ["win"])], how="diagonal_relaxed")


@njit(cache=True)
def confirm_entry(mt, mh, ml, mc, j, lvl, a4, kind, end24):
    """확인 진입: 반환 (발화 인덱스, 진입가, 손절가) 또는 (-1, 0, 0). kind 1 = 5분 성격 전환 · 2 = 15분 되찾기 · 3 = 1H 구조 돌파."""
    lo = ml[j]; swept = False
    span = 5 if kind == 1 else (15 if kind == 2 else 60)
    step = span * 60000000
    # 터치 뒤 봉을 모아 확정 스윙 고점(좌우 3봉) 추적
    nb = 0; bh = np.zeros(400); bend = np.zeros(400, np.int64); cur_h = -1.0; last_sw = -1.0
    k = j
    while k < end24 and k < len(mt):
        lo = min(lo, ml[k])
        if ml[k] <= lvl - 0.25 * a4:
            swept = True
        cur_h = max(cur_h, mh[k])
        if (mt[k] + 60000000) % step == 0:
            if nb < 400:
                bh[nb] = cur_h; bend[nb] = k; nb += 1
            cur_h = -1.0
            if kind != 2 and nb >= 7:
                i = nb - 4
                ok = True
                for q in range(i - 3, i + 4):
                    if bh[q] > bh[i]:
                        ok = False
                if ok:
                    last_sw = bh[i]
            close = mc[k]
            fire = False
            if kind == 2:
                fire = swept and close > lvl
            else:
                fire = last_sw > 0 and close > last_sw
            if fire:
                stp = lo - 0.1 * a4; d = close - stp
                if d >= 0.2 * a4 and d <= 1.5 * a4:
                    return k, close, stp
                return -1, 0.0, 0.0
        k += 1
    return -1, 0.0, 0.0


def sim18():
    ev = all_long_events()
    trs = btc_trend_states()
    ev = ev.with_columns(*[pl.Series(nm, [state_at(trs[nm], int(t)) for t in ev["t"].to_list()]) for nm in TR_NAMES])
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            x = ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t")
            recs = x.to_dicts()
            # MB 즉시(직렬화) — A·B
            busy = 0
            for e in recs:
                ts = int(e["t"])
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                g, xi, _ = manage_add(mt, mh, ml, mc, j, e["level"], e["atr"], 0, 0.0, False, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append({**e, "mode": "MB", "r": g})
            # C 확인 진입(T1 상승 아님만, 직렬화 각자)
            for kind, nm in ((1, "C1 5분 전환"), (2, "C2 15분 되찾기"), (3, "C3 1H 구조돌파")):
                busy = 0
                for e in recs:
                    ts = int(e["t"])
                    if ts < busy or e[TR_NAMES[0]] == 1:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    k, ent, stp = confirm_entry(mt, mh, ml, mc, j, e["level"], e["atr"], kind, min(j + 1440, len(mt)))
                    if k < 0 or k + 1 >= len(mt):
                        continue
                    risk = ent - stp
                    g, xi = manage_be_trail(mt, mh, ml, mc, k + 1, ent, risk, 1.0 / 3.0, cx["sw4"], cx["at4"], True, min(k + 1 + 30 * 1440, len(mt)))
                    busy = int(mt[xi]) + MIN
                    rows.append({**e, "mode": nm, "r": (g - 0.0008) / (risk / ent)})
        print("18차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_parquet(os.path.join(OUT, "trades_regime.parquet"))
    W = ("DISC", "VAL", "EXT")
    mb = df.filter(pl.col("mode") == "MB")
    m = lambda y: (y["r"].mean() if y.height else float("nan"))  # noqa: E731
    print("\nA. 추세 판단 — MB 지지 롱 평균 R(n) 상승 / 횡보 / 하락 · 상승−하락")
    gaps = {}
    for nm in TR_NAMES:
        parts = []
        gaps[nm] = []
        for w_ in W:
            y = mb.filter(pl.col("win") == w_)
            u, z, d_ = (y.filter(pl.col(nm) == s_) for s_ in (1, 0, -1))
            gaps[nm].append(m(u) - m(d_))
            parts.append(f"{w_} {m(u):+.2f}({u.height}) / {m(z):+.2f}({z.height}) / {m(d_):+.2f}({d_.height}) 차 {m(u) - m(d_):+.2f}")
        print(f"{nm:<14} " + " | ".join(parts))
    good = [nm for nm in TR_NAMES if all(g_ > 0 for g_ in gaps[nm])]
    best = max(good, key=lambda nm: gaps[nm][0]) if good else None
    print(f"세 창 모두 상승>하락: {good} · DISC 차 최대 = {best}")
    nu = mb.filter(pl.col(TR_NAMES[0]) != 1)
    q_cl = float(nu.filter(pl.col("win") == "DISC")["climax24"].quantile(2 / 3)); q_ls = float(nu.filter(pl.col("win") == "DISC")["ls_top_pct_side"].quantile(1 / 3))
    tests = {**{f: pl.col(f).fill_null(0) > 0 for f in EVID},
             "OI 24h 감소": pl.col("oi_chg24h").is_finite() & (pl.col("oi_chg24h") < 0) & (pl.col("oi_chg24h").abs() < 0.5),
             "펀딩 음수": pl.col("fund_side") < 0, "투매 거래량": pl.col("climax24") >= q_cl,
             "1H 구조 돌파": pl.col("bos_1h").fill_null(0) > 0, "상위 트레이더 롱 적음": pl.col("ls_top_pct_side") <= q_ls}
    print(f"\nB. 하락·횡보(T1 상승 아님) MB 즉시 기준: " + " | ".join(f"{w_} {m(nu.filter(pl.col('win') == w_)):+.3f}({nu.filter(pl.col('win') == w_).height})" for w_ in W))
    for nm, cond in tests.items():
        yes, no = nu.filter(cond), nu.filter(~cond.fill_null(False))
        ys = [yes.filter(pl.col("win") == w_) for w_ in W]; ns = [no.filter(pl.col("win") == w_) for w_ in W]
        ok = all(m(a_) > 0 and m(a_) > m(b_) and a_.height >= 30 for a_, b_ in zip(ys, ns))
        print(f"  {nm:<16} 있음 " + " ".join(f"{m(a_):+.2f}({a_.height})" for a_ in ys) + " | 없음 " + " ".join(f"{m(b_):+.2f}" for b_ in ns) + f" | {'✔' if ok else '—'}")
    print("\nC. 하락·횡보 확인 진입")
    for nm in ("C1 5분 전환", "C2 15분 되찾기", "C3 1H 구조돌파"):
        y = df.filter(pl.col("mode") == nm); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 and s_["n"] >= 60 for s_ in ss) and ss[1]["pos"] >= 3
        print(f"  {nm:<14} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승률{s_['wr']:.0%}" for w_, s_ in zip(W, ss)) + f" | VAL {ss[1]['per']} | {'✔' if ok else '—'}")


# ---------------------------------------------------------------- 19차 사전 등록(2026-10-26, 정민님 "다 해봐")
# B(먼저 끝냄, 거래 재사용): 상승 판단 조합 4종 → T1 ∧ 슈퍼트렌드만 세 창 모두 평균·합계/낙폭이 T1 단독보다 큼. N += 4.
# A. 하락 국면 숏(메이저 4종, 저항 쪽 사건 side = −1). MB 를 거꾸로: 레벨 지정가 숏, 손절 레벨 + 0.5 ATR4H(1R), 1R 에서 1/3 익절 → 본절 →
#    4H 확정 스윙 고점 + 0.1 ATR4H 로 추적 → 불타기(더 낮은 4H 고점 확정 때 0.5배, 2회), 최대 30일. 비용 = 지정가 왕복 0.12 %.
#    S1 저항 터치 전부 · S2 깨진 지지 되돌림(터치 전 7일 안 1분 종가가 레벨 + 0.5 ATR4H 위에 있었다 = 지지였다가 깨진 레벨).
#    국면 = T1 하락(BTC 4H EMA20<50 ∧ 일봉<EMA50 등 T1 상태 −1) · T1∧슈퍼트렌드 하락. 참고 = 상승 국면 숏.
#    합격 = 세 창 모두 평균 > 0 · VAL 3/4 종목 양수 · 창마다 n ≥ 60. N += 4.


@njit(cache=True)
def manage_short(mt, mh, ml, mc, j, lvl, a4, end, sh4, at4):
    """MB 거울: 반환 (R, 마지막 인덱스). 위험 1R = 0.5 ATR4H."""
    e = lvl; risk = 0.5 * a4; sl = e + risk; part = False; w = 1.0; got = 0.0
    add_px = np.zeros(2); n_add = 0; last_ref = sh4[j]; r_ = risk / e
    k = j
    while k < end:
        if mh[k] >= sl:
            g = got + w * ((e - sl) / e - 0.0012)
            for q in range(n_add):
                g += 0.5 * w * ((add_px[q] - sl) / add_px[q] - 0.002)
            return g / r_, k
        if not part and ml[k] <= e - risk:
            got += (1.0 / 3.0) * (risk / e - 0.0004); w = 2.0 / 3.0; part = True; sl = e
        if part:
            ns = sh4[k] + 0.1 * at4[k]
            if ns < sl and ns > mc[k]:
                sl = ns
            if n_add < 2 and sh4[k] < last_ref and sh4[k] < e:
                last_ref = sh4[k]; add_px[n_add] = mc[k]; n_add += 1
        k += 1
    x = mc[end - 1]; g = got + w * ((e - x) / e - 0.0012)
    for q in range(n_add):
        g += 0.5 * w * ((add_px[q] - x) / add_px[q] - 0.002)
    return g / r_, end - 1


def swing_high_4h(m1):
    """분 단위: 직전 확정 4H 스윙 고점(좌우 4봉)."""
    t = m1["t"].to_numpy(); step = 240 * MIN
    b = (m1.with_columns((pl.col("t") // step * step).alias("bt")).group_by("bt", maintain_order=True).agg(pl.col("h").max()).sort("bt"))
    h, ct = b["h"].to_numpy(), b["bt"].to_numpy() + step; K = 4; av, val = [], []
    for i in range(K, len(h) - K):
        if h[i] == h[i - K:i + K + 1].max() and h[i] > h[i - K:i].max():
            av.append(ct[i + K]); val.append(h[i])
    av, val = np.array(av, np.int64), np.array(val)
    q = np.searchsorted(av, t, side="right") - 1
    return np.where(q >= 0, val[np.clip(q, 0, None)], np.inf)


def sim19():
    a = load_events().filter((pl.col("side") == -1) & (pl.col("atr") > 0)).with_columns(
        win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    b = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_ext_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    b = b.filter((pl.col("side") == -1) & (pl.col("t") < US(EXT_END)) & (pl.col("atr") > 0)).with_columns(win=pl.lit("EXT"))
    ev = pl.concat([a.select("sym", "t", "level", "atr", "win"), b.select("sym", "t", "level", "atr", "win")])
    trs = btc_trend_states()
    ev = ev.with_columns(T1=pl.Series([state_at(trs[TR_NAMES[0]], int(t)) for t in ev["t"].to_list()]),
                         T4=pl.Series([state_at(trs[TR_NAMES[3]], int(t)) for t in ev["t"].to_list()]))
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            busy = 0
            for ts, p, a4, w_, s1, s4 in ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win", "T1", "T4").rows():
                if ts < busy:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2 or j < 7 * 1440:
                    continue
                flip = bool(mc[j - 7 * 1440:j].max() > p + 0.5 * a4)
                g, xi = manage_short(mt, mh, ml, mc, j, p, a4, min(j + 30 * 1440, len(mt)), sh4, cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(sym=sym, t=ts, win=w_, T1=s1, T4=s4, flip=flip, r=g))
        print("19차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_short.parquet"))
    W = ("DISC", "VAL", "EXT")
    groups = {"S1 저항 · T1 하락": (pl.col("T1") == -1), "S2 깨진지지 · T1 하락": (pl.col("T1") == -1) & pl.col("flip"),
              "S1 저항 · T1∧ST 하락": (pl.col("T1") == -1) & (pl.col("T4") == -1), "S2 깨진지지 · T1∧ST 하락": (pl.col("T1") == -1) & (pl.col("T4") == -1) & pl.col("flip"),
              "참고 S1 · 횡보": pl.col("T1") == 0, "참고 S1 · T1 상승": pl.col("T1") == 1, "참고 S2 · T1 상승": (pl.col("T1") == 1) & pl.col("flip")}
    for nm, c in groups.items():
        ss = [vstat(df.filter(c & (pl.col("win") == w_))) for w_ in W]
        ok = all(s_["m"] > 0 and s_["n"] >= 60 for s_ in ss) and ss[1]["pos"] >= 3
        print(f"{nm:<22} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승률{s_['wr']:.0%} 1%뺌{s_['top']:+.2f}" for w_, s_ in zip(W, ss))
              + f" | VAL {ss[1]['per']} | {'✔' if ok and not nm.startswith('참고') else ('—' if not nm.startswith('참고') else '')}")


# ---------------------------------------------------------------- 20차 사전 등록(2026-10-26, 정민님 "존나게 올랐는데 롱 들고 있으면 햇징으로 숏 넣는 식")
# 기준 = 엔진 명세 롱(T1 ∧ 슈퍼트렌드 상승 국면 · 지지 지정가 · MB). 1/3 익절 뒤(이익 구간)만, 1분 종가가 직전 마감 4H EMA20 + thr·ATR4H 이상이면(과열)
#   그 종가에 숏 헤지(명목 = hs × 남은 롱 명목, 불타기 포함, 시장가 왕복 0.2 %). 헤지 익절 = 발화 때 4H EMA20(눌림 자리) · 손절 = 발화가 + 1.0 ATR4H ·
#   롱이 끝나면 같이 정리 · 헤지는 거래당 최대 2번. 한 계좌·한 종목이면 헤지 = 일부 덜고 눌림에 다시 채우기와 같다(수수료·펀딩만 다름).
#   H1 thr 3 · hs 0.5 / H2 thr 2 · hs 0.5 / H3 thr 3 · hs 1.0 / H4 thr 4 · hs 0.5
# 합격 = 세 창 모두 합계 R > 헤지 없음 · 합계/낙폭 > 헤지 없음. 시행 N 누계 += 4.
HNAME = ("헤지 없음", "H1 과열3·0.5배", "H2 과열2·0.5배", "H3 과열3·1배", "H4 과열4·0.5배")
HCFG = ((0.0, 0.0), (3.0, 0.5), (2.0, 0.5), (3.0, 1.0), (4.0, 0.5))


@njit(cache=True)
def manage_mb_hedge(mt, mh, ml, mc, j, lvl, a4, end, sw4, at4, e4, thr, hs):
    """MB 롱 + 과열 숏 헤지. 반환 (R(첫 다리 위험 1), 마지막 인덱스, 헤지 횟수)."""
    stop = lvl - 0.5 * a4; n0 = lvl / (lvl - stop)
    sl = stop; part = False; w = 1.0; got = 0.0
    add_px = np.zeros(2); add_n = np.zeros(2); n_add = 0; last_ref = sw4[j]
    h_on = False; h_px = 0.0; h_n = 0.0; h_tp = 0.0; h_sl = 0.0; n_h = 0
    k = j
    while k < end:
        if h_on:                                   # 헤지 먼저 정산(같은 분이면 보수적으로 손절 우선)
            if mh[k] >= h_sl:
                got += h_n * ((h_px - h_sl) / h_px - 0.002); h_on = False
            elif ml[k] <= h_tp:
                got += h_n * ((h_px - h_tp) / h_px - 0.0012); h_on = False
        if ml[k] <= sl:
            g = got + w * n0 * ((sl - lvl) / lvl - 0.0012)
            for q in range(n_add):
                g += add_n[q] * ((sl - add_px[q]) / add_px[q] - 0.002)
            if h_on:
                g += h_n * ((h_px - sl) / h_px - 0.002)
            return g, k, n_h
        if not part and mh[k] >= lvl + (lvl - stop):
            got += (1.0 / 3.0) * n0 * ((lvl - stop) / lvl - 0.0004); w = 2.0 / 3.0; part = True; sl = lvl
        if part:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if n_add < 2 and sw4[k] > last_ref and sw4[k] > lvl:
                last_ref = sw4[k]; add_px[n_add] = mc[k]; add_n[n_add] = 0.5 * w * n0; n_add += 1
            if hs > 0 and not h_on and n_h < 2 and e4[k] == e4[k] and mc[k] >= e4[k] + thr * at4[k]:
                tot = w * n0
                for q in range(n_add):
                    tot += add_n[q]
                h_on = True; h_px = mc[k]; h_n = hs * tot; h_tp = e4[k]; h_sl = mc[k] + 1.0 * at4[k]; n_h += 1
        k += 1
    x = mc[end - 1]; g = got + w * n0 * ((x - lvl) / lvl - 0.0012)
    for q in range(n_add):
        g += add_n[q] * ((x - add_px[q]) / add_px[q] - 0.002)
    if h_on:
        g += h_n * ((h_px - x) / h_px - 0.002)
    return g, end - 1, n_h



@njit(cache=True)
def manage_mb_hedge_reb(mt, mh, ml, mc, j, lvl, a4, end, sw4, at4, e4, thr, hs, reb):
    """MB 롱 + 과열 숏 헤지 + 헤지 익절(눌림) 때 롱 불타기(명목 = reb × 헤지 명목, 지정가). 반환 (R, 마지막 인덱스, 헤지 횟수)."""
    stop = lvl - 0.5 * a4; n0 = lvl / (lvl - stop)
    sl = stop; part = False; w = 1.0; got = 0.0
    add_px = np.zeros(6); add_n = np.zeros(6); n_add = 0; n_pyr = 0; last_ref = sw4[j]
    h_on = False; h_px = 0.0; h_n = 0.0; h_tp = 0.0; h_sl = 0.0; n_h = 0
    k = j
    while k < end:
        if h_on:                                   # 헤지 먼저 정산(같은 분이면 보수적으로 손절 우선)
            if mh[k] >= h_sl:
                got += h_n * ((h_px - h_sl) / h_px - 0.002); h_on = False
            elif ml[k] <= h_tp:
                got += h_n * ((h_px - h_tp) / h_px - 0.0012); h_on = False
                if reb > 0 and h_tp > sl:
                    add_px[n_add] = h_tp; add_n[n_add] = reb * h_n; n_add += 1
        if ml[k] <= sl:
            g = got + w * n0 * ((sl - lvl) / lvl - 0.0012)
            for q in range(n_add):
                g += add_n[q] * ((sl - add_px[q]) / add_px[q] - 0.002)
            if h_on:
                g += h_n * ((h_px - sl) / h_px - 0.002)
            return g, k, n_h
        if not part and mh[k] >= lvl + (lvl - stop):
            got += (1.0 / 3.0) * n0 * ((lvl - stop) / lvl - 0.0004); w = 2.0 / 3.0; part = True; sl = lvl
        if part:
            ns = sw4[k] - 0.1 * at4[k]
            if ns > sl and ns < mc[k]:
                sl = ns
            if n_pyr < 2 and sw4[k] > last_ref and sw4[k] > lvl:
                last_ref = sw4[k]; add_px[n_add] = mc[k]; add_n[n_add] = 0.5 * w * n0; n_add += 1; n_pyr += 1
            if hs > 0 and not h_on and n_h < 2 and e4[k] == e4[k] and mc[k] >= e4[k] + thr * at4[k]:
                tot = w * n0
                for q in range(n_add):
                    tot += add_n[q]
                h_on = True; h_px = mc[k]; h_n = hs * tot; h_tp = e4[k]; h_sl = mc[k] + 1.0 * at4[k]; n_h += 1
        k += 1
    x = mc[end - 1]; g = got + w * n0 * ((x - lvl) / lvl - 0.0012)
    for q in range(n_add):
        g += add_n[q] * ((x - add_px[q]) / add_px[q] - 0.002)
    if h_on:
        g += h_n * ((h_px - x) / h_px - 0.002)
    return g, end - 1, n_h


def ema4_ffill(m1):
    """분마다 직전 마감 4H EMA20."""
    t = m1["t"].to_numpy(); b = bars(m1, 240); em = E.ema(b["c"], 20)
    q = np.searchsorted(b["ct"], t, side="right") - 1
    return np.where(q >= 0, em[np.clip(q, 0, None)], np.nan)


def sim20():
    trs = btc_trend_states()
    ev = all_long_events().select("sym", "t", "level", "atr", "win")
    ts_ = ev["t"].to_list()
    ev = ev.with_columns(T1=pl.Series([state_at(trs[TR_NAMES[0]], int(t)) for t in ts_]), T4=pl.Series([state_at(trs[TR_NAMES[3]], int(t)) for t in ts_]))
    ev = ev.filter((pl.col("T1") == 1) & (pl.col("T4") == 1))
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); e4 = ema4_ffill(m1)
            for v, (thr, hs) in enumerate(HCFG):
                busy = 0
                for ts, p, a4, w_ in ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win").rows():
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi, nh = manage_mb_hedge(mt, mh, ml, mc, j, p, a4, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"], e4, thr, hs)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(sym=sym, v=v, t=ts, win=w_, nh=nh, r=g))
        print("20차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_hedge.parquet"))
    S = print_variants(df, HNAME, len(HNAME))
    rd = {}
    for v in range(len(HNAME)):
        for w_ in ("DISC", "VAL", "EXT"):
            y = df.filter((pl.col("v") == v) & (pl.col("win") == w_)).sort("t")
            c = np.concatenate([[0.0], np.cumsum(y["r"].to_numpy())]); rd[(v, w_)] = (c[-1], float(np.max(np.maximum.accumulate(c) - c)))
        print(f"{HNAME[v]:<14} 헤지 발화/거래 {df.filter(pl.col('v') == v)['nh'].mean():.2f} | " + " | ".join(
            f"{w_} 합 {rd[(v, w_)][0]:+.0f}R 낙폭 {rd[(v, w_)][1]:.0f}R 비 {rd[(v, w_)][0] / rd[(v, w_)][1]:.2f}" for w_ in ("DISC", "VAL", "EXT")))
    for v in range(1, len(HNAME)):
        ok = all(rd[(v, w_)][0] > rd[(0, w_)][0] and rd[(v, w_)][0] / rd[(v, w_)][1] > rd[(0, w_)][0] / rd[(0, w_)][1] for w_ in ("DISC", "VAL", "EXT"))
        print(f"{HNAME[v]}: {'✔ 합격' if ok else '—'}")



# 21차 사전 등록(2026-10-26, 정민님 "존나 오를 때 끝에서 숏 치고 눌렸을 때 숏 익절하고 롱 불타기 — 롱 손실 막기")
# 20차 헤지에 더해: 헤지 익절(4H EMA20 눌림)에 닿으면 그 가격에 롱 불타기(명목 = 헤지 명목, 지정가 · 손절 = 롱 추적 손절 공유). 원래 불타기 2회는 그대로.
#   P1 과열 3 ATR · 헤지 0.5배 / P2 과열 2 ATR · 0.5배 / P3 과열 3 ATR · 1배. 합격 = 세 창 모두 합계 R · 합계/낙폭 > 헤지 없음. 시행 N 누계 += 3.
PNAME = ("헤지 없음", "P1 과열3·0.5배→불타기", "P2 과열2·0.5배→불타기", "P3 과열3·1배→불타기")
PCFG = ((0.0, 0.0), (3.0, 0.5), (2.0, 0.5), (3.0, 1.0))


def sim21():
    trs = btc_trend_states()
    ev = all_long_events().select("sym", "t", "level", "atr", "win")
    ts_ = ev["t"].to_list()
    ev = ev.with_columns(T1=pl.Series([state_at(trs[TR_NAMES[0]], int(t)) for t in ts_]), T4=pl.Series([state_at(trs[TR_NAMES[3]], int(t)) for t in ts_]))
    ev = ev.filter((pl.col("T1") == 1) & (pl.col("T4") == 1))
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); e4 = ema4_ffill(m1)
            for v, (thr, hs) in enumerate(PCFG):
                busy = 0
                for ts, p, a4, w_ in ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win").rows():
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi, nh = manage_mb_hedge_reb(mt, mh, ml, mc, j, p, a4, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"], e4, thr, hs, 1.0 if hs > 0 else 0.0)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(sym=sym, v=v, t=ts, win=w_, nh=nh, r=g))
        print("21차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_hedge_reb.parquet"))
    print_variants(df, PNAME, len(PNAME))
    rd = {}
    for v in range(len(PNAME)):
        for w_ in ("DISC", "VAL", "EXT"):
            y = df.filter((pl.col("v") == v) & (pl.col("win") == w_)).sort("t")
            c = np.concatenate([[0.0], np.cumsum(y["r"].to_numpy())]); rd[(v, w_)] = (c[-1], float(np.max(np.maximum.accumulate(c) - c)))
        print(f"{PNAME[v]:<20} 헤지/거래 {df.filter(pl.col('v') == v)['nh'].mean():.2f} | " + " | ".join(
            f"{w_} 합 {rd[(v, w_)][0]:+.0f}R 낙폭 {rd[(v, w_)][1]:.0f}R 비 {rd[(v, w_)][0] / rd[(v, w_)][1]:.2f}" for w_ in ("DISC", "VAL", "EXT")))
    for v in range(1, len(PNAME)):
        ok = all(rd[(v, w_)][0] > rd[(0, w_)][0] and rd[(v, w_)][0] / rd[(v, w_)][1] > rd[(0, w_)][0] / rd[(0, w_)][1] for w_ in ("DISC", "VAL", "EXT"))
        print(f"{PNAME[v]}: {'✔ 합격' if ok else '—'}")



# ---------------------------------------------------------------- 22차 사전 등록(2026-10-26, 정민님 "하락·횡보에서도 벌어야지, 횡보 때 더 쉬운 거 아니냐")
# 18·19차 결함: 하락·횡보에서도 상승장 관리(MB = 추세 끝까지 추적)를 썼다. 횡보는 박스 아래서 사고 중간·위에서 파는 고정 익절이 맞다.
# 박스 = 그 종목 직전 마감 4H 30봉(5일) 고가 H · 저가 L, 폭 3~15 ATR4H 일 때만. 사건 = zone_v2 지지(롱)·저항(숏) 터치, 레벨 지정가.
#   RS-중간: 지지 레벨이 박스 아래 1/3 → 롱, 저항이 위 1/3 → 숏, 익절 = 박스 중간 · 손절 = 레벨 ∓ 0.5 ATR4H · 익절까지 ≥ 1R 아니면 거래 없음 · 최대 3일
#   RS-끝: 같고 익절 = 반대쪽 끝에서 박스 10 % 안쪽.
#   횡보 정의 3: BTC T1 중립(상승도 하락도 아님) · BTC ADX(4H 14) ≤ 20 · 그 종목 ADX(4H 14) < 20.
# 하락(BTC T1 하락): DF-롱1R = 지지 롱 · 손절 −0.5 ATR4H · 익절 +1R 고정 · 최대 3일 / DF-숏2R = 저항 숏 · 손절 +0.5 · 익절 2R 고정 · 최대 5일.
# 비용 = 진입 지정가 · 익절 지정가 왕복 0.04 %+0.02 %, 손절 시장가 0.12 % (기존과 같은 근사: 손절 0.12 % · 익절 0.04 %).
# 합격(전략 × 국면 칸) = 세 창 모두 평균 > 0 · n ≥ 60 · VAL 4종목 중 3개 이상 양수. 직렬화 = 칸마다 따로(엔진과 같게). 시행 N 누계 += 8.
# 22b(첫 결과를 본 뒤 추가 — 승률 20~25 %: 0.5 ATR4H 손절이 박스 안 흔들림에 털림): RB-중간 = 손절을 박스 밖(롱 L − 0.25 ATR4H · 숏 H + 0.25),
#   익절 = 박스 중간, 손익비 ≥ 1 일 때만, 최대 5일. 횡보 정의 3개 같음. 합격 기준 같음. N += 3.


@njit(cache=True)
def manage_fixed(mh, ml, mc, j, e, stop, tp, side, end):
    """고정 손절·익절 한 번. 반환 (R, 마지막 인덱스). side +1 롱 · −1 숏."""
    risk = abs(e - stop) / e
    for k in range(j, end):
        if side > 0:
            if ml[k] <= stop:
                return (-risk - 0.0012) / risk, k
            if mh[k] >= tp:
                return ((tp - e) / e - 0.0004) / risk, k
        else:
            if mh[k] >= stop:
                return (-risk - 0.0012) / risk, k
            if ml[k] <= tp:
                return ((e - tp) / e - 0.0004) / risk, k
    x = mc[end - 1]
    return ((x - e) / e * side - 0.0012) / risk, end - 1


def box_and_adx(m1):
    """그 종목 4H: (마감 시각, 직전 30봉 고가, 저가, ADX14)."""
    ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
    hh = pl.Series(h4).rolling_max(30).to_numpy(); ll = pl.Series(l4).rolling_min(30).to_numpy()
    pc = np.concatenate([[c4[0]], c4[:-1]]); ph = np.concatenate([[h4[0]], h4[:-1]]); plo = np.concatenate([[l4[0]], l4[:-1]])
    tr = np.maximum(h4 - l4, np.maximum(abs(h4 - pc), abs(l4 - pc)))
    up_m, dn_m = h4 - ph, plo - l4
    pdm = np.where((up_m > dn_m) & (up_m > 0), up_m, 0.0); mdm = np.where((dn_m > up_m) & (dn_m > 0), dn_m, 0.0)
    atr = _wilder(tr, 14); pdi = 100 * _wilder(pdm, 14) / atr; mdi = 100 * _wilder(mdm, 14) / atr
    adx = _wilder(100 * abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12), 14)
    return ct, hh, ll, adx


def sim22():
    trs = btc_trend_states()
    lo = all_long_events().select("sym", "t", "level", "atr", "win").with_columns(side=pl.lit(1))
    a = load_events().filter((pl.col("side") == -1) & (pl.col("atr") > 0)).with_columns(
        win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    b = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_ext_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    b = b.filter((pl.col("side") == -1) & (pl.col("t") < US(EXT_END)) & (pl.col("atr") > 0)).with_columns(win=pl.lit("EXT"))
    sh = pl.concat([a.select("sym", "t", "level", "atr", "win"), b.select("sym", "t", "level", "atr", "win")]).with_columns(side=pl.lit(-1))
    ev = pl.concat([lo, sh.select(lo.columns)])
    ts_ = ev["t"].to_list()
    ev = ev.with_columns(T1=pl.Series([state_at(trs[TR_NAMES[0]], int(t)) for t in ts_]),
                         T3=pl.Series([state_at(trs[TR_NAMES[2]], int(t)) for t in ts_]))
    cells = ["RS-중간 · BTC T1 중립", "RS-중간 · BTC ADX≤20", "RS-중간 · 종목 ADX<20", "RS-끝 · BTC T1 중립", "RS-끝 · BTC ADX≤20",
             "RS-끝 · 종목 ADX<20", "DF-롱1R · BTC T1 하락", "DF-숏2R · BTC T1 하락",
             "RB-중간 · BTC T1 중립", "RB-중간 · BTC ADX≤20", "RB-중간 · 종목 ADX<20"]
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            bct, bh, bl, badx = box_and_adx(m1)
            recs = ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win", "side", "T1", "T3").rows()
            busy = {c: 0 for c in cells}
            for ts, p, a4, w_, sd, t1, t3 in recs:
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                q = int(np.searchsorted(bct, ts, side="right") - 1)
                H, Lo, ax = (bh[q], bl[q], badx[q]) if q >= 0 else (np.nan, np.nan, np.nan)
                wd = H - Lo
                box_ok = np.isfinite(wd) and 3 * a4 <= wd <= 15 * a4
                in_zone = box_ok and ((sd == 1 and p <= Lo + wd / 3) or (sd == -1 and p >= H - wd / 3))
                for c in cells:
                    if ts < busy[c]:
                        continue
                    if c.startswith("RB"):
                        reg = (t1 == 0) if "T1 중립" in c else ((t3 == 0) if "BTC ADX" in c else (np.isfinite(ax) and ax < 20))
                        if not (reg and in_zone):
                            continue
                        tp = Lo + wd / 2; stop = (Lo - 0.25 * a4) if sd == 1 else (H + 0.25 * a4)
                        if sd * (tp - p) < abs(p - stop) or abs(p - stop) < 0.2 * a4:
                            continue
                        g, xi = manage_fixed(mh, ml, mc, j, p, stop, tp, sd, min(j + 5 * 1440, len(mt)))
                    elif c.startswith("RS"):
                        reg = (t1 == 0) if "T1 중립" in c else ((t3 == 0) if "BTC ADX" in c else (np.isfinite(ax) and ax < 20))
                        if not (reg and in_zone):
                            continue
                        tp = (Lo + wd / 2) if "중간" in c else ((H - 0.1 * wd) if sd == 1 else (Lo + 0.1 * wd))
                        stop = p - sd * 0.5 * a4
                        if sd * (tp - p) < 0.5 * a4:
                            continue
                        g, xi = manage_fixed(mh, ml, mc, j, p, stop, tp, sd, min(j + 3 * 1440, len(mt)))
                    elif c.startswith("DF-롱"):
                        if not (t1 == -1 and sd == 1):
                            continue
                        g, xi = manage_fixed(mh, ml, mc, j, p, p - 0.5 * a4, p + 0.5 * a4, 1, min(j + 3 * 1440, len(mt)))
                    else:
                        if not (t1 == -1 and sd == -1):
                            continue
                        g, xi = manage_fixed(mh, ml, mc, j, p, p + 0.5 * a4, p - 1.0 * a4, -1, min(j + 5 * 1440, len(mt)))
                    busy[c] = int(mt[xi]) + MIN
                    rows.append(dict(cell=c, sym=sym, t=ts, win=w_, side=sd, r=g))
        print("22차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_range_down.parquet"))
    W = ("DISC", "VAL", "EXT")
    for c in cells:
        y = df.filter(pl.col("cell") == c); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 and s_["n"] >= 60 for s_ in ss) and ss[1]["pos"] >= 3
        sums = []
        for w_ in W:
            cc = np.concatenate([[0.0], np.cumsum(y.filter(pl.col("win") == w_).sort("t")["r"].to_numpy())])
            sums.append(f"{cc[-1]:+.0f}R/낙폭{np.max(np.maximum.accumulate(cc) - cc):.0f}")
        print(f"{c:<22} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%} {sm}" for w_, s_, sm in zip(W, ss, sums))
              + f" | VAL {ss[1]['per']} | {'✔ 합격' if ok else '—'}")
        for sd, nm in ((1, "롱"), (-1, "숏")):
            z = y.filter(pl.col("side") == sd)
            if z.height and c.startswith("R"):
                print(f"      {nm}: " + " ".join(f"{w_} {z.filter(pl.col('win') == w_)['r'].mean() or 0:+.3f}({z.filter(pl.col('win') == w_).height})" for w_ in W))




# ---------------------------------------------------------------- 22c 사전 등록(2026-10-26 — 22차를 본 뒤 추가: 상승 국면 밖 박스 아래 지지 터치는 78 % 가 깨진다)
# 승인 설계 4 시나리오 중 '지지 이탈(SX)' · '저항 돌파(RB)' 를 ATR4H 척도로. 터치 뒤 24시간 안 발화, 반대쪽으로 0.5 ATR4H 먼저 가면 취소.
#   SX: 지지 터치(롱 사건) 뒤 저가가 레벨 − 0.5 ATR4H 를 깨면 그 가격 숏(역지정가 · 왕복 0.2 %), 손절 = 레벨 + 0.25 ATR4H(되찾으면 무효, 0.75 ATR4H = 1R).
#       SX-2R = 2R 고정 익절 · 최대 5일 / SX-추적 = MB 거울(1R 1/3 · 본절 · 4H 확정 고점 + 0.1 ATR4H 추적 · 불타기 2회, 최대 30일).
#   BO: 저항 터치(숏 사건) 뒤 고가가 레벨 + 0.5 ATR4H 를 뚫으면 롱, 손절 = 레벨 − 0.25 ATR4H, MB 추적.
#   칸: SX-2R · SX-추적 × {BTC T1 하락, BTC T1 중립} · BO-추적 × {BTC T1 중립}. 합격 = 22차와 같음. 시행 N 누계 += 5.


@njit(cache=True)
def break_trade(mt, mh, ml, mc, j, lvl, a4, side, mode, end_arm, end, sw4, sh4, at4):
    """side −1 = 지지 이탈 숏 · +1 = 저항 돌파 롱. mode 0 = 2R 고정(5일) · 1 = MB 추적. 반환 (R, 마지막 인덱스, 발화 여부)."""
    trig = lvl + side * 0.5 * a4; cancel = lvl - side * 0.5 * a4
    k = j; fired = False
    while k < end_arm:
        if side < 0:
            if mh[k] >= cancel:
                return 0.0, k, False
            if ml[k] <= trig:
                fired = True; break
        else:
            if ml[k] <= cancel:
                return 0.0, k, False
            if mh[k] >= trig:
                fired = True; break
        k += 1
    if not fired:
        return 0.0, k - 1, False
    e = trig; stop = lvl - side * 0.25 * a4; risk = abs(e - stop); rr = risk / e
    if mode == 0:
        tp = e + side * 2.0 * risk; lim = min(k + 5 * 1440, end)
        for q in range(k, lim):
            if (side < 0 and mh[q] >= stop) or (side > 0 and ml[q] <= stop):
                return (-rr - 0.002) / rr, q, True
            if (side < 0 and ml[q] <= tp) or (side > 0 and mh[q] >= tp):
                return (2.0 * rr - 0.0012) / rr, q, True
        x = mc[lim - 1]
        return (side * (x - e) / e - 0.002) / rr, lim - 1, True
    sl = stop; part = False; w = 1.0; got = 0.0
    add_px = np.zeros(2); n_add = 0; last_ref = sh4[k] if side < 0 else sw4[k]
    q = k
    while q < end:
        if (side < 0 and mh[q] >= sl) or (side > 0 and ml[q] <= sl):
            g = got + w * (side * (sl - e) / e - 0.002)
            for z in range(n_add):
                g += 0.5 * w * (side * (sl - add_px[z]) / add_px[z] - 0.002)
            return g / rr, q, True
        if not part and ((side < 0 and ml[q] <= e - risk) or (side > 0 and mh[q] >= e + risk)):
            got += (1.0 / 3.0) * (rr - 0.0012); w = 2.0 / 3.0; part = True; sl = e
        if part:
            if side < 0:
                ns = sh4[q] + 0.1 * at4[q]
                if ns < sl and ns > mc[q]:
                    sl = ns
                if n_add < 2 and sh4[q] < last_ref and sh4[q] < e:
                    last_ref = sh4[q]; add_px[n_add] = mc[q]; n_add += 1
            else:
                ns = sw4[q] - 0.1 * at4[q]
                if ns > sl and ns < mc[q]:
                    sl = ns
                if n_add < 2 and sw4[q] > last_ref and sw4[q] > e:
                    last_ref = sw4[q]; add_px[n_add] = mc[q]; n_add += 1
        q += 1
    x = mc[end - 1]; g = got + w * (side * (x - e) / e - 0.002)
    for z in range(n_add):
        g += 0.5 * w * (side * (x - add_px[z]) / add_px[z] - 0.002)
    return g / rr, end - 1, True


def sim22c():
    trs = btc_trend_states()
    lo = all_long_events().select("sym", "t", "level", "atr", "win").with_columns(side=pl.lit(1))
    a = load_events().filter((pl.col("side") == -1) & (pl.col("atr") > 0)).with_columns(
        win=pl.when(pl.col("t") < WIN["DISC"][1]).then(pl.lit("DISC")).otherwise(pl.lit("VAL")))
    b = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_ext_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    b = b.filter((pl.col("side") == -1) & (pl.col("t") < US(EXT_END)) & (pl.col("atr") > 0)).with_columns(win=pl.lit("EXT"))
    sh = pl.concat([a.select("sym", "t", "level", "atr", "win"), b.select("sym", "t", "level", "atr", "win")]).with_columns(side=pl.lit(-1))
    ev = pl.concat([lo, sh.select(lo.columns)])
    ev = ev.with_columns(T1=pl.Series([state_at(trs[TR_NAMES[0]], int(t)) for t in ev["t"].to_list()]))
    cells = (("SX-2R · T1 하락", 1, -1, 0, -1), ("SX-추적 · T1 하락", 1, -1, 1, -1), ("SX-2R · T1 중립", 1, -1, 0, 0),
             ("SX-추적 · T1 중립", 1, -1, 1, 0), ("BO-추적 · T1 중립", -1, 1, 1, 0))   # (이름, 사건 쪽, 거래 방향, 관리, 국면)
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            recs = ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win", "side", "T1").rows()
            for nm, evside, side, mode, reg in cells:
                busy = 0
                for ts, p, a4, w_, sd, t1 in recs:
                    if ts < busy or sd != evside or t1 != reg:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi, f = break_trade(mt, mh, ml, mc, j, p, a4, side, mode, min(j + 1440, len(mt)), min(j + 31 * 1440, len(mt)), cx["sw4"], sh4, cx["at4"])
                    if not f:
                        continue
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(cell=nm, sym=sym, t=ts, win=w_, r=g))
        print("22c", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_breakdown.parquet"))
    W = ("DISC", "VAL", "EXT")
    for nm, *_ in cells:
        y = df.filter(pl.col("cell") == nm); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 and s_["n"] >= 60 for s_ in ss) and ss[1]["pos"] >= 3
        sums = []
        for w_ in W:
            cc = np.concatenate([[0.0], np.cumsum(y.filter(pl.col("win") == w_).sort("t")["r"].to_numpy())])
            sums.append(f"{cc[-1]:+.0f}R/낙폭{np.max(np.maximum.accumulate(cc) - cc):.0f}")
        print(f"{nm:<18} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%} {sm}" for w_, s_, sm in zip(W, ss, sums))
              + f" | VAL {ss[1]['per']} | {'✔ 합격' if ok else '—'}")




# ---------------------------------------------------------------- 23차 사전 등록(2026-10-26, 정민님 "박스 아래쪽 지지 좀 더 아래서 롱 치면 되겠네")
# 22·22c: 상승 국면 밖 박스 아래 1/3 지지 터치는 78 % 깨지지만, 깨진 뒤 이어가지 않고 되돌아온다 → 깨진 자리보다 더 아래에서 사서 복귀에 판다.
# 사건 = 박스(4H 30봉, 폭 3~15 ATR4H) 아래 1/3 의 지지 터치, 국면 = BTC T1 중립 / T1 하락.
# 진입 = 레벨 − d·ATR4H 지정가(d 0.5 · 1.0 · 1.5 · 2.0), 3일 안 · 체결 전에 레벨 + 0.5 ATR4H 로 튀면 취소(첫 실행은 '익절가에 먼저 가면 취소' + 같은 1분봉 체결·익절 동시 처리 결함 → 수정). 손절 = 진입 − s·ATR4H(s 0.5 · 1.0).
# 익절 = 레벨(깨진 지지 복귀) / 박스 중간. 최대 5일. 비용 = 손절 0.12 % · 익절 0.04 %.
# 합격(칸) = 세 창 모두 평균 > 0 · n ≥ 60 · VAL 4종목 중 3개 이상 양수. 칸 = 4 × 2 × 2 × 2 = 32, 칸마다 직렬화. 시행 N 누계 += 32.


@njit(cache=True)
def deep_long(mh, ml, mc, j, lvl, a4, d, s, tp, arm_end, end):
    """반환 (R, 마지막 인덱스, 체결 여부)."""
    ent = lvl - d * a4; stp = ent - s * a4; rr = (ent - stp) / ent; away = lvl + 0.5 * a4
    k = j; filled = False
    while k < arm_end:
        if ml[k] <= ent:
            filled = True; break
        if mh[k] >= away:                      # 체결 전에 레벨 위로 튀어 버림 = 물릴 일 없었음
            return 0.0, k, False
        k += 1
    if not filled:
        return 0.0, arm_end - 1, False
    if ml[k] <= stp:                           # 체결 1분봉 안에서는 손절만(고가·저가 순서를 모르므로 보수적으로)
        return (-rr - 0.0012) / rr, k, True
    lim = min(k + 5 * 1440, end)
    for q in range(k + 1, lim):
        if ml[q] <= stp:
            return (-rr - 0.0012) / rr, q, True
        if mh[q] >= tp:
            return ((tp - ent) / ent - 0.0004) / rr, q, True
    return ((mc[lim - 1] - ent) / ent - 0.0012) / rr, lim - 1, True


def sim23():
    trs = btc_trend_states()
    ev = all_long_events().select("sym", "t", "level", "atr", "win")
    ev = ev.with_columns(T1=pl.Series([state_at(trs[TR_NAMES[0]], int(t)) for t in ev["t"].to_list()])).filter(pl.col("T1") != 1)
    cells = [(reg, d, s, tpk) for reg in (0, -1) for d in (0.5, 1.0, 1.5, 2.0) for s in (0.5, 1.0) for tpk in ("레벨", "박스중간")]
    rows = []
    for sym in CORE:
        for wins, (st, en, wu) in ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 30)), (("EXT",), (EXT[sym][0], EXT_BARS_END, 30))):
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            bct, bh, bl, _ = box_and_adx(m1)
            recs = ev.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win", "T1").rows()
            busy = {c: 0 for c in cells}
            for ts, p, a4, w_, t1 in recs:
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                q = int(np.searchsorted(bct, ts, side="right") - 1)
                if q < 0:
                    continue
                H, Lo = bh[q], bl[q]; wd = H - Lo
                if not (np.isfinite(wd) and 3 * a4 <= wd <= 15 * a4 and p <= Lo + wd / 3):
                    continue
                for c in cells:
                    reg, d, s, tpk = c
                    if t1 != reg or ts < busy[c]:
                        continue
                    tp = p if tpk == "레벨" else Lo + wd / 2
                    g, xi, f = deep_long(mh, ml, mc, j, p, a4, d, s, tp, min(j + 3 * 1440, len(mt)), len(mt))
                    if not f:
                        continue
                    busy[c] = int(mt[xi]) + MIN
                    rows.append(dict(reg=reg, d=d, s=s, tp=tpk, sym=sym, t=ts, win=w_, r=g))
        print("23차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_deep_long.parquet"))
    W = ("DISC", "VAL", "EXT")
    print("국면 · 깊이 · 손절 · 익절 | DISC | VAL | EXT | VAL 종목 | 판정")
    for c in cells:
        reg, d, s, tpk = c
        y = df.filter((pl.col("reg") == reg) & (pl.col("d") == d) & (pl.col("s") == s) & (pl.col("tp") == tpk))
        ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 and s_["n"] >= 60 for s_ in ss) and ss[1]["pos"] >= 3
        print(f"{'중립' if reg == 0 else '하락'} d{d} s{s} {tpk:<4} | " + " | ".join(f"n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%}" for s_ in ss)
              + f" | {ss[1]['per']} | {'✔ 합격' if ok else '—'}")




# ---------------------------------------------------------------- 24차(2026-10-26, 정민님 "다 예전이잖아, 최근에도 봐야지") — 최근 창 확인(판정 아님)
# 최근 창 RECENT = 2026-05-15 ~ 2026-10-24(레이크 끝). 장부상 BURNED(이미 여러 번 쓰인 구간) — 잠금은 아니지만 깨끗한 표본 밖 검증도 아니다.
# 사건 = zone_v2.build 그대로(창만 RECENT, 레벨 예열 400일은 읽기만 — VAL-V3-01 은 평가 잠금이라 평가 창이 겹치지 않으면 읽기 허용).
# 확인 대상(숫자 동결, 새 선택 없음): 명세 롱(T1∧ST 상승 · MB) · 상위구간 물타기 다리(G1) · 상승 국면 밖 지지 롱 · 하락 국면 저항 숏. 30일 보유가 창 끝을 넘으면 마지막 종가로 평가.
RECENT = ("2026-05-15", "2026-10-25")


def build_recent():
    ZV.WINDOWS = {**ZV.WINDOWS, "DISC": (US(RECENT[0]), US(RECENT[1])), "GAP": (US(RECENT[1]), US(RECENT[1]))}
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    btc, gctx = ZV.btc_context(), ZV.global_context()
    for sym in CORE:
        df = ZV.build(sym, btc, gctx)
        df.write_parquet(os.path.join(OUT, f"events_recent_{sym}.parquet"))
        print(sym, df.height, flush=True)


def sim24():
    # 국면 상태(최근 창만 — 연구 창과 한 번에 읽으면 평가 창이 VAL-V3-01 과 겹친다)
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    m1b = E.load_1m("BTC"); E.START, E.END, E.WARMUP_DAYS = keep
    trs = trend_states_from(m1b)
    ev = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_recent_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    ev = ev.filter((pl.col("t") >= US(RECENT[0])) & (pl.col("atr") > 0))
    ev = ev.with_columns(T1=pl.Series([state_at(trs[TR_NAMES[0]], int(t)) for t in ev["t"].to_list()]),
                         T4=pl.Series([state_at(trs[TR_NAMES[3]], int(t)) for t in ev["t"].to_list()]),
                         hi=pl.any_horizontal([pl.col(f).cast(pl.Boolean) for f in HTF_FAM]))
    rows = []
    for sym in CORE:
        E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 30
        m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = minute_context(m1); sh4 = swing_high_4h(m1)
        recs = ev.filter(pl.col("sym") == sym).sort("t").select("t", "level", "atr", "side", "T1", "T4", "hi").rows()
        groups = (("명세 롱 T1∧ST 상승", 1, lambda a, b: a == 1 and b == 1), ("롱 상승 국면 밖", 1, lambda a, b: a != 1),
                  ("숏 T1 하락", -1, lambda a, b: a == -1))
        for nm, sd, cond in groups:
            busy = 0
            for ts, p, a4, side, t1, t4, hi in recs:
                if ts < busy or side != sd or not cond(t1, t4):
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                end = min(j + 30 * 1440, len(mt))
                if sd == 1:
                    g, xi, _ = manage_add(mt, mh, ml, mc, j, p, a4, 0, 0.0, False, end, cx["sw4"], cx["at4"])
                    if nm.startswith("명세") and hi:
                        g2, _ = ladder_leg(mt, mh, ml, mc, j, p, a4, 0.75, 0.5, min(j + 10 * 1440, len(mt)))
                        rows.append(dict(g="명세 물타기 다리(상위구간)", sym=sym, t=ts, r=g2))
                else:
                    g, xi = manage_short(mt, mh, ml, mc, j, p, a4, end, sh4, cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(g=nm, sym=sym, t=ts, r=g))
        print("24차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(month=pl.from_epoch("t", time_unit="us").dt.strftime("%Y-%m"))
    df.write_parquet(os.path.join(OUT, "trades_recent.parquet"))
    for nm in ("명세 롱 T1∧ST 상승", "명세 물타기 다리(상위구간)", "롱 상승 국면 밖", "숏 T1 하락"):
        y = df.filter(pl.col("g") == nm).sort("t")
        if y.height == 0:
            print(nm, "거래 없음"); continue
        s_ = vstat(y); c = np.concatenate([[0.0], np.cumsum(y["r"].to_numpy())])
        print(f"{nm:<20} n{s_['n']} 평균 {s_['m']:+.3f}R t{s_['t']:+.2f} 승률{s_['wr']:.0%} 합계 {c[-1]:+.1f}R 낙폭 {np.max(np.maximum.accumulate(c) - c):.1f}R | {s_['per']}")
        print("     월별 " + " ".join(f"{m}:{v:+.1f}R({k})" for m, v, k in y.group_by("month").agg(pl.col("r").sum(), pl.len()).sort("month").rows()))
    # 최근 창 국면 분포
    ct, st = trs[TR_NAMES[0]]; ok = ct >= US(RECENT[0])
    print("최근 창 BTC T1 국면 비율: 상승 %.0f%% · 횡보 %.0f%% · 하락 %.0f%%" % tuple(100 * np.mean(st[ok] == v) for v in (1, 0, -1)))


def trend_states_from(m1):
    """btc_trend_states 와 같은 계산을 주어진 BTC 1분봉에 — 최근 창용."""
    keep = E.load_1m
    E.load_1m = lambda sym: m1
    try:
        return btc_trend_states()
    finally:
        E.load_1m = keep




# ---------------------------------------------------------------- 25차 사전 등록(2026-10-26, 정민님 "횡보할 때 물량 모아간다던가 그런 게 아예 없잖아")
# 질문: 상승 국면 밖 횡보 박스 안에서 '누가 모으는지' 를 보면 박스가 어느 쪽으로 깨질지 미리 알 수 있나.
# 표본 = 메이저 4종 4H 마감 중 하루 1번(UTC 0시 마감), 조건: BTC T1 상승 아님 · 그 종목 박스(직전 4H 30봉) 폭 3~15 ATR4H · 종가가 박스 안.
# 결과 = 다음 30봉(5일) 안 박스를 먼저 깬 쪽(위 1 · 아래 0, 안 깨면 제외).
# 특성(박스 30봉 동안, 마감 봉까지만): A1 테이커 순매수 비율 Σ(2·매수−전체)/Σ전체 · A2 OI 변화율 · A3 평균 펀딩 · A4 거래량 마름(최근 10봉 ÷ 앞 20봉)
#   · A5 박스 안 위치((종가−L)/폭) · A6 아래꼬리 흡수(박스 아래 1/3 에서 마감한 1H 봉의 아래꼬리 ÷ 몸통 평균).
# 합격(특성) = DISC · VAL · EXT · RECENT 네 창 모두 같은 방향 AUC ≥ 0.55(또는 ≤ 0.45) · 창마다 n ≥ 100. 시행 N 누계 += 6.
ANAME = ("A1 테이커 순매수", "A2 OI 변화", "A3 펀딩", "A4 거래량 마름", "A5 박스 위치", "A6 아래꼬리 흡수")


def _auc(x, y):
    ok = np.isfinite(x)
    x, y = x[ok], y[ok]
    if len(x) < 30 or y.min() == y.max():
        return float("nan"), int(len(x))
    r = pl.Series(x).rank().to_numpy(); n1 = y.sum(); n0 = len(y) - n1
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)), int(len(x))


def accumulation_rows(sym, st, en, wu, trs, win, t_lo, t_hi, daily=True):
    E.START, E.END, E.WARMUP_DAYS = st, en, wu
    m1 = E.load_1m(sym)
    ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
    step = 240 * MIN
    vb = (m1.with_columns((pl.col("t") // step * step).alias("bt")).group_by("bt", maintain_order=True)
          .agg(pl.col("v").sum(), pl.col("tb").sum()).sort("bt"))
    v4, tb4 = vb["v"].to_numpy(), vb["tb"].to_numpy()
    c1t, o1, h1, l1, c1 = _bars_ohlc(m1, 60)
    pc = np.concatenate([[c4[0]], c4[:-1]])
    atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pc), abs(l4 - pc))), 14)
    oi_a, oi_v = ZV.Z.load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    fu_a, fu_v = ZV.Z.load_series(sym, "funding_1m", "funding_rate_e8", "funding_time")
    out = []
    for i in range(40, len(c4) - 31):
        if ct[i] < t_lo or ct[i] >= t_hi or (daily and (ct[i] // DAY * DAY) != ct[i]):
            continue
        if state_at(trs, int(ct[i])) == 1:
            continue
        H, L_ = h4[i - 29:i + 1].max(), l4[i - 29:i + 1].min(); wd = H - L_; a = atr[i]
        if not (a > 0 and 3 * a <= wd <= 15 * a and L_ < c4[i] < H):
            continue
        fh, fl = h4[i + 1:i + 31], l4[i + 1:i + 31]
        up = np.nonzero(fh > H)[0]; dn = np.nonzero(fl < L_)[0]
        if not len(up) and not len(dn):
            continue
        first_up = 1 if (len(up) and (not len(dn) or up[0] < dn[0])) else 0
        if len(up) and len(dn) and up[0] == dn[0]:
            continue                                         # 같은 봉에 양쪽 — 순서 모름
        vs = v4[i - 29:i + 1].sum()
        a1 = (2 * tb4[i - 29:i + 1].sum() - vs) / vs if vs > 0 else np.nan
        o_now = ZV.Z.asof_avail(oi_a, oi_v, np.array([ct[i]]))[0] if len(oi_a) else np.nan
        o_then = ZV.Z.asof_avail(oi_a, oi_v, np.array([ct[i - 29]]))[0] if len(oi_a) else np.nan
        a2 = o_now / o_then - 1 if (o_then and np.isfinite(o_then) and o_then > 0) else np.nan
        if len(fu_a):
            m = (fu_a > ct[i - 29]) & (fu_a <= ct[i]); a3 = float(np.mean(fu_v[m])) if m.any() else np.nan
        else:
            a3 = np.nan
        a4_ = v4[i - 9:i + 1].mean() / max(v4[i - 29:i - 9].mean(), 1e-12)
        a5 = (c4[i] - L_) / wd
        j0, j1 = np.searchsorted(c1t, ct[i - 29]), np.searchsorted(c1t, ct[i], side="right")
        hh, ll, oo, cc = h1[j0:j1], l1[j0:j1], o1[j0:j1], c1[j0:j1]
        low3 = cc <= L_ + wd / 3
        wick = (np.minimum(oo, cc) - ll)[low3]; body = np.abs(cc - oo)[low3]
        a6 = float(wick.mean() / max(body.mean(), 1e-12)) if low3.sum() >= 3 else np.nan
        out.append(dict(sym=sym, win=win, t=int(ct[i]), up=first_up, A1=a1, A2=a2, A3=a3, A4=a4_, A5=a5, A6=a6, H=float(H), L=float(L_), atr=float(a), c=float(c4[i])))
    return out


def sim25():
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    rows = []
    for sym in CORE:
        rows += accumulation_rows(sym, "2022-06-01", "2025-09-11", 60, trs, "DISC", WIN["DISC"][0], WIN["DISC"][1])
        rows += accumulation_rows(sym, "2022-06-01", "2025-09-11", 60, trs, "VAL", WIN["VAL"][0], WIN["VAL"][1])
        rows += accumulation_rows(sym, EXT[sym][0], EXT_BARS_END, EXT[sym][1], trs, "EXT", US(EXT[sym][0]), US(EXT_END))
        rows += accumulation_rows(sym, RECENT[0], RECENT[1], 60, trs_r, "RECENT", US(RECENT[0]), US(RECENT[1]) - 6 * DAY)
        print("25차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "accumulation.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    print("기저: 위로 먼저 깬 비율 " + " ".join(f"{w_} {df.filter(pl.col('win') == w_)['up'].mean():.0%}({df.filter(pl.col('win') == w_).height})" for w_ in W))
    for k, nm in enumerate(ANAME):
        col = f"A{k + 1}"; res = []
        for w_ in W:
            y = df.filter(pl.col("win") == w_)
            res.append(_auc(y[col].cast(pl.Float64).to_numpy(), y["up"].to_numpy()))
        aucs = [r_[0] for r_ in res]
        ok = all(r_[1] >= 100 for r_ in res) and (all(a_ >= 0.55 for a_ in aucs) or all(a_ <= 0.45 for a_ in aucs))
        print(f"{nm:<14} " + " | ".join(f"{w_} AUC {a_:.3f} (n{n_})" for w_, (a_, n_) in zip(W, res)) + f" | {'✔ 합격' if ok else '—'}")
        # 상위 1/3 vs 하위 1/3 위 돌파 비율
        tr_ = []
        for w_ in W:
            y = df.filter((pl.col("win") == w_) & pl.col(col).is_finite())
            if y.height < 30:
                tr_.append("-"); continue
            q1, q2 = y[col].quantile(1 / 3), y[col].quantile(2 / 3)
            tr_.append(f"{y.filter(pl.col(col) <= q1)['up'].mean():.0%}→{y.filter(pl.col(col) >= q2)['up'].mean():.0%}")
        print("      하위1/3→상위1/3 위 돌파 비율: " + " ".join(f"{w_} {s_}" for w_, s_ in zip(W, tr_)))




# ---------------------------------------------------------------- 26차 사전 등록(2026-10-26) — 25차 테이커 순매수(A1)를 매매로
# 25차: 박스 가운데 1/3 에서 A1 상위 1/3 → 위로 먼저 깸 46~60 %, 하위 1/3 → 아래로 먼저 깸 58~78 %(네 창 같은 방향, 박스 위치 통제 뒤에도 AUC 0.57~0.63).
# 표본 = 25차 표본(하루 1번 UTC 0시 4H 마감 · 상승 국면 밖 · 박스 안) 중 박스 가운데 1/3(A5 1/3~2/3). 기준선 = DISC 의 A1 1/3 · 2/3 분위(고정).
#   K1 롱(A1 ≥ 2/3 분위): 다음 1분 시가 진입(시장가) · 손절 L − 0.25 ATR4H · 익절 H · 최대 5일
#   K2 숏(A1 ≤ 1/3 분위): 손절 H + 0.25 ATR4H · 익절 L
#   K3 · K4 = K1 · K2 와 같고 익절 = 박스 끝 너머 폭 × 0.5.  비용 = 진입 시장가 0.05 % 추가(손절 0.12 % · 익절 0.04 % 위에).
# 합격 = 네 창(DISC · VAL · EXT · RECENT) 모두 평균 > 0 · n ≥ 60(RECENT ≥ 30) · VAL 4종목 중 3개 이상 양수. 종목당 한 포지션. 시행 N 누계 += 4.


def sim26(src="accumulation.parquet", dst="trades_accum.parquet"):
    acc = pl.read_parquet(os.path.join(OUT, src))
    if "H" not in acc.columns:
        sys.exit("accumulation.parquet 에 H·L 없음 — sim25 다시")
    disc = acc.filter(pl.col("win") == "DISC")
    q1, q2 = float(disc["A1"].quantile(1 / 3)), float(disc["A1"].quantile(2 / 3))
    print(f"A1 기준선(DISC 고정): 하위 ≤ {q1:+.4f} · 상위 ≥ {q2:+.4f}")
    acc = acc.filter((pl.col("A5") >= 1 / 3) & (pl.col("A5") < 2 / 3))
    cells = (("K1 롱 → 박스 위", 1, 0.0), ("K2 숏 → 박스 아래", -1, 0.0), ("K3 롱 → 위 + 폭/2", 1, 0.5), ("K4 숏 → 아래 − 폭/2", -1, 0.5))
    wins = {"DISC": ("2022-06-01", "2025-09-11", 30), "VAL": ("2022-06-01", "2025-09-11", 30), "RECENT": (RECENT[0], RECENT[1], 30)}
    rows = []
    for sym in CORE:
        loaded = {}
        for w_ in ("DISC", "VAL", "EXT", "RECENT"):
            st, en, wu = wins.get(w_, (EXT[sym][0], EXT_BARS_END, 30))
            key = (st, en)
            if key not in loaded:
                E.START, E.END, E.WARMUP_DAYS = st, en, wu
                m1 = E.load_1m(sym); loaded[key] = (m1["t"].to_numpy(), m1["o"].to_numpy(), m1["h"].to_numpy(), m1["l"].to_numpy(), m1["c"].to_numpy())
            mt, mo, mh, ml, mc = loaded[key]
            for nm, sd, ext in cells:
                busy = 0
                for ts, H, Lo, a4, a1 in acc.filter((pl.col("sym") == sym) & (pl.col("win") == w_)).sort("t").select("t", "H", "L", "atr", "A1").rows():
                    if ts < busy or not ((sd == 1 and a1 >= q2) or (sd == -1 and a1 <= q1)):
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    e = float(mo[j]); wd = H - Lo
                    stop = (Lo - 0.25 * a4) if sd == 1 else (H + 0.25 * a4)
                    tp = (H + ext * wd) if sd == 1 else (Lo - ext * wd)
                    if sd * (tp - e) <= 0 or sd * (e - stop) <= 0:
                        continue
                    g, xi = manage_fixed(mh, ml, mc, j + 1, e, stop, tp, sd, min(j + 1 + 5 * 1440, len(mt)))
                    g -= 0.0005 / (abs(e - stop) / e)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(cell=nm, sym=sym, win=w_, t=ts, r=g))
        print("26차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, dst))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for nm, *_ in cells:
        y = df.filter(pl.col("cell") == nm); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 for s_ in ss) and all(s_["n"] >= (30 if w_ == "RECENT" else 60) for w_, s_ in zip(W, ss)) and ss[1]["pos"] >= 3
        sums = [f"{y.filter(pl.col('win') == w_)['r'].sum():+.0f}R" for w_ in W]
        print(f"{nm:<16} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%} {sm}" for w_, s_, sm in zip(W, ss, sums))
              + f" | VAL {ss[1]['per']} | RECENT {ss[3]['per']} | {'✔ 합격' if ok else '—'}")




# 27차 사전 등록(2026-10-26 — 26차를 본 뒤): 26차 K1~K4 는 하루 1번 표본이라 거래가 적다(VAL K3 n 37 · RECENT n 26, 기준 미달).
# 같은 규칙을 4H 마감마다 표본으로(기준선은 이 표본의 DISC 1/3 · 2/3 분위로 다시 고정), 다른 것은 26차와 같다. 합격 기준 같음. 시행 N 누계 += 4.
def sim27():
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    rows = []
    for sym in CORE:
        rows += accumulation_rows(sym, "2022-06-01", "2025-09-11", 60, trs, "DISC", WIN["DISC"][0], WIN["DISC"][1], daily=False)
        rows += accumulation_rows(sym, "2022-06-01", "2025-09-11", 60, trs, "VAL", WIN["VAL"][0], WIN["VAL"][1], daily=False)
        rows += accumulation_rows(sym, EXT[sym][0], EXT_BARS_END, EXT[sym][1], trs, "EXT", US(EXT[sym][0]), US(EXT_END), daily=False)
        rows += accumulation_rows(sym, RECENT[0], RECENT[1], 60, trs_r, "RECENT", US(RECENT[0]), US(RECENT[1]) - 6 * DAY, daily=False)
        print("27차 표본", sym, len(rows), flush=True)
    pl.DataFrame(rows).write_parquet(os.path.join(OUT, "accumulation_4h.parquet"))
    sim26("accumulation_4h.parquet", "trades_accum_4h.parquet")




# ---------------------------------------------------------------- 28차 사전 등록(2026-10-26, 정민님 "ㄱㄱㄱ") — A1 을 손익비 좋은 박스 끝에서만
# 표본 = 27차 4H 표본(상승 국면 밖 · 박스 안). 기준선 = 그 DISC 의 A1 1/3 · 2/3 분위(27차와 같음).
#   롱 = 박스 아래 1/3(A5 < 1/3) ∧ A1 ≥ 2/3 분위, 손절 L − 0.25 ATR4H · 익절 E1 박스 중간 / E2 H / E3 H + 폭/2
#   숏 = 박스 위 1/3(A5 ≥ 2/3) ∧ A1 ≤ 1/3 분위, 손절 H + 0.25 ATR4H · 익절 중간 / L / L − 폭/2.  손절폭 < 0.2 ATR4H 면 거래 없음.
# 진입 = 다음 1분 시가(시장가), 최대 5일, 종목당 한 포지션. 합격 = 네 창 모두 평균 > 0 · n ≥ 60(RECENT ≥ 30) · VAL 3/4 양수. N += 6.
def sim28():
    acc = pl.read_parquet(os.path.join(OUT, "accumulation_4h.parquet"))
    disc = acc.filter(pl.col("win") == "DISC")
    q1, q2 = float(disc["A1"].quantile(1 / 3)), float(disc["A1"].quantile(2 / 3))
    cells = [(sd, k) for sd in (1, -1) for k in (0, 1, 2)]
    nm_ = lambda sd, k: f"{'롱 아래끝' if sd == 1 else '숏 위끝'} → {('중간', '반대끝', '반대끝+폭/2')[k]}"  # noqa: E731
    wins = {"DISC": ("2022-06-01", "2025-09-11", 30), "VAL": ("2022-06-01", "2025-09-11", 30), "RECENT": (RECENT[0], RECENT[1], 30)}
    rows = []
    for sym in CORE:
        loaded = {}
        for w_ in ("DISC", "VAL", "EXT", "RECENT"):
            st, en, wu = wins.get(w_, (EXT[sym][0], EXT_BARS_END, 30))
            if (st, en) not in loaded:
                E.START, E.END, E.WARMUP_DAYS = st, en, wu
                m1 = E.load_1m(sym); loaded[(st, en)] = (m1["t"].to_numpy(), m1["o"].to_numpy(), m1["h"].to_numpy(), m1["l"].to_numpy(), m1["c"].to_numpy())
            mt, mo, mh, ml, mc = loaded[(st, en)]
            recs = acc.filter((pl.col("sym") == sym) & (pl.col("win") == w_)).sort("t").select("t", "H", "L", "atr", "A1", "A5").rows()
            for sd, k in cells:
                busy = 0
                for ts, H, Lo, a4, a1, a5 in recs:
                    if ts < busy:
                        continue
                    if not ((sd == 1 and a5 < 1 / 3 and a1 >= q2) or (sd == -1 and a5 >= 2 / 3 and a1 <= q1)):
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    e = float(mo[j]); wd = H - Lo
                    stop = (Lo - 0.25 * a4) if sd == 1 else (H + 0.25 * a4)
                    tp = {0: Lo + wd / 2, 1: H if sd == 1 else Lo, 2: (H + wd / 2) if sd == 1 else (Lo - wd / 2)}[k]
                    if sd * (tp - e) <= 0 or sd * (e - stop) < 0.2 * a4:
                        continue
                    g, xi = manage_fixed(mh, ml, mc, j + 1, e, stop, tp, sd, min(j + 1 + 5 * 1440, len(mt)))
                    g -= 0.0005 / (abs(e - stop) / e)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(cell=nm_(sd, k), sym=sym, win=w_, t=ts, r=g))
        print("28차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_accum_edge.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for sd, k in cells:
        nm = nm_(sd, k); y = df.filter(pl.col("cell") == nm); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 for s_ in ss) and all(s_["n"] >= (30 if w_ == "RECENT" else 60) for w_, s_ in zip(W, ss)) and ss[1]["pos"] >= 3
        print(f"{nm:<16} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%} {y.filter(pl.col('win') == w_)['r'].sum():+.0f}R" for w_, s_ in zip(W, ss))
              + f" | VAL {ss[1]['per']} | {'✔ 합격' if ok else '—'}")




# ---------------------------------------------------------------- 29차 사전 등록(2026-10-26, 정민님 "계속 연구 진행해") — 상승 국면 밖 변동성 압축 → 돌파 추종(양방향)
# 근거: 방향은 못 맞히지만 '큰 움직임이 언제 오나' 는 AUC 0.68~0.72(session_20261025_direction_model). 방향은 가격이 고르게 하고 그쪽에 올라탄다.
# 표본 = 각 종목 4H 마감, BTC T1 상승 아님. 압축 = 볼린저 폭(20, 2σ)/중심이 직전 180봉(30일) 중 하위 20 % 이하.
# 상자 = 직전 12봉(2일) 고가·저가. 주문 = 위 + 0.1 ATR4H 역지정 롱 · 아래 − 0.1 ATR4H 역지정 숏(OCO), 3일 유효. 같은 1분봉에 양쪽 → 제외.
# 손절 S0 = 반대편 상자 끝 ∓ 0.1 ATR4H · S1 = 상자 중간. 청산 X0 = 2R 고정(5일) · X1 = MB 거울 추적(1R 1/3 · 본절 · 4H 스윙 추적 · 불타기 0.5 × 2, 30일).
# 필터 F0 = 없음 · F1 = A1(직전 30봉 테이커 순매수) 같은 방향만(롱 A1 ≥ DISC 2/3 분위 · 숏 ≤ 1/3 분위, 반대 방향 돌파는 취소).
# 체결 1분봉 안에선 손절만 확인. 비용 = 역지정 왕복 0.2 %(break_trade 와 같음). 합격 = 네 창 모두 평균 > 0 · n ≥ 60(RECENT ≥ 30) · VAL 3/4 양수. 칸 8, N += 8.


@njit(cache=True)
def squeeze_trade(mh, ml, mc, j, hi, lo, a4, stop_mode, mode, allow, arm_end, end, sw4, sh4, at4, max_add=2):
    """반환 (R, 마지막 인덱스, 발화 여부, 방향)."""
    up = hi + 0.1 * a4; dn = lo - 0.1 * a4
    k = j; side = 0
    while k < arm_end:
        u = mh[k] >= up; d = ml[k] <= dn
        if u and d:
            return 0.0, k, False, 0
        if u:
            if allow == -1:
                return 0.0, k, False, 0
            side = 1; break
        if d:
            if allow == 1:
                return 0.0, k, False, 0
            side = -1; break
        k += 1
    if side == 0:
        return 0.0, arm_end - 1, False, 0
    e = up if side > 0 else dn
    if stop_mode == 0:
        stop = (lo - 0.1 * a4) if side > 0 else (hi + 0.1 * a4)
    else:
        stop = (hi + lo) / 2
    risk = abs(e - stop); rr = risk / e
    if (side > 0 and ml[k] <= stop) or (side < 0 and mh[k] >= stop):      # 체결 1분봉: 손절만
        return (-rr - 0.002) / rr, k, True, side
    if mode == 0:
        tp = e + side * 2.0 * risk; lim = min(k + 5 * 1440, end)
        for q in range(k + 1, lim):
            if (side < 0 and mh[q] >= stop) or (side > 0 and ml[q] <= stop):
                return (-rr - 0.002) / rr, q, True, side
            if (side < 0 and ml[q] <= tp) or (side > 0 and mh[q] >= tp):
                return (2.0 * rr - 0.0012) / rr, q, True, side
        x = mc[lim - 1]
        return (side * (x - e) / e - 0.002) / rr, lim - 1, True, side
    sl = stop; part = False; w = 1.0; got = 0.0
    add_px = np.zeros(2); n_add = 0; last_ref = sh4[k] if side < 0 else sw4[k]
    lim = min(k + 30 * 1440, end)
    q = k + 1
    while q < lim:
        if (side < 0 and mh[q] >= sl) or (side > 0 and ml[q] <= sl):
            g = got + w * (side * (sl - e) / e - 0.002)
            for z in range(n_add):
                g += 0.5 * w * (side * (sl - add_px[z]) / add_px[z] - 0.002)
            return g / rr, q, True, side
        if not part and ((side < 0 and ml[q] <= e - risk) or (side > 0 and mh[q] >= e + risk)):
            got += (1.0 / 3.0) * (rr - 0.0012); w = 2.0 / 3.0; part = True; sl = e
        if part:
            if side < 0:
                ns = sh4[q] + 0.1 * at4[q]
                if ns < sl and ns > mc[q]:
                    sl = ns
                if n_add < max_add and sh4[q] < last_ref and sh4[q] < e:
                    last_ref = sh4[q]; add_px[n_add] = mc[q]; n_add += 1
            else:
                ns = sw4[q] - 0.1 * at4[q]
                if ns > sl and ns < mc[q]:
                    sl = ns
                if n_add < max_add and sw4[q] > last_ref and sw4[q] > e:
                    last_ref = sw4[q]; add_px[n_add] = mc[q]; n_add += 1
        q += 1
    x = mc[lim - 1]; g = got + w * (side * (x - e) / e - 0.002)
    for z in range(n_add):
        g += 0.5 * w * (side * (x - add_px[z]) / add_px[z] - 0.002)
    return g / rr, lim - 1, True, side


def squeeze_setups(m1):
    """4H 마감마다 (마감 시각, 압축 여부, 상자 고가, 저가, ATR4H, A1) — 모두 그 마감까지의 봉만."""
    ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
    step = 240 * MIN
    vb = (m1.with_columns((pl.col("t") // step * step).alias("bt")).group_by("bt", maintain_order=True)
          .agg(pl.col("v").sum(), pl.col("tb").sum()).sort("bt"))
    v30 = pl.Series(vb["v"].to_numpy()).rolling_sum(30).to_numpy(); tb30 = pl.Series(vb["tb"].to_numpy()).rolling_sum(30).to_numpy()
    a1 = (2 * tb30 - v30) / np.where(v30 > 0, v30, np.nan)
    pc = np.concatenate([[c4[0]], c4[:-1]])
    atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pc), abs(l4 - pc))), 14)
    s = pl.Series(c4)
    bw = 4 * s.rolling_std(20).to_numpy() / s.rolling_mean(20).to_numpy()
    rk = np.full(len(bw), np.nan)
    for i in range(200, len(bw)):
        rk[i] = np.mean(bw[i - 180:i] < bw[i])
    hh = pl.Series(h4).rolling_max(12).to_numpy(); ll = pl.Series(l4).rolling_min(12).to_numpy()
    return ct, rk <= 0.2, hh, ll, atr, a1


def sim29():
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    acc = pl.read_parquet(os.path.join(OUT, "accumulation_4h.parquet")).filter(pl.col("win") == "DISC")
    q1, q2 = float(acc["A1"].quantile(1 / 3)), float(acc["A1"].quantile(2 / 3))
    cells = [(sm, md, f) for sm in (0, 1) for md in (0, 1) for f in (0, 1)]
    nm_ = lambda c: f"손절{('반대끝', '중간')[c[0]]} · {('2R고정', '추적')[c[1]]} · {('필터없음', 'A1동조')[c[2]]}"  # noqa: E731
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs),
                 (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            ct, sq, hh, ll, atr, a1 = squeeze_setups(m1)
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            cand = []
            for i in range(len(ct)):
                w_ = next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None)
                if w_ is None or not sq[i] or not (atr[i] > 0) or state_at(tr_, int(ct[i])) == 1:
                    continue
                cand.append((int(ct[i]), w_, float(hh[i]), float(ll[i]), float(atr[i]), float(a1[i])))
            for c in cells:
                sm, md, f = c; busy = 0
                for ts, w_, H, Lo, a4, aa in cand:
                    if ts < busy:
                        continue
                    allow = 0
                    if f == 1:
                        if not np.isfinite(aa):
                            continue
                        allow = 1 if aa >= q2 else (-1 if aa <= q1 else 9)
                        if allow == 9:
                            continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi, fired, sd = squeeze_trade(mh, ml, mc, j, H, Lo, a4, sm, md, allow, min(j + 3 * 1440, len(mt)), len(mt),
                                                     cx["sw4"], sh4, cx["at4"])
                    busy = int(mt[xi]) + MIN
                    if fired:
                        rows.append(dict(cell=nm_(c), sym=sym, win=w_, t=ts, side=sd, r=g))
        print("29차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_squeeze.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for c in cells:
        nm = nm_(c); y = df.filter(pl.col("cell") == nm); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 for s_ in ss) and all(s_["n"] >= (30 if w_ == "RECENT" else 60) for w_, s_ in zip(W, ss)) and ss[1]["pos"] >= 3
        print(f"{nm:<22} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%} {y.filter(pl.col('win') == w_)['r'].sum():+.0f}R"
                                        for w_, s_ in zip(W, ss)) + f" | VAL {ss[1]['per']} | {'✔ 합격' if ok else '—'}")
        for sd in (1, -1):
            z = y.filter(pl.col("side") == sd)
            print("      " + ("롱 " if sd == 1 else "숏 ") + " ".join(
                f"{w_} n{z.filter(pl.col('win') == w_).height} {(z.filter(pl.col('win') == w_)['r'].mean() or 0):+.2f}" for w_ in W))



# ---------------------------------------------------------------- 29b(= sim30) 사전 등록(2026-10-26, 29차를 본 뒤) — 합격 칸 '손절 중간 · 추적 · 필터 없음' 의 이웃 안정성
# 29차 합격 칸은 t 0.4~1.05 · 상위 3건 빼면 세 창 음수 → 우연 의심. 진짜라면 설정을 조금 바꿔도 양수여야 한다.
# 이웃 = 압축 분위 {10, 20, 30 %} × 상자 길이 {8, 12, 18 봉} = 9칸(가운데가 29차 칸). 나머지 규칙 동일.
# 안정성 합격 = 9칸 중 ≥ 6칸이 네 창 중 ≥ 3창 양수 · 창별 9칸 평균의 중앙값 > 0(네 창 모두). 롱만 집계도 같은 기준으로 따로 보고. N += 9.


# 31차 사전 등록(2026-10-26, 정민님 "계속 연구해") = sim30("up"): 29b 와 같은 9칸을 BTC T1 상승 국면에서. 합격 기준 29b 와 같음. N += 9 → 532.
def sim30(reg="nonup", out_name="trades_squeeze_nb.parquet"):
    # reg = nonup(29b) · up(31차: BTC T1 상승 국면만, 다른 규칙 동일)
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    cells = [(pc, nb) for pc in (0.1, 0.2, 0.3) for nb in (8, 12, 18)]
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs),
                 (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
            pcl = np.concatenate([[c4[0]], c4[:-1]])
            atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
            s = pl.Series(c4); bw = 4 * s.rolling_std(20).to_numpy() / s.rolling_mean(20).to_numpy()
            rk = np.full(len(bw), np.nan)
            for i in range(200, len(bw)):
                rk[i] = np.mean(bw[i - 180:i] < bw[i])
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            wl = [next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None) for i in range(len(ct))]
            up_ok = np.array([(state_at(tr_, int(x)) != 1) == (reg == "nonup") for x in ct])
            for pc, nb in cells:
                hh = pl.Series(h4).rolling_max(nb).to_numpy(); ll = pl.Series(l4).rolling_min(nb).to_numpy()
                busy = 0
                for i in range(len(ct)):
                    if wl[i] is None or not (rk[i] <= pc) or not (atr[i] > 0) or not up_ok[i] or ct[i] < busy:
                        continue
                    j = int(np.searchsorted(mt, ct[i]))
                    if j >= len(mt) - 2:
                        continue
                    g, xi, fired, sd = squeeze_trade(mh, ml, mc, j, float(hh[i]), float(ll[i]), float(atr[i]), 1, 1, 0,
                                                     min(j + 3 * 1440, len(mt)), len(mt), cx["sw4"], sh4, cx["at4"])
                    busy = int(mt[xi]) + MIN
                    if fired:
                        rows.append(dict(pc=pc, nb=nb, sym=sym, win=wl[i], t=int(ct[i]), side=sd, r=g))
        print("29b", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, out_name))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for tag, flt in (("양방향", pl.lit(True)), ("롱만", pl.col("side") == 1), ("숏만", pl.col("side") == -1)):
        M = np.zeros((len(cells), 4)); good = 0
        print(f"[{tag}]")
        for a, (pc, nb) in enumerate(cells):
            y = df.filter((pl.col("pc") == pc) & (pl.col("nb") == nb) & flt)
            ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
            M[a] = [s_["m"] for s_ in ss]; good += int(sum(s_["m"] > 0 for s_ in ss) >= 3)
            print(f"  압축{int(pc * 100)}% 상자{nb:>2} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 3건제외{np.sort(y.filter(pl.col('win') == w_)['r'].to_numpy())[:-3].mean():+.3f}"
                                                         for w_, s_ in zip(W, ss)))
        med = np.median(M, axis=0)
        ok = good >= 6 and all(med > 0)
        print(f"  → ≥3창 양수 {good}/9 · 창별 중앙값 " + " ".join(f"{w_} {m_:+.3f}" for w_, m_ in zip(W, med)) + f" | {'✔ 안정' if ok else '— 불안정'}")



# ---------------------------------------------------------------- 32차 사전 등록(2026-10-26, 정민님 "계속 연구해") — 펀딩 극단 = 한쪽 과밀 → 반대 방향
# 사건 = 각 종목 펀딩 정산 시각(가능 시각 = funding_time), 그 값이 직전 90일 정산값 중 ≥ 95 분위(롱 과밀) → 숏 · ≤ 5 분위(숏 과밀) → 롱.
# 진입 = 정산 시각 1분봉 종가(시장가), 손절 = 진입 ∓ 1.0 ATR4H(직전 마감). 청산 X0 = 2R 고정(5일) · X1 = MB 추적(29차와 같은 관리, 30일).
# 국면 = 전체 / BTC T1 상승 아님. 칸 = 방향 2 × 청산 2 × 국면 2 = 8. 종목·칸마다 직렬화. 비용 왕복 0.2 %. 합격 기준 28차와 같음. N += 8 → 540.


@njit(cache=True)
def trend_manage(mh, ml, mc, k, e, stop, side, mode, end, sw4, sh4, at4):
    """k = 체결 분(그 분은 이미 지난 것으로 보고 다음 분부터). 반환 (R, 마지막 인덱스)."""
    risk = abs(e - stop); rr = risk / e
    if mode == 0:
        tp = e + side * 2.0 * risk; lim = min(k + 5 * 1440, end)
        for q in range(k + 1, lim):
            if (side < 0 and mh[q] >= stop) or (side > 0 and ml[q] <= stop):
                return (-rr - 0.002) / rr, q
            if (side < 0 and ml[q] <= tp) or (side > 0 and mh[q] >= tp):
                return (2.0 * rr - 0.0012) / rr, q
        x = mc[lim - 1]
        return (side * (x - e) / e - 0.002) / rr, lim - 1
    sl = stop; part = False; w = 1.0; got = 0.0
    add_px = np.zeros(2); n_add = 0; last_ref = sh4[k] if side < 0 else sw4[k]
    lim = min(k + 30 * 1440, end)
    q = k + 1
    while q < lim:
        if (side < 0 and mh[q] >= sl) or (side > 0 and ml[q] <= sl):
            g = got + w * (side * (sl - e) / e - 0.002)
            for z in range(n_add):
                g += 0.5 * w * (side * (sl - add_px[z]) / add_px[z] - 0.002)
            return g / rr, q
        if not part and ((side < 0 and ml[q] <= e - risk) or (side > 0 and mh[q] >= e + risk)):
            got += (1.0 / 3.0) * (rr - 0.0012); w = 2.0 / 3.0; part = True; sl = e
        if part:
            if side < 0:
                ns = sh4[q] + 0.1 * at4[q]
                if ns < sl and ns > mc[q]:
                    sl = ns
                if n_add < 2 and sh4[q] < last_ref and sh4[q] < e:
                    last_ref = sh4[q]; add_px[n_add] = mc[q]; n_add += 1
            else:
                ns = sw4[q] - 0.1 * at4[q]
                if ns > sl and ns < mc[q]:
                    sl = ns
                if n_add < 2 and sw4[q] > last_ref and sw4[q] > e:
                    last_ref = sw4[q]; add_px[n_add] = mc[q]; n_add += 1
        q += 1
    x = mc[lim - 1]; g = got + w * (side * (x - e) / e - 0.002)
    for z in range(n_add):
        g += 0.5 * w * (side * (x - add_px[z]) / add_px[z] - 0.002)
    return g / rr, lim - 1


def sim32():
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    fu_all = {s: ZV.Z.load_series(s, "funding_1m", "funding_rate_e8", "funding_time") for s in CORE}
    cells = [(sd, md, rg) for sd in (1, -1) for md in (0, 1) for rg in ("전체", "상승밖")]
    nm_ = lambda c: f"{'롱(숏과밀)' if c[0] == 1 else '숏(롱과밀)'} · {('2R고정', '추적')[c[1]]} · {c[2]}"  # noqa: E731
    rows = []
    for sym in CORE:
        fa, fv = fu_all[sym]
        fa, fv = np.asarray(fa, np.int64), np.asarray(fv, np.float64)
        print(sym, "펀딩", len(fa), (pl.from_epoch(pl.Series([fa.min(), fa.max()]), time_unit="us").to_list() if len(fa) else None), flush=True)
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs),
                 (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            ev = []
            for i in range(len(fa)):
                w_ = next((w for w in wins if bounds[w][0] <= fa[i] < bounds[w][1]), None)
                if w_ is None:
                    continue
                m = (fa >= fa[i] - 90 * DAY) & (fa < fa[i])
                if m.sum() < 200:
                    continue
                pr = float(np.mean(fv[m] < fv[i]))
                sd = 1 if pr <= 0.05 else (-1 if pr >= 0.95 else 0)
                if sd:
                    ev.append((int(fa[i]), w_, sd, state_at(tr_, int(fa[i]))))
            for c in cells:
                sd, md, rg = c; busy = 0
                for ts, w_, s_, t1 in ev:
                    if s_ != sd or ts < busy or (rg == "상승밖" and t1 == 1):
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2 or not (cx["at4"][j] > 0):
                        continue
                    e = float(mc[j]); stop = e - sd * float(cx["at4"][j])
                    g, xi = trend_manage(mh, ml, mc, j, e, stop, sd, md, len(mt), cx["sw4"], sh4, cx["at4"])
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(cell=nm_(c), sym=sym, win=w_, t=ts, r=g))
        print("32차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_funding.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for c in cells:
        nm = nm_(c); y = df.filter(pl.col("cell") == nm); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 for s_ in ss) and all(s_["n"] >= (30 if w_ == "RECENT" else 60) for w_, s_ in zip(W, ss)) and ss[1]["pos"] >= 3
        print(f"{nm:<20} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%}" for w_, s_ in zip(W, ss))
              + f" | VAL {ss[1]['per']} | {'✔ 합격' if ok else '—'}")



# ---------------------------------------------------------------- 33차(2026-10-26) — 엔진 후보 동시 보유 포트폴리오(판정 아님 · 규칙 새 선택 없음)
# 다리 A = 명세 롱(BTC T1∧ST 상승 · zone_v2 지지 지정가 · MB, 30일) · 다리 B = 압축 돌파 롱(29b 원 칸: 압축 20 % · 상자 12 · 손절 중간 · 추적, 국면 무관,
#   엔진은 롱만이라 아래 돌파가 먼저 나면 그 상자 취소). 다리마다 종목당 한 포지션, 두 다리는 같은 종목 동시 보유 허용.
# 계좌 = 진입 시점 자산 × f 를 1R 로(f 0.5 · 1 · 2 %), 청산 시 R × 그 금액 반영. 진입 순서대로 처리, 같은 시각은 청산 먼저.
# 보고 = 창별 최종 배수 · 연환산 · 최대 낙폭 · 동시 포지션 최대 · 명목 레버리지 최대(Σ 위험금 ÷ 손절폭 ÷ 자산).


def engine_trades():
    trs = btc_trend_states()
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))
    E.START, E.END, E.WARMUP_DAYS = keep
    lon = all_long_events().select("sym", "t", "level", "atr", "win")
    rc = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_recent_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    rc = rc.filter((pl.col("side") == 1) & (pl.col("t") >= US(RECENT[0])) & (pl.col("atr") > 0)).with_columns(win=pl.lit("RECENT")).select(lon.columns)
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs),
                 (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            # 다리 A
            src = rc if wins == ("RECENT",) else lon
            ev = src.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t")
            busy = 0
            for ts, p, a4, w_ in ev.select("t", "level", "atr", "win").rows():
                if ts < busy or state_at(tr_[TR_NAMES[0]], ts) != 1 or state_at(tr_[TR_NAMES[3]], ts) != 1:
                    continue
                j = int(np.searchsorted(mt, ts))
                if j >= len(mt) - 2:
                    continue
                g, xi, _ = manage_add(mt, mh, ml, mc, j, p, a4, 0, 0.0, False, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                busy = int(mt[xi]) + MIN
                rows.append(dict(leg="A 명세", sym=sym, win=w_, t=ts, tx=int(mt[xi]), stop_pct=0.5 * a4 / p, r=g))
            # 다리 B
            ct, sq, hh, ll, atr, _ = squeeze_setups(m1)
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            busy = 0
            for i in range(len(ct)):
                w_ = next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None)
                if w_ is None or not sq[i] or not (atr[i] > 0) or ct[i] < busy:
                    continue
                j = int(np.searchsorted(mt, ct[i]))
                if j >= len(mt) - 2:
                    continue
                H, Lo, a4 = float(hh[i]), float(ll[i]), float(atr[i])
                g, xi, fired, sd = squeeze_trade(mh, ml, mc, j, H, Lo, a4, 1, 1, 1, min(j + 3 * 1440, len(mt)), len(mt), cx["sw4"], sh4, cx["at4"])
                busy = int(mt[xi]) + MIN
                if fired:
                    e = H + 0.1 * a4
                    rows.append(dict(leg="B 압축", sym=sym, win=w_, t=int(ct[i]), tx=int(mt[xi]), stop_pct=(e - (H + Lo) / 2) / e, r=g))
        print("33차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_engine.parquet"))
    return df


def portfolio(y, f):
    """y = (t, tx, r, stop_pct) 정렬 전. 반환 dict."""
    ev = []
    for k, (t, tx, r, sp) in enumerate(y):
        tx = max(tx, t + 1)                           # 진입한 분에 바로 끝난 거래(같은 분 손절)도 손익 반영 — 진입 직후 청산으로
        ev.append((t, 1, k)); ev.append((tx, 0, k))
    ev.sort()
    eq = 1.0; peak = 1.0; mdd = 0.0; open_ = {}; mx_n = 0; mx_lev = 0.0
    for tm, kind, k in ev:
        t, tx, r, sp = y[k]
        if kind == 1:
            open_[k] = f * eq
            mx_n = max(mx_n, len(open_)); mx_lev = max(mx_lev, sum(v / y[q][3] for q, v in open_.items()) / eq)
        elif k in open_:
            eq += r * open_.pop(k); eq = max(eq, 1e-9)
            peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return dict(x=eq, mdd=mdd, n=mx_n, lev=mx_lev)


def sim33():
    p = os.path.join(OUT, "trades_engine.parquet")
    df = pl.read_parquet(p) if os.path.exists(p) else engine_trades()
    yrs = {"DISC": 17 / 12, "VAL": (WIN["VAL"][1] - WIN["VAL"][0]) / (365.25 * DAY), "RECENT": 5.3 / 12}
    for w_ in ("DISC", "VAL", "EXT", "RECENT"):
        for leg in ("A 명세", "B 압축", "A+B"):
            y = df.filter((pl.col("win") == w_) & (pl.lit(True) if leg == "A+B" else pl.col("leg") == leg))
            s_ = vstat(y)
            yr = yrs.get(w_) or ((y["t"].max() - y["t"].min()) / (365.25 * DAY))
            rs = y.select("t", "tx", "r", "stop_pct").rows()
            out = []
            for f in (0.005, 0.01, 0.02):
                q = portfolio(rs, f)
                out.append(f"f{f * 100:.1f}% ×{q['x']:.2f}(연{(q['x'] ** (1 / yr) - 1) * 100:+.0f}%) 낙폭{q['mdd']:.0%} 동시{q['n']} 레버{q['lev']:.1f}")
            print(f"{w_:<6} {leg:<6} n{s_['n']} {s_['m']:+.3f}R 합{y['r'].sum():+.0f}R | " + " | ".join(out))



# ---------------------------------------------------------------- 34차 사전 등록(2026-10-26) — 명세 롱(다리 A)의 횡보성 상승장 연속 손절 줄이기
# 33차: VAL +425R 중 2024-12 +368R · 2025-07 +163R, 나머지 달 합 ≈ −106R(월 50~90건, −1R 손절 47 %). 큰 달 밖의 출혈을 줄이는 규칙 4개를 각각 단독으로.
#   C0 기준(33차 다리 A) · C1 손절(r < 0) 청산 뒤 24시간 같은 종목 진입 금지 · C2 같은 종목 7일 안 손절 2회면 마지막 손절 뒤 7일까지 금지
#   · C3 BTC T6 효율비 상승(+1)도 요구 · C4 그 종목 자신의 T1(4H EMA20>50 상승 · 일봉 종가 > EMA50)도 상승 요구.
# 평가 = 창별 (가) 상위 2개월 뺀 합계 R (나) 33차 portfolio f 1 % 배수·낙폭. 합격 = 4창 중 ≥ 3창에서 (가) 개선 ∧ (나) 낙폭 감소·배수 ≥ 기준. N += 4 → 544.


def sim34():
    trs = btc_trend_states()
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))
    E.START, E.END, E.WARMUP_DAYS = keep
    lon = all_long_events().select("sym", "t", "level", "atr", "win")
    rc = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_recent_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    rc = rc.filter((pl.col("side") == 1) & (pl.col("t") >= US(RECENT[0])) & (pl.col("atr") > 0)).with_columns(win=pl.lit("RECENT")).select(lon.columns)
    VAR = ("C0 기준", "C1 손절 뒤 24h", "C2 7일 손절 2회", "C3 BTC 효율비", "C4 종목 자체 추세")
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 120), trs),
                 (("EXT",), (EXT[sym][0], EXT_BARS_END, max(EXT[sym][1], 120)), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 120), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            own = trend_states_from(m1)[TR_NAMES[0]]
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            src = rc if wins == ("RECENT",) else lon
            ev = src.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win").rows()
            for v, nm in enumerate(VAR):
                busy = 0; block = 0; losses = []
                for ts, p, a4, w_ in ev:
                    if ts < busy or ts < block or state_at(tr_[TR_NAMES[0]], ts) != 1 or state_at(tr_[TR_NAMES[3]], ts) != 1:
                        continue
                    if v == 3 and state_at(tr_[TR_NAMES[5]], ts) != 1:
                        continue
                    if v == 4 and state_at(own, ts) != 1:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi, _ = manage_add(mt, mh, ml, mc, j, p, a4, 0, 0.0, False, min(j + 30 * 1440, len(mt)), cx["sw4"], cx["at4"])
                    tx = int(mt[xi]); busy = tx + MIN
                    if g < 0:
                        if v == 1:
                            block = tx + DAY
                        if v == 2:
                            losses = [x for x in losses if x > tx - 7 * DAY] + [tx]
                            if len(losses) >= 2:
                                block = tx + 7 * DAY; losses = []
                    rows.append(dict(var=nm, sym=sym, win=w_, t=ts, tx=tx, stop_pct=0.5 * a4 / p, r=g))
        print("34차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows).with_columns(m=pl.from_epoch("tx", time_unit="us").dt.strftime("%Y-%m"))
    df.write_parquet(os.path.join(OUT, "trades_engine_a_filters.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    base = {}
    for nm in VAR:
        cells = []; wins_ok = 0
        for w_ in W:
            y = df.filter((pl.col("var") == nm) & (pl.col("win") == w_))
            mon = y.group_by("m").agg(pl.col("r").sum()).sort("r", descending=True)["r"].to_numpy()
            ex2 = float(mon[2:].sum()) if len(mon) > 2 else float("nan")
            q = portfolio(y.select("t", "tx", "r", "stop_pct").rows(), 0.01)
            if nm == VAR[0]:
                base[w_] = (ex2, q)
            else:
                b2, bq = base[w_]
                wins_ok += int(ex2 > b2 and q["mdd"] < bq["mdd"] and q["x"] >= bq["x"])
            cells.append(f"{w_} n{y.height} 합{y['r'].sum():+.0f}R 상위2달제외{ex2:+.0f}R ×{q['x']:.2f} 낙폭{q['mdd']:.0%}")
        tag = "" if nm == VAR[0] else (f" | 개선 {wins_ok}/4 " + ("✔ 합격" if wins_ok >= 3 else "—"))
        print(f"{nm:<12} " + " | ".join(cells) + tag)



# ---------------------------------------------------------------- 35차 사전 등록(2026-10-26, 독립 검토 지적) — 29b 가 흔들지 않은 축: 손절 위치 · 청산 방식 · 불타기
# 29b 와 같은 9 이웃(압축 10/20/30 % × 상자 8/12/18), 국면 = 상승 밖, 양방향 OCO 직렬화 그대로, 롱만 집계.
#   V1 손절 반대끝 + 추적(불타기 2) · V2 손절 중간 + 2R 고정 · V3 손절 중간 + 추적 불타기 0(진입분만).
# 판정 = 각 변형이 29b 안정 기준(9칸 중 ≥ 6칸 ≥ 3창 양수 · 창별 중앙값 > 0)을 통과하는지. V3 는 '진입 자체의 우위' 판정. N += 27 → 571.


def sim35(grid_pc=(0.1, 0.2, 0.3), out_name="trades_squeeze_axes.parquet", tag="35차"):
    # 36차(대조) = sim35((1.01,), …): 압축 조건 없이(모든 4H 마감) 같은 돌파·관리. 압축 칸이 대조를 ≥ 3창에서 이기면 '압축 = 진입 신호'. N += 9 → 580.
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    VARS = (("V1 반대끝·추적", 0, 1, 2), ("V2 중간·2R고정", 1, 0, 2), ("V3 중간·추적·불타기0", 1, 1, 0))
    grid = [(pc, nb) for pc in grid_pc for nb in (8, 12, 18)]
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs),
                 (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
            pcl = np.concatenate([[c4[0]], c4[:-1]])
            atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
            s = pl.Series(c4); bw = 4 * s.rolling_std(20).to_numpy() / s.rolling_mean(20).to_numpy()
            rk = np.full(len(bw), np.nan)
            for i in range(200, len(bw)):
                rk[i] = np.mean(bw[i - 180:i] < bw[i])
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            wl = [next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None) for i in range(len(ct))]
            ok_reg = np.array([state_at(tr_, int(x)) != 1 for x in ct])
            for vn, sm, md, mxa in VARS:
                for pc, nb in grid:
                    hh = pl.Series(h4).rolling_max(nb).to_numpy(); ll = pl.Series(l4).rolling_min(nb).to_numpy()
                    busy = 0
                    for i in range(len(ct)):
                        if wl[i] is None or not (rk[i] <= pc) or not (atr[i] > 0) or not ok_reg[i] or ct[i] < busy:
                            continue
                        j = int(np.searchsorted(mt, ct[i]))
                        if j >= len(mt) - 2:
                            continue
                        g, xi, fired, sd = squeeze_trade(mh, ml, mc, j, float(hh[i]), float(ll[i]), float(atr[i]), sm, md, 0,
                                                         min(j + 3 * 1440, len(mt)), len(mt), cx["sw4"], sh4, cx["at4"], mxa)
                        busy = int(mt[xi]) + MIN
                        if fired and sd == 1:
                            rows.append(dict(v=vn, pc=pc, nb=nb, sym=sym, win=wl[i], t=int(ct[i]), r=g))
        print(tag, sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, out_name))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for vn, *_ in VARS:
        M = np.zeros((len(grid), 4)); good = 0
        for a, (pc, nb) in enumerate(grid):
            y = df.filter((pl.col("v") == vn) & (pl.col("pc") == pc) & (pl.col("nb") == nb))
            ms = [y.filter(pl.col("win") == w_)["r"].mean() or 0.0 for w_ in W]
            M[a] = ms; good += int(sum(m_ > 0 for m_ in ms) >= 3)
        med = np.median(M, axis=0); nmed = [int(np.median([df.filter((pl.col("v") == vn) & (pl.col("pc") == pc) & (pl.col("nb") == nb) & (pl.col("win") == w_)).height for pc, nb in grid])) for w_ in W]
        print(f"{vn:<18} ≥3창 양수 {good}/9 · 창별 중앙값 " + " ".join(f"{w_} {m_:+.3f}(n~{n_})" for w_, m_, n_ in zip(W, med, nmed))
              + f" | {'✔ 안정' if good >= 6 and all(med > 0) else '— 불안정'}")
        print("      9칸 창별 평균: " + " / ".join(",".join(f"{x:+.2f}" for x in M[:, k]) for k in range(4)))



# ---------------------------------------------------------------- 37차 사전 등록(2026-10-26, 정민님 "ㄱㄱ") — 큰 추세를 더 길게 먹는 청산(두 다리 공통 관리 함수)
# 다리 A = 명세 롱 진입(BTC T1∧ST 상승 · zone_v2 지지 터치 분에 레벨 체결 · 손절 레벨 − 0.5 ATR4H).
# 다리 B = 돌파 롱(국면 무관 · 4H 마감마다 직전 12봉 상자 위 + 0.1 ATR4H 역지정 3일 · 아래 − 0.1 먼저 깨면 취소 · 손절 상자 중간). 36차 대조와 같은 진입.
# 청산 X0 기준(1R 1/3 익절 → 본절 → 4H 스윙 − 0.1 ATR4H 추적) · X1 익절 없음 + 1R 본절 + 4H 스윙 추적 · X2 익절·본절 없음, 1R 뒤 4H 스윙 추적만
#   · X3 X0 의 추적을 1H 스윙 − 0.1 ATR1H 로 · X4 익절 없음 + 1R 본절 + 진입 뒤 최고가 − 3 ATR4H(샹들리에) · X5 익절 없음 + 1R 본절 + 4H 종가 < EMA20 청산
#   · X6 X1 을 최대 90일(나머지는 30일). 불타기 없음. 체결 분엔 손절만. 비용: A 손절 0.12 % · 그 밖 0.04 % / B 왕복 0.2 % · 익절 0.12 %.
# 합격(변형) = 다리마다 X0 대비 4창 중 ≥ 3창에서 평균 R ↑ ∧ f 0.5 % 포트폴리오 배수 ↑. 칸 = 7 × 2 = 14, N += 14 → 594.


@njit(cache=True)
def arm_breakout(mh, ml, j, up, dn, arm_end):
    """반환 (체결 분, 상태 1 체결 · 0 만료 · −1 취소/같은 분 양쪽)."""
    for k in range(j, arm_end):
        u = mh[k] >= up; d = ml[k] <= dn
        if u and d:
            return k, -1
        if d:
            return k, -1
        if u:
            return k, 1
    return arm_end - 1, 0


@njit(cache=True)
def exit_long(mh, ml, mc, k, e, stop, xv, end, sw4, sw1, at4, at1, ema4c, c_loss, c_win):
    """k = 체결 분. 반환 (R, 마지막 인덱스)."""
    risk = e - stop; rr = risk / e
    if ml[k] <= stop:
        return (-rr - c_loss) / rr, k
    hold = 90 * 1440 if xv == 6 else 30 * 1440
    lim = min(k + hold, end)
    sl = stop; w = 1.0; got = 0.0; hit1 = False; hi = mh[k]
    for q in range(k + 1, lim):
        if ml[q] <= sl:
            return (got + w * ((sl - e) / e - (c_loss if sl < e else c_win))) / rr, q
        if mh[q] > hi:
            hi = mh[q]
        if not hit1 and mh[q] >= e + risk:
            hit1 = True
            if xv == 0 or xv == 3:
                got += (1.0 / 3.0) * (rr - c_win); w = 2.0 / 3.0
            if xv != 2:
                sl = max(sl, e)
        if hit1:
            if xv == 3:
                ns = sw1[q] - 0.1 * at1[q]
            elif xv == 4:
                ns = hi - 3.0 * at4[q]
            elif xv == 5:
                ns = -1.0
                if not np.isnan(ema4c[q]) and mc[q] < ema4c[q]:
                    return (got + w * ((mc[q] - e) / e - c_win)) / rr, q
            else:
                ns = sw4[q] - 0.1 * at4[q]
            if ns > sl and ns < mc[q]:
                sl = ns
    x = mc[lim - 1]
    return (got + w * ((x - e) / e - c_win)) / rr, lim - 1


def sim37():
    trs = btc_trend_states()
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))
    E.START, E.END, E.WARMUP_DAYS = keep
    lon = all_long_events().select("sym", "t", "level", "atr", "win")
    rc = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_recent_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    rc = rc.filter((pl.col("side") == 1) & (pl.col("t") >= US(RECENT[0])) & (pl.col("atr") > 0)).with_columns(win=pl.lit("RECENT")).select(lon.columns)
    XN = ("X0 기준", "X1 익절없음·본절", "X2 본절없음", "X3 1H추적", "X4 샹들리에3ATR", "X5 EMA20이탈", "X6 X1·90일")
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs),
                 (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            ctx = (cx["sw4"], cx["sw1"], cx["at4"], cx["at1"], cx["ema4c"])
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            src = rc if wins == ("RECENT",) else lon
            evA = [r_ for r_ in src.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win").rows()
                   if state_at(tr_[TR_NAMES[0]], r_[0]) == 1 and state_at(tr_[TR_NAMES[3]], r_[0]) == 1]
            ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
            pcl = np.concatenate([[c4[0]], c4[:-1]])
            atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
            hh = pl.Series(h4).rolling_max(12).to_numpy(); ll = pl.Series(l4).rolling_min(12).to_numpy()
            evB = []
            for i in range(len(ct)):
                w_ = next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None)
                if w_ is not None and atr[i] > 0 and np.isfinite(hh[i]):
                    evB.append((int(ct[i]), float(hh[i]), float(ll[i]), float(atr[i]), w_))
            for xv, xn in enumerate(XN):
                busy = 0
                for ts, p, a4, w_ in evA:
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi = exit_long(mh, ml, mc, j, p, p - 0.5 * a4, xv, len(mt), *ctx, 0.0012, 0.0004)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(leg="A", x=xn, sym=sym, win=w_, t=ts, tx=max(int(mt[xi]), ts + 1), stop_pct=0.5 * a4 / p, r=g))
                busy = 0
                for ts, H, Lo, a4, w_ in evB:
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    up = H + 0.1 * a4
                    k, stt = arm_breakout(mh, ml, j, up, Lo - 0.1 * a4, min(j + 3 * 1440, len(mt)))
                    if stt != 1:
                        busy = int(mt[k]) + MIN
                        continue
                    stop = (H + Lo) / 2
                    g, xi = exit_long(mh, ml, mc, k, up, stop, xv, len(mt), *ctx, 0.002, 0.0012)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(leg="B", x=xn, sym=sym, win=w_, t=int(mt[k]), tx=max(int(mt[xi]), int(mt[k]) + 1), stop_pct=(up - stop) / up, r=g))
        print("37차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_exit_variants.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for leg in ("A", "B"):
        print(f"[다리 {leg}]")
        base = None
        for xn in XN:
            ms, xs, cells = [], [], []
            for w_ in W:
                y = df.filter((pl.col("leg") == leg) & (pl.col("x") == xn) & (pl.col("win") == w_))
                s_ = vstat(y); q = portfolio(y.select("t", "tx", "r", "stop_pct").rows(), 0.005)
                r_ = np.sort(y["r"].to_numpy())
                ms.append(s_["m"]); xs.append(q["x"])
                cells.append(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 3건제외{r_[:-3].mean():+.2f} ×{q['x']:.2f} 낙폭{q['mdd']:.0%}")
            if base is None:
                base = (ms, xs); tag = ""
            else:
                k_ = sum(1 for a, b, c, d in zip(ms, base[0], xs, base[1]) if a > b and c > d)
                tag = f" | 개선 {k_}/4 {'✔' if k_ >= 3 else '—'}"
            print(f"  {xn:<14} " + " | ".join(cells) + tag)



# ---------------------------------------------------------------- 38차 사전 등록(2026-10-26, 정민님 "계속 가자") — 돌파 롱(다리 B) 진입 품질
# 공통 = 국면 무관 · 손절 상자 중간 · 청산 X1(익절 없음 · 1R 본절 · 4H 스윙 추적 30일) · 불타기 없음 · 종목당 한 포지션.
#   즉시(I) = 4H 마감마다 직전 n봉 상자 위 + 0.1 ATR4H 역지정 3일, 아래 − 0.1 먼저면 취소(37차 B 와 같음).
#   종가 확인(C) = 4H 종가가 직전 n봉(그 봉 제외) 상자 위 + 0.1 ATR4H 를 처음 넘은 봉 → 다음 1분 시가 진입, 손절 그 상자 중간.
#   n ∈ {6, 12, 24, 48} × {I, C} = 8칸. 끝물 차단(I · n 12): 진입가가 직전 30봉 저점 + 6 / 8 ATR4H 넘으면 거르기 = 2칸(근거: terdien_v2_early ≥ 8 ATR 진입 0 근처·손실).
# 판정 = 37차 B(I · n 12) 대비 4창 중 ≥ 3창 평균 R ↑ ∧ f 1 % 포트폴리오 배수 ↑. 별도로 각 칸 절대 기준(네 창 평균 > 0 · n ≥ 60 · RECENT ≥ 30). N += 10 → 604.


def sim38():
    CELLS = [("I", n, 0.0) for n in (6, 12, 24, 48)] + [("C", n, 0.0) for n in (6, 12, 24, 48)] + [("I", 12, 6.0), ("I", 12, 8.0)]
    nm_ = lambda c: f"{'즉시' if c[0] == 'I' else '종가확인'} 상자{c[1]}" + (f" 끝물<{c[2]:.0f}ATR" if c[2] else "")  # noqa: E731
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60)), (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1])),
                 (("RECENT",), (RECENT[0], RECENT[1], 60)))
        for wins, (st, en, wu) in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
            cx = minute_context(m1); ctx = (cx["sw4"], cx["sw1"], cx["at4"], cx["at1"], cx["ema4c"])
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
            pcl = np.concatenate([[c4[0]], c4[:-1]])
            atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
            lo30 = pl.Series(l4).rolling_min(30).to_numpy()
            wl = [next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None) for i in range(len(ct))]
            for c in CELLS:
                kind, n, ext = c
                hh = pl.Series(h4).rolling_max(n).to_numpy(); ll = pl.Series(l4).rolling_min(n).to_numpy()
                busy = 0
                for i in range(n + 1, len(ct)):
                    if wl[i] is None or not (atr[i] > 0) or ct[i] < busy:
                        continue
                    a4 = float(atr[i]); j = int(np.searchsorted(mt, ct[i]))
                    if j >= len(mt) - 2:
                        continue
                    if kind == "I":
                        H, Lo = float(hh[i]), float(ll[i]); up = H + 0.1 * a4
                        if ext and up > lo30[i] + ext * a4:
                            continue
                        k, stt = arm_breakout(mh, ml, j, up, Lo - 0.1 * a4, min(j + 3 * 1440, len(mt)))
                        if stt != 1:
                            busy = int(mt[k]) + MIN
                            continue
                        e, stop, cl = up, (H + Lo) / 2, 0.002
                    else:
                        H, Lo = float(hh[i - 1]), float(ll[i - 1])
                        if not (c4[i] > H + 0.1 * a4 and c4[i - 1] <= H + 0.1 * a4):
                            continue
                        k = j; e, stop, cl = float(mo[j]), (H + Lo) / 2, 0.002
                        if e <= stop:
                            continue
                    g, xi = exit_long(mh, ml, mc, k, e, stop, 1, len(mt), *ctx, cl, 0.0012)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(cell=nm_(c), sym=sym, win=wl[i], t=int(mt[k]), tx=max(int(mt[xi]), int(mt[k]) + 1), stop_pct=(e - stop) / e, r=g))
        print("38차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_breakout_entry.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    base = None
    for c in [CELLS[1]] + [x for x in CELLS if x != CELLS[1]]:
        nm = nm_(c); ms, xs, cells = [], [], []
        for w_ in W:
            y = df.filter((pl.col("cell") == nm) & (pl.col("win") == w_)); s_ = vstat(y)
            q = portfolio(y.select("t", "tx", "r", "stop_pct").rows(), 0.01); r_ = np.sort(y["r"].to_numpy())
            ms.append(s_["m"]); xs.append(q["x"])
            cells.append(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 3건제외{r_[:-3].mean():+.2f} ×{q['x']:.2f} 낙폭{q['mdd']:.0%} {s_['pos']}/4")
        ns = [int(df.filter((pl.col("cell") == nm) & (pl.col("win") == w_)).height) for w_ in W]
        absok = all(m_ > 0 for m_ in ms) and all(n_ >= (30 if w_ == "RECENT" else 60) for w_, n_ in zip(W, ns))
        if base is None:
            base = (ms, xs); tag = " | 기준"
        else:
            k_ = sum(1 for a, b, cc, d in zip(ms, base[0], xs, base[1]) if a > b and cc > d)
            tag = f" | 기준 대비 {k_}/4 {'✔' if k_ >= 3 else '—'}"
        print(f"{nm:<20} " + " | ".join(cells) + tag + (" · 절대 ✔" if absok else " · 절대 —"))



# ---------------------------------------------------------------- 39차 사전 등록(2026-10-26) — 하향 돌파 숏을 X1 관리로(지금까지 숏은 1/3 조기 익절 관리로만 시험)
# 진입 = 4H 마감마다 직전 n봉 상자 아래 − 0.1 ATR4H 역지정 숏 3일, 위 + 0.1 먼저면 취소. 손절 = 상자 중간. 청산 = X1 거울(익절 없음 · 1R 본절 · 4H 스윙 고점 + 0.1 ATR4H 추적 30일).
# n ∈ {12, 24, 48} × 국면 {전체, BTC T1 하락} = 6칸. 비용 왕복 0.2 %. 절대 기준 = 네 창 평균 > 0 · n ≥ 60(RECENT ≥ 30) · VAL 3/4 양수. N += 6 → 610.


@njit(cache=True)
def arm_breakdown(mh, ml, j, dn, up, arm_end):
    for k in range(j, arm_end):
        u = mh[k] >= up; d = ml[k] <= dn
        if u:
            return k, -1
        if d:
            return k, 1
    return arm_end - 1, 0


@njit(cache=True)
def exit_short(mh, ml, mc, k, e, stop, end, sh4, at4, c_loss, c_win):
    risk = stop - e; rr = risk / e
    if mh[k] >= stop:
        return (-rr - c_loss) / rr, k
    lim = min(k + 30 * 1440, end)
    sl = stop; hit1 = False
    for q in range(k + 1, lim):
        if mh[q] >= sl:
            return ((e - sl) / e - (c_loss if sl > e else c_win)) / rr, q
        if not hit1 and ml[q] <= e - risk:
            hit1 = True; sl = min(sl, e)
        if hit1:
            ns = sh4[q] + 0.1 * at4[q]
            if ns < sl and ns > mc[q]:
                sl = ns
    x = mc[lim - 1]
    return ((e - x) / e - c_win) / rr, lim - 1


def sim39():
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    CELLS = [(n, rg) for n in (12, 24, 48) for rg in ("전체", "BTC하락")]
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs), (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1); sh4 = swing_high_4h(m1)
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
            pcl = np.concatenate([[c4[0]], c4[:-1]])
            atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
            wl = [next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None) for i in range(len(ct))]
            dn_reg = np.array([state_at(tr_, int(x)) == -1 for x in ct])
            for n, rg in CELLS:
                hh = pl.Series(h4).rolling_max(n).to_numpy(); ll = pl.Series(l4).rolling_min(n).to_numpy()
                busy = 0
                for i in range(n, len(ct)):
                    if wl[i] is None or not (atr[i] > 0) or ct[i] < busy or (rg == "BTC하락" and not dn_reg[i]):
                        continue
                    a4 = float(atr[i]); j = int(np.searchsorted(mt, ct[i]))
                    if j >= len(mt) - 2:
                        continue
                    H, Lo = float(hh[i]), float(ll[i]); dn = Lo - 0.1 * a4
                    k, stt = arm_breakdown(mh, ml, j, dn, H + 0.1 * a4, min(j + 3 * 1440, len(mt)))
                    if stt != 1:
                        busy = int(mt[k]) + MIN
                        continue
                    stop = (H + Lo) / 2
                    g, xi = exit_short(mh, ml, mc, k, dn, stop, len(mt), sh4, cx["at4"], 0.002, 0.0012)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(cell=f"숏 상자{n} {rg}", sym=sym, win=wl[i], t=int(mt[k]), tx=max(int(mt[xi]), int(mt[k]) + 1), stop_pct=(stop - dn) / dn, r=g))
        print("39차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_breakdown_short.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    for n, rg in CELLS:
        nm = f"숏 상자{n} {rg}"; y = df.filter(pl.col("cell") == nm); ss = [vstat(y.filter(pl.col("win") == w_)) for w_ in W]
        ok = all(s_["m"] > 0 for s_ in ss) and all(s_["n"] >= (30 if w_ == "RECENT" else 60) for w_, s_ in zip(W, ss)) and ss[1]["pos"] >= 3
        print(f"{nm:<16} " + " | ".join(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 승{s_['wr']:.0%} {s_['pos']}/4" for w_, s_ in zip(W, ss))
              + f" | {'✔ 합격' if ok else '—'}")



# ---------------------------------------------------------------- 40차 사전 등록(2026-10-26) — 돌파 롱(B · 즉시 · 상자 12 · X1) 위에 불타기 · 추세 필터
# 기준 = 38차 '즉시 상자12'. 칸:
#   P1 불타기 0.5 × 2(1R 본절 뒤, 확정 4H 스윙 저점이 직전 기준보다 높아지고 진입가 위면 그 분 종가에 추가, 모든 물량 같은 추적 손절)
#   P2 불타기 1.0 × 1 · P3 불타기 0.5 × 4
#   F1 그 종목 일봉 종가 > 일봉 EMA50(직전 마감) · F2 BTC T1 하락 아님.
# 판정 = 기준 대비 4창 중 ≥ 3창 평균 R ↑ ∧ f 1 % 포트폴리오 배수 ↑ ∧ 낙폭 악화 ≤ 5 %p. N += 5 → 615.


@njit(cache=True)
def exit_long_pyr(mh, ml, mc, k, e, stop, end, sw4, at4, add_w, max_add, c_loss, c_win):
    risk = e - stop; rr = risk / e
    if ml[k] <= stop:
        return (-rr - c_loss) / rr, k
    lim = min(k + 30 * 1440, end)
    sl = stop; hit1 = False; px = np.zeros(8); n_add = 0; ref = sw4[k]
    for q in range(k + 1, lim):
        if ml[q] <= sl:
            g = (sl - e) / e - (c_loss if sl < e else c_win)
            for z in range(n_add):
                g += add_w * ((sl - px[z]) / px[z] - 0.002)
            return g / rr, q
        if not hit1 and mh[q] >= e + risk:
            hit1 = True; sl = max(sl, e)
        if hit1:
            ns = sw4[q] - 0.1 * at4[q]
            if ns > sl and ns < mc[q]:
                sl = ns
            if n_add < max_add and sw4[q] > ref and sw4[q] > e:
                ref = sw4[q]; px[n_add] = mc[q]; n_add += 1
    x = mc[lim - 1]; g = (x - e) / e - c_win
    for z in range(n_add):
        g += add_w * ((x - px[z]) / px[z] - 0.002)
    return g / rr, lim - 1


def sim40():
    trs = btc_trend_states()[TR_NAMES[0]]
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))[TR_NAMES[0]]
    E.START, E.END, E.WARMUP_DAYS = keep
    CELLS = (("기준", 0.0, 0, ""), ("P1 불타기0.5×2", 0.5, 2, ""), ("P2 불타기1.0×1", 1.0, 1, ""), ("P3 불타기0.5×4", 0.5, 4, ""),
             ("F1 종목 D1>EMA50", 0.0, 0, "F1"), ("F2 BTC 하락아님", 0.0, 0, "F2"))
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs), (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
            ctd, _, _, _, cd = _bars_ohlc(m1, 1440); d50 = _ema(cd, 50)
            jd = np.searchsorted(ctd, ct, side="right") - 1
            f1 = np.where(jd >= 0, cd[np.clip(jd, 0, None)] > d50[np.clip(jd, 0, None)], False)
            f2 = np.array([state_at(tr_, int(x)) != -1 for x in ct])
            pcl = np.concatenate([[c4[0]], c4[:-1]])
            atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
            hh = pl.Series(h4).rolling_max(12).to_numpy(); ll = pl.Series(l4).rolling_min(12).to_numpy()
            wl = [next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None) for i in range(len(ct))]
            for nm, aw, mx, flt in CELLS:
                busy = 0
                for i in range(13, len(ct)):
                    if wl[i] is None or not (atr[i] > 0) or ct[i] < busy:
                        continue
                    if (flt == "F1" and not f1[i]) or (flt == "F2" and not f2[i]):
                        continue
                    a4 = float(atr[i]); j = int(np.searchsorted(mt, ct[i]))
                    if j >= len(mt) - 2:
                        continue
                    H, Lo = float(hh[i]), float(ll[i]); up = H + 0.1 * a4
                    k, stt = arm_breakout(mh, ml, j, up, Lo - 0.1 * a4, min(j + 3 * 1440, len(mt)))
                    if stt != 1:
                        busy = int(mt[k]) + MIN
                        continue
                    stop = (H + Lo) / 2
                    g, xi = exit_long_pyr(mh, ml, mc, k, up, stop, len(mt), cx["sw4"], cx["at4"], aw, mx, 0.002, 0.0012)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(cell=nm, sym=sym, win=wl[i], t=int(mt[k]), tx=max(int(mt[xi]), int(mt[k]) + 1), stop_pct=(up - stop) / up, r=g))
        print("40차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_breakout_pyr.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    base = None
    for nm, *_ in CELLS:
        ms, xs, ds, cells = [], [], [], []
        for w_ in W:
            y = df.filter((pl.col("cell") == nm) & (pl.col("win") == w_)); s_ = vstat(y)
            q = portfolio(y.select("t", "tx", "r", "stop_pct").rows(), 0.01); r_ = np.sort(y["r"].to_numpy())
            ms.append(s_["m"]); xs.append(q["x"]); ds.append(q["mdd"])
            cells.append(f"{w_} n{s_['n']} {s_['m']:+.3f} t{s_['t']:+.2f} 3건제외{r_[:-3].mean():+.2f} ×{q['x']:.2f} 낙폭{q['mdd']:.0%}")
        if base is None:
            base = (ms, xs, ds); tag = " | 기준"
        else:
            k_ = sum(1 for a, b, c, d, e_, f_ in zip(ms, base[0], xs, base[1], ds, base[2]) if a > b and c > d and e_ <= f_ + 0.05)
            tag = f" | {k_}/4 {'✔' if k_ >= 3 else '—'}"
        print(f"{nm:<16} " + " | ".join(cells) + tag)



# ---------------------------------------------------------------- 41차 사전 등록(2026-10-26, 정민님 "계속해 연구") — 숏을 시장 중립 상대강도 페어로
# 매 리밸런스(UTC 0시) 메이저 4종을 직전 L일 수익률로 순위 → 1위 롱 · 4위 숏 같은 명목(시장 방향 상쇄). 다음 리밸런스까지 보유.
# L ∈ {7, 30, 90}일 × 리밸런스 {매일, 매주(월요일)} = 6칸. 비용 = 다리 교체 시 다리당 왕복 0.2 %. 반대(1위 숏 · 4위 롱 = 평균회귀)도 같이 보고(판정은 모멘텀 쪽만).
# 창 = DISC · VAL · EXT(2021-11-01~2022-08-01, 4종 모두 있는 구간) · RECENT. 합격 = 네 창 모두 기간 평균 수익 > 0 ∧ VAL 연환산 샤프 ≥ 0.5. N += 6 → 621.


def sim41():
    spans = {"DISC": ("2022-06-01", "2024-01-01"), "VAL": ("2023-09-01", "2025-09-11"), "EXT": ("2021-11-01", "2022-08-01"), "RECENT": RECENT}
    lims = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US("2022-02-01"), US(EXT_END)), "RECENT": (US(RECENT[0]), US(RECENT[1]))}
    out = []
    for w_, (st, en) in spans.items():
        E.START, E.END, E.WARMUP_DAYS = st, en, 0 if w_ == "EXT" else 100
        closes = {}
        for sym in CORE:
            m1 = E.load_1m(sym); ctd, _, _, _, cd = _bars_ohlc(m1, 1440)
            closes[sym] = dict(zip(ctd.tolist(), cd.tolist()))
        days = sorted(set.intersection(*[set(v) for v in closes.values()]))
        P = np.array([[closes[s][d] for s in CORE] for d in days]); D = np.array(days)
        for Lb in (7, 30, 90):
            for reb in ("매일", "매주"):
                for mode in ("모멘텀", "역추세"):
                    rets = []; prev = None
                    for i in range(Lb, len(D) - 1):
                        if not (lims[w_][0] <= D[i] < lims[w_][1]):
                            continue
                        dow = int(((D[i] // DAY) + 3) % 7)          # 0 = 월요일(1970-01-01 = 목)
                        if reb == "매주" and dow != 0 and prev is not None:
                            lo_, sh_ = prev
                        else:
                            r_l = P[i] / P[i - Lb] - 1; o = np.argsort(r_l)
                            lo_, sh_ = (o[-1], o[0]) if mode == "모멘텀" else (o[0], o[-1])
                        cost = 0.0
                        if prev is None or prev[0] != lo_:
                            cost += 0.002
                        if prev is None or prev[1] != sh_:
                            cost += 0.002
                        prev = (lo_, sh_)
                        rets.append(0.5 * (P[i + 1, lo_] / P[i, lo_] - 1) - 0.5 * (P[i + 1, sh_] / P[i, sh_] - 1) - 0.5 * cost)
                    r = np.array(rets)
                    out.append(dict(win=w_, L=Lb, reb=reb, mode=mode, n=len(r), m=r.mean(), sh=r.mean() / r.std(ddof=1) * np.sqrt(365) if len(r) > 2 else np.nan,
                                    tot=np.prod(1 + r) - 1, mdd=float(np.max(1 - np.cumprod(1 + r) / np.maximum.accumulate(np.cumprod(1 + r))))))
        print("41차", w_, len(days), flush=True)
    df = pl.DataFrame(out)
    df.write_parquet(os.path.join(OUT, "pairs_rs.parquet"))
    for mode in ("모멘텀", "역추세"):
        print(f"[{mode}] (명목 1 = 롱 0.5 + 숏 0.5)")
        for Lb in (7, 30, 90):
            for reb in ("매일", "매주"):
                y = df.filter((pl.col("mode") == mode) & (pl.col("L") == Lb) & (pl.col("reb") == reb))
                cells = {r_["win"]: r_ for r_ in y.to_dicts()}
                ok = all(cells[w]["m"] > 0 for w in spans) and cells["VAL"]["sh"] >= 0.5
                print(f"  L{Lb:>2} {reb} " + " | ".join(f"{w} 누적{cells[w]['tot']:+.0%} 샤프{cells[w]['sh']:+.2f} 낙폭{cells[w]['mdd']:.0%}" for w in spans)
                      + (f" | {'✔ 합격' if ok else '—'}" if mode == "모멘텀" else ""))



# ---------------------------------------------------------------- 42차 사전 등록(2026-10-26, 정민님 "차트에 표시하면서 직접 비교") — 차트에서 본 두 결함
# (1) 2022 ETH 등 BTC 하락 국면에서 다리 B 위 돌파가 연달아 −1R → 국면별 크기: B 1R = 기본 1 %, BTC T1 하락이면 ×0.5 / ×0(끔). 같은 거래 목록(40차 P1)에 크기만.
# (2) XRP 2024-11 · BTC 2024-11 급등 뒤 고점 대비 20 % 넘게 돌려줌 → X7 = X1(+B 불타기 0.5×2) 이되 미실현 ≥ 5R(첫 진입 기준)이면 추적을 1H 확정 스윙 − 0.1 ATR1H 로.
#     두 다리 모두 다시 계산(A = 37차 A 진입, B = 40차 P1 진입).
# 판정(1) = A 0.25 % + B 조합 포트폴리오에서 (연환산 ÷ 최대 낙폭) 4창 중 ≥ 3창 개선. 판정(2) = 다리마다 4창 중 ≥ 3창 평균 R ↑ ∧ f 포트폴리오 배수 ↑. N += 2 + 2 → 625.


@njit(cache=True)
def exit_long_acc(mh, ml, mc, k, e, stop, end, sw4, sw1, at4, at1, add_w, max_add, acc_r, c_loss, c_win):
    risk = e - stop; rr = risk / e
    if ml[k] <= stop:
        return (-rr - c_loss) / rr, k
    lim = min(k + 30 * 1440, end)
    sl = stop; hit1 = False; px = np.zeros(4); n_add = 0; ref = sw4[k]; fast = False
    for q in range(k + 1, lim):
        if ml[q] <= sl:
            g = (sl - e) / e - (c_loss if sl < e else c_win)
            for z in range(n_add):
                g += add_w * ((sl - px[z]) / px[z] - 0.002)
            return g / rr, q
        if not hit1 and mh[q] >= e + risk:
            hit1 = True; sl = max(sl, e)
        if acc_r > 0 and not fast and mh[q] >= e + acc_r * risk:
            fast = True
        if hit1:
            ns = (sw1[q] - 0.1 * at1[q]) if fast else (sw4[q] - 0.1 * at4[q])
            if ns > sl and ns < mc[q]:
                sl = ns
            if n_add < max_add and sw4[q] > ref and sw4[q] > e:
                ref = sw4[q]; px[n_add] = mc[q]; n_add += 1
    x = mc[lim - 1]; g = (x - e) / e - c_win
    for z in range(n_add):
        g += add_w * ((x - px[z]) / px[z] - 0.002)
    return g / rr, lim - 1


def sim42():
    trs = btc_trend_states()
    keep = (E.START, E.END, E.WARMUP_DAYS)
    E.START, E.END, E.WARMUP_DAYS = RECENT[0], RECENT[1], 400
    trs_r = trend_states_from(E.load_1m("BTC"))
    E.START, E.END, E.WARMUP_DAYS = keep
    lon = all_long_events().select("sym", "t", "level", "atr", "win")
    rc = pl.concat([pl.read_parquet(os.path.join(OUT, f"events_recent_{s}.parquet")).with_columns(sym=pl.lit(s)) for s in CORE], how="diagonal_relaxed")
    rc = rc.filter((pl.col("side") == 1) & (pl.col("t") >= US(RECENT[0])) & (pl.col("atr") > 0)).with_columns(win=pl.lit("RECENT")).select(lon.columns)
    rows = []
    for sym in CORE:
        loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60), trs), (("EXT",), (EXT[sym][0], EXT_BARS_END, EXT[sym][1]), trs),
                 (("RECENT",), (RECENT[0], RECENT[1], 60), trs_r))
        for wins, (st, en, wu), tr_ in loads:
            E.START, E.END, E.WARMUP_DAYS = st, en, wu
            m1 = E.load_1m(sym); mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
            cx = minute_context(m1)
            bounds = {"DISC": WIN["DISC"], "VAL": WIN["VAL"], "EXT": (US(EXT[sym][0]), US(EXT_END)),
                      "RECENT": (US(RECENT[0]), US(RECENT[1]) - 6 * DAY)}
            src = rc if wins == ("RECENT",) else lon
            evA = [r_ for r_ in src.filter((pl.col("sym") == sym) & pl.col("win").is_in(list(wins))).sort("t").select("t", "level", "atr", "win").rows()
                   if state_at(tr_[TR_NAMES[0]], r_[0]) == 1 and state_at(tr_[TR_NAMES[3]], r_[0]) == 1]
            ct, o4, h4, l4, c4 = _bars_ohlc(m1, 240)
            pcl = np.concatenate([[c4[0]], c4[:-1]])
            atr = _wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
            hh = pl.Series(h4).rolling_max(12).to_numpy(); ll = pl.Series(l4).rolling_min(12).to_numpy()
            wl = [next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None) for i in range(len(ct))]
            for xv, acc in (("X1", 0.0), ("X7", 5.0)):
                busy = 0
                for ts, p, a4, w_ in evA:
                    if ts < busy:
                        continue
                    j = int(np.searchsorted(mt, ts))
                    if j >= len(mt) - 2:
                        continue
                    g, xi = exit_long_acc(mh, ml, mc, j, p, p - 0.5 * a4, len(mt), cx["sw4"], cx["sw1"], cx["at4"], cx["at1"], 0.0, 0, acc, 0.0012, 0.0004)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(leg="A", x=xv, sym=sym, win=w_, t=ts, tx=max(int(mt[xi]), ts + 1), stop_pct=0.5 * a4 / p, reg=state_at(tr_[TR_NAMES[0]], ts), r=g))
                busy = 0
                for i in range(13, len(ct)):
                    if wl[i] is None or not (atr[i] > 0) or ct[i] < busy:
                        continue
                    a4 = float(atr[i]); j = int(np.searchsorted(mt, ct[i]))
                    if j >= len(mt) - 2:
                        continue
                    H, Lo = float(hh[i]), float(ll[i]); up = H + 0.1 * a4
                    k, stt = arm_breakout(mh, ml, j, up, Lo - 0.1 * a4, min(j + 3 * 1440, len(mt)))
                    if stt != 1:
                        busy = int(mt[k]) + MIN
                        continue
                    stop = (H + Lo) / 2
                    g, xi = exit_long_acc(mh, ml, mc, k, up, stop, len(mt), cx["sw4"], cx["sw1"], cx["at4"], cx["at1"], 0.5, 2, acc, 0.002, 0.0012)
                    busy = int(mt[xi]) + MIN
                    rows.append(dict(leg="B", x=xv, sym=sym, win=wl[i], t=int(mt[k]), tx=max(int(mt[xi]), int(mt[k]) + 1), stop_pct=(up - stop) / up,
                                     reg=state_at(tr_[TR_NAMES[0]], int(ct[i])), r=g))
        print("42차", sym, len(rows), flush=True)
    df = pl.DataFrame(rows)
    df.write_parquet(os.path.join(OUT, "trades_engine_v2.parquet"))
    W = ("DISC", "VAL", "EXT", "RECENT")
    yrs = {"DISC": 17 / 12, "VAL": (WIN["VAL"][1] - WIN["VAL"][0]) / (365.25 * DAY), "EXT": 1.6, "RECENT": 5.3 / 12}

    def pf(rows_, fa, fb, fb_dn):
        ev = []
        for kk, (t, tx, r, sp, leg, rg) in enumerate(rows_):
            f = fa if leg == "A" else (fb_dn if rg == -1 else fb)
            if f > 0:
                ev.append((t, 1, kk, f)); ev.append((tx, 0, kk, f))
        ev.sort(); eq = 1.0; pk = 1.0; mdd = 0.0; op = {}
        for tm, kd, kk, f in ev:
            if kd == 1:
                op[kk] = f * eq
            elif kk in op:
                eq += rows_[kk][2] * op.pop(kk); eq = max(eq, 1e-9); pk = max(pk, eq); mdd = max(mdd, 1 - eq / pk)
        return eq, mdd
    print("[(1) 다리 B 국면별 크기 — 청산 X1, A 0.25 %]")
    base = None
    for nm, fbd in (("B 하락국면 ×1", 0.01), ("B 하락국면 ×0.5", 0.005), ("B 하락국면 끔", 0.0)):
        cells, ratios = [], []
        for w_ in W:
            rws = df.filter((pl.col("x") == "X1") & (pl.col("win") == w_)).select("t", "tx", "r", "stop_pct", "leg", "reg").rows()
            e_, m_ = pf(rws, 0.0025, 0.01, fbd); cg = e_ ** (1 / yrs[w_]) - 1
            ratios.append(cg / max(m_, 1e-6)); cells.append(f"{w_} ×{e_:.2f}(연{cg * 100:+.0f}%) 낙폭{m_:.0%} 비{cg / max(m_, 1e-6):.1f}")
        if base is None:
            base = ratios; tag = ""
        else:
            tag = f" | 개선 {sum(a > b for a, b in zip(ratios, base))}/4"
        print(f"  {nm:<14} " + " | ".join(cells) + tag)
    print("[(2) 가속 추적 X7 vs X1]")
    for leg, f in (("A", 0.0025), ("B", 0.01)):
        res = {}
        for xv in ("X1", "X7"):
            ms, xs, cells = [], [], []
            for w_ in W:
                y = df.filter((pl.col("leg") == leg) & (pl.col("x") == xv) & (pl.col("win") == w_)); s_ = vstat(y)
                q = portfolio(y.select("t", "tx", "r", "stop_pct").rows(), f)
                ms.append(s_["m"]); xs.append(q["x"]); cells.append(f"{w_} n{s_['n']} {s_['m']:+.3f} 최대{y['r'].max():+.0f} ×{q['x']:.2f} 낙폭{q['mdd']:.0%}")
            res[xv] = (ms, xs); print(f"  {leg} {xv} " + " | ".join(cells))
        k_ = sum(1 for a, b, c, d in zip(res["X7"][0], res["X1"][0], res["X7"][1], res["X1"][1]) if a > b and c > d)
        print(f"  → {leg} X7 개선 {k_}/4 {'✔' if k_ >= 3 else '—'}")


if __name__ == "__main__":
    {"sim": sim, "report": report, "sim2": lambda: sim2(), "sim3": lambda: sim3(), "sim3_serial": lambda: sim3_serial(), "sim4": lambda: sim4(), "sim5": lambda: sim5(), "sim6": lambda: sim6(), "sim7": lambda: sim7(), "sim8": lambda: sim8(), "sim9": lambda: sim9(), "build_ext": lambda: build_ext(), "sim10": lambda: sim10(), "sim11": lambda: sim11(), "sim14": lambda: sim14(), "sim15": lambda: sim15(), "sim16": lambda: sim16(), "sim18": lambda: sim18(), "sim19": lambda: sim19(), "sim20": lambda: sim20(), "sim21": lambda: sim21(), "sim22": lambda: sim22(), "sim22c": lambda: sim22c(), "sim23": lambda: sim23(), "build_recent": lambda: build_recent(), "sim24": lambda: sim24(), "sim25": lambda: sim25(), "sim26": lambda: sim26(), "sim27": lambda: sim27(), "sim28": lambda: sim28(), "sim29": lambda: sim29(), "sim30": lambda: sim30(), "sim31": lambda: sim30("up", "trades_squeeze_up.parquet"), "sim32": lambda: sim32(), "sim33": lambda: sim33(), "sim34": lambda: sim34(), "sim35": lambda: sim35(), "sim36": lambda: sim35((1.01,), "trades_squeeze_ctrl.parquet", "36차"), "sim37": lambda: sim37(), "sim38": lambda: sim38(), "sim39": lambda: sim39(), "sim40": lambda: sim40(), "sim41": lambda: sim41(), "sim42": lambda: sim42()}[sys.argv[1] if len(sys.argv) > 1 else "report"]()
