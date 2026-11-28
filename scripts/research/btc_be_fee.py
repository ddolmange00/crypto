"""본절 정의 정정(정민님 2026-10-29 "본절 = 수수료 빼고 이득인 자리에 거는 것") — BTC 지지 눌림 롱 · 돌파 롱을 다시 만들고 계좌를 다시 굴린다.
사전 등록 = pipeline/results/session_20261028_zone3_presplit_engine.md §37.

  커널 두 개는 원본 복사본(본절 줄만 바꿈): 돌파 = scenario_lab.exit_long_acc(본절 진입가 → 진입가 × (1 + 0.2 %)),
  지지 눌림 = support_ladder.ladder_t(본절 평단 → 평단 × (1 + 지정가 수수료) ÷ (1 − 시장가 수수료)). 원본 커널로도 한 번 더 만들어
  저장된 10-28 거래(diag_events · trades_engine_v2)와 같은지 먼저 확인한다(재현 확인).

Usage (repo root):  python/.venv/Scripts/python.exe -X utf8 scripts/research/btc_be_fee.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import btc_all_scen as A  # noqa: E402
import btc_short_hunt as H  # noqa: E402
import scenario_lab as L  # noqa: E402
import support_ladder_diag as SLD  # noqa: E402
import support_ladder_size as SZ  # noqa: E402

S, Z3, G, E = SLD.S, SLD.Z3, SLD.G, L.E
MIN, DAY = 60 * 10**6, 86400 * 10**6


# ----------------------------------------------------------------------------- 커널(복사본, 본절 줄만 바뀜)
@njit(cache=True)
def exit_long_acc_be(mh, ml, mc, k, e, stop, end, sw4, sw1, at4, at1, add_w, max_add, acc_r, c_loss, c_win):
    """scenario_lab.exit_long_acc 복사 — 본절 손절만 진입가 → 진입가 × (1 + c_loss)(수수료 빼고 0, 정민님 10-29)."""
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
            hit1 = True; sl = max(sl, e * (1.0 + c_loss))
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


@njit(cache=True)
def ladder_t_be(o, h, l, c, t, j0, p, w, reclaim, sweep_px, s, kind, m_r, tgt, life, away, hold, through, maker, taker, min15,
           c4, sw4, a4):
    """One support ladder from minute j0. p/w: up to 3 rung prices (descending) and risk shares (sum 1); reclaim: the 3rd
    rung is a market buy after a sweep below sweep_px and a 15m close back above p[1]. kind 0 = +m_r R of the budget
    (limit), 1 = fixed target tgt (limit), 2 = time exit after `hold` minutes from the first fill. Stop first.
    Returns R of the 1R budget (costs included) or NaN when nothing filled."""
    n = len(o)
    q = np.zeros(3)
    act = np.ones(3, np.bool_)
    for k in range(3):
        if not (w[k] > 0) or not (p[k] > s):
            act[k] = False
    if reclaim:
        act[2] = False
    swept = False
    pend = False
    used = reclaim and w[2] > 0
    filled = False
    j_first = -1
    pnl = 0.0          # realized money in R units
    Q = 0.0
    PQ = 0.0           # sum of qty * price
    hh = 0.0
    be = False
    q4 = 0
    while q4 < len(c4) and c4[q4] <= t[j0]:
        q4 += 1
    end = min(n, j0 + life)
    for j in range(j0, n):
        if not filled and (j >= end or h[j] >= away):
            return np.nan, -1, -1
        if j >= end:
            act[0] = act[1] = act[2] = False
            pend = False
            used = False
        # pending reclaim rung: market at this minute's open
        if pend:
            pend = False
            e = o[j]
            if e > s:
                qq = w[2] / (e - s)
                Q += qq
                PQ += qq * e
                pnl -= taker * abs(e) * qq
                if not filled:
                    filled = True
                    j_first = j
        for k in range(3):
            if act[k] and l[j] <= p[k] * (1 - through):
                qq = w[k] / (p[k] - s)
                Q += qq
                PQ += qq * p[k]
                pnl -= maker * abs(p[k]) * qq
                act[k] = False
                if not filled:
                    filled = True
                    j_first = j
        if used and not swept and l[j] <= sweep_px:
            swept = True
        if used and swept and (t[j] + 60_000_000) % min15 == 0 and c[j] > p[1]:
            pend = True
            used = False
        if not filled:
            continue
        if l[j] <= s:
            x = min(s, o[j]) if j > j_first else s
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
        if kind >= 3:
            if h[j] > hh:
                hh = h[j]
            if not be and Q > 0 and pnl + Q * h[j] - PQ >= 1.0:
                be = True
                avg = PQ / Q * (1.0 + maker) / (1.0 - taker)   # 본절 = 수수료 빼고 0(정민님 10-29), 원본은 평단 그대로
                if avg > s:
                    s = avg
            while q4 < len(c4) and c4[q4] <= t[j] + 60_000_000:      # a 4H bar closed at the end of this minute
                if be:
                    x4 = sw4[q4] if kind == 3 else hh - 3.0 * a4[q4]
                    if x4 == x4 and x4 > s and x4 < c[j]:
                        s = x4
                q4 += 1
            if j - j_first >= 30 * 1440:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        if kind == 2:
            if j - j_first >= hold:
                x = c[j]
                return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
            continue
        X = (m_r - pnl + PQ) / Q if kind == 0 else tgt
        if X > 0 and j > j_first and h[j] >= X * (1 + through):   # no target in the first fill's minute (order unknown)
            return (pnl + Q * X - PQ - maker * abs(X) * Q), j_first, j
        if j - j_first >= 7 * 1440:
            x = c[j]
            return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, j
    if filled:
        x = c[n - 1]
        return (pnl + Q * x - PQ - taker * abs(x) * Q), j_first, n - 1
    return np.nan, -1, -1


def sp_events(gctx, kernel) -> pl.DataFrame:
    """support_ladder_diag.main 의 BTC 부분 그대로 — S.ladder_t 를 잠시 바꿔 끼운다(events 가 호출 때 찾는다)."""
    orig = S.ladder_t
    S.ladder_t = kernel
    rows = []
    try:
        for win, plan in (("C0", None), ("A", ("disc", "val1")), ("B", ("val2",))):
            if win == "C0":
                Z3.WINDOWS["C0"] = (G.P0_START["BTC"], G.P0_END)
            f = Z3.features("BTC", win, gctx)
            btc = SLD.d1_series(f)
            if win == "C0":
                rows += SLD.events("BTC", f, S.US(G.P0_START["BTC"]), S.US(G.P0_END), "p0", btc, gctx)
            else:
                for per in plan:
                    lo, hi = S.PERIODS[per]
                    rows += SLD.events("BTC", f, lo, hi, per, btc, gctx)
            del f
    finally:
        S.ladder_t = orig
    return pl.DataFrame(rows)


def brk_trades(exit_fn) -> pl.DataFrame:
    """scenario_lab.sim42 다리 B · X1 의 BTC 부분 그대로."""
    rows = []
    keep = (E.START, E.END, E.WARMUP_DAYS)
    loads = ((("DISC", "VAL"), ("2022-06-01", "2025-09-11", 60)), (("EXT",), (L.EXT["BTC"][0], L.EXT_BARS_END, L.EXT["BTC"][1])),
             (("RECENT",), (L.RECENT[0], L.RECENT[1], 60)))
    bounds = {"DISC": L.WIN["DISC"], "VAL": L.WIN["VAL"], "EXT": (L.US(L.EXT["BTC"][0]), L.US(L.EXT_END)), "RECENT": (L.US(L.RECENT[0]), L.US(L.RECENT[1]) - 6 * DAY)}
    for wins, (st, en, wu) in loads:
        E.START, E.END, E.WARMUP_DAYS = st, en, wu
        m1 = E.load_1m("BTC")
        mt = m1["t"].to_numpy()
        mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
        cx = L.minute_context(m1)
        ct, o4, h4, l4, c4 = L._bars_ohlc(m1, 240)
        pcl = np.concatenate([[c4[0]], c4[:-1]])
        atr = L._wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pcl), abs(l4 - pcl))), 14)
        hh = pl.Series(h4).rolling_max(12).to_numpy()
        ll = pl.Series(l4).rolling_min(12).to_numpy()
        wl = [next((w for w in wins if bounds[w][0] <= ct[i] < bounds[w][1]), None) for i in range(len(ct))]
        busy = 0
        for i in range(13, len(ct)):
            if wl[i] is None or not (atr[i] > 0) or ct[i] < busy:
                continue
            a4 = float(atr[i])
            j = int(np.searchsorted(mt, ct[i]))
            if j >= len(mt) - 2:
                continue
            H_, Lo = float(hh[i]), float(ll[i])
            up = H_ + 0.1 * a4
            k, stt = L.arm_breakout(mh, ml, j, up, Lo - 0.1 * a4, min(j + 3 * 1440, len(mt)))
            if stt != 1:
                busy = int(mt[k]) + MIN
                continue
            stop = (H_ + Lo) / 2
            g, xi = exit_fn(mh, ml, mc, k, up, stop, len(mt), cx["sw4"], cx["sw1"], cx["at4"], cx["at1"], 0.5, 2, 0.0, 0.002, 0.0012)
            busy = int(mt[xi]) + MIN
            rows.append(dict(win=wl[i], t=int(mt[k]), tx=max(int(mt[xi]), int(mt[k]) + 1), stop_pct=(up - stop) / up, r=float(g)))
    E.START, E.END, E.WARMUP_DAYS = keep
    return pl.DataFrame(rows)


def outcome(r: np.ndarray) -> str:
    n = len(r)
    full, be, win = (r <= -0.9).sum(), ((r > -0.9) & (r <= 0.0)).sum(), (r > 0).sum()
    return (f"{n}건 · 손절 {full}({full / n:.0%}) · 0 이하 그 밖 {be}({be / n:.0%}) · 이익 {win}({win / n:.0%}, 평균 {r[r > 0].mean():+.2f}R) · "
            f"평균 {r.mean():+.3f}R")


def longs_from(sp: pl.DataFrame, brk: pl.DataFrame) -> list[dict]:
    rule = (pl.col("btc_ath") >= -0.507) & (pl.col("rally30") <= 0.347) & pl.col("btc_ath").is_not_nan() & pl.col("rally30").is_not_nan()
    a = [dict(src="SP", side=1, t=r["t_fill"], tx=r["x_TR"], u=r["stop_pct"] * r["r_TR"], stop=r["stop_pct"], R=r["r_TR"]) for r in SZ.take(sp.filter(rule), 1)]
    b = [dict(src="BRK", side=1, t=r["t"], tx=r["tx"], u=r["stop_pct"] * r["r"], stop=r["stop_pct"], R=r["r"]) for r in brk.iter_rows(named=True)]
    spans = [(A.US(x), A.US(y)) for x, y in H.LOADS]
    return [x for x in a + b if any(p <= x["t"] < q for p, q in spans)]


def main() -> None:
    gctx = S.V.global_context()
    old_sp = pl.read_parquet(os.path.join(S.OUT, "diag_events.parquet")).filter(pl.col("sym") == "BTC")
    old_b = pl.read_parquet(os.path.join(A.R3, "scenario_lab", "trades_engine_v2.parquet")).filter(
        (pl.col("leg") == "B") & (pl.col("x") == "X1") & (pl.col("sym") == "BTC"))
    sp0, b0 = sp_events(gctx, S.ladder_t), brk_trades(L.exit_long_acc)
    same_sp = sp0.height == old_sp.height and np.allclose(np.sort(sp0["r_TR"].to_numpy()), np.sort(old_sp["r_TR"].to_numpy()))
    same_b = b0.height == old_b.height and np.allclose(np.sort(b0["r"].to_numpy()), np.sort(old_b["r"].to_numpy()))
    print(f"재현 확인: 지지 눌림 {sp0.height} 대 저장 {old_sp.height} → {'같음' if same_sp else '다름!'} · 돌파 {b0.height} 대 저장 {old_b.height} → {'같음' if same_b else '다름!'}")
    sp1, b1 = sp_events(gctx, ladder_t_be), brk_trades(exit_long_acc_be)
    sp1.write_parquet(os.path.join(S.OUT, "diag_events_btc_befee.parquet"))
    b1.write_parquet(os.path.join(A.R3, "scenario_lab", "trades_btc_brk_befee.parquet"))
    fa, fv = H.Z.load_series("BTC", "funding_1m", "funding_rate_e8", "funding_time")
    fa, fv = np.asarray(fa, np.int64), np.asarray(fv, float)
    sh = pl.read_parquet(os.path.join(A.R3, "zone3", "btc_short_hunt_trades.parquet")).filter((pl.col("fam") == "T20") & pl.col("bear"))
    shorts = [dict(src="T20", side=-1, t=r["t"], tx=r["tx"], u=r["u"], stop=r["stop"]) for r in sh.to_dicts()]
    for tag, sp, b in (("본절 = 진입가(이전)", sp0, b0), ("본절 = 수수료 빼고 0(정정)", sp1, b1)):
        lg = longs_from(sp, b)
        print(f"\n=== {tag} ===")
        for src, nm in (("SP", "지지 눌림 롱"), ("BRK", "돌파 롱")):
            print(f"  {nm}: " + outcome(np.array([x["R"] for x in lg if x["src"] == src])))
        o = A.run([{k: v for k, v in x.items() if k != "R"} for x in lg] + shorts, 5.0, 0.2, fa, fv)
        t = o["trades"]
        print(f"  계좌(롱 둘 + 20일 신저가 숏, 5배 · 증거금 20 %): {t.height}건 · 이익 거래 {float((t['acct'] > 0).mean()):.0%} · 전체 {100 * (o['eq'] - 1):+,.0f}% · "
              f"낙폭 {100 * o['mdd']:.0f}% · {A.yearly(o)}")


if __name__ == "__main__":
    main()
