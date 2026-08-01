"""관제 데스크(:9103) 계약 잠금 — safety REFUTE(2026-08-01) S2 #2 봉합.

이 저장소에서 runtime 기동/정지와 kill 래치 trip/clear에 닿는 유일한 네트워크 리스너의
안전 계약 4종을 잠근다. 어떤 테스트도 실제 ``./ctl``·kill CLI를 실행하지 않는다 —
전부 거부 경로(403/400) 또는 read-only 정적 검사만 친다.
"""
from __future__ import annotations

import inspect
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import scripts.ops.crypto_desk as desk


@pytest.fixture()
def desk_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), desk.DeskHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _post(base: str, path: str, payload: dict, headers: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_post_without_desk_header_is_rejected(desk_server):
    """잠금 ②: 커스텀 헤더 없는 POST(form-CSRF 클래스) = 403, 부작용 0."""
    code, body = _post(desk_server, "/api/ctl", {"target": "bot", "action": "stop"}, {})
    assert code == 403
    assert "desk header" in body["error"]
    code, body = _post(desk_server, "/api/kill", {"op": "manual", "reason": "x"}, {})
    assert code == 403


def test_cross_origin_post_is_rejected_even_with_header(desk_server):
    """잠금 ③: 타 Origin은 헤더가 있어도 403."""
    code, body = _post(
        desk_server,
        "/api/ctl",
        {"target": "bot", "action": "stop"},
        {"X-Crypto-Desk": "1", "Origin": "http://evil.example"},
    )
    assert code == 403
    assert "cross-origin" in body["error"]


def test_disallowed_ctl_combinations_never_reach_subprocess(desk_server):
    """잠금 ①: allowlist 밖 조합 = 400 (subprocess 미도달)."""
    for target, action in (
        ("bot", "delete"),
        ("all", "restart"),
        ("dash", "status; rm -rf /"),
        ("../ctl", "start"),
    ):
        code, body = _post(
            desk_server,
            "/api/ctl",
            {"target": target, "action": action},
            {"X-Crypto-Desk": "1"},
        )
        assert code == 400, (target, action)
        assert "disallowed" in body["error"]


def test_responses_carry_antiframing_and_ownership_headers(desk_server):
    """클릭재킹 봉합(S2 #1) + 포트 소유증명 서명(S2 #3)이 모든 표면에 실린다."""
    with urllib.request.urlopen(desk_server + "/", timeout=5) as resp:
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert "frame-ancestors 'none'" in resp.headers["Content-Security-Policy"]
        assert resp.headers["X-Crypto-Desk-Server"] == "1"


def test_notifier_loop_is_observation_only():
    """잠금 ④: 배경 폴러는 어떤 제어 경로도 호출하지 않는다(무인 kill/기동 원천 배제)."""
    source = inspect.getsource(desk._notifier_loop)
    assert "_run_ctl" not in source
    assert "_run_kill" not in source
    assert "subprocess" not in source  # 알림은 _notify(osascript) 헬퍼 경유뿐


def test_bind_host_is_loopback_constant():
    assert desk.DESK_HOST == "127.0.0.1"
