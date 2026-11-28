"""데스크 검증 신호 표시(2026-10-21 정민님 "건수 적어도 근거 있는 신호는 남겨서 차트에 시그널로 표시, 승률과 함께").

무엇: data/research_v3/signal_catalog.json 의 포함 신호(세 구간 모두 평균 R > 0, 구간당 5건 이상)를
  최근 봉에서 연구와 같은 판정 코드(scripts/research/pattern_lab.detect · trend_combo.pistol · 20봉/20일 채널)로 찾아
  발생 시각 · 진입 기준가 · 손절 · 목표 · 결과(진행 중 / 목표 도달 / 손절)를 심볼별로 낸다.
봉: 레이크 1분봉을 4H·1D로 묶고, 레이크가 아직 봉인하지 않은 최근 구간은 deskfeed/sym/<SYM>.json(데스크 피드가 공개 시세로 채운 봉)으로 잇는다.
출력: data/runtime_v3/deskfeed/signals/<SYM>.json · catalog.json (저장 행 z, 스냅샷 덮어쓰기). 엔진 매매에는 쓰지 않는다(데스크 표시 전용).
주기: crypto_desk_feed.run_side_feeds()가 5분마다 부르고, 이 스크립트가 15분 안 갱신이면 건너뛴다.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "research"))
import edge_scan as E  # noqa: E402
import trend_combo as TC  # noqa: E402
from pattern_lab import detect  # noqa: E402

FEED = ROOT / "data" / "runtime_v3" / "deskfeed"
OUT = FEED / "signals"
CATALOG = ROOT / "data" / "research_v3" / "signal_catalog.json"
SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
RESEARCHED = {"BTC", "ETH", "SOL", "XRP"}
MIN_AGE_S = 15 * 60
SHOW_DAYS = {"1H": 60, "4H": 180, "1D": 540}
LAKE_DAYS = 900
TF_S = {"1H": 3600, "4H": 14400, "1D": 86400}


def write_atomic(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=float), encoding="utf-8")
    os.replace(tmp, path)


def lake_bars(con, sym: str, sec: int) -> pl.DataFrame:
    since = int(time.time()) - LAKE_DAYS * 86400
    q = f"""with m as (select epoch(open_time)::BIGINT t, open_e8/1e8 o, high_e8/1e8 h, low_e8/1e8 l, close_e8/1e8 c, {E.real_sql("volume_e8")} v
              from read_parquet('{E.LAKE}/{sym}/bars_1m/year=202[1-9]/*/*.parquet')
              where open_time >= to_timestamp({since})
              qualify row_number() over (partition by open_time order by revision desc) = 1)
            select t // {sec} * {sec} as t, arg_min(o, t) o, max(h) h, min(l) l, arg_max(c, t) c, sum(v) v, count(*) n
            from m group by 1 order by 1"""
    try:
        return pl.from_arrow(con.execute(q).arrow())
    except duckdb.Error:
        return pl.DataFrame(schema={"t": pl.Int64, "o": pl.Float64, "h": pl.Float64, "l": pl.Float64, "c": pl.Float64, "v": pl.Float64, "n": pl.Int64})


def merged_bars(con, sym: str, tf: str, symfeed: dict) -> pl.DataFrame:
    """Lake bars (complete only) + the desk feed's newer bars; the last (forming) bar is dropped so signals use closed bars."""
    sec = TF_S[tf]; need = sec // 60
    lk = lake_bars(con, sym, sec).filter(pl.col("n") >= need * 0.98).drop("n")
    rows = symfeed.get({"1H": "h1", "4H": "h4", "1D": "d1long"}[tf]) or []
    fd = pl.DataFrame([r[:6] for r in rows], schema=["t", "o", "h", "l", "c", "v"], orient="row").with_columns(pl.col("t").cast(pl.Int64)) if rows else None
    b = lk if fd is None else pl.concat([lk.filter(pl.col("t") < fd["t"].min()), fd]).unique("t", keep="last").sort("t")
    now = int(time.time())
    b = b.filter(pl.col("t") + sec <= now)
    return b.with_columns(close_t=pl.col("t") + sec)


def oi_change(con, sym: str, b: pl.DataFrame, symfeed: dict) -> np.ndarray:
    try:
        oi = con.execute(f"""select epoch(available_at)::BIGINT a, {E.real_sql("sum_open_interest_e8")} v
            from read_parquet('{E.LAKE}/{sym}/open_interest_hist_1m/year=202[1-9]/*/*.parquet')
            qualify row_number() over (partition by open_time order by revision desc)=1 order by 1""").fetchnumpy()
        a, v = oi["a"], oi["v"]
    except duckdb.Error:
        a, v = np.array([], np.int64), np.array([])
    f = symfeed.get("oi") or []
    if f:
        fa = np.array([r[0] for r in f], np.int64); fv = np.array([r[1] for r in f], float)
        keep = a < fa.min() if len(a) else np.array([], bool)
        a, v = np.concatenate([a[keep], fa]), np.concatenate([v[keep], fv])
    if not len(a):
        return np.full(b.height, np.nan)
    def at(x):
        j = np.searchsorted(a, x, side="right") - 1
        return np.where(j >= 0, v[np.clip(j, 0, None)], np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        return at(b["close_t"].to_numpy()) / at(b["t"].to_numpy()) - 1


def raw_signals(b: pl.DataFrame, atr: np.ndarray, oi: np.ndarray, tf: str) -> dict:
    """{catalog pattern key: (signal ±1/0, structural stop)} for one timeframe."""
    P = detect(b, atr, oi, tf)
    h, l, c = (b[x].to_numpy() for x in ("h", "l", "c"))
    n = len(c)
    hi = pl.Series(h).shift(1).rolling_max(20).to_numpy(); lo = pl.Series(l).shift(1).rolling_min(20).to_numpy()
    don = np.where(c > hi, 1, np.where(c < lo, -1, 0)).astype(np.int8)
    if tf == "4H":
        P["DON20"] = (don, np.full(n, np.nan))
        pis = np.zeros(n, np.int8)
        for imp, base_k, base_n in itertools.product((2.0, 3.0), (1.5, 2.5), (4, 8)):
            sig = TC.pistol(h, l, c, atr, 6, imp, base_n, base_k, 0.25)
            for k in np.nonzero(sig)[0]:
                b0 = k - base_n
                if b0 >= 7 and (np.sign(c[b0 - 1] - c[b0 - 7]) > 0) == (sig[k] > 0) and pis[k] == 0:
                    pis[k] = sig[k]
        P["PIS_LONG"] = (np.where(pis > 0, 1, 0).astype(np.int8), np.full(n, np.nan))
        P["PIS_SHORT"] = (np.where(pis < 0, -1, 0).astype(np.int8), np.full(n, np.nan))
    else:
        P["D1_LONG"] = (np.where(don > 0, 1, 0).astype(np.int8), np.full(n, np.nan))
    return P


MAX_BARS = {"1H": 60 * 24, "4H": 60 * 6, "1D": 60}  # 연구 관리 코드의 최대 보유 60일(signal_mgmt·pattern_lab i + 60·1440분)


def outcome(h, l, k, long, entry, stop, tgt, R, trail, c=None, max_bars=None):
    """Bars after k: stop first on a tie; at max_bars the position closes at that bar's close ("기간 만료", 연구와 같은 60일).
    Returns (state, exit bar index, R)."""
    rs = stop; peak = entry
    end = len(h) if max_bars is None else min(len(h), k + 1 + max_bars)
    for i in range(k + 1, end):
        if (l[i] <= rs) if long else (h[i] >= rs):
            r = ((rs - entry) if long else (entry - rs)) / R
            return ("손절" if r < 0 else ("본절" if abs(r) < 0.05 else "추적 익절")), i, r
        if not trail and ((h[i] >= tgt) if long else (l[i] <= tgt)):
            return "목표 도달", i, ((tgt - entry) if long else (entry - tgt)) / R
        if trail:
            peak = max(peak, h[i]) if long else min(peak, l[i])
            fav = ((peak - entry) if long else (entry - peak)) / R
            if fav >= 1:
                s = entry + np.floor(fav - 1.0) * R if long else entry - np.floor(fav - 1.0) * R
                rs = max(rs, s) if long else min(rs, s)
    if max_bars is not None and end < len(h) + 0 and end == k + 1 + max_bars and c is not None:
        i = end - 1
        return "기간 만료", i, ((c[i] - entry) if long else (entry - c[i])) / R
    return "진행 중", None, None


GROUP = {"깃발": "패턴", "PIS_LONG": "패턴", "PIS_SHORT": "패턴", "쌍바닥쌍봉": "패턴", "상승하락삼각형": "패턴", "인사이드바": "패턴", "삼각수렴": "패턴",
         "90일신고가": "돌파", "D1_LONG": "돌파", "DON20": "돌파", "OI동반돌파": "돌파", "VOLBRK": "돌파", "골든데드크로스": "교차", "MA": "교차", "SUPERTREND": "교차"}


def geometry(key, k, L, bt, o, h, l, c, atr):
    """차트에 그릴 판정 모양(연구 판정 코드와 같은 기준). 시각 = 봉 시작(초). box = 색칠 구간, line = 두 점 선, pt = 점."""
    g = []
    a = atr[k]
    if key == "깃발":
        for m in range(3, 11):
            sh, sl = h[k - m:k], l[k - m:k]
            if sh.max() - sl.min() <= 1.5 * atr[k - 1]:
                i0 = k - m
                g += [dict(type="line", t0=int(bt[max(0, i0 - 7)]), p0=float(c[max(0, i0 - 7)]), t1=int(bt[i0 - 1]), p1=float(c[i0 - 1]), role="impulse"),
                      dict(type="box", t0=int(bt[i0]), t1=int(bt[k - 1]), lo=float(sl.min()), hi=float(sh.max()), role="base")]
                break
    elif key in ("PIS_LONG", "PIS_SHORT"):
        g += [dict(type="box", t0=int(bt[k - 8]), t1=int(bt[k - 1]), lo=float(l[k - 8:k].min()), hi=float(h[k - 8:k].max()), role="base"),
              dict(type="line", t0=int(bt[k - 14]), p0=float(c[k - 14]), t1=int(bt[k - 9]), p1=float(c[k - 9]), role="impulse")]
    elif key == "상승하락삼각형":
        x = np.arange(15); hh, ll = h[k - 15:k], l[k - 15:k]
        if L:
            top = float(hh.max()); f = np.polyfit(x, ll, 1)
            g += [dict(type="line", t0=int(bt[k - 15]), p0=top, t1=int(bt[k - 1]), p1=top, role="edge"),
                  dict(type="line", t0=int(bt[k - 15]), p0=float(f[1]), t1=int(bt[k - 1]), p1=float(f[1] + 14 * f[0]), role="edge")]
        else:
            bot = float(ll.min()); f = np.polyfit(x, hh, 1)
            g += [dict(type="line", t0=int(bt[k - 15]), p0=bot, t1=int(bt[k - 1]), p1=bot, role="edge"),
                  dict(type="line", t0=int(bt[k - 15]), p0=float(f[1]), t1=int(bt[k - 1]), p1=float(f[1] + 14 * f[0]), role="edge")]
    elif key == "쌍바닥쌍봉":
        n = len(h); piv = [i for i in range(max(3, k - 45), k - 3) if ((l[i] == l[i - 3:i + 4].min()) if L else (h[i] == h[i - 3:i + 4].max()))]
        for x2 in reversed(piv):
            x1 = next((x for x in piv if 5 <= x2 - x <= 40 and abs((l[x] - l[x2]) if L else (h[x] - h[x2])) <= 0.5 * a), None)
            if x1 is not None:
                neck = float(h[x1:x2 + 1].max() if L else l[x1:x2 + 1].min()); v = l if L else h
                g += [dict(type="pt", t=int(bt[x1]), p=float(v[x1]), role="bottom"), dict(type="pt", t=int(bt[x2]), p=float(v[x2]), role="bottom"),
                      dict(type="line", t0=int(bt[x1]), p0=neck, t1=int(bt[k]), p1=neck, role="neck")]
                break
    elif key == "인사이드바":
        g.append(dict(type="box", t0=int(bt[k - 2]), t1=int(bt[k - 1]), lo=float(l[k - 2]), hi=float(h[k - 2]), role="base"))
    elif key == "90일신고가":
        w = 90 if (bt[1] - bt[0]) >= 86400 else 540; seg = h[max(0, k - w):k] if L else l[max(0, k - w):k]
        j = int(np.argmax(seg) if L else np.argmin(seg)) + max(0, k - w)
        g.append(dict(type="line", t0=int(bt[j]), p0=float(seg.max() if L else seg.min()), t1=int(bt[k]), p1=float(seg.max() if L else seg.min()), role="edge"))
    elif key in ("D1_LONG", "DON20", "OI동반돌파"):
        lv = float(h[k - 20:k].max() if L else l[k - 20:k].min())
        g += [dict(type="line", t0=int(bt[k - 20]), p0=lv, t1=int(bt[k]), p1=lv, role="edge"),
              dict(type="box", t0=int(bt[k - 20]), t1=int(bt[k - 1]), lo=float(l[k - 20:k].min()), hi=float(h[k - 20:k].max()), role="channel")]
    return g


# 1시간 신호(포트폴리오 H1SIG = combo_lab.H1_CELLS, pattern_lab 1H 연구): (패턴, 손절 규칙, 청산) — 롱만
H1_CELLS = [("깃발", "STRUCT", "tp3"), ("골든데드크로스", "ATR2", "tp3"), ("90일신고가", "STRUCT", "추적")]


def h1_marks(con, sym: str, symfeed: dict) -> list:
    b = merged_bars(con, sym, "1H", symfeed)
    if b.height < 2300:
        return []
    atr = E.wilder_atr(b); oi = oi_change(con, sym, b, symfeed); P = detect(b, atr, oi, "1H")
    h, l, c, ct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t")); bt = b["t"].to_numpy(); o = b["o"].to_numpy()
    since = int(time.time()) - SHOW_DAYS["1H"] * 86400; out = []
    for pat, stop_kind, ex in H1_CELLS:
        if pat not in P:
            continue
        sig, st = P[pat]; busy = -1
        for k in np.nonzero(sig == 1)[0]:
            if ct[k] < since or not atr[k] > 0 or k <= busy:
                continue
            entry = float(c[k]); a = float(atr[k])
            if stop_kind == "STRUCT":
                if not st[k] == st[k]:
                    continue
                R = max(entry - (st[k] - 0.25 * a), a)  # pattern_lab STRUCT: 무효화 가격 −0.25 ATR, 최소 1 ATR
            else:
                R = 2 * a
            trail = ex == "추적"; stop = entry - R; tgt = entry + 3 * R
            state, xi, r = outcome(h, l, k, True, entry, stop, tgt, R, trail, c, MAX_BARS["1H"])
            busy = len(h) if xi is None else xi
            out.append(dict(id=f"H1|{pat}", t=int(ct[k]), tf="1H", dir="롱", entry=entry, stop=float(stop), target=None if trail else float(tgt), atr=a,
                            state=state, exit_t=None if xi is None else int(ct[xi]), r=None if r is None else round(float(r), 2), exit_rule=ex,
                            geo=geometry(pat, k, True, bt, o, h, l, c, atr) if k >= 25 else []))
    return out


def marks_for(con, sym: str, catalog: list) -> list:
    symfeed = {}
    try:
        symfeed = json.loads((FEED / "sym" / f"{sym}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    out = []
    for tf in ("4H", "1D"):
        cat = [s for s in catalog if s["tf"] == tf]
        if not cat:
            continue
        b = merged_bars(con, sym, tf, symfeed)
        if b.height < 260:
            continue
        atr = E.wilder_atr(b); oi = oi_change(con, sym, b, symfeed)
        P = raw_signals(b, atr, oi, tf)
        h, l, c, ct = (b[x].to_numpy() for x in ("h", "l", "c", "close_t")); bt = b["t"].to_numpy(); o = b["o"].to_numpy()
        since = int(time.time()) - SHOW_DAYS[tf] * 86400
        ph = np.zeros(len(c), bool); pw = np.zeros(len(c), bool)
        for q in range(3, len(c) - 3):
            ph[q] = h[q] == h[q - 3:q + 4].max(); pw[q] = l[q] == l[q - 3:q + 4].min()
        def room(k, L):
            lo = max(0, k - 360); idx = np.arange(lo, max(lo, k - 3))
            cand = h[idx][ph[idx] & (h[idx] > c[k])] if L else l[idx][pw[idx] & (l[idx] < c[k])]
            return float(((cand.min() - c[k]) if L else (c[k] - cand.max())) / atr[k]) if len(cand) else 99.0
        for s in cat:
            key = s["pattern"] if s["src"] != "A" else ("DON20" if s["pattern"] == "DON20" else None)  # A안 나머지 신호는 피드 판정 코드 없음
            if key is None or key not in P:
                continue
            sig, st = P[key]; want = 1 if s["dir"] == "롱" else -1
            busy = -1  # 연구와 같이: 같은 신호가 열려 있는 동안(손절·목표 전) 새 발생은 따로 잡지 않는다
            for k in np.nonzero(sig == want)[0]:
                if ct[k] < since or not atr[k] > 0 or k <= busy:
                    continue
                L = want > 0; entry = float(c[k]); a = atr[k]
                if s.get("stop_rule", "ATR2") == "BASE" and k >= 10:  # 박스 바닥(직전 10봉 극단 ∓0.25ATR, 1~4ATR) — 2026-10-21 차트 비교 연구
                    ext = l[k - 10:k + 1].min() - 0.25 * a if L else h[k - 10:k + 1].max() + 0.25 * a
                    R = min(max((entry - ext) if L else (ext - entry), a), 4 * a)
                else:
                    R = 2 * a
                stop = entry - R if L else entry + R
                trail = False; tgt = entry + 3 * R if L else entry - 3 * R
                rm = room(k, L)  # 진행 방향 가장 가까운 확정 스윙 고점(저점)까지 ATR, 없으면 99
                clear = bool(rm >= 98 or rm * a >= 3 * R)
                state, xi, r = outcome(h, l, k, L, entry, stop, tgt if tgt is not None else 0.0, R, trail, c, MAX_BARS[tf])
                busy = len(h) if xi is None else xi
                R2 = 2 * a; s2 = entry - R2 if L else entry + R2; t2 = entry + 3 * R2 if L else entry - 3 * R2
                st2, xi2, r2 = outcome(h, l, k, L, entry, s2, t2, R2, False, c, MAX_BARS[tf])
                atr2 = dict(stop=float(s2), target=float(t2), state=st2, exit_t=None if xi2 is None else int(ct[xi2]), r=None if r2 is None else round(float(r2), 2))
                out.append(dict(id=s["id"], t=int(ct[k]), tf=tf, dir=s["dir"], entry=entry, stop=float(stop), target=None if tgt is None else float(tgt),
                                state=state, exit_t=None if xi is None else int(ct[xi]), r=None if r is None else round(float(r), 2), clear=clear, atr=float(a), atr2=atr2,
                                geo=geometry(key, k, L, bt, o, h, l, c, atr) if k >= 25 else []))
    out.sort(key=lambda m: m["t"])
    # 겹친 신호: 발생 시각에 같은 심볼·같은 방향으로 이미 진행 중이던 다른 신호 수(연구: 많을수록 성적이 좋았다)
    for m in out:
        m["stack"] = sum(1 for q in out if q is not m and q["dir"] == m["dir"] and q["id"] != m["id"] and q["t"] <= m["t"] and (q["exit_t"] is None or q["exit_t"] > m["t"]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="한 번 실행(데스크 피드 잡이 부른다)")
    ap.add_argument("--force", action="store_true", help="15분 안 갱신이어도 다시 계산")
    args = ap.parse_args()
    probe = OUT / "BTC.json"
    if not args.force and probe.exists() and time.time() - probe.stat().st_mtime < MIN_AGE_S:
        return 0
    try:
        doc = json.loads(CATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"signal catalog unreadable: {e}")
        return 1
    catalog = list(doc["signals"])  # 보류 신호도 계산한다(데스크에서 골라 보기). 포함 여부는 included 로 전달
    write_atomic(OUT / "catalog.json", dict(at=int(time.time()), windows=doc["windows"], rule=doc["rule"], note=doc["note"],
                                            signals=[{**{k: s.get(k) for k in ("id", "name", "tf", "dir", "rule", "stats", "per_year", "src", "stop_rule", "included")}, "group": GROUP.get(s["pattern"], "패턴")} for s in catalog]))
    con = duckdb.connect()
    for sym in SYMS:
        t0 = time.time()
        try:
            marks = marks_for(con, sym, catalog)
            h1 = h1_marks(con, sym, json.loads((FEED / "sym" / f"{sym}.json").read_text(encoding="utf-8")) if (FEED / "sym" / f"{sym}.json").exists() else {})
        except Exception as e:  # noqa: BLE001 — keep the previous file, report the reason
            print(f"{sym}: signal marks failed: {e}")
            continue
        write_atomic(OUT / f"{sym}.json", dict(at=int(time.time()), researched=sym in RESEARCHED, marks=marks, h1=h1))
        print(f"{sym}: {len(marks)} marks · 1H {len(h1)} ({time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
