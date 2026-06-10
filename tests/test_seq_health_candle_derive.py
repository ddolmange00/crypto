"""R3 (2026-06-11): SEQ momentum/drift axis revival from candles.

MarketSnapshot has no rsi/ema/rvol fields, so SEQ momentum was always "N/A" and
drift "N/A" (rvol absent) — 2 of the 4 SEQ axes were dead. `derive_from_candles=True`
computes those inputs from snapshot.candles_15m (forming-dropped closed bars).

These tests pin: (a) default (derive_from_candles=False) preserves the current
N/A behavior exactly — no gate behavior change; (b) derive=True populates the axes.
"""
from engine.signal.seq_quality import _derive_candle_inputs, compute_signal_health
from engine.scanner.market_data import Candle, MarketSnapshot


def _candles(n=60, start=100.0, step=0.3, last_vol=1000.0, vol=1000.0):
    base = 1_700_000_000_000
    out = []
    px = start
    for i in range(n):
        px += step
        v = last_vol if i == n - 1 else vol
        out.append(Candle(timestamp=base + i * 900_000, open=px - 0.1,
                          high=px + 0.2, low=px - 0.2, close=px, volume=v))
    return out


def _snap(candles):
    return MarketSnapshot(symbol="BTCUSDT", mark_price=candles[-1].close,
                          funding_rate=0.0, candles_15m=candles, candles_1h=candles)


class _Sig:
    symbol = "BTCUSDT"
    side = "long"

    def __init__(self, candles):
        self.entry_price = candles[-1].close
        self.stop_loss = candles[-1].close - 5
        self.take_profit_1 = candles[-1].close + 10


def test_derive_candle_inputs_computes_rsi_ema_rvol():
    c = _candles()
    d = _derive_candle_inputs(_snap(c))
    assert "rsi" in d and "ema20" in d and "ema50" in d and "price" in d and "rvol" in d
    assert d["price"] == c[-1].close
    assert d["rvol"] == 1.0  # flat volume → ratio 1.0


def test_derive_returns_empty_on_thin_candles():
    c = _candles(n=10)  # <20
    assert _derive_candle_inputs(_snap(c)) == {}


def test_default_preserves_na_behavior_no_change():
    c = _candles()
    snap = _snap(c)
    h = compute_signal_health(_Sig(c), snap, fire_price=c[-2].close)
    # current behavior: snapshot has no rsi/rvol → axes stay N/A (gate unchanged)
    assert h.momentum == "N/A"
    assert h.drift_quality == "N/A"
    assert h.rvol is None


def test_derive_from_candles_populates_axes():
    c = _candles()
    snap = _snap(c)
    h = compute_signal_health(_Sig(c), snap, fire_price=c[-2].close, derive_from_candles=True)
    assert h.momentum != "N/A"      # uptrend → momentum classified
    assert h.drift_quality != "N/A"  # rvol now available → drift classified
    assert h.rvol is not None


def test_direct_snapshot_fields_take_priority_over_candles():
    # A dict snapshot with explicit rsi should win over candle-derived.
    c = _candles()
    snap = {"mark_price": c[-1].close, "candles_15m": c, "rsi": 30.0}
    h = compute_signal_health(_Sig(c), snap, fire_price=c[-2].close, derive_from_candles=True)
    # rsi=30 (<40) → Broken, overriding the uptrend candle-derived rsi
    assert h.momentum == "Broken"
