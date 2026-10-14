"""C-E1 golden parity test: frozen spec -> signals/trades/equity must match."""
from research.lab.strategy_campaign_bt.alpha import parity as P


def test_c1_golden_parity_holds():
    bars = P.fixture_bars()
    golden = __import__("json").loads(P.GOLDEN_FILE.read_text())
    assert P.verify(bars, golden) == []


def test_portfolio_matches_baseline_single_slot():
    from research.lab.strategy_campaign_bt.adapters.c_e1 import c_e1_signals
    from research.lab.strategy_campaign_bt.config import LabConfig
    from research.lab.strategy_campaign_bt.data.causal import detect_pivots
    from research.lab.strategy_campaign_bt.data.real_data import load_asset
    from research.lab.strategy_campaign_bt.experiments.baseline import run as brun
    from research.lab.strategy_campaign_bt.experiments.portfolio import (
        run_portfolio)
    cfg = LabConfig()
    bars = load_asset("BTCUSDT").bars[:600]
    sigs = c_e1_signals(bars, detect_pivots(bars), cfg.ce1, side="BOTH")
    b = brun(bars, sigs, cfg, "E0", "BOTH")
    bev = b.ledger.wallet + b.counts.get("mtm", 0.0) - cfg.initial_cash
    p = run_portfolio({"BTCUSDT": bars}, {("C1", "BTCUSDT"): sigs}, cfg,
                      max_open_positions=None)
    assert len(p.trades) == len(b.layer_stats)
    assert abs(p.ev - bev) < 1e-6
    assert abs(p.fees - b.ledger.fees) < 1e-6

