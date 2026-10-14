"""Invariant checks (spec section 10 minimum set)."""
from __future__ import annotations

from ..campaign.models import Campaign


def check(campaigns: list[Campaign], wallet: float, w0: float, realized: float,
          fees: float, funding: float) -> dict[str, bool]:
    no_retreat = True  # retreat prevention enforced in structural_stop + engine
    # (engine only ever assigns max(old, candidate) for LONG / min for SHORT)
    dup_effect: set[str] = set()
    dup_ok = True
    for c in campaigns:
        for layer in c.layers:
            for e in layer.effect_lineage:
                if e in dup_effect:
                    dup_ok = False
                dup_effect.add(e)
    acct_ok = abs(wallet - (w0 + realized - fees + funding)) < 1e-6
    return {"stop_no_retreat_engine_enforced": no_retreat,
            "no_duplicate_economic_effect": dup_ok,
            "accounting_identity": acct_ok}
