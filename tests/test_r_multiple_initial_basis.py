"""Step0 (2026-05-30) — R-multiple 초기 기준 불변 검증.

감사 발견: merge_addon_entry / BE 이동이 opener.stop_loss·price 를 덮어써, R 이
변형된 SL(risk≈0) 기준으로 폭발(SOL R=+1.88). 수정: 개시 시 initial_entry_price·
initial_stop_loss 불변 기록 → R 은 그것만 사용. 구 레코드는 price·stop_loss fallback.
"""
from __future__ import annotations

from engine.learn.review.trade_logger import TradeLogger, _compute_r_multiple


def test_r_uses_initial_not_mutated_sl():
    """addon/BE 로 SL 이 99.9 로 바뀌어도 R 은 초기 SL(95) 기준."""
    opener = {
        "direction": "LONG", "price": 100.05, "stop_loss": 99.9,   # mutated by addon/BE
        "initial_entry_price": 100.0, "initial_stop_loss": 95.0,    # immutable basis
    }
    closer = {"direction": "LONG", "price": 110.0}
    r = _compute_r_multiple(opener, closer)
    assert r == (110.0 - 100.0) / abs(100.0 - 95.0)  # = 2.0


def test_r_falls_back_for_legacy_records():
    """initial_* 없는 구 레코드 → price·stop_loss fallback (기존 동작 보존)."""
    opener = {"direction": "LONG", "price": 100.0, "stop_loss": 95.0}
    closer = {"direction": "LONG", "price": 110.0}
    assert _compute_r_multiple(opener, closer) == 2.0


def test_r_short_initial_basis():
    opener = {
        "direction": "SHORT", "price": 99.95, "stop_loss": 100.05,
        "initial_entry_price": 100.0, "initial_stop_loss": 105.0,
    }
    closer = {"direction": "SHORT", "price": 90.0}
    r = _compute_r_multiple(opener, closer)
    assert r == (100.0 - 90.0) / abs(105.0 - 100.0)  # = 2.0


def test_addon_does_not_corrupt_r(tmp_path):
    """통합: open→addon(SL 덮어씀)→close. R 이 초기 SL 기준으로 정상(폭발 X)."""
    tl = TradeLogger(log_path=tmp_path / "tl.json")
    tl.log_trade("BTCUSDT", "BUY", "LONG", qty=1.0, price=100.0,
                 stop_loss=95.0, signal="TrendPullback", note="open")
    # 추매: SL 을 99.0 으로 끌어올림(BE 유사) — 기존 버그라면 R 폭발 유발
    tl.merge_addon_entry(symbol="BTCUSDT", direction="LONG",
                         added_qty=1.0, added_price=102.0, stop_loss=99.0)
    tl.log_trade("BTCUSDT", "SELL", "LONG", qty=2.0, price=110.0,
                 signal="TrendPullback", note="full_close")
    closers = [t for t in tl.get_trades("BTCUSDT") if t.get("r_multiple") is not None]
    assert closers, "closer 에 r_multiple 이 기록돼야 함"
    r = closers[-1]["r_multiple"]
    # 초기 entry 100 / 초기 SL 95 → risk 5. exit 110 → R = 2.0 (폭발 아님)
    assert 1.5 < r < 2.5, f"R 이 초기기준(≈2.0)이어야 하는데 {r} (오염 의심)"


def test_initial_fields_recorded_on_open(tmp_path):
    tl = TradeLogger(log_path=tmp_path / "tl.json")
    tl.log_trade("ETHUSDT", "BUY", "LONG", qty=1.0, price=2000.0,
                 stop_loss=1950.0, note="open")
    opener = tl.get_trades("ETHUSDT")[0]
    assert opener["initial_entry_price"] == 2000.0
    assert opener["initial_stop_loss"] == 1950.0


def test_addon_preserves_initial_fields(tmp_path):
    tl = TradeLogger(log_path=tmp_path / "tl.json")
    tl.log_trade("ETHUSDT", "BUY", "LONG", qty=1.0, price=2000.0,
                 stop_loss=1950.0, note="open")
    tl.merge_addon_entry(symbol="ETHUSDT", direction="LONG",
                         added_qty=1.0, added_price=2040.0, stop_loss=1990.0)
    opener = tl.get_trades("ETHUSDT")[0]
    # price·stop_loss 는 갱신되나 initial_* 는 불변
    assert opener["initial_entry_price"] == 2000.0
    assert opener["initial_stop_loss"] == 1950.0
    assert opener["stop_loss"] == 1990.0  # mutated (정상)
