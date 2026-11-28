"""연구용 새 정보원 수집 (2026-10-25, 정민님 "새 정보원 추가해도 좋다 · 포맷 제대로 정해서 · 엔진에 필요 없으면 연구 끝나고 지움").
Binance Vision 공개 아카이브(GET 전용, crypto_etl ArchiveClient — 허용 호스트 2개 외 거부, CHECKSUM sha256 검증)에서 받아
**원본 zip 은 처리 즉시 삭제**하고 5분 단위 특성만 남긴다.

저장 형식(종목 · 월 단위 Parquet zstd, 재시작 가능): data/research_v3/extra/<데이터>/<SYM>/<YYYY-MM>.parquet
  spot_5m  : 현물 1분봉 → 5분. t(int64, 봉 시작 µs) · o h l c(float64) · v · qv · tbv · tbqv(float32, 기준·호가 통화량과 테이커 매수분) · n(int32 체결 수)
  flow_5m  : 선물 aggTrades → 5분 체결 크기별 매수·매도 호가통화량. b0..b3 · s0..s3(float32, 체결 명목 <1만 · 1만~10만 · 10만~100만 · ≥100만 USDT)
             · nb3 · ns3(int32, 100만 USDT 이상 체결 수) · n(int32)
  depth_5m : 선물 bookDepth(2023-01~) → 5분 마지막 스냅샷의 ±1 · ±2 · ±5 % 누적 호가 명목(float32 a1 a2 a5 · d1 d2 d5)
보존: 연구용(만료 2026-12-31). 엔진에 채택된 특성만 엔진 수집 경로로 옮기고 나머지는 연구 종료 후 삭제.
사용: python/.venv/Scripts/python.exe scripts/research/fetch_extra.py <spot|flow|depth> [SYM ...]
"""
import hashlib
import io
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python" / "src"))
from crypto_etl.sources.binance_archive import OBJECT_URL, ArchiveClient, fetch_listing  # noqa: E402

MAJOR = ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "TRX", "LINK", "AVAX", "LTC", "BCH", "DOT"]
OUT = ROOT / "data" / "research_v3" / "extra"
FROM = os.environ.get("FX_FROM", "2021-06")
UNTIL = os.environ.get("FX_UNTIL", "9999-12")
BIN = 5 * 60 * 10**6  # 5분(µs)
EDGES = (1e4, 1e5, 1e6)  # 체결 명목 구간 경계(USDT) # unverified initial
MIN_FREE_GB = 40
# 월 파일이 아직 없는 최근 달은 일 파일로 메운다(그 달 파일은 받은 날까지만 — 연구 창 끝 2026-10-20 이전이면 충분)
DAILY = {"spot": "data/spot/daily/klines/{p}/1m/", "flow": "data/futures/um/daily/aggTrades/{p}/"}
PREFIX = {"spot": "data/spot/monthly/klines/{p}/1m/", "flow": "data/futures/um/monthly/aggTrades/{p}/", "depth": "data/futures/um/daily/bookDepth/{p}/"}


def to_us(col):
    """ms(13자리) · µs(16자리) 혼재(현물 2025-01~ µs) → µs."""
    return pl.when(pl.col(col) > 10**14).then(pl.col(col)).otherwise(pl.col(col) * 1000).cast(pl.Int64)


def spot(csv):
    cols = ["ot", "o", "h", "l", "c", "v", "ct", "qv", "n", "tbv", "tbqv", "ig"]
    d = pl.read_csv(csv, has_header=False, new_columns=cols, schema_overrides={k: pl.Float64 for k in cols[1:6] + ["qv", "tbv", "tbqv"]} | {"ot": pl.Int64, "ct": pl.Int64, "n": pl.Int64})
    d = d.with_columns(t=(to_us("ot") // BIN * BIN))
    return (d.group_by("t").agg(o=pl.col("o").first(), h=pl.col("h").max(), l=pl.col("l").min(), c=pl.col("c").last(),
                                v=pl.col("v").sum().cast(pl.Float32), qv=pl.col("qv").sum().cast(pl.Float32), tbv=pl.col("tbv").sum().cast(pl.Float32),
                                tbqv=pl.col("tbqv").sum().cast(pl.Float32), n=pl.col("n").sum().cast(pl.Int32)).sort("t"))


def flow(path):
    with open(path, "rb") as f:
        head = f.readline()
    hdr = head[:1].isalpha()
    cols = ["id", "p", "q", "f", "l", "tt", "m"]
    lf = pl.scan_csv(path, has_header=hdr, new_columns=cols, schema_overrides={"p": pl.Float64, "q": pl.Float64, "tt": pl.Int64, "m": pl.Utf8})
    x = lf.select(t=(to_us("tt") // BIN * BIN), nv=pl.col("p") * pl.col("q"), buy=pl.col("m").str.to_lowercase() == "false")
    k = pl.when(pl.col("nv") < EDGES[0]).then(0).when(pl.col("nv") < EDGES[1]).then(1).when(pl.col("nv") < EDGES[2]).then(2).otherwise(3)
    x = x.with_columns(k=k)
    agg = [pl.col("nv").filter((pl.col("buy") == b) & (pl.col("k") == i)).sum().cast(pl.Float32).alias(f"{'b' if b else 's'}{i}") for b in (True, False) for i in range(4)]
    agg += [((pl.col("k") == 3) & pl.col("buy")).sum().cast(pl.Int32).alias("nb3"), ((pl.col("k") == 3) & ~pl.col("buy")).sum().cast(pl.Int32).alias("ns3"),
            pl.len().cast(pl.Int32).alias("n")]
    return x.group_by("t").agg(agg).sort("t").collect(engine="streaming")


def depth(csv):
    d = pl.read_csv(csv, schema_overrides={"percentage": pl.Float64, "depth": pl.Float64, "notional": pl.Float64})
    d = d.with_columns(ts=pl.col("timestamp").str.to_datetime().dt.epoch("us")).with_columns(t=pl.col("ts") // BIN * BIN)
    last = d.group_by("t").agg(pl.col("ts").max().alias("tl"))
    d = d.join(last, on="t").filter(pl.col("ts") == pl.col("tl"))
    w = d.pivot(on="percentage", index="t", values="notional", aggregate_function="last")
    pick = {"a1": "1.0", "a2": "2.0", "a5": "5.0", "d1": "-1.0", "d2": "-2.0", "d5": "-5.0"}
    return w.select("t", *[pl.col(v).cast(pl.Float32).alias(k) if v in w.columns else pl.lit(None, pl.Float32).alias(k) for k, v in pick.items()]).sort("t")


def period(key):
    stem = key.rsplit("/", 1)[1][:-4]
    return stem.split("-", 2)[-1] if "bookDepth" not in key else stem[-10:]


def run(kind, syms):
    c = ArchiveClient()
    for sym in syms:
        pair = f"{sym}USDT"; out = OUT / f"{kind}_5m" / sym; out.mkdir(parents=True, exist_ok=True)
        objs = {x.key: x for x in fetch_listing(c, PREFIX[kind].format(p=pair))}
        zips = sorted(k for k in objs if k.endswith(".zip") and FROM <= period(k)[:7] <= UNTIL)
        months = {}
        for k in zips:  # bookDepth 는 일 단위 → 월로 묶어 저장
            months.setdefault(period(k)[:7], []).append(k)
        if kind in DAILY:
            have = set(months)
            for k in sorted(x.key for x in fetch_listing(c, DAILY[kind].format(p=pair))):
                if k.endswith(".zip") and FROM <= period(k)[:7] <= UNTIL and period(k)[:7] not in have:
                    months.setdefault(period(k)[:7], []).append(k)
        for m, keys in sorted(months.items()):
            dst = out / f"{m}.parquet"; lock = out / f"{m}.lock"
            if dst.exists():
                continue
            try:  # 병렬 수집 작업끼리 같은 달을 동시에 처리하지 않게(배타 생성)
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
            except FileExistsError:
                continue
            free = os.statvfs(OUT).f_bavail * os.statvfs(OUT).f_frsize / 1e9 if hasattr(os, "statvfs") else __import__("shutil").disk_usage(OUT).free / 1e9
            if free < MIN_FREE_GB:
                raise SystemExit(f"디스크 여유 {free:.0f}GB < {MIN_FREE_GB}GB — 중단")
            parts = []; t0 = time.time(); nbytes = 0
            for k in keys:
                want = c.fetch_bytes(f"{OBJECT_URL}/{k}.CHECKSUM")[0].decode().split()[0]
                with tempfile.TemporaryDirectory(prefix="fx_", dir=OUT) as td:
                    zp = Path(td) / "a.zip"
                    sha, n, _ = c.fetch_to_file(f"{OBJECT_URL}/{k}", zp); nbytes += n
                    if sha != want:
                        raise SystemExit(f"CHECKSUM 불일치 {k}")
                    with zipfile.ZipFile(zp) as z:
                        name = z.namelist()[0]
                        if kind == "flow":
                            z.extract(name, td)
                        else:
                            parts.append((spot if kind == "spot" else depth)(io.BytesIO(z.read(name))))
                    if kind == "flow":  # 압축 원본은 풀자마자 지우고(디스크 절약) 펼친 CSV 를 흘려 읽은 뒤 임시 폴더째 삭제
                        zp.unlink(); parts.append(flow(str(Path(td) / name)))
            df = pl.concat(parts).sort("t")
            if kind == "flow":  # 월 경계의 같은 5분 봉(드묾) 합치기는 불필요 — 월 파일은 시각으로 겹치지 않음
                pass
            tmp = dst.with_suffix(".part")
            df.write_parquet(tmp, compression="zstd", compression_level=9); os.replace(tmp, dst); lock.unlink()
            print(f"{kind} {sym} {m}: {df.height:,}행 · 원본 {nbytes/1e6:.0f}MB → {dst.stat().st_size/1e6:.2f}MB · {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    syms = sys.argv[2:] or MAJOR
    if os.environ.get("FX_REVERSE") == "1":  # 병렬 두 번째 작업은 뒤 종목부터
        syms = syms[::-1]
    run(sys.argv[1], syms)
