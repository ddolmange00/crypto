"""Kill-exit axis (42i-h + 건의 2026-07-20 판정): AuthorityKillExitSource 3-disposition invariants.

exit-axis 처분표 (the APPROVED policy this source's defaults encode — SSOT = ``infra/kill.py``):
  * ``manual:``    FLATTENs on demand (operator kill CLI) — released by ``clear_manual``;
  * ``daily_loss:``FLATTENs (2026-07-26 승격) — released by ``release_prefix`` on the next KST day;
  * ``drawdown:``  stays DORMANT but is SHADOW-observed (would-flatten counterfactual) — it has NO
    release path, so it may not hold flatten authority (2026-07-27 철회, KILL-2 규율);
  * the 7 forbidden reasons (freq-kill + system-degradation) can NEVER flatten (code-hard veto).

These tests lock:
  (1) an EXPLICIT empty allowlist/observe set never demands exit and never reads (dormant, opt-out);
  (2) ``entry_rate:`` is hard-거부 even when placed in the allowlist (freq-kill flatten 영구 금지);
  (3) every system-degradation reason is hard-거부 even when allowlisted;
  (4) an approved ``drawdown:`` reason (as a FLATTEN prefix) drives KILL_EXIT_REQUIRED (P1) -> FULL_EXIT
      through the existing hard classifier + resolver (the consumption path is unchanged);
  (5) the approved DEFAULTS: ``manual:`` flattens, ``drawdown:`` is observed-but-dormant, ``daily_loss:``
      is fully dormant, a flattening reason is never double-observed, and observe is FREE of the forbidden
      veto (record-only) while exit-require stays hard-vetoed.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from auto_trade.app.manage_execution import AuthorityKillExitSource, KillExitObservation
from auto_trade.infra.kill import AuthorityVersionSnapshot
from auto_trade.manage.classifier import classify_hard_situations
from auto_trade.manage.models import ManageAction, Priority, Situation
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.manage.priority import resolve_manage_action
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)


class _FakeAuthority:
    """A read-only stand-in for AuthorityVersionStore that returns a fixed durable snapshot."""

    def __init__(
        self, *, kill_entries: bool, kill_reason: str, manual_reason: str = ""
    ) -> None:
        self._snapshot = AuthorityVersionSnapshot(
            kill_entries=kill_entries,
            kill_epoch=1,
            portfolio_version=1,
            bracket_version="bracket-v1",
            health_version="health-v1",
            kill_reason=kill_reason,
            manual_reason=manual_reason,
        )
        self.reads = 0

    def read(self) -> AuthorityVersionSnapshot:
        self.reads += 1
        return self._snapshot


_SYSTEM_DEGRADATION_REASONS = [
    "recovery:failed",
    "worker_critical:scanner",
    # The LIVE reducer reason (kill.py::REDUCER_UNAVAILABLE_REASON). This entry used to be the
    # pre-namespace ``reducer_unavailable``, which ``AuthorityVersionStore`` rewrites onto the
    # namespaced form at construction (kill.py::_migrate_legacy_metric_reasons) — so the veto being
    # asserted here could never fire on any reason the store can actually hold. False comfort in
    # both the fixture and the veto set; both now use the reason the runtime really writes.
    "reducer:unavailable",
    "authority_facts_invalid:equity",
    "authority_store_unreadable",
    "authority_uninitialized",
]


# --------------------------------------------------------------- (1) dormant default


def test_empty_allowlist_never_demands_exit_and_never_reads() -> None:
    authority = _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit")
    source = AuthorityKillExitSource(
        authority, exit_reason_prefixes=frozenset(), observe_reason_prefixes=frozenset()
    )
    assert source.exit_required("BTCUSDT", NOW) is False
    assert source.observe_reason("BTCUSDT", NOW) is None
    # Dormant short-circuit: both empty sets return without touching the durable authority.
    assert authority.reads == 0


def test_empty_allowlist_ignores_every_reason() -> None:
    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="daily_loss:2026-07-19"),
        exit_reason_prefixes=frozenset(),
    )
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


# --------------------------------------------------- (5) 건의 2026-07-20 approved defaults (처분표)


def test_default_flatten_allowlist_is_manual_plus_daily_loss_only() -> None:
    # 처분표 (2026-07-27): the class DEFAULT flattens on ``manual:`` and ``daily_loss:`` — the two axes
    # with a reachable RELEASE path. #1 axis split: a real manual kill lives on the ``manual_reason``
    # axis (kill_reason empty), and it still flattens.
    manual = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="", manual_reason="manual:panic")
    )
    assert manual.exit_required("BTCUSDT", NOW) is True
    # A manual kill co-existing with a metric kill still flattens (both axes active).
    manual_over_metric = AuthorityKillExitSource(
        _FakeAuthority(
            kill_entries=True, kill_reason="drawdown:limit", manual_reason="manual:panic"
        )
    )
    assert manual_over_metric.exit_required("BTCUSDT", NOW) is True
    daily = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="daily_loss:2026-07-20")
    )
    assert daily.exit_required("BTCUSDT", NOW) is True
    assert daily.observe_reason("BTCUSDT", NOW) is None  # a real flatten is not a counterfactual
    # The code-hard veto is untouched: a freq-kill still never flattens.
    freq = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="entry_rate:9/10m")
    )
    assert freq.exit_required("BTCUSDT", NOW) is False


def test_drawdown_is_observed_not_flattened_until_its_release_path_exists() -> None:
    """KILL-2 규율 (2026-07-27 철회): 해제 경로 없는 축은 청산 권한을 갖지 못한다 — 그러나 측정은 켠 채로.

    ``drawdown:`` was promoted to a real flatten on 2026-07-26 with NO release path: it has no arm in
    :meth:`KillPolicy.release_prefix`, ``clear_metric_reason`` rejects it by design, and the portfolio
    peak is an all-time durable high-water mark — so recovery needs equity growth that needs trading
    that the kill blocks (교착: 수동 DB 수술 외 복구 불가). It is demoted back to the OBSERVE set, not
    deleted: the would-flatten counterfactual is the only evidence stream that can justify a future
    (release-path-first) promotion, and it executes nothing.
    """
    from auto_trade.infra.kill import KillFacts, KillPolicy
    from auto_trade.risk.models import RiskLimits

    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit")
    )
    assert source.exit_required("BTCUSDT", NOW) is False  # no flatten authority
    assert source.flatten_epoch("BTCUSDT", NOW) is None
    # ...but the counterfactual keeps accruing (측정을 끄지 않는다).
    assert source.observe_reason("BTCUSDT", NOW) == KillExitObservation(
        reason="drawdown:limit", kill_epoch=1
    )
    # WHY: no release arm exists for this axis, on ANY facts (drained windows, a new KST day).
    facts = KillFacts(
        daily_pnl=0.0,
        equity=1000.0,
        drawdown_fraction=0.0,
        entry_claims_in_window=0,
        add_claims_in_window=0,
        now=NOW,
    )
    assert KillPolicy.release_prefix("drawdown:limit", facts) is None
    # Contrast: the axis that KEPT its flatten authority does have one (yesterday's label, new day).
    assert KillPolicy.release_prefix("daily_loss:2026-07-18", facts) == "daily_loss:"
    # 2026-08-04: the ENTRY-blocking arm is RETIRED too (대표님 — 영구 잠금 설계라 제거). A stored
    # legacy row still has no auto-release (above), which is why retirement drains it offline once.
    assert not hasattr(RiskLimits(), "max_drawdown_fraction")


def test_every_flatten_prefix_has_a_reachable_release_path() -> None:
    """LOCK (2026-07-27, S2 latent_coupling): "청산은 하는데 푸는 경로가 없다" 클래스를 구조적으로 차단.

    The flatten allowlist and the release rules used to live in two modules that referenced nothing of
    each other, so a prefix could gain the power to liquidate the book with no way back — we shipped
    exactly that defect. Every member of the allowlist must therefore prove ONE of:

      * an operator channel — ``manual:`` is released by :func:`clear_manual` (CLI/Telegram), or a
        namespace listed in :data:`OPERATOR_CLEARABLE_METRIC_PREFIXES`;
      * a policy channel — :meth:`KillPolicy.release_prefix` returns that prefix for SOME reachable
        facts (proved here by construction, not by inspection).
    """
    from auto_trade.infra.kill import (
        DEFAULT_EXIT_FLATTEN_PREFIXES,
        MANUAL_KILL_REASON_PREFIX,
        OPERATOR_CLEARABLE_METRIC_PREFIXES,
        KillFacts,
        KillPolicy,
    )

    def _facts(now: datetime) -> KillFacts:
        return KillFacts(
            daily_pnl=0.0,
            equity=1000.0,
            drawdown_fraction=0.0,
            entry_claims_in_window=0,
            add_claims_in_window=0,
            now=now,
        )

    # A reachable reason string per prefix + the facts under which its release rule must fire.
    releasable_by_policy = {
        "daily_loss:": ("daily_loss:2026-07-18", _facts(NOW)),
    }
    for prefix in DEFAULT_EXIT_FLATTEN_PREFIXES:
        if prefix == MANUAL_KILL_REASON_PREFIX:
            continue  # released by clear_manual (its own durable axis) — asserted below
        if prefix in OPERATOR_CLEARABLE_METRIC_PREFIXES:
            continue
        assert prefix in releasable_by_policy, (
            f"'{prefix}' can flatten the book but has NO release path — wire the release FIRST "
            "(KILL-2), or keep the prefix in the observe set"
        )
        reason, facts = releasable_by_policy[prefix]
        assert KillPolicy.release_prefix(reason, facts) == prefix

    # The manual channel really is a release path (not an assumption): clear_manual is exported and
    # the manual axis is the one it clears.
    from auto_trade.infra import kill as kill_module

    assert "clear_manual" in kill_module.__all__
    assert MANUAL_KILL_REASON_PREFIX in DEFAULT_EXIT_FLATTEN_PREFIXES


def test_policy_version_names_the_disposition_that_priced_an_episode() -> None:
    # P2-KX provenance: any promotion/demotion changes this string, so evidence priced under different
    # dispositions can never be silently pooled by a 09 consumer (the exit-review join preserves it).
    live = AuthorityKillExitSource(_FakeAuthority(kill_entries=True, kill_reason="drawdown:limit"))
    assert live.policy_version == "kill_exit;flatten=daily_loss:+manual:;observe=drawdown:"
    if_promoted = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit"),
        exit_reason_prefixes=frozenset({"manual:", "daily_loss:", "drawdown:"}),
        observe_reason_prefixes=frozenset(),
    )
    assert if_promoted.policy_version != live.policy_version


def test_flatten_epoch_returns_the_kill_epoch_for_a_real_manual_flatten() -> None:
    # A (honest kill provenance): a REAL flatten exposes the stable kill epoch so the 09 manage.decision
    # event can align a watermark-backdated flatten with the authority's real kill-trip episode.
    manual = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="", manual_reason="manual:panic")
    )
    assert manual.flatten_epoch("BTCUSDT", NOW) == 1  # _FakeAuthority.kill_epoch


def test_flatten_epoch_is_none_when_no_real_flatten_is_demanded() -> None:
    # Provenance is for a REAL flatten only — None on the same dormant/observe/vetoed paths as exit_required.
    dormant = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit"),
        exit_reason_prefixes=frozenset(),
    )
    assert dormant.flatten_epoch("BTCUSDT", NOW) is None  # empty allowlist -> no read
    observe_only = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit"),
        exit_reason_prefixes=frozenset({"manual:"}),
        observe_reason_prefixes=frozenset({"drawdown:"}),
    )
    assert observe_only.flatten_epoch("BTCUSDT", NOW) is None  # observed, not flattened
    inactive = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=False, kill_reason="", manual_reason="manual:panic")
    )
    assert inactive.flatten_epoch("BTCUSDT", NOW) is None  # no active kill
    forbidden = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=True, kill_reason="entry_rate:9/10m"),
        exit_reason_prefixes=frozenset({"entry_rate:"}),
    )
    assert forbidden.flatten_epoch("BTCUSDT", NOW) is None  # freq-kill hard-vetoed, never flattened


def test_configured_observe_records_a_dormant_reason_without_flattening() -> None:
    # The observe seam survives the promotion: any reason an operator keeps DORMANT is still recorded
    # as a would-flatten counterfactual (reached by an explicit policy now that no approved reason is
    # dormant by default).
    authority = _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit")
    source = AuthorityKillExitSource(
        authority,
        exit_reason_prefixes=frozenset({"manual:"}),
        observe_reason_prefixes=frozenset({"drawdown:"}),
    )
    assert source.exit_required("BTCUSDT", NOW) is False  # dormant: no real flatten
    # ...but the would-flatten counterfactual is observable (reason + kill epoch for dedup).
    assert source.observe_reason("BTCUSDT", NOW) == KillExitObservation(
        reason="drawdown:limit", kill_epoch=1
    )


def test_manual_flatten_reason_is_not_observed() -> None:
    # A reason that ACTUALLY flattens is not a counterfactual -> observe_reason abstains (no double).
    # #1 axis split: the manual kill sits on the manual axis; a co-active drawdown is NOT observed
    # while the manual flatten is in force.
    source = AuthorityKillExitSource(
        _FakeAuthority(
            kill_entries=True, kill_reason="drawdown:limit", manual_reason="manual:panic"
        ),
        exit_reason_prefixes=frozenset({"manual:"}),
        observe_reason_prefixes=frozenset({"drawdown:"}),
    )
    assert source.exit_required("BTCUSDT", NOW) is True
    assert source.observe_reason("BTCUSDT", NOW) is None


def test_observe_none_when_kill_inactive() -> None:
    source = AuthorityKillExitSource(
        _FakeAuthority(kill_entries=False, kill_reason="drawdown:limit"),
        exit_reason_prefixes=frozenset({"manual:"}),
        observe_reason_prefixes=frozenset({"drawdown:"}),
    )
    assert source.observe_reason("BTCUSDT", NOW) is None


def test_empty_observe_set_never_reads() -> None:
    authority = _FakeAuthority(kill_entries=True, kill_reason="drawdown:limit")
    source = AuthorityKillExitSource(authority, observe_reason_prefixes=frozenset())
    assert source.observe_reason("BTCUSDT", NOW) is None
    assert authority.reads == 0  # empty observe set short-circuits with no durable read


def test_observe_is_free_for_a_forbidden_reason_but_never_flattens() -> None:
    # POLICY (일관 결정 명시): the forbidden veto guards ONLY the real flatten path. The record-only
    # observe lane is FREE — an operator MAY observe a forbidden reason (e.g. to validate the veto with
    # counterfactual data). Observing executes nothing, so this stays safe while exit-require is vetoed.
    authority = _FakeAuthority(kill_entries=True, kill_reason="entry_rate:6/10m")
    source = AuthorityKillExitSource(
        authority,
        exit_reason_prefixes=frozenset({"manual:"}),
        observe_reason_prefixes=frozenset({"entry_rate:"}),
    )
    assert source.exit_required("BTCUSDT", NOW) is False  # freq-kill flatten stays hard-vetoed
    assert source.observe_reason("BTCUSDT", NOW) == KillExitObservation("entry_rate:6/10m", 1)
