"""PositionMonitor → LLM exit sanity 결선 검증.

- SL/TP1/TP2/TIME_STOP 발화 시 LLM 호출
- LLM REJECT(non-fallback, conf>=0.6) 시 1 cycle defer
- 두 번째 cycle 에는 LLM 무관 정상 청산 (무한 defer 방지)
- LLM 실패 / 비활성 / fallback 시 graceful pass
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, TradeStyle
from engine.execute.execution.paper_broker import PaperBroker
from trade.manage.position_monitor import PositionMonitor
from engine.risk.risk.risk_engine import RiskEngine

import engine.llm_advisor as adv


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        scalp_tp1_qty_pct=0.50,
        swing_tp1_qty_pct=0.33,
    ).validate()


def _monitor(broker: PaperBroker, settings: Settings) -> PositionMonitor:
    return PositionMonitor(broker, settings, RiskEngine(settings))


def _open_long(broker, symbol, qty, price, sl, tp1, tp2):
    broker.submit_order(
        OrderRequest(
            symbol=symbol, side=OrderSide.BUY, quantity=qty,
            stop_loss=sl, take_profit=tp1, take_profit_2=tp2,
        ),
        market_price=price,
    )


@pytest.fixture(autouse=True)
def _llm_enabled(monkeypatch, tmp_path):
    monkeypatch.setattr(adv, "_LLM_LOG_PATH", tmp_path / "llm.jsonl")
    monkeypatch.setattr(adv, "_LLM_ENABLED", True)
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "1")


def test_sl_hit_with_llm_approve_proceeds(tmp_path, monkeypatch):
    """LLM APPROVE → SL 정상 집행."""
    monkeypatch.setattr(
        adv, "_ollama_generate",
        lambda p, **kw: "VERDICT: APPROVE\nCONFIDENCE: 0.9\nREASON: ok\n",
    )
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)

    monitor = _monitor(broker, settings)
    actions = monitor.check_and_act({"BTCUSDT": 63500.0})
    assert "BTCUSDT" not in broker.positions  # 청산됨
    assert any("SL" in a for a in actions)


def test_sl_hit_with_llm_reject_defers_one_cycle(tmp_path, monkeypatch):
    """LLM REJECT(conf 0.8) → 1 cycle defer (position 유지). 2nd cycle 에선 청산."""
    monkeypatch.setattr(
        adv, "_ollama_generate",
        lambda p, **kw: "VERDICT: REJECT\nCONFIDENCE: 0.85\nREASON: noise wick\n",
    )
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)

    monitor = _monitor(broker, settings)
    # 1차 cycle — defer 발생
    actions1 = monitor.check_and_act({"BTCUSDT": 63500.0})
    assert "BTCUSDT" in broker.positions, "1차 LLM REJECT 시 청산 보류"
    assert not any("SL" in a for a in actions1)
    pos = broker._positions["BTCUSDT"]
    assert getattr(pos, "_llm_exit_deferred_at", None) is not None

    # 2차 cycle — LLM 다시 REJECT 라도 무한 defer 방지 → 청산.
    actions2 = monitor.check_and_act({"BTCUSDT": 63500.0})
    assert "BTCUSDT" not in broker.positions
    assert any("SL" in a for a in actions2)


def test_sl_hit_low_confidence_reject_no_defer(tmp_path, monkeypatch):
    """conf < 0.6 REJECT → defer 안 함 (즉시 청산)."""
    monkeypatch.setattr(
        adv, "_ollama_generate",
        lambda p, **kw: "VERDICT: REJECT\nCONFIDENCE: 0.4\nREASON: weak\n",
    )
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    monitor = _monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 63500.0})
    assert "BTCUSDT" not in broker.positions


def test_tp1_hit_with_llm_reject_defers(tmp_path, monkeypatch):
    monkeypatch.setattr(
        adv, "_ollama_generate",
        lambda p, **kw: "VERDICT: REJECT\nCONFIDENCE: 0.8\nREASON: room to TP2\n",
    )
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    monitor = _monitor(broker, settings)
    # TP1 hit
    monitor.check_and_act({"BTCUSDT": 66100.0})
    pos = broker._positions["BTCUSDT"]
    assert pos.tp1_hit is False, "1차 defer → TP1 partial 미실행"
    # 2차 cycle
    monitor.check_and_act({"BTCUSDT": 66100.0})
    pos2 = broker._positions["BTCUSDT"]
    assert pos2.tp1_hit is True  # 이번엔 부분익절 진행


def test_llm_fail_graceful_proceeds(tmp_path, monkeypatch):
    """Ollama 호출 fail (None) → fallback verdict → defer 안 함, 정상 청산."""
    monkeypatch.setattr(adv, "_ollama_generate", lambda p, **kw: None)
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    monitor = _monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 63500.0})
    assert "BTCUSDT" not in broker.positions  # fallback approve → 청산 진행


def test_llm_exit_sanity_disabled_env_skips(tmp_path, monkeypatch):
    """CRYPTO_LLM_EXIT_SANITY_ENABLED=0 → LLM 호출 skip, 정상 청산."""
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "0")
    calls = {"n": 0}

    def _track(p, **kw):
        calls["n"] += 1
        return "VERDICT: REJECT\nCONFIDENCE: 0.9\nREASON: x\n"

    monkeypatch.setattr(adv, "_ollama_generate", _track)
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    monitor = _monitor(broker, settings)
    monitor.check_and_act({"BTCUSDT": 63500.0})
    assert "BTCUSDT" not in broker.positions
    assert calls["n"] == 0


def test_time_stop_profit_partial_bounds_llm_calls(tmp_path, monkeypatch):
    """W-L-H(deep-review sl-hotloop-blocking-llm 봉합 pin): W2 이익러너 partial 후
    time_stop_due 가 잔여수명 내내 True 로 유지되어도 TIME_STOP LLM defer 는 partial 완료
    후 재호출되지 않는다(bounded). 봉합 前엔 매 틱 동기 blocking LLM 재호출 = SL/TP 집행
    hot-loop 이었다(approve 는 _llm_exit_deferred_at 미세팅 → dedup 무효)."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    monkeypatch.setenv("CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED", "1")
    calls = {"n": 0}

    def _gen(p, **kw):
        calls["n"] += 1
        return "VERDICT: APPROVE\nCONFIDENCE: 0.9\nREASON: ok\n"

    monkeypatch.setattr(adv, "_ollama_generate", _gen)
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)

    monitor = _monitor(broker, settings)
    # 이익 러너(mark 65500 = fav_r≈0.5R, TP1 66000 미도달) → tick1 에 partial+trail.
    monitor.check_and_act({"BTCUSDT": 65500.0})
    p1 = broker._positions["BTCUSDT"]
    assert getattr(p1, "time_stop_partial_done", False) is True, "tick1 부분익절 발화"
    after_tick1 = calls["n"]
    assert after_tick1 <= 1, "partial 前 TIME_STOP defer 판정은 포지션당 1회"
    # 후속 틱: due 유지되나 LLM 재호출 없어야(bounded).
    for _ in range(4):
        monitor.check_and_act({"BTCUSDT": 65500.0})
    assert broker._positions.get("BTCUSDT") is not None, "잔량 트레일 생존"
    assert calls["n"] == after_tick1, "partial 후 TIME_STOP LLM 재호출 금지(hot-loop 봉합)"


def test_time_stop_with_llm_reject_defers(tmp_path, monkeypatch):
    """Triple Barrier TIME_STOP 발화 시에도 LLM gate 작동."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    monkeypatch.setattr(
        adv, "_ollama_generate",
        lambda p, **kw: "VERDICT: REJECT\nCONFIDENCE: 0.8\nREASON: still trending\n",
    )
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, sl=64000.0, tp1=66000.0, tp2=67000.0)
    pos = broker._positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)

    monitor = _monitor(broker, settings)
    # W2(2026-07-07): 손실측 mark(64500, SL 64000 미hit) — LLM defer gate 는 PnL 무관이나 이익
    # 러너는 W2 부분익절로 갈리므로, TIME_STOP 전량청산 LLM 게이트는 손실측 mark 로 검증.
    # 1차 — defer
    monitor.check_and_act({"BTCUSDT": 64500.0})
    assert "BTCUSDT" in broker.positions
    # 2차 — 청산
    monitor.check_and_act({"BTCUSDT": 64500.0})
    assert "BTCUSDT" not in broker.positions
