"""T01/T02: future pivots invisible before confirmed_at."""
from research.lab.strategy_campaign_bt.data.causal import (
    detect_pivots, visible_pivots)
from research.lab.strategy_campaign_bt.data.loader import generate_bars


def test_future_pivot_excluded():
    bars = generate_bars(120, seed=1)
    pivots = detect_pivots(bars)
    assert pivots
    p = pivots[0]
    assert p.available_at == p.idx + 2
    assert p not in visible_pivots(pivots, p.available_at - 1)
    assert p in visible_pivots(pivots, p.available_at)
