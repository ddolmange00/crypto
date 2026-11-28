"""Desk feed producer — history and derived views the read-only desk needs beyond the live readmodel.

Writes `data/runtime_v3/deskfeed/{market.json, sym/<SYM>.json}` (ARCHITECTURE §3-2 row z): one snapshot per file,
atomic tmp+replace, nothing appended. The desk merges these with the live readmodel axes (`/api/v1/rm/*`).

Sources (all read-only):
  lake parquet/JSON (bars, OI, funding, long/short, macro, sentiment, liquidity, options DVOL)
  Binance USDⓈ-M public GET (klines, openInterestHist, globalLongShortAccountRatio, fundingRate) — fills the
    window the lake has not sealed yet. No account/order/signed endpoint (AGENTS §2).
  Deribit public option book summary · CoinGecko public global · ForexFactory weekly JSON · Kalshi public markets.

Derived (desk proposal, not engine output): level hierarchy (1y 4H VPVR nodes + D1/W1 swing clusters),
short-term levels, BTC option analytics (per-strike OI/net gamma, gamma flip, max pain, ATM IV, 25Δ skew),
alt-season inputs, macro release history with BTC reaction.

Slow parts (3-year D1, 1-year VPVR, hierarchy, macro reaction) are recomputed when older than SLOW_MAX_AGE_S;
fast parts (recent bars, public fills, options, dominance) every run. Scheduled by the commander job
`crypto-desk-feed` (every 5 min).
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
LAKE = ROOT / "data" / "lake"
OUT = ROOT / "data" / "runtime_v3" / "deskfeed"
SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
DIGITS = {"BTC": 1, "ETH": 2, "SOL": 2, "BNB": 2, "XRP": 4}
SLOW_MAX_AGE_S = 3600
CAP_BYTES = 40 * 1024 * 1024  # row z: whole feed ≤ 40MB, oversize snapshot is refused (kept previous)
UA = {"User-Agent": "crypto-desk-feed/1"}
now = time.time()


def get(url: str, timeout: int = 20):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout))


def write_atomic(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False, default=float).encode("utf-8")
    if len(data) > CAP_BYTES // 4:
        raise RuntimeError(f"{path.name}: {len(data)} bytes over per-file cap")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return len(data)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ── units ──
def real_units(name: str, dtype: pl.DataType) -> pl.Expr:
    """Lake `*_e8` columns come in two encodings: Int64 = value × 1e8 (prices, funding, ratios) and
    Decimal(38, 8) = the value itself (volumes, OI, CVD). Dividing a Decimal column by 1e8 made every
    lake-sourced volume/OI 1e8× too small (2026-10-12, crypto-a6 finding)."""
    expr = pl.col(name).cast(pl.Float64)
    return expr if isinstance(dtype, pl.Decimal) else expr.truediv(1e8)


# ── bars ──
def scan_bars(sym: str, since: datetime) -> pl.DataFrame:
    files = sorted(glob.glob(str(LAKE / "binance_um" / sym / "bars_1m" / "**" / "*.parquet"), recursive=True))
    lf = pl.scan_parquet(files).select(["open_time", "revision", "open_e8", "high_e8", "low_e8", "close_e8", "volume_e8", "taker_buy_volume_e8"])
    df = lf.filter(pl.col("open_time") >= since).collect().sort(["open_time", "revision"]).unique("open_time", keep="last").sort("open_time")
    return df.select(pl.col("open_time").dt.epoch("s").alias("t"),
                     *(real_units(f"{c}_e8", df.schema[f"{c}_e8"]).alias(c) for c in ("open", "high", "low", "close")),
                     real_units("volume_e8", df.schema["volume_e8"]).alias("v"),
                     real_units("taker_buy_volume_e8", df.schema["taker_buy_volume_e8"]).alias("tb"))


def public_klines(sym: str, start_s: int, end_s: int) -> list[list]:
    out, start = [], start_s * 1000
    while start < end_s * 1000:
        rows = get(f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1m&startTime={start}&endTime={end_s * 1000}&limit=1500")
        if not rows:
            break
        out += [[r[0] // 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[9])] for r in rows]
        start = rows[-1][0] + 60000
        time.sleep(0.1)
    return out


def agg(rows: list[list], sec: int, key=None) -> list[list]:
    m: dict[int, list] = {}
    for r in rows:
        k = key(r[0]) if key else r[0] - r[0] % sec
        g = m.get(k)
        if g is None:
            m[k] = [k, r[1], r[2], r[3], r[4], r[5]]
        else:
            g[2] = max(g[2], r[2]); g[3] = min(g[3], r[3]); g[4] = r[4]; g[5] += r[5]
    return list(m.values())


def pack(rows: list[list], dg: int) -> list[list]:
    return [[int(r[0]), round(r[1], dg), round(r[2], dg), round(r[3], dg), round(r[4], dg), round(r[5], 2)] for r in rows]


def public_series(path: str, sym: str, start_ms: int, key_v: str) -> list[list]:
    out = []
    while start_ms < now * 1000:
        rows = get(f"https://fapi.binance.com{path}?symbol={sym}USDT&period=15m&limit=500&startTime={start_ms}&endTime={int(min(now * 1000, start_ms + 499 * 900_000))}")
        if not rows:
            start_ms += 500 * 900_000
            continue
        out += [[int(r["timestamp"]) // 1000, float(r[key_v])] for r in rows]
        start_ms = int(rows[-1]["timestamp"]) + 900_000
        time.sleep(0.1)
    return out


def lake_series(sym: str, ds: str, col: str, since: datetime) -> list[list]:
    files = sorted(glob.glob(str(LAKE / "binance_um" / sym / ds / "**" / "*.parquet"), recursive=True))
    if not files:
        return []
    d = pl.scan_parquet(files).select(["open_time", "revision", col]).filter(pl.col("open_time") >= since).collect()
    d = d.sort(["open_time", "revision"]).unique("open_time", keep="last").sort("open_time")
    return [[int(t), float(x)] for t, x in d.select(pl.col("open_time").dt.epoch("s"), real_units(col, d.schema[col])).iter_rows() if x is not None]


def fast_symbol(sym: str) -> dict:
    dg = DIGITS[sym]
    since = datetime.fromtimestamp(now - 91 * 86400, timezone.utc)
    df = scan_bars(sym, since)
    rows = [list(r) for r in df.iter_rows()]
    last_t = rows[-1][0] if rows else int(now - 91 * 86400)
    fill = public_klines(sym, last_t + 60, int(now // 60 * 60) - 60)
    rows = sorted({r[0]: r for r in rows + fill}.values())
    m1_since = now - 9 * 86400
    m1 = [r for r in rows if r[0] >= m1_since]
    out = {"digits": dg, "lake_end": last_t, "m1": pack(m1, dg), "m15": pack([r for r in agg(rows, 900) if r[0] >= now - 30 * 86400], dg),
           "h1": pack(agg(rows, 3600), dg), "h4": pack(agg(rows, 14400), dg)}
    cv, acc = {}, 0.0
    for r in m1:
        if r[6] is None:
            continue
        k = r[0] - r[0] % 900
        cv[k] = cv.get(k, 0.0) + (2 * r[6] - r[5])
    out["cvd"] = [[k, round(v, 2)] for k, v in sorted(cv.items())]
    since_d = datetime.fromtimestamp(now - 45 * 86400, timezone.utc)
    oi = lake_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", since_d)
    oi_q = {}
    for t, x in oi:
        oi_q[t - t % 900] = x
    oi_last = max(oi_q) if oi_q else int(now - 30 * 86400)
    for t, x in public_series("/futures/data/openInterestHist", sym, (oi_last + 900) * 1000, "sumOpenInterest"):
        oi_q[t] = x
    out["oi"] = [[k, round(v, 3)] for k, v in sorted(oi_q.items())]
    ls = lake_series(sym, "positioning_1m", "global_long_short_ratio_e8", since_d)
    ls_q = {t - t % 900: x for t, x in ls}
    ls_last = max(ls_q) if ls_q else int(now - 30 * 86400)
    for t, x in public_series("/futures/data/globalLongShortAccountRatio", sym, (ls_last + 900) * 1000, "longShortRatio"):
        ls_q[t] = x
    out["lsr"] = [[k, round(v, 3)] for k, v in sorted(ls_q.items())]
    fu = lake_series(sym, "funding_1m", "funding_rate_e8", since_d)
    fq = {}
    for t, x in fu:
        fq[t - t % 28800] = x * 100
    fl = max(fq) if fq else int(now - 30 * 86400)
    for r in get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={sym}USDT&startTime={(fl + 60) * 1000}&limit=200"):
        fq[int(r["fundingTime"]) // 1000 // 60 * 60] = float(r["fundingRate"]) * 100
    out["funding"] = [[k, round(v, 6)] for k, v in sorted(fq.items())]
    return out


# ── slow: 3-year D1, 1-year VPVR, level hierarchy ──
def pivots(b, k):
    H, L = [], []
    for i in range(k, len(b) - k):
        w = b[i - k:i + k + 1]
        if b[i][2] == max(x[2] for x in w):
            H.append((b[i][0], b[i][2]))
        if b[i][3] == min(x[3] for x in w):
            L.append((b[i][0], b[i][3]))
    return H, L


def vp(b, lo, hi, step_rel):
    edges = np.exp(np.arange(np.log(lo), np.log(hi) + step_rel, step_rel))
    prof = np.zeros(len(edges) - 1)
    for r in b:
        a = max(int(np.searchsorted(edges, r[3])) - 1, 0)
        z = min(max(int(np.searchsorted(edges, r[2])) - 1, a), len(prof) - 1)
        prof[a:z + 1] += r[5] * r[4] / (z - a + 1)
    return edges, prof


def slow_symbol(sym: str, fast: dict) -> dict:
    dg = DIGITS[sym]
    R = lambda x: round(float(x), dg)
    df = scan_bars(sym, datetime(2023, 1, 1, tzinfo=timezone.utc))
    rows = [list(r) for r in df.iter_rows()] + [[r[0], r[1], r[2], r[3], r[4], r[5], None] for r in fast["m1"] if r[0] > fast["lake_end"]]
    d1 = agg(rows, 86400)
    w1 = agg(rows, 0, key=lambda t: t - t % 86400 - (t // 86400 + 3) % 7 * 86400)  # UTC Monday weeks
    cut = d1[-1][0] - 365 * 86400
    h4 = [r for r in agg(rows, 14400) if r[0] >= cut]
    p = fast["m1"][-1][4]
    lo, hi = min(r[3] for r in h4), max(r[2] for r in h4)
    edges, prof = vp(h4, lo, hi, 0.0025)
    sm = np.convolve(prof, np.ones(5) / 5, mode="same")
    tot = sm.sum()
    poc = int(sm.argmax())
    acc, va = 0.0, set()
    for i in np.argsort(-sm):
        va.add(int(i)); acc += sm[i]
        if acc >= 0.7 * tot:
            break
    med = np.median(sm[sm > 0])
    cands = []
    for i in range(2, len(sm) - 2):
        if sm[i] >= sm[i - 1] and sm[i] >= sm[i + 1] and sm[i] >= 1.25 * med:
            a = z = i
            while a > 0 and sm[a - 1] >= 0.6 * sm[i] and i - a < 8:
                a -= 1
            while z < len(sm) - 1 and sm[z + 1] >= 0.6 * sm[i] and z - i < 8:
                z += 1
            cands.append({"lo": edges[a], "hi": edges[z + 1], "vol": float(sm[a:z + 1].sum() / tot), "piv": 0, "src": ["매물대"]})
    now_t = d1[-1][0]
    # recent D1 pivots (< 120 days) count double so the current swing structure is not dropped
    pts = sorted([(pr, 1 + (now_t - tt < 120 * 86400)) for tt, pr in sum(pivots(d1, 5), [])] + [(pr, 2) for _, pr in sum(pivots(w1, 2), [])])
    cl = []
    for pr, w in pts:
        if cl and pr / cl[-1]["ref"] - 1 < 0.012:
            cl[-1]["ps"].append(pr); cl[-1]["w"] += w
        else:
            cl.append({"ref": pr, "ps": [pr], "w": w})
    for c in cl:
        if c["w"] >= 2:
            a, z = min(c["ps"]), max(c["ps"])
            mid = (a + z) / 2
            half = max((z - a) / 2, mid * 0.002)
            cands.append({"lo": mid - half, "hi": mid + half, "vol": 0.0, "piv": c["w"], "src": ["스윙"]})
    cands.sort(key=lambda c: c["lo"])
    zones = []
    for c in cands:
        # merge only when the union stays a tradable band (< 3% wide); otherwise keep both
        if zones and c["lo"] <= zones[-1]["hi"] * 1.001 and (max(zones[-1]["hi"], c["hi"]) / zones[-1]["lo"] - 1) < 0.03:
            z = zones[-1]; z["hi"] = max(z["hi"], c["hi"]); z["vol"] += c["vol"]; z["piv"] += c["piv"]; z["src"] = sorted(set(z["src"] + c["src"]))
        else:
            zones.append(dict(c))
    d1y = [r for r in d1 if r[0] >= cut]
    for z in zones:
        z["touch"] = sum(1 for r in d1y if r[2] >= z["lo"] and r[3] <= z["hi"] and ((r[1] > z["hi"] and r[4] > z["hi"]) or (r[1] < z["lo"] and r[4] < z["lo"])))
        z["w"] = (z["hi"] - z["lo"]) / ((z["hi"] + z["lo"]) / 2)
    zones = [z for z in zones if z["w"] < 0.06 and abs((z["lo"] + z["hi"]) / 2 / p - 1) < 0.35]
    for k in ("vol", "touch", "piv"):
        vals = sorted(z[k] for z in zones)
        for z in zones:
            z[k + "_r"] = vals.index(z[k]) / max(1, len(vals) - 1)
    for z in zones:
        z["score"] = 0.45 * z["vol_r"] + 0.35 * z["touch_r"] + 0.2 * z["piv_r"]
    kept = []
    for z in sorted(zones, key=lambda z: -z["score"]):
        hit = next((k for k in kept if z["lo"] < k["hi"] * 1.003 and z["hi"] > k["lo"] * 0.997), None)
        if hit:
            hit["src"] = sorted(set(hit["src"] + z["src"])); hit["piv"] += z["piv"]; hit["touch"] = max(hit["touch"], z["touch"])
        else:
            kept.append(z)

    def pick(below):
        side = [z for z in kept if (z["hi"] < p if below else z["lo"] > p)]
        top = sorted([z for z in side if z["score"] >= 0.45], key=lambda z: -z["score"])[:3]
        nearest = sorted(side, key=lambda z: abs((z["lo"] + z["hi"]) / 2 - p))[:1]
        return list({id(z): z for z in top + nearest}.values())

    inside = [z for z in kept if z["lo"] <= p <= z["hi"] and z["score"] >= 0.35]
    strong = sorted(pick(True) + inside + pick(False), key=lambda z: z["lo"])
    wk = lambda t: (t // 86400 + 3) // 7
    pw = [r for r in d1 if wk(r[0]) == wk(d1[-1][0]) - 1]
    mo = lambda t: datetime.fromtimestamp(t, timezone.utc).year * 12 + datetime.fromtimestamp(t, timezone.utc).month
    pm = [r for r in d1 if mo(r[0]) == mo(d1[-1][0]) - 1]
    refs = []
    for name, rr in (("지난주", pw), ("지난달", pm)):
        if rr:
            refs += [{"p": R(max(r[2] for r in rr)), "name": f"{name} 고점"}, {"p": R(min(r[3] for r in rr)), "name": f"{name} 저점"}]
    return {"d1long": pack(d1, dg),
            "strong": [{"lo": R(z["lo"]), "hi": R(z["hi"]), "score": round(z["score"], 2), "tier": "강" if z["score"] >= 0.6 else "중", "vol": round(z["vol"] * 100, 1),
                        "touch": z["touch"], "piv": z["piv"], "src": z["src"]} for z in strong],
            "refs": refs, "vp": {"edges": [R(x) for x in edges], "prof": [round(float(x), 1) for x in sm], "poc": R((edges[poc] + edges[poc + 1]) / 2), "vah": R(edges[max(va) + 1]), "val": R(edges[min(va)])}}


def short_levels(sym: str, fast: dict) -> list[dict]:
    dg = DIGITS[sym]
    p = fast["m1"][-1][4]
    h1 = fast["h1"][-24 * 7:]
    Hh, Ll = pivots(h1, 3)
    m15 = fast["m15"][-96 * 3:]
    e2, p2 = vp(m15, min(r[3] for r in m15), max(r[2] for r in m15), 0.001)
    poc2 = (e2[p2.argmax()] + e2[p2.argmax() + 1]) / 2
    raw = sorted([(x, "1H 스윙 고점") for _, x in Hh] + [(x, "1H 스윙 저점") for _, x in Ll] + [(poc2, "3일 최다 거래가")])
    st = []
    for x, lab in raw:
        if st and x / st[-1]["p"] - 1 < 0.0025:
            st[-1]["n"] += 1; st[-1]["labs"].add(lab)
        else:
            st.append({"p": x, "n": 1, "labs": {lab}})
    below = sorted([q for q in st if p * 0.95 < q["p"] < p * 0.9995], key=lambda q: -q["p"])[:3]
    above = sorted([q for q in st if p * 1.0005 < q["p"] < p * 1.05], key=lambda q: q["p"])[:3]
    return [{"p": round(float(q["p"]), dg), "n": q["n"], "label": " · ".join(sorted(q["labs"])), "role": "sup" if q["p"] < p else "res"} for q in below + above]


# ── market-wide ──
def options_btc(spot: float, d1long: list[list], dvol: float | None) -> dict:
    MON = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
    N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    phi = lambda x: math.exp(-x * x / 2) / math.sqrt(2 * math.pi)
    opts = []
    for r in get("https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=BTC&kind=option")["result"]:
        _, ex, k, cp = r["instrument_name"].split("-")
        te = datetime(2000 + int(ex[-2:]), MON[ex[-5:-2]], int(ex[:-5]), 8, tzinfo=timezone.utc).timestamp()
        T = (te - now) / (365 * 86400)
        if T > 0 and r.get("mark_iv"):
            opts.append({"exp": ex, "te": te, "T": T, "K": float(k), "cp": cp, "oi": r["open_interest"], "iv": r["mark_iv"] / 100, "F": r["underlying_price"], "vu": r.get("volume_usd") or 0})
    d1 = lambda S, K, s, T: (math.log(S / K) + 0.5 * s * s * T) / (s * math.sqrt(T))
    gam = lambda S, o: phi(d1(S, o["K"], o["iv"], o["T"])) / (S * o["iv"] * math.sqrt(o["T"]))
    gex_at = lambda S: sum((1 if o["cp"] == "C" else -1) * gam(S, o) * o["oi"] * S * S * 0.01 for o in opts)  # dealer long call / short put
    by_k: dict[float, dict] = {}
    for o in opts:
        b = by_k.setdefault(o["K"], {"c": 0.0, "p": 0.0, "g": 0.0})
        b["c" if o["cp"] == "C" else "p"] += o["oi"]
        b["g"] += (1 if o["cp"] == "C" else -1) * gam(spot, o) * o["oi"] * spot * spot * 0.01
    grid = [spot * (0.8 + 0.005 * i) for i in range(81)]
    prof = [gex_at(S) for S in grid]
    flip = None
    for i in range(1, len(grid)):
        if (prof[i - 1] < 0) != (prof[i] < 0):
            f = grid[i - 1] + (grid[i] - grid[i - 1]) * (0 - prof[i - 1]) / (prof[i] - prof[i - 1])
            if abs(f / spot - 1) < 0.2:
                flip = f
                break
    term, pains = [], []
    for ex, te in sorted({o["exp"]: o["te"] for o in opts}.items(), key=lambda x: x[1]):
        os_ = [o for o in opts if o["exp"] == ex]
        F, T = os_[0]["F"], os_[0]["T"]
        atm = min(os_, key=lambda o: abs(o["K"] - F))

        def iv_at(cp, target):
            pts = sorted((N(d1(F, o["K"], o["iv"], T)) - (0 if cp == "C" else 1), o["iv"]) for o in os_ if o["cp"] == cp)
            for a, b in zip(pts, pts[1:]):
                if a[0] <= target <= b[0]:
                    return a[1] + (b[1] - a[1]) * (target - a[0]) / ((b[0] - a[0]) or 1)
            return None
        c25, p25 = iv_at("C", 0.25), iv_at("P", -0.25)
        oit = sum(o["oi"] for o in os_)
        ks = sorted({o["K"] for o in os_})
        pay = lambda X: sum(o["oi"] * (max(X - o["K"], 0) if o["cp"] == "C" else max(o["K"] - X, 0)) for o in os_)
        dte = (te - now) / 86400
        term.append([ex, round(dte, 1), round(atm["iv"] * 100, 1), None if c25 is None or p25 is None else round((p25 - c25) * 100, 2), round(oit)])
        if oit > 500 and dte < 120:
            pains.append([ex, round(dte, 1), min(ks, key=pay), round(oit)])
    c_oi = sum(o["oi"] for o in opts if o["cp"] == "C")
    p_oi = sum(o["oi"] for o in opts if o["cp"] == "P")
    c_v = sum(o["vu"] for o in opts if o["cp"] == "C")
    p_v = sum(o["vu"] for o in opts if o["cp"] == "P")
    closes = [r[4] for r in d1long[-31:]]
    lr = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    mu = sum(lr) / len(lr)
    rv30 = math.sqrt(sum((x - mu) ** 2 for x in lr) / (len(lr) - 1)) * math.sqrt(365) * 100
    return {"at": int(now), "spot": spot, "n": len(opts), "gex_total_m": round(gex_at(spot) / 1e6, 2), "flip": round(flip) if flip else None,
            "strikes": [[k, round(v["c"], 1), round(v["p"], 1), round(v["g"] / 1e6, 3)] for k, v in sorted(by_k.items()) if spot * 0.7 <= k <= spot * 1.3],
            "term": term[:12], "pains": pains[:6], "pc_oi": round(p_oi / c_oi, 3), "pc_vol": round(p_v / c_v, 3) if c_v else None,
            "call_wall": max((k for k in by_k if k > spot), key=lambda k: by_k[k]["c"]), "put_wall": max((k for k in by_k if k < spot), key=lambda k: by_k[k]["p"]),
            "rv30": round(rv30, 1), "dvol": dvol}


def alt_season(d1: dict[str, list]) -> dict:
    g = get("https://api.coingecko.com/api/v3/global")["data"]
    mc = g["market_cap_percentage"]
    B = {r[0]: r[4] for r in d1["BTC"]}
    eb = [[r[0], round(r[4] / B[r[0]], 6)] for r in d1["ETH"] if r[0] in B]
    alts = ["ETH", "SOL", "XRP", "BNB"]
    rel = lambda s, n: (d1[s][-1][4] / d1[s][-1 - n][4]) / (d1["BTC"][-1][4] / d1["BTC"][-1 - n][4]) - 1
    ts = [r[0] for r in d1["BTC"]][-365:]
    base = {s: {r[0]: r[4] for r in d1[s]} for s in alts}
    bk = [[t, round(sum(base[s][t] / base[s][ts[0]] for s in alts) / 4 / (B[t] / B[ts[0]]), 4)] for t in ts if all(t in base[s] for s in alts)]
    return {"at": g["updated_at"], "btc_d": round(mc["btc"], 2), "eth_d": round(mc["eth"], 2), "stable_d": round(mc.get("usdt", 0) + mc.get("usdc", 0), 2),
            "mcap_t": round(g["total_market_cap"]["usd"] / 1e12, 3), "mcap_24h": round(g["market_cap_change_percentage_24h_usd"], 2), "ethbtc": eb[-365:], "basket": bk,
            "rel30": {s: round(rel(s, 30) * 100, 1) for s in alts}, "rel90": {s: round(rel(s, 90) * 100, 1) for s in alts}}


def macro_block(prev: dict | None) -> dict:
    """Release history with BTC reaction (slow), upcoming events with consensus (every run)."""
    ld = lambda f: json.loads((LAKE / "macro" / f"{f}.v1.json").read_text(encoding="utf-8"))
    cal = ld("macro_calendar")["events"]
    NAME = {"CPI": "미국 CPI(전월비)", "PCE": "미국 PCE 물가(전월비)", "NFP": "미국 비농업 고용", "FOMC": "FOMC 금리 결정"}
    UNIT = {"CPI": "%", "PCE": "%", "NFP": "천 명", "FOMC": "bp"}
    if prev and prev.get("hist") and now - prev.get("hist_at", 0) < SLOW_MAX_AGE_S:
        hist, stats, hist_at = prev["hist"], prev["stats"], prev["hist_at"]
    else:
        act = {(r["kind"], r["release_at_us"]): r for r in ld("macro_actual")["rows"]}
        exp = {(r["kind"], r["release_at_us"]): r for r in ld("macro_expectation")["events"] if r.get("release_at_us")}
        # surprise z and its reading are the lake's (crypto_etl.macro_surprise) — not recomputed here
        sur = {(r["kind"], r["release_at_us"]): r for r in ld("macro_surprise")["rows"]}

        def e_val(k, r):
            if not r or r.get("status") != "MEASURED" or r.get("implied_mean_e8") is None:
                return None
            return r["implied_mean_e8"] / 1e8
        bars = scan_bars("BTC", datetime(2022, 12, 1, tzinfo=timezone.utc))
        T = bars["t"].to_numpy(); O = bars["open"].to_numpy(); C = bars["close"].to_numpy()

        def px(t, close=False):
            i = int(np.searchsorted(T, t))
            return None if i >= len(T) or abs(T[i] - t) > 120 else (C[i] if close else O[i])

        def react(t):
            p0 = px(t)
            if p0 is None:
                return None
            return [None if px(t + h - 60, True) is None else round(float(px(t + h - 60, True) / p0 - 1) * 100, 2) for h in (3600, 14400, 86400)]
        hist, stats = {}, {}
        for k in NAME:
            rows = []
            for ev in sorted([e for e in cal if e["kind"] == k and e["release_at_us"] / 1e6 < now], key=lambda e: e["release_at_us"]):
                key, t = (k, ev["release_at_us"]), ev["release_at_us"] // 1_000_000
                a = act.get(key)
                av = a["value_e8"] / 1e8 if a and a.get("status") == "MEASURED" and a.get("value_e8") is not None else None
                em = e_val(k, exp.get(key))
                s = sur.get(key) or {}
                z = round(s["z_e8"] / 1e8, 2) if s.get("status") == "MEASURED" and s.get("z_e8") is not None else None
                if t < datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp():
                    continue
                dirn = s.get("direction") if z is not None else None
                rows.append({"t": t, "date": ev["date_et"], "actual": None if av is None else round(av, 3), "implied": None if em is None else round(em, 3), "z": z, "dir": dirn, "react": react(t)})
            hist[k] = rows
            r24 = lambda cond: [r["react"][2] for r in rows if r["z"] is not None and cond(r["z"]) and r["react"] and r["react"][2] is not None]
            up, dn = r24(lambda z: z > 0.5), r24(lambda z: z < -0.5)
            al = [abs(r["react"][2]) for r in rows if r["react"] and r["react"][2] is not None]
            stats[k] = {"hot_n": len(up), "hot_avg24": round(sum(up) / len(up), 2) if up else None, "cool_n": len(dn), "cool_avg24": round(sum(dn) / len(dn), 2) if dn else None,
                        "abs_avg24": round(sum(al) / len(al), 2) if al else None}
        hist_at = now
    ff = []
    try:
        ff = [x for x in get("https://nfs.faireconomy.media/ff_calendar_thisweek.json") if x.get("country") == "USD" and x.get("impact") == "High"]
    except Exception as e:  # noqa: BLE001 — consensus is optional, the event itself comes from the lake calendar
        print("ff unavailable:", e)

    def kalshi(ev):
        try:
            return get(f"https://api.elections.kalshi.com/trade-api/v2/markets?event_ticker={ev}&limit=50")["markets"]
        except Exception:  # noqa: BLE001
            return []
    up = []
    for ev in sorted([e for e in cal if now < e["release_at_us"] / 1e6 < now + 75 * 86400], key=lambda e: e["release_at_us"]):
        k, t = ev["kind"], ev["release_at_us"] // 1_000_000
        row = {"t": t, "kind": k, "date": ev["date_et"], "time": ev["time_et"]}
        key = {"CPI": "CPI m/m", "PCE": "Core PCE Price Index m/m", "NFP": "Non-Farm Employment Change", "FOMC": "Federal Funds Rate"}[k]
        m = [x for x in ff if x["title"] == key and x["date"][:10] == ev["date_et"]]
        if m:
            row["ff"] = {"forecast": m[0].get("forecast"), "previous": m[0].get("previous")}
        if k == "CPI" and t - now < 40 * 86400:
            ms = kalshi(f"KXCPI-{datetime.fromtimestamp(t - 30 * 86400, timezone.utc).strftime('%y%b').upper()}")
            lad = sorted((float(x["floor_strike"]), (float(x.get("yes_bid_dollars") or 0) + float(x.get("yes_ask_dollars") or 0)) / 2) for x in ms if x.get("floor_strike") is not None)
            if len(lad) >= 3:
                mean = lad[0][0] + sum((s1 - s0) * max(0.0, min(1.0, (p0 + p1) / 2)) for (s0, p0), (s1, p1) in zip(lad, lad[1:]))
                row["kalshi"] = {"mean": round(mean, 3)}
        if k == "FOMC" and t - now < 60 * 86400:
            KO = {"Fed maintains rate": "동결", "Cut 25bps": "25bp 인하", "Hike 25bps": "25bp 인상", "Cut >25bps": "25bp 넘게 인하", "Hike >25bps": "25bp 넘게 인상"}
            ms = kalshi(f"KXFEDDECISION-{datetime.fromtimestamp(t, timezone.utc).strftime('%y%b').upper()}")
            row["kalshi"] = [[KO.get(x.get("yes_sub_title"), x.get("yes_sub_title")), round((float(x.get("yes_bid_dollars") or 0) + float(x.get("yes_ask_dollars") or 0)) / 2, 3)] for x in ms]
        up.append(row)
    return {"hist": hist, "stats": stats, "hist_at": hist_at, "up": up, "name": NAME, "unit": UNIT}


def packages() -> dict:
    import tomllib
    out = {"bundles": [], "recipes": []}
    root = ROOT / "strategies" / "packages"
    vkey = lambda v: tuple(int(x) for x in v.split("."))
    for pk in sorted(os.listdir(root)):
        vers = sorted([v.name for v in (root / pk).iterdir() if v.is_dir()], key=vkey)
        last = root / pk / vers[-1]
        if (last / "bundle.toml").exists():
            b = tomllib.loads((last / "bundle.toml").read_text(encoding="utf-8"))
            out["bundles"].append({"id": b["id"], "version": b["version"], "versions": vers, "title": b.get("title"), "lifecycle": b.get("lifecycle"),
                                   "engines": b.get("compatibility", {}).get("engine_versions"), "scope": b.get("scope"), "recipes": [r["key"] for r in b.get("recipes", [])],
                                   "scenario": b.get("scenario"), "entry": b.get("entry"), "management": b.get("management"), "verification": b.get("verification")})
        elif (last / "strategy.toml").exists():
            r = tomllib.loads((last / "strategy.toml").read_text(encoding="utf-8"))
            out["recipes"].append({"id": r["id"], "version": r["version"], "versions": vers, "title": r.get("title"), "hypothesis": r.get("hypothesis"),
                                   "conditions": [{k: c.get(k) for k in ("id", "predicate", "timeframe", "anchor")} for c in r.get("conditions", [])]})
    return out


def lake_json(rel: str):
    return json.loads((LAKE / rel).read_text(encoding="utf-8"))


def run_side_feeds() -> list[str]:
    """Desk-only side feeds (정민님 2026-10-21 "수집도 연결해놔"): Hyperliquid whales (15 min), liquidation heatmap
    from the lake (60 min), classified news (15 min), horizon forecast + scorecard (15 min, storage row ac), verified signal marks (15 min); TERDIEN V2 shadow engine (detached, 2026-10-26 — replaces the A-plan score feed). Each script throttles itself and keeps its previous file on error;
    a failure here never blocks market.json, but it is RETURNED (10-25: TERDIEN failed 100 runs in a row under rc 0 because
    the return code was ignored) so main() exits 1 and the commander run log shows it. News may take minutes (local
    model), so it runs detached."""
    import subprocess
    import sys
    low = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    failed = []
    for script, timeout in (("crypto_hl_whales.py", 90), ("crypto_liq_heatmap.py", 120), ("crypto_forecast.py", 60), ("crypto_signal_marks.py", 90)):
        try:
            rc = subprocess.run([sys.executable, str(ROOT / "scripts" / "ops" / script), "--once"], cwd=ROOT, timeout=timeout, creationflags=low).returncode
            if rc != 0:
                failed.append(f"{script} rc={rc}")
        except Exception as e:  # noqa: BLE001
            failed.append(f"{script} {type(e).__name__}")
    try:  # 섀도우 엔진 묶음(2026-10-28 정민님 "둘 섞어라"): 돌파 TERDIEN V3 → 지지 눌림 ZONE3-SP v1 차례 실행(같은 REST 캐시를 동시에 쓰지 않게). 분리 실행, 엔진마다 잠금·로그
        log = ROOT / "data" / "runtime_v3" / "shadow_engines.log"
        if log.exists() and log.stat().st_size > 10**6:  # 묶음 실행기 자체 오류만 남는 로그, 상한 1MB
            log.unlink()
        with open(log, "a", encoding="utf-8") as lf:
            subprocess.Popen([sys.executable, str(ROOT / "scripts" / "ops" / "crypto_shadow_engines.py")], cwd=ROOT,
                             creationflags=low | getattr(subprocess, "DETACHED_PROCESS", 0), stdout=lf, stderr=lf)
    except Exception as e:  # noqa: BLE001
        failed.append(f"crypto_shadow_engines.py start {type(e).__name__}")
    try:
        subprocess.Popen([sys.executable, str(ROOT / "scripts" / "ops" / "crypto_news_feed.py"), "--once"], cwd=ROOT,
                         creationflags=low | getattr(subprocess, "DETACHED_PROCESS", 0), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:  # noqa: BLE001
        failed.append(f"crypto_news_feed.py start {type(e).__name__}")
    return failed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force-slow", action="store_true", help="recompute slow parts now")
    args = ap.parse_args()
    t0 = time.time()
    prev_market = read_json(OUT / "market.json") or {}
    d1all, total = {}, 0
    for sym in SYMS:
        fast = fast_symbol(sym)
        prev = read_json(OUT / "sym" / f"{sym}.json") or {}
        if args.force_slow or not prev.get("slow_at") or now - prev["slow_at"] > SLOW_MAX_AGE_S:
            slow, slow_at = slow_symbol(sym, fast), now
        else:
            slow, slow_at = {k: prev[k] for k in ("d1long", "strong", "refs", "vp")}, prev["slow_at"]
        fast.update(slow)
        fast["short"] = short_levels(sym, fast)
        fast["slow_at"] = slow_at
        fast["at"] = int(now)
        d1all[sym] = fast["d1long"]
        total += write_atomic(OUT / "sym" / f"{sym}.json", fast)
        print(f"{sym}: m1 {len(fast['m1'])} h1 {len(fast['h1'])} d1 {len(fast['d1long'])} strong {len(fast['strong'])} short {len(fast['short'])}", flush=True)
    fg = lake_json("sentiment/fear_greed.v1.json")["rows"]
    sc = lake_json("liquidity/stablecoin_supply.v1.json")["rows"]
    usd = lake_json("macro/us_macro_daily.v1.json")["series"]
    dv = lake_json("options/dvol_btc.v1.json")["rows"]
    cut_us = (now - 130 * 86400) * 1e6
    market = {"at": int(now),
              "fear_greed": [[r["day"], r["value"], r["classification"]] for r in fg if r["at_us"] >= cut_us],
              "stablecoin": [[r["day"], round(int(r["total_circulating_usd_e8"]) / 1e8 / 1e9, 2)] for r in sc if r["at_us"] >= cut_us],
              "us_daily": {s["id"]: [o if isinstance(o, list) else [o.get("date"), o.get("value")] for o in (s.get("observations") or [])[-130:]] for s in usd if s["id"] in ("SP500", "VIXCLS", "DGS10", "DTWEXBGS")},
              "dvol_btc": [[r["at_us"] // 1_000_000, int(r["close_e8"]) / 1e8] for r in dv if r["at_us"] >= (now - 60 * 86400) * 1e6][::60],
              "packages": packages()}
    btc = read_json(OUT / "sym" / "BTC.json")
    for name, fn in (("opt", lambda: options_btc(btc["m1"][-1][4], btc["d1long"], market["dvol_btc"][-1][1] if market["dvol_btc"] else None)), ("alt", lambda: alt_season(d1all)),
                     ("macro", lambda: macro_block(prev_market.get("macro") if not args.force_slow else None))):
        try:
            market[name] = fn()
        except Exception as e:  # noqa: BLE001 — one failed source keeps the previous value instead of blanking the panel
            print(f"{name} failed, keeping previous: {e}")
            market[name] = prev_market.get(name)
    total += write_atomic(OUT / "market.json", market)
    failed = run_side_feeds()
    if total > CAP_BYTES:
        print(f"WARNING feed {total} bytes over cap {CAP_BYTES}")
    import subprocess
    subprocess.run([sys.executable, str(ROOT / "scripts" / "ops" / "crypto_data_health.py"), "--quiet"], cwd=ROOT, timeout=60)  # 상태판 갱신
    print(f"deskfeed written {total / 1e6:.2f} MB in {time.time() - t0:.1f}s")
    if failed:
        print("side feeds failed: " + " · ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
