"""Resilient DNS resolver — last-known-good fallback contract (2026-07-26 DNS 순단 봉합).

실측 근거: 공유기 DNS(192.168.0.1) 순단으로 바이낸스 6심볼 + 텔레그램이 동시에 ``EAI_NONAME`` 로
전멸 → 관측 stale → manage/kill HOLD. 이 테스트는 폴백이 **관측 연속성만** 메우고 안전 계약(성공
경로 불변·유한 staleness·조작 금지)을 깨지 않음을 잠근다.
"""

from __future__ import annotations

import socket

import pytest

from auto_trade.storage import resolver


@pytest.fixture(autouse=True)
def _clean_resolver(monkeypatch):
    # Depend explicitly on monkeypatch so this finalizer runs first. Uninstall then restores
    # the per-test fake, and monkeypatch's own finalizer restores the real process resolver;
    # without this ordering the fake escaped into every later network test in the full suite.
    resolver.uninstall_resilient_resolver()
    yield
    resolver.uninstall_resilient_resolver()


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _install(clock, grace=300.0):
    assert resolver.install_resilient_resolver(stale_grace_seconds=grace, clock=clock) is True


_RESULT = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 443))]


def test_success_path_always_resolves_fresh_no_cache_read(monkeypatch):
    # 리졸버가 정상이면 캐시를 보지 않고 항상 새로 해석한다 → DNS 로드밸런싱/IP 로테이션 보존.
    clock = _Clock()
    calls = {"n": 0}

    def fake(host, port, family=0, type=0, proto=0, flags=0):
        calls["n"] += 1
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (f"10.0.0.{calls['n']}", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    _install(clock)
    first = socket.getaddrinfo("fapi.binance.com", 443)
    second = socket.getaddrinfo("fapi.binance.com", 443)
    assert calls["n"] == 2  # 매번 실제 해석
    assert first != second  # 새 결과가 그대로 통과(캐시가 가리지 않음)


def test_fallback_serves_last_known_good_on_gaierror(monkeypatch):
    # 성공 1회 후 리졸버가 죽으면 마지막 성공 주소로 폴백 → 관측이 전멸하지 않는다.
    clock = _Clock()
    state = {"fail": False}

    def fake(host, port, family=0, type=0, proto=0, flags=0):
        if state["fail"]:
            raise socket.gaierror(8, "nodename nor servname provided, or not known")
        return _RESULT

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    _install(clock)
    assert socket.getaddrinfo("fapi.binance.com", 443) == _RESULT  # 캐시 적재
    state["fail"] = True
    clock.t += 30.0
    assert socket.getaddrinfo("fapi.binance.com", 443) == _RESULT  # 순단 중 폴백


def test_fallback_expires_after_grace_real_outage_still_fails(monkeypatch):
    # staleness 는 유한하다: grace 초과면 폴백하지 않고 원래 예외를 그대로 올린다(진짜 장애는 장애로).
    clock = _Clock()
    state = {"fail": False}

    def fake(host, port, family=0, type=0, proto=0, flags=0):
        if state["fail"]:
            raise socket.gaierror(8, "nodename nor servname provided, or not known")
        return _RESULT

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    _install(clock, grace=300.0)
    socket.getaddrinfo("fapi.binance.com", 443)
    state["fail"] = True
    clock.t += 301.0
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("fapi.binance.com", 443)


def test_no_cache_means_no_fabrication(monkeypatch):
    # 캐시가 없으면 주소를 지어내지 않는다 — 원래 예외를 그대로 올린다(fail-open 아님).
    clock = _Clock()

    def fake(host, port, family=0, type=0, proto=0, flags=0):
        raise socket.gaierror(8, "nodename nor servname provided, or not known")

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    _install(clock)
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("never-resolved.example", 443)


def test_cache_is_keyed_per_host_and_family(monkeypatch):
    # 다른 호스트의 캐시로 폴백하지 않는다(호스트 혼선 금지).
    clock = _Clock()
    state = {"fail": False}

    def fake(host, port, family=0, type=0, proto=0, flags=0):
        if state["fail"]:
            raise socket.gaierror(8, "nodename nor servname provided, or not known")
        return _RESULT

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    _install(clock)
    socket.getaddrinfo("fapi.binance.com", 443)  # 이 호스트만 캐시
    state["fail"] = True
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("api.telegram.org", 443)  # 캐시 없음 → 폴백 없음


def test_non_gaierror_is_never_swallowed(monkeypatch):
    # DNS 이외의 실패(연결·TLS 등)는 폴백 대상이 아니다 — 그대로 전파.
    clock = _Clock()
    state = {"fail": False}

    def fake(host, port, family=0, type=0, proto=0, flags=0):
        if state["fail"]:
            raise OSError("connection layer failure")
        return _RESULT

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    _install(clock)
    socket.getaddrinfo("fapi.binance.com", 443)
    state["fail"] = True
    with pytest.raises(OSError):
        socket.getaddrinfo("fapi.binance.com", 443)


def test_install_is_idempotent_and_reversible(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _RESULT)
    original = socket.getaddrinfo
    assert resolver.install_resilient_resolver(clock=clock) is True
    assert resolver.install_resilient_resolver(clock=clock) is False  # 두 번째는 no-op
    resolver.uninstall_resilient_resolver()
    assert socket.getaddrinfo is original  # 원복
