"""N5 relation detector stays on StrategyOpinion evidence semantics and outside the active roster."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from auto_trade.market_data.macro_relation import MacroRelationEstimate, MacroRelationFact
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.macro_relation_detector import MacroLeadRelationDetector
from auto_trade.strategies.models import EvidenceGroup, Side
from tests.auto_trade.setup.test_materializer import NOW, _book, _snapshot
from tests.auto_trade.strategies.test_requirements import _spec


def _fact(*, lag=1, beta=1.5, macro_return=0.002) -> MacroRelationFact:
    estimate = MacroRelationEstimate(
        component="SPY",
        kind="etf",
        sample_count=40,
        correlation=0.6,
        beta=beta,
        macro_lead_steps=lag,
        lead_correlation=0.7,
        residual_zscore=0.1,
        latest_macro_return=macro_return,
        latest_crypto_return=0.001,
        first_paired_at=NOW - timedelta(days=1),
        last_paired_at=NOW - timedelta(minutes=2),
    )
    return MacroRelationFact(
        symbol="BTCUSDT",
        as_of=NOW - timedelta(seconds=1),
        window_start=NOW - timedelta(days=3),
        usable=True,
        reason="observed",
        revision="relation-v1",
        relations={"SPY": estimate},
    )


def _context(fact) -> DetectionContext:
    spec = replace(
        _spec(field_requirements=(), candle_requirements=()),
        parameters={
            "macro_relation_min_samples": 20.0,
            "macro_relation_min_lead_steps": 1.0,
            "macro_relation_min_abs_correlation": 0.2,
            "macro_relation_return_scale": 0.001,
        },
    )
    return DetectionContext(
        _snapshot(),
        _book(),
        spec,
        NOW,
        macro_relation=fact,
    )


def test_detector_orients_dynamic_beta_times_macro_impulse_without_an_anchor() -> None:
    detection = MacroLeadRelationDetector("macro_lead", "requirements").evaluate(
        _context(_fact())
    )

    assert detection is not None
    assert detection.side is Side.LONG
    assert detection.evidence_group is EvidenceGroup.CROSS_ASSET_MACRO
    assert detection.anchor_hints == ()
    assert detection.facts["relation_revision"] == "relation-v1"
    assert detection.facts["expected_crypto_return"] > 0.0


def test_detector_refuses_contemporaneous_or_unmeasured_relation() -> None:
    detector = MacroLeadRelationDetector("macro_lead", "requirements")
    assert detector.evaluate(_context(_fact(lag=0))) is None
    assert detector.evaluate(_context(None)) is None


def test_negative_dynamic_relation_orients_short_without_a_fixed_spy_sign() -> None:
    detection = MacroLeadRelationDetector("macro_lead", "requirements").evaluate(
        _context(_fact(beta=-1.0, macro_return=0.002))
    )

    assert detection is not None and detection.side is Side.SHORT
