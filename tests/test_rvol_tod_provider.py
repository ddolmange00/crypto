"""AB-0027 / IMP-377 D3 — rvol_tod_provider 단위 테스트.

검증: 결정성(candles[-1].timestamp 기반, datetime.now 미사용), lookahead 가드(현재봉 제외),
중앙값·zero-vol 제외, min-sample fallback, degraded(None)≠insufficient([]) + 미캐시, TTL 캐시
수렴·force_refresh·thread-safety, 2-플래그 observe/enforce + **롤백 정체성**(flag OFF=avg20 동일).
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from engine.observe.analysis import rvol_tod_provider as P
from engine.observe.scanner.market_data import Candle

_THU = datetime(2026, 1, 15, 14, 0, tzinfo=timezone.utc)   # 목요일 14:00 = weekday
_SAT = datetime(2026, 1, 17, 14, 0, tzinfo=timezone.utc)   # 토요일 14:00 = weekend


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ("CRYPTO_RVOL_TOD_ENABLED", "CRYPTO_RVOL_TOD_ENFORCE",
              "CRYPTO_RVOL_TOD_CACHE_TTL_SEC", "CRYPTO_RVOL_TOD_MIN_SAMPLE"):
        monkeypatch.delenv(k, raising=False)
    P.reset_cache()
    yield
    P.reset_cache()


def _mk(ts, vol):
    return Candle(ts, 100.0, 101.0, 99.0, 100.0, vol)


def _history(end, days=20, interval_min=15, hour14_vol=5000.0, other_vol=1000.0):
    """end 직전 days일치 15m 봉. hour-14 weekday 봉만 hour14_vol, 나머지 other_vol."""
    out = []
    t = end - timedelta(days=days)
    while t < end:
        is_h14_wd = (t.hour == 14 and t.weekday() < 5)
        out.append(_mk(t, hour14_vol if is_h14_wd else other_vol))
        t += timedelta(minutes=interval_min)
    return out


class _StubClient:
    """get_klines_range stub — value 반환(list/None/[]) + 호출 카운트."""
    def __init__(self, value, counter=None):
        self._value = value
        self._counter = counter

    def get_klines_range(self, symbol, interval, st, et, limit=1500):
        if self._counter is not None:
            self._counter["n"] += 1
        return self._value() if callable(self._value) else self._value


def _install(monkeypatch, value, counter=None):
    monkeypatch.setattr(P, "_get_client", lambda: _StubClient(value, counter))


def _enable(monkeypatch, enforce=False):
    # ENFORCE 는 2026-07-02 부터 default ON → 모드를 항상 명시(observe="0" rollback).
    monkeypatch.setenv("CRYPTO_RVOL_TOD_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_RVOL_TOD_ENFORCE", "1" if enforce else "0")


# ── 비활성 (default) ────────────────────────────────────────────────
def test_disabled_by_default(monkeypatch):
    _install(monkeypatch, _history(_THU))
    cur = [_mk(_THU, 9999.0)]
    b = P.compute_tod_baseline("BTCUSDT", _history(_THU) + cur, "15m")
    assert b.source == "disabled"
    assert P.tod_baseline_or_none("BTCUSDT", _history(_THU) + cur, "15m") is None


# ── 결정성 + 버킷 (candles[-1].timestamp, never now) ──────────────────
def test_bucket_from_candle_timestamp_weekday(monkeypatch):
    _enable(monkeypatch)
    candles = _history(_THU) + [_mk(_THU, 9999.0)]
    _install(monkeypatch, candles)
    b = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b.bucket_key == (14, "weekday")
    assert b.usable


def test_bucket_weekend_when_last_candle_saturday(monkeypatch):
    _enable(monkeypatch)
    # 토요일 14:00 기준 → weekend 버킷. history 에 weekend hour-14 봉이 있어야 표본.
    hist = []
    t = _SAT - timedelta(days=20)
    while t < _SAT:
        vol = 7000.0 if (t.hour == 14 and t.weekday() >= 5) else 1000.0
        hist.append(_mk(t, vol))
        t += timedelta(minutes=15)
    candles = hist + [_mk(_SAT, 1.0)]
    _install(monkeypatch, candles)
    b = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b.bucket_key == (14, "weekend")
    assert b.baseline_volume == 7000.0


# ── lookahead 가드 + 중앙값 ──────────────────────────────────────────
def test_current_bar_excluded_from_baseline(monkeypatch):
    _enable(monkeypatch)
    # 현재봉(9999)이 baseline 에 들어가면 median 이 부풀려짐 → 반드시 제외.
    candles = _history(_THU) + [_mk(_THU, 9999.0)]
    _install(monkeypatch, candles)
    b = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b.baseline_volume == 5000.0   # hour-14 weekday median, 9999 제외


def test_zero_volume_bars_excluded(monkeypatch):
    _enable(monkeypatch)
    # hour-14 weekday 버킷에 [0,0,1000,3000,5000] → zero 제외 후 median([1000,3000,5000])=3000
    base = _THU - timedelta(days=40)
    vols = [0.0, 0.0, 1000.0, 3000.0, 5000.0]
    hist = []
    # 5개의 서로 다른 목요일 14:00 봉 생성
    for i, v in enumerate(vols):
        hist.append(_mk(_THU - timedelta(days=7 * (i + 1)), v))
    candles = hist + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    monkeypatch.setenv("CRYPTO_RVOL_TOD_MIN_SAMPLE", "3")
    b = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b.sample == 3
    assert b.baseline_volume == 3000.0


def test_non_finite_volume_excluded(monkeypatch):
    # Codex S2: inf/nan 봉은 median/usable 오염 → finite 검증으로 제외.
    _enable(monkeypatch)
    vols = [float("inf"), float("nan"), 2000.0, 4000.0, 6000.0]  # finite 3개 → median=4000
    hist = [_mk(_THU - timedelta(days=7 * (i + 1)), v) for i, v in enumerate(vols)]
    candles = hist + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    monkeypatch.setenv("CRYPTO_RVOL_TOD_MIN_SAMPLE", "3")
    b = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b.sample == 3
    assert b.baseline_volume == 4000.0


def test_median_even_count(monkeypatch):
    _enable(monkeypatch)
    vols = [1000.0, 2000.0, 3000.0, 4000.0]   # median = 2500
    hist = [_mk(_THU - timedelta(days=7 * (i + 1)), v) for i, v in enumerate(vols)]
    candles = hist + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    monkeypatch.setenv("CRYPTO_RVOL_TOD_MIN_SAMPLE", "4")
    b = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b.baseline_volume == 2500.0


# ── min-sample fallback ──────────────────────────────────────────────
def test_insufficient_when_below_min_sample(monkeypatch):
    _enable(monkeypatch)
    # days=5 → weekday hour-14 표본 ~12개(시각당 4개 15m봉). min_sample=50 으로 부족 강제.
    monkeypatch.setenv("CRYPTO_RVOL_TOD_MIN_SAMPLE", "50")
    candles = _history(_THU, days=5) + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    b = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b.source == "insufficient"
    assert P.tod_baseline_or_none("BTCUSDT", candles, "15m") is None


# ── degraded(None) ≠ insufficient([]) + 미캐시 ───────────────────────
def test_degraded_none_not_cached(monkeypatch):
    _enable(monkeypatch)
    counter = {"n": 0}
    _install(monkeypatch, None, counter)        # 네트워크 실패
    candles = [_mk(_THU, 1.0)]
    b1 = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    b2 = P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert b1.source == "degraded" and b2.source == "degraded"
    assert counter["n"] == 2                    # 미캐시 → 매번 재시도


def test_insufficient_on_empty_range(monkeypatch):
    _enable(monkeypatch)
    _install(monkeypatch, [])                   # 빈 범위(정상 응답)
    b = P.compute_tod_baseline("BTCUSDT", [_mk(_THU, 1.0)], "15m")
    assert b.source == "insufficient"


# ── TTL 캐시 수렴 / force_refresh ────────────────────────────────────
def test_ttl_cache_collapses_fetches(monkeypatch):
    _enable(monkeypatch)
    counter = {"n": 0}
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, lambda: list(candles), counter)
    for _ in range(5):
        P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert counter["n"] == 1


def test_force_refresh_refetches(monkeypatch):
    _enable(monkeypatch)
    counter = {"n": 0}
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, lambda: list(candles), counter)
    P.compute_tod_baseline("BTCUSDT", candles, "15m")
    P.compute_tod_baseline("BTCUSDT", candles, "15m", force_refresh=True)
    assert counter["n"] == 2


def test_ttl_zero_refetches(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setenv("CRYPTO_RVOL_TOD_CACHE_TTL_SEC", "0")
    counter = {"n": 0}
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, lambda: list(candles), counter)
    P.compute_tod_baseline("BTCUSDT", candles, "15m")
    P.compute_tod_baseline("BTCUSDT", candles, "15m")
    assert counter["n"] == 2


def test_thread_safety_single_fetch(monkeypatch):
    _enable(monkeypatch)
    counter = {"n": 0}
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, lambda: list(candles), counter)
    errs = []

    def worker():
        try:
            P.compute_tod_baseline("BTCUSDT", candles, "15m")
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errs
    assert counter["n"] == 1   # RLock + TTL → 단일 fetch


# ── 2-플래그 observe/enforce + 롤백 정체성 ───────────────────────────
def test_gate_baseline_rollback_identity_when_disabled(monkeypatch):
    # flag OFF (default) → avg_fallback byte-identical
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    assert P.gate_volume_baseline("BTCUSDT", candles, "15m", 1234.5, 2000.0, 1.5, "x") == 1234.5


def test_gate_baseline_observe_returns_avg_fallback(monkeypatch):
    _enable(monkeypatch)  # ENABLED=1, ENFORCE 명시 "0" → observe (rollback 경로)
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    # tod 는 5000 이지만 observe 는 avg_fallback(1000) 반환 → 게이트 무변경
    assert P.gate_volume_baseline("BTCUSDT", candles, "15m", 1000.0, 2000.0, 1.5, "x") == 1000.0


def test_gate_baseline_enforce_returns_tod(monkeypatch):
    _enable(monkeypatch, enforce=True)
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    assert P.gate_volume_baseline("BTCUSDT", candles, "15m", 1000.0, 2000.0, 1.5, "x") == 5000.0


def test_gate_baseline_default_unset_enforces_tod(monkeypatch):
    # 2026-07-02 도리: ENFORCE 미설정(default) = enforce → tod baseline 사용.
    monkeypatch.setenv("CRYPTO_RVOL_TOD_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_RVOL_TOD_ENFORCE", raising=False)
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    assert P.gate_volume_baseline("BTCUSDT", candles, "15m", 1000.0, 2000.0, 1.5, "x") == 5000.0


def test_gate_baseline_enforce_falls_back_when_insufficient(monkeypatch):
    _enable(monkeypatch, enforce=True)
    monkeypatch.setenv("CRYPTO_RVOL_TOD_MIN_SAMPLE", "999")  # 표본 부족 강제
    candles = _history(_THU) + [_mk(_THU, 1.0)]
    _install(monkeypatch, candles)
    # enforce 라도 usable 아니면 avg_fallback (롤백 안전)
    assert P.gate_volume_baseline("BTCUSDT", candles, "15m", 777.0, 2000.0, 1.5, "x") == 777.0


def test_gate_baseline_enforce_falls_back_when_degraded(monkeypatch):
    _enable(monkeypatch, enforce=True)
    _install(monkeypatch, None)  # 네트워크 실패
    candles = [_mk(_THU, 1.0)]
    assert P.gate_volume_baseline("BTCUSDT", candles, "15m", 555.0, 2000.0, 1.5, "x") == 555.0


# ── market_rvol_ratio (D4 bellwether) ────────────────────────────────
def test_market_rvol_ratio_numerator_baseline_consistent(monkeypatch):
    """분자=마지막 closed 봉([-2]), 분모=그 봉의 (시각,요일군) tod중앙값 — 동일 버킷 정합."""
    _enable(monkeypatch)  # CRYPTO_RVOL_TOD_ENABLED=1
    end = datetime(2026, 1, 15, 14, 30, tzinfo=timezone.utc)  # Thu 14:30
    hist = []
    t = end - timedelta(days=20)
    while t < end:
        is_h14_wd = (t.hour == 14 and t.weekday() < 5)
        hist.append(_mk(t, 5000.0 if is_h14_wd else 1000.0))
        t += timedelta(minutes=15)
    # hist[-1]=14:15(forming→drop), hist[-2]=14:00(마지막 closed=분자). 분자만 7500 으로 override.
    hist[-2] = _mk(hist[-2].timestamp, 7500.0)
    assert hist[-2].timestamp.hour == 14

    class Stub:
        def get_candles(self, s, i, limit=64):
            return list(hist[-64:])
        def get_klines_range(self, s, i, st, et, limit=1500):
            return list(hist)
    monkeypatch.setattr(P, "_get_client", lambda: Stub())
    P.reset_cache()
    r = P.market_rvol_ratio("BTCUSDT", "15m")
    # 분자 7500 / hour-14-weekday median 5000 (분자 봉은 baseline 에서 제외) = 1.5
    assert r is not None and abs(r - 1.5) < 1e-9, r


def test_market_rvol_ratio_none_when_disabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_RVOL_TOD_ENABLED", raising=False)
    assert P.market_rvol_ratio("BTCUSDT", "15m") is None


def test_market_rvol_ratio_none_on_short_candles(monkeypatch):
    _enable(monkeypatch)
    class Stub:
        def get_candles(self, s, i, limit=64):
            return [_mk(_THU, 1.0)]   # <2 봉
        def get_klines_range(self, *a, **k):
            return []
    monkeypatch.setattr(P, "_get_client", lambda: Stub())
    P.reset_cache()
    assert P.market_rvol_ratio("BTCUSDT", "15m") is None
