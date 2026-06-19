"""Phase 3 — 성장차트 시계열(growth_metrics) 순수함수 단위 테스트."""
from __future__ import annotations

from types import SimpleNamespace

from engine.learn.review.growth_metrics import (
    build_benchmark,
    build_growth,
    build_rolling_net_r,
    build_twr_series,
    build_underwater,
)


def _pos(close_ts, r_net):
    return SimpleNamespace(close_ts=close_ts, r_multiple_net=r_net)


def test_twr_chains_on_day_start_equity():
    """그날 시작자본 대비 % 를 곱으로 체이닝 — 절대 USDT 아님."""
    daily = [
        {"date": "2026-06-01", "pnl": 100.0},   # 1000 → +10%
        {"date": "2026-06-02", "pnl": -110.0},  # 1100 시작 → -10%
    ]
    twr = build_twr_series(daily, 1000.0)
    assert twr[0]["equity_start"] == 1000.0
    assert twr[0]["daily_pct"] == 10.0
    assert twr[1]["equity_start"] == 1100.0   # 전날 실현 반영
    assert twr[1]["daily_pct"] == -10.0
    # (1.1)(0.9) - 1 = -0.01 → -1.0%  (절대합 -10 USDT 이지만 TWR 은 -1.0%)
    assert twr[1]["twr_cum_pct"] == -1.0


def test_twr_zero_or_negative_equity_guarded():
    assert build_twr_series([{"date": "d", "pnl": 1.0}], 0.0) == []
    assert build_twr_series([{"date": "d", "pnl": 1.0}], -5.0) == []


def test_rolling_net_r_orders_and_windows():
    """close_ts 시간순 정렬 + window 부분평균 + net-R None 제외."""
    positions = [
        _pos("2026-06-03T00:00:00", 0.5),
        _pos("2026-06-01T00:00:00", -1.0),   # 더 이른 시각 → 먼저 와야
        _pos("2026-06-02T00:00:00", None),    # net 없음 → 제외
        _pos("2026-06-02T12:00:00", 1.5),
    ]
    out = build_rolling_net_r(positions, window=2)
    assert [r["net_r"] for r in out] == [-1.0, 1.5, 0.5]   # 시간순, None 제외
    assert out[0]["rolling_net_r"] == -1.0 and out[0]["n_in_window"] == 1
    assert out[1]["rolling_net_r"] == 0.25 and out[1]["n_in_window"] == 2   # (-1+1.5)/2
    assert out[2]["rolling_net_r"] == 1.0 and out[2]["n_in_window"] == 2    # (1.5+0.5)/2 — window=2


def test_twr_wipeout_guard_no_corruption():
    """Codex S1: 단일일 손실이 자본 전체 소진(daily_pct<-1) → -100% 종료, 이후 부호 오염 없음."""
    daily = [
        {"date": "d1", "pnl": 100.0},    # 1000 → +10%
        {"date": "d2", "pnl": -2000.0},  # 1100 시작인데 -2000 → 자본 소진
        {"date": "d3", "pnl": 50.0},     # 소진 후 → 시계열에 안 나와야
    ]
    twr = build_twr_series(daily, 1000.0)
    assert [t["date"] for t in twr] == ["d1", "d2"]   # d3 미포함(중단)
    assert twr[-1]["twr_cum_pct"] == -100.0           # 음수 factor 오염 대신 -100% 종료
    # 모든 누적값이 >= -100 (부호 폭발 없음)
    assert all(t["twr_cum_pct"] >= -100.0 for t in twr)


def test_twr_equity_already_zero_stops():
    """누적으로 자본 0 이하면 그 시점부터 시계열 종료 (음수 분모 방지)."""
    daily = [
        {"date": "d1", "pnl": -1000.0},  # 1000 시작, 정확히 소진 → growth_factor=0 → -100% 종료
        {"date": "d2", "pnl": 10.0},
    ]
    twr = build_twr_series(daily, 1000.0)
    assert [t["date"] for t in twr] == ["d1"]
    assert twr[0]["twr_cum_pct"] == -100.0


def test_build_growth_aligns_benchmark_to_trade_window():
    """Codex S1: BTC 벤치마크를 TWR 매매구간으로 정렬 — 구간 밖 BTC 는 alpha 에서 제외."""
    daily = [
        {"date": "2026-06-01", "pnl": 100.0},   # 1000 → +10% (TWR 구간 06-01~06-02)
        {"date": "2026-06-02", "pnl": 0.0},
    ]
    positions = [_pos("2026-06-01T00:00:00", 0.5)]
    btc = {
        "2026-05-30": 90.0,    # 구간 전 → 제외
        "2026-06-01": 100.0,   # base
        "2026-06-02": 110.0,   # final (+10%)
        "2026-06-05": 200.0,   # 마지막 매매 이후 → 제외 (미정렬이면 여기까지 섞여 오염)
    }
    g = build_growth(daily, 1000.0, positions, btc_closes_by_date=btc)
    bench_dates = [b["date"] for b in g["benchmark_btc"]]
    assert bench_dates == ["2026-06-01", "2026-06-02"]   # 구간만
    assert g["meta"]["btc_final_pct"] == 10.0            # 110/100-1, 200 안 섞임
    assert g["meta"]["twr_final_pct"] == 10.0
    assert g["meta"]["alpha_vs_btc_pct"] == 0.0          # 둘 다 +10% → 알파 0


def test_underwater_drawdown_from_peak():
    twr = [
        {"date": "d1", "twr_cum_pct": 10.0},   # 신고점
        {"date": "d2", "twr_cum_pct": 0.0},    # 고점 10 대비 낙폭
    ]
    uw = build_underwater(twr)
    assert uw[0]["drawdown_pct"] == 0.0 and uw[0]["peak_pct"] == 10.0
    # (1.0)/(1.1) - 1 = -9.0909%
    assert uw[1]["peak_pct"] == 10.0
    assert round(uw[1]["drawdown_pct"], 4) == -9.0909


def test_benchmark_normalizes_to_first():
    bench = build_benchmark({"2026-06-02": 110.0, "2026-06-01": 100.0})  # 정렬 후 base=100
    assert bench[0] == {"date": "2026-06-01", "btc_cum_pct": 0.0}
    assert bench[1] == {"date": "2026-06-02", "btc_cum_pct": 10.0}
    assert build_benchmark(None) == []
    assert build_benchmark({"d": 0.0}) == []   # base 0 → []


def test_build_growth_alpha_vs_btc():
    """alpha = TWR_final − BTC_final (시장 대비 초과분)."""
    daily = [{"date": "2026-06-01", "pnl": 100.0}]   # 1000 → +10% TWR
    positions = [_pos("2026-06-01T00:00:00", 0.5)]
    btc = {"2026-06-01": 100.0}   # 1점뿐 → btc_cum 0%
    g = build_growth(daily, 1000.0, positions, btc_closes_by_date=btc)
    assert g["meta"]["twr_final_pct"] == 10.0
    assert g["meta"]["btc_final_pct"] == 0.0
    assert g["meta"]["alpha_vs_btc_pct"] == 10.0   # 10 - 0
    assert g["meta"]["n_trades_net_r"] == 1
    # btc 없으면 alpha None
    g2 = build_growth(daily, 1000.0, positions, btc_closes_by_date=None)
    assert g2["meta"]["btc_final_pct"] is None and g2["meta"]["alpha_vs_btc_pct"] is None
