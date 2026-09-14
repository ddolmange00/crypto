from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app import ports as app_ports
from auto_trade.execution.lifecycle import (
    ExecutionEvent,
    ExecutionStatus,
    ProtectionEvent,
)
from auto_trade.execution.models import (
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_protective_order,
    build_reduce_order,
)
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.kill import (
    AuthorityVersionSnapshot,
    KillPolicy,
    KillPolicyTuning,
)
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
import auto_trade.risk.portfolio_reducer as reducer_module
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import RiskLimits
from tests.auto_trade.execution.test_models_approval import NOW, _context, _order
from tests.auto_trade.risk.test_engine import _bracket, _edge, _feasibility, _intent

#: 라이브 계좌의 두 번째 심볼(같은 상관 클러스터) — S04 다중 심볼 계좌 형상.
PEER_SYMBOL = "ETHUSDT"


def _snapshot(symbol: str, mark: float | None, watermark: datetime) -> SymbolSnapshot:
    quality = FieldQuality.VALID if mark is not None else FieldQuality.MISSING
    health = DataHealthState.HEALTHY if mark is not None else DataHealthState.UNUSABLE
    return SymbolSnapshot(
        frame_id=f"frame:{symbol}:{watermark.isoformat()}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={
            "mark": Observed(
                mark,
                FieldMeta(
                    source="binance_futures_public",
                    event_time=watermark,
                    received_time=watermark,
                    received_monotonic=1.0,
                    sequence=1,
                    quality=quality,
                ),
            )
        },
        candles={},
        data_health=DataHealth(
            health,
            missing_fields=("mark",) if mark is None else (),
        ),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND,
            frozenset(),
            ("portfolio-test",),
            watermark,
            1,
        ),
    )


class MutableMarkReader:
    def __init__(self, symbol: str, price: float) -> None:
        self.symbol = symbol
        self.price = price
        self.calls: list[datetime] = []

    def current(self, watermark: datetime, *, max_age_seconds: float | None = None):
        self.calls.append(watermark)
        return {self.symbol: _snapshot(self.symbol, self.price, watermark)}


class MultiMarkReader:
    """여러 심볼의 마크를 함께 내는 대역 — 한 심볼만 빼면 그 결손이 계좌에 어떻게 번지는지 잰다.

    값이 ``None`` 인 심볼은 **프레임 자체를 내지 않는다**(피드 순단의 실제 모양: 그 심볼의
    스냅샷이 없다). 라이브의 mark reader 도 같은 방식으로 부재를 표현한다.
    """

    def __init__(self, prices: dict) -> None:
        self.prices = dict(prices)
        self.calls: list[datetime] = []

    def current(self, watermark: datetime, *, max_age_seconds: float | None = None):
        self.calls.append(watermark)
        return {
            symbol: _snapshot(symbol, price, watermark)
            for symbol, price in self.prices.items()
            if price is not None
        }


class EmptyReservationReader:
    def current(self, watermark: datetime):
        return ()


class SpyAuthorityStore:
    def __init__(self, state: AuthorityVersionSnapshot) -> None:
        self.state = state
        self.read_calls = 0

    def read(self) -> AuthorityVersionSnapshot:
        self.read_calls += 1
        return self.state


class SpyClaimCounter:
    """Two INDEPENDENT axes (KILL-1): ``count`` is the ENTRY axis, ``add_count`` the ADD axis."""

    def __init__(self, count: int, add_count: int = 0) -> None:
        self.count = count
        self.add_count = add_count
        self.cutoffs: list[datetime] = []
        self.add_cutoffs: list[datetime] = []

    def count_entry_claims_since(self, cutoff: datetime) -> int:
        self.cutoffs.append(cutoff)
        return self.count

    def count_add_claims_since(self, cutoff: datetime) -> int:
        self.add_cutoffs.append(cutoff)
        return self.add_count


def _filled_entry(
    tmp_path,
    *,
    seed: float = 1_000.0,
    fee_rate: float = 0.0,
    peak_sanity_max: float = 0.25,
):
    path = tmp_path / "portfolio.sqlite3"
    store = SqliteEffectStore(
        path,
        shadow_seed_equity=seed,
        shadow_fee_rate=fee_rate,
        shadow_peak_sanity_max=peak_sanity_max,
    )
    order, decision = _order()
    store.prepare(order, decision.reservation)
    # Claim first so the entry fill carries the claim-time kill epoch the record_execution
    # TOCTOU guard requires (the production path always claims; a direct prepare->fill would
    # now fail closed). The durable authority row is unused by the reducer (it reads a spy
    # authority), so priming it here is transparent to every assertion below.
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "portfolio-test", NOW, timedelta(hours=2)
    )
    assert store.claim(order, _context(decision), lease).acquired
    projection = store.record_execution(
        ExecutionEvent(
            event_id="portfolio-entry-fill",
            client_order_id=order.client_order_id,
            exchange_order_id="exchange-portfolio-entry",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )
    return path, store, order, projection, lease


def _fill_peer_entry(store, lease, *, symbol: str = PEER_SYMBOL):
    """같은 store(=같은 계좌·같은 예약 원장)에 두 번째 심볼의 진입을 채운다 (S04).

    두 번째 계좌를 만들지 않는 것이 핵심이다 — 다중 심볼의 자본은 하나이고, 이 함수가 그
    사실을 픽스처 층에서 그대로 재현한다(예약도 같은 포트폴리오 상한 아래에서 선다).
    """
    order, decision = _order(symbol=symbol)
    store.prepare(order, decision.reservation)
    assert store.claim(order, _context(decision), lease).acquired
    projection = store.record_execution(
        ExecutionEvent(
            event_id=f"portfolio-entry-fill:{symbol}",
            client_order_id=order.client_order_id,
            exchange_order_id=f"exchange-portfolio-entry:{symbol}",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=1),
        ),
        lease,
    )
    return order, projection


def _adapter(path, marks, authority, claims):
    """리듀서 어댑터 — 라이브와 같은 **다중 심볼** 계좌 형상(S04).

    ``allowed_symbols``/``correlation_clusters`` 는 라이브 조립이 주는 것과 같은 모양이다
    (``bootstrap`` = ``frozenset(config.symbols)`` + 전 심볼 한 클러스터). 계좌는 하나이므로
    한 심볼의 관측 결손이 **계좌 전체**의 판정을 좌우한다 — 아래 mark 결손 테스트가 그 결합을
    잠근다(단일 심볼 어댑터로는 그 사실이 표현되지 않았다).
    """
    return reducer_module.SqlitePortfolioSnapshotStore(
        path,
        mark_reader=marks,
        reservation_reader=EmptyReservationReader(),
        authority_store=authority,
        claim_counter=claims,
        allowed_symbols=frozenset({"BTCUSDT", PEER_SYMBOL}),
        correlation_clusters={"BTCUSDT": "btc-beta", PEER_SYMBOL: "btc-beta"},
        kill_tuning=KillPolicyTuning(window_minutes=10, count=5),
    )


def test_reducer_folds_active_stop_without_phantom_protect_position_and_pins_kill_fields(
    tmp_path,
) -> None:
    path, store, order, projection, lease = _filled_entry(tmp_path)
    stop_price = order.reference_price * 0.98
    stop_order = build_protective_order(
        ManagementApproval(
            management_approval_id="portfolio-stop-approval",
            position_ref=PositionRef(
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=30),
        ),
        projection,
        client_order_id="portfolio-stop-order",
    )
    store.prepare_management(stop_order)
    store.record_execution(
        ExecutionEvent(
            event_id="portfolio-stop-new",
            client_order_id=stop_order.client_order_id,
            exchange_order_id="exchange-portfolio-stop",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    from auto_trade.execution.protection import protection_ack_event

    store.record_protection(
        protection_ack_event(
            projection,
            stop_order,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )
    authority_state = AuthorityVersionSnapshot(
        kill_entries=True,
        kill_epoch=11,
        portfolio_version=13,
        bracket_version="bracket-authority-13",
        health_version="health-authority-13",
        kill_reason="manual:test",
    )
    authority = SpyAuthorityStore(authority_state)
    claims = SpyClaimCounter(3)
    marks = MutableMarkReader(order.symbol, order.reference_price * 1.02)
    watermark = NOW + timedelta(minutes=1)

    reduction = _adapter(path, marks, authority, claims).current_reduction(watermark)

    snapshot = reduction.snapshot
    assert len(snapshot.positions) == 1
    position = snapshot.positions[0]
    assert position.position_id.endswith(":long")
    assert position.side is order.side
    assert position.quantity == pytest.approx(order.quantity)
    assert position.entry_price == pytest.approx(order.reference_price)
    assert position.mark_price == pytest.approx(marks.price)
    assert position.stop_price == pytest.approx(stop_price)
    assert snapshot.protection_debt_quantity == 0.0
    assert snapshot.kill_entries is authority_state.kill_entries
    assert snapshot.kill_epoch == authority_state.kill_epoch
    assert snapshot.version == authority_state.portfolio_version
    assert snapshot.bracket_version == authority_state.bracket_version
    assert snapshot.health_version == authority_state.health_version
    assert authority.read_calls == 1

    facts = reduction.kill_facts
    assert facts.equity == snapshot.equity
    assert facts.daily_pnl == snapshot.daily_pnl
    assert facts.drawdown_fraction == snapshot.drawdown_fraction
    assert facts.entry_claims_in_window == 3
    assert facts.add_claims_in_window == 0
    assert facts.now == watermark
    # ONE cutoff instant feeds BOTH axes (kill.claims_in_window derives it once).
    assert claims.cutoffs == [watermark - timedelta(minutes=10)]
    assert claims.add_cutoffs == claims.cutoffs


# ── 다중 심볼 계좌 (S04): 두 심볼은 한 계좌·한 관측 좌표 위에 선다 ──────────────────
def test_two_symbols_fold_into_one_account_at_one_watermark(tmp_path) -> None:
    """BTC·ETH 포지션이 **한 스냅샷**으로 접힌다 — 심볼별 계좌 합산이 아니다.

    equity·daily_pnl·drawdown 은 계좌 단위 사실이므로 두 심볼의 미실현이 같은 좌표에서 함께
    잡혀야 한다(그래야 kill 재무축이 심볼 수와 무관하게 같은 뜻을 갖는다).
    """
    path, store, order, projection, lease = _filled_entry(tmp_path)
    peer_order, _ = _fill_peer_entry(store, lease)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(
            kill_entries=False,
            kill_epoch=11,
            portfolio_version=13,
            bracket_version="bracket-authority-13",
            health_version="health-authority-13",
            kill_reason=None,
        )
    )
    marks = MultiMarkReader(
        {
            order.symbol: order.reference_price * 1.02,
            peer_order.symbol: peer_order.reference_price * 0.98,
        }
    )
    watermark = NOW + timedelta(minutes=1)

    snapshot = _adapter(path, marks, authority, SpyClaimCounter(0)).current(watermark)

    assert {position.symbol for position in snapshot.positions} == {
        order.symbol,
        peer_order.symbol,
    }
    assert snapshot.as_of == watermark  # 한 좌표 = 한 계좌 판정
    marked = {position.symbol: position.mark_price for position in snapshot.positions}
    assert marked[order.symbol] == pytest.approx(order.reference_price * 1.02)
    assert marked[peer_order.symbol] == pytest.approx(
        peer_order.reference_price * 0.98
    )
    # 예약도 한 원장이다 — 두 심볼이 같은 포트폴리오 상한 아래에서 섰다.
    assert store.counts()["reservations"] == 2


def test_one_symbols_missing_mark_fails_the_whole_account_closed(tmp_path) -> None:
    """한 심볼의 마크 결손이 **계좌 전체**를 fail-closed 로 만든다 (실측된 결합, 숨기지 않는다).

    리듀서는 계좌 1행 + 전 포지션 + 전 심볼 마크를 함께 접으므로, ETH 프레임 하나가 비면 BTC
    포지션까지 포함한 그 틱의 equity/drawdown 판정 자체가 성립하지 않는다 —
    :class:`MarkUnavailable` 은 그 사실을 이름으로 말하는 회수 가능 실패 클래스이고, kill 틱이
    그것을 HOLD(신규 진입 차단)로 받는다. 심볼 수가 늘수록 이 결합의 발화 확률도 늘어난다는
    것이 다중 심볼 운용의 실제 비용이다(S04 latent_coupling 기록).
    """
    path, store, order, projection, lease = _filled_entry(tmp_path)
    peer_order, _ = _fill_peer_entry(store, lease)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(
            kill_entries=False,
            kill_epoch=11,
            portfolio_version=13,
            bracket_version="bracket-authority-13",
            health_version="health-authority-13",
            kill_reason=None,
        )
    )
    marks = MultiMarkReader(
        {order.symbol: order.reference_price, peer_order.symbol: None}
    )
    watermark = NOW + timedelta(minutes=1)

    with pytest.raises(
        reducer_module.MarkUnavailable,
        match=f"mark snapshot unavailable for {peer_order.symbol}",
    ):
        _adapter(path, marks, authority, SpyClaimCounter(0)).current(watermark)

    # 그 심볼의 마크가 돌아오면 같은 틱 좌표에서 계좌 판정이 그대로 성립한다(영구 손상 아님).
    marks.prices[peer_order.symbol] = peer_order.reference_price
    snapshot = _adapter(path, marks, authority, SpyClaimCounter(0)).current(watermark)
    assert len(snapshot.positions) == 2


def test_stop_through_demotes_stop_to_debt_without_losing_snapshot(tmp_path) -> None:
    path, store, order, projection, lease = _filled_entry(tmp_path)
    stop_price = order.reference_price * 0.98
    stop_order = build_protective_order(
        ManagementApproval(
            management_approval_id="stop-through-approval",
            position_ref=PositionRef(
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=30),
        ),
        projection,
        client_order_id="stop-through-order",
    )
    store.prepare_management(stop_order)
    store.record_execution(
        ExecutionEvent(
            event_id="stop-through-new",
            client_order_id=stop_order.client_order_id,
            exchange_order_id="exchange-stop-through",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=2),
        ),
        lease,
    )
    from auto_trade.execution.protection import protection_ack_event

    store.record_protection(
        protection_ack_event(
            projection,
            stop_order,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    marks = MutableMarkReader(order.symbol, stop_price)

    snapshot = _adapter(path, marks, authority, SpyClaimCounter(0)).current(
        NOW + timedelta(minutes=1)
    )

    assert len(snapshot.positions) == 1
    assert snapshot.positions[0].stop_price is None
    assert snapshot.protection_debt_quantity == pytest.approx(order.quantity)


def test_partial_reduce_debt_tracks_only_current_open_quantity(tmp_path) -> None:
    path, store, order, projection, lease = _filled_entry(tmp_path)
    reduce_quantity = order.quantity / 2
    reduce_order = build_reduce_order(
        ManagementApproval(
            management_approval_id="portfolio-partial-reduce-approval",
            position_ref=PositionRef(
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side,
            ),
            action=OrderAction.REDUCE,
            quantity=reduce_quantity,
            close_position=False,
            stop_price=None,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=30),
        ),
        projection,
        client_order_id="portfolio-partial-reduce-order", close_reason="manage:test")
    store.prepare_management(reduce_order)
    store.record_execution(
        ExecutionEvent(
            event_id="portfolio-partial-reduce-fill",
            client_order_id=reduce_order.client_order_id,
            exchange_order_id="exchange-portfolio-partial-reduce",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=reduce_quantity,
            average_fill_price=order.reference_price,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=4),
        ),
        lease,
    )
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    marks = MutableMarkReader(order.symbol, order.reference_price)

    snapshot = _adapter(path, marks, authority, SpyClaimCounter(0)).current(
        NOW + timedelta(minutes=1)
    )

    assert snapshot.positions[0].quantity == pytest.approx(order.quantity - reduce_quantity)
    assert snapshot.protection_debt_quantity == pytest.approx(
        order.quantity - reduce_quantity
    )
    assert store.total_protection_debt_quantity() == pytest.approx(
        snapshot.protection_debt_quantity
    )


def test_closed_position_has_no_phantom_debt_and_new_entry_unblocks(tmp_path) -> None:
    path, store, order, projection, lease = _filled_entry(tmp_path)
    close_order = build_protective_order(
        ManagementApproval(
            management_approval_id="portfolio-full-close-approval",
            position_ref=PositionRef(
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=order.reference_price * 0.99,
            take_profit_price=None,
            issued_at=NOW,
            expires_at=NOW + timedelta(minutes=30),
        ),
        projection,
        client_order_id="portfolio-full-close-order",
    )
    store.prepare_management(close_order)
    store.record_execution(
        ExecutionEvent(
            event_id="portfolio-full-close-new",
            client_order_id=close_order.client_order_id,
            exchange_order_id="exchange-portfolio-full-close",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=3),
        ),
        lease,
    )
    store.record_execution(
        ExecutionEvent(
            event_id="portfolio-full-close-fill",
            client_order_id=close_order.client_order_id,
            exchange_order_id="exchange-portfolio-full-close",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=order.reference_price,
            source_sequence=2,
            observed_at=NOW + timedelta(seconds=4),
        ),
        lease,
    )
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    marks = MutableMarkReader(order.symbol, order.reference_price)
    watermark = NOW + timedelta(minutes=1)

    snapshot = _adapter(path, marks, authority, SpyClaimCounter(0)).current(watermark)

    assert snapshot.positions == ()
    assert snapshot.protection_debt_quantity == 0.0
    assert store.total_protection_debt_quantity() == 0.0
    decision = evaluate_entry_intent(
        _intent(),
        _edge(expires_at=watermark + timedelta(hours=1)),
        _feasibility(
            as_of=watermark - timedelta(seconds=1),
            expires_at=watermark + timedelta(seconds=30),
        ),
        snapshot,
        _bracket(expires_at=watermark + timedelta(hours=1)),
        RiskLimits(),
        watermark,
    )
    assert decision.allowed, decision.reasons


def test_unfilled_add_facts_do_not_make_open_position_metadata_ambiguous(
    tmp_path,
) -> None:
    path, _, order, _, _ = _filled_entry(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT INTO effect_outbox (
                effect_id, approval_id, client_order_id, payload_digest, state,
                owner_fencing_token, claimed_at, action, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "effect:unfilled-add",
                "approval:unfilled-add",
                "unfilled-add-order",
                "digest:unfilled-add",
                "ready",
                None,
                None,
                OrderAction.ADD.value,
                "",
            ),
        )
        connection.execute(
            """
            INSERT INTO execution_order_facts (
                client_order_id, scenario_id, leg_id, symbol, position_side,
                leverage, order_kind, stop_price, take_profit_price,
                correlation_cluster
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "unfilled-add-order",
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side.value,
                order.leverage + 1,
                "market",
                None,
                None,
                "btc-beta",
            ),
        )
        connection.execute(
            """
                INSERT INTO execution_projections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "unfilled-add-order",
                order.quantity,
                None,
                ExecutionStatus.CANCELED.value,
                0.0,
                None,
                0.0,
                1,
                "[]",
                "[]",
                "[]",
                "[]",
                0,
                None,
            ),
        )
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    marks = MutableMarkReader(order.symbol, order.reference_price)

    snapshot = _adapter(path, marks, authority, SpyClaimCounter(0)).current(
        NOW + timedelta(minutes=1)
    )

    assert len(snapshot.positions) == 1
    assert snapshot.positions[0].leverage == order.leverage


def test_kst_rollover_resets_durable_daily_equity_basis(tmp_path) -> None:
    # 리스크 일 경계 = KST 00:00 (= 15:00 UTC). 대표님 2026-07-23. 롤오버는 KST 자정에 일어난다.
    path, _, order, _, _ = _filled_entry(tmp_path)
    marks = MutableMarkReader(order.symbol, order.reference_price)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, marks, authority, SpyClaimCounter(0))
    before_midnight = datetime(2026, 7, 16, 14, 59, tzinfo=timezone.utc)  # 23:59 KST 07-16

    assert adapter.current(before_midnight).daily_pnl == 0.0
    marks.price = order.reference_price * 1.01
    same_day = adapter.current(before_midnight + timedelta(seconds=30))
    assert same_day.daily_pnl == pytest.approx(
        (marks.price - order.reference_price) * order.quantity
    )

    after_midnight = datetime(2026, 7, 16, 15, 0, tzinfo=timezone.utc)  # 00:00 KST 07-17 → 롤오버
    assert adapter.current(after_midnight).daily_pnl == 0.0
    marks.price = order.reference_price * 1.005
    next_tick = adapter.current(after_midnight + timedelta(seconds=30))
    assert next_tick.daily_pnl == pytest.approx(
        (marks.price - order.reference_price * 1.01) * order.quantity
    )

    restarted = _adapter(path, marks, authority, SpyClaimCounter(0))
    assert restarted.current(after_midnight + timedelta(minutes=1)).daily_pnl == pytest.approx(
        next_tick.daily_pnl
    )


def test_first_same_utc_day_reduction_includes_fees_already_paid(tmp_path) -> None:
    fee_rate = 0.001
    path, _, order, _, _ = _filled_entry(tmp_path, fee_rate=fee_rate)
    marks = MutableMarkReader(order.symbol, order.reference_price)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )

    snapshot = _adapter(path, marks, authority, SpyClaimCounter(0)).current(
        NOW + timedelta(minutes=1)
    )

    assert snapshot.daily_pnl == pytest.approx(
        -(order.reference_price * order.quantity * fee_rate)
    )


def test_utc_rollover_keeps_fill_between_midnight_and_first_tick(tmp_path) -> None:
    path, store, order, projection, _ = _filled_entry(tmp_path)
    marks = MutableMarkReader(order.symbol, order.reference_price)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, marks, authority, SpyClaimCounter(0))
    before_midnight = datetime(2026, 7, 16, 23, 59, tzinfo=timezone.utc)
    assert adapter.current(before_midnight).daily_pnl == 0.0

    after_midnight = datetime(2026, 7, 17, 0, 0, tzinfo=timezone.utc)
    stop_price = order.reference_price * 0.99
    stop_order = build_protective_order(
        ManagementApproval(
            management_approval_id="rollover-stop-approval",
            position_ref=PositionRef(
                order.scenario_id,
                order.leg_id,
                order.symbol,
                order.side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=stop_price,
            take_profit_price=None,
            issued_at=after_midnight,
            expires_at=after_midnight + timedelta(minutes=10),
        ),
        projection,
        client_order_id="rollover-stop-order",
    )
    store.prepare_management(stop_order)
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox",
        "portfolio-rollover-test",
        after_midnight,
        timedelta(minutes=10),
    )
    store.record_execution(
        ExecutionEvent(
            event_id="rollover-stop-new",
            client_order_id=stop_order.client_order_id,
            exchange_order_id="exchange-rollover-stop",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=after_midnight,
        ),
        lease,
    )
    store.record_execution(
        ExecutionEvent(
            event_id="rollover-stop-fill",
            client_order_id=stop_order.client_order_id,
            exchange_order_id="exchange-rollover-stop",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=order.quantity,
            average_fill_price=stop_price,
            source_sequence=2,
            observed_at=after_midnight + timedelta(seconds=1),
        ),
        lease,
    )

    snapshot = adapter.current(after_midnight + timedelta(seconds=2))

    assert snapshot.daily_pnl == pytest.approx(
        (stop_price - order.reference_price) * order.quantity
    )


def test_uninitialized_utc_day_after_day_passes_establishes_baseline(tmp_path) -> None:
    path, store, order, _, _ = _filled_entry(tmp_path)
    marks = MutableMarkReader(order.symbol, order.reference_price)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, marks, authority, SpyClaimCounter(0))
    first_observation = NOW + timedelta(days=1)

    first = adapter.current(first_observation)

    assert first.daily_pnl == 0.0
    state = store.read_shadow_account()
    assert state.utc_day == first_observation.date().isoformat()
    assert state.daily_start_equity == pytest.approx(first.equity)
    marks.price = order.reference_price * 1.01
    second = adapter.current(first_observation + timedelta(seconds=30))
    assert second.daily_pnl == pytest.approx(
        (marks.price - order.reference_price) * order.quantity
    )


def test_equity_peak_survives_restart_and_sanity_breach_preserves_peak_with_reason(
    tmp_path,
) -> None:
    # NEW CONTRACT (S1 fix): a boot drawdown past the sanity band no longer DISCARDS the
    # durable peak (which zeroed drawdown and muted the drawdown kill). The peak is PRESERVED
    # so the true drawdown survives and the drawdown:limit kill can trip; the reason records
    # the integrity breach for audit instead of silently zeroing.
    seed = 1_000.0
    path, _, order, _, _ = _filled_entry(tmp_path, seed=seed)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    marks = MutableMarkReader(order.symbol, order.reference_price + 100.0 / order.quantity)
    first = _adapter(path, marks, authority, SpyClaimCounter(0))
    plausible_peak = first.current_reduction(NOW + timedelta(minutes=1))
    assert plausible_peak.snapshot.equity == pytest.approx(seed + 100.0)

    marks.price = order.reference_price
    plausible_restart = _adapter(path, marks, authority, SpyClaimCounter(0))
    retained = plausible_restart.current_reduction(NOW + timedelta(minutes=2))
    assert retained.snapshot.drawdown_fraction == pytest.approx(100.0 / (seed + 100.0))
    assert retained.peak_guard_reason == ""

    marks.price = order.reference_price + seed / order.quantity
    implausible_peak = plausible_restart.current_reduction(NOW + timedelta(minutes=3))
    assert implausible_peak.snapshot.equity == pytest.approx(seed * 2)
    marks.price = order.reference_price
    preserved = _adapter(path, marks, authority, SpyClaimCounter(0)).current_reduction(
        NOW + timedelta(minutes=4)
    )
    # Peak = seed*2 (2000), equity = seed (1000) -> implied drawdown 0.5 > sanity 0.25.
    # Peak preserved: drawdown reflects the true 50%, reason marks the breach, DB peak kept.
    assert preserved.snapshot.drawdown_fraction == pytest.approx(0.5)
    assert preserved.peak_guard_reason == "peak_sanity_exceeded_preserved"
    assert SqliteEffectStore(path).read_shadow_account().equity_peak == pytest.approx(
        seed * 2
    )


@pytest.mark.parametrize(
    ("configured_threshold", "expected_reason"),
    ((0.05, "peak_sanity_exceeded_preserved"), (0.15, "")),
)
def test_effect_store_peak_sanity_parameter_actually_gates(
    tmp_path, configured_threshold, expected_reason
) -> None:
    seed = 1_000.0
    path, _, order, _, _ = _filled_entry(
        tmp_path,
        seed=seed,
        peak_sanity_max=configured_threshold,
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE shadow_account_state SET equity_peak = ? WHERE singleton_id = 1",
            (seed * 1.1,),
        )
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    marks = MutableMarkReader(order.symbol, order.reference_price)

    reduction = _adapter(path, marks, authority, SpyClaimCounter(0)).current_reduction(
        NOW + timedelta(minutes=1)
    )

    # peak seed*1.1, equity seed -> implied drawdown 1/11 (~0.0909). Above the 0.05 threshold
    # it is a sanity breach (reason set), below the 0.15 threshold it is normal (reason "").
    # In BOTH cases the peak is preserved now, so the true drawdown 1/11 always survives.
    assert reduction.peak_guard_reason == expected_reason
    assert reduction.snapshot.drawdown_fraction == pytest.approx(1.0 / 11.0)


def test_boot_sanity_breach_preserves_peak_and_the_true_drawdown_fact(tmp_path) -> None:
    # S1 regression: a durable peak that implies a 30% drawdown on a fresh-boot first reduction.
    # Past the 0.25 sanity band, but the peak is PRESERVED (not discarded), so the TRUE drawdown
    # flows into KillFacts + the guard reason is persisted for audit. Under the OLD code the peak
    # was zeroed and the loss silently vanished from every reading.
    # (2026-08-04: the drawdown:limit KILL trip itself is RETIRED — 영구 잠금 설계, 대표님 지시.
    # The integrity signal is now the preserved FACT + peak_guard_reason, not a kill.)
    seed = 10_000.0
    path, _, order, _, _ = _filled_entry(tmp_path, seed=seed)
    # equity = seed (mark == entry reference -> zero unrealized), peak set so drawdown is exactly
    # 30%: (peak - seed)/peak = 0.30 -> peak = seed / 0.70.
    boot_peak = seed / 0.70
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE shadow_account_state SET equity_peak = ? WHERE singleton_id = 1",
            (boot_peak,),
        )
    marks = MutableMarkReader(order.symbol, order.reference_price)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )

    reduction = _adapter(path, marks, authority, SpyClaimCounter(0)).current_reduction(
        NOW + timedelta(minutes=1)
    )

    assert reduction.snapshot.equity == pytest.approx(seed)
    assert reduction.snapshot.drawdown_fraction == pytest.approx(0.30)
    assert reduction.peak_guard_reason == "peak_sanity_exceeded_preserved"
    assert reduction.peak_guard_reason != "implausible_peak_discarded"
    # Retired axis: even a 30% preserved drawdown trips NOTHING (no permanent latch class) —
    # the fact is recorded, daily_loss:/rate axes own the actual brakes.
    trip = KillPolicy.trip_reason(
        reduction.kill_facts,
        RiskLimits(),
        KillPolicyTuning(window_minutes=10, count=5),
    )
    assert trip is None
    # Durable peak kept intact for the next reduction (no silent reset).
    assert SqliteEffectStore(path).read_shadow_account().equity_peak == pytest.approx(
        boot_peak
    )


def test_missing_observe_mark_fails_closed_without_candle_fallback(tmp_path) -> None:
    path, _, order, _, _ = _filled_entry(tmp_path)

    class MissingMarkReader:
        def current(self, watermark: datetime):
            return {order.symbol: _snapshot(order.symbol, None, watermark)}

    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, MissingMarkReader(), authority, SpyClaimCounter(0))

    with pytest.raises(ValueError, match="mark"):
        adapter.current(NOW + timedelta(minutes=1))


def _clock_skew_snapshot(
    symbol: str,
    mark: float | None,
    watermark: datetime,
    *,
    skew_seconds: float,
    errors: tuple[str, ...] = ("future_source_timestamp",),
) -> SymbolSnapshot:
    """A non-HEALTHY snapshot whose mark is INVALID with a future-skewed event_time.

    Reproduces the live kill-flap capture: the producer preserves the value + event_time but grades
    the mark INVALID(``future_source_timestamp``) because its exchange event_time led the (drift-
    lagged) receive clock by >1s. ``skew_seconds`` = how far event_time leads the capture clock.
    """
    return SymbolSnapshot(
        frame_id=f"frame:{symbol}:{watermark.isoformat()}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={
            "mark": Observed(
                mark,
                FieldMeta(
                    source="binance_futures_public",
                    event_time=watermark + timedelta(seconds=skew_seconds),
                    received_time=watermark,
                    received_monotonic=1.0,
                    sequence=1,
                    quality=FieldQuality.INVALID,
                    errors=errors,
                ),
            )
        },
        candles={},
        data_health=DataHealth(DataHealthState.UNUSABLE, invalid_fields=("mark",)),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND,
            frozenset(),
            ("portfolio-test",),
            watermark,
            1,
        ),
    )


def test_clock_skew_mark_within_bound_is_marked_not_killed(tmp_path) -> None:
    # ROOT FIX (2026-07-21): a mark INVALID only because of a bounded future_source_timestamp skew is
    # a CLIENT-CLOCK ARTIFACT — the position is marked against the preserved value, no fail-closed
    # ``reducer:unavailable`` kill. This is the case that flapped the live kill switch.
    path, _, order, _, _ = _filled_entry(tmp_path)
    mark_price = order.reference_price * 1.02

    class SkewReader:
        def current(self, watermark: datetime):
            return {
                order.symbol: _clock_skew_snapshot(
                    order.symbol, mark_price, watermark, skew_seconds=2.0
                )
            }

    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, SkewReader(), authority, SpyClaimCounter(0))

    reduction = adapter.current_reduction(NOW + timedelta(minutes=1))

    assert reduction.snapshot.positions
    assert reduction.snapshot.positions[0].mark_price == pytest.approx(mark_price)


def test_clock_skew_mark_beyond_plausible_offset_fails_closed(tmp_path) -> None:
    # A future lead BEYOND the max plausible host-clock offset is not drift — it stays fail-closed so
    # a genuinely corrupt far-future stamp can never be marked against.
    path, _, order, _, _ = _filled_entry(tmp_path)

    class SkewReader:
        def current(self, watermark: datetime):
            return {
                order.symbol: _clock_skew_snapshot(
                    order.symbol,
                    order.reference_price * 1.02,
                    watermark,
                    skew_seconds=120.0,
                )
            }

    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, SkewReader(), authority, SpyClaimCounter(0))

    with pytest.raises(ValueError, match="mark data health is not healthy"):
        adapter.current_reduction(NOW + timedelta(minutes=1))


def test_non_skew_invalid_mark_still_fails_closed(tmp_path) -> None:
    # An INVALID mark whose defect is anything OTHER than a pure future-skew (e.g. a non-finite value)
    # is a real fault, not a clock artifact, and stays fail-closed exactly as before.
    path, _, order, _, _ = _filled_entry(tmp_path)

    class BadReader:
        def current(self, watermark: datetime):
            return {
                order.symbol: _clock_skew_snapshot(
                    order.symbol,
                    order.reference_price * 1.02,
                    watermark,
                    skew_seconds=2.0,
                    errors=("non_finite_value:markPrice",),
                )
            }

    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, BadReader(), authority, SpyClaimCounter(0))

    with pytest.raises(ValueError, match="mark data health is not healthy"):
        adapter.current_reduction(NOW + timedelta(minutes=1))


def test_is_clock_skew_mark_distinguishes_the_two_failure_modes() -> None:
    captured = NOW

    def mk(value, errors, skew, quality=FieldQuality.INVALID):
        return Observed(
            value,
            FieldMeta(
                source="binance_futures_public",
                event_time=captured + timedelta(seconds=skew),
                received_time=captured,
                received_monotonic=1.0,
                sequence=None,
                quality=quality,
                errors=errors,
            ),
        )

    art = reducer_module._is_clock_skew_mark
    # Clock artifact: sole future-skew, bounded, finite positive value.
    assert art(mk(100.0, ("future_source_timestamp",), 2.0), captured)
    # Beyond the plausible-offset bound -> not an artifact.
    assert not art(mk(100.0, ("future_source_timestamp",), 6.0), captured)
    # Within the grading tolerance -> would grade VALID anyway, not a >1s skew artifact.
    assert not art(mk(100.0, ("future_source_timestamp",), 0.5), captured)
    # ── EXACT BOUNDARY LOCKS (inequality inclusivity — 2026-07-21 hardening) ──
    # Lower edge is EXCLUSIVE: skew == FUTURE_SKEW_TOLERANCE_SECONDS (1.0s) is still inside the
    # grading tolerance and grades VALID, so the ``FUTURE_SKEW_TOLERANCE_SECONDS < skew`` guard must
    # reject it (a mark exactly at tolerance is not a >1s artifact).
    assert not art(mk(100.0, ("future_source_timestamp",), 1.0), captured)
    # Upper edge is INCLUSIVE: skew == _MAX_CLOCK_ARTIFACT_SKEW_SECONDS (5.0s) is the largest lead
    # still treated as a plausible host-clock offset, so ``skew <= _MAX_...`` must accept it.
    assert art(
        mk(100.0, ("future_source_timestamp",), reducer_module._MAX_CLOCK_ARTIFACT_SKEW_SECONDS),
        captured,
    )
    # A different (real) error -> fail-closed.
    assert not art(mk(100.0, ("non_finite_value",), 2.0), captured)
    # Non-positive / None value -> fail-closed.
    assert not art(mk(-1.0, ("future_source_timestamp",), 2.0), captured)
    assert not art(mk(None, ("future_source_timestamp",), 2.0), captured)
    # A VALID grade is never an "artifact" (this helper only rescues INVALID marks).
    assert not art(mk(100.0, (), 2.0, quality=FieldQuality.VALID), captured)
    assert not art(None, captured)


def test_clock_artifact_bound_is_locked_to_exchange_clock_offset() -> None:
    # SSOT lock (2026-07-21 hardening): the reducer's max clock-artifact skew is DERIVED from the
    # exchange clock's max plausible host-behind offset, not a copied literal. This pins the two
    # equal so a future edit that re-hardcodes a divergent literal in either module is rejected.
    from auto_trade.market_data.sources import exchange_clock

    assert (
        reducer_module._MAX_CLOCK_ARTIFACT_SKEW_SECONDS
        == exchange_clock._MAX_LOCAL_BEHIND_OFFSET_SECONDS
    )
    # And the concrete value stays 5.0 (a behind-offset lead beyond this is a broken clock, not drift).
    assert reducer_module._MAX_CLOCK_ARTIFACT_SKEW_SECONDS == 5.0


def test_portfolio_snapshot_port_declares_current_watermark_contract() -> None:
    assert hasattr(app_ports, "PortfolioSnapshotPort")
    assert "current" in app_ports.PortfolioSnapshotPort.__dict__
    contract = (app_ports.PortfolioSnapshotPort.current.__doc__ or "").lower()
    assert "checkpoint-on-read" in contract
    assert "durable" in contract
    assert "single consumer" in contract
    assert "monotonically nondecreasing watermark" in contract


def _last_reduced_at(path) -> str:
    with sqlite3.connect(path) as connection:
        return connection.execute(
            "SELECT last_reduced_at FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()[0]


def test_same_risk_day_backward_watermark_is_absorbed_not_failed_closed(tmp_path, caplog) -> None:
    """A lane/clock ordering artifact must not fail the whole tick closed.

    Live 2026-09-03 (15 occurrences): the watch lane's opportunity gate is a FIFTH reducer consumer
    that reads its clock outside ``RuntimeTicks._reducer_guard``/``_monotonic_now``, so its
    watermark can land behind a checkpoint another lane just committed. The reduction itself is
    perfectly valid at that watermark, but raising made ``ArbiterOpportunityGate.admit`` defer
    EVERY pending intent in the batch.
    """
    path, _, order, _, _ = _filled_entry(tmp_path)
    marks = MutableMarkReader(order.symbol, order.reference_price)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, marks, authority, SpyClaimCounter(0))
    forward_at = NOW + timedelta(minutes=1)
    adapter.current(forward_at)
    checkpoint = _last_reduced_at(path)

    with caplog.at_level("WARNING"):
        snapshot = adapter.current(forward_at - timedelta(seconds=2))

    assert snapshot.as_of == forward_at - timedelta(seconds=2)
    # The durable checkpoint is held forward, so the next lane still sees a monotone watermark.
    assert _last_reduced_at(path) == checkpoint
    assert "moved backward 2.000s" in caplog.text


def test_backward_watermark_across_the_risk_day_still_fails_closed(tmp_path) -> None:
    """The one regression that is NOT cosmetic: it would re-seed ``daily_start_equity``."""
    path, _, order, _, _ = _filled_entry(tmp_path)
    marks = MutableMarkReader(order.symbol, order.reference_price)
    authority = SpyAuthorityStore(
        AuthorityVersionSnapshot(False, 5, 9, "brackets-v1", "health-v2", "")
    )
    adapter = _adapter(path, marks, authority, SpyClaimCounter(0))
    after_midnight = datetime(2026, 7, 16, 15, 0, tzinfo=timezone.utc)  # 00:00 KST 07-17
    adapter.current(after_midnight)
    checkpoint = _last_reduced_at(path)

    with pytest.raises(ValueError, match="backward across the risk day"):
        adapter.current(after_midnight - timedelta(minutes=2))

    assert _last_reduced_at(path) == checkpoint
