"""IMP-362: macro_regime_provider SSOT 단위 테스트.

근본 원인 검증: regime 이 단일 SSOT 에서 산출되어 두 소비자(scanner threshold,
signal preset)가 **같은 값**을 본다. 계약(upper/lower), TTL 캐시(중복 호출 수렴),
플래그 OFF 고정, None/예외/이상값 fallback, thread-safety, 두 경로 parity 검증.
"""

from __future__ import annotations

import threading

import pytest

import trade.observe.macro_bias as macro_bias
import trade.observe.macro_regime_provider as provider
from engine.decide.signal.regime_preset_selector import RegimePresetSelector
from trade.observe.scanner.market_data import _resolve_market_regime


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.delenv("CRYPTO_MACRO_REGIME_RESOLVE_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_REGIME_CACHE_TTL_SEC", raising=False)
    provider.reset_cache()
    yield
    provider.reset_cache()


def _patch(monkeypatch, value, counter=None):
    def _fn(*a, **k):
        if counter is not None:
            counter["n"] += 1
        return value
    monkeypatch.setattr(macro_bias, "compute_macro_bias", _fn)


# ── 계약: upper/lower 동시 제공 ───────────────────────────────────────
@pytest.mark.parametrize("upper,lower", [("ON", "on"), ("OFF", "off"), ("NEUTRAL", "neutral")])
def test_contract_upper_and_lower(monkeypatch, upper, lower):
    _patch(monkeypatch, {"risk_regime": upper, "reasons": ("r",)})
    snap = provider.get_macro_regime()
    assert snap.risk_regime == upper
    assert snap.threshold_regime == lower
    assert snap.reasons == ("r",)
    assert snap.error is None


# ── TTL 캐시: 중복 호출 1회로 수렴 (SSOT S3 해소) ─────────────────────
def test_ttl_cache_collapses_calls(monkeypatch):
    counter = {"n": 0}
    _patch(monkeypatch, {"risk_regime": "ON"}, counter)
    for _ in range(5):
        provider.get_macro_regime()
    assert counter["n"] == 1


def test_force_refresh_recomputes(monkeypatch):
    counter = {"n": 0}
    _patch(monkeypatch, {"risk_regime": "ON"}, counter)
    provider.get_macro_regime()
    provider.get_macro_regime(force_refresh=True)
    assert counter["n"] == 2


def test_reset_cache_recomputes(monkeypatch):
    counter = {"n": 0}
    _patch(monkeypatch, {"risk_regime": "ON"}, counter)
    provider.get_macro_regime()
    provider.reset_cache()
    provider.get_macro_regime()
    assert counter["n"] == 2


# ── 플래그 OFF → neutral 고정, compute 미호출 ─────────────────────────
def test_flag_off_pins_neutral_no_compute(monkeypatch):
    counter = {"n": 0}
    _patch(monkeypatch, {"risk_regime": "ON"}, counter)
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_RESOLVE_ENABLED", "0")
    snap = provider.get_macro_regime()
    assert snap.risk_regime == "NEUTRAL"
    assert snap.threshold_regime == "neutral"
    assert snap.source == "disabled"
    assert counter["n"] == 0


# ── fallback: None/이상값/예외 → neutral, 미캐시(재시도 가능) ──────────
def test_invalid_value_neutral_not_cached(monkeypatch):
    counter = {"n": 0}
    _patch(monkeypatch, {"risk_regime": "WEIRD"}, counter)
    s1 = provider.get_macro_regime()
    s2 = provider.get_macro_regime()
    assert s1.threshold_regime == "neutral"
    assert s1.source == "degraded"
    assert counter["n"] == 2  # 미캐시 → 매번 재시도


def test_none_result_neutral(monkeypatch):
    _patch(monkeypatch, None)
    assert provider.get_macro_regime().threshold_regime == "neutral"


def test_degraded_result_not_cached(monkeypatch):
    # Codex S2-B: 정상 dict 라도 source="degraded"(yfinance 일시 실패)면 캐시 X →
    # 데이터 복구 시 즉시 반영(neutral 고정 회피).
    counter = {"n": 0}
    _patch(monkeypatch, {"risk_regime": "NEUTRAL", "source": "degraded"}, counter)
    s1 = provider.get_macro_regime()
    provider.get_macro_regime()
    assert s1.source == "degraded"
    assert s1.threshold_regime == "neutral"
    assert counter["n"] == 2  # 미캐시 → 재시도


def test_live_result_is_cached(monkeypatch):
    counter = {"n": 0}
    _patch(monkeypatch, {"risk_regime": "OFF", "source": "live"}, counter)
    provider.get_macro_regime()
    provider.get_macro_regime()
    assert counter["n"] == 1  # live → TTL 캐시


def test_exception_neutral_not_cached(monkeypatch):
    counter = {"n": 0}

    def _boom(*a, **k):
        counter["n"] += 1
        raise RuntimeError("net down")

    monkeypatch.setattr(macro_bias, "compute_macro_bias", _boom)
    s = provider.get_macro_regime()
    provider.get_macro_regime()
    assert s.threshold_regime == "neutral"
    assert s.source == "error"
    assert s.error is not None
    assert counter["n"] == 2  # 에러 미캐시 → 재시도


# ── 두 소비자 PARITY: scanner threshold == preset selector 가 같은 SSOT ─
@pytest.mark.parametrize("upper,lower", [("ON", "on"), ("OFF", "off"), ("NEUTRAL", "neutral")])
def test_two_consumers_see_same_regime(monkeypatch, upper, lower):
    _patch(monkeypatch, {"risk_regime": upper})
    # scanner 경로
    assert _resolve_market_regime() == lower
    # preset selector 경로 (같은 SSOT 캐시 소비)
    sel = RegimePresetSelector()
    assert sel._get_regime() == upper
    # 한 번만 compute 됐는지(같은 캐시) — 둘이 절대 갈리지 않음
    assert provider.get_macro_regime().risk_regime == upper


# ── thread-safety: 동시 호출에도 단일 compute + 일관 결과 ─────────────
def test_concurrent_access_single_compute(monkeypatch):
    counter = {"n": 0}
    lock = threading.Lock()

    def _fn(*a, **k):
        with lock:
            counter["n"] += 1
        return {"risk_regime": "OFF"}

    monkeypatch.setattr(macro_bias, "compute_macro_bias", _fn)
    results = []
    rlock = threading.Lock()

    def _worker():
        r = provider.get_macro_regime().threshold_regime
        with rlock:
            results.append(r)

    threads = [threading.Thread(target=_worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(r == "off" for r in results)
    assert counter["n"] == 1  # RLock + 캐시 → 단일 compute
