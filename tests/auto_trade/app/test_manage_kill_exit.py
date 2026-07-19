"""Slice 42i-h kill-exit axis: AuthorityKillExitSource invariants (건의 2026-07-19-01 dormant seam).

The 건의 처분표 is pending 대표님 approval, so the ONLY guaranteed behavior is that the axis is
byte-identical dormant by default and that the forbidden reasons (freq-kill + system-degradation) can
NEVER demand a flatten. These tests lock:
  (1) an empty allowlist never demands exit (현행 거동 불변), no matter the active kill;
  (2) ``entry_rate:`` is hard-거부 even when placed in the allowlist (freq-kill flatten 영구 금지);
  (3) every system-degradation reason is hard-거부 even when allowlisted;
  (4) an approved ``drawdown:`` reason DOES demand exit and drives KILL_EXIT_REQUIRED (P1) -> FULL_EXIT
      through the existing hard classifier + resolver (the consumption path is unchanged).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.app.manage_execution import AuthorityKillExitSource
from auto_trade.infra.kill import AuthorityVersionSnapshot
from auto_trade.manage.classifier import classify_hard_situations
from auto_trade.manage.models import ManageAction, Priority, Situation
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.manage.priority import resolve_manage_action
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)


class _FakeAuthority:
    """A read-only stand-in for AuthorityVersionStore that returns a fixed durable snapshot."""

    def __init__(self, *, kill_entries: bool, kill_reason: str) -> None:
        self._snapshot = AuthorityVersionSnapshot(
            kill_entries=kill_entries,
            kill_epoch=1,
            portfolio_version=1,
            bracket_version="bracket-v1",
            health_version="health-v1",
            kill_reason=kill_reason,
        )
        self.reads = 0

    def read(self) -> AuthorityVersionSnapshot:
        self.reads += 1
        return self._snapshot


_SYSTEM_DEGRADATION_REASONS = [
    "recovery:failed",
    "worker_critical:scanner",
    "reducer_unavailable",
    "authority_facts_invalid:equity",
    "authority_store_unreadable",
    "authority_uninitialized",
]


# --------------------------------------------------------------- (1) dormant default


def test_empty_allowlist_never_demands_exit_and_never_reads() -> None:
    authority = _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit")
    source = AuthorityKillExitSource(authority)  # empty allowlist (default)
    assert source.exit_required("BTCUSDT", NOW) is False
    # Dormant short-circuit: an empty allowlist returns False WITHOUT touching the durable authority.
    assert authority.reads == 0


def test_empty_allowlist_ignores_every_reason() -> None:
    source = AuthorityKillExitSource(_FakeAuthority(kill_entries=True, kill_reason="daily_loss:2026-07-19"))
    assert source.exit_required("ETHUSDT", NOW) is False


# --------------------------------------------------------------- (2) entry_rate hard-거부


def test_entry_rate_is_ignored_even_when_allowlisted() -> None:
    # An operator who (wrongly) allowlists entry_rate AND drawdown must still never flatten on a
    # freq-kill: the code-hard veto wins over the allowlist.
    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="entry_rate:6/10m"),
        exit_reason_prefixes=frozenset({"entry_rate:", "drawdown:"}),
    )
    assert source.exit_required("BTCUSDT", NOW) is False


# --------------------------------------------------------------- (3) system-degradation hard-거부


@pytest.mark.parametrize("reason", _SYSTEM_DEGRADATION_REASONS)
def test_system_degradation_reasons_are_hard_rejected(reason) -> None:
    # Even if an operator allowlists the exact namespace, a degradation kill never flattens.
    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason=reason),
        exit_reason_prefixes=frozenset({reason, "drawdown:"}),
    )
    assert source.exit_required("BTCUSDT", NOW) is False


# --------------------------------------------------------------- (4) approved drawdown -> P1 FULL_EXIT


def test_approved_drawdown_demands_exit() -> None:
    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit"),
        exit_reason_prefixes=frozenset({"drawdown:"}),
    )
    assert source.exit_required("BTCUSDT", NOW) is True


def test_approved_drawdown_only_when_kill_active() -> None:
    # kill cleared (kill_entries False) -> no exit demand even with an allowlisted reason string.
    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=False, kill_reason="drawdown:limit"),
        exit_reason_prefixes=frozenset({"drawdown:"}),
    )
    assert source.exit_required("BTCUSDT", NOW) is False


def test_kill_exit_required_true_resolves_to_full_exit_p1() -> None:
    # The source's True feeds ManageFrame.kill_exit_required; the EXISTING hard classifier + resolver
    # turn it into KILL_EXIT_REQUIRED (P1) -> FULL_EXIT (the flatten-directive consumption path is
    # covered by tests/auto_trade/manage/test_service.py::test_kill_exit_resolves_to_a_flatten_directive).
    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit"),
        exit_reason_prefixes=frozenset({"drawdown:"}),
    )
    position = PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
        current_stop=95.0,
        liquidation_guard_price=90.0,  # set + not breached, so no P0 preempts the P1 kill
    )
    frame = ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=100.0,
        kill_exit_required=source.exit_required("BTCUSDT", NOW),
        protected_quantity=1.0,
        position=position,
    )
    facts = classify_hard_situations(frame)
    assert Situation.KILL_EXIT_REQUIRED in {fact.situation for fact in facts}
    decision = resolve_manage_action("pos-1", "frame-1", 3, facts)
    assert decision.situation is Situation.KILL_EXIT_REQUIRED
    assert decision.priority is Priority.P1_HARD_INVALIDATION
    assert decision.action is ManageAction.FULL_EXIT


def test_forbidden_prefix_in_allowlist_warns(caplog) -> None:
    import logging

    with caplog.at_level(logging.WARNING):
        AuthorityKillExitSource(
            _FakeAuthority(kill_entries=False, kill_reason=""),
            exit_reason_prefixes=frozenset({"entry_rate:"}),
        )
    assert any("forbidden" in record.message for record in caplog.records)
