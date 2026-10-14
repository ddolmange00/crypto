"""Alpha package guards + causality + ladder-helper checks (new Lab tests only)."""
import pathlib

from research.lab.strategy_campaign_bt.alpha import candidates as cand
from research.lab.strategy_campaign_bt.alpha import validate as V
from research.lab.strategy_campaign_bt.alpha.oracle import decompose
from research.lab.strategy_campaign_bt.alpha.opportunity_map import build_map
from research.lab.strategy_campaign_bt.adapters.c_e1 import c_e1_signals
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.data.loader import generate_bars
from research.lab.strategy_campaign_bt.state.market_state import classify_stage

LAB = pathlib.Path(__file__).resolve().parents[1]
GUARDED_DIRS = ["adapters", "playbooks", "campaign", "management", "execution"]


def test_oracle_fence_requires_flag():
    import pytest
    from research.lab.strategy_campaign_bt.alpha import oracle as O
    bars = generate_bars(120, seed=11)
    with pytest.raises(AssertionError):
        O.oracle_exit(bars, [], LabConfig())
    with pytest.raises(AssertionError):
        O.oracle_entry(bars, [], LabConfig())


def test_oracle_never_imported_by_strategy_path():
    hits = []
    for d in GUARDED_DIRS:
        for p in (LAB / d).rglob("*.py"):
            src = p.read_text()
            if "alpha.oracle" in src or "alpha import oracle" in src:
                hits.append(str(p))
    assert hits == []
    src = (LAB / "alpha" / "candidates.py").read_text()
    assert "alpha.oracle" not in src and "from .oracle" not in src


def test_candidates_causal_and_deterministic():
    bars = generate_bars(600, seed=3)
    pivots = detect_pivots(bars)
    for gen in (lambda b: cand.a1_sweep_fade(b, pivots),
                cand.a2_squeeze_break, cand.a3_shock_fade):
        s1, s2 = gen(bars), gen(bars)
        assert s1 == s2  # deterministic
        for s in s1:
            assert s.available_at == s.bar_idx  # no future stamp
            assert 0 <= s.bar_idx < len(bars)


def test_pearson_and_overlap_bounds():
    assert -1.0 <= V.pearson([1.0, 2.0, 3.0], [1.0, 2.0, 0.5]) <= 1.0
    assert V.pearson([0.0, 0.0], [0.0, 0.0]) == 0.0
    bars = generate_bars(600, seed=3)
    pivots = detect_pivots(bars)
    cfg = LabConfig()
    c1 = c_e1_signals(bars, pivots, cfg.ce1, side="BOTH")
    a1 = cand.a1_sweep_fade(bars, pivots)
    ov = V.signal_overlap(c1, a1)
    assert 0.0 <= ov["jaccard_bar"] <= 1.0
    assert 0.0 <= ov["jaccard_signal"] <= 1.0


def test_cost_stress_does_not_mutate_cfg():
    bars = generate_bars(600, seed=3)
    pivots = detect_pivots(bars)
    cfg = LabConfig()
    c1 = c_e1_signals(bars, pivots, cfg.ce1, side="BOTH")
    before = (cfg.costs.fee_bps, cfg.costs.slippage_bps)
    V.cost_stress(bars, c1, cfg, 2.0)
    assert (cfg.costs.fee_bps, cfg.costs.slippage_bps) == before


def test_decompose_ranking_and_map():
    bars = generate_bars(600, seed=3)
    pivots = detect_pivots(bars)
    cfg = LabConfig()
    c1 = c_e1_signals(bars, pivots, cfg.ce1, side="BOTH")
    regimes = [classify_stage(bars, i).value for i in range(len(bars))]
    rep = decompose(bars, c1, cfg, regimes)
    assert rep.diagnostic_only and len(rep.variants) == 6
    rows = build_map(rep)
    assert [r.rank for r in rows] == [1, 2, 3, 4, 5, 6]
    uplifts = [r.oracle_uplift for r in rows]
    assert uplifts == sorted(uplifts, reverse=True)
