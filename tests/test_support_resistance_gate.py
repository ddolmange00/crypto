"""S/R 인식 진입게이트 로직 테스트. key_levels(analyze_key_levels)는 monkeypatch —
게이트 *결정 로직*(숏↔지지/롱↔저항 차단, 주요레벨·proximity·모드)만 검증."""
from __future__ import annotations

from types import SimpleNamespace

from engine.execution import support_resistance_gate as gate
from engine.analysis.key_levels import KeyLevel, KeyLevelsReport


def _report(levels):
    return KeyLevelsReport(
        levels=tuple(levels), nearest_support=None, nearest_resistance=None,
        at_support=False, at_resistance=False, near_round_number=False,
    )


def _patch(monkeypatch, levels):
    monkeypatch.setattr(gate, "analyze_key_levels", lambda *a, **k: _report(levels))


def _sig(side="short"):
    return SimpleNamespace(side=side, symbol="BTCUSDT", entry_price=100.0, trade_style="scalp")


def _snap(price=100.0):
    return SimpleNamespace(mark_price=price, candles_1d=[1, 2], candles_1h=[1, 2])


def test_blocks_short_into_major_support(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])   # 주요 지지 0.2% 근접
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is True and "short_into_support_bulltrap" in r.reason


def test_resistance_side_observe_only_by_default_in_enforce(monkeypatch):
    # Codex S2 scope: resistance/long 측은 데이터 미검증 → enforce 모드여도 default 관측만.
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    monkeypatch.delenv("CRYPTO_SR_RESISTANCE_ENFORCE", raising=False)
    _patch(monkeypatch, [KeyLevel(100.2, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long"), _snap(100.0))
    assert r.would_block is True and r.blocks is False
    assert "long_into_resistance" in r.reason


def test_resistance_enforce_flag_enables_block(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_SR_RESISTANCE_ENFORCE", "1")
    _patch(monkeypatch, [KeyLevel(100.2, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long"), _snap(100.0))
    assert r.blocks is True and "long_into_resistance" in r.reason


def test_allows_short_into_resistance_good_setup(monkeypatch):
    # 숏 + 저항 근접 = 좋은 셋업 → 허용(게이트는 불리방향만 막음)
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(100.2, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_allows_long_into_support_good_setup(monkeypatch):
    # 롱 + 지지 근접 = 좋은 셋업(고수: 지지선 롱) → 허용
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long"), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_observe_would_block_not_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "observe")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.would_block is True and r.blocks is False


def test_off_mode_no_op(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "off")
    monkeypatch.setattr(gate, "analyze_key_levels",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call")))
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_weak_intraday_support_not_blocked(monkeypatch):
    # strength 2(intraday swing) < min_strength 4 → 과차단 방지(허용)
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "swing_low", "intraday", 2)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False


def test_support_too_far_not_blocked(monkeypatch):
    # 주요 지지지만 2% 떨어짐 > proximity 0.5% → 허용
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(98.0, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False


def test_no_candles_allows(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    snap = SimpleNamespace(mark_price=100.0, candles_1d=(), candles_1h=())
    r = gate.evaluate_sr_entry_gate(_sig("short"), snap)
    assert r.blocks is False and r.would_block is False


def test_breakdown_short_allowed(monkeypatch):
    # 현재가(100)가 지지(100.2) 아래 = 하향이탈(breakdown) → 숏 정상, 미차단(role-flip 과차단 방지)
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(100.2, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap(100.0))
    assert r.blocks is False and r.would_block is False


def test_breakout_long_allowed(monkeypatch):
    # 현재가(100)가 저항(99.8) 위 = 상향돌파(breakout) → 롱 정상, 미차단
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "pdh", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("long"), _snap(100.0))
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
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    monkeypatch.delenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", raising=False)
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _capit_1h(panic=True)))
    assert r.blocks is False and r.would_block is False
    assert "capitulation_breakdown_short_allowed" in r.reason


def test_no_capitulation_still_blocks_short_at_support(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _calm_1h()))
    assert r.blocks is True and "short_into_support_bulltrap" in r.reason


def test_capitulation_needs_panic_volume(monkeypatch):
    # RSI<30 + 급락이어도 거래량 정상(<2x)이면 예외 미발동 → 여전히 차단.
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _capit_1h(panic=False)))
    assert r.blocks is True


def test_capitulation_exception_disabled_flag(monkeypatch):
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", "0")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, _capit_1h(panic=True)))
    assert r.blocks is True  # 예외 OFF → 기존 차단


def test_capitulation_is_detected_unit(monkeypatch):
    monkeypatch.delenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", raising=False)
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, _capit_1h(panic=True))) is True
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, _calm_1h())) is False
    # 캔들 부족 → False (안전)
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, [1, 2])) is False


def test_capitulation_nan_close_rejected(monkeypatch):
    # Codex S2: NaN close + 패닉 거래량이어도 finite 가드로 False (잘못된 차단해제 방지).
    monkeypatch.delenv("CRYPTO_SR_CAPIT_EXCEPTION_ENABLED", raising=False)
    cs = _capit_1h(panic=True)
    cs[-1] = SimpleNamespace(close=float("nan"), volume=400.0, high=1.0, low=1.0)
    assert gate.is_capitulation_breakdown(_snap_h1(100.0, cs)) is False
    # NaN 이면 enforce 에서도 정상 차단(예외 미발동).
    monkeypatch.setenv("CRYPTO_SR_ENTRY_GATE_MODE", "enforce")
    _patch(monkeypatch, [KeyLevel(99.8, "pdl", "1d", 4)])
    r = gate.evaluate_sr_entry_gate(_sig("short"), _snap_h1(100.0, cs))
    assert r.blocks is True
