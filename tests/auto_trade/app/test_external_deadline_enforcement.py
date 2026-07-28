"""The EXTERNAL EVENT clock is enforced, and only for the weapon that declares one.

The 2026-07-22 churn fix suppresses BOTH clock exits (SCENARIO_EXPIRED, TIME_BUDGET_EXHAUSTED) for
any scenario that declares a signal-driven ``exit_policy`` — correctly, because a position's own age
must not flush a still-valid thesis. An OUTSIDE event is a different class: an option settles and
the max-pain pin the thesis rests on stops existing at that instant. ``ExitPolicy.external_deadline_at``
is how a weapon declares that line, and these tests prove (a) it actually reaches the classifier and
(b) every weapon that declares no such clock is byte-identical to before.

Scope note, honestly stated: what this enforces is that the SITUATION fires. Whether it converts to
a FULL_EXIT or softens to the runner trail is the shared priority lattice's decision (S3, 2026-07-25
"무효화선이 진짜 손절선") and this weapon does not special-case it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from auto_trade.scenario.blueprint import ScenarioBlueprint
from auto_trade.scenario.models import ExitPolicy, ExitStyle, ThesisKind
from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_execution import (
    _WATERMARK,
    _manage_pipeline,
    _mark_snapshot,
)
from tests.auto_trade.scan_fixtures import BASE


def test_exactly_one_weapon_declares_an_external_clock() -> None:
    """Declaration-side byte-identity: every other blueprint keeps the base ``None`` hook.

    A weapon that grew an external clock by accident would silently re-arm the clock exits the
    2026-07-22 churn fix removed, so the roster is asserted explicitly rather than assumed.
    """
    from tests.auto_trade.weapon_fixtures import manifests

    declaring = {
        manifest.strategy_id
        for manifest in manifests()
        if type(manifest.blueprint).resolve_external_deadline
        is not ScenarioBlueprint.resolve_external_deadline
    }
    assert declaring == {"R_gex_reversal_scalp"}


def test_the_base_hook_declares_no_clock() -> None:
    assert ScenarioBlueprint.resolve_external_deadline(object(), object()) is None


def _policy(**overrides) -> ExitPolicy:
    payload = dict(
        thesis_kind=ThesisKind.MEAN_REVERSION,
        style=ExitStyle.SCALP,
        runner_fraction=0.3,
    )
    payload.update(overrides)
    return ExitPolicy(**payload)


def _run_with_policy(tmp_path, monkeypatch, caplog, policy):
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 64500.0))
    stored = assembled.scenario_store.active_scenarios(BASE)[0]
    rewired = replace(
        stored,
        candidate=replace(
            stored.candidate,
            payoff=replace(stored.candidate.payoff, exit_policy=policy),
        ),
    )
    pipeline = _manage_pipeline(assembled)
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (rewired,),
    )
    with caplog.at_level("INFO", logger="auto_trade.app.manage_execution"):
        report = pipeline.run_once(_WATERMARK)
    return report, caplog.text


def test_a_passed_external_deadline_fires_the_time_budget_situation(
    tmp_path, monkeypatch, caplog
) -> None:
    """Settlement is behind us: the clock must fire despite the signal-driven suppression."""
    passed = _policy(external_deadline_at=_WATERMARK - timedelta(minutes=1))
    report, text = _run_with_policy(tmp_path, monkeypatch, caplog, passed)

    assert report.position_errors == ()
    assert "time_budget_exhausted" in text


def test_a_future_external_deadline_does_not_fire(tmp_path, monkeypatch, caplog) -> None:
    ahead = _policy(external_deadline_at=_WATERMARK + timedelta(hours=3))
    report, text = _run_with_policy(tmp_path, monkeypatch, caplog, ahead)

    assert report.position_errors == ()
    assert "time_budget_exhausted" not in text


def test_a_weapon_without_an_external_clock_keeps_the_churn_suppression(
    tmp_path, monkeypatch, caplog
) -> None:
    """The 18-weapon path: a signal-driven policy with no external clock never time-budgets.

    This is the byte-identical guarantee — the position's own age is still not allowed to kill it,
    no matter how long the tick watermark sits past ``first_fill + max_holding_seconds``.
    """
    report, text = _run_with_policy(tmp_path, monkeypatch, caplog, _policy())

    assert report.position_errors == ()
    assert "time_budget_exhausted" not in text


def test_the_external_deadline_ignores_the_fill_time_and_the_holding_budget(
    tmp_path, monkeypatch, caplog
) -> None:
    """No grace: the event does not wait for our fill, so a late entry gets less time, not more.

    The scenario's own ``max_holding_seconds`` is left LARGE here — if the deadline were being
    derived from ``first_fill + budget`` (the legacy path) nothing would fire.
    """
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 64500.0))
    stored = assembled.scenario_store.active_scenarios(BASE)[0]
    rewired = replace(
        stored,
        candidate=replace(
            stored.candidate,
            payoff=replace(
                stored.candidate.payoff,
                max_holding_seconds=30 * 24 * 3600,  # a month of budget…
                exit_policy=_policy(
                    external_deadline_at=_WATERMARK - timedelta(seconds=1)  # …but the event passed
                ),
            ),
        ),
    )
    pipeline = _manage_pipeline(assembled)
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (rewired,),
    )
    with caplog.at_level("INFO", logger="auto_trade.app.manage_execution"):
        report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert "time_budget_exhausted" in caplog.text
