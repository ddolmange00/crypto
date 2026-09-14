"""Resilient DNS resolution — last-known-good fallback for transient resolver outages.

증상 (2026-07-25/26 실측, `logs/v3_runtime.log`):

    scan[scan:301]: symbols=6 health=[BTCUSDT=network_exhausted:
        <urlopen error [Errno 8] nodename nor servname provided, or not known> ETH...=...]
    telegram send FAILED: Telegram network error: <urlopen error [Errno 8] nodename nor servname ...>

바이낸스 6심볼 **전부**와 텔레그램(`api.telegram.org` — 완전히 다른 호스트)이 **같은 순간 같은
`EAI_NONAME`** 로 죽었다. 특정 벤더 차단이나 TLS 순단이 아니라 **이 호스트의 DNS 리졸버가 통째로
먹통이 된 것**이다(이 기기의 nameserver 는 공유기 단독: `192.168.0.1`. 소비자 공유기의 DNS 포워더가
간헐적으로 wedge 되는 것은 흔한 고장이며, 실측 패턴과 정확히 일치한다).

전파 경로: 모든 REST 호출이 매번 새 `getaddrinfo` 를 하므로 리졸버가 죽는 순간 관측이 전멸한다
→ 스냅샷 stale → `manage hold (stale frame)` · `kill tick: mark unavailable ... -> HOLD`.
**그 HOLD 자체는 옳은 안전 동작이다**(가짜 가격으로 관리하지 않는다). 문제는 그 앞단에서 관측이
필요 이상으로 오래 끊긴 것이고, 이 모듈이 그 구간을 메운다.

해법: 성공한 해석 결과를 캐시해 두고, `getaddrinfo` 가 **실패했을 때만** 최근 성공값으로 폴백한다.

왜 이 형태인가 (안전 계약):
  * **성공 경로 불변** — 리졸버가 정상이면 항상 새로 해석한다(캐시를 먼저 보지 않는다). 그래서 DNS
    기반 로드밸런싱/IP 로테이션이 그대로 살아 있고, 평시 거동은 byte-identical 이다.
  * **TLS·인증서 검증 불변** — 이 모듈은 *주소*만 제공한다. URL 의 호스트명은 그대로라서 SNI 와
    인증서 hostname 검증은 평소와 똑같이 수행된다. 주소를 바꿔치기하는 것이 아니라, **직전까지
    그 호스트가 실제로 가리키던 주소**를 잠깐 더 쓰는 것뿐이다.
  * **endpoint allowlist 불변** — 허용 목록은 URL 기준으로 상위에서 이미 강제된다. 여기서 호스트를
    새로 만들거나 리다이렉트하지 않는다.
  * **유한 staleness** — `stale_grace_seconds` 를 넘긴 캐시는 쓰지 않고 원래 예외를 그대로 올린다.
    영구히 죽은/회수된 IP 에 고착되지 않는다(진짜 장애는 여전히 장애로 보인다).
  * **fail-open 아님** — 캐시가 없으면 원래 예외를 그대로 올린다. 없는 경로를 만들어내지 않는다.

이것은 네트워크 계층 복원력이지 매매 로직이 아니다 — 진입 fail-closed, kill 권위, 90s frame bound
는 전부 그대로다. 리졸버 폴백은 "관측이 살아 있는 척"을 만들지 않는다: 실제 HTTP 가 성공해야만
스냅샷이 갱신된다.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from typing import Any, Optional, Tuple

logger = logging.getLogger(__name__)

# 성공 해석을 재사용할 수 있는 최대 나이. 5분: 바이낸스/텔레그램 A 레코드는 이 정도 창에서 안정적이고,
# 실측된 공유기 DNS 순단(수십 초~수 분)을 덮기에 충분하다. 이 값을 넘기면 폴백하지 않는다.
DEFAULT_STALE_GRACE_SECONDS = 300.0

_LOCK = threading.Lock()
_CACHE: dict[Tuple[Any, ...], Tuple[list, float]] = {}
_installed = False
_original_getaddrinfo = None


def _key(host: Any, port: Any, family: int, type_: int, proto: int) -> Tuple[Any, ...]:
    # 주소군/소켓타입까지 키에 포함해야 AF_INET 결과를 AF_INET6 요청에 잘못 돌려주지 않는다.
    return (host, port, family, type_, proto)


def install_resilient_resolver(
    *,
    stale_grace_seconds: float = DEFAULT_STALE_GRACE_SECONDS,
    clock: Optional[Any] = None,
) -> bool:
    """``socket.getaddrinfo`` 에 last-known-good 폴백을 설치한다(프로세스 1회, 멱등).

    Returns True 최초 설치 시, False 이미 설치돼 있을 때. 실패 시에도 예외를 올리지 않고 원래
    resolver 를 유지한다(부팅을 막지 않는다).
    """
    global _installed, _original_getaddrinfo
    if stale_grace_seconds <= 0:
        raise ValueError("stale_grace_seconds must be positive")
    now = clock or time.monotonic
    with _LOCK:
        if _installed:
            return False
        original = socket.getaddrinfo
        _original_getaddrinfo = original

        def _resilient_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):  # noqa: A002
            try:
                result = original(host, port, family, type, proto, flags)
            except socket.gaierror as exc:
                cached = _CACHE.get(_key(host, port, family, type, proto))
                if cached is None:
                    raise
                entry, stamped = cached
                age = now() - stamped
                if age > stale_grace_seconds:
                    raise
                logger.warning(
                    "DNS resolve failed for %s:%s (%s) — serving last-known-good address "
                    "(age %.0fs <= grace %.0fs). 관측 연속성 유지용 폴백이며 TLS 호스트명 검증은 불변.",
                    host,
                    port,
                    exc,
                    age,
                    stale_grace_seconds,
                )
                return entry
            if result:
                _CACHE[_key(host, port, family, type, proto)] = (result, now())
            return result

        socket.getaddrinfo = _resilient_getaddrinfo  # type: ignore[assignment]
        _installed = True
    logger.info(
        "resilient DNS resolver installed (last-known-good grace %.0fs) — 공유기 DNS 순단 시 "
        "관측 전멸을 막는다(성공 경로·TLS 검증·allowlist 불변).",
        stale_grace_seconds,
    )
    return True


def uninstall_resilient_resolver() -> None:
    """테스트용 원복 (프로세스 전역 패치를 되돌린다)."""
    global _installed, _original_getaddrinfo
    with _LOCK:
        if not _installed:
            return
        if _original_getaddrinfo is not None:
            socket.getaddrinfo = _original_getaddrinfo  # type: ignore[assignment]
        _original_getaddrinfo = None
        _installed = False
        _CACHE.clear()


def cached_host_count() -> int:
    """현재 캐시된 (host, port, family…) 엔트리 수 — 관측/테스트용."""
    with _LOCK:
        return len(_CACHE)


__all__ = [
    "DEFAULT_STALE_GRACE_SECONDS",
    "install_resilient_resolver",
    "uninstall_resilient_resolver",
    "cached_host_count",
]
