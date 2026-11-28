"""박스 끝 매매 필터 시험 (2026-10-25, 정민님 "진짜 트레이더들이 쓰는 박스·지지선·빗각을 수집해서 정교화").
조사(유튜브·X·블로그 실무자 규칙)에서 나온 필터를 기존 '박스 끝 첫 닿음' 사건(terdien_v2_range)에 얹어
비용 전(gross)·비용 후(net) R 이 0 에서 벗어나는지 먼저 본다. 벗어나는 규칙만 생성기·학습 단계로 간다.
  시험 횟수 감쇠(R2): 같은 끝을 직전 N 봉 안에서 몇 번째로 시험하는가(0 = 첫 시험).  # Daan·흑냠냠·인범
  좁은 박스(R1 비고): 폭 < 5 ATR 이면 반전 대신 돌파만 한다는 규칙 → 폭 구간별로 본다.  # Data Trader
  상위 추세: 4H EMA300(≈ 일봉 EMA50) 쪽 방향이면 순방향.
  하위 TF 복귀 확인(R1·R5 진입): 닿은 뒤 15분 봉이 박스 안 마감 + 직전 3봉 고가 돌파(숏은 거울상) 때 진입,
    손절 = 닿은 구간 극값 − 0.25 ATR(4H). 최소 손절폭 FLOOR·ATR(4H) — 손절이 너무 좁으면 비용/R 이 커져 무조건 진다.  # 불장단타왕·나씨TV·코인필
수치 상수 # unverified initial. 메이저 12종 · 4H 박스. 시도는 trials.jsonl.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_range_filters.py [FLOOR]
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2 as V
import terdien_v2_panel as P

N, ZONE, W_MIN, W_MAX, HOLD, TF, LTF, K_CONF = 48, 0.15, 3.0, 12.0, 48, 240, 15, 16
FLOOR = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0


def build(sym, seg):
    E.START, E.END = P.SEGS[seg]
    m1 = E.load_1m(sym)
    b = P.resample(m1, TF); s = P.resample(m1, LTF)
    lo = int(np.datetime64(P.SEGS[seg][0]).astype("datetime64[us]").astype(np.int64))
    return m1, b, s, E.wilder_atr(b, 14), lo


def events(sym, seg):
    m1, b, s, a, lo = build(sym, seg)
    h, l, c = (b[k].to_numpy().astype(float) for k in ("h", "l", "c")); tb = b["close_t"].to_numpy()
    ema = E.ema(c, 300)
    sh, sl_, sc = (s[k].to_numpy().astype(float) for k in ("h", "l", "c")); st = s["close_t"].to_numpy()
    rows = []
    for i in range(N + 1, len(b)):
        if tb[i] < lo or not (a[i] > 0):
            continue
        H = h[i - N:i].max(); L = l[i - N:i].min(); W = H - L
        if not (W_MIN <= W / a[i] <= W_MAX) or not (L < c[i] < H):
            continue
        for long in (True, False):
            z = L + ZONE * W if long else H - ZONE * W
            touch = (l[i] <= z and l[i - 1] > z) if long else (h[i] >= z and h[i - 1] < z)
            if not touch:
                continue
            seg_ = slice(i - N, i)  # 같은 끝을 직전 N 봉 안에서 시험한 횟수(진입 = 구역 밖 → 안)
            inn = (l[seg_] <= z) if long else (h[seg_] >= z)
            tests = int((inn[1:] & ~inn[:-1]).sum())
            trend = 1 if (c[i] - ema[i]) * (1 if long else -1) > 0 else -1
            d = 1 if long else -1
            edge = L if long else H
            # 기본(즉시) 진입: 4H 마감, 손절 = 박스 밖 0.5 ATR
            base = dict(sym=sym, t=int(tb[i]), long=long, c=c[i], atr=a[i], tests=tests, wid=W / a[i], trend=trend,
                        mid=L + 0.5 * W, far=(H - 0.1 * W) if long else (L + 0.1 * W))
            rows.append(dict(base, mode="즉시", stop=edge - d * 0.5 * a[i]))
            # 15분 복귀 확인
            j = np.searchsorted(st, tb[i], side="right")  # 4H 마감 뒤 첫 15분 봉
            ext = l[i] if long else h[i]
            for k in range(j, min(j + K_CONF, len(st))):
                ext = min(ext, sl_[k]) if long else max(ext, sh[k])
                if (sc[k] - edge) * d < -0.5 * a[i]:  # 박스 밖으로 0.5 ATR 넘게 마감 = 이탈, 취소
                    break
                if k >= 3 and (sc[k] - edge) * d > 0 and (sc[k] - (sh[k - 3:k].max() if long else sl_[k - 3:k].min())) * d > 0:
                    if (sc[k] - (L + 0.5 * W)) * d >= 0:  # 진입가가 EQ 를 넘었으면 건너뜀(R1 비고)
                        break
                    rows.append(dict(base, mode="15분확인", t=int(st[k]), c=sc[k], stop=ext - d * 0.25 * a[i]))
                    break
    return pl.DataFrame(rows) if rows else None


def trade(ev, seg, target):
    out = []
    for sym in ev["sym"].unique().to_list():
        s = ev.filter(pl.col("sym") == sym).sort("t")
        E.START, E.END = P.SEGS[seg]
        m = E.load_1m(sym); mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
        c = s["c"].to_numpy(); lg = s["long"].to_numpy(); d = np.where(lg, 1.0, -1.0); a = s["atr"].to_numpy()
        sd = np.maximum((c - s["stop"].to_numpy()) * d, FLOOR * a)
        td = np.maximum((s[target].to_numpy() - c) * d, 0.1 * a)
        tk, pin, pout, why, te = V.simulate(mt, mo, mh, ml, mc, s["t"].to_numpy(), lg, a, 2.0, 4.0, HOLD * TF, 0, 1.0, 0.0, 0.0, 0, sd, td)
        out.append(s.with_columns(taken=pl.Series(tk), ret=pl.Series((pout - pin) / pin * d), risk=pl.Series(sd / pin)).filter(pl.col("taken")))
    return pl.concat(out).with_columns(gross=pl.col("ret") / pl.col("risk"), net=(pl.col("ret") - V.COST) / pl.col("risk"),
                                       cost_r=V.COST / pl.col("risk"))


def table(tr, by):
    g = tr.group_by(by).agg(n=pl.len(), gross=pl.col("gross").mean().round(3), net=pl.col("net").mean().round(3),
                            t=(pl.col("net").mean() / (pl.col("net").std() / pl.len().sqrt())).round(2),
                            cost_r=pl.col("cost_r").median().round(3)).sort(by)
    for r in g.iter_rows(named=True):
        print("   " + " · ".join(f"{k}={r[k]}" for k in g.columns))


def main():
    res = {}
    for seg in ("dev", "recent"):
        ev = pl.concat([e for s in P.MAJOR if (e := events(s, seg)) is not None])
        ev = ev.with_columns(test_b=pl.col("tests").clip(0, 2), wid_b=pl.col("wid").cut([5, 8]).cast(pl.Utf8))
        for target in ("mid", "far"):
            tr = trade(ev, seg, target)
            print(f"\n[{seg}] 목표 {target} · 최소 손절 {FLOOR} ATR")
            for by in (["mode"], ["mode", "test_b"], ["mode", "wid_b"], ["mode", "trend"]):
                print(f"  ── {'·'.join(by)}"); table(tr, by)
            best = tr.filter((pl.col("mode") == "15분확인") & (pl.col("test_b") == 0) & (pl.col("trend") == 1))
            print(f"  ── 결합(15분확인·첫 시험·순추세) n={best.height} gross {best['gross'].mean():+.3f} net {best['net'].mean():+.3f}")
            res[f"{seg}_{target}"] = {m: float(tr.filter(pl.col("mode") == m)["net"].mean()) for m in ("즉시", "15분확인")}
    V.record_trial("range_filters", dict(floor=FLOOR, n=N, zone=ZONE, k_conf=K_CONF, univ="major"), res)


if __name__ == "__main__":
    main()
