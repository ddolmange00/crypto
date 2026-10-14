"""Accounting identity + mark of open inventory."""
from research.lab.strategy_campaign_bt.execution.accounting import Ledger


def test_identity():
    lg = Ledger(10_000.0, realized=50.0, fees=5.0, funding=-2.0)
    assert abs(lg.wallet - (10_000.0 + 50.0 - 5.0 - 2.0)) < 1e-9
    assert lg.equity(30.0) == lg.wallet + 30.0
