"""Durable entry-authority versions shared by risk and effect claim."""

from __future__ import annotations

import logging
import math
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping, NamedTuple, Optional

from auto_trade.storage.config import (
    CORE_SYMBOLS,
    KILL_ADD_RATE_COUNT_KEY,
    KILL_ENTRY_RATE_COUNT_KEY,
)
from auto_trade.storage.recovery import (
    RecoveryAction,
    RecoveryDecision,
    RecoveryState,
)
from auto_trade.risk.models import RiskLimits

logger = logging.getLogger(__name__)

# 리스크 일 경계 = KST 00:00 (대표님 2026-07-23 — 텔레그램·대시보드와 통일). 봇이 실제로 트레이딩하는
# 시간대의 하루로 일일 손실한도(daily_loss)를 리셋한다(UTC 00:00 = KST 09:00 아님). KST 는 DST 없는
# 고정 +9h 오프셋이므로 상수. effect_store._daily_realized_pnl(관측)·dashboard 도 이미 KST 로 통일됨.
_KST = timezone(timedelta(hours=9))
_SINGLETON_ID = 1
_UNAVAILABLE_VERSION = "unavailable"
_UNREADABLE_REASON = "authority_store_unreadable"
_UNINITIALIZED_REASON = "authority_uninitialized"

# Operator (대표님) manual-kill reason namespace (건의 2026-07-20 판정: the manual channel is the ONLY
# reason that flattens every open position on demand — the kill-exit allowlist default). Kept here as
# the single source of truth so the trip helper, the reason-scoped clear, and the manage kill-exit
# allowlist (``app/manage_execution.py``) all key on ONE string.
MANUAL_KILL_REASON_PREFIX = "manual:"

# Operator ENTRIES-ONLY manual namespace (C10-14 ``kill-manual --entries-only`` → v3 inbox
# KILL_ENTRIES). Same INDEPENDENT manual axis as ``manual:`` (released only by :func:`clear_manual`; no
# metric release touches it) but deliberately NOT in :data:`DEFAULT_EXIT_FLATTEN_PREFIXES`: it blocks
# new entries and never flattens (``"manual_entries:x".startswith("manual:")`` is False, so no flatten
# prefix matches). It never replaces an active ``manual:`` FLATTEN latch either
# (:meth:`AuthorityVersionStore.set_manual_kill`).
MANUAL_ENTRIES_KILL_REASON_PREFIX = "manual_entries:"

# ── Freq-kill (claim-rate) METRIC reason namespaces — TWO INDEPENDENT AXES (KILL-1, 2026-07-27) ──
# The freq kill exists to stop a RUNAWAY LOOP (a claim storm / churn), and until this slice it counted
# ENTRY and ADD claims into ONE number against ONE threshold. Those two are different animals:
#   * an ENTRY claim opens a NEW independent position (the setup-dedup in ``risk/engine.py`` allows at
#     most one per symbol), so a burst of them IS the churn the kill was built for;
#   * an ADD claim is a planned increment onto an ALREADY-open winner (Turtle 유닛 계단식 증량 /
#     scenario ladder rung / secondary-signal add). A trending day legitimately produces several.
# Summing them made "먹을 때 크게" self-terminating: 실측 2026-07-26T15:54Z window = 5 ADD + 1 ENTRY ->
# ``entry_rate:6/10m`` tripped and blocked every NEW entry, i.e. correct pyramiding killed the scan
# lane. Each axis now owns its own counter, its own threshold and its own reason namespace, so a
# journal/telegram reader can tell "신규 진입 폭주" from "증량 폭주" at a glance. BOTH block entries
# (``kill_entries`` is one durable flag) and NEITHER may ever flatten a position — they are in
# ``app/manage_execution._FORBIDDEN_EXIT_KILL_PREFIXES`` (건의 2026-07-19-01 불변식: a freq-kill misfire
# must never be turned into a realized loss). Both auto-release when their OWN window drains.
ENTRY_RATE_KILL_REASON_PREFIX = "entry_rate:"
ADD_RATE_KILL_REASON_PREFIX = "add_rate:"

# ── Operational (non-financial) METRIC reason namespaces ──────────────────────────────────────
# 대표님 2026-07-21 판정 ("섀도우에서 보수적으로 갈 필요 없다"): a kill tripped by an OPERATIONAL
# failure (the durable portfolio read, a recovery escalation, a dead worker) must be RELEASABLE —
# by the producer that observes the condition resolved, or by the operator CLI. Before this the
# reducer axis had NO release path at all: ``KillPolicy.release_prefix`` only releases
# ``daily_loss:``/``entry_rate:``, ``apply_recovery_kill`` only ``recovery:``, and the CLI only the
# ``manual:`` axis — so a single transient reducer failure latched entries off FOREVER (실측
# 2026-07-20~21: 19h latch, 4,534/4,535 gate judgments denied on ``kill_entries``).
#
# The namespaced form (``reducer:unavailable``) mirrors the existing ``recovery:<state>`` /
# ``worker_critical:<name>`` convention so the ONE reason-prefix release primitive
# (:meth:`AuthorityVersionStore.clear_if_reason`, which requires a namespace ending in ``:``)
# applies uniformly. FINANCIAL/RATE axes are deliberately NOT in this set: ``daily_loss:`` /
# ``drawdown:`` / ``entry_rate:`` / ``add_rate:`` / ``authority_facts_invalid:`` keep their existing
# release rules untouched and are never operator-clearable.
REDUCER_KILL_REASON_PREFIX = "reducer:"
REDUCER_UNAVAILABLE_REASON = "reducer:unavailable"
# Pre-namespace form written by the runtime that shipped before this change. It is un-releasable by
# construction (no ``:`` namespace), so the one-time construction migration below rewrites it onto
# the namespaced axis — that is what makes an ALREADY-LATCHED live store recoverable without hand
# editing SQL. Rewriting the reason is behaviour-preserving: the kill stays tripped, the epoch is
# untouched, only the reason string becomes releasable.
_LEGACY_REDUCER_UNAVAILABLE_REASON = "reducer_unavailable"

# Metric namespaces the operator (대표님) may release from the CLI (``kill-clear --metric``).
# Restricted to the OPERATIONAL axes above: each one denotes a system/plumbing failure whose
# producer re-trips it on the very next tick if the condition is still breaching (kill tick cadence
# = 10s), so an operator release can never durably mask a live failure. A financial/rate breach is
# NOT operator-clearable — it is released only by its own policy rule (a new KST day, a drained
# window on its OWN axis), which is why ``daily_loss:``/``drawdown:``/``entry_rate:``/``add_rate:``
# are absent here.
OPERATOR_CLEARABLE_METRIC_PREFIXES = frozenset(
    {
        REDUCER_KILL_REASON_PREFIX,
        "recovery:",
        "worker_critical:",
    }
)

# ── Exit-axis disposition policy (SSOT, moved here 2026-07-27) ─────────────────────────────────
# WHY HERE: this module already owns every kill REASON string (``KillPolicy.trip_reason`` produces
# them) AND every RELEASE rule (``KillPolicy.release_prefix`` / :data:`OPERATOR_CLEARABLE_METRIC_PREFIXES`
# / :func:`clear_manual`). The disposition sets used to live in ``app/manage_execution.py``, which put
# "which reason flattens" and "how that reason is released" in two modules that referenced nothing of
# each other — the exact latent coupling that let a reason gain flatten authority with NO release path
# (see the flatten allowlist note below). Keeping all three lists here lets a lock test bind them
# (``tests/auto_trade/app/test_manage_kill_exit.py``), and lets the OPERATOR-FACING surfaces
# (``infra/notify.py``, the dashboard reader) ask the policy itself whether a reason really flattens
# instead of hardcoding a sentence (they are at or below this layer, so no app import is needed).

#: Kill reasons that must NEVER demand a manage-time position exit, regardless of the operator
#: allowlist (a code-hard veto — defense-in-depth, so a mis-set allowlist can never flatten on these):
#:
#:   * ``entry_rate:`` / ``add_rate:`` — the TWO freq-kill axes. 건의 2026-07-19-01 불변식: flattening a
#:     network-oversensitive misfire would transfer a phantom kill into a real realized loss.
#:   * ``recovery:`` / ``worker_critical:`` / ``reducer:`` / ``authority_facts_invalid:`` + the two
#:     fail-closed markers — system-degradation kills. A blind flatten mid-degradation is MORE
#:     dangerous, and the per-position P0 EXCHANGE_DEGRADED_WITH_POSITION already owns protect-or-exit.
#:
#: Every entry is the module's own reason constant where one exists, so a renamed namespace can never
#: leave this veto silently DEAD (the exact way a ``reducer_unavailable`` literal rotted once).
FORBIDDEN_EXIT_KILL_PREFIXES = frozenset(
    {
        ENTRY_RATE_KILL_REASON_PREFIX,
        ADD_RATE_KILL_REASON_PREFIX,
        "recovery:",
        "worker_critical:",
        REDUCER_KILL_REASON_PREFIX,
        "authority_facts_invalid:",
        _UNREADABLE_REASON,
        _UNINITIALIZED_REASON,
    }
)

#: Reasons whose active kill FLATTENS every open position (the approved exit-axis disposition).
#:
#: 🔴 RULE (KILL-2 규율, 2026-07-27): **a prefix may only sit here when it has a reachable RELEASE
#: path.** A flatten gate with no release is a permanent deadlock: it blocks entries forever AND
#: liquidates the book, and only hand-editing the durable row can undo it. The two members qualify:
#:
#:   * ``manual:``     — released by :func:`clear_manual` (operator CLI / Telegram desk).
#:   * ``daily_loss:`` — released by :meth:`KillPolicy.release_prefix` on the next KST day, and the
#:     release is self-consistent (``daily_start_equity`` re-bases, so ``daily_pnl`` restarts near 0
#:     and does not immediately re-trip).
#:
#: ``drawdown:`` was promoted here on 2026-07-26 and is DEMOTED back to the observe set below: it has
#: NO release arm in ``release_prefix``, ``clear_metric_reason`` explicitly rejects it, and the
#: portfolio peak is an all-time durable high-water mark (``risk/portfolio_reducer.py`` —
#: ``peak = max(peak, equity)``), so recovery needs equity growth that needs trading that the kill
#: blocks. Re-promoting it requires wiring its release path FIRST (KILL-2).
DEFAULT_EXIT_FLATTEN_PREFIXES = frozenset({MANUAL_KILL_REASON_PREFIX, "daily_loss:"})

#: Reasons kept DORMANT but shadow-observed: no flatten, but the manage tick records a cost-honest
#: "would-flatten" counterfactual (``manage/kill_counterfactual.py``) for each episode.
#:
#: ``drawdown:`` lives here rather than nowhere because demoting it out of the flatten set must not
#: turn the MEASUREMENT off (승격이 측정을 끄지 않는다, and neither does a demotion). The other two
#: approved axes cannot produce the hold-vs-flatten evidence a future promotion decision needs:
#: ``manual:`` records no estimate at all (an operator command is not a policy disposition), and a
#: ``daily_loss:`` flatten's own tick closes the position, so its hold-vs-flatten delta is ~0 by
#: construction. The dormant drawdown counterfactual is therefore the ONLY axis that can accumulate
#: real evidence for the KILL-2 promotion decision.
#: 2026-08-04 추가 은퇴: ``drawdown:`` 은 ENTRY-차단 트립 자체도 제거됐다(``trip_reason`` 주석 —
#: 영구 잠금 설계, 대표님 지시). 이 관측 집합에 남는 이유는 두 가지뿐이다: ①계측 기계(counterfactual)
#: 의 프리픽스 계약 커버리지 ②은퇴 배포 전에 저장된 구 래치가 남아 있는 동안의 정직한 표시. 새 트립은
#: 더 이상 존재하지 않는다.
DEFAULT_EXIT_OBSERVE_PREFIXES = frozenset({"drawdown:"})


def reason_demands_flatten(
    reason: str,
    *,
    flatten_prefixes: frozenset[str] = DEFAULT_EXIT_FLATTEN_PREFIXES,
) -> bool:
    """True when an ACTIVE kill carrying ``reason`` really flattens every open position.

    ONE arithmetic for every consumer — the manage exit axis (``app/manage_execution.py``), the
    operator alerts (``infra/notify.py``) and the dashboard reader all call this, so a message can
    never describe a disposition the exit lane does not apply. The forbidden veto is checked FIRST
    and always wins, so a forbidden prefix placed in an allowlist by mistake is silently IGNORED
    (건의 2026-07-19-01 불변식 — a runtime hard-거부, never overridable).

    An empty reason (an inactive axis) never matches: a non-empty prefix cannot prefix ``""``.
    """
    if any(reason.startswith(veto) for veto in FORBIDDEN_EXIT_KILL_PREFIXES):
        return False
    return any(reason.startswith(prefix) for prefix in flatten_prefixes)


def snapshot_demands_flatten(
    snapshot: "AuthorityVersionSnapshot",
    *,
    flatten_prefixes: frozenset[str] = DEFAULT_EXIT_FLATTEN_PREFIXES,
) -> bool:
    """True when EITHER active kill axis of ``snapshot`` demands a full-exit (#1 axis split).

    An inactive kill (``kill_entries`` False) never flattens, whatever the residual reason strings
    say — the axes hold their last reason only while they are active.
    """
    if not snapshot.kill_entries:
        return False
    return reason_demands_flatten(
        snapshot.manual_reason, flatten_prefixes=flatten_prefixes
    ) or reason_demands_flatten(snapshot.kill_reason, flatten_prefixes=flatten_prefixes)


def _require_trip_now(now: "datetime | None") -> datetime:
    """Normalize the axis trip wall-clock: default to now (UTC), require tz-awareness (Slice-9)."""
    stamp = datetime.now(timezone.utc) if now is None else now
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("kill trip now must be timezone-aware")
    return stamp


def _encode_stamp(stamp: datetime) -> str:
    """Durable TEXT form of an axis trip instant (UTC ISO8601 — round-trips via _decode_stamp)."""
    return stamp.astimezone(timezone.utc).isoformat()


def _decode_stamp(value: object) -> "datetime | None":
    """Parse a durable axis trip stamp back to an aware datetime, or None (clear / unparseable).

    Fail-soft: a NULL / malformed column yields None so the kill-exit lane falls back to the frame
    watermark (the pre-Slice-9 behavior) rather than raising — a missing provenance stamp must never
    break a risk-reducing flatten.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


class AuthorityStoreUnavailable(RuntimeError):
    """The durable authority row could not be safely read or mutated."""


class OperatorInboxWriteError(RuntimeError):
    """The Arm A kill write SUCCEEDED, then its v3 operator-inbox record FAILED (ARCH §4-3 실패 행).

    Raised by :func:`trip_manual` / :func:`clear_manual` only AFTER the Arm A store was written; that
    write is never undone (a tripped latch stays tripped). ``command`` is the inbox command that was not
    recorded and ``arm_a_state`` what Arm A now holds, so the CLI (exit != 0) and the Telegram desk
    (failure reply) can report both halves. The underlying error is chained as ``__cause__``.
    """

    def __init__(self, command: str, arm_a_state: str) -> None:
        super().__init__(
            f"v3 operator inbox write FAILED for {command}; Arm A already applied: {arm_a_state}"
        )
        self.command = command
        self.arm_a_state = arm_a_state


@dataclass(frozen=True)
class AuthorityVersionSnapshot:
    # Two INDEPENDENT kill axes are stored durably (#1): ``kill_reason`` is the METRIC/system axis
    # (daily_loss / drawdown / entry_rate / add_rate / recovery / worker_critical / uninitialized /
    # unreadable)
    # and ``manual_reason`` is the operator MANUAL axis (``manual:<note>``). ``kill_entries`` is the
    # EFFECTIVE flag = (metric axis active) OR (manual axis active). Splitting them removes the
    # one-tick re-entry window: a manual trip no longer OVERWRITES an active metric reason (so a
    # manual clear can never zero a still-breaching metric kill), and a manual clear touches ONLY the
    # manual axis. Each axis holds an empty string when clear.
    kill_entries: bool
    kill_epoch: int
    portfolio_version: int
    bracket_version: str
    health_version: str
    kill_reason: str
    manual_reason: str = ""
    # Slice-9 (S0 PIT provenance): the durable wall-clock at which EACH axis was last tripped, or
    # None when that axis is clear (or a legacy pre-migration row for which no stamp was recorded and
    # the construction backfill did not apply). ``kill_tripped_at`` stamps the metric axis, and
    # ``manual_tripped_at`` the operator manual axis. The kill-exit lane (app/manage_execution.py)
    # stamps a KILL_EXIT flatten's 09 event ``available_at`` at ``max(frame watermark, axis
    # tripped_at)`` so a flatten fired on a STALE frame can never be replayed as available BEFORE the
    # kill actually tripped (the ledger no-lookahead contract). Durable + immutable within one kill
    # episode, so a crash-retry reproduces the SAME ``available_at`` (event_id fold stays idempotent).
    kill_tripped_at: "datetime | None" = None
    manual_tripped_at: "datetime | None" = None
    # Slice-11 (S0 epoch/clock pairing): the durable wall-clock at which ``kill_epoch`` was last
    # BUMPED. The epoch is a single account-wide counter shared by both axes, but the per-axis
    # ``*_tripped_at`` stamps are CLEARED with their axis while the epoch is deliberately NOT — so
    # after a clear the surviving axis's stamp can be far EARLIER than the epoch the payload carries
    # (manual t1 -> metric t2 -> metric clear leaves epoch=E2 paired with t1, exposing kill knowledge
    # over [t1, t2)). Deriving the epoch and its instant from the SAME event closes that: every bump
    # writes this stamp, and no clear touches it (the epoch it dates is likewise untouched). ``None``
    # only on a legacy pre-Slice-11 row whose construction backfill did not apply.
    epoch_bumped_at: "datetime | None" = None


@dataclass(frozen=True)
class KillFacts:
    daily_pnl: float
    equity: float
    drawdown_fraction: float
    # KILL-1: the two claim-rate axes are counted SEPARATELY (see the reason-prefix block above).
    # Both are required (no default) so every assembly site has to say which axis it means — a
    # silently-defaulted 0 on the ADD axis would be a fail-OPEN freq kill.
    entry_claims_in_window: int
    add_claims_in_window: int
    now: datetime

    def __post_init__(self) -> None:
        if self.now.tzinfo is None or self.now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")


#: Planned ADD-role legs one scenario can ever contribute. DERIVED, not chosen: a
#: ``ScenarioCandidate`` rejects duplicate leg ROLES (``scenario/models.py`` __post_init__ —
#: ``len(set(leg_roles)) != len(leg_roles)`` raises), so a scenario carries at most ONE
#: ``LegRole.ADD`` leg, i.e. exactly one ladder rung per position birth-plan.
_SCENARIO_PLANNED_ADD_LEGS = 1

#: The Turtle unit cap this module derives its DEFAULT ADD ceiling from. Mirrors
#: ``manage.adds.AddConfig.pyramid_max_adds`` (default 3 = LEG1 + 3 adds). It is a mirrored literal
#: rather than an import because ``infra`` must not take a runtime dependency on the 08 manage layer
#: for the safety-critical kill authority; the equality is pinned by a lock test
#: (``tests/auto_trade/storage/test_authority_kill.py::test_add_rate_default_tracks_pyramid_unit_cap``)
#: so the two can never drift silently. The PRODUCTION value is not this mirror at all — the
#: composition root passes the LIVE ``AddConfig.pyramid_max_adds`` (dial included) into
#: :func:`derive_add_rate_count` (``app/bootstrap.py``), so a retuned pyramid cap moves the ceiling
#: with it. This constant only backs direct ``KillPolicyTuning()`` construction (tests, tools).
_REFERENCE_PYRAMID_MAX_ADDS = 3

#: The freq-kill counting window (minutes). Both axes share it — forking it would desynchronize the
#: counted window from the reason label and from the release rules keyed on the same window.
_KILL_WINDOW_MINUTES = 10

#: Complete position turnovers ONE symbol slot may legitimately go through inside the freq window
#: (a full exit followed by a fresh entry on the same symbol). Named rather than inlined so the
#: derivation reads as an assumption that can be argued with, not a magic number.
#:
#: WHY 1 (measured, 2026-07-27): a direct ``shadow_account_fills`` query over 5 live days
#: (07-21~07-26, 118 ENTRY fills) shows the busiest 10-minute window held **3** entries, and the top
#: four windows all held 3. One re-entry per symbol per window therefore covers the observed regime
#: with room to spare (see the 4x margin arithmetic in :func:`derive_entry_rate_count`). An earlier
#: revision of this function derived the turnover term from the SCAN cadence
#: (``floor(window / scan_interval)`` = 20), which is not a legitimate maximum at all — it is the
#: RUNAWAY profile ("every symbol re-enters on every scan tick"), and adopting it as the ceiling
#: would have loosened this axis ~25x to the point of constraining nothing.
_MAX_REENTRIES_PER_WINDOW = 1


def derive_entry_rate_count(
    *,
    symbol_count: int,
    max_reentries_per_window: int = _MAX_REENTRIES_PER_WINDOW,
) -> int:
    """The ENTRY-axis freq ceiling, DERIVED from the structural caps that bound new position births.

        entry_rate_count = symbol_count x (1 + max_reentries_per_window)

    Each factor is read off a declared cap or a measurement, never intuited (0-A):

    * ``symbol_count`` — the concurrent-position ceiling (the ``1``): filling the whole book once.
      ``risk/engine.py`` denies a LEG1 whose symbol already carries an open position (side-agnostic
      setup dedup), so at most ONE position per allowed symbol is open at a time and the count cannot
      exceed ``symbol_count`` WITHOUT turnover. Live confirmation: all 524 observed entry denials
      carry that dedup reason. The composition root passes ``len(RuntimeConfig.symbols)`` (6 today).
    * ``max_reentries_per_window`` — the TURNOVER term (:data:`_MAX_REENTRIES_PER_WINDOW` = 1): one
      complete exit→re-entry cycle per symbol inside the window.

    So the default is 6 x (1 + 1) = **12**, and the margin is stated rather than assumed:

      * measured normal maximum = 3 entries per 10-minute window (5 live days) -> **4x headroom**;
      * daily equivalent 288 entries/day vs ~20/day actually observed;
      * a RUNAWAY (one ENTRY claim per symbol on every entry tick, ``app.entry_interval_seconds`` = 5s)
        produces 6 claims/tick and crosses 12 in **2 ticks ≈ 10 seconds**.

    WHY THE OLD LITERAL WAS A SELF-BLOCK (the defect this fixes): the hand-picked ``count = 5`` sat
    BELOW the structural normal maximum of 6 (one position per core symbol), so simply filling the book
    tripped ``entry_rate:`` on the 6th entry — and the release rule needs ``entry_claims_in_window == 0``
    (a full 10 minutes with no entry at all). That is the exact defect KILL-1 fixed on the ADD axis,
    left standing on the ENTRY axis. The fix is to clear the structural maximum, NOT to clear the
    runaway profile.

    SCOPE (§3-K, so the next reader does not re-widen this): **this axis is a RUNAWAY defence, not a
    churn defence.** Repeated but slow re-entry — the behaviour that mints taker fees (measured
    2026-07-27: fees are 71% of total loss, $581.71 on 350 all-taker fills, 155x capital turnover) —
    is bounded by a per-symbol RE-ENTRY COOLDOWN, which belongs to the MK-1 fee-surgery slice, not to
    this threshold. Raising this ceiling to "cover" churn would disable the runaway defence and fix
    nothing.

    HONEST LIMIT (§3-N, no false precision): a DESIGN-INTENT bound, not a proof of physical
    impossibility. Nothing in the code enforces one turnover per symbol per window, so a legitimate-
    looking 13th entry IS reachable in a volatile window; the ceiling is a dialled policy
    (``kill.entry_rate_count`` overrides the derivation) chosen against 5 days of live evidence.
    """
    for name, value in (
        ("symbol_count", symbol_count),
        ("max_reentries_per_window", max_reentries_per_window),
    ):
        if type(value) is not int or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if symbol_count <= 0:
        raise ValueError("symbol_count must be a positive integer")
    return symbol_count * (1 + max_reentries_per_window)


def derive_add_rate_count(
    *,
    symbol_count: int,
    pyramid_max_adds: int,
    scenario_planned_add_legs: int = _SCENARIO_PLANNED_ADD_LEGS,
) -> int:
    """The ADD-axis freq ceiling, DERIVED from the structural caps that bound planned increments.

        add_rate_count = symbol_count x (pyramid_max_adds + scenario_planned_add_legs)

    Each factor is read off a declared cap, never intuited (0-A):

    * ``symbol_count`` — the concurrent-position ceiling. ``risk/engine.py`` denies a LEG1 whose
      symbol already carries an open position (side-agnostic setup dedup, ``symbol_position_exists``),
      so at most ONE position per allowed symbol can be open at a time; the composition root passes
      ``len(RuntimeConfig.symbols)`` (6 core symbols today).
    * ``pyramid_max_adds`` — the per-position Turtle unit cap (``manage.adds.AddConfig``, enforced by
      ``manage.adds.pyramid_permission``).
    * ``scenario_planned_add_legs`` — the ladder rung, structurally 1 (:data:`_SCENARIO_PLANNED_ADD_LEGS`).

    So the default is 6 x (3 + 1) = 24: the whole book spending its ENTIRE planned increment budget
    inside one 10-minute window. Live reference for the margin: the busiest observed 10-minute window
    (2026-07-26T15:54Z) held 5 ADD claims and the busiest hour held 10 — ~5x under this ceiling.

    The ceiling is the LEGITIMATE MAXIMUM, so the axis trips STRICTLY ABOVE it (``> add_count``, see
    :meth:`KillPolicy.trip_reason`) — spending the entire declared budget must not itself be a kill.

    HONEST LIMIT (§3-N, no false precision): this is a DESIGN-INTENT bound, not a proof of physical
    impossibility. [S5 정정 2026-07-27] The SECONDARY family now carries BOTH a per-position count
    cap (ADD-1, 3) and — for chartered positions — the UNIFIED pyramid+secondary family budget
    (``charter.add_ladder.units`` ≤ 3, lock: ``test_s5_unified_charter_budget_stays_within_the_
    kill_add_rate_mirror``), both at or under the cap this ceiling mirrors, so the unified budget
    only TIGHTENS the premise. A re-claimed zero-fill rung can still repeat, so more than 24 ADD
    claims per window remains reachable and this axis stays the independent RATE backstop those
    per-position counts do not provide (a runaway crosses 24 within minutes at the manage cadence).
    """
    for name, value in (
        ("symbol_count", symbol_count),
        ("pyramid_max_adds", pyramid_max_adds),
        ("scenario_planned_add_legs", scenario_planned_add_legs),
    ):
        if type(value) is not int or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    return symbol_count * (pyramid_max_adds + scenario_planned_add_legs)


#: Default ADD ceiling for direct construction (production derives from the live config — see above).
DEFAULT_ADD_RATE_COUNT = derive_add_rate_count(
    symbol_count=len(CORE_SYMBOLS),
    pyramid_max_adds=_REFERENCE_PYRAMID_MAX_ADDS,
)

#: Default ENTRY ceiling for direct construction (production derives from the live config — above).
DEFAULT_ENTRY_RATE_COUNT = derive_entry_rate_count(symbol_count=len(CORE_SYMBOLS))


@dataclass(frozen=True)
class KillPolicyTuning:
    window_minutes: int = _KILL_WINDOW_MINUTES
    #: ENTRY-axis ceiling — derived (:func:`derive_entry_rate_count`), never a hand-picked number.
    count: int = DEFAULT_ENTRY_RATE_COUNT
    #: ADD-axis ceiling — derived (:func:`derive_add_rate_count`), never a hand-picked number.
    add_count: int = DEFAULT_ADD_RATE_COUNT

    def __post_init__(self) -> None:
        if type(self.window_minutes) is not int or self.window_minutes <= 0:
            raise ValueError("window_minutes must be a positive integer")
        if type(self.count) is not int or self.count <= 0:
            raise ValueError("count must be a positive integer")
        if type(self.add_count) is not int or self.add_count <= 0:
            raise ValueError("add_count must be a positive integer")

    @classmethod
    def from_tuning(
        cls,
        tuning: Optional[Mapping[str, float]],
        *,
        derived_add_count: Optional[int] = None,
        derived_entry_count: Optional[int] = None,
    ) -> "KillPolicyTuning":
        """Build from the runtime ``numeric_tuning`` dials; an unset dial keeps its default.

        ``derived_add_count`` / ``derived_entry_count`` are the composition root's
        :func:`derive_add_rate_count` / :func:`derive_entry_rate_count` results (the LIVE symbol count
        x the LIVE pyramid unit cap, and the LIVE symbol count x the legitimate per-window turnover).
        Each replaces the module default, and an explicit ``kill.add_rate_count`` /
        ``kill.entry_rate_count`` dial in
        turn overrides it — so both operator ladders are derived -> dialled, never a silent literal.
        ``window_minutes`` is deliberately NOT exposed: it is the shared clock both axes and their
        release rules are keyed on, and forking it would desynchronize the counted window from the
        reason label (§7-6, no dial sprawl).
        """
        base_add_count = (
            cls().add_count if derived_add_count is None else derived_add_count
        )
        base_entry_count = (
            cls().count if derived_entry_count is None else derived_entry_count
        )
        if not tuning:
            return cls(count=base_entry_count, add_count=base_add_count)
        d = dict(tuning)
        base = cls()
        # One numeric registry -> the dials arrive as floats; both fields are ints the dataclass
        # validates as >= 1, so truncate deterministically here (same rule as manage.pyramid_max_adds).
        return cls(
            window_minutes=base.window_minutes,
            count=int(d.get(KILL_ENTRY_RATE_COUNT_KEY, base_entry_count)),
            add_count=int(d.get(KILL_ADD_RATE_COUNT_KEY, base_add_count)),
        )


class KillPolicy:
    """Pure, deterministic authority-kill policy."""

    @staticmethod
    def trip_reason(
        facts: KillFacts,
        limits: RiskLimits,
        tuning: KillPolicyTuning,
    ) -> str | None:
        invalid_field = KillPolicy._invalid_field(facts)
        if invalid_field is not None:
            return f"authority_facts_invalid:{invalid_field}"
        kst_day = facts.now.astimezone(_KST).date().isoformat()  # 리스크 일 경계 = KST 00:00
        if facts.daily_pnl <= -(facts.equity * limits.max_daily_loss_fraction):
            return f"daily_loss:{kst_day}"
        # ``drawdown:`` 축 은퇴 (2026-08-04 대표님: "시드 몇퍼 잃으면 평생 매매 안 열려? 그거 그냥
        # 없애버려"). 이 축은 KILL-2 가 문서화한 그대로 해제 경로가 존재할 수 없는 영구 잠금이었다 —
        # peak 는 전기간 고점(max(peak, equity))이라 회복에는 거래가 필요한데 그 거래를 이 킬이
        # 막는다(자기 잠금). 일 단위 손실 제동은 ``daily_loss:``(다음 KST 날 자동 해제)가 계속
        # 소유하고, drawdown_fraction 자체는 관측 사실로 계속 계산·표시된다(게이트만 은퇴).
        # KILL-1: two INDEPENDENT rate axes. ENTRY first, then ADD against its own derived ceiling.
        # Only the ordering of two mutually exclusive reason strings is decided here — a breach on
        # either axis kills entries, and ``trip_if_clear`` keeps whichever tripped first until ITS OWN
        # window drains.
        #
        # STRICTLY-ABOVE (2026-07-27 off-by-one fix): both ceilings are DERIVED as the LEGITIMATE
        # MAXIMUM (``derive_entry_rate_count`` = the fully-turned-over book; ``derive_add_rate_count``
        # = the whole book spending its entire planned increment budget). Under the previous ``>=``
        # the derivation contradicted itself — the exact maximum the docstrings called normal was the
        # value that tripped the kill. A runaway exceeds the maximum, so the trip is ``>``.
        if facts.entry_claims_in_window > tuning.count:
            return (
                f"{ENTRY_RATE_KILL_REASON_PREFIX}"
                f"{facts.entry_claims_in_window}/{tuning.window_minutes}m"
            )
        if facts.add_claims_in_window > tuning.add_count:
            return (
                f"{ADD_RATE_KILL_REASON_PREFIX}"
                f"{facts.add_claims_in_window}/{tuning.window_minutes}m"
            )
        return None

    @staticmethod
    def release_prefix(reason: str, facts: KillFacts) -> str | None:
        if reason.startswith("daily_loss:"):
            reason_day = reason.removeprefix("daily_loss:")
            try:
                parsed_day = date.fromisoformat(reason_day)
            except ValueError:
                return None
            if parsed_day != facts.now.astimezone(_KST).date():  # 리스크 일 경계 = KST 00:00
                return "daily_loss:"
        # 은퇴 축 배수(2026-08-04, codex+grok 합치 S1): ``drawdown:`` 트립은 은퇴됐지만 배포
        # 전에 저장된(또는 백업 복원으로 되살아난) durable 래치는 release 규칙이 없으면 영원히
        # 남는다 — 은퇴의 목적(영구 잠금 제거)이 코드 레벨에서 완결되도록, 은퇴 사유는 무조건
        # 해제한다(새 트립이 불가능하므로 이 arm 이 열 수 있는 것은 유령 래치뿐이다).
        if reason.startswith("drawdown:"):
            return "drawdown:"
        # Each rate axis releases on ITS OWN drained window (the V2 freq-disarm rule, now per-axis):
        # an ``add_rate:`` latch must not be held open by unrelated ENTRY traffic, and vice versa.
        if (
            reason.startswith(ENTRY_RATE_KILL_REASON_PREFIX)
            and facts.entry_claims_in_window == 0
        ):
            return ENTRY_RATE_KILL_REASON_PREFIX
        if (
            reason.startswith(ADD_RATE_KILL_REASON_PREFIX)
            and facts.add_claims_in_window == 0
        ):
            return ADD_RATE_KILL_REASON_PREFIX
        return None

    @staticmethod
    def _invalid_field(facts: KillFacts) -> str | None:
        for name in ("daily_pnl", "equity", "drawdown_fraction"):
            value = getattr(facts, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return name
            if not math.isfinite(value):
                return name
        if facts.equity <= 0:
            return "equity"
        if not 0 <= facts.drawdown_fraction <= 1:
            return "drawdown_fraction"
        # Both rate axes are validated: a malformed count on EITHER must fail closed
        # (``authority_facts_invalid:<field>``), never be compared as-is against a threshold.
        for name in ("entry_claims_in_window", "add_claims_in_window"):
            count = getattr(facts, name)
            if type(count) is not int or count < 0:
                return name
        return None


class AuthorityVersionStore:
    """Single-row SQLite authority store for entry claim CAS checks."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    @property
    def path(self) -> Path:
        """The durable authority file (the v3 operator inbox is located from it — ``trip_manual``)."""
        return Path(self._path)

    def _connect(self) -> sqlite3.Connection:
        # DELIBERATELY UNPOOLED (unlike the other stores, infra/sqlite_conn): this authority's
        # fail-closed contract includes "the durable store file was removed/replaced" —
        # ``read``/``is_uninitialized`` must then raise and kill entries (tests
        # test_kill_store_unreadable_fails_closed / test_is_uninitialized_raises_when_store_
        # unreadable). A handle held open across calls keeps reading the old file instead, so
        # the ~5 connects per tick this costs buy that detection.
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("PRAGMA journal_mode=WAL")
                # #6 atomicity: the schema migration (ALTER + reason MOVE) must be all-or-nothing so a
                # crash cannot strand a half-migrated row. The mutation callers already wrap
                # ``initialize_schema`` in BEGIN IMMEDIATE; this autocommit construction path did not,
                # so wrap it here (PRAGMA journal_mode must run OUTSIDE a transaction, hence before).
                connection.execute("BEGIN IMMEDIATE")
                try:
                    self.initialize_schema(connection)
                    self._migrate_manual_reason_axis(connection)
                    self._migrate_legacy_metric_reasons(connection)
                    self._backfill_tripped_at(connection)
                    connection.execute("COMMIT")
                except Exception:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
        except (OSError, sqlite3.Error):
            # Construction must remain usable so boot/read can return fail-closed state.
            return

    @staticmethod
    def initialize_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS authority_versions (
                singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                kill_entries INTEGER NOT NULL CHECK (kill_entries IN (0, 1)),
                kill_epoch INTEGER NOT NULL CHECK (kill_epoch >= 0),
                portfolio_version INTEGER NOT NULL CHECK (portfolio_version >= 0),
                bracket_version TEXT NOT NULL CHECK (length(trim(bracket_version)) > 0),
                health_version TEXT NOT NULL CHECK (length(trim(health_version)) > 0),
                kill_reason TEXT NOT NULL,
                manual_reason TEXT NOT NULL DEFAULT '',
                kill_tripped_at TEXT,
                manual_tripped_at TEXT,
                epoch_bumped_at TEXT
            )
            """
        )
        # #1 axis-split DDL: a pre-split db has no ``manual_reason`` column. Add it (the column check
        # keeps this ALTER idempotent — safe to run inside every mutation transaction). The DATA
        # migration (relocating a legacy ``manual:`` reason off the metric axis) is NOT done here — it
        # runs ONCE at construction in ``_initialize`` via ``_migrate_manual_reason_axis``. A mutation
        # must never relocate a reason (an in-flight ``manual:``-prefixed metric trip would be moved).
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(authority_versions)")
        }
        if "manual_reason" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN manual_reason TEXT NOT NULL DEFAULT ''"
            )
        # Slice-9 axis trip-time DDL: a pre-Slice-9 db has no ``*_tripped_at`` columns. Add them
        # (nullable — NULL == that axis clear, OR a legacy active axis whose stamp the construction
        # backfill fills). Idempotent (the column-presence check), so it is safe inside every mutation
        # transaction. The BACKFILL of legacy active rows runs ONCE at construction
        # (``_backfill_tripped_at``), never in a mutation's ``initialize_schema``.
        if "kill_tripped_at" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN kill_tripped_at TEXT"
            )
        if "manual_tripped_at" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN manual_tripped_at TEXT"
            )
        # Slice-11 epoch-bump-time DDL (same idempotent, mutation-safe shape as the axis stamps above).
        if "epoch_bumped_at" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN epoch_bumped_at TEXT"
            )

    @staticmethod
    def _backfill_tripped_at(connection: sqlite3.Connection) -> None:
        # Slice-9 one-time construction backfill (crash-safe, idempotent): a legacy row carrying an
        # active axis reason from before the trip-time columns existed has a NULL ``*_tripped_at``. A
        # kill-exit flatten on such a row would fall back to the frame watermark (a potential backdated
        # availability). Stamp the CONSTRUCTION wall-clock as a CONSERVATIVE provenance: it is never
        # EARLIER than the real (pre-migration) trip, so the derived ``available_at`` can only be later
        # than the true availability — the safe direction (under-claims availability, never a lookahead).
        # Runs after the manual-axis MOVE so a relocated manual reason is stamped on its own axis. The
        # ``IS NULL AND reason present`` guard makes it a no-op once stamped and on a clean/clear db.
        stamp = _encode_stamp(datetime.now(timezone.utc))
        connection.execute(
            "UPDATE authority_versions "
            "SET kill_tripped_at = ? "
            "WHERE kill_tripped_at IS NULL AND kill_reason <> ''",
            (stamp,),
        )
        connection.execute(
            "UPDATE authority_versions "
            "SET manual_tripped_at = ? "
            "WHERE manual_tripped_at IS NULL AND manual_reason <> ''",
            (stamp,),
        )
        # Slice-11: seed the epoch-bump instant for a legacy row whose kill is ACTIVE but whose bump
        # time was never recorded. PREFER the row's own axis stamps over the construction wall-clock:
        # for a Slice-9-era row those stamps already hold the real trip times, and defaulting to NOW
        # would jump the anchor from the true trip to process-start — safe in DIRECTION (never a
        # lookahead) but it would defer every decision in a live kill episode to the upgrade instant
        # and perturb the attribution ordering. The stamps are UTC ISO8601 with a fixed ``+00:00``
        # offset, so ``max()`` over them is chronological. The construction stamp is the last resort
        # (a pre-Slice-9 row that has no axis stamp either — the ones being backfilled just above).
        #
        # The gate mirrors the snapshot's DERIVED activity (reason strings are the SSOT — see
        # ``_snapshot``) rather than the stored ``kill_entries`` column, so a drifted column can never
        # skip a row the anchor considers active. A cleared row is left NULL: it carries no kill
        # knowledge to anchor, so stamping it would only push innocent availabilities forward.
        # Idempotent via the IS NULL guard.
        connection.execute(
            "UPDATE authority_versions "
            "SET epoch_bumped_at = COALESCE("
            "    max(kill_tripped_at, manual_tripped_at), kill_tripped_at, manual_tripped_at, ?) "
            "WHERE epoch_bumped_at IS NULL AND (kill_reason <> '' OR manual_reason <> '')",
            (stamp,),
        )

    @staticmethod
    def _migrate_manual_reason_axis(connection: sqlite3.Connection) -> None:
        # #1/#6 one-time data migration (crash-safe, construction-only): MOVE any legacy ``manual:``
        # reason still lodged in the metric ``kill_reason`` slot onto its own ``manual_reason`` axis.
        # Idempotent — the ``manual_reason = ''`` guard makes it a no-op once moved and on a clean db —
        # so a crash between the axis-split ALTER and this move (which strands a half-migrated row →
        # ``clear_manual_kill`` a permanent no-op) is repaired on the NEXT construction. Runs only from
        # ``_initialize`` (inside its BEGIN IMMEDIATE), never in a mutation's ``initialize_schema``.
        #
        # CASE-SENSITIVE match (GLOB, not LIKE): SQLite ``LIKE`` is ASCII case-insensitive, so a legacy
        # metric reason ``MANUAL:x`` (an UPPER-cased near-collision that is NOT the reserved lowercase
        # operator axis) would be wrongly relocated onto the manual axis, where an operator
        # ``clear_manual`` could then release a genuine metric kill. The trip guard
        # (:meth:`_reject_reserved_manual_reason`) now rejects the reserved prefix case-INSENSITIVELY so
        # no such reason can be created going forward; this migration matches only the EXACT lowercase
        # ``manual:`` prefix (GLOB is case-sensitive) so it relocates only genuine legacy manual reasons.
        connection.execute(
            f"UPDATE authority_versions "
            f"SET manual_reason = kill_reason, kill_reason = '' "
            f"WHERE kill_reason GLOB '{MANUAL_KILL_REASON_PREFIX}*' AND manual_reason = ''"
        )

    @staticmethod
    def _migrate_legacy_metric_reasons(connection: sqlite3.Connection) -> None:
        """Rewrite un-releasable legacy metric reasons onto their ``<namespace>:`` form.

        One-time, construction-only, idempotent (the equality guard makes it a no-op once
        rewritten and on a clean db), and crash-safe (it runs inside ``_initialize``'s BEGIN
        IMMEDIATE). Today it repairs exactly one legacy value: ``reducer_unavailable``, written by
        the pre-namespace runtime, which no release path could ever match — a live store carrying
        it stays killed forever. The rewrite is CONSERVATIVE: the kill remains TRIPPED
        (``kill_entries``/``kill_epoch``/``kill_tripped_at`` untouched), it merely becomes
        addressable by the ``reducer:`` release primitive, so the next healthy reducer observation
        (or the operator CLI) can release it. It never clears a kill and never touches the manual
        axis or any financial reason.
        """
        connection.execute(
            "UPDATE authority_versions SET kill_reason = ? WHERE kill_reason = ?",
            (REDUCER_UNAVAILABLE_REASON, _LEGACY_REDUCER_UNAVAILABLE_REASON),
        )

    def _reject_reserved_manual_reason(self, reason: str) -> str:
        """Normalize a METRIC-axis reason and REJECT the reserved ``manual:`` prefix (#1/#6 guard).

        The ``manual:`` prefix is the OPERATOR MANUAL axis (``set_manual_kill`` / ``trip_manual``); the
        one-time construction migration relocates any ``manual:`` reason found in the metric slot onto
        that axis. If a metric producer were ever allowed to trip with a ``manual:`` reason, the next
        construction would silently re-classify that genuine metric kill onto the manual axis (an
        operator ``clear_manual`` could then release it). Rejecting it here keeps the migration facing
        only genuine legacy rows and keeps the two axes disjoint at the source.
        """
        normalized = self._text(reason, "reason")
        # Case-INSENSITIVE reject: the construction migration matches the reserved prefix with SQLite's
        # ASCII-case-insensitive collation (historically ``LIKE``), so a metric trip with a differently
        # cased ``MANUAL:``/``Manual:`` reason would be accepted here yet later relocated onto the
        # operator manual axis (where a ``clear_manual`` could release a genuine metric kill). Reject
        # every casing at the source so the two axes stay disjoint (matches the migration's GLOB).
        # ``manual_entries:`` is the entries-only operator axis: in the metric slot no release path would
        # own it (``clear_manual`` reads the manual axis, ``clear_metric_reason`` its allowlist).
        for reserved in (MANUAL_KILL_REASON_PREFIX, MANUAL_ENTRIES_KILL_REASON_PREFIX):
            if normalized.lower().startswith(reserved):
                raise ValueError(
                    f"metric trip reason must not use the reserved '{reserved}' prefix (that is the "
                    "operator manual kill axis — use set_manual_kill/trip_manual)"
                )
        return normalized

    def initialize(
        self,
        *,
        kill_epoch: int,
        portfolio_version: int,
        bracket_version: str,
        health_version: str,
    ) -> AuthorityVersionSnapshot:
        """Create the first row killed; an explicit clear is required to allow entries."""

        epoch = self._version(kill_epoch, "kill_epoch")
        portfolio = self._version(portfolio_version, "portfolio_version")
        bracket = self._text(bracket_version, "bracket_version")
        health = self._text(health_version, "health_version")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            connection.execute(
                """
                INSERT OR IGNORE INTO authority_versions (
                    singleton_id, kill_entries, kill_epoch, portfolio_version,
                    bracket_version, health_version, kill_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _SINGLETON_ID,
                    1,
                    epoch,
                    portfolio,
                    bracket,
                    health,
                    _UNINITIALIZED_REASON,
                ),
            )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def publish_versions(
        self,
        *,
        portfolio_version: int,
        bracket_version: str,
        health_version: str,
    ) -> AuthorityVersionSnapshot:
        """Atomically publish non-kill authority versions without clearing kill."""

        portfolio = self._version(portfolio_version, "portfolio_version")
        bracket = self._text(bracket_version, "bracket_version")
        health = self._text(health_version, "health_version")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        0,
                        portfolio,
                        bracket,
                        health,
                        _UNINITIALIZED_REASON,
                    ),
                )
            else:
                current = self._snapshot(rows)
                if portfolio < current.portfolio_version:
                    raise ValueError("portfolio_version cannot decrease")
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET portfolio_version = ?, bracket_version = ?, health_version = ?
                    WHERE singleton_id = ?
                    """,
                    (portfolio, bracket, health, _SINGLETON_ID),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def trip(self, reason: str, *, now: "datetime | None" = None) -> AuthorityVersionSnapshot:
        """Block new entries on the METRIC/system axis and advance the monotonic kill epoch.

        Writes the METRIC axis (``kill_reason``) only; the operator MANUAL axis is untouched.
        ``kill_entries`` is the effective OR of the two axes (metric is now active, so it is 1).
        ``now`` (default = wall-clock UTC) stamps ``kill_tripped_at`` — the durable Slice-9 provenance
        the kill-exit lane uses to anchor a flatten's 09 ``available_at`` (only consumed when a metric
        prefix is operator-allowlisted to flatten; forbidden/observe metric reasons never read it).
        """

        normalized_reason = self._reject_reserved_manual_reason(reason)
        stamp = _encode_stamp(_require_trip_now(now))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason, kill_tripped_at, "
                    "epoch_bumped_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        normalized_reason,
                        stamp,
                        stamp,
                    ),
                )
            else:
                current = self._snapshot(rows)
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, kill_reason = ?, kill_tripped_at = ?,
                        epoch_bumped_at = ?
                    WHERE singleton_id = ?
                    """,
                    (
                        current.kill_epoch + 1,
                        normalized_reason,
                        stamp,
                        stamp,
                        _SINGLETON_ID,
                    ),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def trip_if_clear(
        self, reason: str, *, now: "datetime | None" = None
    ) -> AuthorityVersionSnapshot:
        """Trip the METRIC axis only when it is clear, without replacing an active metric kill.

        Gates on the METRIC axis (``kill_reason`` empty), NOT the effective ``kill_entries``: a
        metric condition (recovery / worker / reducer) must be able to trip its own axis even while
        an operator manual kill is independently active. The manual axis is never touched here.
        ``now`` (default = wall-clock UTC) stamps ``kill_tripped_at`` on the trip branch (Slice-9).
        """

        normalized_reason = self._reject_reserved_manual_reason(reason)
        stamp = _encode_stamp(_require_trip_now(now))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason, kill_tripped_at, "
                    "epoch_bumped_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        normalized_reason,
                        stamp,
                        stamp,
                    ),
                )
            else:
                current = self._snapshot(rows)
                if current.kill_reason:
                    connection.execute("COMMIT")
                    return current  # a metric kill already holds the axis — do not replace it
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, kill_reason = ?, kill_tripped_at = ?,
                        epoch_bumped_at = ?
                    WHERE singleton_id = ?
                    """,
                    (
                        current.kill_epoch + 1,
                        normalized_reason,
                        stamp,
                        stamp,
                        _SINGLETON_ID,
                    ),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def clear_if_reason(self, prefix: str) -> bool:
        """Clear only an active METRIC kill owned by the requested reason prefix.

        Touches the METRIC axis (``kill_reason``) ONLY — an operator manual kill on the independent
        manual axis is never cleared here, so ``kill_entries`` stays 1 while a manual kill persists.
        """

        normalized_prefix = self._text(prefix, "prefix")
        if not normalized_prefix.endswith(":"):
            raise ValueError("prefix must be a full reason namespace ending with ':'")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute("COMMIT")
                return False
            current = self._snapshot(rows)
            if (
                not current.kill_reason
                or not current.kill_reason.startswith(normalized_prefix)
                or current.bracket_version == _UNAVAILABLE_VERSION
                or current.health_version == _UNAVAILABLE_VERSION
            ):
                connection.execute("COMMIT")
                return False
            # Effective flag stays 1 if the independent manual axis is still active.
            residual = 1 if current.manual_reason else 0
            updated = connection.execute(
                """
                UPDATE authority_versions
                SET kill_entries = ?, kill_reason = '', kill_tripped_at = NULL
                WHERE singleton_id = ?
                """,
                (residual, _SINGLETON_ID),
            ).rowcount
            if updated != 1:
                raise AuthorityStoreUnavailable(_UNREADABLE_REASON)
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def clear(self) -> AuthorityVersionSnapshot:
        """Clear the METRIC axis without changing any authority version or kill epoch.

        Clears ``kill_reason`` only; an active operator manual kill keeps ``kill_entries`` at 1.
        """

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute("COMMIT")
                return self.fail_closed_snapshot()
            current = self._snapshot(rows)
            if (
                current.bracket_version == _UNAVAILABLE_VERSION
                or current.health_version == _UNAVAILABLE_VERSION
            ):
                connection.execute("COMMIT")
                return current
            residual = 1 if current.manual_reason else 0
            connection.execute(
                """
                UPDATE authority_versions
                SET kill_entries = ?, kill_reason = '', kill_tripped_at = NULL
                WHERE singleton_id = ?
                """,
                (residual, _SINGLETON_ID),
            )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def set_manual_kill(
        self, reason: str, *, now: "datetime | None" = None
    ) -> AuthorityVersionSnapshot:
        """Trip the operator MANUAL axis (``manual_reason``) and advance the kill epoch.

        The MANUAL axis is INDEPENDENT of the metric axis: a manual trip never overwrites an active
        ``kill_reason`` (so a manual clear can never later zero a still-breaching metric kill — the
        one-tick re-entry window is removed). ``kill_entries`` is the effective OR, so it is 1. The
        epoch advances so the exit axis treats it as a fresh manual episode.
        ``now`` (default = wall-clock UTC) stamps ``manual_tripped_at`` — the durable Slice-9
        provenance the kill-exit lane anchors a manual flatten's 09 ``available_at`` to (the manual
        axis is the DEFAULT flatten channel, so this stamp is load-bearing for the no-lookahead fix).

        An entries-only reason (``manual_entries:``) is REFUSED (``ValueError``, nothing written) while
        a ``manual:`` FLATTEN latch is active: that latch is released only by :func:`clear_manual`
        (STRATEGY RISK-06 "래치를 유지한다"), never downgraded by a later trip. Checked inside this
        transaction, so no concurrent trip can slip between the check and the write.
        """

        normalized_reason = self._text(reason, "reason")
        stamp = _encode_stamp(_require_trip_now(now))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason, manual_reason, "
                    "manual_tripped_at, epoch_bumped_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        "",
                        normalized_reason,
                        stamp,
                        stamp,
                    ),
                )
            else:
                current = self._snapshot(rows)
                if normalized_reason.startswith(
                    MANUAL_ENTRIES_KILL_REASON_PREFIX
                ) and current.manual_reason.startswith(MANUAL_KILL_REASON_PREFIX):
                    raise ValueError(
                        "a manual FLATTEN kill is active; an entries-only kill cannot replace it "
                        "(release it with kill-clear first)"
                    )
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, manual_reason = ?,
                        manual_tripped_at = ?, epoch_bumped_at = ?
                    WHERE singleton_id = ?
                    """,
                    (
                        current.kill_epoch + 1,
                        normalized_reason,
                        stamp,
                        stamp,
                        _SINGLETON_ID,
                    ),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def clear_manual_kill(self) -> bool:
        """Release ONLY the operator MANUAL axis; the metric axis is never touched.

        Returns False (no-op) when no manual kill is active. ``kill_entries`` stays 1 when a metric
        kill is independently active, so clearing a manual halt can never re-enable entries while a
        metric condition is still breaching (the removed one-tick window).
        """

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute("COMMIT")
                return False
            current = self._snapshot(rows)
            if not current.manual_reason:
                connection.execute("COMMIT")
                return False
            # Effective flag stays 1 if the independent metric axis is still active.
            residual = 1 if current.kill_reason else 0
            updated = connection.execute(
                """
                UPDATE authority_versions
                SET kill_entries = ?, manual_reason = '', manual_tripped_at = NULL
                WHERE singleton_id = ?
                """,
                (residual, _SINGLETON_ID),
            ).rowcount
            if updated != 1:
                raise AuthorityStoreUnavailable(_UNREADABLE_REASON)
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def is_uninitialized(self) -> bool:
        """True ONLY when the durable authority row is genuinely absent (first boot).

        Row existence is queried DIRECTLY, so this is distinct from a fail-closed
        ``read()``: a corrupt/unreadable store — or an invalid/duplicate row — raises
        :class:`AuthorityStoreUnavailable`, and a valid present row returns ``False``,
        even when that row is a real durable kill whose ``bracket_version`` is still the
        pre-publish ``unavailable`` placeholder (the same value ``fail_closed_snapshot``
        carries). Callers must not infer "fresh init" from the fail-closed marker: a
        marker check would misread a corrupt read (or a kill tripped before publish) as a
        first boot and clear a real kill (정책3). Only genuine row absence is fresh here.
        """
        try:
            with closing(self._connect()) as connection, connection:
                rows = self._rows(connection)
        except (OSError, sqlite3.Error) as error:
            raise AuthorityStoreUnavailable(_UNREADABLE_REASON) from error
        if not rows:
            return True
        try:
            self._snapshot(rows)
        except (KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise AuthorityStoreUnavailable(_UNREADABLE_REASON) from error
        return False

    def read(self) -> AuthorityVersionSnapshot:
        try:
            with closing(self._connect()) as connection, connection:
                return self.read_from_connection(connection)
        except (OSError, sqlite3.Error):
            return self.fail_closed_snapshot()

    @classmethod
    def read_from_connection(
        cls, connection: sqlite3.Connection
    ) -> AuthorityVersionSnapshot:
        """Read through a caller-owned transaction; failures are entry-killed."""

        try:
            return cls._snapshot(cls._rows(connection))
        except (KeyError, TypeError, ValueError, sqlite3.Error):
            return cls.fail_closed_snapshot()

    @classmethod
    def _require_readable(
        cls, connection: sqlite3.Connection
    ) -> AuthorityVersionSnapshot:
        try:
            return cls._snapshot(cls._rows(connection))
        except (KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise AuthorityStoreUnavailable(_UNREADABLE_REASON) from error

    @staticmethod
    def _rows(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute("SELECT * FROM authority_versions").fetchall()

    @classmethod
    def _snapshot(cls, rows: list[sqlite3.Row]) -> AuthorityVersionSnapshot:
        if len(rows) != 1:
            raise ValueError("authority store must contain exactly one row")
        row = rows[0]
        if type(row["singleton_id"]) is not int or row["singleton_id"] != _SINGLETON_ID:
            raise ValueError("authority singleton id is invalid")
        raw_kill = row["kill_entries"]
        if type(raw_kill) is not int or raw_kill not in (0, 1):
            raise ValueError("kill_entries must be a SQLite boolean")
        epoch = cls._version(row["kill_epoch"], "kill_epoch")
        portfolio = cls._version(row["portfolio_version"], "portfolio_version")
        bracket = cls._text(row["bracket_version"], "bracket_version")
        health = cls._text(row["health_version"], "health_version")
        reason = row["kill_reason"]
        if not isinstance(reason, str):
            raise ValueError("kill_reason must be text")
        manual_reason = row["manual_reason"]
        if not isinstance(manual_reason, str):
            raise ValueError("manual_reason must be text")
        # DERIVE the effective flag from the two axes so it can never drift from the reasons (the
        # stored column is validated for integrity but the reasons are the SSOT): entries are killed
        # iff the metric axis OR the manual axis is active.
        kill_entries = bool(reason) or bool(manual_reason)
        # Slice-9 durable trip provenance: parse per-axis stamps (fail-soft to None on NULL/malformed,
        # or a legacy column absent on an older row). ``_rows`` uses ``SELECT *`` so a pre-Slice-9
        # in-memory row (schema not migrated) may lack the keys — read defensively via ``keys()``.
        row_keys = row.keys()
        kill_tripped_at = (
            _decode_stamp(row["kill_tripped_at"]) if "kill_tripped_at" in row_keys else None
        )
        manual_tripped_at = (
            _decode_stamp(row["manual_tripped_at"]) if "manual_tripped_at" in row_keys else None
        )
        # Slice-11: the epoch's own bump instant, read with the same defensive/fail-soft discipline.
        epoch_bumped_at = (
            _decode_stamp(row["epoch_bumped_at"]) if "epoch_bumped_at" in row_keys else None
        )
        return AuthorityVersionSnapshot(
            kill_entries=kill_entries,
            kill_epoch=epoch,
            portfolio_version=portfolio,
            bracket_version=bracket,
            health_version=health,
            kill_reason=reason,
            manual_reason=manual_reason,
            kill_tripped_at=kill_tripped_at,
            manual_tripped_at=manual_tripped_at,
            epoch_bumped_at=epoch_bumped_at,
        )

    @staticmethod
    def _version(value: object, name: str) -> int:
        if type(value) is not int or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
        return value

    @staticmethod
    def _text(value: object, name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be non-empty text")
        return value.strip()

    @staticmethod
    def fail_closed_snapshot() -> AuthorityVersionSnapshot:
        return AuthorityVersionSnapshot(
            kill_entries=True,
            kill_epoch=0,
            portfolio_version=0,
            bracket_version=_UNAVAILABLE_VERSION,
            health_version=_UNAVAILABLE_VERSION,
            kill_reason=_UNREADABLE_REASON,
            manual_reason="",
        )


class KillProducer:
    """Apply policy decisions through reason-preserving atomic store operations."""

    @staticmethod
    def evaluate_and_apply(
        store: AuthorityVersionStore,
        facts: KillFacts,
        limits: RiskLimits,
        tuning: KillPolicyTuning,
    ) -> AuthorityVersionSnapshot:
        # 은퇴 축 유령 래치는 **어떤 판정보다 먼저** 배수한다(2026-08-04 deep-review): trip 이
        # 활성인 동안 release 분기가 실행되지 않으므로, 여기서 걸러주지 않으면 다른 축이 breach
        # 중일 때 durable 사유가 '은퇴돼 더는 생성 불가능한 문자열'을 계속 점유해 운영자 표면을
        # 오도한다. 새 트립이 불가능한 사유이므로 이 배수가 열 수 있는 것은 유령뿐이다.
        pre = store.read()
        if pre.kill_reason.startswith("drawdown:"):
            store.clear_if_reason("drawdown:")
        reason = KillPolicy.trip_reason(facts, limits, tuning)
        if reason is not None:
            # ONE TIMELINE: stamp the trip with the DECISION instant (``facts.now`` — the tick
            # watermark, read from the offset-corrected exchange clock), not a raw local
            # ``datetime.now``. ``manage_execution`` compares ``kill_tripped_at > watermark`` to
            # derive a kill-exit event's ``available_at``; if the stamp came from a local clock
            # running behind the exchange, that comparison would under-fire and backdate
            # ``available_at`` — the unsafe direction (a lookahead in the 09 ledger).
            return store.trip_if_clear(reason, now=facts.now)

        current = store.read()
        # Metric-release considers the METRIC axis only (``kill_reason``); an independently active
        # manual kill is never auto-released by the metric producer.
        if not current.kill_reason:
            return current
        prefix = KillPolicy.release_prefix(current.kill_reason, facts)
        if prefix is not None:
            store.clear_if_reason(prefix)
            return store.read()
        return current


def apply_recovery_kill(
    decision: RecoveryDecision,
    store: AuthorityVersionStore,
    *,
    health_ready: bool,
    escalation_confirmed: bool = True,
    now: "datetime | None" = None,
) -> None:
    """Bridge recovery decisions into the durable kill authority.

    health_ready must be the same health.ready that produced the decision:
    an active recovery kill feeds kill_entries back into decide_recovery, so
    ready health yields HALT_NEW (never READY) and the kill could never
    self-release on decision.state alone.

    ``escalation_confirmed`` is the caller's trip-side debounce verdict (default True =
    previous behaviour). When an escalating decision (a FAILED state or an ESCALATE action)
    arrives with ``escalation_confirmed=False``, the durable kill is NOT tripped this tick —
    the escalation has not yet persisted long enough to be treated as sustained rather than a
    self-healing transient (``app/ticks.py`` mints this verdict and NEVER passes False for a
    fail-closed cause: a FAILED state or an effect-truth loss is confirmed on the first tick).
    An unconfirmed escalation still returns WITHOUT touching the clear path, so an already-active
    recovery kill is left exactly as it is (neither re-tripped nor released). Metric (financial)
    re-evaluation is unaffected — it runs in ``run_kill_producers`` after this bridge.
    """

    if (
        decision.state is RecoveryState.FAILED
        or RecoveryAction.ESCALATE in decision.actions
    ):
        if escalation_confirmed:
            store.trip_if_clear(f"recovery:{decision.state.value}", now=now)
        return
    if decision.state is RecoveryState.READY or (
        decision.state is RecoveryState.HALT_NEW and health_ready
    ):
        store.clear_if_reason("recovery:")


class ClaimRateCounts(NamedTuple):
    """The two freq-kill axis counts read over ONE window (KILL-1)."""

    entry: int
    add: int


def claims_in_window(
    claim_counter,
    *,
    now: datetime,
    tuning: KillPolicyTuning,
) -> ClaimRateCounts:
    """Derive BOTH rate counts with the cutoff pinned to tuning.window_minutes.

    Single derivation point so the trip thresholds and the counted window can never
    desynchronize across assemblies — and, since KILL-1, so the ENTRY and ADD axes are always
    counted over the SAME instant (two cutoffs computed independently could straddle a claim
    and make one axis's release rule disagree with the other's trip).
    """

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    cutoff = now - timedelta(minutes=tuning.window_minutes)
    counts = ClaimRateCounts(
        entry=claim_counter.count_entry_claims_since(cutoff),
        add=claim_counter.count_add_claims_since(cutoff),
    )
    for value in counts:
        if type(value) is not int or value < 0:
            raise ValueError("claim counter must return a non-negative integer")
    return counts


def run_kill_producers(
    store: AuthorityVersionStore,
    *,
    decision: RecoveryDecision,
    health_ready: bool,
    facts: KillFacts,
    limits: RiskLimits,
    tuning: KillPolicyTuning,
    escalation_confirmed: bool = True,
) -> AuthorityVersionSnapshot:
    """Apply the recovery bridge, then metric policy — in that order, one call.

    The order is load-bearing: a recovery clear must be followed by metric
    re-evaluation in the same tick so a still-breaching metric condition
    (masked while the recovery reason held the single kill slot) re-trips
    before any claim can observe the cleared flag.

    ``escalation_confirmed`` (default True = previous behaviour) is forwarded to the recovery
    bridge as the trip-side debounce verdict: a not-yet-sustained recovery escalation is not
    tripped this tick. The metric policy pass below is NOT gated by it — financial breaches
    (daily_loss / drawdown / entry_rate / add_rate) and their re-trip-after-recovery-clear contract are
    untouched.
    """

    apply_recovery_kill(
        decision,
        store,
        health_ready=health_ready,
        escalation_confirmed=escalation_confirmed,
        now=facts.now,
    )
    return KillProducer.evaluate_and_apply(store, facts, limits, tuning)


# ── Unified operator kill input (C10-14 · ARCHITECTURE.md §4-3 · appendix S-11) ────────────────────
# The operator's manual kill commands reach the v3 operator inbox through these two bottlenecks ONLY:
# trip_manual → KILL_FLATTEN (default) / KILL_ENTRIES (``entries_only``), clear_manual → KILL_CLEAR.
# Each writes the Arm A store FIRST and records the inbox row after it. The writer is the v3 contract
# function ``operator_command`` (package ``crypto_contracts`` under ``<repo>/python/src``, stdlib
# only); ``.venv-win`` is frozen (ARCH §4-4: no install), so the package is reached by path.
_V3_CONTRACTS_SRC = Path(__file__).resolve().parents[4] / "python" / "src"
_TRIP_MANUAL_SOURCE = "arm_a:storage.kill.trip_manual"
_CLEAR_MANUAL_SOURCE = "arm_a:storage.kill.clear_manual"
_DEFAULT_CLEAR_NOTE = "kill-clear"


def _record_operator_command(
    store: AuthorityVersionStore, command: str, note: str, source: str, arm_a_state: str
) -> None:
    """Record ``command`` in the v3 operator inbox AFTER the Arm A write; raise if it is not recorded.

    The inbox lives in the data root that holds this Arm A store (``data/auto_trade_runtime/
    runtime.sqlite3`` → ``data/``), so a store under a test or sandbox directory can never command the
    live v3 runtime. The import is deferred to this call so a broken v3 package fails only the inbox
    half, never the Arm A latch already written. Every failure (import, path, SQLite, validation)
    becomes :class:`OperatorInboxWriteError` with the cause chained — never swallowed.
    """
    try:
        if str(_V3_CONTRACTS_SRC) not in sys.path:
            sys.path.append(str(_V3_CONTRACTS_SRC))
        from crypto_contracts.operator_inbox import operator_command

        record = operator_command(
            command, note, source, data_root=store.path.resolve().parent.parent
        )
    except Exception as error:
        raise OperatorInboxWriteError(command, arm_a_state) from error
    logger.info(
        "operator inbox recorded %s seq=%d nonce=%s (Arm A: %s)",
        record.command,
        record.seq,
        record.nonce,
        arm_a_state,
    )


def trip_manual(
    store: AuthorityVersionStore,
    note: str,
    *,
    now: "datetime | None" = None,
    entries_only: bool = False,
) -> AuthorityVersionSnapshot:
    """Operator-initiated (대표님) manual kill trip — the manual FULL-EXIT channel.

    건의 2026-07-20 판정: a manual trip is the ONLY reason approved to flatten every open position on
    demand (it is the manage kill-exit allowlist default). It writes the INDEPENDENT manual axis
    (:meth:`AuthorityVersionStore.set_manual_kill`), namespaced under ``manual:`` so
    :func:`clear_manual` and the kill-exit allowlist match it and no metric-release prefix ever
    auto-clears it — a manual halt persists until an explicit :func:`clear_manual`.

    #1 axis split (removes the one-tick re-entry window): the manual trip NO LONGER overwrites an
    active metric/system ``kill_reason``. Both axes coexist and ``kill_entries`` is their OR, so a
    subsequent :func:`clear_manual` releases ONLY the manual axis and can never re-enable entries
    while a metric condition is still breaching. The exit axis reads the manual reason on its own
    axis (``manual_reason``) to flatten.

    Operator note: a manual trip flattens even DURING a system-degradation kill (``recovery:`` /
    ``authority_facts_invalid:`` / …) that the code-hard veto blocks for AUTOMATED reasons — that
    guard exists because a blind auto-flatten mid-degradation is dangerous, whereas a MANUAL flatten
    is the operator's explicit, informed choice (reduce-only shadow), so it is intentionally not
    vetoed; the metric axis keeps blocking new entries throughout.

    ``entries_only`` (C10-14, CLI ``kill-manual --entries-only``) trips the manual axis under
    ``manual_entries:<note>`` instead: new entries blocked, NOTHING flattened. It is refused while a
    ``manual:`` FLATTEN latch is active (see :meth:`AuthorityVersionStore.set_manual_kill`).

    Unified kill input (ARCH §4-3): after the Arm A write the same command is recorded in the v3
    operator inbox — ``KILL_FLATTEN``, or ``KILL_ENTRIES`` with ``entries_only``. If that record fails,
    :class:`OperatorInboxWriteError` is raised and the Arm A latch STAYS tripped (a kill is never
    rolled back); the caller reports the failure (CLI exit != 0, Telegram failure reply).
    """
    normalized = note.strip()
    if not normalized:
        raise ValueError("manual kill note must be non-empty")
    prefix = MANUAL_ENTRIES_KILL_REASON_PREFIX if entries_only else MANUAL_KILL_REASON_PREFIX
    snapshot = store.set_manual_kill(f"{prefix}{normalized}", now=now)
    _record_operator_command(
        store,
        "KILL_ENTRIES" if entries_only else "KILL_FLATTEN",
        normalized,
        _TRIP_MANUAL_SOURCE,
        f"manual kill ON reason={snapshot.manual_reason!r} epoch={snapshot.kill_epoch}",
    )
    return snapshot


def clear_metric_reason(store: AuthorityVersionStore, prefix: str) -> bool:
    """Operator escape hatch: release an OPERATIONAL metric kill by reason namespace.

    Returns True only when an active metric kill owned by ``prefix`` was actually released; False
    when no such kill is active (or the store is still pre-publish, which
    :meth:`AuthorityVersionStore.clear_if_reason` refuses fail-closed). The MANUAL axis is never
    touched, so a manual halt survives this call.

    ``prefix`` is normalized to a ``<namespace>:`` form and must be in
    :data:`OPERATOR_CLEARABLE_METRIC_PREFIXES` — the operational axes whose producer re-trips on
    the next tick if the condition still holds. A FINANCIAL/RATE breach (``daily_loss:`` /
    ``drawdown:`` / ``entry_rate:`` / ``add_rate:``) is rejected here: those are released only by
    their own policy rule, and letting an operator zero them would be a 정책3 (kill-switch) bypass.
    """
    normalized = prefix.strip()
    if not normalized:
        raise ValueError("metric kill prefix must be non-empty")
    if not normalized.endswith(":"):
        normalized = f"{normalized}:"
    if normalized not in OPERATOR_CLEARABLE_METRIC_PREFIXES:
        allowed = ", ".join(sorted(OPERATOR_CLEARABLE_METRIC_PREFIXES))
        raise ValueError(
            f"'{normalized}' is not an operator-clearable metric kill namespace "
            f"(allowed: {allowed}) — financial breaches release only by their own policy rule"
        )
    return store.clear_if_reason(normalized)


def clear_manual(store: AuthorityVersionStore, *, note: str = _DEFAULT_CLEAR_NOTE) -> bool:
    """Release ONLY the active manual kill axis (never the independent metric axis).

    Returns False (no-op) when no manual kill is active. A concurrent metric/system kill keeps
    ``kill_entries`` at 1, so entries stay blocked until the metric condition itself clears — there
    is no window where a manual clear re-enables entries over a still-breaching metric kill.

    Unified kill input (ARCH §4-3): after the Arm A clear, ``KILL_CLEAR`` is recorded in the v3
    operator inbox with ``note`` as its reason — also when no Arm A manual kill was active, because the
    operator's clear command is itself the v3 release signal (v3 allows new risk only after a KILL_CLEAR
    row, ARCH §6-3). If that record fails, :class:`OperatorInboxWriteError` is raised: the Arm A clear
    stands and v3 stays killed (no KILL_CLEAR row) — the fail-closed side.
    """
    normalized = note.strip()
    if not normalized:
        raise ValueError("kill-clear note must be non-empty")
    cleared = store.clear_manual_kill()
    _record_operator_command(
        store,
        "KILL_CLEAR",
        normalized,
        _CLEAR_MANUAL_SOURCE,
        "manual kill released" if cleared else "no manual kill was active",
    )
    return cleared


__all__ = [
    "ADD_RATE_KILL_REASON_PREFIX",
    "DEFAULT_ADD_RATE_COUNT",
    "DEFAULT_ENTRY_RATE_COUNT",
    "DEFAULT_EXIT_FLATTEN_PREFIXES",
    "DEFAULT_EXIT_OBSERVE_PREFIXES",
    "ENTRY_RATE_KILL_REASON_PREFIX",
    "FORBIDDEN_EXIT_KILL_PREFIXES",
    "MANUAL_ENTRIES_KILL_REASON_PREFIX",
    "MANUAL_KILL_REASON_PREFIX",
    "OPERATOR_CLEARABLE_METRIC_PREFIXES",
    "REDUCER_KILL_REASON_PREFIX",
    "REDUCER_UNAVAILABLE_REASON",
    "AuthorityStoreUnavailable",
    "AuthorityVersionSnapshot",
    "AuthorityVersionStore",
    "ClaimRateCounts",
    "KillFacts",
    "KillPolicy",
    "KillPolicyTuning",
    "KillProducer",
    "OperatorInboxWriteError",
    "apply_recovery_kill",
    "claims_in_window",
    "derive_add_rate_count",
    "derive_entry_rate_count",
    "clear_manual",
    "clear_metric_reason",
    "reason_demands_flatten",
    "run_kill_producers",
    "snapshot_demands_flatten",
    "trip_manual",
]
