"""E5-잔여 (Wave3, 2026-07-12): 진입 시점 score(entry_score) close-record 영속 pin 테스트.

문제(E5 실측, S2): gate_score/entry_score 가 어떤 로그에도 영속되지 않아 향후 calibrate
재측정 데이터 자체가 부재. Position.entry_score 는 broker 왕복에만 보존되고 opener/close
trade_log 레코드로는 버려짐(opener write 가 값을 버림).

수정: opener·close 레코드에 entry_score 신규 키 append-only 스탬프 — trade_logger(모듈+클래스)·
exit_accounting·position_monitor·action_executor·event_reduce·reverse-exit·executor(opener).
읽기 소비(calibrate 재측정)는 Wave4 몫 — 본 슬라이스는 생산·영속만(지금부터 축적).

pin: (1) broker 직렬화 왕복이 entry_score 보존 (2) opener/close 레코드에 키 존재
(3) 구 레코드 하위호환(키 부재/미전달 → 스탬프 안 됨, 0 은 명시 기록).
"""
from __future__ import annotations

import json

import pytest

from config.settings import Settings
from engine.execute.execution.base import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    Position,
    PositionSide,
)
from engine.execute.execution.paper_broker import PaperBroker


def _settings(tmp_path=None) -> Settings:
    kw: dict = {}
    if tmp_path is not None:
        kw.update(
            paper_order_log=tmp_path / "orders.jsonl",
            paper_positions_path=tmp_path / "positions_paper.json",
            slippage_bps=0.0,
            fee_rate=0.0,
        )
    return Settings(**kw).validate()


# ── broker 직렬화 왕복 (entry_score 이미 왕복 배선 — 회귀 pin) ─────────────────

@pytest.fixture()
def _paper_persist(monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")


def test_paper_broker_roundtrip_preserves_entry_score(tmp_path, _paper_persist):
    """OrderRequest.entry_score → Position.entry_score → save → reload 왕복 보존."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10,
            stop_loss=64000.0, trade_style="scalp", entry_score=72,
        ),
        market_price=65000.0,
    )
    assert res.status == OrderStatus.FILLED
    assert broker._positions["BTCUSDT"].entry_score == 72
    broker._save_positions_to_disk()

    disk = json.loads(settings.paper_positions_path.read_text(encoding="utf-8"))
    assert disk["positions"]["BTCUSDT"]["entry_score"] == 72

    broker2 = PaperBroker(settings)  # __init__ 가 disk 복원
    assert broker2._positions["BTCUSDT"].entry_score == 72  # 재시작 후에도 진입 score 보존


def test_deserialize_old_disk_dict_defaults_entry_score_zero(tmp_path):
    """구 디스크 dict(entry_score 키 없음) → deserialize 폴백(KeyError 금지, 0)."""
    d = {
        "symbol": "ETHUSDT", "quantity": 1.0, "entry_price": 3000.0, "leverage": 5,
        "side": "long", "stop_loss": 2900.0, "trade_style": "swing",
        # entry_score 키 없음(구 스키마)
    }
    pos = PaperBroker._deserialize_position(d)
    assert pos.entry_score == 0  # 폴백(진입 score 미복원, 하위호환)


def test_deserialize_new_disk_dict_restores_entry_score():
    """신 디스크 dict(entry_score=88) → 진입 score 복원."""
    d = {
        "symbol": "ETHUSDT", "quantity": 1.0, "entry_price": 3000.0, "leverage": 5,
        "side": "long", "stop_loss": 2900.0, "trade_style": "swing",
        "entry_score": 88,
    }
    pos = PaperBroker._deserialize_position(d)
    assert pos.entry_score == 88


# ── trade_logger opener/close 레코드 스탬프 (신규 키·하위호환) ────────────────

def test_trade_logger_stamps_entry_score_on_opener_and_close(tmp_path, monkeypatch):
    """opener·close 레코드 둘 다 entry_score 신규 키 스탬프."""
    from engine.learn.review import trade_logger as tl
    _log = str(tmp_path / "trade_log.json")
    monkeypatch.setattr(tl, "_LOG_PATH", _log, raising=False)

    # opener (진입 score=72)
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=65000.0,
        signal="eng", mode="paper", trade_style="scalp", entry_score=72,
    )
    # closer (청산 — 진입 score 는 진입 시점 값 그대로)
    tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=66000.0,
        signal="eng", mode="paper", exit_reason="FULL_CLOSE",
        trade_style="scalp", entry_score=72,
    )
    rows = json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))
    opener = [r for r in rows if r["side"] == "BUY"][-1]
    closer = [r for r in rows if r["side"] == "SELL"][-1]
    assert opener["entry_score"] == 72  # opener write 가 더는 값을 버리지 않음
    assert closer["entry_score"] == 72  # close 레코드 calibrate 재측정 데이터


def test_trade_logger_stamps_zero_entry_score(tmp_path, monkeypatch):
    """entry_score=0(미채점/레거시 복원)도 유효 데이터 → 명시 기록(키 부재 ≠ 0)."""
    from engine.learn.review import trade_logger as tl
    _log = str(tmp_path / "trade_log.json")
    monkeypatch.setattr(tl, "_LOG_PATH", _log, raising=False)

    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=65000.0,
        signal="eng", mode="paper", trade_style="scalp", entry_score=0,
    )
    rows = json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))
    assert rows[-1]["entry_score"] == 0  # 0 은 스탬프(0=미채점도 데이터)


def test_trade_logger_backward_compat_no_entry_score(tmp_path, monkeypatch):
    """entry_score 미전달(None) 시 신규 키 미스탬프(하위호환 — 기존 레코드 형태 불변)."""
    from engine.learn.review import trade_logger as tl
    _log = str(tmp_path / "trade_log.json")
    monkeypatch.setattr(tl, "_LOG_PATH", _log, raising=False)

    tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=66000.0,
        signal="eng", mode="paper", exit_reason="FULL_CLOSE", trade_style="scalp",
    )
    rows = json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))
    assert "entry_score" not in rows[-1]


# ── TradeLogger 클래스 메서드도 동일 스탬프 (두 번째 write 경로) ──────────────

def test_tradelogger_class_method_stamps_entry_score(tmp_path):
    """TradeLogger.log_trade(클래스 메서드)도 entry_score 스탬프(모듈 함수와 동일 경로 커버)."""
    from engine.learn.review.trade_logger import TradeLogger
    logger = TradeLogger(log_path=tmp_path / "trade_log.json")
    logger.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=66000.0,
        signal="eng", mode="paper", exit_reason="FULL_CLOSE",
        trade_style="swing", entry_score=55,
    )
    rows = json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))
    assert rows[-1]["entry_score"] == 55
