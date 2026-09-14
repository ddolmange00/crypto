"""P2-D0-c: the manage tick resolves the position's BIRTH cell for the durable decision record.

The tick stamps WHOSE position it managed so the decision journal can attribute a loss to a weapon
without the reap-prone ``scenarios`` join. Pinned here:

* the axes come from the BIRTH facts — the IMMUTABLE ENTRY ORDER FACTS first
  (``birth_strategy_id`` / ``birth_style`` / ``birth_regime``, the same source ``learn/exit_review``
  reads), with the live scenario candidate as a LEGACY-ONLY fallback (HF-2 item 5b: the scenario row
  is reaper-eligible, so sourcing the cell there erased the axes for exactly the closed positions
  attribution cares about) — and NEVER the current regime, which is the ADD *re-approval* key and
  would relabel a position mid-flight;
* fail-soft: a reaped scenario / an unstamped birth regime / a malformed candidate yields ``None``
  (the record then carries no cell axes) instead of a guess;
* a drift lock on the two durable attribute names the resolver reads.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.storage.effect_store import OpenProtectedPosition
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

_resolve = ManageExecutionPipeline._birth_cell_key


def _stored(strategy_id="A6_breakdown_short_swing", style="swing"):
    return SimpleNamespace(
        candidate=SimpleNamespace(strategy_id=strategy_id, style=style)
    )


def _position(
    birth_regime="trend",
    position_side=Side.SHORT,
    birth_strategy_id=None,
    birth_style=None,
):
    # ``birth_strategy_id`` / ``birth_style`` default to None = a LEGACY entry whose order facts
    # predate the stamp, which is the case that still falls back to the scenario candidate.
    return SimpleNamespace(
        birth_regime=birth_regime,
        position_side=position_side,
        birth_strategy_id=birth_strategy_id,
        birth_style=birth_style,
    )


def test_the_resolver_reads_durable_attribute_names_that_actually_exist():
    # Drift lock: the resolver reads these two off the durable position row. A rename would otherwise
    # silently degrade every future record to "no cell" (a stub-only test would keep passing).
    fields = {f.name for f in dataclasses.fields(OpenProtectedPosition)}
    assert {
        "birth_regime",
        "birth_strategy_id",
        "birth_style",
        "position_side",
    } <= fields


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


def test_the_durable_order_facts_win_over_the_reap_prone_scenario_row():
    # HF-2 item 5b: with the axes stamped on the entry order facts, a REAPED scenario no longer erases
    # the attribution cell — and the order facts take precedence over a (possibly stale) scenario row.
    assert _resolve(
        None,
        _position(birth_strategy_id="B3_range_fade_long_scalp", birth_style="scalp"),
    ) == CellKey(
        strategy_id="B3_range_fade_long_scalp",
        regime="trend",
        side=Side.SHORT,
        style="scalp",
    )
    key = _resolve(
        _stored(strategy_id="stale_from_scenario", style="swing"),
        _position(birth_strategy_id="B3_range_fade_long_scalp", birth_style="scalp"),
    )
    assert key.strategy_id == "B3_range_fade_long_scalp"
    assert key.style == "scalp"


def test_a_reaped_scenario_with_no_durable_axes_yields_no_cell():
    # The legacy case is unchanged: nothing to read anywhere -> no cell (never a guess).
    assert _resolve(None, _position()) is None


def test_an_unstamped_birth_regime_yields_no_cell():
    assert _resolve(_stored(), _position(birth_regime=None)) is None


def test_a_malformed_candidate_yields_no_cell():
    assert _resolve(SimpleNamespace(), _position()) is None  # no candidate attribute
    assert _resolve(_stored(strategy_id="   "), _position()) is None
    assert _resolve(_stored(style=None), _position()) is None
