"""추세와 따로 움직이는 수익원 탐색 (2026-10-22, 정민님 "횡보장용 역추세 신호 ㄱㄱ").

이미 기각된 것은 다시 하지 않는다: 4H/1H 돌파 실패 반대 진입(fade_scan·sr_scenarios, 겹침 착시로 철회),
지지·저항 터치 반응(무작위), 5m/15m 스캘핑(비용이 전부 먹음). 아래 세 계열은 이 저장소에서 처음이다.

사전 등록 (결과를 보기 전에 고정):
  LIQ   청산 연쇄 되돌림 (1H 결정): 1H 수익률 z ≤ −4 (직전 30일 1H 수익률 표준편차 기준) 이고 같은 1H 동안
        미결제약정 −1.5 % 이하 → 다음 1분봉 시가에 롱. 거울(z ≥ +4 · OI −1.5 %) → 숏.
        손절 = 그 1H 봉 극단 ∓ 1·ATR1H. 청산 E_2R (2R) / E_HALF (그 봉 몸통 절반 되돌림 가격) / E_24H (24시간 시간 청산).
        E_2R·E_HALF 는 최대 72시간. 종목당 1포지션.
  RNG   횡보장 볼린저 (4H 결정): ADX14 < 20 이고 볼린저(20, 2) 폭이 직전 540봉 중앙값 아래 → 종가가 아래 밴드 밖이면 롱,
        위 밴드 밖이면 숏, 다음 1분봉 시가. 손절 = 1.5·ATR4H. 청산 E_MID (그 봉의 중앙선 가격, 거리 < 0.3R 이면 건너뜀) /
        E_1.5R. 최대 5일. 종목당 1포지션.
  PAIR  종목 비율 되돌림 (4H 결정): 6쌍 log(A/B) 의 180봉(30일) z. |z| 가 2 를 넘는 봉 종가에 싼 쪽 롱·비싼 쪽 숏 같은 명목.
        청산 = z 가 0 을 건너는 4H 종가 / 손절 = |z| ≥ 3.5 인 4H 종가 / 최대 60봉(10일). 진입·청산 가격 = 그 4H 종가.
        1R = 진입 시 1.5·σ(log 비율). 비용 = 다리 2개 × 왕복. 쌍당 1포지션.
사후 칸 (위 6칸이 세 구간 모두 음수인 것을 본 뒤 추가 — 사후 표시):
  LIQC  LIQ 와 같은 사건에서 같은 방향 추격. 손절 = 1.5·ATR1H, 2R 익절, 최대 72시간.
  PMOM  PAIR 와 같은 사건에서 벌어지는 쪽 추종(비싼 쪽 롱·싼 쪽 숏). 손절 = z 가 1.0 으로 돌아오는 4H 종가,
        익절 없음, 최대 60봉. 1R = 진입 시 (|z|−1)·σ.
비용 = 한쪽마다 TAKER + 0.05 % 슬리피지(trend_scan2.COST), 펀딩 제외(보유가 짧고 PAIR 는 다리끼리 일부 상쇄 — 한계로 적는다).
구간: 발견 2022-08-01~2023-12-31 · 검증 2024-01-01~2025-03-26 · 2026 창 2026-05-15~2026-10-19.
선정: 발견 평균 R > 0 (n ≥ 30) 이고 검증 평균 R > 0 인 칸만. 계열마다 발견 평균이 가장 높은 칸 1개.
포트폴리오: 최종 후보(TIDE + 겹침 α=1) 에 위험 0.5 % / 1 % 로 더해 낙폭 ≤ 50 % 최적 k 비교. 두 창 모두 좋아질 때만 채택.

Usage: py -3.12 scripts/research/neutral_scan.py [scan|port]
"""
import itertools
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from intrade_scan import run_px
from new_data_scan import parquet_1m
from trend_scan2 import COST

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
H = 3600 * 10**6
MIN = 60 * 10**6
SYMS = ("BTC", "ETH", "SOL", "XRP")
DISC, VAL = (US("2022-08-01"), US("2024-01-01")), (US("2024-01-01"), US("2025-03-26"))
W26 = (US("2026-05-15"), US("2026-10-19"))


def adx(h, l, c, n=14):
    up = np.diff(h, prepend=h[0]); dn = -np.diff(l, prepend=l[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0); ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pc = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    a = 1.0 / n

    def wl(x):
        o = np.empty_like(x); o[0] = x[0]
        for i in range(1, len(x)):
            o[i] = o[i - 1] + a * (x[i] - o[i - 1])
        return o
    atr = wl(tr)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * wl(pdm) / atr; ndi = 100 * wl(ndm) / atr
        dx = 100 * abs(pdi - ndi) / (pdi + ndi)
    return wl(np.nan_to_num(dx))


def row(fam, ex, sym, t, te, net, stop_pct, long):
    return dict(fam=fam, exit=ex, sl=f"{fam}", sym=sym, t=int(t), t_exit=int(max(te, t + 1)), net=float(net), z=0.0,
                stop_pct=float(stop_pct), long=bool(long))


def scan_liq(sym, m1, lo_t, hi_t):
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    b = E.resample(m1, 60); bo, bh, bl, bc, bct = (b[x].to_numpy() for x in ("o", "h", "l", "c", "close_t"))
    atr = E.wilder_atr(b)
    ret = np.log(bc / np.concatenate([[bc[0]], bc[:-1]]))
    sd = pl.Series(ret).shift(1).rolling_std(720, min_samples=360).to_numpy()
    oi = parquet_1m(os.path.join(E.lake(sym), sym, "open_interest_hist_1m"), ["sum_open_interest_e8"])
    oav = oi["av"].to_numpy(); ov = oi.select(E.real_expr(oi, "sum_open_interest_e8")).to_series().to_numpy()
    j1 = np.searchsorted(oav, bct, side="right") - 1; j0 = np.searchsorted(oav, bct - H, side="right") - 1
    ok = (j1 >= 0) & (j0 >= 0)
    oich = np.where(ok, ov[np.clip(j1, 0, None)] / ov[np.clip(j0, 0, None)] - 1, np.nan)
    out = []; busy = 0
    for k in range(1, len(bc)):
        if not (lo_t <= bct[k] < hi_t) or bct[k] < busy or not (sd[k] > 0 and atr[k] > 0 and oich[k] == oich[k]):
            continue
        zk = ret[k] / sd[k]
        if oich[k] > -0.015 or abs(zk) < 4:
            continue
        L = zk < 0
        i = int(np.searchsorted(t, bct[k], side="left"))
        if i >= len(t):
            continue
        px = o[i]
        stop = bl[k] - atr[k] if L else bh[k] + atr[k]
        R = abs(px - stop)
        if R <= 0:
            continue
        cost = 2 * COST * px / R
        half = bc[k] + 0.5 * (bo[k] - bc[k])
        cells = {"E_2R": (px + 2 * R if L else px - 2 * R, 72 * 60), "E_HALF": (half, 72 * 60),
                 "E_24H": (px + 1e9 if L else px - 1e9, 24 * 60)}
        last = bct[k]
        for ex, (tg, mins) in cells.items():
            if (tg - px) * (1 if L else -1) <= 0:
                continue
            xp, xi, _ = run_px(h, l, c, i, L, stop, tg, i + mins)
            net = ((xp - px) if L else (px - xp)) / R - cost
            out.append(row("LIQ", ex, sym, t[i], t[xi] + MIN, net, R / px, L)); last = max(last, t[xi] + MIN)
        C = not L; Rc = 1.5 * atr[k]; stc = px - Rc if C else px + Rc; tgc = px + 2 * Rc if C else px - 2 * Rc
        xp, xi, _ = run_px(h, l, c, i, C, stc, tgc, i + 72 * 60)
        out.append(row("LIQC", "E_2R", sym, t[i], t[xi] + MIN, (((xp - px) if C else (px - xp)) / Rc) - 2 * COST * px / Rc, Rc / px, C))
        last = max(last, t[xi] + MIN)
        busy = last
    return out


def scan_rng(sym, m1, lo_t, hi_t):
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    b = E.resample(m1, 240); bh, bl, bc, bct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t"))
    atr = E.wilder_atr(b); ax = adx(bh, bl, bc)
    s = pl.Series(bc); mid = s.rolling_mean(20).to_numpy(); sdv = s.rolling_std(20).to_numpy()
    width = 4 * sdv / mid
    wmed = pl.Series(width).shift(1).rolling_median(540, min_samples=270).to_numpy()
    out = []; busy = 0
    for k in range(30, len(bc)):
        if not (lo_t <= bct[k] < hi_t) or bct[k] < busy or not (atr[k] > 0 and wmed[k] == wmed[k]):
            continue
        if ax[k] >= 20 or width[k] >= wmed[k]:
            continue
        up, dn = mid[k] + 2 * sdv[k], mid[k] - 2 * sdv[k]
        if dn <= bc[k] <= up:
            continue
        L = bc[k] < dn
        i = int(np.searchsorted(t, bct[k], side="left"))
        if i >= len(t):
            continue
        px = o[i]; R = 1.5 * atr[k]; stop = px - R if L else px + R
        cost = 2 * COST * px / R; last = bct[k]
        for ex, tg in (("E_MID", mid[k]), ("E_1.5R", px + 1.5 * R if L else px - 1.5 * R)):
            if ((tg - px) if L else (px - tg)) < 0.3 * R:
                continue
            xp, xi, _ = run_px(h, l, c, i, L, stop, tg, i + 5 * 24 * 60)
            net = ((xp - px) if L else (px - xp)) / R - cost
            out.append(row("RNG", ex, sym, t[i], t[xi] + MIN, net, R / px, L)); last = max(last, t[xi] + MIN)
        busy = last
    return out


def scan_pair(closes, lo_t, hi_t):
    """closes: {sym: (close_t, close)} 4H. 공통 격자에서 쌍마다 진행."""
    out = []
    grid = closes["BTC"][0]
    al = {s: np.interp(grid, *closes[s]) for s in SYMS}  # 같은 4H 격자(심볼마다 같은 봉 시각) — interp 는 결측 메움용
    for a_, b_ in itertools.combinations(SYMS, 2):
        x = np.log(al[a_]) - np.log(al[b_])
        s = pl.Series(x); mu = s.rolling_mean(180).to_numpy(); sd = s.rolling_std(180).to_numpy()
        z = (x - mu) / sd
        k = 181
        while k < len(x):
            if not (lo_t <= grid[k] < hi_t) or not (sd[k] > 0) or abs(z[k]) < 2 or abs(z[k - 1]) >= 2:
                k += 1; continue
            side = -np.sign(z[k])  # z>2: A 비쌈 → 비율 숏 (A 숏 · B 롱)
            stop_d = 1.5 * sd[k]; x0 = x[k]; ex = None
            for q in range(k + 1, min(k + 61, len(x))):
                zq = (x[q] - mu[k]) / sd[k]  # 진입 시 평균·σ 고정
                if (zq * np.sign(z[k])) <= 0:
                    ex = q; break
                if abs(zq) >= 3.5:
                    ex = q; break
            if ex is None:
                ex = min(k + 60, len(x) - 1)
            pnl = side * (x[ex] - x0)
            net = (pnl - 4 * COST) / stop_d
            leg = b_ if b_ != "BTC" else a_
            out.append(row("PAIR", "E_Z0", f"{leg}", grid[k], grid[ex], net, stop_d / 2, side > 0) | dict(pair=f"{a_}/{b_}"))
            # PMOM: 같은 사건, 벌어지는 쪽 (사후 칸)
            sgn = np.sign(z[k]); stop_m = (abs(z[k]) - 1.0) * sd[k]; exm = None
            for q in range(k + 1, min(k + 61, len(x))):
                if (x[q] - mu[k]) / sd[k] * sgn <= 1.0:
                    exm = q; break
            if exm is None:
                exm = min(k + 60, len(x) - 1)
            if stop_m > 0:
                out.append(row("PMOM", "E_Z1", f"{leg}", grid[k], grid[exm], (sgn * (x[exm] - x0) - 4 * COST) / stop_m,
                               stop_m / 2, sgn > 0) | dict(pair=f"{a_}/{b_}"))
            k = ex + 1
    return out


def run_window(start, end, lo_t, hi_t, tag):
    E.START, E.END = start, end
    rows = []; closes = {}
    for s in SYMS:
        m1 = E.load_1m(s)
        rows += scan_liq(s, m1, lo_t, hi_t) + scan_rng(s, m1, lo_t, hi_t)
        b = E.resample(m1, 240); closes[s] = (b["close_t"].to_numpy(), b["c"].to_numpy())
        del m1
    rows += scan_pair(closes, lo_t, hi_t)
    d = pl.DataFrame([{k: v for k, v in r.items()} for r in rows], infer_schema_length=None)
    d.write_parquet(os.path.join(E.OUT, f"neutral_scan{tag}.parquet"))
    return d


def summary(d):
    d = d.with_columns(win=pl.when(pl.col("t") < DISC[1]).then(pl.lit("발견")).when(pl.col("t") < VAL[1]).then(pl.lit("검증")).otherwise(pl.lit("2026")))
    return d.group_by(["fam", "exit", "win"]).agg(pl.len().alias("n"), pl.col("net").mean().round(3).alias("평균R"),
                                                  (pl.col("net") > 0).mean().round(2).alias("승률")).sort(["fam", "exit", "win"])


def main():
    ph = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if ph == "scan":
        d = run_window("2022-08-01", "2025-03-26", DISC[0], VAL[1], "")
        d26 = run_window("2026-05-15", "2026-10-19", W26[0], W26[1], "_2026")
        pl.Config.set_tbl_rows(60)
        print(summary(pl.concat([d, d26], how="diagonal_relaxed")))
        if "pair" in d.columns:
            print(d.filter(pl.col("fam") == "PAIR").with_columns(win=pl.col("t") < DISC[1]).group_by(["pair", "win"]).agg(
                pl.len(), pl.col("net").mean().round(3)).sort(["pair", "win"]))
    if ph == "port":
        port()


def port():
    import exit_overlap_lab as L
    import portfolio_eval as PE
    d = pl.read_parquet(os.path.join(E.OUT, "neutral_scan.parquet")); d26 = pl.read_parquet(os.path.join(E.OUT, "neutral_scan_2026.parquet"))
    picks = [x.split(":") for x in os.environ.get("NS_PICKS", "").split(",") if x]
    rows, rows26 = PE.base_rows()
    q0, q26 = L.panels("_dvfix"); t1, t2 = L.tide_rows(rows, rows26, q0, q26)
    B, B26 = L.load_bars("oos"), L.load_bars("2026")
    c1 = L.apply_overlap(t1, L.clusters(t1, B, 48, 0.015), 1.0); c2 = L.apply_overlap(t2, L.clusters(t2, B26, 48, 0.015), 1.0)
    L.show("최종 후보 (TIDE + 겹침 α=1)", c1, c2, caps=(0.5, 0.6))
    oos = (US("2023-02-01"), US("2025-03-26"))
    for fam, ex in picks:
        a = [r for r in d.filter((pl.col("fam") == fam) & (pl.col("exit") == ex)).to_dicts() if oos[0] <= r["t"] < oos[1]]
        b = d26.filter((pl.col("fam") == fam) & (pl.col("exit") == ex)).to_dicts()
        for rk in (0.005, 0.01):
            risk = dict(PE.RISK_BASE, **{fam: rk})
            fr = [PE.frontier_rows(c1 + a, c2 + b, risk, caps=(cap,)) for cap in (0.5, 0.6)]
            for f in fr:
                if f:
                    f = f[0]
                    print(f"+{fam}:{ex} 위험 {rk:.1%} 상한{f['낙폭상한']:.0%} k{f['배율']} OOS {f['수익']:,.0f}% DD {f['낙폭']:.1f}% | "
                          f"2026 {f['y2026']:,.0f}% DD26 {f['낙폭2026']:.1f}%", flush=True)


if __name__ == "__main__":
    main()
