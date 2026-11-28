"""TERDIEN V2 섀도우 신호 엔진의 실시간 보충 자료(2026-10-25, 정민님 "섀도우에서는 실시간 수집 데이터로 더 정보 많이 얻으면서").
레이크는 하루 단위(어제까지, 알트는 더 늦음)라 4H 마감 판단에 모자란 최근분을 공개 REST 로 받아 캐시하고, 연구 패널 코드
(terdien_v2_panel · edge_scan)의 보충 연결점(LIVE_TOPUP · CTX_TOPUP · DVOL_TOPUP)에 꽂는다 — 판단 계산은 연구 코드 그대로(parity).
원천(전부 공개 GET, 키·서명·주문 없음 — AGENTS §2, 허용 목록 = crypto_etl.sources.binance_public.ALLOWED_PATHS · deribit.ALLOWED_METHODS):
  1분봉 /fapi/v1/klines(시가·고가·저가·종가·거래량·테이커 매수량) · OI /futures/data/openInterestHist(5분, 최근 30일) ·
  상위 트레이더 포지션 롱숏비 · 전체 계정 롱숏비(5분, 최근 30일) · 펀딩 /fapi/v1/fundingRate · DVOL(Deribit BTC 1시간).
알려진 시각: 1분봉 = 봉 시작(레이크와 같음, 패널이 마감 이전 봉만 씀) · OI·롱숏비 = 5분 구간 시각 + 5분(보수) · 펀딩 = 정산 시각 ·
  DVOL = 봉 시작 + 1시간(feature_scan.dvol_series 와 같음).
저장: data/runtime_v3/terdien_v2/live/<SYM>/{bars_1m,oi,top_ls,g_ls,fund}.parquet · live/dvol.parquet — 최근 KEEP_DAYS 일만
  (덮어쓰기, tmp→replace). 소유 = 이 모듈 · 보존 = 45일 · 상한 300MB(넘으면 쓰지 않고 오류) · DERIVED_REBUILDABLE.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python" / "src"))
sys.path.insert(0, str(ROOT / "scripts" / "research"))
from crypto_etl.sources import binance_public as BP  # noqa: E402
from crypto_etl.sources import deribit  # noqa: E402

LIVE = ROOT / "data" / "runtime_v3" / "terdien_v2" / "live"
KEEP_DAYS, CAP_BYTES = 45, 300 * 10**6
MIN_US, M5_US, H_US = 60 * 10**6, 5 * 60 * 10**6, 3600 * 10**6
DAY_US = 86400 * 10**6


def _write(df: pl.DataFrame, fn: Path) -> None:
    fn.parent.mkdir(parents=True, exist_ok=True)
    tmp = fn.with_suffix(".tmp"); df.write_parquet(tmp, compression="zstd"); os.replace(tmp, fn)


def _merge(fn: Path, new: pl.DataFrame, key: str, now_us: int) -> pl.DataFrame:
    old = pl.read_parquet(fn) if fn.exists() else new.clear()
    d = pl.concat([old, new.cast(old.schema) if old.width else new]).unique(key, keep="last").sort(key)
    d = d.filter(pl.col(key) >= now_us - KEEP_DAYS * DAY_US)
    _write(d, fn)
    return d


def _last(fn: Path, key: str) -> int | None:
    if not fn.exists():
        return None
    d = pl.read_parquet(fn, columns=[key])
    return int(d[key].max()) if d.height else None


def _first(fn: Path, key: str) -> int | None:
    if not fn.exists():
        return None
    d = pl.read_parquet(fn, columns=[key])
    return int(d[key].min()) if d.height else None


def fetch_bars(sym: str, since_us: int, now_us: int) -> pl.DataFrame:
    rows, cur = [], since_us // 1000
    end_ms = now_us // 1000
    while cur < end_ms:
        page = BP.fetch_json(BP.FUTURES_HOST, "/fapi/v1/klines", {"symbol": f"{sym}USDT", "interval": "1m", "startTime": cur, "limit": 1500})
        if not page:
            break
        rows += [r for r in page if int(r[6]) < end_ms]  # 닫힌 봉만(마감 시각 < 지금)
        nxt = int(page[-1][0]) + 60_000
        if nxt <= cur or len(page) < 1500:
            break
        cur = nxt
    if not rows:
        return pl.DataFrame(schema={"t": pl.Int64, "o": pl.Float64, "h": pl.Float64, "l": pl.Float64, "c": pl.Float64, "v": pl.Float64, "tb": pl.Float64})
    a = np.array([[float(x) for x in (r[0], r[1], r[2], r[3], r[4], r[5], r[9])] for r in rows])
    return pl.DataFrame({"t": (a[:, 0] * 1000).astype(np.int64), "o": a[:, 1], "h": a[:, 2], "l": a[:, 3], "c": a[:, 4], "v": a[:, 5], "tb": a[:, 6]})


def fetch_hist(sym: str, path: str, field: str, since_us: int, now_us: int) -> pl.DataFrame:
    """5분 통계. timestamp = 5분 구간 끝 = 레이크 available_at(2026-10-25 BTC 500행 대조: 한 구간 어긋나면 중앙 0.09 %, 맞추면 0.0015 %).
    시작 시각만 주면 최신 500행을 돌려주므로 [cur, cur + 500 구간) 창을 끝 시각과 함께 요청한다."""
    rows, cur = [], max(since_us // 1000, (now_us - 29 * DAY_US) // 1000)  # 공개 통계는 최근 30일만
    end = now_us // 1000
    while cur < end:
        hi = min(cur + 499 * 300_000, end)
        page = BP.fetch_json(BP.FUTURES_HOST, path, {"symbol": f"{sym}USDT", "period": "5m", "startTime": cur, "endTime": hi, "limit": 500})
        rows += [r for r in page if int(r["timestamp"]) <= end]
        cur = hi + 1
    if not rows:
        return pl.DataFrame(schema={"a": pl.Int64, "v": pl.Float64})
    return pl.DataFrame({"a": [int(r["timestamp"]) * 1000 for r in rows], "v": [float(r[field]) for r in rows]})


def refresh(syms: list[str], lake_last: dict[str, int], now_us: int | None = None, full_hist: frozenset = frozenset()) -> dict[str, str]:
    """종목마다 레이크 마지막(또는 캐시 마지막) 다음부터 지금까지. 반환 = 종목별 상태(로그용).
    full_hist 종목은 OI·롱숏비를 공개 통계 30일치 전부 캐시(엔진 실시간 판단 층의 자기 30일 z 기준) — 패널 보충은 레이크 뒤만 쓰므로 무관."""
    now_us = now_us or int(time.time() * 10**6)
    st = {}
    for sym in syms:
        d = LIVE / sym
        try:
            lo = lake_last.get(sym, now_us - KEEP_DAYS * DAY_US)
            b0 = _last(d / "bars_1m.parquet", "t")
            _merge(d / "bars_1m.parquet", fetch_bars(sym, max(lo, b0 or lo) + MIN_US, now_us), "t", now_us)
            for name, path, field in (("oi", "/futures/data/openInterestHist", "sumOpenInterest"),
                                      ("top_ls", "/futures/data/topLongShortPositionRatio", "longShortRatio"),
                                      ("g_ls", "/futures/data/globalLongShortAccountRatio", "longShortRatio")):
                a0 = _last(d / f"{name}.parquet", "a")
                f0 = _first(d / f"{name}.parquet", "a")
                full = sym in full_hist and (f0 is None or f0 > now_us - 28 * DAY_US)  # 30일치가 아직 없으면 처음부터
                since = 0 if full else max(lo, a0 or lo)
                _merge(d / f"{name}.parquet", fetch_hist(sym, path, field, since, now_us), "a", now_us)
            f0 = _last(d / "fund.parquet", "a")
            fr = BP.fetch_funding_history(f"{sym}USDT", (f0 or now_us - KEEP_DAYS * DAY_US) // 1000 + 1, now_us // 1000)
            _merge(d / "fund.parquet", pl.DataFrame({"a": [int(r["fundingTime"]) * 1000 for r in fr], "v": [float(r["fundingRate"]) for r in fr]},
                                                    schema={"a": pl.Int64, "v": pl.Float64}), "a", now_us)
            st[sym] = "ok"
        except Exception as e:  # noqa: BLE001 — 종목 하나 실패가 나머지를 막지 않게(엔진이 신선도 문으로 판정)
            st[sym] = f"{type(e).__name__}: {str(e)[:120]}"
    try:
        r = deribit.fetch_volatility_index("BTC", (now_us - KEEP_DAYS * DAY_US) // 1000, now_us // 1000)
        _merge(LIVE / "dvol.parquet", pl.DataFrame({"a": [int(x[0]) * 1000 + H_US for x in r], "v": [float(x[4]) for x in r]},
                                                   schema={"a": pl.Int64, "v": pl.Float64}), "a", now_us)
        st["DVOL"] = "ok"
    except Exception as e:  # noqa: BLE001
        st["DVOL"] = f"{type(e).__name__}: {str(e)[:120]}"
    size = sum(p.stat().st_size for p in LIVE.rglob("*.parquet"))
    if size > CAP_BYTES:
        raise RuntimeError(f"live 캐시 {size/1e6:.0f}MB > 상한 {CAP_BYTES/1e6:.0f}MB")
    return st


def bars_topup(sym: str) -> pl.DataFrame | None:
    fn = LIVE / sym / "bars_1m.parquet"
    return pl.read_parquet(fn) if fn.exists() else None


def ctx_topup(sym: str) -> dict:
    out = {}
    for name in ("oi", "top_ls", "g_ls", "fund"):
        fn = LIVE / sym / f"{name}.parquet"
        if fn.exists():
            x = pl.read_parquet(fn); out[name] = (x["a"].to_numpy().astype(np.int64), x["v"].to_numpy().astype(float))
    return out


def dvol_topup():
    fn = LIVE / "dvol.parquet"
    if not fn.exists():
        return np.array([], np.int64), np.array([])
    x = pl.read_parquet(fn)
    return x["a"].to_numpy().astype(np.int64), x["v"].to_numpy().astype(float)


def last_minute(sym: str) -> int:
    """REST 캐시의 마지막 1분봉 시작 시각(없으면 0)."""
    return _last(LIVE / sym / "bars_1m.parquet", "t") or 0
