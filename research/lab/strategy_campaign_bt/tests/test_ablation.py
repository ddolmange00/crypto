"""Ablation runs E0..E7 on identical inputs and emits incremental dEV."""
from research.lab.strategy_campaign_bt.adapters.c_e1 import c_e1_signals
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.data.loader import generate_bars
from research.lab.strategy_campaign_bt.experiments.ablation import LEVELS, run_ablation


def test_ablation_levels():
    cfg = LabConfig(bars=600, seed=3)
    bars = generate_bars(cfg.bars, seed=cfg.seed)
    sigs = c_e1_signals(bars, detect_pivots(bars), cfg.ce1, side="LONG")
    out = run_ablation(bars, sigs, cfg, side_filter="LONG")
    for lvl in LEVELS:
        assert lvl in out and "ev" in out[lvl]
    assert "dEV_protection" in out["_attribution"]
