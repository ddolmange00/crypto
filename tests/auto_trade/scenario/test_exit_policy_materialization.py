"""S6 — the materializer stamps a signal-driven ExitPolicy from the weapon's declaration + context.

_build_exit_policy derives style (S5) from the birth-frame regime/overlays and reads structural_ceiling
from the weapon's first target, while thesis_kind + runner_fraction come from the weapon (blueprint
class attrs). An un-declared weapon yields None (the price-target path is kept — graceful rollout).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from auto_trade.observe.models import MarketOverlay
from auto_trade.scenario.materializer import _build_exit_policy
from auto_trade.scenario.models import ExitStyle, PriceBand, ThesisKind

_CEILING = PriceBand(low=108.0, high=112.0, reference=110.0)


def _blueprint(thesis_kind=ThesisKind.CONTINUATION, runner_fraction=0.35):
    return SimpleNamespace(thesis_kind=thesis_kind, runner_fraction=runner_fraction)


def _candidate(*, has_target=True, style="swing"):
    targets = (SimpleNamespace(band=_CEILING),) if has_target else ()
    return SimpleNamespace(payoff=SimpleNamespace(targets=targets), style=style)


def _snapshot(overlays=frozenset()):
    return SimpleNamespace(
        market_conditions=SimpleNamespace(primary_regime=None, overlays=overlays)
    )


def test_declared_fields_pass_through_and_ceiling_comes_from_the_target() -> None:
    policy = _build_exit_policy(_blueprint(runner_fraction=0.35), _candidate(), _snapshot())
    assert policy.thesis_kind is ThesisKind.CONTINUATION
    assert policy.runner_fraction == pytest.approx(0.35)
    assert policy.structural_ceiling == _CEILING  # the weapon's first target = the fair-value coord


@pytest.mark.parametrize(
    "manifest_style, vol_shock, expected_style",
    [
        # swing/day weapons are HTF-backed by their entry conditions -> patient SWING when calm.
        ("swing", False, ExitStyle.SWING),
        ("day", False, ExitStyle.SWING),
        # a scalp weapon rides a burst/fade -> aggressive SCALP.
        ("scalp", False, ExitStyle.SCALP),
        # VOL_SHOCK forces SCALP even for a swing/day weapon.
        ("swing", True, ExitStyle.SCALP),
        ("day", True, ExitStyle.SCALP),
    ],
)
def test_style_is_derived_from_manifest_style_and_volatility(
    manifest_style, vol_shock, expected_style
) -> None:
    # 2026-07-22 라이브 실사고: swing weapon이 regime 'transition'서 scalp 받아 과축소 → 무기 manifest
    # 스타일 기반 판정으로 교체(swing/day=SWING·scalp=SCALP·vol_shock=SCALP).
    overlays = frozenset({MarketOverlay.VOL_SHOCK}) if vol_shock else frozenset()
    policy = _build_exit_policy(
        _blueprint(), _candidate(style=manifest_style), _snapshot(overlays=overlays)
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
