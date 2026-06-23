"""IMP-208 Orchestrator + EventCollector 단위테스트.

LLM/broker 모두 mock.
"""
from __future__ import annotations

import threading
import time
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from engine.learn.ai_native.event_collector import PositionView, _crossed_milestone, collect_events
from engine.learn.ai_native.orchestrator import (
    AINativeOrchestrator,
    get_default_orchestrator,
    position_mgr_hook_enabled,
    reset_default_orchestrator,
    scenario_worker_interval_sec,
)
from engine.learn.ai_native.schemas import (
    LLMReviewResponse,
    MarketContext,
    MicroSnapshot,
    TFState,
)
from engine.execute.execution.base import OrderFill, OrderResult, OrderStatus, PositionSide


# ── 헬퍼 ────────────────────────────────────────────────────────────────────


def _view(side="LONG", entry=67500.0, current=68000.0, sl=66800.0, r=1.0, **kw) -> PositionView:
    return PositionView(
        symbol="BTCUSDT", side=side, entry=entry, current=current,
        sl=sl, r_multiple=r, **kw,
    )


@dataclass
class _MockPosition:
    symbol: str
    side: Any
    quantity: float
    entry_price: float
    stop_loss: float
    mark_price: float = 0.0
    initial_quantity: float = 0.0
    initial_stop_loss: float = 0.0
    take_profit_1: float = 0.0
    take_profit_2: float = 0.0
    persona: str = "SCALP_BURST"
    opened_at: datetime = None
    pyramiding_legs: int = 0
    initial_entry_price: float = 0.0

    def __post_init__(self):
        # 실 Position.__post_init__ 미러 — initial_* 미지정 시 진입값에서 복사(IMP-061/297).
        if self.initial_stop_loss in (0.0, None) and self.stop_loss:
            self.initial_stop_loss = self.stop_loss
        if self.initial_entry_price in (0.0, None) and self.entry_price:
            self.initial_entry_price = self.entry_price


from typing import Any


class _MockBroker:
    def __init__(self):
        self.submitted = []
        self.positions: dict = {}

    def submit_order(self, req, mp):
        self.submitted.append(req)
        return OrderResult(
            order_id="m-1", status=OrderStatus.FILLED, request=req,
            fill=OrderFill(symbol=req.symbol, side=req.side, quantity=req.quantity,
                            price=mp, fee=0, slippage_bps=0,
                            timestamp=datetime.now(timezone.utc), realized_pnl=0),
            reason=None,
        )


def _ctx(scenario="TEST"):
    return MarketContext(
        scenario=scenario, confidence=0.8, weapon_weights={}, trigger_weights={},
        tier_multipliers={"btc": 1.0}, style_preference="mixed", position_policy={},
        ttl_until=datetime(2099, 1, 1, tzinfo=timezone.utc),
        llm_model="qwen", llm_latency_ms=0.0,
    )


def _llm_resp(action="ADD_PARTIAL", params=None, conf=0.75):
    return LLMReviewResponse(
        action=action, confidence=conf, reasoning="t",
        params=params or {"addon_qty_ratio": 0.4},
        next_review_in_min=10, risk_flags=[],
        llm_model="qwen+llama", llm_latency_ms=6000.0, fallback=False,
    )


# ── AB-0020 추세전환 배선 헬퍼 ────────────────────────────────────────────────

from types import SimpleNamespace  # noqa: E402
from engine.observe.scanner.market_data import Candle  # noqa: E402


def _bear_reversal_candles():
    """완만 상승 후 급락 → 단기(9/21) bearish EMA cross 유발."""
    closes = [100.0 + 40.0 * i / 49 for i in range(50)] + [138.0 - 22.0 * i / 5 for i in range(6)]
    t0 = datetime(2026, 6, 6, tzinfo=timezone.utc)
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        out.append(Candle(timestamp=t0, open=o, high=c * 1.0015,
                          low=c * 0.9985, close=c, volume=1000.0))
    return out


def _reversal_snapshot():
    bear = _bear_reversal_candles()
    return SimpleNamespace(
        candles_5m=bear, candles_15m=bear,
        candles_1h=(), candles_4h=(), candles_1d=(),
    )


def _long_confirmed_reversal_candles():
    """zigzag(+drift, HH+HL) + 마지막 급락 → 장기(20/50) swing break bearish."""
    import math
    c = [100.0 + 0.4 * i + 4.0 * math.sin(i / 2.0) for i in range(60)]
    c = c + [c[-1] - 8.0, c[-1] - 18.0]
    t0 = datetime(2026, 6, 6, tzinfo=timezone.utc)
    out = []
    for i, px in enumerate(c):
        o = c[i - 1] if i > 0 else px
        out.append(Candle(timestamp=t0, open=o, high=px * 1.0015,
                          low=px * 0.9985, close=px, volume=1000.0))
    return out


def _long_reversal_snapshot():
    bars = _long_confirmed_reversal_candles()
    return SimpleNamespace(
        candles_5m=(), candles_15m=(),
        candles_1h=bars, candles_4h=bars, candles_1d=bars,
    )


# ── env ────────────────────────────────────────────────────────────────────


def test_scenario_worker_interval_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_SCENARIO_WORKER_SEC", raising=False)
    assert scenario_worker_interval_sec() == 1800  # AB-0022: 주인님 설계 30분


def test_scenario_worker_interval_clamps_low(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_SCENARIO_WORKER_SEC", "5")
    assert scenario_worker_interval_sec() == 30  # 최소 30s


def test_position_mgr_hook_enabled_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_POSITION_MGR_HOOK", raising=False)
    assert position_mgr_hook_enabled() is True


def test_position_mgr_hook_enabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_POSITION_MGR_HOOK", "1")
    assert position_mgr_hook_enabled() is True


# ── _crossed_milestone ─────────────────────────────────────────────────────


def test_crossed_milestone_first_win():
    out = _crossed_milestone(1.2, None, [0.5, 1.0, 2.0])
    # 0.5 와 1.0 둘 다 도달했지만, sorted ascending 으로 0.5 가 먼저 매치
    assert out == 0.5


def test_crossed_milestone_no_cross():
    out = _crossed_milestone(1.5, 1.5, [0.5, 1.0, 2.0])
    assert out is None


def test_crossed_milestone_loss_side():
    out = _crossed_milestone(-0.7, 0.0, [-0.5, -0.8], descending=True)
    assert out == -0.5


def test_crossed_milestone_above_already_seen():
    # 직전 1.0 도달 → 같은 봉 다시 1.0 → 새 도달 X
    out = _crossed_milestone(1.0, 1.0, [0.5, 1.0])
    assert out is None


# ── collect_events ─────────────────────────────────────────────────────────


def test_collect_events_empty():
    v = _view(r=0.0, last_milestone_r=0.0)
    out = collect_events(v)
    # 입력 없음 → 이벤트 0
    assert out == []


def test_collect_events_atr_spike():
    v = _view(r=0.0, last_milestone_r=0.0)
    history = [1.0, 1.1, 0.9, 1.05, 1.0, 0.95, 1.1, 0.9, 1.0, 1.0,
               1.05, 0.95, 1.0, 1.1, 0.9, 1.0, 1.0, 1.05, 0.95, 1.0]
    out = collect_events(v, atr_history=history, last_atr=5.0)
    assert any(e.name == "atr_spike" for e in out)


def test_collect_events_rsi_extreme():
    v = _view()
    out = collect_events(v, rsi_5m=75.0)
    assert any(e.name == "rsi_extreme" for e in out)


def test_collect_events_opposite_signal():
    v = _view()
    out = collect_events(v, opposite_signal_score=80)
    assert any(e.name == "opposite_signal" for e in out)


def test_collect_events_signal_score_detail_includes_freshness_age():
    v = _view()
    out = collect_events(
        v,
        same_dir_signal_score=84,
        same_dir_signal_age_sec=6.4,
        opposite_signal_score=80,
        opposite_signal_age_sec=12.0,
    )

    details = {e.name: e.detail for e in out}
    assert details["same_dir_signal"] == "score=84 age=6s"
    assert details["opposite_signal"] == "opposite score=80 age=12s"


def test_collect_events_large_liquidation():
    v = _view()
    out = collect_events(v, recent_liquidation_usd_short=1_500_000.0)
    assert any(e.name == "large_liquidation" for e in out)


def test_collect_events_obi_flip_requires_prior_sign():
    """첫 호출 — last_obi_sign=0 → flip 검출 X."""
    v = _view(last_obi_sign=0)
    out = collect_events(v, obi=0.6)
    assert not any(e.name == "obi_flip" for e in out)


def test_collect_events_obi_flip_detected():
    v = _view(last_obi_sign=-1)
    out = collect_events(v, obi=0.6)
    assert any(e.name == "obi_flip" for e in out)


def test_collect_events_heartbeat_30m():
    v = _view(last_llm_call_seconds_ago=2000)
    out = collect_events(v)
    assert any(e.name == "heartbeat_30m" for e in out)


def test_collect_events_heartbeat_10m_not_30m():
    v = _view(last_llm_call_seconds_ago=700)
    out = collect_events(v)
    names = [e.name for e in out]
    assert "heartbeat_10m" in names
    assert "heartbeat_30m" not in names


def test_collect_events_r_milestone_win():
    v = _view(r=1.1, last_milestone_r=0.3)
    out = collect_events(v)
    assert any(e.name == "r_milestone_win" for e in out)


# ── AINativeOrchestrator ────────────────────────────────────────────────────


def test_orchestrator_no_op_when_disabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_AI_NATIVE_ENABLED", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    result = orch.evaluate_position(pos)
    assert result is None


def test_orchestrator_evaluates_when_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "ai_actions.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    # 강력 트리거 set
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )

    def _mock_review(req):
        return _llm_resp(action="HOLD", params={})

    with patch("engine.learn.ai_native.orchestrator.dual_review", _mock_review):
        result = orch.evaluate_position(
            pos,
            opposite_signal_score=90,    # 트리거 강함
            recent_liquidation_usd_long=2_000_000.0,
        )
    assert result is not None
    assert result.action == "HOLD"
    assert result.executed is True
    record = json.loads((tmp_path / "ai_actions.jsonl").read_text().splitlines()[0])
    assert record["context_meta"]["scenario"] == "BASELINE_FALLBACK"
    assert record["context_meta"]["regime_metadata"]["current"] == "unknown"
    assert record["context_meta"]["trigger_score"] >= 60


# ── AB-0020 G-REVERSAL 배선 ───────────────────────────────────────────────────


def test_trend_reversal_adds_trigger(monkeypatch, tmp_path):
    """R9(2026-06-23): enabled default ON → 단기 추세전환 감지 → triggers_fired 에 flip 마커 포함(live)."""
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "a.jsonl"))
    monkeypatch.delenv("CRYPTO_TREND_REVERSAL_ENABLED", raising=False)  # default ON=live emit
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    seen = {}

    def _mock_review(req):
        seen["triggers"] = list(req.triggers_fired)
        return _llm_resp(action="HOLD", params={})

    with patch("engine.learn.ai_native.orchestrator.dual_review", _mock_review):
        result = orch.evaluate_position(
            pos, snapshot=_reversal_snapshot(), opposite_signal_score=90,
        )
    assert result is not None
    assert any("flip" in t for t in seen["triggers"])  # trend_reversal_* detail


def test_trend_reversal_off_no_trigger(monkeypatch, tmp_path):
    """R9(2026-06-23): OFF(ENABLED=0) → 분류·트리거 안 함(rollback) → triggers_fired 에 flip 없음."""
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "a.jsonl"))
    monkeypatch.setenv("CRYPTO_TREND_REVERSAL_ENABLED", "0")  # OFF=rollback
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    seen = {}

    def _mock_review(req):
        seen["triggers"] = list(req.triggers_fired)
        return _llm_resp(action="HOLD", params={})

    with patch("engine.learn.ai_native.orchestrator.dual_review", _mock_review):
        # opposite(35)+large_liquidation(30)=65 → LLM 호출되지만 reversal 트리거는 미추가(OFF)
        result = orch.evaluate_position(
            pos, snapshot=_reversal_snapshot(),
            opposite_signal_score=90, recent_liquidation_usd_long=2_000_000.0,
        )
    assert result is not None
    assert not any("flip" in t for t in seen["triggers"])


def test_trend_reversal_dedup_suppresses_repeat(monkeypatch, tmp_path):
    """Codex S2: 동일 reversal fingerprint 지속 시 min-interval 내 재발화 억제.

    cooldown=0 으로 격리 — 1차는 opposite(35)+reversal_short(30)=65 발화,
    2차는 reversal 억제로 35<60 → None(억제가 score 를 떨어뜨림).
    """
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "a.jsonl"))
    monkeypatch.delenv("CRYPTO_TREND_REVERSAL_ENABLED", raising=False)  # default ON=live
    monkeypatch.setenv("CRYPTO_TREND_REVERSAL_MIN_EMIT_SEC", "1000")
    monkeypatch.setenv("CRYPTO_AINC_TRIGGER_COOLDOWN_SEC", "0")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    snap = _reversal_snapshot()

    with patch("engine.learn.ai_native.orchestrator.dual_review",
               lambda req: _llm_resp(action="HOLD", params={})):
        r1 = orch.propose_position_action(pos, snapshot=snap, opposite_signal_score=90)
        r2 = orch.propose_position_action(pos, snapshot=snap, opposite_signal_score=90)
    assert r1 is not None            # 1차 발화 (reversal 가산)
    assert r2 is None                # 2차 reversal 억제 → score 부족


# ── AB-0021 G-FORCEREFRESH ────────────────────────────────────────────────────


def test_seconds_until_refresh_allowed():
    """Codex S2: min-interval 잔여 — force-refresh 가 실제 refresh 로 이어지게 worker 가 사용."""
    from engine.learn.ai_native.scenario_analyzer import MarketScenarioAnalyzer
    an = MarketScenarioAnalyzer()
    assert an.seconds_until_refresh_allowed() == 0.0  # 미refresh → 즉시 가능
    an._last_refresh_ts = datetime.now(timezone.utc)
    eta = an.seconds_until_refresh_allowed()
    assert 0.0 < eta <= 60.0  # 방금 refresh → min-interval 잔여


def test_request_scenario_refresh_sets_event(monkeypatch):
    monkeypatch.delenv("CRYPTO_SCENARIO_FORCE_REFRESH_ENABLED", raising=False)  # default ON
    orch = AINativeOrchestrator(_MockBroker())
    assert not orch._force_refresh.is_set()
    orch.request_scenario_refresh("test")
    assert orch._force_refresh.is_set()


def test_request_scenario_refresh_disabled_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_SCENARIO_FORCE_REFRESH_ENABLED", "0")
    orch = AINativeOrchestrator(_MockBroker())
    orch.request_scenario_refresh("test")
    assert not orch._force_refresh.is_set()


def test_immediate_event_triggers_force_refresh(monkeypatch, tmp_path):
    """급변(immediate score≥100) → 시장 시나리오 즉시 재분석 요청."""
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "a.jsonl"))
    monkeypatch.delenv("CRYPTO_SCENARIO_FORCE_REFRESH_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    orch = AINativeOrchestrator(_MockBroker(), kill_switch_check=lambda a: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    with patch("engine.learn.ai_native.orchestrator.dual_review",
               lambda req: _llm_resp(action="HOLD", params={})):
        orch.propose_position_action(
            pos, opposite_signal_score=90, recent_liquidation_usd_long=2_000_000.0,
            oi_change_pct_5m=5.0, atr_history=[1.0] * 20, last_atr=10.0,
        )
    assert orch._force_refresh.is_set()  # immediate score → force-refresh


def test_confirmed_long_reversal_triggers_force_refresh(monkeypatch, tmp_path):
    """confirmed 장기 추세전환이면 시장 재분석 요청(force-refresh 는 분류=enabled 기반, R9: mode 무관)."""
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "a.jsonl"))
    monkeypatch.delenv("CRYPTO_TREND_REVERSAL_ENABLED", raising=False)  # default ON
    monkeypatch.delenv("CRYPTO_SCENARIO_FORCE_REFRESH_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    orch = AINativeOrchestrator(_MockBroker(), kill_switch_check=lambda a: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.SHORT, quantity=0.05,
        entry_price=67500.0, stop_loss=68200.0, mark_price=67000.0, initial_quantity=0.05,
    )
    with patch("engine.learn.ai_native.orchestrator.dual_review",
               lambda req: _llm_resp(action="HOLD", params={})):
        orch.propose_position_action(pos, snapshot=_long_reversal_snapshot())
    assert orch._force_refresh.is_set()


def test_trend_reversal_disabled_flag(monkeypatch, tmp_path):
    """CRYPTO_TREND_REVERSAL_ENABLED=0: 분류 자체 미실행(트리거 없음=rollback)."""
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "a.jsonl"))
    monkeypatch.setenv("CRYPTO_TREND_REVERSAL_ENABLED", "0")
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    seen = {}

    def _mock_review(req):
        seen["triggers"] = list(req.triggers_fired)
        return _llm_resp(action="HOLD", params={})

    with patch("engine.learn.ai_native.orchestrator.dual_review", _mock_review):
        result = orch.evaluate_position(
            pos, snapshot=_reversal_snapshot(),
            opposite_signal_score=90, recent_liquidation_usd_long=2_000_000.0,
        )
    assert result is not None
    assert not any("flip" in t for t in seen["triggers"])


def test_orchestrator_review_request_keeps_signal_score_freshness(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "ai_actions.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    seen = {}

    def _mock_review(req):
        seen["triggers"] = list(req.triggers_fired)
        return _llm_resp(action="HOLD", params={})

    with patch("engine.learn.ai_native.orchestrator.dual_review", _mock_review):
        result = orch.evaluate_position(
            pos,
            opposite_signal_score=90,
            opposite_signal_age_sec=8.0,
        )

    assert result is not None
    assert any("opposite score=90 age=8s" in item for item in seen["triggers"])


def test_orchestrator_initial_review_for_new_open_position(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "ai_actions.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    pos = _MockPosition(
        symbol="ETHUSDT", side=PositionSide.SHORT, quantity=0.2,
        entry_price=2100.0, stop_loss=2120.0, mark_price=2100.0,
        initial_quantity=0.2, opened_at=datetime.now(timezone.utc),
    )
    seen = {}

    def _mock_review(req):
        seen["triggers"] = list(req.triggers_fired)
        return _llm_resp(action="HOLD", params={})

    with patch("engine.learn.ai_native.orchestrator.dual_review", _mock_review):
        result = orch.evaluate_position(pos)

    assert result is not None
    assert result.action == "HOLD"
    assert any("last LLM" in item for item in seen["triggers"])


def test_orchestrator_skips_when_score_below(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "ai.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker, kill_switch_check=lambda action: False)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )
    # 트리거 없음 → score=0 → LLM 호출 X
    with patch("engine.learn.ai_native.orchestrator.dual_review") as mock_review:
        result = orch.evaluate_position(pos)
        mock_review.assert_not_called()
    assert result is None


def test_orchestrator_kill_switch_blocks(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "ai.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    broker = _MockBroker()
    # ADD_PARTIAL 차단
    orch = AINativeOrchestrator(
        broker, kill_switch_check=lambda action: action == "ADD_PARTIAL",
    )
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0, initial_quantity=0.05,
    )

    def _mock_review(req):
        return _llm_resp(action="ADD_PARTIAL", params={"addon_qty_ratio": 0.5})

    with patch("engine.learn.ai_native.orchestrator.dual_review", _mock_review):
        result = orch.evaluate_position(
            pos, opposite_signal_score=90,
        )
    assert result.reason == "kill_switch_blocked"
    assert broker.submitted == []


def test_orchestrator_background_worker_lifecycle(monkeypatch):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_SCENARIO_WORKER_SEC", "30")
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker)

    calls = {"n": 0}

    def _provider():
        calls["n"] += 1
        return {"btc": {}}

    with patch("engine.learn.ai_native.scenario_analyzer.generate_json",
               return_value=(None, {"model": "test", "latency_ms": 0, "role": "scenario", "fallback_reason": "x"})):
        orch.start_background(_provider)
        time.sleep(0.05)   # worker 가 시작되도록
        orch.stop_background(timeout=2.0)
    assert calls["n"] >= 1


def test_get_default_orchestrator_singleton():
    reset_default_orchestrator()
    broker = _MockBroker()
    a = get_default_orchestrator(broker)
    b = get_default_orchestrator()
    assert a is b
    reset_default_orchestrator()


def test_compute_r_multiple_long():
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
        entry_price=67500.0, stop_loss=66800.0, mark_price=68200.0,
    )
    # risk = 700, gain = 700 → R = 1.0
    r = orch._compute_r_multiple(pos, current=68200.0)
    assert abs(r - 1.0) < 1e-3


def test_compute_r_multiple_short():
    broker = _MockBroker()
    orch = AINativeOrchestrator(broker)
    pos = _MockPosition(
        symbol="BTCUSDT", side=PositionSide.SHORT, quantity=0.05,
        entry_price=67500.0, stop_loss=68200.0, mark_price=66800.0,
    )
    # risk = 700, gain = 700 (SHORT 가격 하락) → R = 1.0
    r = orch._compute_r_multiple(pos, current=66800.0)
    assert abs(r - 1.0) < 1e-3


# ─── IMP(2026-06-01 S1) — LLM 현재가 주입(current_price) → 실제 R (0R 블라인드 수정) ───

def test_compute_r_multiple_from_current():
    """current=entry 면 0R(기존 버그=Position.mark_price 부재 → entry fallback),
    current=실가면 실제 R. 이게 LLM 이 이익을 봐야 동적관리하는 근거."""
    orch = AINativeOrchestrator(_MockBroker())
    pos = _MockPosition(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
                        entry_price=67500.0, stop_loss=66800.0)  # risk 700
    assert orch._compute_r_multiple(pos, 68500.0) == pytest.approx(1.4286, abs=1e-3)
    assert orch._compute_r_multiple(pos, 67500.0) == 0.0  # current=entry → 0R(블라인드)


def test_imp296_r_uses_initial_sl_not_ratcheted_sl():
    """IMP-296: BE-R 이 SL→본절(entry) 로 옮긴 뒤에도 R 은 initial_stop_loss 기준.
    기존 버그=current stop_loss 분모 → 본절 후 abs(entry-sl)≈0 → R=0.0 (LLM 블라인드)."""
    orch = AINativeOrchestrator(_MockBroker())
    # entry 67500, 초기 SL 66800 (risk 700). 이후 SL 이 본절(67500)로 ratchet 됨.
    pos = _MockPosition(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
                        entry_price=67500.0, stop_loss=67500.0,  # 본절로 이동된 현재 SL
                        initial_stop_loss=66800.0)               # 고정 R 기준선
    # current=68900 → +1400/700 = 2.0R (initial_sl 기준). 구버그면 분모≈0 → 0.0.
    assert orch._compute_r_multiple(pos, 68900.0) == pytest.approx(2.0, abs=1e-3)


def test_imp296_r_falls_back_to_stop_loss_when_initial_missing():
    """initial_stop_loss 미설정(0/None)이면 현재 stop_loss 로 fallback (회귀 안전)."""
    orch = AINativeOrchestrator(_MockBroker())
    pos = _MockPosition(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
                        entry_price=67500.0, stop_loss=66800.0, initial_stop_loss=0.0)
    assert orch._compute_r_multiple(pos, 68200.0) == pytest.approx(1.0, abs=1e-3)


def test_imp296_rollback_flag_uses_current_sl(monkeypatch):
    """CRYPTO_ORCH_R_USE_INITIAL_SL=0 → 구 동작(current SL 분모)."""
    monkeypatch.setenv("CRYPTO_ORCH_R_USE_INITIAL_SL", "0")
    orch = AINativeOrchestrator(_MockBroker())
    pos = _MockPosition(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
                        entry_price=67500.0, stop_loss=67000.0,  # 현재 SL risk=500
                        initial_stop_loss=66800.0)               # 무시됨(flag OFF)
    # current=68000 → +500/500 = 1.0R (current SL 기준)
    assert orch._compute_r_multiple(pos, 68000.0) == pytest.approx(1.0, abs=1e-3)


def test_evaluate_position_uses_injected_current_price(monkeypatch):
    """Position 에 mark_price 없어도(=0) current_price 주입 시 그 값으로 R 계산(entry 아님)."""
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", "1")
    orch = AINativeOrchestrator(_MockBroker())
    pos = _MockPosition(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
                        entry_price=67500.0, stop_loss=66800.0, mark_price=0.0,  # 실 Position 처럼
                        opened_at=datetime.now(timezone.utc))
    captured = {}
    orig = orch._compute_r_multiple
    monkeypatch.setattr(orch, "_compute_r_multiple",
                        lambda p, c: captured.setdefault("current", c) or orig(p, c))
    try:
        orch.evaluate_position(pos, current_price=68500.0)
    except Exception:
        pass  # LLM/네트워크 경로 무관 — current 해석만 검증
    assert captured.get("current") == pytest.approx(68500.0)  # entry(67500) 아님


# ── 결정-피드백 작업기억 배선 (history slot ← response_log) ────────────────────


def test_build_review_request_injects_recent_response_history(monkeypatch):
    """_build_review_request 가 response_log 직전 대응을 history 슬롯에 최근순 주입 +
    plumbing(symbol/pair_id/decision_id/details)·None 키 드롭."""
    import engine.learn.review.response_log as rl
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_HISTORY_LIMIT", "3")
    # 직전 대응 2건(BTCUSDT LONG) — TIGHTEN_SL 먼저(오래됨), PARTIAL_EXIT 나중(최근)
    rl.record_response(source="static", symbol="BTCUSDT", side="LONG",
                       action="TIGHTEN_SL", trigger="be_r", old_sl=66800.0, new_sl=67000.0,
                       upnl_pct=0.5, pair_id="P1", decision_id="D1", details={"note": "x"})
    rl.record_response(source="static", symbol="BTCUSDT", side="LONG",
                       action="PARTIAL_EXIT", trigger="tp1", upnl_pct=1.2,
                       pair_id="P1", decision_id="D2")
    # 다른 심볼 — 섞이면 안 됨
    rl.record_response(source="static", symbol="ETHUSDT", side="SHORT", action="HOLD")

    orch = AINativeOrchestrator(_MockBroker(), kill_switch_check=lambda a: False)
    pos = _MockPosition(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
                        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0,
                        initial_quantity=0.05)
    req = orch._build_review_request(
        position=pos, current=68000.0, entry=67500.0, sl=66800.0,
        r_multiple=1.0, ctx=_ctx(), multi_tf_state={}, micro=None, triggers_fired=["t"],
    )
    # 최근순 + BTC 2건만(ETH 제외)
    assert [h["action"] for h in req.history] == ["PARTIAL_EXIT", "TIGHTEN_SL"]
    # plumbing/조인키 전부 드롭 (None 이든 아니든 — details 는 non-None 이어도 드롭)
    for h in req.history:
        assert not ({"symbol", "pair_id", "decision_id", "details"} & set(h))
    # None 값 드롭: PARTIAL_EXIT 엔 old_sl 미기록 → 키 자체 없음
    assert "old_sl" not in req.history[0]
    # 결정-관련 필드는 보존
    assert req.history[1]["old_sl"] == 66800.0 and req.history[1]["new_sl"] == 67000.0
    assert req.history[0]["upnl_pct"] == 1.2 and req.history[0]["action"] == "PARTIAL_EXIT"


def test_build_review_request_history_limit_zero_rolls_back(monkeypatch):
    """CRYPTO_AINC_HISTORY_LIMIT=0 → history=[] (byte-identical 롤백, 기존 동작)."""
    import engine.learn.review.response_log as rl
    monkeypatch.setenv("CRYPTO_RESPONSE_LOG_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_HISTORY_LIMIT", "0")
    rl.record_response(source="static", symbol="BTCUSDT", side="LONG", action="HOLD")
    orch = AINativeOrchestrator(_MockBroker(), kill_switch_check=lambda a: False)
    pos = _MockPosition(symbol="BTCUSDT", side=PositionSide.LONG, quantity=0.05,
                        entry_price=67500.0, stop_loss=66800.0, mark_price=68000.0,
                        initial_quantity=0.05)
    req = orch._build_review_request(
        position=pos, current=68000.0, entry=67500.0, sl=66800.0,
        r_multiple=1.0, ctx=_ctx(), multi_tf_state={}, micro=None, triggers_fired=[],
    )
    assert req.history == []
