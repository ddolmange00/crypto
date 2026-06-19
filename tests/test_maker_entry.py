"""IMP-223A′: maker 진입 순수 함수(가격산정 + post-only crossing 가드) 검증.

핵심 안전 불변식: BUY price < best_ask, SELL price > best_bid (즉시체결=maker 위반 금지).
"""
from __future__ import annotations

import pytest

from engine.execute.execution.base import OrderSide
from engine.execute.execution.maker_entry import (
    compute_maker_entry_price,
    maker_counterfactual_snapshot,
    maker_entry_enabled,
    maker_entry_engine_enabled,
)


def test_buy_at_best_bid_below_ask():
    q = compute_maker_entry_price(OrderSide.BUY, 99.98, 100.02, 0.01)
    assert q.valid and q.price == pytest.approx(99.98)
    assert q.price < 100.02  # post-only 불변식


def test_sell_at_best_ask_above_bid():
    q = compute_maker_entry_price(OrderSide.SELL, 99.98, 100.02, 0.01)
    assert q.valid and q.price == pytest.approx(100.02)
    assert q.price > 99.98


def test_buy_offset_pushes_lower_still_valid():
    q = compute_maker_entry_price(OrderSide.BUY, 100.00, 100.05, 0.01, offset_ticks=2)
    assert q.valid and q.price == pytest.approx(99.98)  # 100.00 - 2*0.01
    assert q.price < 100.05


def test_sell_offset_pushes_higher_still_valid():
    q = compute_maker_entry_price(OrderSide.SELL, 100.00, 100.05, 0.01, offset_ticks=3)
    assert q.valid and q.price == pytest.approx(100.08)  # 100.05 + 3*0.01
    assert q.price > 100.00


def test_crossed_book_invalid():
    q = compute_maker_entry_price(OrderSide.BUY, 100.05, 100.00, 0.01)  # bid>ask
    assert not q.valid and q.reason == "crossed_or_locked_book"


def test_locked_book_invalid():
    q = compute_maker_entry_price(OrderSide.BUY, 100.00, 100.00, 0.01)  # bid==ask
    assert not q.valid


def test_invalid_inputs():
    assert not compute_maker_entry_price(OrderSide.BUY, 0.0, 100.0, 0.01).valid
    assert not compute_maker_entry_price(OrderSide.SELL, 100.0, 101.0, 0.0).valid  # tick 0


def test_buy_never_crosses_ask_tight_book():
    # 1-tick spread: bid 100.00 ask 100.01 → BUY floor(100.00)=100.00 < ask ok
    q = compute_maker_entry_price(OrderSide.BUY, 100.00, 100.01, 0.01)
    assert q.valid and q.price < 100.01


def test_sell_never_crosses_bid_tight_book():
    q = compute_maker_entry_price(OrderSide.SELL, 100.00, 100.01, 0.01)
    assert q.valid and q.price > 100.00


def test_engine_flag_off_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_MAKER_ENTRY_ENABLED", raising=False)
    assert maker_entry_enabled() is False
    assert maker_entry_engine_enabled("Scalp3m") is False  # 전역 OFF


def test_engine_flag_per_engine(monkeypatch):
    monkeypatch.setenv("CRYPTO_MAKER_ENTRY_ENABLED", "1")
    assert maker_entry_engine_enabled("Scalp3m") is True       # 기본 셋
    assert maker_entry_engine_enabled("LongShortRatioExtreme") is False  # 흑자 보류
    assert maker_entry_engine_enabled("Breakdown") is False    # momentum 보류


def test_engine_flag_csv_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_MAKER_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAKER_ENTRY_ENGINES", "Day15m")
    assert maker_entry_engine_enabled("Day15m") is True
    assert maker_entry_engine_enabled("Scalp3m") is False      # override 로 제외됨


def test_non_finite_inputs_rejected():
    """Codex S2: NaN/inf 호가·tick → invalid(라이브에 NaN 가격 유입 차단)."""
    nan = float("nan"); inf = float("inf")
    assert compute_maker_entry_price(OrderSide.BUY, nan, 100.02, 0.01).valid is False
    assert compute_maker_entry_price(OrderSide.SELL, 99.98, inf, 0.01).valid is False
    assert compute_maker_entry_price(OrderSide.BUY, 100.0, 100.02, nan).valid is False


def test_counterfactual_snapshot_sides():
    s = maker_counterfactual_snapshot(OrderSide.BUY, 99.98, 100.02)
    assert s["hypothetical_taker_entry"] == pytest.approx(100.02)  # BUY taker = ask
    assert s["mid_at_signal"] == pytest.approx(100.0)
    s2 = maker_counterfactual_snapshot(OrderSide.SELL, 99.98, 100.02)
    assert s2["hypothetical_taker_entry"] == pytest.approx(99.98)  # SELL taker = bid
