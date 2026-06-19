"""#3a Position Thesis(Layer B) 무효화 감지 검증 (engine/observe/analysis/position_thesis.py).

핀: 구조 무효화만(4H MSS flip against side)·noise 금지·fail-soft(산출불가=무효화아님)·순수.
detect_structure_shift 는 trend_reversal 자체 테스트가 검증 → 여기선 side×mss 매핑 로직만 격리(mock).
"""
from types import SimpleNamespace

import engine.observe.analysis.trend_reversal as tr
from engine.observe.analysis.position_thesis import (
    check_position_thesis,
    invalidated_by_mss,
    mss_4h_from_snapshot,
)


def _snap():
    return SimpleNamespace(candles_4h=(SimpleNamespace(high=1, low=1, close=1),))


# ── long: 4H bearish_flip → 보유논리 무효 ──
def test_long_invalidated_by_bearish_flip(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bearish_flip")
    st = check_position_thesis("long", _snap())
    assert st.invalidated and "4h_mss_bearish_flip" in st.reasons and st.mss_4h == "bearish_flip"


# ── short: 4H bullish_flip → 보유논리 무효 ──
def test_short_invalidated_by_bullish_flip(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bullish_flip")
    st = check_position_thesis("short", _snap())
    assert st.invalidated and "4h_mss_bullish_flip" in st.reasons


# ── long + bullish_flip(우호적 flip) → 무효화 아님 ──
def test_long_not_invalidated_by_bullish_flip(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bullish_flip")
    st = check_position_thesis("long", _snap())
    assert not st.invalidated and st.reasons == ()


# ── MSS 없음(None) → 무효화 아님(보수) ──
def test_no_flip_not_invalidated(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: None)
    assert not check_position_thesis("long", _snap()).invalidated
    assert not check_position_thesis("short", _snap()).invalidated


# ── 산출 예외 → fail-soft(무효화 아님, crash 안 함) ──
def test_failsoft_on_exception(monkeypatch):
    def _boom(c):
        raise RuntimeError("mss blew up")
    monkeypatch.setattr(tr, "detect_structure_shift", _boom)
    st = check_position_thesis("long", _snap())
    assert not st.invalidated and st.mss_4h is None


# ── noise 는 절대 사유 아님: bearish_flip 만이 long 무효화, 그 외 신호 무관 ──
def test_only_structural_no_noise(monkeypatch):
    # detect_structure_shift 가 None 이면(=구조 flip 없음) 다른 어떤 것도 무효화 못 시킴
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: None)
    st = check_position_thesis("long", SimpleNamespace(candles_4h=(), rsi=10, macd=-5))
    assert not st.invalidated   # RSI/MACD 류는 사유 아님


# ── #3b: 순수 side×MSS SSOT (position_monitor 가 스냅샷 없이 사이드카로 쓰는 핵심 로직) ──
def test_invalidated_by_mss_pure():
    assert invalidated_by_mss("long", "bearish_flip") == (True, ("4h_mss_bearish_flip",))
    assert invalidated_by_mss("short", "bullish_flip") == (True, ("4h_mss_bullish_flip",))
    assert invalidated_by_mss("long", "bullish_flip") == (False, ())   # 우호적 flip
    assert invalidated_by_mss("short", "bearish_flip") == (False, ())  # 우호적 flip
    assert invalidated_by_mss("long", None) == (False, ())             # flip 없음
    assert invalidated_by_mss("", "bearish_flip") == (False, ())       # side 미상


def test_mss_4h_from_snapshot_passthrough(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bearish_flip")
    assert mss_4h_from_snapshot(_snap()) == "bearish_flip"


def test_position_monitor_observe_wired_no_close():
    """#3b: position_monitor check_and_act 가 would_thesis_exit 를 observe(기록)하되 *청산은 안 함*."""
    import inspect
    from engine.execute.execution import position_monitor as _pm
    src = inspect.getsource(_pm.PositionMonitor.check_and_act)
    assert "mss_4h_by_symbol" in src                 # 사이드카 수신
    assert "invalidated_by_mss" in src               # SSOT side-logic 사용
    assert "would_thesis_exit" in src or "_journal_would_thesis_exit" in src
    # observe 블록이 _close_full 을 호출하지 않음(실청산 0) — 블록을 격리 추출해 확인
    i = src.index("Position Thesis(Layer B) 무효화 observe")
    block = src[i:i + 1100]
    assert "_close_full" not in block               # observe = 청산 없음
    assert "_wte_seen" in block                      # dedup(episode당 1회, Codex S2/S3)
