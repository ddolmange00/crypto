"""IMP-223B Slice3 — maker shadow(측정 전용) 검증.

불변식:
- submit=0: 거래소 주문/취소/조회·registry write 일절 없음(safety 회귀 테스트로 못박음).
- price_improvement 부호: BUY 더 싸게/SELL 더 비싸게 = 양수.
- would_fill 추론: BUY low<=P / SELL high>=P touch, TTL 경과 무touch → would_expire.
- maker disabled/engine 미허용/호가이상/미체결 → shadow 기록 없음.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from engine.execute.execution.base import OrderSide
from engine.learn.review import maker_shadow as ms


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_MAKER_SHADOW_PATH", str(tmp_path / "maker_shadow.jsonl"))
    monkeypatch.setenv("CRYPTO_MAKER_SHADOW_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_MAKER_SHADOW_ENGINES", raising=False)
    monkeypatch.setenv("CRYPTO_MAKER_SHADOW_TTL_MS", "60000")
    ms.reset_pending_for_test()
    yield
    ms.reset_pending_for_test()


class _C:
    """경량 캔들(timestamp=datetime, high/low)."""
    def __init__(self, ts_dt, low, high):
        self.timestamp = ts_dt
        self.low = low
        self.high = high
        self.open = (low + high) / 2
        self.close = (low + high) / 2
        self.volume = 1.0


def _candles(start_ms, n, low, high, interval_ms=60000):
    base = datetime.fromtimestamp(start_ms / 1000.0)
    return [_C(base + timedelta(milliseconds=i * interval_ms), low, high) for i in range(n)]


# ── 순수: price_improvement ────────────────────────────────────────────────

def test_price_improvement_buy_positive():
    # BUY maker 99.98 vs taker(ask) 100.02 → 양수(절약)
    assert ms.price_improvement_bps(OrderSide.BUY, 99.98, 100.02) > 0


def test_price_improvement_sell_positive():
    # SELL maker 100.02 vs taker(bid) 99.98 → 양수(더 비싸게)
    assert ms.price_improvement_bps(OrderSide.SELL, 100.02, 99.98) > 0


def test_price_improvement_zero_taker_guarded():
    assert ms.price_improvement_bps(OrderSide.BUY, 99.0, 0.0) == 0.0


# ── 순수: infer_fill ────────────────────────────────────────────────────────

def test_infer_fill_buy_touch():
    submit = 1_000_000
    candles = _candles(submit, 2, low=99.97, high=100.05)  # low<=99.98
    inf = ms.infer_fill(OrderSide.BUY, 99.98, candles, submit, 60_000)
    assert inf.status == "would_fill" and inf.fill_ts_ms is not None


def test_infer_fill_sell_touch():
    submit = 1_000_000
    candles = _candles(submit, 2, low=99.95, high=100.05)  # high>=100.02
    inf = ms.infer_fill(OrderSide.SELL, 100.02, candles, submit, 60_000)
    assert inf.status == "would_fill"


def test_infer_fill_no_touch_window_elapsed_expire():
    submit = 1_000_000
    # TTL 60s, 캔들이 윈도우를 충분히 덮지만 low 가 P 위 → 미touch
    candles = _candles(submit, 3, low=100.00, high=100.05)
    inf = ms.infer_fill(OrderSide.BUY, 99.98, candles, submit, 60_000)
    assert inf.status == "would_expire"


def test_infer_fill_pending_when_window_not_elapsed():
    submit = 1_000_000
    # 캔들 1개(60s 미만 커버, max_c_end < window_end) + 미touch → pending
    candles = _candles(submit, 1, low=100.0, high=100.01)
    inf = ms.infer_fill(OrderSide.BUY, 99.98, candles, submit, 120_000)
    assert inf.status == "pending"


def test_infer_fill_invalid_candle_not_counted_as_expire():
    """Codex S2: NaN high/low 캔들은 touch·윈도우경과 판정에서 제외(false expire 방지)."""
    submit = 1_000_000
    bad = [_C(datetime.fromtimestamp(submit / 1000.0), float("nan"), float("nan"))]
    inf = ms.infer_fill(OrderSide.BUY, 99.98, bad, submit, 60_000)
    assert inf.status == "pending"   # 유효 캔들 0 → 윈도우 경과 미확정


def test_infer_fill_straddle_candle_latency_non_negative(tmp_path, monkeypatch):
    """Codex S2: submit 이전 시작 캔들 touch → fill_latency 음수 금지(0 클램프)."""
    _patch_tick(monkeypatch)
    submit = 1_000_000
    ms.log_would_submit(
        symbol="BTCUSDT", side=OrderSide.BUY, signal_side="long",
        engine_name="Scalp3m", decision_id="d", trade_log_id="t",
        real_entry_price=100.02, real_qty=0.1, orderbook=_ob(bid=99.98, ask=100.02),
        now_ms=submit,
    )
    # 캔들이 submit 30s 전부터 시작(straddle) + low touch
    straddle = [_C(datetime.fromtimestamp((submit - 30_000) / 1000.0), 99.97, 100.05)]
    ms.evaluate_with_candles("BTCUSDT", straddle)
    fin = [r for r in _read(tmp_path) if r["event"] == "would_finalize"]
    assert len(fin) == 1
    assert fin[0]["fill_latency_ms"] is not None and fin[0]["fill_latency_ms"] >= 0
    assert fin[0]["ttl_overlap"] == "partial"


# ── 로거 + finalize ─────────────────────────────────────────────────────────

def _ob(bid=99.98, ask=100.02):
    return {"bid_prices": [bid], "ask_prices": [ask], "bid_volumes": [1], "ask_volumes": [1]}


def _read(tmp_path):
    p = Path(tmp_path) / "maker_shadow.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def _patch_tick(monkeypatch, tick=0.01):
    import config.universe as u
    class _M: tick_size = tick
    monkeypatch.setattr(u, "get_symbol_meta", lambda s: _M())


def test_log_would_submit_appends_and_pending(tmp_path, monkeypatch):
    _patch_tick(monkeypatch)
    sid = ms.log_would_submit(
        symbol="BTCUSDT", side=OrderSide.BUY, signal_side="long",
        engine_name="Scalp3m", decision_id="d1", trade_log_id="tl1",
        real_entry_price=100.02, real_qty=0.1, orderbook=_ob(), now_ms=1_000_000,
    )
    assert sid is not None
    rows = _read(tmp_path)
    assert len(rows) == 1 and rows[0]["event"] == "would_submit"
    assert rows[0]["price_improvement_bps"] > 0
    assert rows[0]["maker_price"] < rows[0]["best_ask_at_signal"]   # post-only 불변식
    assert rows[0]["entry_fee_saved_est_usdt"] > 0


def test_log_would_submit_skips_invalid_orderbook(tmp_path, monkeypatch):
    _patch_tick(monkeypatch)
    sid = ms.log_would_submit(
        symbol="BTCUSDT", side=OrderSide.BUY, signal_side="long",
        engine_name="Scalp3m", decision_id="", trade_log_id=None,
        real_entry_price=100.0, real_qty=0.1, orderbook=None, now_ms=1_000_000,
    )
    assert sid is None and _read(tmp_path) == []


def test_evaluate_finalizes_would_fill(tmp_path, monkeypatch):
    _patch_tick(monkeypatch)
    ms.log_would_submit(
        symbol="BTCUSDT", side=OrderSide.BUY, signal_side="long",
        engine_name="Scalp3m", decision_id="d1", trade_log_id="tl1",
        real_entry_price=100.02, real_qty=0.1, orderbook=_ob(bid=99.98, ask=100.02),
        now_ms=1_000_000,
    )
    # maker_price = floor(best_bid 99.98) = 99.98. low<=99.98 touch.
    candles = _candles(1_000_000, 2, low=99.97, high=100.05)
    n = ms.evaluate_with_candles("BTCUSDT", candles)
    assert n == 1
    rows = _read(tmp_path)
    fin = [r for r in rows if r["event"] == "would_finalize"]
    assert len(fin) == 1 and fin[0]["final_status"] == "would_fill" and fin[0]["missed"] is False


def test_evaluate_finalizes_would_expire(tmp_path, monkeypatch):
    _patch_tick(monkeypatch)
    ms.log_would_submit(
        symbol="BTCUSDT", side=OrderSide.BUY, signal_side="long",
        engine_name="Scalp3m", decision_id="d1", trade_log_id="tl1",
        real_entry_price=100.02, real_qty=0.1, orderbook=_ob(bid=99.98, ask=100.02),
        now_ms=1_000_000,
    )
    candles = _candles(1_000_000, 3, low=100.0, high=100.05)  # 미touch + 윈도우 경과
    ms.evaluate_with_candles("BTCUSDT", candles)
    cancels = [r for r in _read(tmp_path) if r["event"] == "would_cancel"]
    assert len(cancels) == 1 and cancels[0]["missed"] is True


def test_evaluate_pending_not_finalized(tmp_path, monkeypatch):
    _patch_tick(monkeypatch)
    monkeypatch.setenv("CRYPTO_MAKER_SHADOW_TTL_MS", "120000")  # 캔들 60s < 윈도우 → 미경과
    ms.log_would_submit(
        symbol="BTCUSDT", side=OrderSide.BUY, signal_side="long",
        engine_name="Scalp3m", decision_id="d1", trade_log_id="tl1",
        real_entry_price=100.02, real_qty=0.1, orderbook=_ob(), now_ms=1_000_000,
    )
    candles = _candles(1_000_000, 1, low=100.0, high=100.01)  # 미touch, 윈도우 미경과
    n = ms.evaluate_with_candles("BTCUSDT", candles)
    assert n == 0  # pending 유지


# ── 플래그 / no-op ──────────────────────────────────────────────────────────

def test_engine_flag_default_set(monkeypatch):
    assert ms.maker_shadow_engine_enabled("Scalp3m") is True
    assert ms.maker_shadow_engine_enabled("LongShortRatioExtreme") is False


def test_disabled_engine_flag(monkeypatch):
    monkeypatch.setenv("CRYPTO_MAKER_SHADOW_ENABLED", "0")
    assert ms.maker_shadow_engine_enabled("Scalp3m") is False


# ── safety 회귀: submit=0 (executor 경로에서 거래소/registry 미접촉) ──────────

def test_executor_logs_shadow_without_touching_exchange_or_registry(tmp_path, monkeypatch):
    """maker-enabled 엔진 + 실제 체결 → shadow 1건 append, broker 는 기존 MARKET 1회만,
    거래소 주문조회/registry write 0."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_MAKER_ENTRY_ENABLED", "0")          # 실제 maker OFF
    monkeypatch.setenv("CRYPTO_SEQ_ENABLED", "0")                  # SEQ 게이트 격리(shadow 만 검증)
    _patch_tick(monkeypatch)

    from config.settings import Settings
    from engine.execute.execution.executor import Executor
    from engine.execute.execution.paper_broker import PaperBroker
    from engine.risk.risk.risk_engine import RiskContext, RiskEngine
    from engine.observe.scanner.market_data import MarketSnapshot
    from trade.strategy.engines.trend_pullback import TradeSignal

    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)

    # registry write 금지 감시
    import engine.execute.execution.maker_order_registry as reg_mod
    calls = {"add": 0, "update": 0}
    monkeypatch.setattr(reg_mod.MakerWorkingOrderRegistry, "add",
                        lambda self, rec: calls.__setitem__("add", calls["add"] + 1))
    monkeypatch.setattr(reg_mod.MakerWorkingOrderRegistry, "update",
                        lambda self, coid, **kw: calls.__setitem__("update", calls["update"] + 1))

    executor = Executor(settings, broker, RiskEngine(settings))
    signal = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
        take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85,
        engine_name="Scalp3m",
    )
    snap = MarketSnapshot(
        symbol="BTCUSDT", mark_price=100.0, funding_rate=0.0,
        candles_15m=[], candles_1h=[], orderbook=_ob(bid=99.98, ask=100.02),
    )
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100})
    report = executor.execute_signal(signal, ctx, snapshot=snap)
    assert report.status == "filled"
    # shadow 1건 기록
    rows = _read(tmp_path)
    assert len([r for r in rows if r["event"] == "would_submit"]) == 1
    # registry 미접촉
    assert calls == {"add": 0, "update": 0}
