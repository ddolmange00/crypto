"""R6 infra-erratum regression (F1/F2/F3 blockers only).

No strategy/parameter/acceptance-threshold change. Synthetic bars are
test-only evidence (never alpha claims). Frozen ledgers are not rewritten
here; pre-fix Phase-1 verdicts are preserved as INVALIDATED_BY_INFRA_ERRATUM
in the session record.
"""
import pytest

from research.lab.strategy_campaign_bt.alpha import validate as V
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.data.models import Bar, EntrySignal
from research.lab.strategy_campaign_bt.execution.fills import (
    earliest_executable_pos)
from research.lab.strategy_campaign_bt.experiments.baseline import run
from research.lab.strategy_campaign_bt.experiments.portfolio import (
    run_portfolio)
from research.lab.strategy_campaign_bt.execution.costs import slip_fill_price


def _r6_bars(n_pre=70, n_post=9):
    bars = [Bar(idx=i, ts=i, open=100.0, high=100.5, low=100.0, close=100.0,
                volume=10.0) for i in range(n_pre)]
    bars.append(Bar(idx=n_pre, ts=n_pre, open=100.0, high=100.5, low=90.0,
                    close=100.0, volume=10.0))
    bars += [Bar(idx=i, ts=i, open=100.0, high=100.5, low=100.0, close=100.0,
                 volume=10.0) for i in range(n_pre + 1, n_pre + 1 + n_post)]
    return bars


def test_f1_baseline_no_same_bar_entry_exit():
    """R6-F1 minimal repro: signal-bar low must not stop the same-bar entry."""
    bars = _r6_bars()
    sig = [EntrySignal(70, 70, "LONG", 100.0, "R6-PROBE")]
    r = run(bars, sig, LabConfig(), "E0", "BOTH")
    assert len(r.campaigns) == 1
    layer = r.campaigns[0].layers[0]
    assert earliest_executable_pos(70) == 71
    assert layer.entry_time == 71
    assert layer.exit_time is None or layer.exit_time > 70
    assert not (layer.entry_time == 70 and layer.exit_time == 70)


def test_f1_portfolio_no_same_bar_entry_exit():
    bars = _r6_bars()
    sig = [EntrySignal(70, 70, "LONG", 100.0, "R6-PROBE")]
    p = run_portfolio({"SYN": bars}, {("E0", "SYN"): sig}, LabConfig(),
                      max_open_positions=None)
    for t in p.trades:
        assert not (t.entry_idx == 70 and t.exit_idx == 70)
        assert t.entry_idx > 70 or t.exit_idx > 70
    # In this fixture the fixed engine stays open past the signal bar
    # (signal-bar low 90 is pre-close and must not stop it).
    assert p.counts["trades"] == 0
    assert earliest_executable_pos(70) == 71


def test_f1_entry_fill_uses_next_open_with_signal_bar_atr():
    """Entry fill is next-bar open (+slip); risk stays 2x signal-bar ATR."""
    bars = _r6_bars()
    sig = [EntrySignal(70, 70, "LONG", 100.0, "R6-PROBE")]
    cfg = LabConfig()
    r = run(bars, sig, cfg, "E0", "BOTH")
    layer = r.campaigns[0].layers[0]
    expect_fill = slip_fill_price("LONG", bars[71].open, cfg.costs, is_buy=True)
    assert layer.entry_price == pytest.approx(expect_fill)
    from research.lab.strategy_campaign_bt.experiments.baseline import _atr
    atr_p = _atr(bars, 70)
    assert layer.protection == pytest.approx(expect_fill - 2 * atr_p)


def test_f1_last_bar_signal_has_no_executable():
    """A signal on the final bar cannot execute inside this segment."""
    bars = _r6_bars(n_pre=10, n_post=0)
    last = len(bars) - 1
    sig = [EntrySignal(last, last, "LONG", bars[last].close, "R6-PROBE")]
    r = run(bars, sig, LabConfig(), "E0", "BOTH")
    assert r.campaigns == []
    p = run_portfolio({"SYN": bars}, {("E0", "SYN"): sig}, LabConfig(),
                      max_open_positions=None)
    assert p.trades == [] and p.counts["open_at_end"] == 0


def test_f2_raw_pool_banned_and_normalized_balanced():
    """Same 1% move on BTC-scale vs XRP-scale notionals: raw pools BTC-only."""
    per_asset_ev = {"BTCUSDT": 750.0, "XRPUSDT": 0.013}
    scales = {"BTCUSDT": 75000.0, "XRPUSDT": 1.30}
    raw_total = sum(per_asset_ev.values())
    assert per_asset_ev["BTCUSDT"] / raw_total > 0.99  # contamination demo
    out = V.pooled_evidence_normalized(per_asset_ev, scales)
    assert out["pooled_normalized"] == pytest.approx(0.01 + 0.01)
    assert out["contrib"]["BTCUSDT"] == pytest.approx(
        out["contrib"]["XRPUSDT"], rel=1e-6)
    assert out["raw_pool_banned_from_gates"] is True
    with pytest.raises(RuntimeError):
        V.require_no_raw_pool_evidence("pooled ranking gate")


def test_f3_sparse_series_is_inconclusive_not_pass():
    """R6-F2/F3 sparse probe: 2317 zero-filled bars, ~6 nonzero -> INCONCLUSIVE."""
    n = 2317
    a = [0.0] * n
    b = [0.0] * n
    for i in (10, 500, 900, 1300, 1700, 2000):
        a[i] = 1.0
    for i in (20, 600, 1000):
        b[i] = -50.0
    rho = V.pearson(a, b)
    assert abs(rho) < 0.4  # old gate would vacuous-PASS here
    gate = V.correlation_gate(a, b, 0.4)
    assert gate["decision"] == "INCONCLUSIVE"
    assert gate["n_union"] < V.RHO_MIN_UNION or gate["n_b"] < V.RHO_MIN_OBS_EACH
    cmb = V.combine({"ev": 1.0, "series": a}, {"ev": 2.0, "series": b}, 10_000.0)
    assert cmb["rho_decision"] == "INCONCLUSIVE"
    assert cmb["rho"] == pytest.approx(rho)


def test_f3_zero_variance_is_inconclusive_not_pass():
    """Denominator-0 (attach-failure shape) must not PASS as rho=0 independence."""
    assert V.pearson([0.0] * 10, [0.0] * 10) == 0.0
    gate = V.correlation_gate([0.0] * 2317, [0.0] * 2317, 0.4)
    assert gate["decision"] == "INCONCLUSIVE"
    cmb = V.combine({"ev": 0.0, "series": [0.0] * 50},
                    {"ev": 0.0, "series": [0.0] * 50}, 10_000.0)
    assert cmb["rho_decision"] == "INCONCLUSIVE"
