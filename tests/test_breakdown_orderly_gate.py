"""Phase 4 (재설계, D2) — Breakdown orderly approach 수술적 게이트 테스트.

panic+반대 접근 숏만 차단(orderly·정렬 보존)·off=parity·mode 파싱 검증. 유효 Breakdown 스냅샷은
test_signal_engines 빌더 재사용 + analyze_snapshot/approach_character 모킹.
"""
from unittest.mock import patch

import pytest

from trade.strategy.engines.breakdown_signal import BreakdownSignalEngine, _breakdown_orderly_gate_mode
from tests.test_signal_engines import (
    _make_downtrend_candles_1h,
    _make_deadcat_breakdown_15m,
    _base_snapshot,
    _mock_analysis,
)


def _breakdown_snapshot():
    base = 65000.0
    return _base_snapshot(
        mark_price=_make_deadcat_breakdown_15m(base, 35)[-1].close,
        funding_rate=0.0001,
        candles_1h=_make_downtrend_candles_1h(base, 60),
        candles_15m=_make_deadcat_breakdown_15m(base, 35),
    )


def _eval_with_approach(monkeypatch, mode, approach):
    """gate mode + approach_character 모킹으로 Breakdown evaluate 결과."""
    if mode is None:
        monkeypatch.delenv("CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE", raising=False)
    else:
        monkeypatch.setenv("CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE", mode)
    engine = BreakdownSignalEngine(max_funding_rate=0.0005)
    snap = _breakdown_snapshot()
    with patch("trade.strategy.engines.breakdown_signal.analyze_snapshot",
               return_value=_mock_analysis(verdict="AVOID", score=40)), \
         patch("engine.observe.analysis.approach_character.classify_approach_character",
               return_value=approach):
        return engine.evaluate(snap)


_PANIC_AGAINST = {"character": "panic", "thesis_aligned": False, "predicts": "break"}
_ORDERLY_ALIGNED = {"character": "orderly", "thesis_aligned": True, "predicts": "hold"}
_PANIC_ALIGNED = {"character": "panic", "thesis_aligned": True, "predicts": "break"}


def test_mode_parsing(monkeypatch):
    monkeypatch.delenv("CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE", raising=False)
    assert _breakdown_orderly_gate_mode() == "enforce"  # 기본 시스템
    monkeypatch.setenv("CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE", "enforce")
    assert _breakdown_orderly_gate_mode() == "enforce"
    monkeypatch.setenv("CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE", "garbage")
    assert _breakdown_orderly_gate_mode() == "off"  # 미지값 → off


def test_off_mode_is_parity_even_with_panic(monkeypatch):
    # explicit off: panic+반대여도 차단 안 함 = rollback parity
    sig = _eval_with_approach(monkeypatch, "off", _PANIC_AGAINST)
    assert sig is not None and sig.side == "short"


def test_enforce_blocks_panic_against(monkeypatch):
    # enforce: panic ∧ thesis_aligned False(숏 반대=breakout 추격) → 차단
    sig = _eval_with_approach(monkeypatch, "enforce", _PANIC_AGAINST)
    assert sig is None


def test_enforce_preserves_orderly_aligned(monkeypatch):
    # enforce: orderly 정렬 숏 → 보존(통과)
    sig = _eval_with_approach(monkeypatch, "enforce", _ORDERLY_ALIGNED)
    assert sig is not None and sig.side == "short"


def test_enforce_preserves_aligned_panic(monkeypatch):
    # enforce: panic 이지만 thesis_aligned True(capitulation 정렬) → 보존(narrow 수술)
    sig = _eval_with_approach(monkeypatch, "enforce", _PANIC_ALIGNED)
    assert sig is not None and sig.side == "short"


def test_enforce_passes_when_approach_none(monkeypatch):
    # 접근성격 산출 불가(None) → 게이트 통과(매매 우선)
    sig = _eval_with_approach(monkeypatch, "enforce", None)
    assert sig is not None and sig.side == "short"
