"""Campaign lifecycle + same-bar ambiguity conservative branch."""
from research.lab.strategy_campaign_bt.campaign.engine import transition
from research.lab.strategy_campaign_bt.campaign.models import Campaign
from research.lab.strategy_campaign_bt.data.models import Bar
from research.lab.strategy_campaign_bt.execution.fills import resolve_bar
from research.lab.strategy_campaign_bt.state.models import CampaignLifecycle


def test_lifecycle_guards():
    c = Campaign(campaign_id="C1", symbol="S", side="LONG")
    transition(c, CampaignLifecycle.WORKING.value)
    transition(c, CampaignLifecycle.OPEN.value)
    try:
        transition(c, CampaignLifecycle.PLANNED.value)
        raise AssertionError("must reject")
    except ValueError:
        pass


def test_ambiguous_bar_is_not_favorable():
    bar = Bar(idx=0, ts=0, open=100, high=120, low=90, close=105)
    assert resolve_bar("LONG", bar, 100, 95, 115) == "ORDER_AMBIGUOUS"
