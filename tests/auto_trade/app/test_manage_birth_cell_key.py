"""P2-D0-c: the manage tick resolves the position's BIRTH cell for the durable decision record.

The tick stamps WHOSE position it managed so the decision journal can attribute a loss to a weapon
without the reap-prone ``scenarios`` join. Pinned here:

* the axes come from the BIRTH facts (scenario candidate + the regime bound at OPEN + the position
  side) — NOT the current regime, which is the ADD *re-approval* key and would relabel a position
  mid-flight;
* fail-soft: a reaped scenario / an unstamped birth regime / a malformed candidate yields ``None``
  (the record then carries no cell axes) instead of a guess;
* a drift lock on the two durable attribute names the resolver reads.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.infra.effect_store import OpenProtectedPosition
from auto_trade.scenario.edge import CellKey
from auto_trade.strategy.models import Side

_resolve = ManageExecutionPipeline._birth_cell_key


def _stored(strategy_id="A6_breakdown_short_swing", style="swing"):
    return SimpleNamespace(
        candidate=SimpleNamespace(strategy_id=strategy_id, style=style)
    )


def _position(birth_regime="trend", position_side=Side.SHORT):
    return SimpleNamespace(birth_regime=birth_regime, position_side=position_side)


def test_the_resolver_reads_durable_attribute_names_that_actually_exist():
    # Drift lock: the resolver reads these two off the durable position row. A rename would otherwise
    # silently degrade every future record to "no cell" (a stub-only test would keep passing).
    fields = {f.name for f in dataclasses.fields(OpenProtectedPosition)}
    assert {"birth_regime", "position_side"} <= fields


def test_the_birth_cell_is_the_scenario_candidate_plus_the_open_regime_and_side():
    assert _resolve(_stored(), _position()) == CellKey(
        strategy_id="A6_breakdown_short_swing",
        regime="trend",
        side=Side.SHORT,
        style="swing",
    )


def test_the_birth_regime_is_used_not_the_current_one():
    # The position was opened in "transition"; the market may now be "trend". Attribution must stay
    # pinned to the open — otherwise the same trade's loss lands in a different cell over its life.
    key = _resolve(_stored(), _position(birth_regime="transition"))
    assert key.regime == "transition"


def test_a_reaped_scenario_yields_no_cell():
    assert _resolve(None, _position()) is None


def test_an_unstamped_birth_regime_yields_no_cell():
    assert _resolve(_stored(), _position(birth_regime=None)) is None


def test_a_malformed_candidate_yields_no_cell():
    assert _resolve(SimpleNamespace(), _position()) is None  # no candidate attribute
    assert _resolve(_stored(strategy_id="   "), _position()) is None
    assert _resolve(_stored(style=None), _position()) is None
