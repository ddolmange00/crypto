"""Structural stop: ratchet only, UNMEASURED never laundered, BE != stop."""
from research.lab.strategy_campaign_bt.management.structural_stop import (
    check_no_retreat, structural_stop_long)
from research.lab.strategy_campaign_bt.state.structure import (
    UNMEASURED, NoiseBuffer)


def test_ratchet_and_unmeasured():
    buf = NoiseBuffer(0.1, 0.2, 0.3)
    assert structural_stop_long(100.0, buf, 90.0) == 99.7
    assert check_no_retreat("LONG", 99.7, 99.0) is False
    bad = NoiseBuffer(UNMEASURED, 0.2, 0.3)
    assert structural_stop_long(100.0, bad, 90.0) == UNMEASURED
