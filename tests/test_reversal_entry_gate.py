"""G-REVERSAL 진입게이트 로직 테스트. 분류기(classify_trend_reversal)는 monkeypatch —
여기선 게이트 *결정 로직*(충돌탐지·모드·임계)만 검증(분류기는 trend_reversal 테스트가 커버)."""
from __future__ import annotations

from types import SimpleNamespace

from engine.execution import reversal_entry_gate as gate
from engine.analysis.trend_reversal import TrendReversalReport


def _report(direction="bullish_flip", kind="confirmed", confidence=0.8, horizon="short_term"):
    return TrendReversalReport(
        kind=kind, horizon=horizon, direction=direction, confidence=confidence,
    )


def _patch(monkeypatch, report):
    monkeypatch.setattr(gate, "classify_trend_reversal", lambda **kw: report)


def _sig(side="short"):
    return SimpleNamespace(side=side, symbol="BTCUSDT", entry_price=100.0, trade_style="scalp")


def test_enforce_blocks_short_into_bullish_flip(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.8))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is True and r.would_block is True
    assert "bullish_reversal_short_block" in r.reason


def test_enforce_blocks_long_into_bearish_flip(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, _report("bearish_flip", "confirmed", 0.7))
    r = gate.evaluate_reversal_entry_gate(_sig("long"), SimpleNamespace())
    assert r.blocks is True and "bearish_reversal_long_block" in r.reason


def test_observe_would_block_but_allows(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "observe")
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.8))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.would_block is True and r.blocks is False


def test_off_mode_no_op(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "off")
    # off 면 classify 도 호출 안 함 — patch 를 raise 로 둬서 미호출 확인
    monkeypatch.setattr(gate, "classify_trend_reversal",
                        lambda **kw: (_ for _ in ()).throw(AssertionError("must not call")))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_aligned_short_into_bearish_allows(monkeypatch):
    # 숏 + bearish_flip(하락전환) = 정렬 → 허용
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, _report("bearish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_early_warning_not_blocked_by_default(monkeypatch):
    # confirmed_only default → early_warning 은 미차단(과차단 방지)
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, _report("bullish_flip", "early_warning", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False


def test_low_confidence_not_blocked(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MIN_CONF", "0.5")
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.3))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False


def test_inactive_report_allows(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, _report("none", "none", 0.0, "none"))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_early_warning_blocked_when_confirmed_only_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_CONFIRMED_ONLY", "0")
    _patch(monkeypatch, _report("bullish_flip", "early_warning", 0.8))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is True


def test_aligned_long_into_bullish_allows(monkeypatch):
    # 롱 + bullish_flip(상승전환) = 정렬 → 허용 (대칭 검증: 좋은 진입 차단 안 함)
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("long"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False
