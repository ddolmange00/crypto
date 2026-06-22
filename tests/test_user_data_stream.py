"""engine/infra/ws/user_data_stream — S1-4 C: ACCOUNT_UPDATE 파싱/baseline/ghost 검증.

WS 연결 없이 _handle_message 를 직접 호출(가짜 listenKey 콜백)해 parse/delta/flat-drop/
callback/listenKeyExpired 동작을 단위 검증.
"""
from __future__ import annotations

import time

from engine.infra.ws.user_data_stream import UserDataStreamClient


def _uds(on_update=None) -> UserDataStreamClient:
    return UserDataStreamClient(
        create_listen_key=lambda: "testkey",
        keepalive_listen_key=lambda: True,
        on_update=on_update,
    )


def test_account_update_parses_long():
    c = _uds()
    c._handle_message({"e": "ACCOUNT_UPDATE", "a": {"P": [
        {"s": "BTCUSDT", "pa": "0.01", "ep": "65000", "ps": "BOTH"},
    ]}})
    snap = c.get_position_snapshot()
    assert snap["BTCUSDT"]["qty"] == 0.01
    assert snap["BTCUSDT"]["side"] == "LONG"
    assert snap["BTCUSDT"]["entry"] == 65000.0


def test_account_update_parses_short():
    c = _uds()
    c._handle_message({"e": "ACCOUNT_UPDATE", "a": {"P": [
        {"s": "ETHUSDT", "pa": "-1.5", "ep": "3000"},
    ]}})
    assert c.get_position_snapshot()["ETHUSDT"]["side"] == "SHORT"
    assert c.get_position_snapshot()["ETHUSDT"]["qty"] == 1.5


def test_account_update_flat_removes_position():
    """pa=0 = 청산 → cache 제거(ghost 즉시 감지, S2 해소)."""
    c = _uds()
    c.set_baseline({"BTCUSDT": {"qty": 0.01, "side": "LONG", "entry": 65000.0}})
    c._handle_message({"e": "ACCOUNT_UPDATE", "a": {"P": [
        {"s": "BTCUSDT", "pa": "0", "ep": "0"},
    ]}})
    assert "BTCUSDT" not in c.get_position_snapshot()


def test_set_baseline_seeds_cache():
    c = _uds()
    c.set_baseline({"BTCUSDT": {"qty": 0.01, "side": "LONG", "entry": 65000.0}})
    assert c.get_position_snapshot()["BTCUSDT"]["qty"] == 0.01


def test_baseline_then_event_delta():
    """codex(2): baseline 위에 이벤트 delta 누적 — 다른 symbol 추가는 기존 보존."""
    c = _uds()
    c.set_baseline({"BTCUSDT": {"qty": 0.01, "side": "LONG", "entry": 65000.0}})
    c._handle_message({"e": "ACCOUNT_UPDATE", "a": {"P": [
        {"s": "ETHUSDT", "pa": "1.0", "ep": "3000"},
    ]}})
    snap = c.get_position_snapshot()
    assert "BTCUSDT" in snap and "ETHUSDT" in snap  # 바뀐 것만 와도 기존 보존


def test_on_update_callback_fired():
    fired = []
    c = _uds(on_update=lambda snap: fired.append(snap))
    c._handle_message({"e": "ACCOUNT_UPDATE", "a": {"P": [
        {"s": "BTCUSDT", "pa": "0.01", "ep": "65000"},
    ]}})
    assert len(fired) == 1 and "BTCUSDT" in fired[0]


def test_non_account_update_ignored():
    c = _uds()
    c._handle_message({"e": "ORDER_TRADE_UPDATE", "o": {}})
    assert c.get_position_snapshot() == {}


def test_listen_key_expired_resets_key():
    """listenKeyExpired → _listen_key=None → _stream_loop 가 재발급 후 재연결."""
    c = _uds()
    c._listen_key = "old"
    c._handle_message({"e": "listenKeyExpired"})
    assert c._listen_key is None


def test_start_returns_false_when_listen_key_fails():
    c = UserDataStreamClient(
        create_listen_key=lambda: None,  # 발급 실패
        keepalive_listen_key=lambda: True,
    )
    assert c.start() is False
    assert c.is_connected() is False


# ── C-6: codex S1 해소 (재연결 baseline 재취득 + is_fresh REST 백스톱) ──

def test_is_fresh_requires_connection_and_baseline():
    c = _uds()
    assert c.is_fresh(60) is False           # 미연결 + baseline 미준비
    c._connected = True
    assert c.is_fresh(60) is False           # baseline 미준비
    c._baseline_ready = True
    c._baseline_at = time.time()
    assert c.is_fresh(60) is True            # 연결 + baseline 신선(이벤트 없음)
    c._baseline_at = time.time() - 100.0
    assert c.is_fresh(60) is False           # baseline stale → REST 백스톱


def test_refresh_baseline_success_sets_ready():
    c = UserDataStreamClient(
        create_listen_key=lambda: "k", keepalive_listen_key=lambda: True,
        fetch_baseline=lambda: {"BTCUSDT": {"qty": 0.1, "side": "LONG", "entry": 65000.0}},
    )
    c._refresh_baseline()
    assert c._baseline_ready is True
    assert c.get_position_snapshot()["BTCUSDT"]["qty"] == 0.1


def test_refresh_baseline_failure_not_ready():
    """baseline None(REST 실패) → _baseline_ready=False → is_fresh False(REST 백스톱)."""
    c = UserDataStreamClient(
        create_listen_key=lambda: "k", keepalive_listen_key=lambda: True,
        fetch_baseline=lambda: None,
    )
    c._refresh_baseline()
    assert c._baseline_ready is False
    c._connected = True
    assert c.is_fresh(60) is False


def test_refresh_baseline_exception_not_ready():
    def _boom():
        raise RuntimeError("rest fail")
    c = UserDataStreamClient(
        create_listen_key=lambda: "k", keepalive_listen_key=lambda: True,
        fetch_baseline=_boom,
    )
    c._refresh_baseline()
    assert c._baseline_ready is False


def test_no_fetch_baseline_callback_uses_external_baseline():
    """fetch_baseline 콜백 없으면(외부 set_baseline 의존) ready 로 간주."""
    c = _uds()  # fetch_baseline 없음
    c._refresh_baseline()
    assert c._baseline_ready is True


# ── #21 미러 스윕: mainnet 차단(§2) + listenKey 마스킹(Codex S0-hardening/S2) ──

import pytest


@pytest.mark.parametrize("bad", [
    "wss://fstream.binance.com/ws",
    "https://fapi.binance.com",
])
def test_mainnet_base_url_rejected(bad):
    """user-data(계좌 ACCOUNT_UPDATE)는 testnet 전용 — mainnet base_url 주입 시 fail-CLOSED(CLAUDE.md §2)."""
    with pytest.raises(ValueError):
        UserDataStreamClient(
            create_listen_key=lambda: "k", keepalive_listen_key=lambda: True,
            base_url=bad,
        )


def test_testnet_base_url_allowed():
    """testnet base_url 은 정상 허용(회귀 가드 — §2 가드가 testnet 을 막지 않음)."""
    c = UserDataStreamClient(
        create_listen_key=lambda: "k", keepalive_listen_key=lambda: True,
        base_url="wss://stream.binancefuture.com/ws",
    )
    assert c.is_connected() is False


def test_listen_key_redacted_in_exception_string():
    """listenKey 가 예외 문자열(websockets InvalidURI 등)로 새지 않게 마스킹(#21 Codex S2)."""
    c = _uds()
    c._listen_key = "SECRETLISTENKEY_abc123"
    raw = f"wss://stream.binancefuture.com/ws/{c._listen_key} isn't a valid URI"
    masked = c._redact(raw)
    assert "SECRETLISTENKEY_abc123" not in masked, "listenKey 가 로그 문자열로 누수"
    assert "***" in masked
