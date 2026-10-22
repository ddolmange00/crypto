"""Drawdown anatomy and drawdown-efficient sizing for A + 4H failed-breakout fade (2026-10-21, 정민님
"낙폭이 왜 이렇게 크냐, 수익 유지하면서 낙폭 줄이고 더 크게 먹자").
Base = sr_combo: A size clip(1 + 2z, 0, 10) at 2 %, fade the same shape at 0.5 %, realized (closed-trade)
equity. Part 1 diagnoses the base: win rate / payoff per sleeve, weight buckets, the deepest drawdown
episode (which trades, weights, concurrency, same-direction stacking).
Part 2 pre-registered sizing rules, each scaled over a risk grid (both sleeves × k): weight cap 5 / 3,
square-root weight, same-direction scaling 1/√(1 + same-side open positions), total open risk ≤ 15 %
of equity, fade one position per symbol, and a combination. Compared on the frontier: the best total
return reachable with drawdown ≤ 40 % / 50 % / 60 % on the OOS track. The scale that gives OOS drawdown
≈ 50 % is then applied unchanged to the 2026 window (no fitting on 2026)."""
import os, sys
import numpy as np, polars as pl
from sklearn.linear_model import RidgeCV
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SR_TF", "240")
import edge_scan as E
from sr_report import wf_predict, FEATS, zmat
from sr_2026 import dedup
from final_2026 import rows_with_sig, matrix

MODE = "절반익절+본절+1H추적"
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))


def fade_frame(path):
    d = dedup(pl.read_parquet(os.path.join(E.OUT, path)))
    d = d.filter((pl.col("scn") == "FAIL_FADE") & (pl.col("b") == 2.0) & (pl.col("mode") == MODE))
    return d.with_columns(t=pl.col("t_entry"), tres=pl.col("t_exit"), t_exit=pl.max_horizontal(pl.col("t_exit"), pl.col("t_entry") + 1))


def load():
    a = [dict(sl="A", sym=r["sym"], side=1 if r["long"] else -1, t=r["t"], t_exit=r["t_exit"], net=r["net"], z=r["z"])
         for r in pl.read_parquet(os.path.join(E.OUT, "score_wf_oos.parquet")).to_dicts()]
    p = wf_predict(fade_frame("sr_scenarios_tf240.parquet"), "net", "tres", "ridge")
    f = [dict(sl="F", sym=r["sym"], side=r["side"], t=r["t"], t_exit=r["t_exit"], net=r["net"], z=r["z"]) for r in p.to_dicts() if r["t"] < US("2025-03-26")]
    # 2026 (frozen on research)
    train = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet"))); train = [r for r in train if r["t_exit"] < US("2025-03-27")]
    test = rows_with_sig(pl.read_parquet(os.path.join(E.OUT, "feature_scan_2026.parquet")))
    Xtr, Xte = matrix(train), matrix(test); mu = np.nanmean(Xtr, 0); sd = np.nanstd(Xtr, 0); sd[sd == 0] = 1
    m = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(np.nan_to_num((Xtr - mu) / sd), np.clip([r["net"] for r in train], -1.5, 3.5))
    s_tr = m.predict(np.nan_to_num((Xtr - mu) / sd)); s = m.predict(np.nan_to_num((Xte - mu) / sd))
    a26 = [dict(sl="A", sym=r["sym"], side=1 if r["long"] else -1, t=r["t"], t_exit=r["t_exit"], net=r["net"], z=(x - s_tr.mean()) / s_tr.std()) for r, x in zip(test, s)]
    tr = fade_frame("sr_scenarios_tf240.parquet").filter(pl.col("t_exit") < US("2025-03-27")); te = fade_frame("sr_scenarios_tf240_2026.parquet")
    mf = RidgeCV(alphas=np.logspace(-1, 3, 30)).fit(zmat(tr, FEATS, tr), np.clip(tr["net"].to_numpy(), -1.5, 3.5))
    ptr = mf.predict(zmat(tr, FEATS, tr)); pf = mf.predict(zmat(te, FEATS, tr))
    f26 = [dict(sl="F", sym=r["sym"], side=r["side"], t=r["t"], t_exit=r["t_exit"], net=r["net"], z=(x - ptr.mean()) / ptr.std()) for r, x in zip(te.to_dicts(), pf)]
    return a + f, a26 + f26


def sim(rows, ra, rf, wfn, same_dir=False, cap_total=None, one_per_sym_f=False, trace=False):
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows)] + [(r["t_exit"], 0, i) for i, r in enumerate(rows)])
    eq = peak = 1.0; mdd = 0.0; opn = {}; curve = []; busy_f = {}
    for tm, k, i in ev:
        r = rows[i]
        if k == 1:
            if one_per_sym_f and r["sl"] == "F":
                if busy_f.get(r["sym"], 0) > tm:
                    continue
                busy_f[r["sym"]] = r["t_exit"]
            amt = eq * (ra if r["sl"] == "A" else rf) * wfn(r["z"])
            if same_dir:
                n = sum(1 for v in opn.values() if v[1] == r["side"])
                amt /= np.sqrt(1 + n)
            if cap_total is not None:
                amt = min(amt, max(0.0, cap_total * eq - sum(v[0] for v in opn.values())))
            opn[i] = (amt, r["side"])
        elif i in opn:
            amt, _ = opn.pop(i)
            eq = max(1e-9, eq + amt * r["net"])
            peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
            if trace:
                curve.append((tm, eq, i, amt, len(opn)))
    return (eq, mdd, curve) if trace else (eq, mdd)


W = {"기본 0~10배": lambda z: float(np.clip(1 + 2 * z, 0, 10)), "상한 5배": lambda z: float(np.clip(1 + 2 * z, 0, 5)),
     "상한 3배": lambda z: float(np.clip(1 + 2 * z, 0, 3)), "제곱근 압축": lambda z: float(np.sqrt(np.clip(1 + 2 * z, 0, 10)) * 1.5)}
SCHEMES = {
    "기본": dict(w="기본 0~10배"),
    "물량 상한 5배": dict(w="상한 5배"),
    "물량 상한 3배": dict(w="상한 3배"),
    "물량 제곱근 압축": dict(w="제곱근 압축"),
    "같은 방향 겹침 감액": dict(w="기본 0~10배", same_dir=True),
    "총 위험 15% 상한": dict(w="기본 0~10배", cap_total=0.15),
    "돌파실패 심볼당 1개": dict(w="기본 0~10배", one_per_sym_f=True),
    "상한5+겹침감액+심볼당1": dict(w="상한 5배", same_dir=True, one_per_sym_f=True),
    "상한5+총위험15%+심볼당1": dict(w="상한 5배", cap_total=0.15, one_per_sym_f=True),
}


def run(rows, scale, sc):
    o = dict(sc); w = W[o.pop("w")]
    return sim(rows, 0.02 * scale, 0.005 * scale, w, **o)


def main():
    oos, y26 = load()
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    print("1. 낙폭 해부 (기본: A 2% + 돌파실패 0.5%, 학습 안 쓴 2.15년)")
    for sl in ("A", "F"):
        y = np.array([r["net"] for r in oos if r["sl"] == sl]); w = np.array([W["기본 0~10배"](r["z"]) for r in oos if r["sl"] == sl])
        print(f"  {'A안' if sl == 'A' else '돌파실패'}: {len(y)}건 승률 {np.mean(y > 0):.0%} 평균이익 {y[y > 0].mean():+.2f}R 평균손실 {y[y <= 0].mean():+.2f}R "
              f"| 물량 5배 이상 {np.mean(w >= 5):.0%}건, 그 손실 합 {np.sum((w * y)[(w >= 5) & (y < 0)]):+.1f} / 전체 손실 합 {np.sum((w * y)[y < 0]):+.1f} (물량×R)")
        s = (y > 0).astype(int); run_, best = 0, 0
        for v in sorted([(r["t_exit"], r["net"]) for r in oos if r["sl"] == sl]):
            run_ = run_ + 1 if v[1] <= 0 else 0; best = max(best, run_)
        print(f"     최장 연패 {best}건")
    eq, mdd, curve = sim(oos, 0.02, 0.005, W["기본 0~10배"], trace=True)
    pk = 0; pk_i = 0; worst = (0, 0, 0)
    for n, (tm, e, i, amt, no) in enumerate(curve):
        if e >= curve[pk_i][1]:
            pk_i = n
        dd = 1 - e / curve[pk_i][1]
        if dd > worst[0]:
            worst = (dd, pk_i, n)
    dd, a_, b_ = worst
    seg = curve[a_ + 1:b_ + 1]
    loss = [(oos[i], amt * oos[i]["net"]) for _, _, i, amt, _ in seg]
    print(f"  최대 낙폭 {dd:.0%}: {np.datetime64(curve[a_][0], 'us').astype('datetime64[D]')} → {np.datetime64(curve[b_][0], 'us').astype('datetime64[D]')}, 청산 {len(seg)}건, "
          f"승률 {np.mean([r['net'] > 0 for r, _ in loss]):.0%}, 동시 보유 최대 {max(no for *_, no in seg) + 1}개")
    for sl in ("A", "F"):
        x = [v for r, v in loss if r["sl"] == sl]
        print(f"    {'A안' if sl == 'A' else '돌파실패'} 손익 합 {sum(x) / curve[a_][1] * 100:+.0f}% (건수 {len(x)})")
    big = sorted(loss, key=lambda x: x[1])[:5]
    print("    가장 큰 손실 5건:", [(r["sl"], r["sym"], "롱" if r["side"] > 0 else "숏", f"물량 {W['기본 0~10배'](r['z']):.1f}배", f"{r['net']:+.2f}R") for r, _ in big])
    sides = [r["side"] for r, v in loss if v < 0]
    print(f"    손실 건 중 롱 {np.mean(np.array(sides) > 0):.0%} / 숏 {np.mean(np.array(sides) < 0):.0%}")

    print("2. 낙폭 기준 비교 (학습 안 쓴 2.15년, 같은 낙폭에서 낼 수 있는 최대 수익)")
    grid = np.round(np.arange(0.2, 4.01, 0.1), 2)
    out = []
    for name, sc in SCHEMES.items():
        pts = [(k, *run(oos, k, sc)) for k in grid]
        def best(lim):
            ok = [(e, k) for k, e, m in pts if m <= lim]
            return max(ok) if ok else (np.nan, np.nan)
        b40, b50, b60 = best(0.40), best(0.50), best(0.60)
        k50 = b50[1]
        e26, m26 = run(y26, k50, sc) if k50 == k50 else (np.nan, np.nan)
        out.append(dict(방식=name,
                        낙폭40=f"{(b40[0] - 1) * 100:+.0f}% (연 {b40[0] ** (1 / years) - 1:+.0%})" if b40[0] == b40[0] else "-",
                        낙폭50=f"{(b50[0] - 1) * 100:+.0f}% (연 {b50[0] ** (1 / years) - 1:+.0%})" if b50[0] == b50[0] else "-",
                        낙폭60=f"{(b60[0] - 1) * 100:+.0f}% (연 {b60[0] ** (1 / years) - 1:+.0%})" if b60[0] == b60[0] else "-",
                        낙폭50_배율=f"A {0.02 * k50:.1%} / 돌파실패 {0.005 * k50:.2%}" if k50 == k50 else "-",
                        같은배율_2026=f"{(e26 - 1) * 100:+.0f}% (낙폭 {m26:.0%})" if e26 == e26 else "-"))
    pl.Config.set_tbl_rows(20); pl.Config.set_tbl_width_chars(240); pl.Config.set_fmt_str_lengths(40)
    print(pl.DataFrame(out))


if __name__ == "__main__" and os.environ.get("DD_PART") != "3":
    main()


def btc_daily_trend():
    """(close_t, sign(EMA20 − EMA50) of BTC 1D), point-in-time at the daily close; all years (2026 included)."""
    import duckdb
    q = f"""select (epoch_us(open_time)::BIGINT // 86400000000) d, arg_max(close_e8, open_time)/1e8 c
            from read_parquet('{E.LAKE}/BTC/bars_1m/year=202[1-6]/*/*.parquet') group by 1 order by 1"""
    a = duckdb.connect().execute(q).fetchnumpy()
    c = a["c"]; ct = (a["d"] + 1) * 86400 * 10**6
    return ct, np.sign(E.ema(c, 20) - E.ema(c, 50))


def part3():
    """Pre-registered regime rules against the drawdown found in part 1 (90 % of its losses were shorts in
    the 2023-11..2024-01 rally): against-BTC-daily-trend trades ×0.5 (ANTI_HALF) or skipped (ANTI_SKIP),
    for both sleeves or only A; and an equity brake (risk ×0.5 while drawdown > 25 %)."""
    oos, y26 = load()
    ct, tr = btc_daily_trend()
    for r in oos + y26:
        j = np.searchsorted(ct, r["t"], side="right") - 1
        r["anti"] = bool(j >= 0 and tr[j] != 0 and tr[j] != r["side"])
    base = W["기본 0~10배"]
    rules = {"없음": lambda r: 1.0,
             "BTC 일봉 역행 절반(둘 다)": lambda r: 0.5 if r["anti"] else 1.0,
             "BTC 일봉 역행 건너뜀(둘 다)": lambda r: 0.0 if r["anti"] else 1.0,
             "BTC 일봉 역행 절반(A만)": lambda r: 0.5 if r["anti"] and r["sl"] == "A" else 1.0,
             "BTC 일봉 역행 절반(돌파실패만)": lambda r: 0.5 if r["anti"] and r["sl"] == "F" else 1.0}
    years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    print("3. 추세 역행 감액 (같은 낙폭에서 최대 수익; 2026은 학습 구간 낙폭 50% 배율 그대로)")
    for anti in (True, False):
        n = sum(r["anti"] == anti for r in oos)
        print(f"  BTC 일봉 {'역행' if anti else '순행'} 거래 {n}건: 평균 {np.mean([r['net'] for r in oos if r['anti'] == anti]):+.3f}R "
              f"(A {np.mean([r['net'] for r in oos if r['anti'] == anti and r['sl'] == 'A']):+.3f}, 돌파실패 {np.mean([r['net'] for r in oos if r['anti'] == anti and r['sl'] == 'F']):+.3f})")
    grid = np.round(np.arange(0.2, 4.01, 0.1), 2)
    for name, f in list(rules.items()) + [("낙폭 25% 넘으면 절반", None)]:
        def go(rows, k):
            if f is None:
                return brake(rows, 0.02 * k, 0.005 * k)
            rr = [dict(r, z=r["z"]) for r in rows]
            return sim_w(rr, 0.02 * k, 0.005 * k, lambda r: base(r["z"]) * f(r))
        pts = [(k, *go(oos, k)) for k in grid]
        res = []
        for lim in (0.4, 0.5, 0.6):
            ok = [(e, k) for k, e, m in pts if m <= lim]
            res.append(max(ok) if ok else (np.nan, np.nan))
        k50 = res[1][1]; e26, m26 = go(y26, k50)
        print(f"  {name:22s} | 낙폭40 {(res[0][0] - 1) * 100:+6.0f}% | 낙폭50 {(res[1][0] - 1) * 100:+6.0f}% (연 {res[1][0] ** (1 / years) - 1:+.0%}) "
              f"| 낙폭60 {(res[2][0] - 1) * 100:+6.0f}% | 2026 {(e26 - 1) * 100:+.0f}% (낙폭 {m26:.0%})")


def sim_w(rows, ra, rf, wr):
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows)] + [(r["t_exit"], 0, i) for i, r in enumerate(rows)])
    eq = peak = 1.0; mdd = 0.0; opn = {}
    for _, k, i in ev:
        r = rows[i]
        if k == 1:
            opn[i] = eq * (ra if r["sl"] == "A" else rf) * wr(r)
        else:
            eq = max(1e-9, eq + opn.pop(i) * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd


def brake(rows, ra, rf):
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows)] + [(r["t_exit"], 0, i) for i, r in enumerate(rows)])
    eq = peak = 1.0; mdd = 0.0; opn = {}
    for _, k, i in ev:
        r = rows[i]
        if k == 1:
            m = 0.5 if 1 - eq / peak > 0.25 else 1.0
            opn[i] = eq * (ra if r["sl"] == "A" else rf) * W["기본 0~10배"](r["z"]) * m
        else:
            eq = max(1e-9, eq + opn.pop(i) * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd


if __name__ == "__main__" and os.environ.get("DD_PART") == "3":
    part3()
