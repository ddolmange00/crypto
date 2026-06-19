"""IMP-051: trade_logger → Kelly 피드백 루프 단위 테스트."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import List

import pytest

from engine.learn.review.trade_logger import (
    TradeLogger,
    _compute_r_multiple,
    get_pnl_r_history_by_signal,
)


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _make_opener(
    trade_id: str,
    symbol: str = "BTCUSDT",
    direction: str = "LONG",
    price: float = 100.0,
    stop_loss: float = 97.0,
    signal: str = "TrendPullback",
    pair_id: str = "closed",  # IMP-304: reconstructor CLOSED 판정(비None). 매칭은 closer.pair_id==opener.id.
) -> dict:
    return {
        "id": trade_id,
        "ts": "2026-01-01T12:00:00+00:00",
        "symbol": symbol,
        "side": "BUY" if direction == "LONG" else "SELL",
        "direction": direction,
        "qty": 1.0,
        "price": price,
        "stop_loss": stop_loss,
        # IMP-304: reconstructor R 은 초기기준 — 현실 trade_log open 레코드처럼 보존.
        "initial_entry_price": price,
        "initial_stop_loss": stop_loss,
        "signal": signal,
        "mode": "paper",
        "note": "",
        "pair_id": pair_id,
    }


def _make_closer(
    trade_id: str,
    pair_id: str,
    symbol: str = "BTCUSDT",
    direction: str = "LONG",
    price: float = 103.0,
) -> dict:
    return {
        "id": trade_id,
        "ts": "2026-01-01T13:00:00+00:00",
        "symbol": symbol,
        "side": "SELL" if direction == "LONG" else "BUY",
        "direction": direction,
        "qty": 1.0,
        "price": price,
        "signal": "",
        "mode": "paper",
        "note": "",
        "pair_id": pair_id,
    }


# ── _compute_r_multiple ───────────────────────────────────────────────────────

class TestComputeRMultiple:

    def test_long_win_1r(self):
        """진입=100, SL=97, 청산=103 → +1R."""
        opener = _make_opener("a1", price=100.0, stop_loss=97.0, direction="LONG")
        closer = _make_closer("b1", "a1", price=103.0, direction="LONG")
        r = _compute_r_multiple(opener, closer)
        assert r is not None
        assert abs(r - 1.0) < 1e-9

    def test_long_loss_half_r(self):
        """진입=100, SL=97, 청산=98.5 → -0.5R."""
        opener = _make_opener("a2", price=100.0, stop_loss=97.0, direction="LONG")
        closer = _make_closer("b2", "a2", price=98.5, direction="LONG")
        r = _compute_r_multiple(opener, closer)
        assert r is not None
        assert abs(r - (-0.5)) < 1e-9

    def test_short_win_1r(self):
        """SHORT: 진입=100, SL=103, 청산=97 → +1R."""
        opener = _make_opener("a3", price=100.0, stop_loss=103.0, direction="SHORT")
        closer = _make_closer("b3", "a3", price=97.0, direction="SHORT")
        r = _compute_r_multiple(opener, closer)
        assert r is not None
        assert abs(r - 1.0) < 1e-9

    def test_short_loss(self):
        """SHORT: 진입=100, SL=103, 청산=101 → -1/3R ≈ -0.333."""
        opener = _make_opener("a4", price=100.0, stop_loss=103.0, direction="SHORT")
        closer = _make_closer("b4", "a4", price=101.0, direction="SHORT")
        r = _compute_r_multiple(opener, closer)
        assert r is not None
        assert abs(r - (-1.0 / 3.0)) < 1e-6

    def test_no_stop_loss_returns_none(self):
        """stop_loss 없으면 None."""
        opener = _make_opener("a5", stop_loss=None)
        opener["stop_loss"] = None
        closer = _make_closer("b5", "a5", price=103.0)
        r = _compute_r_multiple(opener, closer)
        assert r is None

    def test_zero_risk_returns_none(self):
        """stop_loss == entry_price → 위험 0 → None."""
        opener = _make_opener("a6", price=100.0, stop_loss=100.0)
        closer = _make_closer("b6", "a6", price=103.0)
        r = _compute_r_multiple(opener, closer)
        assert r is None


# ── get_pnl_r_history_by_signal (모듈 레벨) ───────────────────────────────────

class TestGetPnlRHistoryBySignal:

    def _write_trades(self, tmpdir: Path, trades: list) -> None:
        """임시 trade_log.json 작성."""
        from engine.learn.review import trade_logger as tl_module
        self._orig_path = tl_module._LOG_PATH
        log_path = str(tmpdir / "trade_log.json")
        (tmpdir / "data").mkdir(exist_ok=True)
        # 모듈 레벨 _LOG_PATH 패치
        tl_module._LOG_PATH = str(tmpdir / "data" / "trade_log.json")
        os.makedirs(str(tmpdir / "data"), exist_ok=True)
        with open(tl_module._LOG_PATH, "w") as f:
            json.dump(trades, f)

    def _restore(self) -> None:
        from engine.learn.review import trade_logger as tl_module
        tl_module._LOG_PATH = self._orig_path

    def test_returns_r_list_for_matching_signal(self, tmp_path):
        trades = [
            _make_opener("o1", price=100.0, stop_loss=97.0, signal="TrendPullback"),
            _make_closer("c1", "o1", price=103.0),
            _make_opener("o2", price=100.0, stop_loss=97.0, signal="TrendPullback"),
            _make_closer("c2", "o2", price=98.5),  # loss
        ]
        self._write_trades(tmp_path, trades)
        try:
            r_list = get_pnl_r_history_by_signal("TrendPullback")
            assert len(r_list) == 2
            assert r_list[0] > 0  # win
            assert r_list[1] < 0  # loss
        finally:
            self._restore()

    def test_filters_out_other_signals(self, tmp_path):
        trades = [
            _make_opener("o1", price=100.0, stop_loss=97.0, signal="TrendPullback"),
            _make_closer("c1", "o1", price=103.0),
            _make_opener("o2", price=100.0, stop_loss=97.0, signal="ElliottWave"),
            _make_closer("c2", "o2", price=105.0),
        ]
        self._write_trades(tmp_path, trades)
        try:
            r_list = get_pnl_r_history_by_signal("TrendPullback")
            assert len(r_list) == 1
        finally:
            self._restore()

    def test_limit_applied(self, tmp_path):
        trades = []
        for i in range(10):
            trades.append(_make_opener(f"o{i}", price=100.0, stop_loss=97.0, signal="TP"))
            trades[-1]["ts"] = f"2026-01-{i+1:02d}T12:00:00+00:00"
            trades.append(_make_closer(f"c{i}", f"o{i}", price=103.0))
            trades[-1]["ts"] = f"2026-01-{i+1:02d}T13:00:00+00:00"
        self._write_trades(tmp_path, trades)
        try:
            r_list = get_pnl_r_history_by_signal("TP", limit=5)
            assert len(r_list) == 5
        finally:
            self._restore()

    def test_empty_log_returns_empty(self, tmp_path):
        self._write_trades(tmp_path, [])
        try:
            r_list = get_pnl_r_history_by_signal("TrendPullback")
            assert r_list == []
        finally:
            self._restore()

    def test_no_stop_loss_trades_excluded(self, tmp_path):
        """stop_loss 없는 트레이드는 R 계산 불가 → 결과에서 제외."""
        opener = _make_opener("o1", price=100.0, stop_loss=97.0, signal="TP")
        opener.pop("stop_loss")            # no stop_loss
        opener.pop("initial_stop_loss")    # IMP-304: 초기 SL 도 없어야 진짜 "SL 없음"(R 불가)
        closer = _make_closer("c1", "o1", price=103.0)
        self._write_trades(tmp_path, [opener, closer])
        try:
            r_list = get_pnl_r_history_by_signal("TP")
            assert r_list == []
        finally:
            self._restore()


# ── TradeLogger 인스턴스 메서드 ──────────────────────────────────────────────

class TestTradeLoggerInstance:

    def test_instance_method_returns_r_list(self, tmp_path):
        """TradeLogger.get_pnl_r_history_by_signal() 동작 검증."""
        log_path = str(tmp_path / "trade_log.json")
        trades = [
            _make_opener("o1", price=100.0, stop_loss=97.0, signal="TrendPullback"),
            _make_closer("c1", "o1", price=103.0),
        ]
        with open(log_path, "w") as f:
            json.dump(trades, f)

        tl = TradeLogger(log_path=log_path)
        r_list = tl.get_pnl_r_history_by_signal("TrendPullback")
        assert len(r_list) == 1
        assert abs(r_list[0] - 1.0) < 1e-9

    def test_instance_method_empty_when_no_match(self, tmp_path):
        log_path = str(tmp_path / "trade_log.json")
        trades = [
            _make_opener("o1", price=100.0, stop_loss=97.0, signal="OtherEngine"),
            _make_closer("c1", "o1", price=103.0),
        ]
        with open(log_path, "w") as f:
            json.dump(trades, f)

        tl = TradeLogger(log_path=log_path)
        r_list = tl.get_pnl_r_history_by_signal("TrendPullback")
        assert r_list == []


class TestPartialFullNoDoubleCount:
    """IMP-304: partial+full 청산 1포지션 = R 1샘플 (Kelly 이중계상 차단)."""

    def _write(self, tmp_path, trades):
        from engine.learn.review import trade_logger as tl
        self._orig = tl._LOG_PATH
        import os, json
        os.makedirs(str(tmp_path / "data"), exist_ok=True)
        tl._LOG_PATH = str(tmp_path / "data" / "trade_log.json")
        with open(tl._LOG_PATH, "w") as f:
            json.dump(trades, f)

    def _restore(self):
        from engine.learn.review import trade_logger as tl
        tl._LOG_PATH = self._orig

    def test_partial_plus_full_yields_single_r(self, tmp_path):
        # 1 포지션: qty 1.0 진입 → 0.5 partial(TP) → 0.5 full(SL). 구버그=R 2개, 수정=1개.
        opener = _make_opener("o1", price=100.0, stop_loss=97.0, signal="TP")
        opener["qty"] = 1.0
        partial = _make_closer("p1", "o1", price=106.0); partial["qty"] = 0.5
        partial["note"] = "partial_close"
        full = _make_closer("f1", "o1", price=98.5); full["qty"] = 0.5
        full["note"] = "full_close"
        self._write(tmp_path, [opener, partial, full])
        try:
            r_list = get_pnl_r_history_by_signal("TP")
            assert len(r_list) == 1   # 구버그였으면 2
        finally:
            self._restore()
