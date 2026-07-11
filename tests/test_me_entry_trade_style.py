"""M-E (Wave3, 2026-07-12): 승격 진입 태그 보존(entry_trade_style) pin 테스트.

문제(§3-J latent): promote_to_swing 이 trade_style 을 SWING 으로 in-place 덮어써 진입 태그
(SCALP) 소실 → 10_learn by_style cohort·reconstructor 귀속이 "SWING 진입"으로 오귀속.

수정: Position.entry_trade_style 필드 — __post_init__ 에서 trade_style 로 초기화(진입 시점 캡처),
승격 후에도 불변(멱등). 디스크 직렬화 왕복 + 구 포지션 폴백(KeyError 금지) 검증.
읽기 소비(재귀속)는 Wave4 learn — 본 슬라이스는 생산·영속만.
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
    TradeStyle,
)
from engine.execute.execution.paper_broker import PaperBroker
from trade.manage.style_manager import StyleManager


# ── Position 필드 초기화 (진입 시점 캡처) ─────────────────────────────────────

def test_new_position_initializes_entry_trade_style_from_trade_style():
    """신규 포지션 생성 시 entry_trade_style = trade_style (진입 시점 캡처)."""
    for style in ("scalp", "day", "swing"):
        pos = Position(
            symbol="BTCUSDT", quantity=0.1, entry_price=65000.0, leverage=5,
            side=PositionSide.LONG, stop_loss=64000.0, trade_style=style,
        )
        assert pos.entry_trade_style == TradeStyle(style)
        assert pos.trade_style == TradeStyle(style)


def test_entry_trade_style_str_coerced_to_enum():
    """디스크 복원 시 str 로 들어와도 __post_init__ 가 enum 정규화."""
    pos = Position(
        symbol="BTCUSDT", quantity=0.1, entry_price=65000.0, leverage=5,
        side=PositionSide.LONG, stop_loss=64000.0, trade_style="swing",
        entry_trade_style="scalp",
    )
    assert pos.entry_trade_style == TradeStyle.SCALP
    assert pos.trade_style == TradeStyle.SWING


def test_old_position_none_falls_back_to_trade_style():
    """구 포지션(entry_trade_style 키 없음 → None) → trade_style 폴백(KeyError 금지)."""
    pos = Position(
        symbol="BTCUSDT", quantity=0.1, entry_price=65000.0, leverage=5,
        side=PositionSide.SHORT, stop_loss=66000.0, trade_style="swing",
        entry_trade_style=None,
    )
    assert pos.entry_trade_style == TradeStyle.SWING  # 폴백(진입 태그 미복원 = 하위호환)


# ── 승격 시 진입 태그 보존 + 멱등 ─────────────────────────────────────────────

def _settings(tmp_path=None) -> Settings:
    kw = dict(
        scalp_to_swing_min_profit_pct=1.5,
        swing_pyramid_max_legs=2,
        swing_pyramid_profit_pct=1.0,
    )
    if tmp_path is not None:
        kw.update(
            paper_order_log=tmp_path / "orders.jsonl",
            paper_positions_path=tmp_path / "positions_paper.json",
            slippage_bps=0.0,
            fee_rate=0.0,
        )
    return Settings(**kw).validate()


def _scalp_long(entry=65000.0, sl=64000.0) -> Position:
    return Position(
        symbol="BTCUSDT", quantity=0.1, entry_price=entry, leverage=5,
        side=PositionSide.LONG, stop_loss=sl, take_profit_1=66000.0,
        take_profit_2=67000.0, trade_style="scalp", initial_quantity=0.1,
    )


def test_promote_preserves_scalp_entry_tag():
    """SCALP→SWING 승격: trade_style=SWING 로 바뀌어도 entry_trade_style=SCALP 불변."""
    mgr = StyleManager(_settings())
    pos = _scalp_long()
    assert pos.entry_trade_style == TradeStyle.SCALP
    ok = mgr.promote_to_swing(pos, 65000.0 * 1.02)
    assert ok is True
    assert pos.trade_style == TradeStyle.SWING       # 보유 스타일 = 승격 반영(거동 불변)
    assert pos.entry_trade_style == TradeStyle.SCALP  # 진입 태그 = 보존(오귀속 제거)


def test_promote_idempotent_does_not_overwrite_existing_entry_tag(monkeypatch):
    """멱등: entry_trade_style 이미 값 있으면 승격이 덮어쓰지 않는다(최초 1회만)."""
    mgr = StyleManager(_settings())
    pos = _scalp_long()
    # 진입 태그를 DAY 로 강제(예: DAY 진입→승격 경로) 후 승격 — SCALP/SWING 로 덮이면 안 됨.
    pos.entry_trade_style = TradeStyle.DAY
    ok = mgr.promote_to_swing(pos, 65000.0 * 1.02)
    assert ok is True
    assert pos.trade_style == TradeStyle.SWING
    assert pos.entry_trade_style == TradeStyle.DAY  # 불변(멱등)


def test_promote_fills_entry_tag_when_none(monkeypatch):
    """fail-safe: entry_trade_style 이 None 인 채 승격되면 현 trade_style 로 보존(구 디스크 대비)."""
    mgr = StyleManager(_settings())
    pos = _scalp_long()
    # __post_init__ 우회를 흉내 — 필드를 None 으로 강제(구 in-flight 포지션이 None 인 극단).
    pos.entry_trade_style = None
    ok = mgr.promote_to_swing(pos, 65000.0 * 1.02)
    assert ok is True
    assert pos.trade_style == TradeStyle.SWING
    assert pos.entry_trade_style == TradeStyle.SCALP  # 덮어쓰기 직전 trade_style(SCALP) 로 보존


# ── 디스크 직렬화 왕복 (paper broker) ─────────────────────────────────────────

@pytest.fixture()
def _paper_persist(monkeypatch):
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "1")


def test_paper_broker_roundtrip_preserves_entry_tag(tmp_path, _paper_persist):
    """개시 SCALP → 승격(trade_style=SWING) → save → reload: entry_trade_style=SCALP 왕복 보존."""
    settings = _settings(tmp_path)
    broker = PaperBroker(settings)
    res = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10,
            stop_loss=64000.0, trade_style="scalp",
        ),
        market_price=65000.0,
    )
    assert res.status == OrderStatus.FILLED
    pos = broker._positions["BTCUSDT"]
    assert pos.entry_trade_style == TradeStyle.SCALP
    # 승격 상태 시뮬(in-place 덮어쓰기 = promote 거동): 보유=SWING, 진입 태그=SCALP 유지.
    pos.trade_style = TradeStyle.SWING
    broker._save_positions_to_disk()

    disk = json.loads(settings.paper_positions_path.read_text(encoding="utf-8"))
    assert disk["positions"]["BTCUSDT"]["entry_trade_style"] == "scalp"
    assert disk["positions"]["BTCUSDT"]["trade_style"] == "swing"

    broker2 = PaperBroker(settings)  # __init__ 가 disk 복원
    pos2 = broker2._positions["BTCUSDT"]
    assert pos2.trade_style == TradeStyle.SWING
    assert pos2.entry_trade_style == TradeStyle.SCALP  # 재시작 후에도 진입 태그 보존


def test_deserialize_old_disk_dict_falls_back(tmp_path):
    """구 디스크 dict(entry_trade_style 키 없음) → deserialize 폴백(KeyError 금지, trade_style)."""
    d = {
        "symbol": "ETHUSDT", "quantity": 1.0, "entry_price": 3000.0, "leverage": 5,
        "side": "long", "stop_loss": 2900.0, "trade_style": "swing",
        # entry_trade_style 키 없음(구 스키마)
    }
    pos = PaperBroker._deserialize_position(d)
    assert pos.trade_style == TradeStyle.SWING
    assert pos.entry_trade_style == TradeStyle.SWING  # 폴백(진입 태그 미복원, 하위호환)


def test_deserialize_new_disk_dict_restores_entry_tag():
    """신 디스크 dict(entry_trade_style="scalp", trade_style="swing") → 진입 태그 복원."""
    d = {
        "symbol": "ETHUSDT", "quantity": 1.0, "entry_price": 3000.0, "leverage": 5,
        "side": "long", "stop_loss": 2900.0, "trade_style": "swing",
        "entry_trade_style": "scalp",
    }
    pos = PaperBroker._deserialize_position(d)
    assert pos.trade_style == TradeStyle.SWING
    assert pos.entry_trade_style == TradeStyle.SCALP  # 진입 SCALP ≠ 보유 SWING 분리 귀속


# ── trade_logger exit 레코드 스탬프 (신규 키·하위호환) ────────────────────────

def test_trade_logger_stamps_entry_trade_style_on_exit(tmp_path, monkeypatch):
    """exit close 레코드에 entry_trade_style 신규 키 스탬프(trade_style 대체 아님)."""
    from engine.learn.review import trade_logger as tl
    _log = str(tmp_path / "trade_log.json")  # _LOG_PATH 는 str(_LOG_PATH + ".tmp" 연산)
    monkeypatch.setattr(tl, "_LOG_PATH", _log, raising=False)

    # opener (SCALP 진입)
    tl.log_trade(
        symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=65000.0,
        signal="eng", mode="paper", trade_style="scalp",
    )
    # closer (승격 후 청산 — 보유=SWING, 진입 태그=SCALP 별도 스탬프)
    tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=66000.0,
        signal="eng", mode="paper", exit_reason="FULL_CLOSE",
        trade_style="swing", entry_trade_style="scalp",
    )
    rows = json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))
    closer = [r for r in rows if r["side"] == "SELL"][-1]
    assert closer["trade_style"] == "swing"          # 보유 스타일(기존 키 무변경)
    assert closer["entry_trade_style"] == "scalp"     # 진입 태그(신규 키)


def test_trade_logger_backward_compat_no_entry_style(tmp_path, monkeypatch):
    """entry_trade_style 미전달 시 신규 키 미스탬프(하위호환 — 기존 레코드 형태 불변)."""
    from engine.learn.review import trade_logger as tl
    _log = str(tmp_path / "trade_log.json")
    monkeypatch.setattr(tl, "_LOG_PATH", _log, raising=False)

    tl.log_trade(
        symbol="BTCUSDT", side="SELL", direction="LONG", qty=1.0, price=66000.0,
        signal="eng", mode="paper", exit_reason="FULL_CLOSE", trade_style="scalp",
    )
    rows = json.loads((tmp_path / "trade_log.json").read_text(encoding="utf-8"))
    assert "entry_trade_style" not in rows[-1]
