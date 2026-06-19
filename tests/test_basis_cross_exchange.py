"""basis_monitor.py + cross_exchange.py 단위 테스트."""

from __future__ import annotations

from engine.observe.scanner.basis_monitor import classify_basis, compute_basis
from engine.observe.scanner.cross_exchange import (
    classify_cross_premium,
    compute_cross_exchange,
)


# ── Basis Monitor ─────────────────────────────────────────────────────────

def test_basis_overheated():
    state, lb, sb = classify_basis(1.2)
    assert state == "overheated"
    assert lb == -10
    assert sb == +5


def test_basis_warm():
    state, lb, sb = classify_basis(0.5)
    assert state == "warm"
    assert lb == -3
    assert sb == +1


def test_basis_normal():
    state, lb, sb = classify_basis(0.0)
    assert state == "normal"
    assert lb == 0 and sb == 0


def test_basis_cool():
    state, lb, sb = classify_basis(-0.35)
    assert state == "cool"
    assert lb == +1
    assert sb == -3


def test_basis_panic():
    state, lb, sb = classify_basis(-0.7)
    assert state == "panic"
    assert lb == +5
    assert sb == -10


def test_compute_basis_with_fake_fetchers():
    """perp=101000, spot=100000 → basis +1% → overheated."""
    report = compute_basis(
        "BTCUSDT",
        perp_fetcher=lambda s: 101000.0,
        spot_fetcher=lambda s: 100000.0,
    )
    assert report is not None
    assert report.perp_mark_price == 101000.0
    assert report.spot_price == 100000.0
    assert abs(report.basis_pct - 1.0) < 1e-9
    assert report.state == "overheated"
    assert report.long_bonus == -10


def test_compute_basis_fetch_failure():
    report = compute_basis(
        "BTCUSDT",
        perp_fetcher=lambda s: None,
        spot_fetcher=lambda s: 100000.0,
    )
    assert report is None


# ── Cross Exchange ────────────────────────────────────────────────────────

def test_kimchi_overheated_premium():
    state, lb, sb = classify_cross_premium(0.0, 6.0)
    assert "kimchi_overheated" in state
    assert sb >= 5
    assert lb <= -5


def test_reverse_kimchi():
    state, lb, sb = classify_cross_premium(0.0, -1.5)
    assert "reverse_kimchi" in state
    assert lb >= 5


def test_coinbase_premium():
    state, lb, sb = classify_cross_premium(0.7, None)
    assert "coinbase_premium" in state
    assert lb >= 2


def test_coinbase_discount():
    state, lb, sb = classify_cross_premium(-0.8, None)
    assert "coinbase_discount" in state
    assert sb >= 2


def test_normal_no_premium():
    state, lb, sb = classify_cross_premium(0.1, 0.5)
    assert state == "normal"
    assert lb == 0 and sb == 0


def test_compute_cross_exchange_kimchi():
    """Binance 100000, Upbit 144M KRW, USDKRW 1370 → upbit_usd 105K → 김프 +5%."""
    report = compute_cross_exchange(
        coinbase_fetcher=lambda: 100100.0,
        binance_fetcher=lambda: 100000.0,
        upbit_fetcher=lambda: 144_000_000.0,
        usdkrw_fetcher=lambda: 1370.0,
    )
    assert report is not None
    assert report.binance_usd == 100000.0
    assert report.upbit_usd is not None
    assert report.kimchi_premium_pct is not None
    # 144M / 1370 = 105,109 → premium ≈ 5.1%
    assert 4.5 <= report.kimchi_premium_pct <= 5.5
    assert "kimchi" in report.state


def test_compute_cross_exchange_binance_fail_returns_none():
    report = compute_cross_exchange(binance_fetcher=lambda: None)
    assert report is None


def test_compute_cross_exchange_partial_data():
    """Upbit/USDKRW 없을 때도 동작 (Coinbase만 사용)."""
    report = compute_cross_exchange(
        coinbase_fetcher=lambda: 100500.0,
        binance_fetcher=lambda: 100000.0,
        upbit_fetcher=lambda: None,
        usdkrw_fetcher=lambda: None,
    )
    assert report is not None
    assert report.kimchi_premium_pct is None
    assert report.coinbase_premium_pct is not None
    assert abs(report.coinbase_premium_pct - 0.5) < 1e-9
