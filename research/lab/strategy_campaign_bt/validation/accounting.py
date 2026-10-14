"""Campaign-vs-account reconciliation (partial closes stay inside campaign)."""
from __future__ import annotations

from ..campaign.models import Campaign


def reconcile(campaigns: list[Campaign]) -> dict:
    camp_pnl = sum(c.realized_pnl for c in campaigns)
    camp_fees = sum(c.fees_paid for c in campaigns)
    n_partial_legs = sum(
        1 for c in campaigns for layer in c.layers
        for e in layer.effect_lineage if ":PARTIAL" in e)
    return {"campaign_realized": camp_pnl, "campaign_fees": camp_fees,
            "partial_legs": n_partial_legs,
            "note": "partials are not independent trades (campaign-level only)"}
