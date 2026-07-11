"""R3 (2026-06-11): SEQ momentum/drift axis revival from candles.

MarketSnapshot has no rsi/ema/rvol fields, so SEQ momentum was always "N/A" and
drift "N/A" (rvol absent) — 2 of the 4 SEQ axes were dead. `derive_from_candles=True`
computes those inputs from snapshot.candles_15m (forming-dropped closed bars).

These tests pin: (a) default (derive_from_candles=False) preserves the current
N/A behavior exactly — no gate behavior change; (b) derive=True populates the axes.
"""
from engine.decide.signal.seq_quality import _derive_candle_inputs, compute_signal_health
from engine.observe.scanner.market_data import Candle, MarketSnapshot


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
    # default side=long: rsi=30 (<40) → Broken, overriding the uptrend candle-derived rsi
    h = compute_signal_health(_Sig(c), snap, fire_price=c[-2].close, derive_from_candles=True)
    assert h.momentum == "Broken"


# ── deep-review 2026-06-11: SEQ momentum/drift side-blind 반전 결함 교정 ──
from engine.decide.signal.seq_quality import _momentum_state, _drift_quality


def test_momentum_short_side_is_mirrored_not_inverted():
    # Healthy SHORT = downtrend: RSI low, price below EMAs. Must be Intact for a short,
    # Broken for a long (pre-fix bug: shorts were classified by the long rule → SKIP'd).
    snap = {"rsi": 35.0, "price": 95.0, "ema20": 100.0, "ema50": 102.0}
    assert _momentum_state(snap, "long") == "Broken"
    assert _momentum_state(snap, "short") == "Intact"
    # Deteriorating short (rsi high, price above EMAs) → Broken for short.
    bad = {"rsi": 65.0, "price": 105.0, "ema20": 100.0, "ema50": 98.0}
    assert _momentum_state(bad, "short") == "Broken"


def test_drift_short_side_favorable_is_falling_price():
    # Price fell (cur<fire) with low rvol: a pullback for a long, a thin chase for a short.
    assert _drift_quality(100.0, 98.0, 0.5, "long") == "건강한 풀백"
    assert _drift_quality(100.0, 98.0, 0.5, "short") == "얇은 추격"
    # Price rose with high rvol: momentum continuation for long, adverse high-vol for short.
    assert _drift_quality(100.0, 102.0, 2.5, "long") == "모멘텀 지속"
    assert _drift_quality(100.0, 102.0, 2.5, "short") == "고거래량 하락"


def test_default_side_long_byte_identical():
    snap = {"rsi": 35.0, "price": 95.0, "ema20": 100.0, "ema50": 102.0}
    assert _momentum_state(snap) == _momentum_state(snap, "long")
    assert _drift_quality(100.0, 98.0, 0.5) == _drift_quality(100.0, 98.0, 0.5, "long")


def test_ema50_omitted_below_50_candles():
    # 20<=len<50 → ema50 degenerate → must be omitted (momentum falls back to ema20).
    assert "ema50" not in _derive_candle_inputs(_snap(_candles(n=30)))
    assert "ema50" in _derive_candle_inputs(_snap(_candles(n=60)))


def test_nan_close_returns_empty():
    c = _candles()
    bad = list(c)
    bad[-1] = Candle(timestamp=bad[-1].timestamp, open=1.0, high=1.0, low=1.0,
                     close=float("nan"), volume=1000.0)
    assert _derive_candle_inputs(_snap(bad)) == {}


# ── deep-review S2: executor observe block must NOT mutate sizing (no-mutation contract) ──
def test_observe_block_does_not_mutate_sizing(tmp_path, monkeypatch):
    from config.settings import Settings
    from engine.execute.execution.executor import Executor
    from engine.execute.execution.paper_broker import PaperBroker
    from engine.risk.risk.risk_engine import RiskContext, RiskEngine
    from trade.strategy.engines.trend_pullback import TradeSignal

    class _FakeJournal:
        def __init__(self):
            self.events = []

        def append_event(self, etype, payload):
            self.events.append((etype, payload))

    def _run(observe_on):
        monkeypatch.setenv("CRYPTO_SEQ_HEALTH_OBSERVE_ENABLED", "1" if observe_on else "0")
        settings = Settings(paper_order_log=tmp_path / f"o_{observe_on}.jsonl").validate()
        broker = PaperBroker(settings)
        jr = _FakeJournal()
        ex = Executor(settings, broker, RiskEngine(settings), journal=jr)
        c = _candles()
        px = c[-1].close  # align entry/mark to last closed candle (avoid reprice/drift block)
        sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=px,
                          stop_loss=px - 5, take_profit_1=px + 10, take_profit_2=px + 15,
                          reason="t", analysis_score=85)
        ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                          mark_prices={"BTCUSDT": px})
        ex.execute_signal(sig, ctx, snapshot=_snap(c))
        qty = broker.positions["BTCUSDT"].quantity if "BTCUSDT" in broker.positions else None
        return qty, jr

    qty_on, jr_on = _run(True)
    qty_off, jr_off = _run(False)
    # observe ON vs OFF must produce identical sizing — observe never mutates the gate.
    assert qty_on == qty_off and qty_on is not None
    # observe OFF emits no seq_health_observe event.
    assert not any(t == "seq_health_observe" for t, _ in jr_off.events)
