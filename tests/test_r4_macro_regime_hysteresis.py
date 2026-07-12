"""R4-② macro regime 히스테리시스 (dwell-time 평활) — macro_regime_provider.

핀: (a) flag=0 → byte-identical(원시 라벨, store 미생성). (b) dwell 이 min_duration 내 반대 flip 보류
(직전 라벨 유지). (c) min_duration 경과 후 flip 수용. (d) degraded 결과는 dwell 우회(outage 가 dwell
오염 안 함). (e) store 실패 → 원시 라벨 fail-soft. (f) 전이 로깅(byte-identical observe).
dwell=wall-clock(_utc_now 주입), 캐시 TTL=monotonic — 분리(시계 desync 차단).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import trade.observe.macro_bias as macro_bias
import trade.observe.macro_regime_provider as provider


@pytest.fixture(autouse=True)
def _reset(monkeypatch, tmp_path):
    for k in ("CRYPTO_MACRO_REGIME_RESOLVE_ENABLED", "CRYPTO_REGIME_CACHE_TTL_SEC",
              "CRYPTO_MACRO_REGIME_HYSTERESIS_MIN", "CRYPTO_MACRO_REGIME_HYSTERESIS_PATH"):
        monkeypatch.delenv(k, raising=False)
    # store 를 tmp 로 격리(라이브 data/regime_state 미오염)
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_HYSTERESIS_PATH", str(tmp_path / "_macro.json"))
    provider.reset_cache()
    yield
    provider.reset_cache()


def _patch_seq(monkeypatch, values):
    """compute_macro_bias 가 호출마다 values 순서대로 반환(마지막 값 유지)."""
    seq = list(values)
    idx = {"i": 0}

    def _fn(*a, **k):
        v = seq[min(idx["i"], len(seq) - 1)]
        idx["i"] += 1
        return v
    monkeypatch.setattr(macro_bias, "compute_macro_bias", _fn)


def _fixed_clock(monkeypatch, start=None):
    clock = {"t": start or datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(provider, "_utc_now", lambda: clock["t"])
    return clock


def test_flag_off_byte_identical_no_store(monkeypatch, tmp_path):
    """flag 미설정(0) → 원시 라벨 그대로 emit, store 파일 미생성."""
    _patch_seq(monkeypatch, [{"risk_regime": "ON"}, {"risk_regime": "OFF"}])
    s1 = provider.get_macro_regime(force_refresh=True)
    s2 = provider.get_macro_regime(force_refresh=True)
    assert s1.risk_regime == "ON" and s2.risk_regime == "OFF"   # 원시 그대로(평활 없음)
    assert not (tmp_path / "_macro.json").exists()              # store 미접촉


def test_dwell_holds_flip_within_window(monkeypatch):
    """dwell 15m: ON 후 5분 만에 OFF 발생 → 보류(ON 유지)."""
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_HYSTERESIS_MIN", "15")
    _patch_seq(monkeypatch, [{"risk_regime": "ON"}, {"risk_regime": "OFF"}])
    clock = _fixed_clock(monkeypatch)
    s1 = provider.get_macro_regime(force_refresh=True)
    assert s1.risk_regime == "ON"
    clock["t"] += timedelta(minutes=5)                          # < 15m
    s2 = provider.get_macro_regime(force_refresh=True)
    assert s2.risk_regime == "ON"                               # 평활: OFF 보류
    assert s2.threshold_regime == "on"


def test_dwell_accepts_flip_after_window(monkeypatch):
    """dwell 15m: ON 후 20분 뒤 OFF → 수용(OFF emit)."""
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_HYSTERESIS_MIN", "15")
    _patch_seq(monkeypatch, [{"risk_regime": "ON"}, {"risk_regime": "OFF"}])
    clock = _fixed_clock(monkeypatch)
    provider.get_macro_regime(force_refresh=True)               # ON
    clock["t"] += timedelta(minutes=20)                         # > 15m
    s2 = provider.get_macro_regime(force_refresh=True)
    assert s2.risk_regime == "OFF"                              # dwell 경과 → flip 수용


def test_degraded_bypasses_dwell(monkeypatch):
    """source=degraded(데이터 outage transient NEUTRAL)는 dwell 우회 + store 미접촉."""
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_HYSTERESIS_MIN", "15")
    _patch_seq(monkeypatch, [
        {"risk_regime": "OFF", "source": "live"},
        {"risk_regime": "NEUTRAL", "source": "degraded"},      # outage
    ])
    clock = _fixed_clock(monkeypatch)
    provider.get_macro_regime(force_refresh=True)               # OFF (dwell 시작)
    clock["t"] += timedelta(minutes=1)
    s2 = provider.get_macro_regime(force_refresh=True)
    assert s2.risk_regime == "NEUTRAL" and s2.source == "degraded"  # degraded 는 원시 emit(보류 안 함)


def test_store_failure_failsoft_to_raw(monkeypatch):
    """store propose 예외 → 원시 라벨 fail-soft(행동 보존)."""
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_HYSTERESIS_MIN", "15")
    _patch_seq(monkeypatch, [{"risk_regime": "OFF"}])
    _fixed_clock(monkeypatch)

    class _BoomStore:
        def __init__(self, *a, **k):
            pass

        def propose(self, *a, **k):
            raise RuntimeError("disk fail")
    import trade.infra.state.regime_state as rs
    monkeypatch.setattr(rs, "RegimeStateStore", _BoomStore)
    s = provider.get_macro_regime(force_refresh=True)
    assert s.risk_regime == "OFF"                               # 예외에도 원시 라벨


def test_transition_logged(monkeypatch, caplog):
    """emit 라벨 전이 시 observe 로그(byte-identical, flag=0)."""
    _patch_seq(monkeypatch, [{"risk_regime": "ON"}, {"risk_regime": "OFF"}])
    with caplog.at_level("INFO", logger="trade.observe.macro_regime_provider"):
        provider.get_macro_regime(force_refresh=True)
        provider.get_macro_regime(force_refresh=True)
    txt = caplog.text
    assert "macro_regime_transition" in txt
    assert "to=OFF" in txt and "raw=OFF" in txt
