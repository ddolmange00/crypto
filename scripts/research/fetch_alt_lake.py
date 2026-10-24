"""Research-only download of extra major alts from Binance public historical data (data.binance.vision — static public
market-data files, no account / order / signed endpoint; AGENTS §2) (2026-10-22, 정민님 "필요하면 다른 알트에도 해보고").
Writes a lake-shaped copy under data/research_v3/alt_lake/binance_um/<SYM>/{bars_1m, funding_1m, open_interest_hist_1m,
positioning_1m}/year=YYYY/month=MM/part.parquet with the lake's column names, so the research scripts read alts exactly like
the core symbols (edge_scan.lake(sym)). The production lake and CORE_SYMBOLS are untouched; nothing here trades.
metrics (5-minute) → OI and positioning, available_at = create_time + 5 min (conservative). bars available_at = open + 60 s."""
import concurrent.futures as cf
import io, os, sys, time, urllib.request, zipfile
from datetime import date, timedelta
import polars as pl

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
OUT = os.path.join(ROOT, "data", "research_v3", "alt_lake", "binance_um")
BASE = "https://data.binance.vision/data/futures/um"
UA = {"User-Agent": "crypto-research/1"}


def get(url, tries=3):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(1 + k)
        except Exception:  # noqa: BLE001 — network hiccup, retry
            time.sleep(1 + k)
    return None


def csv_of(blob):
    z = zipfile.ZipFile(io.BytesIO(blob)); raw = z.open(z.namelist()[0]).read()
    first = raw.split(b"\n", 1)[0]
    has_header = not first[:1].isdigit()
    return pl.read_csv(io.BytesIO(raw), has_header=has_header, infer_schema_length=10000)


def months(a, b):
    y, m = a
    while (y, m) <= b:
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def write_parts(df, sym, kind, tcol):
    df = df.with_columns(_y=pl.col(tcol).dt.year(), _m=pl.col(tcol).dt.month())
    for (y, m), g in df.group_by(["_y", "_m"]):
        d = os.path.join(OUT, sym, kind, f"year={y}", f"month={m:02d}"); os.makedirs(d, exist_ok=True)
        g.drop(["_y", "_m"]).sort(tcol).write_parquet(os.path.join(d, "part-research-0001.parquet"))


def bars(sym, start=(2021, 6), end=(2026, 9), daily_to=date(2026, 10, 19)):
    urls = [f"{BASE}/monthly/klines/{sym}USDT/1m/{sym}USDT-1m-{y}-{m:02d}.zip" for y, m in months(start, end)]
    d = date(end[0] + (end[1] == 12), end[1] % 12 + 1, 1)
    while d <= daily_to:
        urls.append(f"{BASE}/daily/klines/{sym}USDT/1m/{sym}USDT-1m-{d.isoformat()}.zip"); d += timedelta(days=1)
    with cf.ThreadPoolExecutor(6) as ex:
        blobs = list(ex.map(get, urls))
    frames = []
    for b in blobs:
        if not b:
            continue
        c = csv_of(b); c.columns = ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"][:len(c.columns)]
        frames.append(c.select([pl.col(x).cast(pl.Float64) for x in ("open_time", "open", "high", "low", "close", "volume", "quote_volume", "count", "taker_buy_volume")]))
    df = pl.concat(frames).unique("open_time").sort("open_time")
    e8 = lambda x: (pl.col(x) * 1e8).round(0).cast(pl.Int64)
    df = df.select(open_time=pl.from_epoch(pl.col("open_time").cast(pl.Int64), time_unit="ms").dt.replace_time_zone("UTC").dt.cast_time_unit("us"),
                   revision=pl.lit(0, pl.Int32), open_e8=e8("open"), high_e8=e8("high"), low_e8=e8("low"), close_e8=e8("close"),
                   volume_e8=e8("volume"), quote_volume_e8=e8("quote_volume"), trade_count=pl.col("count").cast(pl.Int64), taker_buy_volume_e8=e8("taker_buy_volume"))
    df = df.with_columns(available_at=pl.col("open_time") + pl.duration(seconds=60))
    write_parts(df, sym, "bars_1m", "open_time")
    return df.height


def funding(sym, start=(2021, 6), end=(2026, 9)):
    urls = [f"{BASE}/monthly/fundingRate/{sym}USDT/{sym}USDT-fundingRate-{y}-{m:02d}.zip" for y, m in months(start, end)]
    with cf.ThreadPoolExecutor(6) as ex:
        blobs = list(ex.map(get, urls))
    frames = [csv_of(b) for b in blobs if b]
    df = pl.concat([f.select(pl.col(f.columns[0]).cast(pl.Int64).alias("t"), pl.col(f.columns[-1]).cast(pl.Float64).alias("r")) for f in frames]).unique("t").sort("t")
    df = df.select(funding_time=pl.from_epoch("t", time_unit="ms").dt.replace_time_zone("UTC").dt.cast_time_unit("us"), revision=pl.lit(0, pl.Int32),
                   funding_rate_e8=(pl.col("r") * 1e8).round(0).cast(pl.Int64))
    write_parts(df, sym, "funding_1m", "funding_time")
    return df.height


def metrics(sym, start=date(2021, 12, 1), end=date(2026, 10, 19)):
    urls = []; d = start
    while d <= end:
        urls.append(f"{BASE}/daily/metrics/{sym}USDT/{sym}USDT-metrics-{d.isoformat()}.zip"); d += timedelta(days=1)
    with cf.ThreadPoolExecutor(8) as ex:
        blobs = list(ex.map(get, urls))
    frames = []
    for b in blobs:
        if not b:
            continue
        c = csv_of(b)
        frames.append(c.select(pl.col("create_time").cast(pl.Utf8), *[pl.col(x).cast(pl.Float64, strict=False) for x in ("sum_open_interest", "sum_toptrader_long_short_ratio", "count_long_short_ratio")]))
    df = pl.concat(frames).with_columns(open_time=pl.col("create_time").str.to_datetime("%Y-%m-%d %H:%M:%S", time_zone="UTC").dt.cast_time_unit("us")).unique("open_time").sort("open_time")
    df = df.with_columns(available_at=pl.col("open_time") + pl.duration(minutes=5), revision=pl.lit(0, pl.Int32))
    write_parts(df.select("open_time", "available_at", "revision", sum_open_interest_e8=(pl.col("sum_open_interest") * 1e8).round(0).cast(pl.Int64)), sym, "open_interest_hist_1m", "open_time")
    write_parts(df.select("open_time", "available_at", "revision", top_position_long_short_ratio_e8=(pl.col("sum_toptrader_long_short_ratio") * 1e8).round(0).cast(pl.Int64),
                          global_long_short_ratio_e8=(pl.col("count_long_short_ratio") * 1e8).round(0).cast(pl.Int64)), sym, "positioning_1m", "open_time")
    return df.height


if __name__ == "__main__":
    for sym in sys.argv[1:] or ["DOGE", "ADA", "AVAX", "LINK"]:
        t0 = time.time()
        print(sym, "bars", bars(sym), "funding", funding(sym), "metrics", metrics(sym), f"{time.time() - t0:.0f}s", flush=True)
