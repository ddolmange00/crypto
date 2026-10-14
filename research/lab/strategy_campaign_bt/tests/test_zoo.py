"""Zoo Phase 1 tests: prereg freeze, causality (truncation), determinism,
metrics identities, matrix schema, RESEARCH labelling, holdout-absence."""
import pytest

from research.lab.strategy_campaign_bt.alpha.zoo import families as F
from research.lab.strategy_campaign_bt.alpha.zoo import metrics as M
from research.lab.strategy_campaign_bt.alpha.zoo import prereg as P
from research.lab.strategy_campaign_bt.alpha.zoo.matrix import MATRIX_COLUMNS, build_matrix
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.data.real_data import load_all


def _bars():
    return load_all()["BTCUSDT"].bars


def test_prereg_frozen_and_hashed():
    assert P.PREREG_VERSION == "zoo-phase1-v1"
    assert [s.zid for s in P.ZOO_REGISTRY] == ["Z1", "Z2", "Z3", "Z4", "Z5"]
    assert len({s.family for s in P.ZOO_REGISTRY}) == 5
    h1, h2 = P.params_hash(), P.params_hash()
    assert h1 == h2 and len(h1) == 64
    with pytest.raises(Exception):
        P.ZOO_REGISTRY[0].name = "mutated"  # frozen dataclass


def test_generators_causal_truncation():
    bars = _bars()
    m = 400
    prefix = bars[:m]
    full = {
        "Z1": F.z1_donchian_break(bars),
        "Z2": F.z2_squeeze_break(bars),
        "Z3": F.z3_range_fade(bars),
        "Z5": F.z5_exhaustion(bars),
    }
    pre = {
        "Z1": F.z1_donchian_break(prefix),
        "Z2": F.z2_squeeze_break(prefix),
        "Z3": F.z3_range_fade(prefix),
        "Z5": F.z5_exhaustion(prefix),
    }
    for zid in full:
        for s in full[zid] + pre[zid]:
            assert s.available_at == s.bar_idx  # close-only knowledge
        a = {(s.bar_idx, s.side) for s in full[zid] if s.bar_idx < m}
        b = {(s.bar_idx, s.side) for s in pre[zid]}
        assert a == b, zid  # prefix signals identical with/without future


def test_z4_cross_asset_causality():
    ds = load_all()
    btc, eth = ds["BTCUSDT"].bars, ds["ETHUSDT"].bars
    m = 400
    a = {(s.bar_idx, s.side) for s in F.z4_btc_lead(btc, eth, "ETHUSDT") if s.bar_idx < m}
    b = {(s.bar_idx, s.side)
         for s in F.z4_btc_lead(btc[:m], eth[:m], "ETHUSDT")}
    assert a == b
    assert F.z4_btc_lead(btc, btc, "BTCUSDT") == F.z4_btc_lead(btc, btc, "BTCUSDT")


def test_generators_deterministic():
    bars = _bars()
    assert [(s.bar_idx, s.side) for s in F.z1_donchian_break(bars)] == \
        [(s.bar_idx, s.side) for s in F.z1_donchian_break(bars)]
    assert [(s.bar_idx, s.side) for s in F.z3_range_fade(bars)] == \
        [(s.bar_idx, s.side) for s in F.z3_range_fade(bars)]


def test_metrics_identities():
    nets = [10.0, -4.0, 6.0, -2.0]
    st = M.trade_stats(nets, [5.0, 7.0, 3.0, 9.0])
    assert st["n"] == 4 and st["ev"] == 10.0
    assert st["expectancy"] == 2.5
    assert st["pf"] == pytest.approx(16.0 / 6.0)
    assert M.breakeven_mult(10.0, 5.0) == pytest.approx(3.0)
    assert M.turnover([(100.0, 110.0)], 10_000.0) == pytest.approx(0.021)
    assert 0.0 <= M.mdd([10.0, 12.0, 9.0, 11.0]) <= 1.0
    bs = M.bucket_series([0, 48, 49], [1.0, 2.0, 3.0], 96)
    assert sum(bs) == pytest.approx(6.0)
    td = M.tail_dependence([1.0, -5.0, 2.0, -6.0, 3.0, 0.5, -1.0, 4.0, -2.0, 1.5],
                           [0.5, -4.0, 1.0, -7.0, 2.0, 0.0, -0.5, 3.0, -3.0, 1.0])
    assert 0.0 <= td["p_z_tail_given_c1_tail"] <= 1.0
    rc = M.regime_concentration({"A": {"ev_proxy": 90.0}, "B": {"ev_proxy": 10.0}})
    assert rc["dominant"] == "A" and rc["robust"] is False


def test_matrix_schema_and_status():
    ledger = {"candidates": {
        "Z1": {"family": "Trend/Momentum", "verdict": {"label": "WEAK", "why": "x"},
               "tail_test": {"p_z_tail_given_c1_tail": 0.5, "n_tail_c1": 4},
               "assets": {"BTCUSDT": {
                   "regime_test": {"ADVANCE": {"ev_proxy": 5.0, "n": 3, "mean": 1.0}},
                   "rho_vs_c1_tv": 0.1,
                   "signal_overlap_c1": {"jaccard_signal": 0.0},
                   "cost_tv": {"1.0": 1.0, "2.0": 0.5, "5.0": -1.0},
                   "breakeven_mult": 2.0}}}},
        "portfolio": {"TEST": {
            "solo": {"Z1": {"ev": 1.0, "stats": {"n": 3, "pf": 1.5, "avg_hold": 4.0},
                            "mdd": 0.01}},
            "solo_asset": {"Z1": {"BTCUSDT": {
                "ev": 1.0, "stats": {"n": 3, "pf": 1.5, "avg_hold": 4.0},
                "mdd": 0.01, "turnover": 0.5}}},
            "combo_asset": {"Z1": {"BTCUSDT": {
                "overlap_trades": {"same_side_overlap": 1,
                                   "opp_side_overlap": 0}}}}}},
        "combos": [], "pair_rho_tv": {}}
    mx = build_matrix(ledger)
    assert mx["status"] == "RESEARCH/PROVISIONAL"
    assert len(mx["rows"]) == 1
    assert all(c in mx["rows"][0] for c in MATRIX_COLUMNS)
    assert mx["rows"][0]["status"] == "RESEARCH/PROVISIONAL"


def test_zoo_path_never_touches_holdout():
    from pathlib import Path
    zoo = Path(__file__).resolve().parents[1] / "alpha" / "zoo"
    lab = Path(__file__).resolve().parents[1]
    for p in list(zoo.glob("*.py")) + [lab / "run_zoo.py"]:
        src = p.read_text()
        assert "holdout_segment" not in src, p.name
        assert "untouched_holdout" not in src, p.name
        assert "HOLDOUT" not in src, p.name
