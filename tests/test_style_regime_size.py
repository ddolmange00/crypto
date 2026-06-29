"""§d phase-fit (STYLE_SEPARATION 완성, 2026-06-30) — trade_style × regime(phase) 소프트 사이즈 모듈레이션.

설계 SSOT = flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md §d. classify_regime_cell 은 monkeypatch 로 격리
(cell→factor 매핑 로직만 검증; cell 산출은 regime_cell 자체 테스트 영역)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import engine.observe.regime.regime_cell as rc
from engine.execute.execution.style_regime_size import style_regime_size_factor


def _patch_cell(monkeypatch, cell):
    monkeypatch.setattr(rc, "classify_regime_cell", lambda snap: (cell, "test"))


_SNAP = SimpleNamespace(candles_1h=[1, 2, 3])  # 내용 무관(classify 는 patch)


@pytest.fixture(autouse=True)
def _enable(monkeypatch):
    monkeypatch.setenv("CRYPTO_STYLE_REGIME_SIZE_ENABLED", "1")


# ── phase-mismatch 셀 → down (<1.0) ──────────────────────────────────────────
def test_scalp_expansion_downscaled(monkeypatch):
    """scalp × expansion(trend) → 0.75 (추세 fade 자멸 회피)."""
    _patch_cell(monkeypatch, "up_trend")
    assert style_regime_size_factor("scalp", _SNAP) == pytest.approx(0.75)
    _patch_cell(monkeypatch, "down_trend")
    assert style_regime_size_factor("scalp", _SNAP) == pytest.approx(0.75)


def test_swing_accumulation_downscaled(monkeypatch):
    """swing × accumulation(chop) → 0.75 (횡보 churn 회피)."""
    _patch_cell(monkeypatch, "flat_chop")
    assert style_regime_size_factor("swing", _SNAP) == pytest.approx(0.75)
    _patch_cell(monkeypatch, "up_chop")
    assert style_regime_size_factor("swing", _SNAP) == pytest.approx(0.75)


# ── home regime / day / 미상 → 1.0 (no-op, byte-identical) ────────────────────
def test_scalp_home_chop_noop(monkeypatch):
    """scalp × accumulation(chop) = home → 1.0 (no-op)."""
    _patch_cell(monkeypatch, "flat_chop")
    assert style_regime_size_factor("scalp", _SNAP) == 1.0


def test_swing_home_trend_noop(monkeypatch):
    """swing × expansion(trend) = home → 1.0 (no-op)."""
    _patch_cell(monkeypatch, "up_trend")
    assert style_regime_size_factor("swing", _SNAP) == 1.0


def test_day_always_noop(monkeypatch):
    """day = 균형 → 모든 regime 1.0(phase-fit 페널티 없음)."""
    for cell in ("up_trend", "flat_chop", "down_trend", "flat_trend"):
        _patch_cell(monkeypatch, cell)
        assert style_regime_size_factor("day", _SNAP) == 1.0


def test_unknown_cell_noop(monkeypatch):
    """regime 미상 → 1.0(no-op, 사이즈 흐름 무영향)."""
    _patch_cell(monkeypatch, "unknown")
    assert style_regime_size_factor("scalp", _SNAP) == 1.0


def test_scalp_flat_trend_not_penalized(monkeypatch):
    """scalp × flat_trend(high-ADX 무방향=whipsaw, *clean* expansion 아님) → 1.0 (safety-lens S3 정밀화).
    expansion 페널티는 up/down_trend(깨끗한 방향추세)에만 — flat_trend 는 scalp mean-revert 우호일 수 있음."""
    _patch_cell(monkeypatch, "flat_trend")
    assert style_regime_size_factor("scalp", _SNAP) == 1.0


def test_unknown_trade_style_noop(monkeypatch):
    """trade_style 미상(None/garbage) → normalize None → 두 분기 미해당 → 1.0(no-op, 페널티 안 줌)."""
    _patch_cell(monkeypatch, "up_trend")
    assert style_regime_size_factor(None, _SNAP) == 1.0
    assert style_regime_size_factor("garbage", _SNAP) == 1.0


# ── 안전 불변식 ──────────────────────────────────────────────────────────────
def test_disabled_noop(monkeypatch):
    """비활성 → 전 셀 1.0(no-op rollback)."""
    monkeypatch.setenv("CRYPTO_STYLE_REGIME_SIZE_ENABLED", "0")
    _patch_cell(monkeypatch, "up_trend")
    assert style_regime_size_factor("scalp", _SNAP) == 1.0


def test_down_only_clamp(monkeypatch):
    """env override 가 >1.0 이어도 down-only clamp(위험 증가 불가)."""
    monkeypatch.setenv("CRYPTO_STYLE_REGIME_SCALP_EXPANSION", "1.5")  # 위험 증가 시도
    _patch_cell(monkeypatch, "up_trend")
    assert style_regime_size_factor("scalp", _SNAP) == 1.0   # >1 거부 → clamp 1.0


def test_floor_clamp(monkeypatch):
    """과축소(<0.3) → floor 0.3."""
    monkeypatch.setenv("CRYPTO_STYLE_REGIME_SWING_ACCUMULATION", "0.05")
    _patch_cell(monkeypatch, "flat_chop")
    assert style_regime_size_factor("swing", _SNAP) == pytest.approx(0.3)


def test_classify_exception_noop(monkeypatch):
    """classify_regime_cell 예외 → 1.0(no-op, fail-soft)."""
    def _boom(snap):
        raise RuntimeError("boom")
    monkeypatch.setattr(rc, "classify_regime_cell", _boom)
    assert style_regime_size_factor("scalp", _SNAP) == 1.0
