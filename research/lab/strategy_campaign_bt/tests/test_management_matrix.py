"""Matrix: invalidate > add; regime flip alone never exits; target = compare."""
from research.lab.strategy_campaign_bt.management.matrix import (
    decide, regime_flip_only)
from research.lab.strategy_campaign_bt.playbooks.base import ManagementEvent
from research.lab.strategy_campaign_bt.state.models import ManagementAction


def test_matrix():
    acts = decide(ManagementEvent.ORIGINAL_THESIS_INVALID.value)
    assert ManagementAction.EXIT.value in acts
    assert ManagementAction.CANCEL_PENDING.value in acts
    weak = decide(ManagementEvent.CONTINUATION_WEAKENED.value)
    assert weak == [ManagementAction.HOLD.value]
    assert regime_flip_only() == [ManagementAction.HOLD.value]
    tgt = decide(None, target_reached=True)
    assert ManagementAction.EXIT.value in tgt and len(tgt) > 1  # compare, no auto exit
