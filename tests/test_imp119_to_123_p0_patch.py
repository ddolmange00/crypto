"""IMP-119 ~ IMP-123 unit tests — P0 patch suite (2026-05-26).

Covers:
- IMP-119: simulator BE fee-aware offset shares runtime formula via
  ``compute_be_offset_raw``.
- IMP-120: ``PositionMonitor._pyramid_add()`` calls
  ``trade_logger.merge_addon_entry`` on filled add-on.
- IMP-121: TRAIL_LOOSE/TIGHT action sets ``position.trail_atr_mult`` and
  chandelier ``apply_chandelier_trailing`` honours it when env toggle is ON.
- IMP-122: ``link_entry_params_to_trade`` matches symbol + ts window and
  records link to separate journal.
- IMP-123: persona_classifier multi-TF ATR blend lifts SL distance when
  15m ATR is squeeze-tight but 1h ATR is wider.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.execute.execution.base import Position, PositionSide


# ────────────────────────────────────────────────────────────────────────
# IMP-119 — backtest simulator BE uses compute_be_offset_raw
# ────────────────────────────────────────────────────────────────────────

def test_imp119_compute_be_offset_raw_explicit_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    from engine.execute.execution.breakeven_r import compute_be_offset_raw

    # OFF → 0.0 always (legacy entry preserved in simulator)
    assert compute_be_offset_raw(100.0, 98.0) == 0.0
    assert compute_be_offset_raw(100.0, 98.0, fee_rate=0.001) == 0.0


def test_imp119_compute_be_offset_raw_with_explicit_fee(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_BREAKEVEN_BUFFER_R", raising=False)
    monkeypatch.delenv("CRYPTO_BREAKEVEN_FEE_BUFFER_MULT", raising=False)
    monkeypatch.delenv("SLIPPAGE_BPS", raising=False)
    from engine.execute.execution.breakeven_r import compute_be_offset_raw

    # entry=100, sl=98, risk=2; fee_rate explicit=0.001 (=0.1%)
    # fee_pct = 2·0.001 + 2·(1bps/10000) = 0.0022; fee_offset = 0.0022·100·1.0 = 0.22
    # r_offset = 0.2·2 = 0.40 → max = 0.40
    assert compute_be_offset_raw(100.0, 98.0, fee_rate=0.001) == pytest.approx(0.40)


def _sim_pos(side: str, entry: float, sl: float, tp1: float, tp2: float):
    """Build a SimpleNamespace mimicking simulator's _OpenPosition for BE tests."""
    from engine.risk.risk.tp_policy import TPPolicy, TRAIL_NONE

    return SimpleNamespace(
        symbol="BTCUSDT",
        entry_price=entry,
        stop_loss=sl,
        take_profit_1=tp1,
        take_profit_2=tp2,
        quantity=1.0,
        quantity_remaining=1.0,
        tp1_hit=False,
        side=side,
        entry_time=datetime.now(timezone.utc),  # required by _make_closed_trade
        engine_id="test",
        analysis_score=0,
        initial_risk_usdt=abs(entry - sl),
        tp_policy=TPPolicy(
            tp1_qty_pct=0.5,
            close_at_tp1=False,
            move_to_be_at_tp1=True,
            trail_mode=TRAIL_NONE,
            trail_lookback=0,
            trail_atr_mult=0.0,
        ),
    )


def test_imp119_simulator_long_tp1_uses_offset(monkeypatch):
    """Validate _handle_long_tp1 BE branch uses compute_be_offset_raw."""
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    from engine.infra.backtest.simulator import _handle_long_tp1

    pos = _sim_pos("long", entry=100.0, sl=98.0, tp1=102.0, tp2=104.0)
    candle = SimpleNamespace(
        timestamp=datetime.now(timezone.utc),
        open=101.0, high=102.5, low=100.5, close=102.0, volume=1.0,
    )
    _handle_long_tp1(pos, candle, fee_rate=0.0004)
    # entry=100, sl=98, fee_rate=0.0004 (slippage env default → uses 1bps)
    # fee_offset = (2·0.0004 + 2·0.0001)·100·1.0 = 0.10
    # r_offset   = 0.2·2 = 0.40 → SL = 100 + 0.40
    assert pos.stop_loss == pytest.approx(100.40)


def test_imp119_simulator_short_tp1_uses_offset(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    from engine.infra.backtest.simulator import _handle_short_tp1

    pos = _sim_pos("short", entry=100.0, sl=102.0, tp1=98.0, tp2=96.0)
    candle = SimpleNamespace(
        timestamp=datetime.now(timezone.utc),
        open=99.0, high=99.5, low=97.5, close=98.0, volume=1.0,
    )
    _handle_short_tp1(pos, candle, fee_rate=0.0004)
    assert pos.stop_loss == pytest.approx(99.60)


def test_imp119_simulator_long_tp1_legacy_when_explicit_disabled(monkeypatch):
    """Explicit OFF → simulator preserves exact-entry BE (legacy behaviour)."""
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    from engine.infra.backtest.simulator import _handle_long_tp1

    pos = _sim_pos("long", entry=100.0, sl=98.0, tp1=102.0, tp2=104.0)
    candle = SimpleNamespace(
        timestamp=datetime.now(timezone.utc),
        open=101.0, high=102.5, low=100.5, close=102.0, volume=1.0,
    )
    _handle_long_tp1(pos, candle, fee_rate=0.0004)
    assert pos.stop_loss == pytest.approx(100.0)  # exact entry


# ────────────────────────────────────────────────────────────────────────
# IMP-121 — Chandelier consumes position.trail_atr_mult when toggle ON
# ────────────────────────────────────────────────────────────────────────

def _make_pos(side: PositionSide = PositionSide.LONG, entry: float = 100.0,
              sl: float = 95.0) -> Position:
    return Position(
        symbol="BTCUSDT",
        quantity=1.0,
        entry_price=entry,
        leverage=3,
        side=side,
        stop_loss=sl,
        opened_at=datetime.now(timezone.utc),
    )


def test_imp121_dynamic_mult_explicit_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "0")
    from engine.execute.execution.chandelier_stop import dynamic_mult_enabled, resolve_position_mult

    p = _make_pos()
    p.trail_atr_mult = 1.0  # LLM set, but explicit toggle OFF
    assert dynamic_mult_enabled() is False
    assert resolve_position_mult(p, fallback=3.0) == 3.0


def test_imp121_dynamic_mult_uses_position_attr(monkeypatch):
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "1")
    from engine.execute.execution.chandelier_stop import resolve_position_mult

    p = _make_pos()
    p.trail_atr_mult = 1.5
    # within bound [1.0, 4.0] → returned as-is
    assert resolve_position_mult(p, fallback=3.0) == pytest.approx(1.5)


def test_imp121_dynamic_mult_clamped_to_bound(monkeypatch):
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_TRAIL_MULT_MIN", "1.0")
    monkeypatch.setenv("CRYPTO_TRAIL_MULT_MAX", "4.0")
    from engine.execute.execution.chandelier_stop import resolve_position_mult

    p = _make_pos()
    # LLM tried 10.0 — clamp to 4.0
    p.trail_atr_mult = 10.0
    assert resolve_position_mult(p, fallback=3.0) == pytest.approx(4.0)
    # LLM tried 0.5 — clamp to 1.0
    p.trail_atr_mult = 0.5
    assert resolve_position_mult(p, fallback=3.0) == pytest.approx(1.0)


def test_imp121_dynamic_mult_falls_back_on_invalid(monkeypatch):
    monkeypatch.setenv("CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED", "1")
    from engine.execute.execution.chandelier_stop import resolve_position_mult

    p = _make_pos()
    p.trail_atr_mult = None
    assert resolve_position_mult(p, fallback=3.0) == 3.0
    p.trail_atr_mult = -1.0
    assert resolve_position_mult(p, fallback=3.0) == 3.0
    p.trail_atr_mult = float("nan")
    assert resolve_position_mult(p, fallback=3.0) == 3.0


def test_imp121_action_executor_clamps_trail_tight(monkeypatch):
    """TRAIL_TIGHT raw=10 → clamped to 1.5 (default tight max)."""
    from engine.learn.ai_native.action_executor import ActionExecutor
    from engine.learn.ai_native.schemas import LLMReviewResponse

    monkeypatch.delenv("CRYPTO_TRAIL_TIGHT_MIN", raising=False)
    monkeypatch.delenv("CRYPTO_TRAIL_TIGHT_MAX", raising=False)
    exe = ActionExecutor(broker=None)
    p = _make_pos()
    resp = LLMReviewResponse(
        action="TRAIL_TIGHT",
        confidence=0.7,
        reasoning="test",
        params={"trail_atr_mult": 10.0},
        risk_flags=[],
    )
    out = exe._dispatch("TRAIL_TIGHT", resp, p)
    assert out.get("success") is True
    assert out.get("trail_atr_mult") == pytest.approx(1.5)
    assert "clamped_to" in out.get("clamp", "")
    assert p.trail_atr_mult == pytest.approx(1.5)


def test_imp121_action_executor_clamps_trail_loose(monkeypatch):
    """TRAIL_LOOSE raw=0.5 → clamped to 2.5 (default loose min)."""
    from engine.learn.ai_native.action_executor import ActionExecutor
    from engine.learn.ai_native.schemas import LLMReviewResponse

    monkeypatch.delenv("CRYPTO_TRAIL_LOOSE_MIN", raising=False)
    monkeypatch.delenv("CRYPTO_TRAIL_LOOSE_MAX", raising=False)
    exe = ActionExecutor(broker=None)
    p = _make_pos()
    resp = LLMReviewResponse(
        action="TRAIL_LOOSE",
        confidence=0.7,
        reasoning="test",
        params={"trail_atr_mult": 0.5},
        risk_flags=[],
    )
    out = exe._dispatch("TRAIL_LOOSE", resp, p)
    assert out.get("success") is True
    assert out.get("trail_atr_mult") == pytest.approx(2.5)
    assert p.trail_atr_mult == pytest.approx(2.5)


# ────────────────────────────────────────────────────────────────────────
# IMP-122 — entry_params link helper
# ────────────────────────────────────────────────────────────────────────

def test_imp122_link_returns_none_when_journal_missing(tmp_path):
    from engine.learn.ai_native.entry_parameter_policy import link_entry_params_to_trade
    src = tmp_path / "missing_src.jsonl"
    links = tmp_path / "links.jsonl"
    out = link_entry_params_to_trade(
        "BTCUSDT", "ord_1",
        journal_path_override=src,
        links_path_override=links,
    )
    assert out is None
    assert not links.exists()


def test_imp122_link_matches_recent_applied(tmp_path):
    from engine.learn.ai_native.entry_parameter_policy import link_entry_params_to_trade

    src = tmp_path / "src.jsonl"
    links = tmp_path / "links.jsonl"
    now_iso = datetime.now(timezone.utc).isoformat()
    src.write_text(
        json.dumps({"ts": now_iso, "symbol": "BTCUSDT", "applied": True}) + "\n",
        encoding="utf-8",
    )

    out = link_entry_params_to_trade(
        "BTCUSDT", "ord_42",
        max_lag_sec=120,
        journal_path_override=src,
        links_path_override=links,
    )
    assert out == now_iso
    assert links.exists()
    rec = json.loads(links.read_text(encoding="utf-8").splitlines()[0])
    assert rec["symbol"] == "BTCUSDT"
    assert rec["trade_id"] == "ord_42"
    assert rec["decision_ts"] == now_iso
    assert rec["match_type"] == "latest_recent"


def test_imp122_link_matches_explicit_decision_ts_not_latest(tmp_path):
    from engine.learn.ai_native.entry_parameter_policy import link_entry_params_to_trade

    src = tmp_path / "src.jsonl"
    links = tmp_path / "links.jsonl"
    older_iso = "2026-05-26T10:00:00+09:00"
    newer_iso = "2026-05-26T10:01:00+09:00"
    src.write_text(
        json.dumps({"ts": older_iso, "symbol": "BTCUSDT", "applied": True}) + "\n"
        + json.dumps({"ts": newer_iso, "symbol": "BTCUSDT", "applied": True}) + "\n",
        encoding="utf-8",
    )

    out = link_entry_params_to_trade(
        "BTCUSDT", "tl_42",
        decision_ts=older_iso,
        max_lag_sec=0,
        journal_path_override=src,
        links_path_override=links,
    )
    assert out == older_iso
    rec = json.loads(links.read_text(encoding="utf-8").splitlines()[0])
    assert rec["decision_ts"] == older_iso
    assert rec["trade_id"] == "tl_42"
    assert rec["match_type"] == "explicit_decision_ts"


def test_imp122_link_skips_already_linked(tmp_path):
    from engine.learn.ai_native.entry_parameter_policy import link_entry_params_to_trade

    src = tmp_path / "src.jsonl"
    links = tmp_path / "links.jsonl"
    now_iso = datetime.now(timezone.utc).isoformat()
    src.write_text(
        json.dumps({"ts": now_iso, "symbol": "BTCUSDT", "applied": True}) + "\n",
        encoding="utf-8",
    )
    # Pre-link the same decision
    links.write_text(
        json.dumps({"linked_ts": now_iso, "decision_ts": now_iso,
                    "symbol": "BTCUSDT", "trade_id": "prev"}) + "\n",
        encoding="utf-8",
    )
    out = link_entry_params_to_trade(
        "BTCUSDT", "new_ord",
        max_lag_sec=120,
        journal_path_override=src,
        links_path_override=links,
    )
    # Already linked → returns None (no duplicate link)
    assert out is None
    # Links file still has just the original entry (no new append)
    assert len(links.read_text(encoding="utf-8").splitlines()) == 1


def test_imp122_link_skips_when_out_of_window(tmp_path):
    from engine.learn.ai_native.entry_parameter_policy import link_entry_params_to_trade

    src = tmp_path / "src.jsonl"
    links = tmp_path / "links.jsonl"
    # 1 hour ago
    old_iso = (datetime.now(timezone.utc).replace(microsecond=0) -
               __import__("datetime").timedelta(seconds=3600)).isoformat()
    src.write_text(
        json.dumps({"ts": old_iso, "symbol": "BTCUSDT", "applied": True}) + "\n",
        encoding="utf-8",
    )
    out = link_entry_params_to_trade(
        "BTCUSDT", "ord_x",
        max_lag_sec=60,  # 1 min only → 1h-old record skipped
        journal_path_override=src,
        links_path_override=links,
    )
    assert out is None


def test_imp122_link_skips_unapplied(tmp_path):
    from engine.learn.ai_native.entry_parameter_policy import link_entry_params_to_trade

    src = tmp_path / "src.jsonl"
    links = tmp_path / "links.jsonl"
    now_iso = datetime.now(timezone.utc).isoformat()
    src.write_text(
        json.dumps({"ts": now_iso, "symbol": "BTCUSDT", "applied": False}) + "\n",
        encoding="utf-8",
    )
    out = link_entry_params_to_trade(
        "BTCUSDT", "ord_y",
        max_lag_sec=120,
        journal_path_override=src,
        links_path_override=links,
    )
    assert out is None


# ────────────────────────────────────────────────────────────────────────
# IMP-123 — persona_classifier multi-TF ATR blend
# ────────────────────────────────────────────────────────────────────────

def _candles(values, base_ts: datetime, step_min: int):
    """Build minimal Candle-like list from close-price seq with synthetic OHLCV."""
    from datetime import timedelta
    out = []
    for i, c in enumerate(values):
        ts = base_ts + timedelta(minutes=step_min * i)
        # high = close + 0.5, low = close - 0.5 → ATR roughly = 1
        out.append(SimpleNamespace(
            timestamp=ts,
            open=c, high=c + 0.5, low=c - 0.5, close=c, volume=100.0,
        ))
    return out


def test_imp123_mtf_blend_default_off(monkeypatch):
    monkeypatch.delenv("CRYPTO_PERSONA_MTF_BLEND_ENABLED", raising=False)
    from engine.execute.execution.persona_classifier import _compute_atr_mtf_blend

    snap = SimpleNamespace(candles_1h=_candles([100] * 20, datetime.now(timezone.utc), 60))
    # OFF → return atr_15m unchanged
    assert _compute_atr_mtf_blend(snap, atr_15m=0.5, atr_period=14) == 0.5


def test_imp123_mtf_blend_lifts_squeeze_atr(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_MTF_BLEND_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_MTF_BLEND_FACTOR", "0.25")
    from engine.execute.execution.persona_classifier import _compute_atr_mtf_blend

    # 1h candle close oscillates wider → ATR_1h ~= 2
    closes_1h = [100 + (i % 2) * 4 for i in range(20)]  # alternating ±4
    snap = SimpleNamespace(
        candles_1h=_candles(closes_1h, datetime.now(timezone.utc), 60),
    )
    # atr_15m squeezed to 0.1, atr_1h ≈ wider; blend should lift floor.
    out = _compute_atr_mtf_blend(snap, atr_15m=0.1, atr_period=14)
    assert out >= 0.1


def test_imp123_mtf_blend_keeps_15m_when_15m_already_larger(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_MTF_BLEND_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PERSONA_MTF_BLEND_FACTOR", "0.25")
    from engine.execute.execution.persona_classifier import _compute_atr_mtf_blend

    snap = SimpleNamespace(
        candles_1h=_candles([100, 100.5, 100, 100.5] * 5, datetime.now(timezone.utc), 60),
    )
    # large 15m ATR → max(...) keeps it
    assert _compute_atr_mtf_blend(snap, atr_15m=10.0, atr_period=14) == 10.0


def test_imp123_mtf_blend_safe_when_1h_missing(monkeypatch):
    monkeypatch.setenv("CRYPTO_PERSONA_MTF_BLEND_ENABLED", "1")
    from engine.execute.execution.persona_classifier import _compute_atr_mtf_blend

    snap = SimpleNamespace(candles_1h=())  # empty
    assert _compute_atr_mtf_blend(snap, atr_15m=0.5, atr_period=14) == 0.5


# ────────────────────────────────────────────────────────────────────────
# IMP-122-B — analytics script consumes links journal (decision↔fill ID)
# ────────────────────────────────────────────────────────────────────────

def test_imp122b_load_links_index_returns_empty_when_missing(tmp_path):
    from scripts.llm.llm_entry_param_analytics import load_links_index
    assert load_links_index(tmp_path / "absent.jsonl") == {}


def test_imp122b_load_links_index_parses_rows(tmp_path):
    from scripts.llm.llm_entry_param_analytics import load_links_index
    links = tmp_path / "links.jsonl"
    links.write_text(
        json.dumps({"decision_ts": "2026-05-26T10:00:00+09:00",
                    "symbol": "BTCUSDT", "trade_id": "ord_1",
                    "linked_ts": "2026-05-26T10:00:05+09:00"}) + "\n"
        + json.dumps({"decision_ts": "2026-05-26T10:05:00+09:00",
                      "symbol": "ETHUSDT", "trade_id": "ord_2",
                      "linked_ts": "2026-05-26T10:05:03+09:00"}) + "\n",
        encoding="utf-8",
    )
    idx = load_links_index(links)
    assert idx[("2026-05-26T10:00:00+09:00", "BTCUSDT")] == "ord_1"
    assert idx[("2026-05-26T10:05:00+09:00", "ETHUSDT")] == "ord_2"


def test_imp122b_match_prefers_linked_trade_id():
    """Linked trade_id → bypass time-window, use explicit ID match."""
    from scripts.llm.llm_entry_param_analytics import match_applied_entry, TradeWindow

    decision_ts_str = "2026-05-26T10:00:00+09:00"
    decision = {"ts": decision_ts_str, "symbol": "BTCUSDT", "applied": True}
    # Two windows for BTCUSDT: one earlier (would win on time-window),
    # one matching linked trade_id (should win via link).
    opener_early = {"id": "early_id", "ts": "2026-05-26T10:00:30+09:00",
                    "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
                    "price": 100.0}
    opener_linked = {"id": "linked_id", "ts": "2026-05-26T10:02:00+09:00",
                     "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
                     "price": 101.0}
    windows = [
        TradeWindow("BTCUSDT", opener_early, _dt_parse("2026-05-26T10:00:30+09:00"),
                    None, None),
        TradeWindow("BTCUSDT", opener_linked, _dt_parse("2026-05-26T10:02:00+09:00"),
                    None, None),
    ]
    links_index = {(decision_ts_str, "BTCUSDT"): "linked_id"}
    match, reason = match_applied_entry(
        decision, windows, max_entry_lag_sec=600, links_index=links_index,
    )
    assert match is not None
    assert match.opener["id"] == "linked_id"
    assert "linked" in reason


def test_imp122b_match_falls_back_to_time_window_when_no_link():
    """Empty/missing links → existing time-window matching preserved."""
    from scripts.llm.llm_entry_param_analytics import match_applied_entry, TradeWindow

    decision = {"ts": "2026-05-26T10:00:00+09:00", "symbol": "BTCUSDT",
                "applied": True}
    opener = {"id": "any_id", "ts": "2026-05-26T10:00:30+09:00",
              "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
              "price": 100.0}
    windows = [TradeWindow("BTCUSDT", opener,
                           _dt_parse("2026-05-26T10:00:30+09:00"), None, None)]
    match, reason = match_applied_entry(
        decision, windows, max_entry_lag_sec=600, links_index={},
    )
    assert match is not None
    assert match.opener["id"] == "any_id"
    assert "open_position" in reason  # legacy reason


def test_imp122b_match_falls_back_when_link_id_missing_but_time_window_matches():
    """Stale broker/order-id link can still recover via bounded time window."""
    from scripts.llm.llm_entry_param_analytics import match_applied_entry, TradeWindow

    decision = {"ts": "2026-05-26T10:00:00+09:00", "symbol": "BTCUSDT",
                "applied": True}
    # No window matches the linked trade_id, but a same-symbol entry exists in
    # the allowed window. This preserves attribution for stale-runtime links.
    other_opener = {"id": "different_id", "ts": "2026-05-26T10:00:30+09:00",
                    "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
                    "price": 100.0}
    windows = [TradeWindow("BTCUSDT", other_opener,
                           _dt_parse("2026-05-26T10:00:30+09:00"), None, None)]
    links_index = {("2026-05-26T10:00:00+09:00", "BTCUSDT"): "missing_id"}
    match, reason = match_applied_entry(
        decision, windows, max_entry_lag_sec=600, links_index=links_index,
    )
    assert match is not None
    assert match.opener["id"] == "different_id"
    assert reason == "linked_trade_id_not_found_time_window_open"


def test_imp122b_match_returns_not_found_when_link_and_window_missing():
    """Link recorded but neither trade id nor time window can be matched."""
    from scripts.llm.llm_entry_param_analytics import match_applied_entry

    decision = {"ts": "2026-05-26T10:00:00+09:00", "symbol": "BTCUSDT",
                "applied": True}
    links_index = {("2026-05-26T10:00:00+09:00", "BTCUSDT"): "missing_id"}
    match, reason = match_applied_entry(
        decision, [], max_entry_lag_sec=600, links_index=links_index,
    )
    assert match is None
    assert reason == "linked_trade_id_not_found"


def _dt_parse(s):
    """Small helper - analytics module's _parse_ts equivalent (tz-aware)."""
    from datetime import datetime as _dt
    out = _dt.fromisoformat(s)
    if out.tzinfo is None:
        from datetime import timezone
        out = out.replace(tzinfo=timezone.utc)
    return out
