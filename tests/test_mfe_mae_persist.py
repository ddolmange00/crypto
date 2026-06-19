"""IMP-303: MFE/MAE 디스크 영속 + 재시작(새 인스턴스) 복원 검증.

구버그: _open_positions in-memory만 → 재시작 가로지른 포지션 MFE/MAE 0 리셋 →
trade_log mfe/mae 오염(P4 counterfactual·학습 왜곡). 수정: open_excursions.json 영속+복원.
"""
from __future__ import annotations

import json
from pathlib import Path

from engine.learn.review.trade_logger import TradeLogger


def _logger(tmp_path):
    return TradeLogger(log_path=tmp_path / "trade_log.json")


def test_mfe_mae_persist_and_rehydrate(tmp_path):
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    # 가격 등락 → MFE +5%, MAE -3%
    tl.update_position_price("BTCUSDT", 105.0, "long")
    tl.update_position_price("BTCUSDT", 97.0, "long")
    snap = tl.get_open_position_excursions("BTCUSDT")
    assert snap["mfe_pct"] == 5.0 and snap["mae_pct"] == -3.0
    # 디스크 영속 확인
    exc_path = tmp_path / "open_excursions.json"
    assert exc_path.exists()
    saved = json.loads(exc_path.read_text())
    assert saved["BTCUSDT"]["mfe_pct"] == 5.0

    # === 재시작 시뮬: 새 인스턴스 (같은 경로) → 복원 ===
    tl2 = _logger(tmp_path)
    snap2 = tl2.get_open_position_excursions("BTCUSDT")
    assert snap2 is not None
    assert snap2["mfe_pct"] == 5.0 and snap2["mae_pct"] == -3.0  # 0 리셋 아님

    # 복원 후 계속 누적 — 새 극값 -6%
    tl2.update_position_price("BTCUSDT", 94.0, "long")
    assert tl2.get_open_position_excursions("BTCUSDT")["mae_pct"] == -6.0


def test_close_removes_from_persisted(tmp_path):
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    tl.update_position_price("BTCUSDT", 105.0, "long")
    # full close
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=104.0,
                 note="full_close")
    saved = json.loads((tmp_path / "open_excursions.json").read_text())
    assert "BTCUSDT" not in saved  # 청산 시 제거
    # 새 인스턴스도 미보유
    assert _logger(tmp_path).get_open_position_excursions("BTCUSDT") is None


def test_partial_close_keeps_tracking(tmp_path):
    tl = _logger(tmp_path)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0)
    tl.update_position_price("BTCUSDT", 110.0, "long")  # MFE 10
    tl.log_trade(symbol="BTCUSDT", side="SELL", direction="LONG", qty=0.5, price=110.0,
                 note="partial_close")
    # partial 후에도 추적 유지 (MFE 보존)
    snap = tl.get_open_position_excursions("BTCUSDT")
    assert snap is not None and snap["mfe_pct"] == 10.0


def test_load_failsoft_on_corrupt(tmp_path):
    (tmp_path / "open_excursions.json").write_text("{bad json", encoding="utf-8")
    tl = _logger(tmp_path)  # 손상 파일 → fail-soft 빈 dict, 예외 없음
    assert tl.get_open_position_excursions("BTCUSDT") is None
