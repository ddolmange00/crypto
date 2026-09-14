"""Reusable, unregistered N5 detector over a measured macro-lead relation.

The detector is deliberately not part of an active weapon manifest.  It is the tested judgment
boundary for Route-B: once forward evidence establishes a predictive component/horizon, a weapon
may instantiate it without inventing a second sign convention or bypassing StrategyOpinion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Optional

from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.models import EvidenceGroup, Side, SignalDetection
from auto_trade.strategies.primitives import clamp01, detection, integer_parameter, parameter


@dataclass(frozen=True)
class MacroLeadRelationDetector:
    detector_id: str
    strategy_id: str
    evidence_group: EvidenceGroup = EvidenceGroup.CROSS_ASSET_MACRO
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        fact = context.macro_relation
        if fact is None or not fact.usable:
            return None
        minimum_samples = integer_parameter(
            context, "macro_relation_min_samples", 20, lower=2, upper=100000
        )
        minimum_lag = integer_parameter(
            context, "macro_relation_min_lead_steps", 1, lower=1, upper=100
        )
        minimum_correlation = parameter(
            context,
            "macro_relation_min_abs_correlation",
            0.2,
            lower=0.0,
            upper=1.0,
            lower_inclusive=True,
        )
        return_scale = parameter(
            context,
            "macro_relation_return_scale",
            0.001,
            lower=0.0,
            upper=1.0,
        )
        eligible = [
            relation
            for relation in fact.relations.values()
            if relation.sample_count >= minimum_samples
            and relation.macro_lead_steps >= minimum_lag
            and abs(relation.lead_correlation) >= minimum_correlation
        ]
        if not eligible:
            return None
        relation = max(
            eligible,
            key=lambda item: (
                abs(item.lead_correlation),
                item.sample_count,
                item.component,
            ),
        )
        expected_return = relation.beta * relation.latest_macro_return
        if expected_return == 0.0:
            return None
        side = Side.LONG if expected_return > 0.0 else Side.SHORT
        strength = clamp01(abs(expected_return) / return_scale)
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=abs(relation.lead_correlation),
            facts={
                "relation_revision": fact.revision,
                "component": relation.component,
                "kind": relation.kind,
                "sample_count": relation.sample_count,
                "correlation": relation.correlation,
                "beta": relation.beta,
                "macro_lead_steps": relation.macro_lead_steps,
                "lead_correlation": relation.lead_correlation,
                "residual_zscore": relation.residual_zscore,
                "latest_macro_return": relation.latest_macro_return,
                "latest_crypto_return": relation.latest_crypto_return,
                "expected_crypto_return": expected_return,
                "relation_as_of": fact.as_of.isoformat(),
                "last_paired_at": relation.last_paired_at.isoformat(),
            },
            reason="rolling_macro_lead_relation",
            anchor_id=None,
            invalidation_hint="macro_relation_revision_changed",
            ttl_seconds=300,
        )


__all__ = ["MacroLeadRelationDetector"]
