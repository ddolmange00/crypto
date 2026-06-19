"""G-REVERSAL 진입게이트 로직 테스트. 분류기(classify_trend_reversal)는 monkeypatch.

[재설계 2026-06-15, ② S0] mode 토글 폐기 → 상시 enforce. carve-out = 명시 vetted 엔진셋
(_REVERSAL_CARVEOUT_ENGINES, projection 레지스트리와 분리 — Codex S0 적대검수 후). 분류기 lagging move 를
자기 thesis 로 fade/reverse 하는 엔진(WyckoffSpring/UTAD·HTFSwingFailure·LiquidationRecover·
Tier1LiquidationReentry·SupportDipLong)만 면제. 자석 fade(MaxPainPin·NakedPOCRevisit)·방향-불문 래퍼
(AlBrooks2ndEntry)·동적레벨 bounce 는 미면제=enforce(누수차단, fail-safe).
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.execute.execution import reversal_entry_gate as gate
from engine.observe.analysis.trend_reversal import TrendReversalReport


def _report(direction="bullish_flip", kind="confirmed", confidence=0.8, horizon="short_term"):
    return TrendReversalReport(
        kind=kind, horizon=horizon, direction=direction, confidence=confidence,
    )


def _patch(monkeypatch, report):
    monkeypatch.setattr(gate, "classify_trend_reversal", lambda **kw: report)


def _sig(side="short", source_engine="TrendPullback", engine_name=""):
    # 기본 source_engine=TrendPullback(TREND_PULLBACK=enforce 대상). carve-out 테스트는 reversal 엔진 지정.
    return SimpleNamespace(side=side, symbol="BTCUSDT", entry_price=100.0, trade_style="scalp",
                           source_engine=source_engine, engine_name=engine_name)


# ── enforce (상시) — continuation/미상 엔진이 확정전환 거스르면 차단 ──────────────
def test_enforce_blocks_short_into_bullish_flip(monkeypatch):
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.8))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is True and r.would_block is True
    assert "bullish_reversal_short_block" in r.reason


def test_enforce_blocks_long_into_bearish_flip(monkeypatch):
    _patch(monkeypatch, _report("bearish_flip", "confirmed", 0.7))
    r = gate.evaluate_reversal_entry_gate(_sig("long"), SimpleNamespace())
    assert r.blocks is True and "bearish_reversal_long_block" in r.reason


def test_aligned_short_into_bearish_allows(monkeypatch):
    _patch(monkeypatch, _report("bearish_flip", "confirmed", 0.9))   # 숏+하락전환=정렬
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_aligned_long_into_bullish_allows(monkeypatch):
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))   # 롱+상승전환=정렬
    r = gate.evaluate_reversal_entry_gate(_sig("long"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_early_warning_not_blocked_by_default(monkeypatch):
    _patch(monkeypatch, _report("bullish_flip", "early_warning", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False


def test_low_confidence_not_blocked(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_MIN_CONF", "0.5")
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.3))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False


def test_inactive_report_allows(monkeypatch):
    _patch(monkeypatch, _report("none", "none", 0.0, "none"))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_early_warning_blocked_when_confirmed_only_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSAL_ENTRY_GATE_CONFIRMED_ONLY", "0")
    _patch(monkeypatch, _report("bullish_flip", "early_warning", 0.8))
    r = gate.evaluate_reversal_entry_gate(_sig("short"), SimpleNamespace())
    assert r.blocks is True


# ── carve-out (thesis SSOT) ──────────────────────────────────────────────────
def test_carveout_liquidity_sweep_exempt(monkeypatch):
    """LIQUIDITY_SWEEP(WyckoffUTAD 숏) — bullish_flip 충돌이어도 면제(스윕반전이 자기 thesis)."""
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))   # 충돌 상황
    r = gate.evaluate_reversal_entry_gate(_sig("short", source_engine="WyckoffUTAD"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_carveout_support_bounce_exempt(monkeypatch):
    """SUPPORT_BOUNCE(SupportDipLong 롱) — bearish_flip 충돌이어도 면제(지지반등이 자기 thesis)."""
    _patch(monkeypatch, _report("bearish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("long", source_engine="SupportDipLong"), SimpleNamespace())
    assert r.blocks is False and r.would_block is False


def test_range_reversal_not_exempt(monkeypatch):
    """RANGE_REVERSAL(CrowdFade fade) — 미면제: 확정전환 거스르는 fade 는 차단(대표님 '계속 숏')."""
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("short", source_engine="CrowdFade"), SimpleNamespace())
    assert r.blocks is True


def test_carveout_uses_source_engine_over_engine_name(monkeypatch):
    """zone fire(engine_name='ZoneScenario', source_engine=WyckoffUTAD) → source_engine thesis 로 면제."""
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(
        _sig("short", source_engine="WyckoffUTAD", engine_name="ZoneScenario"), SimpleNamespace())
    assert r.blocks is False


def test_unknown_engine_enforced(monkeypatch):
    """미등록 엔진(UNKNOWN) → 면제 안 함(누수차단) → 충돌 시 차단."""
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("short", source_engine="NotARealEngine"), SimpleNamespace())
    assert r.blocks is True


# ── Codex S0 누수 방지 회귀 (자석 fade / 방향-불문 래퍼는 carve-out 금지) ──────────
def test_maxpain_magnet_not_exempt(monkeypatch):
    """MaxPainPin = max-pain 자석 fade(추세 fade 아님) → 미면제. bullish_flip 에 숏=차단(계속 숏 누수 차단)."""
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("short", source_engine="MaxPainPin"), SimpleNamespace())
    assert r.blocks is True


def test_nakedpoc_magnet_not_exempt(monkeypatch):
    """NakedPOCRevisit = POC 자석 회귀(지지반등 아님) → 미면제 → 충돌 시 차단."""
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(_sig("short", source_engine="NakedPOCRevisit"), SimpleNamespace())
    assert r.blocks is True


def test_albrooks_wrapper_not_exempt(monkeypatch):
    """AlBrooks2ndEntry = 방향-불문 래퍼(source_engine 미보존, engine_name 으로 떨어짐) → 미면제 → 차단.
    inner 가 trend-continuation 숏이어도 통째 면제되면 bullish_flip 에 계속 숏 = 누수(Codex S0)."""
    _patch(monkeypatch, _report("bullish_flip", "confirmed", 0.9))
    r = gate.evaluate_reversal_entry_gate(
        _sig("short", source_engine="", engine_name="AlBrooks2ndEntry"), SimpleNamespace())
    assert r.blocks is True
