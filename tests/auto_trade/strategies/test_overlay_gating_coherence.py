"""Cross-layer coherence of the overlay gate (03 detector vs 04 blueprint).

Overlay policy is declared in two independent places and enforced in two independent places:

  * 03 — ``weapons/<id>/detectors.py::_BLOCKED_OVERLAYS`` (opt-OUT: listed overlays abstain).
  * 04 — ``weapons/<id>/blueprint.py::allowed_overlays`` (opt-IN: unlisted overlays DEFER).

Nothing forced those two to agree, and the failure mode is SILENT: a blueprint that declares it can
trade through an overlay is a no-op whenever its own detector already abstains on that overlay, so
the weapon looks enabled and never fires. That is the S2 this module makes detectable, plus the
guarantee that the observe-only demotion (``OBSERVE_ONLY_OVERLAYS``) is honoured at BOTH layers
rather than one.
"""

from __future__ import annotations

import importlib
import inspect

import pytest

from auto_trade.app.composition import discover_weapon_manifests
from auto_trade.market_data.models import (
    MarketOverlay,
    OBSERVE_ONLY_OVERLAYS,
    gating_overlays,
)


def _manifests():
    return discover_weapon_manifests()


def _detector_modules(manifest):
    """The distinct modules that define this weapon's detectors (where ``_BLOCKED_OVERLAYS`` lives)."""
    return {
        importlib.import_module(type(detector).__module__) for detector in manifest.detectors
    }


def _declared_blocked(manifest) -> frozenset:
    blocked: set = set()
    for module in _detector_modules(manifest):
        blocked |= set(getattr(module, "_BLOCKED_OVERLAYS", frozenset()))
    return frozenset(blocked)


def _declared_allowed(manifest) -> frozenset:
    declared = getattr(manifest.blueprint, "allowed_overlays", frozenset())
    return frozenset(declared) if isinstance(declared, (frozenset, set)) else frozenset()


@pytest.mark.parametrize("manifest", _manifests(), ids=lambda item: item.strategy_id)
def test_blueprint_never_allows_an_overlay_its_own_detector_blocks(manifest):
    """04 must not declare an overlay that 03 vetoes — that pairing is unreachable, not permissive.

    This is the drift detector the previous slice found missing: RF4 declares
    ``allowed_overlays={DERIVATIVE_DISLOCATION}`` AND omits it from ``_BLOCKED_OVERLAYS``, which is
    the coherent form. Declaring it in 04 while leaving it blocked in 03 would silently do nothing.
    """
    contradiction = _declared_allowed(manifest) & _declared_blocked(manifest)
    assert not contradiction, (
        f"{manifest.strategy_id}: blueprint allows overlays its detector blocks: "
        f"{sorted(item.value for item in contradiction)}"
    )


@pytest.mark.parametrize("manifest", _manifests(), ids=lambda item: item.strategy_id)
def test_observe_only_overlays_gate_at_neither_layer(manifest):
    """A demoted overlay must never abstain (03) nor DEFER (04) for ANY weapon.

    Both layers route through ``gating_overlays``, so this asserts the funnel actually covers every
    weapon's declared set — including the ones that declare ``frozenset(MarketOverlay)``.
    """
    assert not gating_overlays(OBSERVE_ONLY_OVERLAYS, _declared_blocked(manifest))
    # 04 side: "undeclared" is the complement of allowed_overlays (scenario/materializer.py).
    undeclared = frozenset(MarketOverlay) - _declared_allowed(manifest)
    assert not gating_overlays(OBSERVE_ONLY_OVERLAYS, undeclared)


@pytest.mark.parametrize("manifest", _manifests(), ids=lambda item: item.strategy_id)
def test_detectors_gate_only_through_the_demotion_funnel(manifest):
    """No weapon may read ``market_conditions.overlays`` outside ``gating_overlays``.

    A raw ``overlays & _BLOCKED_OVERLAYS`` (or the older blanket ``if overlays:``) bypasses
    ``OBSERVE_ONLY_OVERLAYS`` entirely, which is precisely how a demotion decision would end up
    honoured in some weapons and ignored in others. Source-level because the bypass is invisible at
    runtime unless the exact overlay happens to be active in a test.
    """
    for module in _detector_modules(manifest):
        source = inspect.getsource(module)
        for line in source.splitlines():
            if "market_conditions.overlays" not in line or line.lstrip().startswith("#"):
                continue
            assert "gating_overlays(" in line, (
                f"{manifest.strategy_id} ({module.__name__}) gates on overlays outside the "
                f"demotion funnel: {line.strip()!r}"
            )
