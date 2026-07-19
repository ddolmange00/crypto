"""S/R 인식 진입게이트 로직 테스트. key_levels(analyze_key_levels)는 monkeypatch.

[재설계 2026-06-15, ②] 게이트 *상시 enforce*(mode 토글 폐기). zone-entry 면제(S3).
short-into-support=불트랩 enforce(capitulation 예외). long-into-resistance=room 휴리스틱
(다음 주요저항 < signal.take_profit_1 이면 차단, binary 근접 아님).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from trade.execute import support_resistance_gate as gate
from trade.levels.sources.key import KeyLevel, KeyLevelsReport


def _report(levels):
    return KeyLevelsReport(
        levels=tuple(levels), nearest_support=None, nearest_resistance=None,
        at_support=False, at_resistance=False, near_round_number=False,
    )


def _patch(monkeypatch, levels):
    monkeypatch.setattr(gate, "analyze_key_levels", lambda *a, **k: _report(levels))


def _sig(side="short", entry=100.0, tp1=0.0, engine_name="", sl_basis=""):
    return SimpleNamespace(side=side, symbol="BTCUSDT", entry_price=entry, take_profit_1=tp1,
                           trade_style="scalp", engine_name=engine_name, sl_basis=sl_basis)


def _snap(price=100.0):
    return SimpleNamespace(mark_price=price, candles_1d=[1, 2], candles_1h=[1, 2])


# ── zone-entry 면제 (S3) ────────────────────────────────────────────────────
def test_zone_origin_skipped_engine_name(monkeypatch):
    """engine_name=='ZoneScenario' → SR 게이트 면제(zone 이 이미 방향+room+RR)."""
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short", engine_name="ZoneScenario"), _snap(100.0))
    assert r.blocks is False and r.would_block is False


@pytest.mark.parametrize("sl_basis", ["scenario_structural", "own_level"])
def test_zone_origin_skipped_sl_basis(monkeypatch, sl_basis):
    """sl_basis ∈ SCENARIO_SL_BASIS 도 면제(방어적).
    2026-07-19: 구 단일 라벨 "zone_scenario" → own_level/scenario_structural 두 라벨 모두 lock(§6 회귀 가드)."""
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short", sl_basis=sl_basis), _snap(100.0))
    assert r.blocks is False


# ── short-into-support (불트랩, 상시 enforce) ─────────────────────────────────
def test_blocks_short_into_major_support(monkeypatch):
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])   # 주요 지지 0.2% 근접
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is True and "short_into_support_bulltrap" in r.reason


def test_allows_short_into_resistance_good_setup(monkeypatch):
    # 숏 + 저항 근접 = 좋은 셋업 → 허용(게이트는 불리방향만 막음)
    _patch(monkeypatch, [KeyLevel(100.2, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_weak_intraday_support_not_blocked(monkeypatch):
    # strength 2(intraday swing) < min_strength 4 → 과차단 방지(허용)
    _patch(monkeypatch, [KeyLevel(99.8, "swing_low", "intraday", 2)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False


def test_support_too_far_not_blocked(monkeypatch):
    # 주요 지지지만 2% 떨어짐 > proximity 0.5% → 허용
    _patch(monkeypatch, [KeyLevel(98.0, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False


def test_breakdown_short_allowed(monkeypatch):
    # 현재가(100)가 지지(100.2) 아래 = 하향이탈(breakdown) → 숏 정상, 미차단(role-flip 과차단 방지)
    _patch(monkeypatch, [KeyLevel(100.2, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False and r.would_block is False


# ── long-into-resistance (B room 휴리스틱) ────────────────────────────────────
def test_blocks_long_resistance_room_insufficient(monkeypatch):
    # 롱 entry=100 TP1=102, 주요 저항 101(entry↔TP1 사이) → TP 가 저항에 막힘 → 차단.
    _patch(monkeypatch, [KeyLevel(101.0, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long", entry=100.0, tp1=102.0), _snap(100.0))
    assert r.blocks is True and "long_resistance_room_insufficient" in r.reason


def test_allows_long_resistance_beyond_tp(monkeypatch):
    # 저항 103 > TP1 102 = TP 도달 전 막힘 없음 → 허용(room 충분).
    _patch(monkeypatch, [KeyLevel(103.0, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long", entry=100.0, tp1=102.0), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_allows_long_into_support_good_setup(monkeypatch):
    # 롱 + 지지 근접(위 저항 없음) = 좋은 셋업 → 허용
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long", entry=100.0, tp1=102.0), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_breakout_long_allowed(monkeypatch):
    # 저항(99.8)이 entry(100) 아래 = 이미 상향돌파 → 위 저항 아님 → 허용.
    _patch(monkeypatch, [KeyLevel(99.8, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long", entry=100.0, tp1=102.0), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_long_tp_missing_allows(monkeypatch):
    # TP1 미상(0) → room 판정 불가 → 보수 통과.
    _patch(monkeypatch, [KeyLevel(101.0, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long", entry=100.0, tp1=0.0), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_long_weak_resistance_not_blocked(monkeypatch):
    # strength 2 저항 < min 4 → room 휴리스틱 미발동(허용).
    _patch(monkeypatch, [KeyLevel(101.0, "swing_high", "intraday", 2)])
    r = gate.evaluate_sr_entry_gate(_sig("long", entry=100.0, tp1=102.0), _snap(100.0))
    assert r.blocks is False


def test_no_candles_allows(monkeypatch):
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    snap = SimpleNamespace(mark_price=100.0, candles_1d=(), candles_1h=())
    r = gate.evaluate_sr_entry_gate(_sig("short"), snap)
    assert r.blocks is False and r.would_block is False


# ── 붕괴(capitulation) 예외 (지지선 반등 연구 2026-06-08) ──────────────────────


def _capit_1h(panic=True):
    """capitulation 시그니처 1h 캔들: 단조하락(RSI<30) + 6봉 급락 + 마지막 거래량 4x."""
    closes = []
    p = 110.0
    for _ in range(24):
        p *= 0.997
        closes.append(p)
    for _ in range(6):
        p *= 0.992        # 마지막 6봉 ~-4.7% (급락)
        closes.append(p)
    vols = [100.0] * 29 + [400.0 if panic else 100.0]
    return [SimpleNamespace(close=c, volume=v, high=c * 1.001, low=c * 0.999)
            for c, v in zip(closes, vols)]


def _calm_1h():
    """비-capitulation: 완만 상승(RSI 높음) + 정상 거래량."""
    closes = [100.0 + i * 0.05 for i in range(30)]
    vols = [100.0] * 30
    return [SimpleNamespace(close=c, volume=v, high=c * 1.001, low=c * 0.999)
            for c, v in zip(closes, vols)]


def _snap_h1(price, candles_1h):
    return SimpleNamespace(mark_price=price, candles_1d=[1, 2], candles_1h=candles_1h)


def test_capitulation_allows_short_at_support(monkeypatch):
    # 숏-at-support 인데 붕괴 시그니처면 차단 예외(진짜 breakdown).
    monkeypatch.delenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", raising=False)
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _capit_1h(panic=True)))
    assert r.blocks is False and r.would_block is False
    assert "capitulation_breakdown_short_allowed" in r.reason


def test_no_capitulation_still_blocks_short_at_support(monkeypatch):
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _calm_1h()))
    assert r.blocks is True and "short_into_support_bulltrap" in r.reason


def test_capitulation_needs_panic_volume(monkeypatch):
    # RSI<30 + 급락이어도 거래량 정상(<2x)이면 예외 미발동 → 여전히 차단.
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _capit_1h(panic=False)))
    assert r.blocks is True


def test_capitulation_exception_disabled_flag(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", "0")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _capit_1h(panic=True)))
    assert r.blocks is True  # 예외 OFF → 기존 차단


def test_capitulation_is_detected_unit(monkeypatch):
    monkeypatch.delenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", raising=False)
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, _capit_1h(panic=True))) is True
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, _calm_1h())) is False
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, [1, 2])) is False


def test_capitulation_nan_close_rejected(monkeypatch):
    # Codex S2: NaN close + 패닉 거래량이어도 finite 가드로 False (잘못된 차단해제 방지).
    monkeypatch.delenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", raising=False)
    cs = _capit_1h(panic=True)
    cs[-1] = SimpleNamespace(close=float("nan"), volume=400.0, high=1.0, low=1.0)
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, cs)) is False
    # NaN 이면 정상 차단(예외 미발동).
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, cs))
    assert r.blocks is True
