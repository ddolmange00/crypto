"""거래소 간 데이터로 TIDE 새 축 시험 (2026-10-22, 정민님 "안 쓴 데이터 ㄱㄱ").

체결 테이프(data/lake/tape)·trades_1m 은 2026-08 이후만 있어 백테스트 불가 → 섀도우 전용(시험 안 함).
cross_venue 중 기존 점수에 없는 두 축 (전부 점시간):
  x_byoi  바이비트 OI 24h 변화 − 바이낸스 OI 24h 변화 (oi_funding_*.v1 kind=OI, 시각 = at_us + 행 간격;
          바이낸스 = open_interest_hist_1m available_at). 방향 정렬 = × 진입 방향.
  x_cbp   외부 거래소 일봉 종가 / 같은 날 바이낸스 1분봉 종가 − 1 (cross_venue/candles, 일봉 at_us = 그날 0시 → 다음날 0시에 앎),
          90일 z. 방향 정렬 = × 진입 방향.
  x_cbp7  x_cbp 의 7일 변화(z 아님, 원값 차). 방향 정렬 = × 진입 방향.
사전 등록 채택 규칙: 슬리브(A안·강한신호)마다 IC(스피어만, 항 vs 실현 R) 가 발견(2022-08~2023-12)·검증(2024-01~2025-03)
에서 부호가 같고 |IC| ≥ 0.03 이면 그 슬리브의 tide_s 항 목록에 넣는다(부호는 발견 IC 부호로 뒤집어 맞춤, clip ±2).
그다음 최종 후보(TIDE + 겹침 α=1) 를 한 번 다시 평가한다.

Usage: py -3.12 scripts/research/xvenue_terms.py
"""
import json
import os
import sys

import numpy as np
import polars as pl
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import minimax_tide as MT
from new_data_scan import parquet_1m

H = 3600 * 10**6
DAY = 24 * H
LAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "lake")
SYMS = ("BTC", "ETH", "SOL", "XRP")


def asof(st, sv, t):
    j = np.searchsorted(st, t, side="right") - 1
    return np.where(j >= 0, sv[np.clip(j, 0, None)], np.nan)


def series_for(sym):
    """sym 별 (함수 t → 세 축 원값)."""
    fu = json.load(open(os.path.join(LAKE, "cross_venue", f"oi_funding_{sym.lower()}.v1.json"), encoding="utf-8"))["rows"]
    vkey = "open_interest_base_e8"
    by = sorted([r for r in fu if r["kind"] == "OI" and r["venue"] == "bybit" and r.get(vkey) is not None], key=lambda r: r["at_us"])
    bt = np.array([r["at_us"] for r in by], np.int64)
    bv = np.array([float(r[vkey]) if r.get(vkey) is not None else np.nan for r in by])
    step = int(np.median(np.diff(bt))) if len(bt) > 2 else H
    bt = bt + step  # 구간 끝에 안다고 본다
    E.START, E.END = "2022-08-01", "2026-10-19"
    oi = parquet_1m(os.path.join(E.lake(sym), sym, "open_interest_hist_1m"), ["sum_open_interest_e8"])
    oav = oi["av"].to_numpy(); ov = oi.select(E.real_expr(oi, "sum_open_interest_e8")).to_series().to_numpy()
    cd = json.load(open(os.path.join(LAKE, "cross_venue", f"candles_{sym.lower()}.v1.json"), encoding="utf-8"))["rows"]
    ct = np.array([r["at_us"] for r in cd], np.int64) + DAY
    cc = np.array([r["close_e8"] / 1e8 for r in cd])
    return dict(bt=bt, bv=bv, oav=oav, ov=ov, ct=ct, cc=cc, vkey=vkey, step=step)


def binance_close(sym, ts):
    """바이낸스 1분봉 종가 at 시각 ts (일봉 마감 시각)."""
    import duckdb
    root = E.lake(sym)
    q = f"""select epoch_us(open_time)::BIGINT t, close_e8/1e8 c from read_parquet('{root}/{sym}/bars_1m/year=202[1-6]/*/*.parquet')
            where extract(minute from open_time)=59 and extract(hour from open_time)=23
            qualify row_number() over (partition by open_time order by revision desc)=1 order by 1"""
    d = duckdb.connect().execute(q).fetchnumpy()
    return asof(d["t"] + 60 * 10**6, d["c"], ts)


def build_terms():
    out = {}
    for s in SYMS:
        S = series_for(s)
        cb = binance_close(s, S["ct"])
        prem = S["cc"] / cb - 1
        prem_z = np.full(len(prem), np.nan)
        for i in range(90, len(prem)):
            w = prem[i - 90:i + 1]; w = w[np.isfinite(w)]
            if len(w) > 45 and w.std() > 0:
                prem_z[i] = (prem[i] - w.mean()) / w.std()
        out[s] = dict(S=S, prem_z=prem_z, prem=prem)
        print(s, "바이비트 OI 값 키", S["vkey"], "간격(분)", S["step"] / 60e6, "프리미엄 중앙값", np.nanmedian(prem), flush=True)
    return out


def attach(rows, T):
    res = []
    for r in rows:
        s = r["sym"]; t = r["t"]; sg = 1.0 if r.get("long", True) else -1.0
        if s not in T:
            res.append(dict(r, x_byoi=np.nan, x_cbp=np.nan, x_cbp7=np.nan)); continue
        S = T[s]["S"]
        b0, b1 = asof(S["bt"], S["bv"], np.array([t, t - DAY]))
        n0, n1 = asof(S["oav"], S["ov"], np.array([t, t - DAY]))
        by = (b0 / b1 - 1) - (n0 / n1 - 1) if (b1 and n1 and b1 == b1 and n1 == n1) else np.nan
        pz = asof(S["ct"], T[s]["prem_z"], np.array([t]))[0]
        p0, p7 = asof(S["ct"], T[s]["prem"], np.array([t, t - 7 * DAY]))
        res.append(dict(r, x_byoi=sg * by, x_cbp=sg * pz, x_cbp7=sg * (p0 - p7)))
    return res


def ic_table(rows, label):
    out = []
    for k in ("x_byoi", "x_cbp", "x_cbp7"):
        for nm, (a, b) in (("발견", MT.DISCOVERY), ("검증", MT.VALIDATION)):
            sub = [(r[k], r["net"]) for r in rows if a <= r["t"] < b and r[k] == r[k] and np.isfinite(r[k])]
            ic = stats.spearmanr([x for x, _ in sub], [y for _, y in sub])[0] if len(sub) > 30 else np.nan
            out.append(dict(슬리브=label, 항=k, 구간=nm, n=len(sub), IC=round(float(ic), 3)))
    return out


def main():
    T = build_terms()
    a_rows = [dict(r, sl="A_TP3") for r in pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")).to_dicts()]
    s_rows = [dict(r, sl="ASIG") for r in MT.strong_sleeve_rows(MT.DISCOVERY[0], MT.VALIDATION[1])]
    A = attach(a_rows, T); S = attach(s_rows, T)
    tab = pl.DataFrame(ic_table(A, "A안") + ic_table(S, "강한신호"))
    pl.Config.set_tbl_rows(30)
    print(tab)
    tab.write_csv(os.path.join(E.OUT, "xvenue_terms_ic.csv"))
    keep = {}
    for sl in ("A안", "강한신호"):
        for k in ("x_byoi", "x_cbp", "x_cbp7"):
            v = tab.filter((pl.col("슬리브") == sl) & (pl.col("항") == k))["IC"].to_list()
            if len(v) == 2 and all(x == x for x in v) and np.sign(v[0]) == np.sign(v[1]) and min(abs(v[0]), abs(v[1])) >= 0.03:
                keep.setdefault({"A안": "A_TP3", "강한신호": "ASIG"}[sl], []).append((k, float(np.sign(v[0]))))
    print("채택 축:", keep)
    if keep:
        evaluate(T, keep)


def evaluate(T, keep):
    import exit_overlap_lab as L
    import portfolio_eval as PE
    rows, rows26 = PE.base_rows()
    q0, q26 = L.panels("_dvfix")
    shocks = MT.TP.macro_shocks() if hasattr(MT, "TP") else __import__("tide_panel").macro_shocks()
    R0 = attach(MT.attach_terms(rows, q0, shocks), T); R26 = attach(MT.attach_terms(rows26, q26, shocks), T)
    f9 = MT.tide_mult(5.0, L.SCALL, terms="tide")

    def with_new(R):
        out = []
        for r in R:
            base_terms = MT.SLEEVE_TERMS.get(r["sl"], [])
            extra = keep.get(r["sl"], [])
            vals = [r[k] for k in base_terms] + [float(np.clip(sg * r[k], -2, 2)) if r[k] == r[k] and np.isfinite(r[k]) else 0.0 for k, sg in extra]
            ts = sum(vals) / max(len(vals), 1) if r["sl"] in MT.SLEEVE_TERMS else 0.0
            fs = float(np.clip(1.0 + 1.0 * ts, 0.0, 2.0)) if r["sl"] in L.SCALL else 1.0
            out.append(dict(r, wmul=f9(r) * fs))
        return out
    B, B26 = L.load_bars("oos"), L.load_bars("2026")
    t1, t2 = L.tide_rows(rows, rows26, q0, q26)
    c1 = L.apply_overlap(t1, L.clusters(t1, B, 48, 0.015), 1.0); c2 = L.apply_overlap(t2, L.clusters(t2, B26, 48, 0.015), 1.0)
    L.show("최종 후보", c1, c2, caps=(0.5, 0.6))
    n1, n2 = with_new(R0), with_new(R26)
    d1 = L.apply_overlap(n1, L.clusters(n1, B, 48, 0.015), 1.0); d2 = L.apply_overlap(n2, L.clusters(n2, B26, 48, 0.015), 1.0)
    L.show("최종 후보 + 거래소 간 축", d1, d2, caps=(0.5, 0.6))
    bs = PE.block_bootstrap(c1, [("최종", c1, 0.6), ("+거래소간", d1, 0.6)])
    print({k: {a: round(b, 3) for a, b in v.items()} for k, v in bs.items()})


if __name__ == "__main__":
    main()
