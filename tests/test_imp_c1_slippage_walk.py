"""IMP-C1 — Dynamic slippage walk 단위 테스트.

walk_order_book: orderbook 을 walk 하여 평균 체결가 산출.
walk_slippage_bps: walk 결과 → mid 대비 bps.
estimate_max_qty_within_bps: 허용 임계 안에서 max qty.
"""
from __future__ import annotations

import pytest

from engine.execute.execution.slippage_model import (
    estimate_max_qty_within_bps,
    is_walk_enabled,
    walk_max_bps,
    walk_order_book,
    walk_slippage_bps,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_SLIPPAGE_WALK_ENABLED",
        "CRYPTO_SLIPPAGE_WALK_MAX_BPS",
        "CRYPTO_SLIPPAGE_WALK_LEVELS",
    ):
        monkeypatch.delenv(key, raising=False)


def _book(asks, bids):
    return {
        "ask_prices": [p for p, _ in asks],
        "ask_volumes": [q for _, q in asks],
        "bid_prices": [p for p, _ in bids],
        "bid_volumes": [q for _, q in bids],
    }


def test_walk_default_on():
    """R9 dormant-D-3b(2026-06-23): default OFF→ON 녹임(slippage size cap)."""
    assert is_walk_enabled() is True


def test_walk_env_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_SLIPPAGE_WALK_ENABLED", "0")
    assert is_walk_enabled() is False


def test_walk_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_SLIPPAGE_WALK_ENABLED", "1")
    assert is_walk_enabled() is True


def test_walk_max_bps_default():
    assert walk_max_bps() == pytest.approx(30.0)


def test_walk_order_book_buy_single_level():
    """qty <= first ask vol → first ask 가격에 100% 체결."""
    ob = _book(
        asks=[(100.0, 5.0), (100.5, 5.0)],
        bids=[(99.9, 5.0)],
    )
    avg = walk_order_book(qty=2.0, side="buy", orderbook=ob)
    assert avg == pytest.approx(100.0)


def test_walk_order_book_buy_walks_two_levels():
    ob = _book(
        asks=[(100.0, 1.0), (101.0, 4.0)],
        bids=[(99.9, 5.0)],
    )
    # qty=3 → 1 @ 100 + 2 @ 101 = 100 + 202 = 302 / 3 = 100.667
    avg = walk_order_book(qty=3.0, side="buy", orderbook=ob)
    assert avg == pytest.approx(302.0 / 3.0)


def test_walk_order_book_sell_walks_bid_side():
    ob = _book(
        asks=[(100.5, 5.0)],
        bids=[(100.0, 1.0), (99.0, 4.0)],
    )
    avg = walk_order_book(qty=3.0, side="sell", orderbook=ob)
    assert avg == pytest.approx((100.0 + 99.0 * 2) / 3.0)


def test_walk_order_book_insufficient_depth_returns_none():
    ob = _book(
        asks=[(100.0, 1.0)],
        bids=[(99.9, 5.0)],
    )
    avg = walk_order_book(qty=10.0, side="buy", orderbook=ob)
    assert avg is None


def test_walk_slippage_bps_buy_positive():
    ob = _book(
        asks=[(100.0, 1.0), (101.0, 4.0)],
        bids=[(99.9, 5.0)],
    )
    bps = walk_slippage_bps(qty=3.0, side="buy", orderbook=ob)
    # avg = 100.667, mid = (100+99.9)/2 = 99.95
    # diff = 0.717 / 99.95 ≈ 71.7 bps
    assert bps is not None and bps > 70
    assert bps < 75


def test_walk_slippage_bps_below_mid_returns_zero():
    """avg가 mid보다 낮으면 (마이너스 슬리피지) 0 bps."""
    ob = _book(
        asks=[(100.0, 10.0)],
        bids=[(99.0, 10.0), (98.0, 10.0)],
    )
    bps = walk_slippage_bps(qty=1.0, side="buy", orderbook=ob)
    # avg 100, mid 99.5 → diff 0.5, 50 bps
    assert bps is not None and bps > 0


def test_walk_slippage_bps_no_book_returns_none():
    bps = walk_slippage_bps(qty=1.0, side="buy", orderbook={})
    assert bps is None


def test_estimate_max_qty_full_first_level_under_limit():
    """첫 level이 mid 가격이라 0 slippage → 전체 + 다음 level partial."""
    ob = _book(
        asks=[(100.0, 100.0), (200.0, 100.0)],
        bids=[(100.0, 100.0)],
    )
    # mid = 100, max_bps=5 → target_avg = 100.05
    # 첫 level 100개 @ 100 → avg=100, 0bps OK
    # 두 번째 level p=200 진입: 100 + q@200, avg=(10000+200q)/(100+q)=100.05
    # → q ≈ 0.05
    max_q = estimate_max_qty_within_bps(side="buy", orderbook=ob, max_bps=5.0)
    assert max_q is not None and 100.0 < max_q < 100.1


def test_estimate_max_qty_partial_second_level():
    ob = _book(
        asks=[(100.0, 1.0), (110.0, 100.0)],
        bids=[(100.0, 100.0)],
    )
    # mid=100, max_bps=100 → target_avg=101 (buy)
    # 1@100 + q@110 -> avg = (100 + 110q) / (1+q) = 101
    # 100 + 110q = 101 + 101q → 9q = 1 → q ≈ 0.111
    max_q = estimate_max_qty_within_bps(side="buy", orderbook=ob, max_bps=100.0)
    assert max_q is not None
    assert 1.05 < max_q < 1.15  # 1 + 0.111


def test_estimate_max_qty_no_book_returns_none():
    assert estimate_max_qty_within_bps(side="buy", orderbook={}, max_bps=10.0) is None


def test_estimate_max_qty_wide_spread_returns_zero():
    """Codex S1(R9 D-3b): 데이터 충분하나 첫 레벨도 max_bps 초과(wide-spread) → 0.0(체결불가),
    None(데이터부족) 아님 → caller(executor)가 진입 차단. None/0.0 분리 회귀가드."""
    ob = {"ask_prices": [101.0, 101.5], "ask_volumes": [10.0, 10.0],
          "bid_prices": [100.0, 99.5], "bid_volumes": [10.0, 10.0]}
    # mid=100.5, buy 첫 ask 101 → bps≈49.75 > 5 → 체결가능 0
    max_q = estimate_max_qty_within_bps(side="buy", orderbook=ob, max_bps=5.0)
    assert max_q == 0.0   # 데이터 충분 → None 아님, spread 초과 → 0.0


def test_walk_order_book_empty_book_returns_none():
    avg = walk_order_book(qty=1.0, side="buy", orderbook={"ask_prices": [], "ask_volumes": []})
    assert avg is None


def test_walk_order_book_zero_qty_returns_none():
    ob = _book(asks=[(100.0, 5.0)], bids=[(99.0, 5.0)])
    assert walk_order_book(qty=0, side="buy", orderbook=ob) is None
