"""Signal sleeve + A portfolio (2026-10-21). SIG = every catalog signal except A's own 20-bar channel, family stop rule
(crossovers ATR2, structure breaks BASE), 3R target, one position per symbol (first come). Weight: equal, or TIER
(signals whose nearest swing resistance/support in the trade direction is ≥ 3R away or absent → 2×). Compared with the
earlier best (A 1.5 % + pistol 3 % + daily trend long 1 %) on the OOS track 2023-02..2025-03 and the 2026 window,
with the BTC 20× / alts 10× isolated-margin check (portfolio.sim)."""
import itertools, os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
from portfolio import sim

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
CROSS = ["골든데드크로스|4H|롱", "골든데드크로스|4H|숏"]


STRONG = ["깃발|4H|롱", "PIS_LONG", "골든데드크로스|4H|롱", "90일신고가|4H|롱", "D1_LONG", "쌍바닥쌍봉|1D|롱"]  # 계열 손절 기준 세 구간 모두 +0.2R 이상(2026-10-21 갱신)


def sig_rows(path, lo=None, hi=None, ids=None, per_signal=False):
    D = pl.read_parquet(os.path.join(E.OUT, path))
    D = D.filter(((pl.col("id").is_in(CROSS)) & (pl.col("stop") == "ATR2")) | ((~pl.col("id").is_in(CROSS)) & (pl.col("stop") == "BASE")))
    D = D.filter((pl.col("mode") == "TP3") & ~pl.col("id").str.starts_with("A|"))
    if lo: D = D.filter((pl.col("t_in") >= lo) & (pl.col("t_in") < hi))
    if ids: D = D.filter(pl.col("id").is_in(ids))
    keep, busy = [], {}
    for r in D.sort("t_in").to_dicts():
        key = (r["sym"], r["id"]) if per_signal else r["sym"]
        if r["t_in"] < busy.get(key, 0):
            continue
        busy[key] = r["t_exit"]
        clear = r["room"] / r["r_atr"] >= 3
        keep.append(dict(sl="SIG_CLEAR" if clear else "SIG_REST", sym=r["sym"], t=r["t_in"], t_exit=max(r["t_exit"], r["t_in"] + 1), net=r["first"], z=0.0, stop_pct=r["stop_pct"], long=r["long"]))
    return keep


def main():
    lo, hi = US("2023-02-01"), US("2025-03-26")
    S = pl.read_parquet(os.path.join(E.OUT, "sleeves.parquet")).filter((pl.col("t") >= lo) & (pl.col("t") < hi)).to_dicts()
    S26 = pl.read_parquet(os.path.join(E.OUT, "sleeves_2026.parquet")).to_dicts()
    import os as _o
    ids = STRONG if _o.environ.get("SIG_STRONG") else None; per = bool(_o.environ.get("SIG_PER"))
    G, G26 = sig_rows("signal_mgmt.parquet", lo, hi, ids, per), sig_rows("signal_mgmt_2026.parquet", ids=ids, per_signal=per)
    for name, rows in (("학습 안 쓴 구간", G), ("2026", G26)):
        for sl in ("SIG_CLEAR", "SIG_REST"):
            x = [r["net"] for r in rows if r["sl"] == sl]
            print(f"{name} {sl}: {len(x)}건 평균 {np.mean(x):+.3f}R 승률 {np.mean(np.array(x) > 0):.0%}")
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    combos = [("기존 최선: A 1.5% + 권총 3% + 일봉롱 1%", {"A_TP3": 0.015, "PIS": 0.03, "D1_LONG": 0.01})]
    for ra, rs in itertools.product((0.01, 0.015, 0.02), (0.01, 0.02, 0.03)):
        combos.append((f"A {ra:.1%} + 신호묶음 {rs:.0%}", {"A_TP3": ra, "SIG_CLEAR": rs, "SIG_REST": rs}))
        combos.append((f"A {ra:.1%} + 신호묶음 {rs:.0%} (저항 없음 2배)", {"A_TP3": ra, "SIG_CLEAR": 2 * rs, "SIG_REST": rs}))
    out = []
    for name, risk in combos:
        e, m, pm, pn = sim(S + G, risk); e2, m2, pm2, _ = sim(S26 + G26, risk)
        best = None
        for k in np.round(np.arange(0.2, 3.01, 0.1), 2):
            ek, mk, pmk, _ = sim(S + G, {a: b * k for a, b in risk.items()})
            if mk <= 0.5 and pmk <= 1.0 and (best is None or ek > best[0]):
                best = (ek, k)
        out.append(dict(조합=name, 수익=(e - 1) * 100, 연=(e ** (1 / years) - 1) * 100, 낙폭=m * 100, 증거금=pm, 동시=pn, y2026=(e2 - 1) * 100, 낙폭2026=m2 * 100,
                        낙폭50수익=(best[0] - 1) * 100 if best else None, 낙폭50배율=best[1] if best else None))
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_width_chars(240); pl.Config.set_fmt_str_lengths(50); pl.Config.set_float_precision(1)
    df = pl.DataFrame(out)
    print(df.sort("낙폭50수익", descending=True, nulls_last=True))
    df.write_parquet(os.path.join(E.OUT, "sig_portfolio.parquet"))


if __name__ == "__main__":
    main()
