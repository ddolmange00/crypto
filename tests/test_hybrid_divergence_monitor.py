"""H2 하이브리드: check_and_act 의 divergent tick TP skip(거짓익절 차단) + mutation freeze 검증.

testnet 가격이 mainnet 과 크게 괴리(divergent)할 때:
- testnet TP 도달이나 mainnet 미도달 → TP skip(거짓익절 차단).
- mainnet 도 TP 도달 → 발화(진짜 익절).
- not divergent → 기존 발화.
- divergent → SL ratchet(PRE_TP_TRAIL 등) freeze.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, TradeStyle
from engine.execute.execution.paper_broker import PaperBroker
from engine.execute.execution.position_monitor import PositionMonitor
from engine.execute.execution.price_divergence import build_divergence_state
from engine.risk.risk.risk_engine import RiskEngine


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        scalp_tp1_qty_pct=0.50,
        swing_tp1_qty_pct=0.33,
    ).validate()


def _open_long(broker, symbol, qty, price, stop_loss=None, take_profit=None, take_profit_2=None):
    return broker.submit_order(
        OrderRequest(
            symbol=symbol, side=OrderSide.BUY, quantity=qty,
            stop_loss=stop_loss, take_profit=take_profit, take_profit_2=take_profit_2,
        ),
        market_price=price,
    )


def test_tp2_skip_when_divergent_mainnet_not_hit(tmp_path):
    """TP1 후 testnet mark 가 TP2 도달했으나 divergent + mainnet 미도달 → TP2 skip(거짓익절 차단)."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    pos = broker.positions["BTCUSDT"]
    pos.tp1_hit = True  # TP2 평가 조건
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # testnet=67000(TP2 도달), mainnet=66000(미도달) → 151bps divergent(>BTC 30)
    state = build_divergence_state("BTCUSDT", 67000.0, 66000.0)
    assert state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 67000.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" in broker.positions  # TP2 skip — 청산 안 함
    assert not any("TP2 집행" in a for a in actions)


def test_tp2_fires_when_divergent_but_mainnet_also_hit(tmp_path):
    """divergent 여도 mainnet 도 TP2 도달이면 진짜 익절 → 발화."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    broker.positions["BTCUSDT"].tp1_hit = True
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # testnet=67000(TP2), mainnet=67500(TP2 도달) → 74bps divergent, mainnet 도 hit
    state = build_divergence_state("BTCUSDT", 67000.0, 67500.0)
    assert state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 67000.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" not in broker.positions  # 발화(청산)
    assert any("TP2 집행" in a for a in actions)


def test_tp2_fires_normally_when_not_divergent(tmp_path):
    """not divergent(정상) → 기존 TP2 발화."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    broker.positions["BTCUSDT"].tp1_hit = True
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    state = build_divergence_state("BTCUSDT", 67000.0, 67010.0)  # 1.5bps < 30 → not divergent
    assert not state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 67000.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" not in broker.positions  # 발화
    assert any("TP2 집행" in a for a in actions)


def test_tp1_skip_when_divergent_mainnet_not_hit(tmp_path):
    """testnet TP1 도달이나 divergent + mainnet 미도달 → TP1 skip(부분청산·SL→BE 안 함)."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0, take_profit=66000.0)
    pos = broker.positions["BTCUSDT"]
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    state = build_divergence_state("BTCUSDT", 66000.0, 65000.0)  # divergent, mainnet 미도달
    assert state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 66000.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert not pos.tp1_hit  # TP1 skip
    assert not any("TP1 집행" in a for a in actions)


def test_freeze_blocks_pre_tp_trail_when_divergent(tmp_path, monkeypatch):
    """divergent tick: PRE_TP_TRAIL(SL ratchet) freeze — SL 안 변함."""
    monkeypatch.setenv("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_TRIGGER_R", "0.5")
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 100.0, stop_loss=99.0, take_profit=110.0)
    pos = broker.positions["BTCUSDT"]
    sl_before = pos.stop_loss
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # mark=100.8(+0.8R ≥0.5 → 정상이면 구조 스윙 trail 발동), divergent → freeze → SL 불변.
    # 캔들(스윙로우 100.5)을 실제로 공급해 freeze 부재 시 trail 이 발동할 조건을 갖춘다
    # → 이 assertion 이 freeze 게이트를 실제로 검증(false-comfort 방지).
    _C = type("C", (), {})
    _cs = []
    for _ in range(45):
        _c = _C(); _c.low = 100.5; _c.high = 105.0; _c.open = _c.close = 102.0
        _cs.append(_c)
    state = build_divergence_state("BTCUSDT", 100.8, 99.5)  # 130bps divergent
    assert state.is_divergent
    monitor.check_and_act(
        {"BTCUSDT": 100.8}, atr_by_symbol={"BTCUSDT": 0.1},
        candles_by_symbol={"BTCUSDT": tuple(_cs)},
        divergence_state_by_symbol={"BTCUSDT": state},
    )
    assert pos.stop_loss == sl_before  # freeze — SL ratchet 안 됨


def test_tp2_skip_when_mainnet_invalid_fail_closed(tmp_path):
    """codex fail-closed: mainnet 비교 불가(valid=False)면 divergent 와 동일 보수 처리 → TP2 skip."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0)
    broker.positions["BTCUSDT"].tp1_hit = True
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    state = build_divergence_state("BTCUSDT", 67000.0, None)  # mainnet None → valid=False
    assert not state.valid and not state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 67000.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" in broker.positions  # fail-closed → TP2 skip(청산 안 함)
    assert not any("TP2 집행" in a for a in actions)


# ── H3: SL bounded defer ──────────────────────────────────────────────

def test_sl_defer_when_divergent_testnet_only(tmp_path, monkeypatch):
    """H3: divergent + testnet 만 SL hit(mainnet 미hit) + cons<confirm → bounded defer(보류)."""
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_SL_CONFIRM_TICKS", "2")
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # testnet=63900(SL 64000 hit), mainnet=64500(미hit) → divergent, cons=1<2
    state = build_divergence_state("BTCUSDT", 63900.0, 64500.0)
    assert state.is_divergent and state.consecutive == 1
    actions = monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" in broker.positions  # SL defer — 청산 안 함
    assert not any("SL 집행" in a for a in actions)


def test_sl_fires_when_mainnet_also_hit(tmp_path):
    """divergent 여도 mainnet 도 SL hit → 즉시 발화(진짜 손실, defer 안 함)."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # testnet=63900, mainnet=63000(둘 다 SL hit, 괴리 divergent)
    state = build_divergence_state("BTCUSDT", 63900.0, 63000.0)
    assert state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" not in broker.positions  # mainnet 도 SL = 진짜 → 발화
    assert any("SL 집행" in a for a in actions)


def test_sl_fires_when_consecutive_reaches_confirm(tmp_path, monkeypatch):
    """divergent + testnet SL + mainnet 미hit 이나 consecutive>=confirm → 발화(bounded, 손실 bound)."""
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_SL_CONFIRM_TICKS", "2")
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    state = build_divergence_state("BTCUSDT", 63900.0, 64500.0, prev_consecutive=1)  # cons=2≥confirm
    assert state.is_divergent and state.consecutive == 2
    actions = monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" not in broker.positions  # cons≥confirm → 발화(bounded)
    assert any("SL 집행" in a for a in actions)


def test_sl_fires_when_invalid_mainnet(tmp_path):
    """invalid(mainnet 비교 불가) SL → 발화(손실 보호 우선, defer 안 함). TP/freeze 와 비대칭."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    state = build_divergence_state("BTCUSDT", 63900.0, None)  # valid=False, is_divergent=False
    assert not state.valid and not state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" not in broker.positions  # invalid → SL 발화(손실 보호)
    assert any("SL 집행" in a for a in actions)


# ── H3 codex S1-1/S1-2: LLM exit defer 중첩 금지(bounded 보존) ──────────

def test_sl_invalid_skips_llm_defer(tmp_path, monkeypatch):
    """codex S1-2: invalid(mainnet 비교불가) SL 은 LLM exit defer 우회(손실 보호 즉시 발화).
    LLM 이 defer 하려 해도(_llm_exit_should_defer=True) _skip_llm_defer 로 호출 자체 skip."""
    import engine.execute.execution.position_monitor as pm
    monkeypatch.setattr(pm, "_llm_exit_should_defer", lambda *a, **k: True)
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    state = build_divergence_state("BTCUSDT", 63900.0, None)  # valid=False
    assert not state.valid
    actions = monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" not in broker.positions  # invalid → LLM skip → SL 발화
    assert any("SL 집행" in a for a in actions)


def test_sl_h3_deferred_flag_skips_llm_on_later_fire(tmp_path, monkeypatch):
    """codex S1-1: H3 bounded defer 경험 position 은 이후(정상 tick 전환) SL 발화 시 LLM defer 중첩
    금지(_h3_sl_deferred flag). bounded(H3 N틱)+LLM 1틱 합산으로 bound 깨지는 것 방지."""
    import engine.execute.execution.position_monitor as pm
    monkeypatch.setattr(pm, "_llm_exit_should_defer", lambda *a, **k: True)
    monkeypatch.setenv("CRYPTO_PRICE_DIVERGENCE_SL_CONFIRM_TICKS", "2")
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # 1틱: divergent + testnet SL hit + mainnet 미hit + cons=1<2 → H3 defer(flag set)
    state1 = build_divergence_state("BTCUSDT", 63900.0, 64500.0)
    assert state1.is_divergent and state1.consecutive == 1
    monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state1})
    pos = broker.positions["BTCUSDT"]  # 아직 defer(청산 안 됨)
    assert getattr(pos, "_h3_sl_deferred", False)  # flag set
    # 2틱: 정상 tick(not divergent) 전환 + SL hit → flag 로 LLM defer skip → 발화(bounded 보존)
    state2 = build_divergence_state("BTCUSDT", 63900.0, 63910.0)  # ~1.6bps < 30 → not divergent
    assert not state2.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state2})
    assert "BTCUSDT" not in broker.positions  # flag → LLM skip → 발화
    assert any("SL 집행" in a for a in actions)


def test_sl_normal_keeps_llm_defer(tmp_path, monkeypatch):
    """대조군: 순수 정상 SL(non-hybrid, _div=None) 은 기존 LLM exit defer 유지(_skip_llm_defer=False).
    H3/invalid 가 아닌 일반 SL 의 LLM defer 동작이 보존되는지 회귀 방지."""
    import engine.execute.execution.position_monitor as pm
    monkeypatch.setattr(pm, "_llm_exit_should_defer", lambda *a, **k: True)
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # non-hybrid(divergence_state 미전달) → _div=None → _skip_llm_defer=False → 기존 LLM defer
    actions = monitor.check_and_act({"BTCUSDT": 63900.0})
    assert "BTCUSDT" in broker.positions  # LLM defer → 청산 안 함(기존 동작)
    assert not any("SL 집행" in a for a in actions)


def test_sl_fires_when_time_stop_due_despite_llm(tmp_path, monkeypatch):
    """codex S1(H3 최종): time_stop_due + SL hit 이면 상단(TIME_STOP) LLM defer 가 SL 발화를 막지
    않음(_sl_hit_now 로 skip). LLM 이 defer 하려 해도 즉시 발화 — 손실보호 우선·H3 bounded 보존."""
    import engine.execute.execution.position_monitor as pm
    monkeypatch.setattr(pm, "_llm_exit_should_defer", lambda *a, **k: True)
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    _open_long(broker, "BTCUSDT", 0.01, 65000.0, stop_loss=64000.0)
    pos = broker.positions["BTCUSDT"]
    pos.trade_style = TradeStyle.SCALP
    pos.opened_at = datetime.now(timezone.utc) - timedelta(minutes=65)  # time_stop_due
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # testnet=63900(SL hit), mainnet=64500(미hit) → divergent. due + SL hit 동시.
    state = build_divergence_state("BTCUSDT", 63900.0, 64500.0)
    assert state.is_divergent
    actions = monitor.check_and_act({"BTCUSDT": 63900.0}, divergence_state_by_symbol={"BTCUSDT": state})
    assert "BTCUSDT" not in broker.positions  # due + SL hit → LLM skip → 즉시 발화
    # 코드 흐름상 SL 블록이 TIME_STOP 집행부보다 위 → SL 우선 발화(codex S3: assertion 엄밀화)
    assert any("SL 집행" in a for a in actions)
