"""trade_logger._compute_r_multiple 단위 테스트 (R배수 파생필드 산식).

(L-C 2026-07-12: get_pnl_r_history_by_signal 스택은 E6 단일-Kelly 재설계로 orphan → via-negativa
삭제. r_history 경유 dead 검증 3클래스 제거, R 산식 자체 검증만 잔존. partial+full 병합은
test_position_reconstructor.test_partial_plus_final_single_position 가 SSOT 레벨서 커버.)
"""
from __future__ import annotations

from trade.learn.trade_logger import _compute_r_multiple


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _make_opener(
    trade_id: str,
    symbol: str = "BTCUSDT",
    direction: str = "LONG",
    price: float = 100.0,
    stop_loss: float = 97.0,
    signal: str = "TrendPullback",
    pair_id: str = "closed",  # reconstructor CLOSED 판정(비None). 매칭은 closer.pair_id==opener.id.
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
        # reconstructor R 은 초기기준 — 현실 trade_log open 레코드처럼 보존.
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
