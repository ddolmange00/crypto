"""S6 — the materializer stamps a signal-driven ExitPolicy from the weapon's declaration + context.

_build_exit_policy derives style (S5) from the birth-frame regime/overlays and reads structural_ceiling
from the weapon's first target, while thesis_kind + runner_fraction come from the weapon (blueprint
class attrs). An un-declared weapon yields None (the price-target path is kept — graceful rollout).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from auto_trade.observe.models import MarketOverlay, MarketRegime
from auto_trade.scenario.materializer import _build_exit_policy
from auto_trade.scenario.models import ExitStyle, PriceBand, ThesisKind

_CEILING = PriceBand(low=108.0, high=112.0, reference=110.0)


def _blueprint(thesis_kind=ThesisKind.CONTINUATION, runner_fraction=0.35):
    return SimpleNamespace(thesis_kind=thesis_kind, runner_fraction=runner_fraction)


def _candidate(*, has_target=True):
    targets = (SimpleNamespace(band=_CEILING),) if has_target else ()
    return SimpleNamespace(payoff=SimpleNamespace(targets=targets))


def _snapshot(regime=MarketRegime.TREND, overlays=frozenset()):
    return SimpleNamespace(
        market_conditions=SimpleNamespace(primary_regime=regime, overlays=overlays)
    )


def test_declared_fields_pass_through_and_ceiling_comes_from_the_target() -> None:
    policy = _build_exit_policy(_blueprint(runner_fraction=0.35), _candidate(), _snapshot())
    assert policy.thesis_kind is ThesisKind.CONTINUATION
    assert policy.runner_fraction == pytest.approx(0.35)
    assert policy.structural_ceiling == _CEILING  # the weapon's first target = the fair-value coord


@pytest.mark.parametrize(
    "thesis_kind, regime, overlays, expected_style",
    [
        # SWING only when a CONTINUATION thesis is confirmed by a live TREND regime AND vol is calm.
        (ThesisKind.CONTINUATION, MarketRegime.TREND, frozenset(), ExitStyle.SWING),
        (ThesisKind.CONTINUATION, MarketRegime.RANGE, frozenset(), ExitStyle.SCALP),
        (ThesisKind.CONTINUATION, MarketRegime.TRANSITION, frozenset(), ExitStyle.SCALP),
        # a CONTINUATION trend under a vol shock -> fast SCALP
        (ThesisKind.CONTINUATION, MarketRegime.TREND, frozenset({MarketOverlay.VOL_SHOCK}), ExitStyle.SCALP),
        # MOMENTUM burst / MEAN_REVERSION fade never qualify as trend-aligned -> SCALP (even in TREND)
        (ThesisKind.MOMENTUM, MarketRegime.TREND, frozenset(), ExitStyle.SCALP),
        (ThesisKind.MEAN_REVERSION, MarketRegime.TREND, frozenset(), ExitStyle.SCALP),
    ],
)
def test_style_is_derived_from_context(thesis_kind, regime, overlays, expected_style) -> None:
    policy = _build_exit_policy(
        _blueprint(thesis_kind=thesis_kind), _candidate(), _snapshot(regime, overlays)
    )
    assert policy.style is expected_style


def test_undeclared_weapon_yields_no_exit_policy() -> None:
    # no thesis_kind attr -> None (price-target path kept)
    assert _build_exit_policy(SimpleNamespace(), _candidate(), _snapshot()) is None
    # a non-ThesisKind value -> None
    assert _build_exit_policy(_blueprint(thesis_kind="momentum"), _candidate(), _snapshot()) is None
    # a bool runner_fraction (would pass isinstance int) -> None
    assert _build_exit_policy(_blueprint(runner_fraction=True), _candidate(), _snapshot()) is None


def test_no_target_leaves_ceiling_none() -> None:
    policy = _build_exit_policy(_blueprint(), _candidate(has_target=False), _snapshot())
    assert policy.structural_ceiling is None
