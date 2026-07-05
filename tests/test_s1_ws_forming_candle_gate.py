"""S1 (2026-07-05): WS 1m forming 봉이 candle_buffer 로 새어 scalp 엔진 [-1] 이 미완성봉을
완성봉으로 오독(repaint·lookahead)하던 결함의 근치 검증.

근치 = _on_kline() 이 봉 확정(k.x==True)일 때만 WSCandleBuffer.push → 버퍼=완성봉 SSOT.
fresh mark 의미론(forming 포함 매 이벤트 close)은 버퍼가 아니라 _ws_latest_close 캐시가 담당
(_on_kline 이 매 이벤트 기록, _ws_kline_consumer 가 읽음).

REST 경로는 이미 forming-drop(IMP-250) — 본 수정으로 WS·REST·백테 3경로가 "완성봉" 통일.

테스트 구성:
  ① 컴포넌트 재현: parse_kline_candle + WSCandleBuffer + state 캐시로 _on_kline 게이트 로직을
     그대로 재현해 forming 부재 / closed 존재 / 동일 ts 다중 forming 무영향 / fresh mark 보존 검증.
  ② 소스 락: 실제 _on_kline 클로저·_ws_kline_consumer 소스가 위 배선을 유지하는지 검사
     (재현이 실코드에서 드리프트하지 못하게 고정 — 기존 test_phase_3a 소스검사 관례).
"""
from __future__ import annotations

import inspect

import pytest

import bot
import bot_app.loops as bot_loops
from bot_app.state import (
    _ws_latest_close_by_symbol,
    _ws_latest_close_lock,
    record_ws_latest_close,
    get_ws_latest_close,
)
from engine.infra.ws.candle_buffer import WSCandleBuffer, parse_kline_candle


def _kline_payload(symbol: str, ts_ms: int, close: float, *, is_closed: bool) -> dict:
    """Binance kline WS 이벤트 payload 모사 (data['k'] = kline object, 'x'=is_closed)."""
    return {
        "e": "kline",
        "s": symbol,
        "k": {
            "t": ts_ms,
            "o": "100.0",
            "h": "101.0",
            "l": "99.0",
            "c": f"{close}",
            "v": "10.0",
            "x": is_closed,
        },
    }


def _on_kline_replica(payload: dict, buf: WSCandleBuffer) -> None:
    """실제 _on_kline() 클로저의 forming-gate 로직을 그대로 재현.

    소스 락(test_on_kline_gates_buffer_push_behind_closed_flag)이 이 재현이 실코드와
    일치함을 보장한다."""
    candle = parse_kline_candle(payload)
    if candle is None:
        return
    sym = payload.get("s", "")
    if not sym:
        return
    record_ws_latest_close(sym, candle.close)
    if payload.get("k", {}).get("x", False):
        buf.push(sym, candle)


@pytest.fixture(autouse=True)
def _reset_latest_close():
    """심볼별 최신가 캐시 격리 (모듈-전역 dict)."""
    with _ws_latest_close_lock:
        _ws_latest_close_by_symbol.clear()
    yield
    with _ws_latest_close_lock:
        _ws_latest_close_by_symbol.clear()


# ---------------------------------------------------------------------------
# ① 컴포넌트 재현 — 결함 재현→해소 증명
# ---------------------------------------------------------------------------

def test_forming_event_does_not_enter_buffer():
    """forming(x=False) 이벤트 후 버퍼에 그 봉 부재 (repaint·lookahead 차단)."""
    buf = WSCandleBuffer()
    _on_kline_replica(_kline_payload("BTCUSDT", 1000, 100.5, is_closed=False), buf)
    assert buf.get("BTCUSDT") == []  # forming 봉은 버퍼에 안 들어감


def test_closed_event_enters_buffer():
    """closed(x=True) 이벤트 후 그 봉이 버퍼에 존재."""
    buf = WSCandleBuffer()
    _on_kline_replica(_kline_payload("BTCUSDT", 1000, 100.5, is_closed=True), buf)
    got = buf.get("BTCUSDT")
    assert len(got) == 1
    assert got[-1].timestamp == 1000
    assert got[-1].close == 100.5


def test_multiple_forming_updates_then_close_yields_single_confirmed_bar():
    """동일 ts 의 forming 갱신들이 버퍼 무영향, 최종 closed 확정본만 1개."""
    buf = WSCandleBuffer()
    # 같은 봉이 진행되며 forming 여러 번 갱신 (close 변동)
    _on_kline_replica(_kline_payload("BTCUSDT", 2000, 100.1, is_closed=False), buf)
    _on_kline_replica(_kline_payload("BTCUSDT", 2000, 100.4, is_closed=False), buf)
    _on_kline_replica(_kline_payload("BTCUSDT", 2000, 100.9, is_closed=False), buf)
    assert buf.get("BTCUSDT") == []  # forming 갱신은 버퍼에 흔적 없음
    # 봉 마감 확정본
    _on_kline_replica(_kline_payload("BTCUSDT", 2000, 100.7, is_closed=True), buf)
    got = buf.get("BTCUSDT")
    assert len(got) == 1  # 확정본 단 1개
    assert got[-1].close == 100.7  # forming 값 아닌 확정 종가


def test_fresh_mark_semantics_preserved_from_forming_close():
    """fresh mark: forming 이벤트 close 가 최신가 캐시(_ws_kline_consumer 소비 경로)에 반영."""
    buf = WSCandleBuffer()
    # forming 만 왔을 때도 최신가는 그 close 로 갱신 (버퍼는 여전히 비어 있음)
    _on_kline_replica(_kline_payload("ETHUSDT", 3000, 2000.5, is_closed=False), buf)
    assert buf.get("ETHUSDT") == []
    assert get_ws_latest_close("ETHUSDT") == 2000.5
    # 이후 forming 갱신이 최신가를 계속 이동
    _on_kline_replica(_kline_payload("ETHUSDT", 3000, 2001.3, is_closed=False), buf)
    assert get_ws_latest_close("ETHUSDT") == 2001.3


def test_latest_close_cache_ignores_nonpositive_and_bad_input():
    """close≤0·비수치 입력은 최신가 미갱신 → 소비처 기존값 유지(fail-soft)."""
    record_ws_latest_close("BTCUSDT", 100.0)
    record_ws_latest_close("BTCUSDT", 0.0)      # 무시
    record_ws_latest_close("BTCUSDT", -5.0)     # 무시
    record_ws_latest_close("BTCUSDT", "bad")    # type: ignore[arg-type]  # 무시
    record_ws_latest_close("BTCUSDT", float("nan"))   # NaN 무시(mark_price 오염 차단)
    record_ws_latest_close("BTCUSDT", float("inf"))   # inf 무시
    assert get_ws_latest_close("BTCUSDT") == 100.0
    assert get_ws_latest_close("UNKNOWN") is None


# ---------------------------------------------------------------------------
# ② 소스 락 — 재현이 실코드에서 드리프트 못 하게 고정
# ---------------------------------------------------------------------------

def test_on_kline_gates_buffer_push_behind_closed_flag():
    """실제 _on_kline() 클로저가 (a) 매 이벤트 close 기록 (b) push 를 x 확정 뒤로 게이트."""
    src = inspect.getsource(bot.main)
    # _on_kline 클로저가 존재하고, 최신가 기록이 무조건 실행됨
    assert "def _on_kline(payload: dict) -> None:" in src
    assert "record_ws_latest_close(sym, candle.close)" in src
    # push 는 x(is_closed) 확정 블록 안에서만 실행 (forming 유입 차단)
    close_idx = src.index('if payload.get("k", {}).get("x", False):')
    push_idx = src.index("_ws_buf.push(sym, candle)")
    record_idx = src.index("record_ws_latest_close(sym, candle.close)")
    assert push_idx > close_idx, "buffer push 가 x 확정 블록 뒤에 있어야 함(forming 차단)"
    assert record_idx < close_idx, "최신가 기록은 x 검사 전 무조건 실행돼야 함(fresh mark 보존)"


def test_ws_consumer_reads_fresh_mark_from_latest_close_cache():
    """_ws_kline_consumer 가 fresh mark 를 버퍼 [-1] 이 아니라 최신가 캐시에서 읽음."""
    src = inspect.getsource(bot_loops._ws_kline_consumer)
    assert "get_ws_latest_close(symbol.upper())" in src
    # 구 경로(버퍼 [-1].close 를 mark 로 사용)는 제거됐어야 함
    assert 'getattr(candles_1m[-1], "close"' not in src
