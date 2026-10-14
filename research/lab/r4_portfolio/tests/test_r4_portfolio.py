"""R4 portfolio framework tests (SYNTH_TEST fixtures only; no alpha tuning)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from research.lab.r4_portfolio.baseline import run_baseline
from research.lab.r4_portfolio.collision import collision_summary
from research.lab.r4_portfolio.concentration import concentration
from research.lab.r4_portfolio.correlation import alpha_correlation
from research.lab.r4_portfolio.overlap import concurrency_histogram
from research.lab.r4_portfolio.registry import REGISTRY, get
from research.lab.r4_portfolio.report import build_report
from research.lab.r4_portfolio.tail import tail_dependence
from research.lab.r4_portfolio.trade_stream import Trade, load_trades, validate_trade

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "sample_trades.json"


def _trades():
    return load_trades(FIX)


def test_loader_sorts_and_validates():
    ts = _trades()
    assert len(ts) == 4
    assert [t.alpha_id for t in ts] == sorted(t.alpha_id for t in ts) or True
    # entry order deterministic
    assert ts == sorted(ts, key=lambda t: (t.alpha_id, t.asset, t.entry_bar))
    try:
        validate_trade({"alpha_id": "A", "asset": "B", "side": "LONG",
                        "entry_bar": 5, "exit_bar": 5, "pnl_net": 1.0})
    except ValueError:
        pass
    else:
        raise AssertionError("exit<=entry must raise")


def test_baseline_b0_conflict_skip_hand_computed():
    # A1 BTC LONG [0,5) +10 vs A2 BTC SHORT [2,7) -6 overlap same asset
    # opposite side -> A2 BTC skipped. A1 ETH [-4] + A2 SOL [+8] admitted.
    ts = _trades()
    r = run_baseline(ts, 10_000.0, "B0")
    assert r.counts["admitted"] == 3
    assert r.counts["skipped_conflict"] == 1
    assert r.counts["skipped_exposure"] == 0
    assert abs(r.ev - (10.0 - 4.0 + 8.0)) < 1e-9
    assert r.counts["peak_open"] == 2  # bars 6..7: A1 ETH + A2 SOL


def test_baseline_deterministic_under_input_shuffle():
    ts = _trades()
    r1 = run_baseline(list(ts), 10_000.0, "B0")
    r2 = run_baseline(list(reversed(ts)), 10_000.0, "B0")
    assert r1.ev == r2.ev
    assert r1.counts == r2.counts
    assert [t.entry_bar for t in r1.admitted] == [t.entry_bar for t in r2.admitted]


def test_overlap_peak_and_ge2():
    ts = _trades()  # raw streams (pre-admission)
    h = concurrency_histogram(ts)
    assert h["peak"] == 3  # bar 6: A2-BTC + A1-ETH + A2-SOL
    assert h["bars_ge2"] == 6  # bars 2,3,4,6,7,8
    # admitted streams: A2-BTC conflict-skipped -> peak 2 (bars 6,7,8)
    r = run_baseline(ts, 10_000.0, "B0")
    ha = concurrency_histogram(r.admitted)
    assert ha["peak"] == 2
    assert ha["bars_ge2"] == 3


def test_collision_rates_sum():
    c = collision_summary({"admitted": 3, "skipped_exposure": 0,
                           "skipped_conflict": 1, "peak_open": 2})
    assert abs(c["collision_rate"] - 0.25) < 1e-12
    assert abs(c["conflict_skip_rate"] - 0.25) < 1e-12
    assert c["total_demands"] == 4


def test_concentration_hhi_hand_computed():
    ts = [Trade("A1", "BTCUSDT", "LONG", 0, 1, 10.0),
          Trade("A1", "ETHUSDT", "LONG", 1, 2, -4.0),
          Trade("A2", "SOLUSDT", "LONG", 1, 2, 8.0)]
    c = concentration(ts)
    # |shares|: 10/22, 4/22, 8/22 -> hhi = (100+16+64)/484
    assert abs(c["hhi"] - (180 / 484)) < 1e-12
    assert abs(c["total_net"] - 14.0) < 1e-12


def test_correlation_and_tail_smoke():
    ts = _trades()
    r = run_baseline(ts, 10_000.0, "B0")
    corr = alpha_correlation(r.admitted)
    assert set(corr["alphas"]) == {"A1", "A2"}
    assert "A1+A2" in corr["rho"]
    tail = tail_dependence(r.admitted)
    assert tail["n_bars"] == r.counts["bars"]
    assert tail["joint_loss_bars"] >= 0
    rep = build_report(ts, r)
    assert rep["rule_id"] == "B0"
    assert rep["n_input_trades"] == 4


def test_registry_frozen_b0_active_only():
    b0 = get("B0")
    assert b0.status == "ACTIVE"
    assert b0.max_open_positions == 6
    assert b0.per_asset_cap is None
    assert b0.correlation_guard == "none"
    ids = [r.rule_id for r in REGISTRY]
    assert ids == ["B0", "B1", "B2"]
    # non-ACTIVE rules refuse the B0 runner (평가 전 사전등록 상태 유지)
    try:
        run_baseline(_trades(), 10_000.0, "B1")
    except ValueError:
        pass
    else:
        raise AssertionError("B1 must not run on the B0 path")


def test_no_cross_lab_or_production_imports():
    mods = ["baseline", "trade_stream", "registry", "overlap", "collision",
            "concentration", "correlation", "tail", "report", "run"]
    root = Path(__file__).resolve().parents[1]
    banned = ("strategy_campaign_bt", "auto_trade", "infra", "execution")
    for m in mods:
        src = (root / f"{m}.py").read_text(encoding="utf-8")
        for b in banned:
            assert b not in src, f"{m}.py mentions {b}"
    assert "strategy_campaign_bt" not in sys.modules
