from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Barrier, BrokenBarrierError

import pytest

from auto_trade.execution.models import OrderAction, OrderKind, build_approved_order
from auto_trade.storage.config import (
    CORE_SYMBOLS,
    KILL_ADD_RATE_COUNT_KEY,
    KILL_ENTRY_RATE_COUNT_KEY,
)
import auto_trade.storage.effect_store as effect_store_module
from auto_trade.storage.effect_store import EffectState, SqliteEffectStore
import auto_trade.storage.kill as kill_module
from auto_trade.storage.kill import (
    MANUAL_KILL_REASON_PREFIX,
    AuthorityStoreUnavailable,
    AuthorityVersionStore,
    clear_manual,
    trip_manual,
)
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.storage.recovery import (
    RecoveryAction,
    RecoveryDecision,
    RecoveryState,
)
from auto_trade.risk.models import RiskLimits
from tests.auto_trade.execution.test_models_approval import (
    NOW as EFFECT_NOW,
    _context,
    _decision_and_intent,
)


NOW = datetime(2026, 7, 17, 12, tzinfo=timezone.utc)


def _initialized_store(path) -> AuthorityVersionStore:
    store = AuthorityVersionStore(path)
    store.initialize(
        kill_epoch=5,
        portfolio_version=9,
        bracket_version="brackets-v1",
        health_version="health-v2",
    )
    return store


def _ready_store(path) -> AuthorityVersionStore:
    store = _initialized_store(path)
    assert not store.clear().kill_entries
    return store


def _facts(**changes):
    values = dict(
        daily_pnl=0.0,
        equity=10_000.0,
        drawdown_fraction=0.0,
        entry_claims_in_window=0,
        add_claims_in_window=0,
        now=NOW,
    )
    values.update(changes)
    return kill_module.KillFacts(**values)


def _distinct_effect(index: int):
    decision, intent = _decision_and_intent()
    intent = replace(
        intent,
        intent_id=f"entry-{index}",
        payload_digest=f"intent-digest-{index}",
        reservation_group_id=f"scenario:group-{index}",
    )
    reservation = replace(
        decision.reservation,
        reservation_id=f"reservation-{index}",
        group_id=intent.reservation_group_id,
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        # Margin headroom for the inverted sizing (2026-07-21): the policy notional is 1.0x equity,
        # so cloning this single approval N times exceeds the snapshot margin cap on the SECOND
        # clone. These tests exercise claim-rate / kill / cap-group semantics, not margin policy.
        portfolio_margin_cap_cash=1_000_000.0,
    )
    approval = replace(
        decision.approval,
        approval_id=f"approval-{index}",
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        reservation_id=reservation.reservation_id,
    )
    order = build_approved_order(
        intent=intent,
        approval=approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id=f"v3-approval-{index}",
        quantity=approval.quantity,
    )
    return order, replace(decision, approval=approval, reservation=reservation)


def _claim_effect(
    store: SqliteEffectStore,
    *,
    path,
    index: int,
    claimed_at: datetime,
) -> None:
    order, decision = _distinct_effect(index)
    store.prepare(order, decision.reservation)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", claimed_at, timedelta(minutes=1)
    )
    outcome = store.claim(order, _context(decision, now=claimed_at), lease)
    assert outcome.state is EffectState.CLAIMED


def test_boot_loads_persisted_kill(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = _initialized_store(path)
    store.clear()

    tripped = store.trip("manual trip")
    loaded = AuthorityVersionStore(path).read()

    assert tripped.kill_entries
    assert tripped.kill_epoch == 6
    assert loaded == tripped


def test_kill_store_unreadable_fails_closed(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = _initialized_store(path)
    store.clear()
    path.unlink()
    path.mkdir()

    state = store.read()

    assert state.kill_entries
    assert state.kill_reason == "authority_store_unreadable"


def test_is_uninitialized_true_only_on_absent_row(tmp_path) -> None:
    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")

    assert store.is_uninitialized() is True

    store.initialize(
        kill_epoch=0,
        portfolio_version=0,
        bracket_version="brackets-v1",
        health_version="health-v1",
    )
    assert store.is_uninitialized() is False


def test_is_uninitialized_false_for_kill_tripped_before_publish(tmp_path) -> None:
    # A kill tripped before the bracket publish inserts a REAL row whose bracket_version is
    # still the ``unavailable`` placeholder (== the fail-closed marker's value). Row existence
    # is queried directly, so this is an existing row (restart), never a fresh init.
    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")
    tripped = store.trip("drawdown:limit")

    assert tripped.bracket_version == "unavailable"
    assert store.is_uninitialized() is False


def test_is_uninitialized_raises_when_store_unreadable(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = _initialized_store(path)
    path.unlink()
    path.mkdir()

    with pytest.raises(AuthorityStoreUnavailable):
        store.is_uninitialized()


def test_clear_preserves_epoch_and_published_versions(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    store = _initialized_store(path)
    store.publish_versions(
        portfolio_version=10,
        bracket_version="brackets-v2",
        health_version="health-v3",
    )
    tripped = store.trip("manual trip")

    cleared = store.clear()

    assert not cleared.kill_entries
    assert cleared.kill_epoch == tripped.kill_epoch
    assert cleared.portfolio_version == 10
    assert cleared.bracket_version == "brackets-v2"
    assert cleared.health_version == "health-v3"


def test_clear_cannot_open_an_uninitialized_authority(tmp_path) -> None:
    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")
    tripped = store.trip("pre-bootstrap trip")

    cleared = store.clear()

    assert tripped.kill_entries
    assert cleared.kill_entries
    assert cleared.kill_epoch == tripped.kill_epoch


def test_trip_if_clear_preserves_existing_kill(tmp_path) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")
    manual = store.trip("drawdown:operator")  # a foreign METRIC kill (manual: is now reserved, #D)

    merged = store.trip_if_clear("entry_rate:5/10m")

    assert merged == manual
    assert store.read() == manual


def test_clear_if_reason_does_not_clear_other_reasons(tmp_path) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")
    manual = store.trip("drawdown:operator")  # a foreign METRIC kill (manual: is now reserved, #D)

    cleared = store.clear_if_reason("entry_rate:")

    assert not cleared
    assert store.read() == manual


def test_conditional_kill_operations_keep_missing_row_fail_closed(tmp_path) -> None:
    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")

    tripped = store.trip_if_clear("recovery:failed")

    assert tripped.kill_entries
    assert tripped.kill_epoch == 1
    assert tripped.kill_reason == "recovery:failed"
    assert not store.clear_if_reason("recovery:")
    assert store.read() == tripped


def test_effect_store_migrates_claimed_at_for_existing_database(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE effect_outbox (
                effect_id TEXT PRIMARY KEY,
                approval_id TEXT NOT NULL UNIQUE,
                client_order_id TEXT NOT NULL UNIQUE,
                payload_digest TEXT NOT NULL,
                state TEXT NOT NULL,
                owner_fencing_token INTEGER,
                reason TEXT NOT NULL
            )
            """
        )

    SqliteEffectStore(path)

    with sqlite3.connect(path) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(effect_outbox)")
        }
    assert {"claimed_at", "action"} <= columns


def test_effect_store_claimed_at_migration_is_concurrency_safe(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / "runtime.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE effect_outbox (
                effect_id TEXT PRIMARY KEY,
                approval_id TEXT NOT NULL UNIQUE,
                client_order_id TEXT NOT NULL UNIQUE,
                payload_digest TEXT NOT NULL,
                state TEXT NOT NULL,
                owner_fencing_token INTEGER,
                reason TEXT NOT NULL
            )
            """
        )
    real_connect = sqlite3.connect
    migration_reads = Barrier(2)

    class CoordinatedMixin:
        def execute(self, sql, parameters=()):
            cursor = super().execute(sql, parameters)
            if sql.strip() == "PRAGMA table_info(effect_outbox)":
                try:
                    migration_reads.wait(timeout=0.2)
                except BrokenBarrierError:
                    return cursor
            return cursor

    def coordinated_connect(*args, **kwargs):
        # The store asks for its own connection factory (the pooled handle in
        # infra/sqlite_conn); coordinate ON TOP of it instead of replacing it.
        base = kwargs.pop("factory", sqlite3.Connection)
        factory = type("CoordinatedConnection", (CoordinatedMixin, base), {})
        return real_connect(*args, factory=factory, **kwargs)

    monkeypatch.setattr(effect_store_module.sqlite3, "connect", coordinated_connect)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(SqliteEffectStore, path) for _ in range(2)]
        for future in futures:
            future.result()


def test_daily_loss_trips_and_releases_next_kst_day(tmp_path) -> None:
    # 리스크 일 경계 = KST 00:00 (= 15:00 UTC). NOW = 12:00 UTC 07-17 = 21:00 KST 07-17 → KST 자정은
    # NOW+3h (15:00 UTC). 23:59 KST(=14:59 UTC)엔 아직 같은 KST일이라 트립 유지, 00:00 KST 다음날엔 해제.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    limits = RiskLimits(max_daily_loss_fraction=0.05)
    tuning = kill_module.KillPolicyTuning()

    tripped = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(daily_pnl=-500.0),
        limits,
        tuning,
    )
    same_kst_day = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(now=NOW + timedelta(hours=2, minutes=59)),  # 14:59 UTC = 23:59 KST 07-17 (같은 KST일)
        limits,
        tuning,
    )
    next_kst_day = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(now=NOW + timedelta(hours=3)),  # 15:00 UTC = 00:00 KST 07-18 (다음 KST일 → 해제)
        limits,
        tuning,
    )

    assert tripped.kill_reason == "daily_loss:2026-07-17"  # KST 달력일
    assert same_kst_day == tripped  # 23:59 KST: 트립 유지
    assert not next_kst_day.kill_entries  # 00:00 KST 다음날: 해제
    assert next_kst_day.kill_epoch == tripped.kill_epoch


def test_drawdown_axis_is_retired_and_never_trips(tmp_path) -> None:
    # 2026-08-04 대표님 지시로 은퇴: 전기간 고점 대비 낙폭 게이트는 해제 경로가 존재할 수 없는
    # 영구 잠금이었다(회복에 필요한 거래를 자신이 차단). 극단 낙폭 사실이 들어와도 이 정책은
    # 더 이상 트립하지 않는다 — 일 단위 제동은 daily_loss: 가 소유(다음 KST 날 자동 해제).
    store = _ready_store(tmp_path / "runtime.sqlite3")
    limits = RiskLimits()
    tuning = kill_module.KillPolicyTuning()

    snap = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(drawdown_fraction=0.99),
        limits,
        tuning,
    )

    assert not snap.kill_entries
    assert not hasattr(limits, "max_drawdown_fraction")  # 다이얼·필드까지 함께 은퇴(죽은 다이얼 금지)


def test_a_legacy_drawdown_latch_self_drains_on_the_next_evaluation(tmp_path) -> None:
    # 은퇴 완결(codex·grok 합치 S1): 배포 전에 저장됐거나 백업 복원으로 되살아난 drawdown 래치는
    # 다음 정책 평가에서 스스로 풀린다 — 은퇴 축이 영구 잠금을 남길 수 있는 경로를 코드가 봉쇄한다.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    store.trip_if_clear("drawdown:limit")
    assert store.read().kill_entries

    snap = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(drawdown_fraction=0.99),  # 사실이 여전히 극단이어도 — 축이 은퇴라 무의미
        RiskLimits(),
        kill_module.KillPolicyTuning(),
    )

    assert not snap.kill_entries
    assert snap.kill_reason in ("", None)


def test_entry_rate_trips_at_threshold_and_releases_on_drain(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    effect_store = SqliteEffectStore(path)
    order, _ = _distinct_effect(0)
    authority = effect_store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    outside = EFFECT_NOW + timedelta(seconds=1)
    _claim_effect(effect_store, path=path, index=1, claimed_at=outside)
    ready_order, ready_decision = _distinct_effect(2)
    effect_store.prepare(ready_order, ready_decision.reservation)

    cutoff = EFFECT_NOW + timedelta(seconds=1, microseconds=500_000)
    assert effect_store.count_entry_claims_since(EFFECT_NOW) == 1
    assert effect_store.count_entry_claims_since(cutoff) == 0
    assert effect_store.count_add_claims_since(EFFECT_NOW) == 0
    same_instant_different_offset = outside.astimezone(
        timezone(timedelta(hours=9))
    )
    assert effect_store.count_entry_claims_since(same_instant_different_offset) == 1

    authority.trip("drawdown:test-denied-claim")  # a METRIC kill (manual: is now reserved, #D)
    denied_lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox",
        "executor-a",
        EFFECT_NOW + timedelta(seconds=2),
        timedelta(minutes=1),
    )
    denied = effect_store.claim(
        ready_order,
        _context(ready_decision, now=EFFECT_NOW + timedelta(seconds=2)),
        denied_lease,
    )
    assert denied.state is EffectState.DENIED
    with sqlite3.connect(path) as connection:
        timestamps = dict(
            connection.execute(
                "SELECT approval_id, claimed_at FROM effect_outbox"
            ).fetchall()
        )
    recorded = timestamps["approval-1"]
    assert recorded == outside.isoformat()
    assert timestamps["approval-2"] is None
    assert effect_store.count_entry_claims_since(EFFECT_NOW) == 1
    authority.clear()

    tuning = kill_module.KillPolicyTuning()
    # STRICTLY ABOVE (2026-07-27): the ceiling IS the legitimate maximum, so exactly ``count`` claims
    # must NOT trip — only one more does. (The off-by-one lock lives in its own test below.)
    at_ceiling = kill_module.KillProducer.evaluate_and_apply(
        authority,
        _facts(entry_claims_in_window=tuning.count),
        RiskLimits(),
        tuning,
    )
    assert not at_ceiling.kill_entries
    tripped = kill_module.KillProducer.evaluate_and_apply(
        authority,
        _facts(entry_claims_in_window=tuning.count + 1),
        RiskLimits(),
        tuning,
    )
    not_drained = kill_module.KillProducer.evaluate_and_apply(
        authority,
        _facts(entry_claims_in_window=1),
        RiskLimits(),
        tuning,
    )
    drained = kill_module.KillProducer.evaluate_and_apply(
        authority,
        _facts(entry_claims_in_window=0),
        RiskLimits(),
        tuning,
    )

    assert tripped.kill_reason.startswith("entry_rate:")
    assert not_drained == tripped
    assert not drained.kill_entries
    assert drained.kill_epoch == tripped.kill_epoch


# ---------------------------------------------------------- KILL-1: ENTRY / ADD are separate axes


def test_add_claims_never_feed_the_entry_rate_axis(tmp_path) -> None:
    """THE regression this slice exists for: planned pyramiding must not kill NEW entries.

    실측 2026-07-26T15:54Z: a 10-minute window held 5 ADD + 1 ENTRY claim, the single summed
    counter read 6 >= 5 and latched ``entry_rate:6/10m`` — correct 계단식 증량 blocked the whole
    scan lane. With the axes split the ENTRY axis sees only its own 1 claim and never trips.
    """
    store = _ready_store(tmp_path / "runtime.sqlite3")
    tuning = kill_module.KillPolicyTuning()
    # Both ceilings are DERIVED from structure, so each must sit ABOVE its own axis's legitimate
    # maximum: ADD >= one full planned increment budget, ENTRY > the concurrent-position ceiling
    # (a normally-full book must never trip its own entry axis — the 2026-07-27 self-block fix).
    assert tuning.count > len(CORE_SYMBOLS)
    assert tuning.add_count >= len(CORE_SYMBOLS)

    live_window = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=1, add_claims_in_window=5),
        RiskLimits(),
        tuning,
    )

    assert not live_window.kill_entries
    assert live_window.kill_reason == ""

    # And an ADD burst ALONE — even one an order of magnitude past the old entry threshold —
    # leaves the entry axis untouched while it stays under the derived ADD ceiling.
    heavy_adds = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=0, add_claims_in_window=tuning.add_count - 1),
        RiskLimits(),
        tuning,
    )

    assert not heavy_adds.kill_entries


def test_add_rate_trips_on_its_own_ceiling_and_releases_on_its_own_drain(tmp_path) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")
    tuning = kill_module.KillPolicyTuning()

    tripped = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=0, add_claims_in_window=tuning.add_count + 1),
        RiskLimits(),
        tuning,
    )
    # A drained ENTRY window must NOT release an ADD latch (per-axis release, not a shared one).
    entry_drained = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=0, add_claims_in_window=1),
        RiskLimits(),
        tuning,
    )
    drained = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=0, add_claims_in_window=0),
        RiskLimits(),
        tuning,
    )

    assert tripped.kill_entries
    assert tripped.kill_reason == (
        f"{kill_module.ADD_RATE_KILL_REASON_PREFIX}{tuning.add_count + 1}/10m"
    )
    assert entry_drained == tripped
    assert not drained.kill_entries
    assert drained.kill_epoch == tripped.kill_epoch


def test_entry_rate_latch_is_not_released_by_a_drained_add_window(tmp_path) -> None:
    """Mirror of the above: the ENTRY latch releases on ITS OWN window only."""
    store = _ready_store(tmp_path / "runtime.sqlite3")
    tuning = kill_module.KillPolicyTuning()

    tripped = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=tuning.count + 1, add_claims_in_window=0),
        RiskLimits(),
        tuning,
    )
    held = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=2, add_claims_in_window=0),
        RiskLimits(),
        tuning,
    )

    assert tripped.kill_reason.startswith(kill_module.ENTRY_RATE_KILL_REASON_PREFIX)
    assert held == tripped


def test_a_drained_axis_is_not_released_while_the_other_axis_breaches(tmp_path) -> None:
    """Fail-closed across the split: releasing per-axis must never open entries mid-breach.

    ``KillProducer.evaluate_and_apply`` only reaches the release path when NO axis is tripping, so
    an ``entry_rate:`` latch whose own window drained stays up while ADD is still over its ceiling.
    The reason LABEL lags (it still names the axis that latched first — the same pre-existing
    behaviour as a ``daily_loss:`` label holding through a drawdown breach); the important
    invariant is that ``kill_entries`` never drops while any axis breaches.
    """
    store = _ready_store(tmp_path / "runtime.sqlite3")
    tuning = kill_module.KillPolicyTuning()

    tripped = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=tuning.count + 1, add_claims_in_window=0),
        RiskLimits(),
        tuning,
    )
    entry_drained_add_breaching = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=0, add_claims_in_window=tuning.add_count + 1),
        RiskLimits(),
        tuning,
    )
    both_drained = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(entry_claims_in_window=0, add_claims_in_window=0),
        RiskLimits(),
        tuning,
    )

    assert tripped.kill_entries
    assert entry_drained_add_breaching.kill_entries  # NOT released mid-breach
    assert entry_drained_add_breaching.kill_reason == tripped.kill_reason
    assert not both_drained.kill_entries


def test_add_rate_default_tracks_pyramid_unit_cap() -> None:
    """Lock test: the mirrored Turtle unit cap in kill.py may never drift from ``AddConfig``.

    ``infra`` deliberately does not import the 08 manage layer for the safety-critical kill
    authority, so the default is a mirrored literal — pinned here (and the PRODUCTION value is
    derived from the live AddConfig in ``app/bootstrap``, covered separately).
    """
    from auto_trade.position.adds import AddConfig

    assert kill_module._REFERENCE_PYRAMID_MAX_ADDS == AddConfig().pyramid_max_adds
    assert kill_module.DEFAULT_ADD_RATE_COUNT == kill_module.derive_add_rate_count(
        symbol_count=len(CORE_SYMBOLS),
        pyramid_max_adds=AddConfig().pyramid_max_adds,
    )
    # core symbols x (3 Turtle units + 1 scenario-planned ladder rung) — 5 symbols since 2026-09-05
    # (DOGE retired), so 5 x 4 = 20; the literal tracks ``CORE_SYMBOLS`` on purpose.
    assert kill_module.DEFAULT_ADD_RATE_COUNT == len(CORE_SYMBOLS) * 4 == 20


def test_derive_add_rate_count_follows_its_structural_inputs() -> None:
    assert (
        kill_module.derive_add_rate_count(symbol_count=2, pyramid_max_adds=3) == 8
    )
    assert (
        kill_module.derive_add_rate_count(symbol_count=6, pyramid_max_adds=1) == 12
    )
    for bad in ({"symbol_count": 0}, {"pyramid_max_adds": 0}, {"symbol_count": 1.5}):
        kwargs = {"symbol_count": 6, "pyramid_max_adds": 3}
        kwargs.update(bad)
        with pytest.raises(ValueError):
            kill_module.derive_add_rate_count(**kwargs)


def test_kill_tuning_from_tuning_prefers_dial_over_derived_over_default() -> None:
    assert kill_module.KillPolicyTuning.from_tuning({}).add_count == (
        kill_module.DEFAULT_ADD_RATE_COUNT
    )
    assert kill_module.KillPolicyTuning.from_tuning({}).count == (
        kill_module.DEFAULT_ENTRY_RATE_COUNT
    )
    derived = kill_module.KillPolicyTuning.from_tuning(
        None, derived_add_count=12, derived_entry_count=30
    )
    assert (derived.count, derived.add_count) == (30, 12)
    # An unsupplied derivation falls back to the module default (never a stale literal).
    assert kill_module.KillPolicyTuning.from_tuning(None, derived_add_count=12).count == (
        kill_module.DEFAULT_ENTRY_RATE_COUNT
    )
    dialled = kill_module.KillPolicyTuning.from_tuning(
        {
            KILL_ADD_RATE_COUNT_KEY: 9.0,
            KILL_ENTRY_RATE_COUNT_KEY: 3.0,
        },
        derived_add_count=12,
        derived_entry_count=30,
    )
    assert (dialled.count, dialled.add_count) == (3, 9)
    assert dialled.window_minutes == 10  # never dial-forked (one window for both axes)


def test_entry_rate_default_is_derived_above_the_structural_normal_maximum() -> None:
    """Lock test (2026-07-27 self-block fix): the ENTRY ceiling may never sit at/below normal use.

    The old hand-picked ``count = 5`` was BELOW the concurrent-position ceiling (6 core symbols x one
    open position each), so filling the book tripped ``entry_rate:`` on the 6th entry and the release
    rule then demanded a full 10 minutes with ZERO entries. The default is derived now, and this pins
    both halves of the correction: it must CLEAR the structural maximum (no self-block) and it must
    stay a runaway defence — a first revision derived the turnover term from the scan cadence (=20,
    "every symbol re-enters every scan tick"), which is the runaway profile itself and would have
    loosened the axis ~25x. The observed normal maximum over 5 live days is 3 entries per window.
    """
    assert kill_module.DEFAULT_ENTRY_RATE_COUNT == kill_module.derive_entry_rate_count(
        symbol_count=len(CORE_SYMBOLS)
    )
    # core symbols x (1 concurrent position + 1 legitimate turnover per 10m window) — 5 symbols
    # since 2026-09-05 (DOGE retired), so 5 x 2 = 10; the literal tracks ``CORE_SYMBOLS`` on purpose.
    assert kill_module._MAX_REENTRIES_PER_WINDOW == 1
    assert kill_module.DEFAULT_ENTRY_RATE_COUNT == len(CORE_SYMBOLS) * 2 == 10
    # No self-block: strictly above a fully-populated book...
    assert kill_module.DEFAULT_ENTRY_RATE_COUNT > len(CORE_SYMBOLS)
    # ...and still a real bound: >= 3x the measured busiest window (3 entries per 10m over 5 live
    # days; 4x at 6 symbols, 3.3x at 5), far under the runaway profile a scan-cadence turnover term
    # would have produced.
    assert kill_module.DEFAULT_ENTRY_RATE_COUNT >= 3 * 3
    assert kill_module.DEFAULT_ENTRY_RATE_COUNT < len(CORE_SYMBOLS) * (1 + 20)


def test_derive_entry_rate_count_follows_its_structural_inputs() -> None:
    # The book scales the ceiling; the turnover term is an explicit, named input (never inlined).
    assert kill_module.derive_entry_rate_count(symbol_count=2) == 4
    assert kill_module.derive_entry_rate_count(symbol_count=6) == 12
    assert kill_module.derive_entry_rate_count(
        symbol_count=6, max_reentries_per_window=2
    ) == 18
    # Zero turnover is a legal (tightest sane) policy: exactly one full book, no re-entry.
    assert kill_module.derive_entry_rate_count(
        symbol_count=6, max_reentries_per_window=0
    ) == 6
    for bad in (
        {"symbol_count": 0},
        {"symbol_count": -1},
        {"symbol_count": 1.5},
        {"max_reentries_per_window": -1},
        {"max_reentries_per_window": 1.5},
    ):
        kwargs = {"symbol_count": 6}
        kwargs.update(bad)
        with pytest.raises(ValueError):
            kill_module.derive_entry_rate_count(**kwargs)


@pytest.mark.parametrize("axis", ("entry", "add"))
def test_the_legitimate_maximum_does_not_trip_either_freq_axis(tmp_path, axis) -> None:
    """Off-by-one lock (2026-07-27): ``>=`` made the DERIVED legitimate maximum trip its own kill.

    Both ceilings are derived AS the normal maximum — the fully-turned-over book (ENTRY) and the whole
    book spending its entire planned increment budget (ADD). Under ``>=`` that exact, documented-normal
    value latched the kill, i.e. the derivation contradicted the comparison. A runaway EXCEEDS the
    maximum, so the trip must be strictly above it.
    """
    store = _ready_store(tmp_path / f"runtime-{axis}.sqlite3")
    tuning = kill_module.KillPolicyTuning()
    ceiling = tuning.count if axis == "entry" else tuning.add_count
    prefix = (
        kill_module.ENTRY_RATE_KILL_REASON_PREFIX
        if axis == "entry"
        else kill_module.ADD_RATE_KILL_REASON_PREFIX
    )

    def _apply(count: int):
        return kill_module.KillProducer.evaluate_and_apply(
            store,
            _facts(
                entry_claims_in_window=count if axis == "entry" else 0,
                add_claims_in_window=count if axis == "add" else 0,
            ),
            RiskLimits(),
            tuning,
        )

    assert not _apply(ceiling).kill_entries  # the documented normal maximum is NOT a kill
    over = _apply(ceiling + 1)
    assert over.kill_entries
    assert over.kill_reason == f"{prefix}{ceiling + 1}/10m"


@pytest.mark.parametrize(
    "field", ("entry_claims_in_window", "add_claims_in_window")
)
def test_a_malformed_count_on_either_axis_fails_closed(tmp_path, field) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")

    state = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(**{field: -1}),
        RiskLimits(),
        kill_module.KillPolicyTuning(),
    )

    assert state.kill_entries
    assert state.kill_reason == f"authority_facts_invalid:{field}"


def test_effect_store_counts_entry_and_add_claims_on_separate_axes(tmp_path) -> None:
    """The durable counter SSOT: one row per action, each axis sees only its own."""
    path = tmp_path / "runtime.sqlite3"
    effect_store = SqliteEffectStore(path)
    with sqlite3.connect(path) as connection:
        for index, action in enumerate(("entry", "add", "add", "reduce", "protect")):
            connection.execute(
                """
                INSERT INTO effect_outbox (
                    effect_id, approval_id, client_order_id, payload_digest,
                    state, owner_fencing_token, claimed_at, action, reason
                ) VALUES (?, ?, ?, ?, 'claimed', 1, ?, ?, 'claimed')
                """,
                (
                    f"effect:{index}",
                    f"approval-{index}",
                    f"order-{index}",
                    f"digest-{index}",
                    EFFECT_NOW.isoformat(),
                    action,
                ),
            )

    assert effect_store.count_entry_claims_since(EFFECT_NOW) == 1
    assert effect_store.count_add_claims_since(EFFECT_NOW) == 2
    later = EFFECT_NOW + timedelta(minutes=1)
    assert effect_store.count_entry_claims_since(later) == 0
    assert effect_store.count_add_claims_since(later) == 0


@pytest.mark.parametrize(
    "decision",
    (
        RecoveryDecision(RecoveryState.FAILED, (), 11),
        RecoveryDecision(
            RecoveryState.PROTECTIVE_ONLY,
            (RecoveryAction.ESCALATE,),
            12,
        ),
    ),
)
def test_recovery_failed_trips_and_ready_clears_only_own_reason(
    tmp_path, decision
) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")

    kill_module.apply_recovery_kill(decision, store, health_ready=False)
    tripped = store.read()
    kill_module.apply_recovery_kill(
        RecoveryDecision(RecoveryState.READY, (RecoveryAction.ALLOW_NEW,), 13),
        store,
        health_ready=True,
    )
    cleared = store.read()
    manual = store.trip("drawdown:operator")  # a foreign METRIC kill (manual: is now reserved, #D)
    kill_module.apply_recovery_kill(
        RecoveryDecision(RecoveryState.READY, (RecoveryAction.ALLOW_NEW,), 14),
        store,
        health_ready=True,
    )

    assert tripped.kill_reason == f"recovery:{decision.state.value}"
    assert not cleared.kill_entries
    assert store.read() == manual


def test_recovery_kill_releases_on_ready_health_despite_halt_new(tmp_path) -> None:
    """decide_recovery feeds kill_entries back: ready health + active recovery
    kill yields HALT_NEW (never READY), so the bridge must release on the
    health signal itself or the recovery kill can never self-clear."""

    store = _ready_store(tmp_path / "runtime.sqlite3")
    kill_module.apply_recovery_kill(
        RecoveryDecision(RecoveryState.FAILED, (), 20), store, health_ready=False
    )
    assert store.read().kill_reason == "recovery:failed"

    halted = RecoveryDecision(RecoveryState.HALT_NEW, (RecoveryAction.HALT_NEW,), 21)
    kill_module.apply_recovery_kill(halted, store, health_ready=False)
    assert store.read().kill_entries

    kill_module.apply_recovery_kill(halted, store, health_ready=True)
    assert not store.read().kill_entries


def test_recovery_ready_health_never_clears_foreign_kill(tmp_path) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")
    manual = store.trip("drawdown:operator")  # a foreign METRIC kill (manual: is now reserved, #D)

    halted = RecoveryDecision(RecoveryState.HALT_NEW, (RecoveryAction.HALT_NEW,), 22)
    kill_module.apply_recovery_kill(halted, store, health_ready=True)

    assert store.read() == manual


def test_run_kill_producers_retrips_masked_metric_after_recovery_clear(
    tmp_path,
) -> None:
    """A metric condition masked while the recovery reason held the kill slot
    must re-trip inside the same producer pass that releases the recovery kill."""

    store = _ready_store(tmp_path / "runtime.sqlite3")
    kill_module.apply_recovery_kill(
        RecoveryDecision(RecoveryState.FAILED, (), 30), store, health_ready=False
    )
    breached = _facts(daily_pnl=-500.0)

    state = kill_module.run_kill_producers(
        store,
        decision=RecoveryDecision(
            RecoveryState.HALT_NEW, (RecoveryAction.HALT_NEW,), 31
        ),
        health_ready=True,
        facts=breached,
        limits=RiskLimits(max_daily_loss_fraction=0.05),
        tuning=kill_module.KillPolicyTuning(),
    )

    assert state.kill_entries
    assert state.kill_reason.startswith("daily_loss:")


def _protective_only_decision(revision: int = 40) -> RecoveryDecision:
    """An escalating PROTECTIVE_ONLY decision (protection_debt driver) — the debounced class."""

    return RecoveryDecision(
        RecoveryState.PROTECTIVE_ONLY, (RecoveryAction.ESCALATE,), revision
    )


def test_recovery_escalation_unconfirmed_does_not_trip(tmp_path) -> None:
    """An escalating decision with escalation_confirmed=False must NOT trip the durable kill.

    Trip-side hysteresis: a not-yet-sustained protection_debt transient is suppressed so it
    cannot flap the epoch-bumping, alerting recovery kill (2026-07-21 kill-flap root fix).
    """

    store = _ready_store(tmp_path / "runtime.sqlite3")
    epoch_before = store.read().kill_epoch
    kill_module.apply_recovery_kill(
        _protective_only_decision(),
        store,
        health_ready=False,
        escalation_confirmed=False,
    )
    state = store.read()
    assert not state.kill_entries
    assert state.kill_reason == ""
    assert state.kill_epoch == epoch_before  # no bump — the whole point of the flap fix


def test_recovery_escalation_confirmed_trips(tmp_path) -> None:
    """Once the escalation is confirmed (sustained), the durable recovery kill trips as before."""

    store = _ready_store(tmp_path / "runtime.sqlite3")
    kill_module.apply_recovery_kill(
        _protective_only_decision(),
        store,
        health_ready=False,
        escalation_confirmed=True,
    )
    state = store.read()
    assert state.kill_entries
    assert state.kill_reason == "recovery:protective_only"


def test_recovery_unconfirmed_leaves_active_recovery_kill_untouched(tmp_path) -> None:
    """An unconfirmed escalation must neither clear nor re-trip an ALREADY-active recovery kill.

    apply_recovery_kill returns early on an unconfirmed escalation (before the clear path), so a
    recovery kill tripped on a prior sustained tick survives byte-identically — no spurious epoch
    churn, no accidental release.
    """

    store = _ready_store(tmp_path / "runtime.sqlite3")
    kill_module.apply_recovery_kill(
        _protective_only_decision(), store, health_ready=False, escalation_confirmed=True
    )
    tripped = store.read()
    assert tripped.kill_reason == "recovery:protective_only"

    kill_module.apply_recovery_kill(
        _protective_only_decision(41),
        store,
        health_ready=False,
        escalation_confirmed=False,
    )
    assert store.read() == tripped  # unchanged: same reason, same epoch, no clear


def test_run_kill_producers_debounce_does_not_gate_financial_metric(tmp_path) -> None:
    """escalation_confirmed=False suppresses only the recovery TRIP — the metric pass is ungated.

    A financial breach in the same tick must still trip even while the recovery escalation is
    debounced (the fail-closed axes are never softened by the flap fix).
    """

    store = _ready_store(tmp_path / "runtime.sqlite3")
    state = kill_module.run_kill_producers(
        store,
        decision=_protective_only_decision(),
        health_ready=False,
        facts=_facts(daily_pnl=-500.0),
        limits=RiskLimits(max_daily_loss_fraction=0.05),
        tuning=kill_module.KillPolicyTuning(),
        escalation_confirmed=False,
    )
    assert state.kill_entries
    assert state.kill_reason.startswith("daily_loss:")  # financial axis, not recovery:


def test_clear_if_reason_requires_namespace_prefix(tmp_path) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")
    store.trip("daily_loss:2026-07-17")

    with pytest.raises(ValueError):
        store.clear_if_reason("daily")
    assert store.read().kill_entries


def test_count_entry_claims_since_counts_unparseable_claimed_at(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    effect_store = SqliteEffectStore(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT INTO effect_outbox (
                effect_id, approval_id, client_order_id, payload_digest,
                state, owner_fencing_token, claimed_at, action, reason
            ) VALUES ('effect:x', 'approval-x', 'order-x', 'digest-x',
                      'claimed', 1, 'not-a-timestamp', 'entry', 'claimed')
            """
        )

    assert effect_store.count_entry_claims_since(EFFECT_NOW) == 1


def test_claim_counter_filters_non_entry_actions_even_with_claimed_at(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    effect_store = SqliteEffectStore(path)
    with sqlite3.connect(path) as connection:
        for action in ("protect", "reduce"):
            connection.execute(
                """
                INSERT INTO effect_outbox (
                    effect_id, approval_id, client_order_id, payload_digest,
                    state, owner_fencing_token, claimed_at, action, reason
                ) VALUES (?, ?, ?, ?, 'claimed', 1, ?, ?, 'claimed')
                """,
                (
                    f"effect:{action}",
                    f"approval-{action}",
                    f"order-{action}",
                    f"digest-{action}",
                    EFFECT_NOW.isoformat(),
                    action,
                ),
            )

    assert effect_store.count_entry_claims_since(EFFECT_NOW) == 0
    assert effect_store.count_add_claims_since(EFFECT_NOW) == 0


def test_claims_in_window_derives_cutoff_from_tuning(tmp_path) -> None:
    class Counter:
        def __init__(self) -> None:
            self.cutoffs = []

        def count_entry_claims_since(self, cutoff):
            self.cutoffs.append(cutoff)
            return 3

        def count_add_claims_since(self, cutoff):
            self.cutoffs.append(cutoff)
            return 4

    counter = Counter()
    tuning = kill_module.KillPolicyTuning(window_minutes=7)

    counts = kill_module.claims_in_window(counter, now=NOW, tuning=tuning)

    # BOTH axes are read over the SAME derived cutoff (one window instant, never two).
    assert counts == (3, 4)
    assert counts.entry == 3 and counts.add == 4
    assert counter.cutoffs == [NOW - timedelta(minutes=7)] * 2
    with pytest.raises(ValueError):
        kill_module.claims_in_window(
            counter, now=NOW.replace(tzinfo=None), tuning=tuning
        )


@pytest.mark.parametrize(
    "changes",
    (
        {"equity": 0.0},
        {"equity": float("nan")},
        {"daily_pnl": float("nan")},
        {"drawdown_fraction": float("inf")},
        {"drawdown_fraction": 1.5},
        {"drawdown_fraction": -0.1},
    ),
)
def test_invalid_facts_fail_closed(tmp_path, changes) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")

    state = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(**changes),
        RiskLimits(),
        kill_module.KillPolicyTuning(),
    )

    assert state.kill_entries
    assert state.kill_reason.startswith("authority_facts_invalid:")


# --------------------------------- 건의 2026-07-20 판정: operator manual-kill channel (trip / clear)


def test_trip_manual_namespaces_the_reason_and_kills(tmp_path) -> None:
    # #1 axis split: the manual reason lands on its OWN axis (``manual_reason``); the metric axis
    # (``kill_reason``) stays empty when no metric kill is active. ``kill_entries`` is the OR.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    before = store.read().kill_epoch
    state = trip_manual(store, "operator drill")
    assert state.kill_entries is True
    assert state.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}operator drill"
    assert state.kill_reason == ""  # metric axis untouched
    assert state.kill_epoch == before + 1  # a manual trip advances the monotonic epoch


def test_trip_manual_coexists_with_an_active_metric_kill(tmp_path) -> None:
    # #1 axis split (removes the one-tick re-entry window): a manual trip NO LONGER overwrites an
    # active metric kill — both axes coexist. The manual axis carries the flatten signal for the exit
    # lane; the metric axis keeps blocking entries in its own right.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    store.trip("drawdown:limit")
    epoch_after_metric = store.read().kill_epoch
    state = trip_manual(store, "override")
    assert state.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}override"
    assert state.kill_reason == "drawdown:limit"  # metric reason PRESERVED (not overwritten)
    assert state.kill_entries is True
    assert state.kill_epoch == epoch_after_metric + 1


def test_manual_clear_does_not_reopen_a_still_active_metric_kill(tmp_path) -> None:
    # THE window-closure guarantee (#1): with a metric kill active, a manual trip then a manual clear
    # must leave the metric kill in force (kill_entries stays True) — entries never re-enable for a
    # one-tick window while the metric condition is still breaching. Only clearing the metric axis
    # itself (its condition resolved) re-opens entries.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    store.trip("drawdown:limit")
    trip_manual(store, "operator drill")
    assert clear_manual(store) is True  # released the manual axis...
    after_manual_clear = store.read()
    assert after_manual_clear.kill_entries is True  # ...but the metric kill still blocks entries
    assert after_manual_clear.kill_reason == "drawdown:limit"
    assert after_manual_clear.manual_reason == ""
    # Only clearing the metric axis (condition resolved) re-opens entries.
    assert store.clear_if_reason("drawdown:") is True
    assert store.read().kill_entries is False


def test_trip_manual_rejects_an_empty_note(tmp_path) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")
    with pytest.raises(ValueError):
        trip_manual(store, "   ")


def test_clear_manual_releases_only_a_manual_kill(tmp_path) -> None:
    store = _ready_store(tmp_path / "runtime.sqlite3")
    trip_manual(store, "operator drill")
    assert clear_manual(store) is True
    assert store.read().kill_entries is False


def test_clear_manual_is_a_no_op_for_a_non_manual_reason(tmp_path) -> None:
    # A concurrent metric/system kill is NEVER cleared by the manual channel (it touches only the
    # manual axis); with no manual kill active, clear_manual is a no-op.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    store.trip("drawdown:limit")
    assert clear_manual(store) is False
    active = store.read()
    assert active.kill_entries is True
    assert active.kill_reason == "drawdown:limit"


def test_half_migrated_manual_reason_is_repaired_on_reinit(tmp_path) -> None:
    # #6 crash-safe migration: simulate a crash BETWEEN the axis-split ALTER and the reason MOVE — the
    # ``manual_reason`` column exists but a legacy ``manual:`` override is still lodged in the metric
    # ``kill_reason`` slot with an empty manual axis. A plain re-init (column already present) must NOT
    # skip the move (the pre-fix bug left it stranded → clear_manual a permanent no-op); re-constructing
    # the store must relocate it so the manual axis works again.
    path = tmp_path / "runtime.sqlite3"
    _initialized_store(path)  # creates the singleton row (manual_reason column present)
    legacy = f"{MANUAL_KILL_REASON_PREFIX}legacy-drill"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE authority_versions "
            "SET kill_entries = 1, kill_reason = ?, manual_reason = '' "
            "WHERE singleton_id = 1",
            (legacy,),
        )
        connection.commit()

    # Re-constructing the store runs the idempotent self-heal migration (pre-fix: skipped because the
    # column already exists → reason stays stranded in kill_reason, manual axis empty).
    repaired = AuthorityVersionStore(path)
    state = repaired.read()
    assert state.manual_reason == legacy  # relocated onto its own axis
    assert state.kill_reason == ""  # metric slot vacated
    # The relocated manual axis is now clearable (un-clearable while stranded in kill_reason).
    assert clear_manual(repaired) is True
    assert repaired.read().manual_reason == ""


def test_metric_trip_rejects_the_reserved_manual_prefix(tmp_path) -> None:
    # #D latent-coupling guard: the operator MANUAL axis owns the ``manual:`` prefix, and the one-time
    # construction migration relocates any ``manual:`` reason found in the metric slot onto that axis.
    # A metric trip must therefore NEVER lodge a ``manual:`` reason (a future producer doing so would
    # see its genuine metric kill silently re-classified onto the manual axis on the next construction,
    # where an operator clear could release it). Both metric trip APIs reject it; the operator axis
    # (set_manual_kill / trip_manual) still uses the prefix.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    with pytest.raises(ValueError, match="reserved"):
        store.trip("manual:operator")
    with pytest.raises(ValueError, match="reserved"):
        store.trip_if_clear("manual:override")
    # Neither rejected trip wrote a kill (the metric axis stays clear).
    assert not store.read().kill_entries
    # The operator axis still accepts the prefix (routed to its own manual_reason column).
    tripped = trip_manual(store, "operator drill")
    assert tripped.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}operator drill"
    assert tripped.kill_reason == ""  # the metric slot stays empty — axes disjoint


@pytest.mark.parametrize(
    "reason",
    # The last two: the entries-only operator prefix — in the metric slot no release path would own it.
    ["MANUAL:x", "Manual:override", "MaNuAl:y", "manual_entries:x", "Manual_Entries:y"],
)
def test_metric_trip_rejects_the_reserved_prefix_case_insensitively(tmp_path, reason) -> None:
    # B (S0): the construction migration matches the reserved prefix ASCII-case-INSENSITIVELY (SQLite
    # collation), so a metric trip with a DIFFERENTLY-CASED ``manual:`` reason would be accepted here yet
    # later relocated onto the operator manual axis — where a clear could release a genuine metric kill.
    # The guard rejects EVERY casing so the two axes stay disjoint at the source.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    with pytest.raises(ValueError, match="reserved"):
        store.trip(reason)
    with pytest.raises(ValueError, match="reserved"):
        store.trip_if_clear(reason)
    assert not store.read().kill_entries  # nothing written


def test_migration_does_not_relocate_an_uppercase_manual_metric_reason(tmp_path) -> None:
    # B (S0): the migration matches only the EXACT lowercase ``manual:`` prefix (GLOB is case-sensitive),
    # NOT SQLite's case-insensitive LIKE. A legacy metric reason like ``MANUAL:x`` is a genuine metric
    # kill (NOT the reserved operator axis), so it must STAY on the metric axis across a re-construction —
    # a case-insensitive LIKE would wrongly relocate it onto the manual axis (operator-clearable).
    path = tmp_path / "runtime.sqlite3"
    _initialized_store(path)
    metric_upper = "MANUAL:legacy-metric"  # uppercase near-collision, a real metric reason
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE authority_versions "
            "SET kill_entries = 1, kill_reason = ?, manual_reason = '' "
            "WHERE singleton_id = 1",
            (metric_upper,),
        )
        connection.commit()

    reconstructed = AuthorityVersionStore(path)
    state = reconstructed.read()
    assert state.kill_reason == metric_upper  # stays on the metric axis (not relocated)
    assert state.manual_reason == ""  # the operator axis is untouched
    # A lowercase legacy reason IS still relocated (the migration's real job) — control case.
    lower = f"{MANUAL_KILL_REASON_PREFIX}legacy-op"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE authority_versions SET kill_reason = ?, manual_reason = '' WHERE singleton_id = 1",
            (lower,),
        )
        connection.commit()
    healed = AuthorityVersionStore(path).read()
    assert healed.manual_reason == lower
    assert healed.kill_reason == ""


# --------------------------------------------------- Slice-11 epoch_bumped_at (epoch/clock pairing)


def test_epoch_bumped_at_survives_an_axis_clear(tmp_path) -> None:
    # The epoch outlives the axis that bumped it, so its stamp must too — otherwise the kill-exit
    # anchor falls back to an EARLIER surviving-axis stamp while the payload still carries the later
    # epoch (the [t1, t2) exposure Slice-11 closes).
    path = tmp_path / "runtime.sqlite3"
    store = _ready_store(path)
    t1 = datetime(2026, 7, 20, 12, 0, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 7, 20, 12, 0, 5, tzinfo=timezone.utc)
    trip_manual(store, "operator drill", now=t1)
    epoch_after_manual = store.read().kill_epoch
    store.trip("drawdown:limit", now=t2)

    assert store.read().kill_epoch == epoch_after_manual + 1
    assert store.read().epoch_bumped_at == t2  # the LATER bump, not the manual t1

    assert store.clear_if_reason("drawdown:") is True
    cleared = store.read()
    assert cleared.kill_tripped_at is None  # the metric axis stamp IS cleared
    assert cleared.kill_epoch == epoch_after_manual + 1  # ... but the epoch is not
    assert cleared.epoch_bumped_at == t2  # ... and neither is the instant that dates it


def test_legacy_backfill_seeds_the_epoch_stamp_from_existing_axis_stamps(tmp_path) -> None:
    # A Slice-9-era row already carries real axis trip times. Seeding epoch_bumped_at from the
    # construction wall-clock would jump the anchor from the true trip to process start (safe in
    # direction, but it would defer a whole live kill episode to the upgrade instant). Prefer the
    # row's own stamps.
    path = tmp_path / "runtime.sqlite3"
    store = _ready_store(path)  # the boot 'uninitialized' metric axis is cleared -> manual axis only
    t1 = datetime(2026, 7, 20, 12, 0, 1, tzinfo=timezone.utc)
    trip_manual(store, "operator drill", now=t1)
    # Emulate the pre-Slice-11 durable shape: the epoch stamp was never recorded.
    with sqlite3.connect(str(path)) as connection:
        connection.execute("UPDATE authority_versions SET epoch_bumped_at = NULL")

    reopened = AuthorityVersionStore(path)  # construction backfill runs

    assert reopened.read().epoch_bumped_at == t1  # the real trip, NOT the construction wall-clock


def test_legacy_backfill_leaves_a_cleared_authority_unstamped(tmp_path) -> None:
    # A cleared authority carries no kill knowledge to anchor, so stamping it would only defer
    # innocent availabilities.
    path = tmp_path / "runtime.sqlite3"
    store = _ready_store(path)
    store.trip("drawdown:limit", now=datetime(2026, 7, 20, 12, tzinfo=timezone.utc))
    store.clear()
    with sqlite3.connect(str(path)) as connection:
        connection.execute("UPDATE authority_versions SET epoch_bumped_at = NULL")

    reopened = AuthorityVersionStore(path)

    assert reopened.read().kill_entries is False
    assert reopened.read().epoch_bumped_at is None


# ── Operational metric-kill release (대표님 2026-07-21: the reducer latch escape) ──────────────


def test_legacy_reducer_reason_is_migrated_onto_a_releasable_namespace(tmp_path):
    """A store latched under the pre-namespace reason becomes releasable on next construction.

    This is the LIVE-recovery path: the running V3 store carries the un-namespaced
    ``reducer_unavailable``, which no release primitive can match (``clear_if_reason`` requires a
    ``<namespace>:`` prefix). Construction rewrites it WITHOUT clearing the kill.
    """
    path = tmp_path / "authority.sqlite3"
    store = _ready_store(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE authority_versions SET kill_entries = 1, kill_reason = 'reducer_unavailable'"
        )

    reopened = AuthorityVersionStore(path)
    state = reopened.read()
    # Still killed — the migration repairs addressability, it never opens the gate.
    assert state.kill_entries is True
    assert state.kill_reason == kill_module.REDUCER_UNAVAILABLE_REASON
    # ...and now the release primitive can actually reach it.
    assert reopened.clear_if_reason(kill_module.REDUCER_KILL_REASON_PREFIX) is True
    assert reopened.read().kill_entries is False


def test_legacy_reducer_migration_is_idempotent_and_leaves_other_reasons_alone(tmp_path):
    path = tmp_path / "authority.sqlite3"
    store = _ready_store(path)
    store.trip_if_clear("drawdown:limit")
    reopened = AuthorityVersionStore(path)
    assert reopened.read().kill_reason == "drawdown:limit"
    # Re-running construction on an already-namespaced reducer reason is a no-op.
    reopened.clear()
    reopened.trip_if_clear(kill_module.REDUCER_UNAVAILABLE_REASON)
    again = AuthorityVersionStore(path)
    assert again.read().kill_reason == kill_module.REDUCER_UNAVAILABLE_REASON


def test_clear_metric_reason_releases_an_operational_axis(tmp_path):
    store = _ready_store(tmp_path / "authority.sqlite3")
    store.trip_if_clear(kill_module.REDUCER_UNAVAILABLE_REASON)
    assert store.read().kill_entries is True
    assert kill_module.clear_metric_reason(store, "reducer:") is True
    assert store.read().kill_entries is False


def test_clear_metric_reason_normalizes_a_missing_namespace_colon(tmp_path):
    store = _ready_store(tmp_path / "authority.sqlite3")
    store.trip_if_clear("worker_critical:scan")
    assert kill_module.clear_metric_reason(store, "worker_critical") is True
    assert store.read().kill_entries is False


@pytest.mark.parametrize(
    "prefix",
    (
        "daily_loss:",
        "drawdown:",
        "entry_rate:",
        "add_rate:",
        "authority_facts_invalid:",
        "manual:",
    ),
)
def test_clear_metric_reason_refuses_non_operational_axes(tmp_path, prefix):
    """정책3: an operator CLI must never be able to zero a financial breach or the manual axis."""
    store = _ready_store(tmp_path / "authority.sqlite3")
    store.trip_if_clear("drawdown:limit")
    with pytest.raises(ValueError, match="not an operator-clearable"):
        kill_module.clear_metric_reason(store, prefix)
    assert store.read().kill_entries is True


def test_clear_metric_reason_is_a_no_op_for_a_different_active_axis(tmp_path):
    store = _ready_store(tmp_path / "authority.sqlite3")
    store.trip_if_clear("drawdown:limit")
    assert kill_module.clear_metric_reason(store, "reducer:") is False
    assert store.read().kill_reason == "drawdown:limit"


def test_clear_metric_reason_leaves_the_manual_axis_intact(tmp_path):
    store = _ready_store(tmp_path / "authority.sqlite3")
    store.trip_if_clear(kill_module.REDUCER_UNAVAILABLE_REASON)
    trip_manual(store, "대표님 halt")
    assert kill_module.clear_metric_reason(store, "reducer:") is True
    state = store.read()
    assert state.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}대표님 halt"
    assert state.kill_entries is True


@pytest.mark.parametrize("prefix", ("", "   "))
def test_clear_metric_reason_rejects_an_empty_prefix(tmp_path, prefix):
    store = _ready_store(tmp_path / "authority.sqlite3")
    with pytest.raises(ValueError, match="must be non-empty"):
        kill_module.clear_metric_reason(store, prefix)


def test_s5_unified_charter_budget_stays_within_the_kill_add_rate_mirror() -> None:
    """S5 (§8.3-6 재검): the charter's UNIFIED family budget (max = CONTINUATION 3 units) never
    exceeds the pyramid cap the kill add-rate ceiling mirrors, so the mirrored-literal premise
    (``infra`` must not import 08) survives the per-family->unified budget change: the unified
    budget only TIGHTENS the add count the kill ceiling was derived from."""
    from auto_trade.position.adds import AddConfig
    from auto_trade.setup.materializer import _KIND_ADD_UNITS

    assert max(_KIND_ADD_UNITS.values()) <= AddConfig().pyramid_max_adds


def test_a_ghost_drawdown_latch_yields_the_label_to_the_real_breach(tmp_path) -> None:
    # deep-review S3(2026-08-04): 유령 drawdown 래치 + 다른 축 breach 동시 상황 — 배수가 trip
    # 판정보다 먼저 돌아 durable 사유가 '생성 불가능한 은퇴 문자열'을 계속 점유하지 못하게 한다.
    store = _ready_store(tmp_path / "runtime.sqlite3")
    store.trip_if_clear("drawdown:limit")

    snap = kill_module.KillProducer.evaluate_and_apply(
        store,
        _facts(drawdown_fraction=0.0, entry_claims_in_window=99),  # 실제 breach = entry_rate
        RiskLimits(),
        kill_module.KillPolicyTuning(window_minutes=10, count=5),
    )

    assert snap.kill_entries
    assert snap.kill_reason.startswith("entry_rate:")  # 라벨이 진짜 원인으로 넘어간다
