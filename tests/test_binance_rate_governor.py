"""tests/test_binance_rate_governor.py — F6 shared rate-limit governor.

배경(SYSTEM_FLOW_MAP F6): ``BinanceLiveClient._get`` 이 HTTP 429(rate limit)/418(IP ban)
을 일반 URLError 와 동일 취급 → Retry-After 무시·backoff 없음·4워커 공유 쿨다운 없음. 심볼
10+ 확장 시 IP ban 위험. 이 테스트는 (i) 429+Retry-After → 전역 쿨다운 설정·후속 대기,
(ii) Retry-After 없음 → 지수 backoff 증가·성공 시 리셋, (iii) env=0 → 구 거동,
(iv) 429 아닌 에러 → 기존 경로를 mock urlopen(실 네트워크 없음) + monkeypatch 계측으로 검증한다.
"""
from __future__ import annotations

import json
import logging
import urllib.error
from email.message import Message
from unittest.mock import MagicMock

import pytest

from engine.observe.scanner import binance_live_client as blc
from engine.observe.scanner.binance_live_client import BinanceLiveClient


class _FakeResp:
    """urlopen() 컨텍스트매니저 대체 — .read() 로 JSON 바이트 반환."""

    def __init__(self, payload):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps(self._payload).encode()


def _http_error(code: int, retry_after=None) -> urllib.error.HTTPError:
    hdrs = Message()
    if retry_after is not None:
        hdrs["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError("https://fapi.binance.com/x", code, "err", hdrs, None)


def _raise(exc):
    raise exc


class _Clock:
    """monkeypatch 로 time.monotonic 을 대체해 결정적 시각 제어."""

    def __init__(self, start: float = 1000.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


@pytest.fixture
def gov(monkeypatch):
    """프로세스-전역 governor 상태를 리셋하고 monotonic/sleep 을 계측 가능하게 대체."""
    monkeypatch.setattr(blc, "_governor_cooldown_until", 0.0)
    monkeypatch.setattr(blc, "_governor_backoff_sec", 0.0)
    monkeypatch.setenv("CRYPTO_RATE_GOVERNOR_ENABLED", "1")
    clock = _Clock()
    sleeper = MagicMock()
    monkeypatch.setattr(blc.time, "monotonic", clock)
    monkeypatch.setattr(blc.time, "sleep", sleeper)
    return clock, sleeper


def _set_urlopen(monkeypatch, fn):
    monkeypatch.setattr(blc.urllib.request, "urlopen", fn)


# ----------------------------------------------------------------------
# (i) 429 + Retry-After → 전역 쿨다운 설정 + 후속 _get 대기
# ----------------------------------------------------------------------
def test_429_retry_after_opens_cooldown_and_next_get_waits(gov, monkeypatch, caplog):
    clock, sleeper = gov
    client = BinanceLiveClient()

    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(429, retry_after=5)))
    with caplog.at_level(logging.WARNING, logger=blc.__name__):
        assert client._get("/fapi/v1/klines") is None  # 429 → 기존 실패 경로(None)

    # 전역 쿨다운이 now(1000) + Retry-After(5) 로 설정
    assert blc._governor_cooldown_until == clock.t + 5.0
    assert sleeper.call_count == 0  # 쿨다운 *설정* 자체는 sleep 하지 않음
    assert sum(r.levelno == logging.WARNING for r in caplog.records) == 1

    # 후속 _get 은 열린 쿨다운을 보고 대기(잔여 5s < 캡 10s)
    _set_urlopen(monkeypatch, lambda *a, **k: _FakeResp({"ok": 1}))
    assert client._get("/fapi/v1/klines") == {"ok": 1}
    sleeper.assert_called_once_with(5.0)


def test_per_call_wait_is_capped(gov, monkeypatch):
    """Retry-After 60s 라도 한 번의 _get 은 최대 10s 만 대기(무한 대기 금지)."""
    clock, sleeper = gov
    client = BinanceLiveClient()

    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(429, retry_after=60)))
    client._get("/x")
    assert blc._governor_cooldown_until == clock.t + 60.0

    _set_urlopen(monkeypatch, lambda *a, **k: _FakeResp({"ok": 1}))
    client._get("/x")
    sleeper.assert_called_once_with(10.0)  # 잔여 60s → 캡 10s


# ----------------------------------------------------------------------
# (ii) Retry-After 없음 → 지수 backoff 증가 + 성공 시 리셋
# ----------------------------------------------------------------------
def test_no_retry_after_exponential_backoff_then_reset_on_success(gov, monkeypatch):
    clock, _ = gov
    client = BinanceLiveClient()

    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(429)))  # 헤더 없음
    client._get("/x")
    assert blc._governor_backoff_sec == 2.0
    assert blc._governor_cooldown_until == 1000.0 + 2.0

    clock.advance(3)  # 쿨다운(1002) 만료 후 재발
    client._get("/x")
    assert blc._governor_backoff_sec == 4.0  # ×2
    assert blc._governor_cooldown_until == 1003.0 + 4.0

    clock.advance(10)  # 만료
    _set_urlopen(monkeypatch, lambda *a, **k: _FakeResp({"ok": 1}))
    assert client._get("/x") == {"ok": 1}
    assert blc._governor_backoff_sec == 0.0  # 성공 시 리셋

    clock.advance(1)
    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(429)))
    client._get("/x")
    assert blc._governor_backoff_sec == 2.0  # 리셋 후 base 부터 재시작


def test_backoff_capped_at_ceiling(gov, monkeypatch):
    """연속 재발 시 backoff 는 60s 상한을 넘지 않는다."""
    clock, _ = gov
    client = BinanceLiveClient()
    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(429)))

    expected = [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]
    for exp in expected:
        client._get("/x")
        assert blc._governor_backoff_sec == exp
        clock.advance(100)  # 항상 쿨다운 만료 → 매번 escalation


def test_burst_within_open_window_no_escalation_and_single_warn(gov, monkeypatch, caplog):
    """열린 쿨다운 창 안에서 온 429(형제 워커 burst)는 backoff 를 올리지도, 재로그하지도 않는다."""
    clock, _ = gov
    client = BinanceLiveClient()
    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(429)))

    with caplog.at_level(logging.WARNING, logger=blc.__name__):
        client._get("/x")  # 쿨다운 1002, backoff 2, WARN 1회
        client._get("/x")  # 여전히 창 안(now=1000<1002) → no-op

    assert blc._governor_backoff_sec == 2.0
    assert blc._governor_cooldown_until == 1002.0
    assert sum(r.levelno == logging.WARNING for r in caplog.records) == 1


# ----------------------------------------------------------------------
# (iii) env=0 → governor 우회(구 거동)
# ----------------------------------------------------------------------
def test_disabled_bypasses_governor(gov, monkeypatch):
    clock, sleeper = gov
    monkeypatch.setenv("CRYPTO_RATE_GOVERNOR_ENABLED", "0")
    client = BinanceLiveClient()

    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(429, retry_after=30)))
    assert client._get("/x") is None  # 429 → None (구 거동)
    assert blc._governor_cooldown_until == 0.0  # 쿨다운 미설정
    assert blc._governor_backoff_sec == 0.0
    assert sleeper.call_count == 0  # 대기 없음


# ----------------------------------------------------------------------
# (iv) 429/418 아닌 에러 → 기존 경로 그대로 (byte-identical None)
# ----------------------------------------------------------------------
def test_non_rate_limit_http_error_uses_legacy_path(gov, monkeypatch):
    clock, sleeper = gov
    client = BinanceLiveClient()

    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(500)))
    assert client._get("/x") is None
    assert blc._governor_cooldown_until == 0.0  # 500 은 쿨다운 안 염

    _set_urlopen(monkeypatch, lambda *a, **k: _raise(urllib.error.URLError("boom")))
    assert client._get("/x") is None
    assert blc._governor_cooldown_until == 0.0
    assert sleeper.call_count == 0


def test_418_ip_ban_also_opens_cooldown(gov, monkeypatch):
    clock, _ = gov
    client = BinanceLiveClient()
    _set_urlopen(monkeypatch, lambda *a, **k: _raise(_http_error(418)))
    assert client._get("/x") is None
    assert blc._governor_cooldown_until == 1000.0 + 2.0  # 418 도 governor 대상


def test_success_returns_parsed_payload_and_no_cooldown(gov, monkeypatch):
    clock, sleeper = gov
    client = BinanceLiveClient()
    _set_urlopen(monkeypatch, lambda *a, **k: _FakeResp([1, 2, 3]))
    assert client._get("/x") == [1, 2, 3]
    assert blc._governor_cooldown_until == 0.0
    assert sleeper.call_count == 0
