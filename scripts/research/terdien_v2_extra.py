"""새 정보원 4H 특성 (2026-10-25, fetch_extra.py 산출물 → 4H 봉 마감 시각 특성). 모든 값은 그 4H 봉 마감까지 끝난 5분 봉만 쓴다.
접두어: xd_ = 방향성(돌파 방향으로 부호 정렬 대상 → a_xd_*), xn_ = 방향 없음.
  현물·선물(spot_5m + 선물 1분봉):
    xd_basis      선물 종가 ÷ 현물 종가 − 1 (bp) · xd_basis_c6 · xd_basis_c42 (1일 · 1주 변화) · xd_basis_z (직전 360봉 z)
    xd_scvd4/24   현물 테이커 순매수 ÷ 현물 거래대금(4H · 24H) · xd_pcvd24 선물 같은 값 · xd_cvd_div = xd_scvd24 − xd_pcvd24(현물이 선물보다 더 사는가)
    xn_spot_share 현물 거래대금 ÷ (현물 + 선물), 24H · xn_spot_share_c42
  체결 크기(flow_5m, 선물 aggTrades):
    xd_whale4/24  (b2+b3 − s2−s3) ÷ (b2+b3+s2+s3) — 10만 USDT 이상 체결의 순매수 비율 · xd_retail24 = (b0 − s0) ÷ (b0 + s0)
    xd_whale_retail = xd_whale24 − xd_retail24(큰손과 개미의 엇갈림) · xn_big_share24 = 큰 체결 비중 · xn_mega_z = 100만+ 체결 수 z(360봉)
  호가 깊이(depth_5m, 2023-01~):
    xd_book1/5    (매수 잔량 − 매도 잔량) ÷ 합, ±1 % · ±5 %, 4H 평균 · xd_book1_c6
구간: 패널 구간(P.SEGS dev · recent)마다 [시작 − 60일 워밍업, 끝) 행만 읽는다 — 홀드아웃(test 창)은 새 자료도 보지 않는다.
캐시: data/research_v3/terdien_v2/extra_feat/<seg>_<SYM>.parquet (원천 파일 목록이 바뀌면 다시 만든다).
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import terdien_v2_panel as P

SRC = os.path.join(E.ROOT, "data", "research_v3", "extra")
CACHE = os.path.join(P.OUT, "extra_feat")
H4 = 240 * 60 * 10**6
Z = 360


def parts(kind, sym):
    d = os.path.join(SRC, f"{kind}_5m", sym)
    fs = sorted(f for f in os.listdir(d) if f.endswith(".parquet")) if os.path.isdir(d) else []
    return [os.path.join(d, f) for f in fs]


def to4h(df, aggs):
    return df.with_columns(t=(pl.col("t") // H4 + 1) * H4).group_by("t").agg(aggs).sort("t")


def z(col, n=Z):
    return (pl.col(col) - pl.col(col).rolling_mean(n, min_samples=n // 2)) / pl.col(col).rolling_std(n, min_samples=n // 2)


def read(kind, sym, lo, hi):
    ps = [p for p in parts(kind, sym) if lo[:7] <= os.path.basename(p)[:7] <= hi[:7]]
    return pl.concat([pl.read_parquet(p) for p in ps]).filter(pl.col("t").is_between(us(lo), us(hi), closed="left")) if ps else None


def us(day):
    return int(np.datetime64(day).astype("datetime64[us]").astype(np.int64))


def build(sym, seg):
    os.makedirs(CACHE, exist_ok=True)
    E.START, E.END = P.SEGS[seg]; lo = str(np.datetime64(E.START) - np.timedelta64(E.WARMUP_DAYS, "D")); hi = E.END
    fn = os.path.join(CACHE, f"{seg}_{sym}.parquet"); sig = "|".join(os.path.basename(p) for k in ("spot", "flow", "depth") for p in parts(k, sym))
    if os.path.exists(fn) and pl.read_parquet_schema(fn) and os.path.exists(fn + ".sig") and open(fn + ".sig").read() == sig:
        return pl.read_parquet(fn)
    out = None
    s = read("spot", sym, lo, hi)
    if s is not None:
        s = to4h(s, [pl.col("c").last().alias("sc"), pl.col("qv").sum().alias("sqv"), pl.col("tbqv").sum().alias("stb")])
        m = E.load_1m(sym).with_columns(qv=pl.col("v") * pl.col("c"), tq=pl.col("tb") * pl.col("c"))
        f = to4h(m, [pl.col("c").last().alias("pc"), pl.col("qv").sum().alias("pqv"), pl.col("tq").sum().alias("ptb")])
        x = f.join(s, on="t", how="inner").sort("t")
        r6 = lambda c: pl.col(c).rolling_sum(6, min_samples=6)
        x = x.with_columns(xd_basis=(pl.col("pc") / pl.col("sc") - 1) * 1e4,
                           xd_scvd4=(2 * pl.col("stb") - pl.col("sqv")) / pl.col("sqv"),
                           xd_scvd24=(2 * r6("stb") - r6("sqv")) / r6("sqv"), xd_pcvd24=(2 * r6("ptb") - r6("pqv")) / r6("pqv"),
                           xn_spot_share=r6("sqv") / (r6("sqv") + r6("pqv")))
        x = x.with_columns(xd_basis_c6=pl.col("xd_basis") - pl.col("xd_basis").shift(6), xd_basis_c42=pl.col("xd_basis") - pl.col("xd_basis").shift(42),
                           xd_basis_z=z("xd_basis"), xd_cvd_div=pl.col("xd_scvd24") - pl.col("xd_pcvd24"),
                           xn_spot_share_c42=pl.col("xn_spot_share") - pl.col("xn_spot_share").shift(42))
        out = x.select("t", *[c for c in x.columns if c.startswith(("xd_", "xn_"))])
    g = read("flow", sym, lo, hi)
    if g is not None:
        g = to4h(g, [pl.col(c).sum() for c in ("b0", "b1", "b2", "b3", "s0", "s1", "s2", "s3", "nb3", "ns3", "n")])
        r6 = lambda c: pl.col(c).rolling_sum(6, min_samples=6)
        big_b = pl.col("b2") + pl.col("b3"); big_s = pl.col("s2") + pl.col("s3")
        g = g.with_columns(bb=big_b, bs=big_s, tot=sum(pl.col(c) for c in ("b0", "b1", "b2", "b3", "s0", "s1", "s2", "s3")), mega=pl.col("nb3") + pl.col("ns3"))
        g = g.with_columns(xd_whale4=(pl.col("bb") - pl.col("bs")) / (pl.col("bb") + pl.col("bs")),
                           xd_whale24=(r6("bb") - r6("bs")) / (r6("bb") + r6("bs")), xd_retail24=(r6("b0") - r6("s0")) / (r6("b0") + r6("s0")),
                           xn_big_share24=(r6("bb") + r6("bs")) / r6("tot"), xn_mega_z=z("mega"))
        g = g.with_columns(xd_whale_retail=pl.col("xd_whale24") - pl.col("xd_retail24"))
        g = g.select("t", *[c for c in g.columns if c.startswith(("xd_", "xn_"))])
        out = g if out is None else out.join(g, on="t", how="full", coalesce=True)
    d = read("depth", sym, lo, hi)
    if d is not None:
        d = d.with_columns(i1=(pl.col("d1") - pl.col("a1")) / (pl.col("d1") + pl.col("a1")),
                                                                    i5=(pl.col("d5") - pl.col("a5")) / (pl.col("d5") + pl.col("a5")))
        d = to4h(d, [pl.col("i1").mean().alias("xd_book1"), pl.col("i5").mean().alias("xd_book5")]).with_columns(
            xd_book1_c6=pl.col("xd_book1") - pl.col("xd_book1").shift(6))
        out = d if out is None else out.join(d, on="t", how="full", coalesce=True)
    if out is None:
        return None
    out = out.sort("t").with_columns(pl.col(c).cast(pl.Float32) for c in out.columns if c != "t")
    out.write_parquet(fn, compression="zstd"); open(fn + ".sig", "w").write(sig)
    return out


def join(d, seg):
    """4H 패널(t = 봉 마감)에 같은 t 의 새 특성을 붙인다(메이저만 있음 — 나머지는 비어 있음)."""
    xs = []
    for sym in d["sym"].unique().to_list():
        x = build(sym, seg)
        if x is not None:
            xs.append(x.with_columns(sym=pl.lit(sym)))
    if not xs:
        return d
    return d.join(pl.concat(xs, how="diagonal_relaxed"), on=["sym", "t"], how="left")


if __name__ == "__main__":
    for sym in sys.argv[1:] or P.MAJOR:
        for seg in ("dev", "recent"):
            x = build(sym, seg)
            print(seg, sym, None if x is None else (x.height, x.select(pl.all().exclude("t").null_count()).row(0)))
