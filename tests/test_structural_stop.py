"""IMP-284 MVP① — 구조적 SL (widen-only) 단위 테스트."""
from __future__ import annotations

import pytest

from trade.levels.stops import apply_structural_stop
from trade.strategy.engines.trend_pullback import TradeSignal


def _candle(high, low):
    return type("C", (), {"high": high, "low": low})()


def _sig(side="long", entry=100.0, sl=99.7, tp1=100.6, tp2=101.2):
    return TradeSignal(symbol="BTCUSDT", side=side, entry_price=entry, stop_loss=sl,
                       take_profit_1=tp1, take_profit_2=tp2, reason="t")


@pytest.fixture(autouse=True)
def _ss_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_LOOKBACK", "10")
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_ATR_BUFFER", "0.0")  # 버퍼 0 = 스윙 정확
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_MAX_PCT", "0.03")
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_SCALE_TP", "1")


def test_disabled_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_ENABLED", "0")
    candles = [_candle(101, 99.0) for _ in range(10)]
    out, detail = apply_structural_stop(_sig(sl=99.7), candles, atr=0.5)
    assert detail is None and out.stop_loss == 99.7


def test_long_widens_to_swing_low():
    # entry100, 타이트 sl 99.7(0.3%). 스윙저점 99.0 → 구조 SL 99.0 (더 넓음=더 낮음)
    candles = [_candle(101, 99.0 + i * 0.01) for i in range(10)]  # min low = 99.0
    out, detail = apply_structural_stop(_sig(side="long", entry=100.0, sl=99.7), candles, atr=0.0)
    assert detail is not None
    assert out.stop_loss == pytest.approx(99.0)
    assert out.sl_basis == "structural"
    # TP R:R 보존: old_risk 0.3 → new_risk 1.0, factor≈3.33 → tp1 100.6→entry+0.6*3.33≈102.0
    assert out.take_profit_1 == pytest.approx(100.0 + 0.6 * (1.0 / 0.3))


def test_already_wide_noop():
    # 현재 sl 98.5(1.5%)가 스윙저점 99.0 보다 이미 넓음(낮음) → no-op
    candles = [_candle(101, 99.0) for _ in range(10)]
    out, detail = apply_structural_stop(_sig(side="long", entry=100.0, sl=98.5), candles, atr=0.0)
    assert detail is None and out.stop_loss == 98.5


def test_short_widens_to_swing_high():
    # 숏 entry100 sl100.3(타이트). 스윙고점 101.0 → 구조 SL 101.0(더 높음=더 넓음)
    candles = [_candle(101.0 - i * 0.01, 99) for i in range(10)]  # max high = 101.0
    out, detail = apply_structural_stop(_sig(side="short", entry=100.0, sl=100.3,
                                             tp1=99.4, tp2=98.8), candles, atr=0.0)
    assert detail is not None and out.stop_loss == pytest.approx(101.0)


def test_cap_at_max_pct():
    # 스윙저점 90(10% 광폭) → max_pct 3% 로 cap → sl=97.0
    candles = [_candle(101, 90.0) for _ in range(10)]
    out, detail = apply_structural_stop(_sig(side="long", entry=100.0, sl=99.7), candles, atr=0.0)
    assert detail is not None and out.stop_loss == pytest.approx(97.0)


def test_insufficient_candles_noop():
    candles = [_candle(101, 99.0) for _ in range(5)]  # < lookback 10
    out, detail = apply_structural_stop(_sig(), candles, atr=0.0)
    assert detail is None


def test_atr_buffer_applied(monkeypatch):
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_ATR_BUFFER", "0.5")
    candles = [_candle(101, 99.0) for _ in range(10)]
    out, detail = apply_structural_stop(_sig(side="long", entry=100.0, sl=99.7), candles, atr=0.4)
    # struct_sl = 99.0 - 0.5*0.4 = 98.8
    assert out.stop_loss == pytest.approx(98.8)


# ── S3: SL geometry style-aware (scalp byte-identical / swing 더 깊은 lookback·넓은 cap·buffer) ──

def _sig_style(style, side="long", entry=100.0, sl=99.7, tp1=100.6, tp2=101.2):
    return TradeSignal(symbol="BTCUSDT", side=side, entry_price=entry, stop_loss=sl,
                       take_profit_1=tp1, take_profit_2=tp2, reason="t", trade_style=style)


def test_s3_swing_wider_cap():
    """swing(width_mult 2.0) → 거리 cap 3%→6%. 스윙저점 90(10%): scalp 97.0 / swing 94.0."""
    candles = [_candle(101, 90.0) for _ in range(40)]  # swing eff lookback=40
    out_sc, d_sc = apply_structural_stop(_sig_style("scalp", sl=99.7), candles, atr=0.0)
    out_sw, d_sw = apply_structural_stop(_sig_style("swing", sl=99.7), candles, atr=0.0)
    assert d_sc is not None and out_sc.stop_loss == pytest.approx(97.0)  # 3% cap
    assert d_sw is not None and out_sw.stop_loss == pytest.approx(94.0)  # 6% cap


def test_s3_swing_wider_buffer(monkeypatch):
    """swing(width_mult 2.0) → ATR buffer ×2. swing 99.0, atr 1.0: scalp 98.75 / swing 98.5."""
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_ATR_BUFFER", "0.25")
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_MAX_PCT", "0.20")  # cap 비간섭
    out_sc, _ = apply_structural_stop(
        _sig_style("scalp", sl=99.7), [_candle(101, 99.0) for _ in range(10)], atr=1.0)
    out_sw, _ = apply_structural_stop(
        _sig_style("swing", sl=99.7), [_candle(101, 99.0) for _ in range(40)], atr=1.0)
    assert out_sc.stop_loss == pytest.approx(98.75)  # 99.0 - 0.25*1.0*1.0
    assert out_sw.stop_loss == pytest.approx(98.5)   # 99.0 - 0.25*1.0*2.0


def test_s3_scalp_and_unknown_byte_identical():
    """scalp/미상 trade_style → 배수 1.0 → 기존 cap(3%) 거동 그대로."""
    candles = [_candle(101, 90.0) for _ in range(10)]
    out_sc, _ = apply_structural_stop(_sig_style("scalp", sl=99.7), candles, atr=0.0)
    out_def, _ = apply_structural_stop(_sig(sl=99.7), candles, atr=0.0)  # trade_style 미지정=scalp
    assert out_sc.stop_loss == pytest.approx(97.0) == pytest.approx(out_def.stop_loss)


# ── deep-review S2 pins: 모듈 내부 zone carve-out + wrong-side 가드 ──

@pytest.mark.parametrize("sl_basis", ["scenario_structural", "own_level"])
def test_scenario_signal_noop(sl_basis):
    """sl_basis ∈ SCENARIO_SL_BASIS → 모듈 내부 carve-out 으로 no-op(구조좌표 보존, executor 가드와 이중).
    2026-07-19: 구 단일 라벨 "zone_scenario" → own_level/scenario_structural 두 라벨 모두 lock."""
    candles = [_candle(101, 99.0) for _ in range(10)]  # 평소라면 스윙 99.0 으로 widen 될 입력
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=99.7,
                      take_profit_1=100.6, take_profit_2=101.2, reason="t", sl_basis=sl_basis)
    out, detail = apply_structural_stop(sig, candles, atr=0.0)
    assert detail is None and out is sig and out.stop_loss == 99.7


def test_wrong_side_long_sl_above_entry_noop():
    """wrong-side(long entry=100, sl=103≥entry) → 뒤집지 않고 무변경 반환(0-qty 차단이 원래 방어선)."""
    candles = [_candle(101, 99.0) for _ in range(10)]
    out, detail = apply_structural_stop(_sig(side="long", entry=100.0, sl=103.0), candles, atr=0.0)
    assert detail is None and out.stop_loss == 103.0
