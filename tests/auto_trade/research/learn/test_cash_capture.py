"""Cash capture requires an executable quantity/cost path, not mixed R extrema."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.research.learn.exit_review import SqliteExitReviewStore, _payload_json
from auto_trade.position.journal import ManageDecisionRecord
from auto_trade.strategies.models import Side


NOW = datetime(2026, 9, 11, tzinfo=timezone.utc)
POSITION = "capture:leg:BTCUSDT:long"


def _cash_path(fills, *, interval=300, prices=(140, 130), quantity=100):
    from auto_trade.storage.effect_store import CashPathRead, cash_path_digest
    from auto_trade.execution.shadow import ShadowBook, ShadowLevel
    observations = []
    for minute, price in zip((1, 6), prices):
        at = NOW + timedelta(minutes=minute)
        prefix = sorted((f for f in fills if f.observed_at <= at),
                        key=lambda f: (f.observed_at, f.event_id))
        book = ShadowBook(bids=(ShadowLevel(price, quantity),),
                          asks=(ShadowLevel(price + 1, quantity),),
                          as_of=at, source_frame_id=f"fixture:{minute}")
        o = dict(
            position_id=fills[0].position_id, observation_id=f"obs:{minute}", attempted_at=at.isoformat(),
            sampling_interval_seconds=interval, status="recorded", reason=None,
            last_effect_at=max(f.observed_at for f in prefix).isoformat(),
            open_quantity=sum(f.quantity if f.action in (OrderAction.ENTRY, OrderAction.ADD)
                              else -f.quantity for f in prefix),
            position_side=prefix[0].side.value,
            quote_asset="USDT",
            symbol="BTCUSDT",
            fill_refs=[[f.event_id, f.action.value, f.quantity, f.price, f.fee_quote,
                        f.observed_at.isoformat()] for f in prefix],
            taker_fee_rate=0.0, latency_adverse_move_bps=0.0,
            book=dict(bids=[[price, quantity]], asks=[[price + 1, quantity]], as_of=at.isoformat(),
                      source_frame_id=book.source_frame_id, digest=book.content_digest),
        )
        observations.append(dict(o, payload_digest=cash_path_digest(o)))
    return CashPathRead(tuple(observations), (), {
        "complete": 1, "expected_grids_json": "[]", "opened_at": NOW.isoformat(),
        "checked_through": (NOW + timedelta(minutes=10)).isoformat(),
    })


def test_cash_path_add_peak_uses_cash_and_terminal_without_any_r():
    from auto_trade.research.learn.attribution import derive_cash_path_capture, cash_capture_payload, validate_cash_capture_v2
    fills = _fills()
    capture = derive_cash_path_capture(fills, _cash_path(fills))
    assert capture.status == "available"
    assert capture.peak_net_pnl == 50  # after ADD: 2*130 - 100 - 110, not 2*old high
    assert capture.terminal_net_pnl == 30
    assert capture.ratio == .6
    assert capture.sample_count == capture.expected_sample_count == 2
    validate_cash_capture_v2(cash_capture_payload(capture))


def test_terminal_is_part_of_peak_but_not_a_coverage_substitute():
    from auto_trade.research.learn.attribution import derive_cash_path_capture
    from auto_trade.storage.effect_store import CashPathRead
    fills = _fills()
    capture = derive_cash_path_capture(fills, _cash_path(fills, prices=(105, 115)))
    assert capture.peak_net_pnl == capture.terminal_net_pnl == 30
    assert capture.ratio == 1
    terminal = derive_cash_path_capture(fills, CashPathRead())
    assert terminal.status == "unavailable" and terminal.ratio is None


def test_peak_includes_all_saved_books_including_same_grid_and_final_partial_grid():
    from auto_trade.research.learn.attribution import derive_cash_path_capture
    fills = _fills()
    first = _cash_path(fills)
    extra = _cash_path(fills, prices=(150, 160))
    extra = replace(extra, observations=tuple(
        dict(o, observation_id=o["observation_id"] + ":second") for o in extra.observations))
    # An additional observed book inside an already-covered grid still belongs to the cash peak.
    path = replace(first, observations=first.observations + extra.observations)
    result = derive_cash_path_capture(fills, path)
    assert result.sample_count == 4 and result.expected_sample_count == 2
    assert result.peak_net_pnl == 110 and result.ratio == pytest.approx(30/110)
    close = replace(fills[-1], observed_at=NOW + timedelta(minutes=10, seconds=1),
                    available_at=NOW + timedelta(minutes=10, seconds=1))
    path = replace(first, funding_schedule=dict(
        first.funding_schedule, checked_through=close.observed_at.isoformat()))
    result = derive_cash_path_capture(fills[:-1] + (close,), path)
    assert result.expected_sample_count == 3
    assert result.ratio is None and result.reason == "cash_path_gap"


@pytest.mark.parametrize("fault,reason", [
    ("thin", "book_depth_incomplete"), ("gap", "cash_path_gap"),
    ("cross", "book_cross_vintage"), ("funding", "funding_incomplete"),
])
def test_cash_path_missing_evidence_does_not_get_a_ratio(fault, reason):
    from auto_trade.research.learn.attribution import derive_cash_path_capture
    fills = _fills()
    path = _cash_path(fills, quantity=.5 if fault == "thin" else 100)
    if fault == "gap":
        path = replace(path, observations=path.observations[:1])
    if fault == "cross":
        o = dict(path.observations[1], last_effect_at=(NOW + timedelta(minutes=7)).isoformat())
        path = replace(path, observations=(path.observations[0], o))
    if fault == "funding":
        path = replace(path, funding_schedule=None)
    capture = derive_cash_path_capture(fills, path)
    assert capture.status == "unavailable" and capture.ratio is None
    assert capture.reason == reason


def test_v2_review_produces_and_readonly_api_merges_supplements_without_rewriting(tmp_path):
    from auto_trade.research.learn.exit_review import read_reviews_with_cash_capture
    from auto_trade.research.learn.ledger import SqliteEventLedger
    fills = _fills()
    path = _cash_path(fills)
    class Reader:
        def read_cash_path(self, position_id, *, as_of):
            return path
    at = [NOW + timedelta(minutes=12)]
    db = tmp_path / "reviews.sqlite3"
    store = SqliteExitReviewStore(db, horizon_bars=1, knowledge_clock=lambda: at[0],
                                 cash_capture_ledger=SqliteEventLedger(db))
    args = dict(fill_reader=_Fills(fills), decision_reader=_Decisions((_decision(),)),
                mark_reader=_Marks(), cash_path_reader=Reader())
    assert store.review_matured_positions(now=at[0], **args) == 1
    original = _payload_json(store.read(POSITION))
    assert json.loads(original)["capture_ratio"] == .6
    assert store.read(POSITION).capture_metric_version == "cash_capture.v2"
    assert read_reviews_with_cash_capture(db, as_of=at[0])[0]["capture_ratio"] == .6
    # Later evidence of a missing book must supersede eligibility, preserving the original review.
    path = replace(path, observations=path.observations[:1])
    at[0] += timedelta(minutes=1)
    assert store.review_matured_positions(now=at[0], **args) == 0
    assert _payload_json(store.read(POSITION)) == original
    merged = read_reviews_with_cash_capture(db, as_of=at[0])[0]
    assert merged["capture_ratio"] is None and merged["capture_reason"] == "cash_path_gap"
    assert read_reviews_with_cash_capture(db, as_of=at[0] - timedelta(minutes=1))[0]["capture_ratio"] == .6
    assert store.review_matured_positions(now=at[0], **args) == 0
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT count(*) FROM cash_capture_supplements_v2").fetchone()[0] == 2


@pytest.mark.parametrize("time_columns", [(), ("reviewed_at",), ("visible_at",)])
def test_cash_reader_short_legacy_schema_has_no_proven_visibility(tmp_path, time_columns):
    from auto_trade.research.learn.exit_review import read_reviews_with_cash_capture
    db = tmp_path / "legacy.sqlite3"
    definitions = ["position_id TEXT", "payload_json TEXT"]
    definitions.extend(f"{column} TEXT" for column in time_columns)
    values = [POSITION, json.dumps({"capture_ratio": .75})]
    values.extend(NOW.isoformat() for _ in time_columns)
    with sqlite3.connect(db) as connection:
        connection.execute(f"CREATE TABLE exit_reviews ({', '.join(definitions)})")
        connection.execute(
            f"INSERT INTO exit_reviews VALUES ({', '.join('?' for _ in values)})", values)
    original = db.read_bytes()
    assert read_reviews_with_cash_capture(db, as_of=NOW) == ()
    assert db.read_bytes() == original


@pytest.mark.parametrize("append_committed", [False, True])
@pytest.mark.parametrize("new_source", [False, True])
def test_cash_supplement_index_retries_all_revisions_after_restart(
    tmp_path, append_committed, new_source,
):
    from auto_trade.research.learn.ledger import SqliteEventLedger
    db = tmp_path / "index-recovery.sqlite3"
    ledger = SqliteEventLedger(db)
    class FailingLedger:
        def append(self, event):
            if append_committed:
                ledger.append(event)
            raise OSError("index write or acknowledgement interrupted")
    path = _cash_path(_fills())
    class Reader:
        def read_cash_path(self, position_id, *, as_of):
            return path
    at = NOW + timedelta(minutes=12)
    store = SqliteExitReviewStore(db, horizon_bars=1, knowledge_clock=lambda: at,
                                 cash_capture_ledger=FailingLedger())
    args = dict(fill_reader=_Fills(_fills()), decision_reader=_Decisions((_decision(),)),
                mark_reader=_Marks(), cash_path_reader=Reader())
    assert store.review_matured_positions(now=at, **args) == 0
    with sqlite3.connect(db) as connection:
        first = connection.execute(
            "SELECT revision_id, payload_json FROM cash_capture_supplements_v2").fetchone()
    reopened = SqliteExitReviewStore(db, horizon_bars=1, knowledge_clock=lambda: at,
                                    cash_capture_ledger=SqliteEventLedger(db))
    at += timedelta(minutes=1)
    if new_source:
        path = replace(path, observations=path.observations[:1])
    else:
        args["fill_reader"] = _Fills(())  # retry must not depend on the position reappearing
    reopened.review_matured_positions(now=at, **args)
    reopened.review_matured_positions(now=at, **args)
    with sqlite3.connect(db) as connection:
        sources = connection.execute(
            "SELECT revision_id, payload_json FROM cash_capture_supplements_v2 ORDER BY rowid").fetchall()
    assert sources[0] == first
    assert len(sources) == (2 if new_source else 1)
    events = [event for event in ledger.events() if event.event_type == "cash_capture.supplement"]
    assert [event.source_sequence for event in events] == [row[0] for row in sources]
    for event, (_, encoded) in zip(events, sources):
        assert event.payload["capture_ratio"] == json.loads(encoded)["capture_ratio"]


@pytest.mark.parametrize("missing_time", ["reviewed_at", "visible_at"])
def test_cash_reader_null_visibility_is_not_evidence(tmp_path, missing_time):
    from auto_trade.research.learn.exit_review import read_reviews_with_cash_capture
    db = tmp_path / "unsealed.sqlite3"
    times = {"reviewed_at": NOW.isoformat(), "visible_at": NOW.isoformat()}
    times[missing_time] = None
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE exit_reviews "
                           "(position_id TEXT, payload_json TEXT, reviewed_at TEXT, visible_at TEXT)")
        connection.execute("INSERT INTO exit_reviews VALUES (?, ?, ?, ?)",
                           (POSITION, "{}", times["reviewed_at"], times["visible_at"]))
    original = db.read_bytes()
    assert read_reviews_with_cash_capture(db, as_of=NOW) == ()
    assert db.read_bytes() == original


def test_cash_supplement_preseal_crash_recovers_without_current_position(tmp_path):
    from auto_trade.research.learn.attribution import derive_cash_path_capture
    from auto_trade.research.learn.ledger import SqliteEventLedger
    db = tmp_path / "preseal-crash.sqlite3"
    at = NOW + timedelta(minutes=12)
    ledger = SqliteEventLedger(db)
    store = SqliteExitReviewStore(db, knowledge_clock=lambda: at, cash_capture_ledger=ledger)
    calls = 0
    def broken_clock():
        nonlocal calls
        calls += 1
        if calls > 1:
            raise OSError("source committed before visibility seal")
        return at
    store._knowledge_clock = broken_clock
    with pytest.raises(OSError):
        store._record_cash_supplement(POSITION, derive_cash_path_capture(_fills(), _cash_path(_fills())), at)
    with sqlite3.connect(db) as connection:
        original, visible = connection.execute(
            "SELECT payload_json, visible_at FROM cash_capture_supplements_v2").fetchone()
    assert visible is None and ledger.events() == ()
    at += timedelta(seconds=10)
    reopened = SqliteExitReviewStore(db, knowledge_clock=lambda: at, cash_capture_ledger=ledger)
    assert reopened.review_matured_positions(
        now=at, fill_reader=_Fills(()), decision_reader=_Decisions(()), mark_reader=_Marks(),
    ) == 0
    event, = ledger.events()
    assert event.available_at == at
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT payload_json, visible_at FROM cash_capture_supplements_v2").fetchone() == (
                original, at.timestamp())
    assert reopened.reconcile_cash_capture_ledger() == 0


@pytest.mark.parametrize("versioned", [False, True])
@pytest.mark.parametrize("payload_position", [None, "untrusted-payload-position"])
def test_cash_reader_row_identity_and_direct_v2_visibility(tmp_path, versioned, payload_position):
    from auto_trade.research.learn.attribution import cash_capture_payload, derive_cash_path_capture
    from auto_trade.research.learn.exit_review import read_reviews_with_cash_capture
    payload = (cash_capture_payload(derive_cash_path_capture(_fills(), _cash_path(_fills())))
               if versioned else {"capture_ratio": .75})
    if payload_position is not None:
        payload["position_id"] = payload_position
    db = tmp_path / "identity.sqlite3"
    visible_at = NOW + timedelta(minutes=1)
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE exit_reviews "
                           "(position_id TEXT, payload_json TEXT, reviewed_at TEXT, visible_at TEXT)")
        connection.execute("INSERT INTO exit_reviews VALUES (?, ?, ?, ?)",
                           (POSITION, json.dumps(payload), NOW.isoformat(), visible_at.isoformat()))
    original = db.read_bytes()
    assert read_reviews_with_cash_capture(db, as_of=NOW) == ()
    output, = read_reviews_with_cash_capture(db, as_of=visible_at)
    assert output["position_id"] == POSITION
    if versioned:
        assert output["capture_metric_version"] == "cash_capture.v2"
        assert output["capture_ratio"] == .6
    else:
        assert output["legacy_ratio"] == .75 and output["capture_ratio"] is None
    assert db.read_bytes() == original


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_cash_path_reduce_then_add_fees_rebate_and_short_symmetry(side):
    from auto_trade.research.learn.attribution import derive_cash_path_capture
    entry = replace(_fill("entry", OrderAction.ENTRY, 2, 0, 100, 20), fee_quote=.2)
    reduce = replace(_fill("reduce", OrderAction.REDUCE, 1, 2, 120, 10, 20),
                     fee_quote=.12, allocated_entry_fee_quote=.1, net_pnl=19.78, net_r=None)
    add = replace(_fill("add", OrderAction.ADD, 1, 5, 110, 10), fee_quote=-.02)
    close = replace(_fill("close", OrderAction.PROTECT, 2, 10, 130, 20, 50),
                    fee_quote=.26, allocated_entry_fee_quote=.08, net_pnl=49.66, net_r=None)
    fills = (entry, reduce, add, close)
    if side is Side.SHORT:
        fills = tuple(replace(f, price=200-f.price,
                              side=Side.SHORT if f.action in (OrderAction.ENTRY, OrderAction.ADD) else Side.LONG,
                              position_side=Side.SHORT,
                              position_id=POSITION.replace(":long", ":short")) for f in fills)
    path = _cash_path(fills, prices=(140, 130) if side is Side.LONG else (59, 69))
    path = replace(path, observations=tuple(dict(o, taker_fee_rate=.001) for o in path.observations))
    capture = derive_cash_path_capture(fills, path)
    assert capture.status == "available"
    assert capture.terminal_net_pnl == pytest.approx(69.44)
    peak = 79.52 if side is Side.LONG else 79.68
    assert capture.peak_net_pnl == pytest.approx(peak)
    assert capture.ratio == pytest.approx(69.44/peak)


@pytest.mark.parametrize("patch", [
    {"capture_ratio": True}, {"capture_ratio": float("nan")}, {"capture_ratio": 1.1},
    {"capture_peak_net_pnl": 0}, {"capture_terminal_net_pnl": 100},
    {"capture_coverage": "terminal_only"}, {"capture_basis": "EntryR"},
    {"capture_sample_count": 0}, {"capture_quote_asset": None},
    {"capture_reason": "complete"}, {"capture_path_basis": "whole_market"},
])
def test_v2_consumer_contract_rejects_forged_values(patch):
    from auto_trade.research.learn.attribution import derive_cash_path_capture, cash_capture_payload, validate_cash_capture_v2
    payload = cash_capture_payload(derive_cash_path_capture(_fills(), _cash_path(_fills())))
    payload.update(patch)
    with pytest.raises(ValueError):
        validate_cash_capture_v2(payload)


def test_negative_capture_is_not_clamped_and_nonpositive_peak_is_unavailable():
    from auto_trade.research.learn.attribution import derive_cash_path_capture
    entry, add, exit = _fills()
    exit = replace(exit, price=90, realized_pnl=-30, net_pnl=-30, net_r=None)
    fills = entry, add, exit
    capture = derive_cash_path_capture(fills, _cash_path(fills))
    assert capture.ratio == -.6
    capture = derive_cash_path_capture(fills, _cash_path(fills, prices=(90, 90)))
    assert capture.reason == "nonpositive_cash_peak" and capture.ratio is None


def _fill(event, action, qty, minute, price, risk, pnl=None):
    return ShadowFillRecord(
        event_id=event, client_order_id=event, position_id=POSITION,
        action=action, side=Side.LONG if action in (OrderAction.ENTRY, OrderAction.ADD) else Side.SHORT,
        strategy_id="A", regime="trend", position_side=Side.LONG, style="day",
        correlation_cluster="btc", quantity=qty, price=price,
        realized_pnl=pnl or 0.0, fee_quote=0.0, initial_risk_cash=risk,
        allocated_entry_fee_quote=0.0, net_pnl=pnl,
        net_r=None if pnl is None else pnl / risk,
        observed_at=NOW + timedelta(minutes=minute),
        available_at=NOW + timedelta(minutes=minute), funding_complete=True,
    )


def _fills(add=True):
    entry = _fill("entry", OrderAction.ENTRY, 1, 0, 100, 10)
    if add:
        return (entry, _fill("add", OrderAction.ADD, 1, 5, 110, 5),
                _fill("exit", OrderAction.REDUCE, 2, 10, 120, 15, 30))
    return (entry, _fill("exit", OrderAction.REDUCE, 1, 10, 120, 10, 20))


def _decision(minute=9, favorable=1.5):
    return ManageDecisionRecord(
        decision_id=f"decision-{minute}", position_id=POSITION, frame_id="frame",
        observed_at=NOW + timedelta(minutes=minute), available_at=NOW + timedelta(minutes=minute),
        position_version=1, situation="trend_alive", action="hold", route="hold", reason="fixture",
        suppressed_situations=(), favorable_r=favorable, max_favorable_r=favorable,
    )


class _Fills:
    def __init__(self, fills):
        self.fills = fills

    def read_shadow_fills(self, *, as_of):
        return tuple(f for f in self.fills if f.available_at <= as_of)


class _Decisions:
    def __init__(self, records):
        self.records = records

    def records_for_position(self, position_id, *, as_of):
        return tuple(r for r in self.records if r.available_at <= as_of)


class _Marks:
    def marks_after(self, symbol, after, *, until, observed_until=None):
        return ((NOW + timedelta(minutes=11), 150.0),)


@pytest.mark.parametrize("add", [True, False])
def test_review_never_divides_blended_r_by_entry_r(tmp_path, add):
    store = SqliteExitReviewStore(tmp_path / "reviews.sqlite3", horizon_bars=1)
    assert store.review_matured_positions(
        fill_reader=_Fills(_fills(add)), decision_reader=_Decisions((_decision(),)),
        mark_reader=_Marks(), now=NOW + timedelta(minutes=12),
    ) == 1
    review = store.read(POSITION)
    assert review.realized_net_r == 2.0  # calibration contract stays BlendedR
    assert review.peak_favorable_r == 1.5  # decision sample stays EntryR
    assert review.capture_ratio is None  # formerly 1.3333, including the no-ADD case
    payload = json.loads(_payload_json(review))
    assert payload["capture_metric_version"] == "cash_capture.v1"
    assert payload["capture_status"] == "unavailable"
    assert payload["capture_basis"] == "position_lifecycle_net_cash_quote"
    assert payload["capture_coverage"] == "terminal_only"
    assert payload["capture_reason"] == "liquidatable_cash_path_not_recorded"
    assert payload["capture_terminal_net_pnl"] == (30.0 if add else 20.0)
    assert payload["excursion_basis"] == "decision_samples_entry_r"
    assert payload["excursion_coverage"] == "sampled_only"
    assert payload["excursion_max_gap_seconds"] == 540.0
    reopened = SqliteExitReviewStore(tmp_path / "reviews.sqlite3", horizon_bars=1)
    assert _payload_json(reopened.read(POSITION)) == _payload_json(review)
    assert not reopened.record(review)


def test_legacy_payload_bytes_and_stored_ratio_survive_restart(tmp_path):
    store = SqliteExitReviewStore(tmp_path / "reviews.sqlite3", horizon_bars=1)
    store.review_matured_positions(
        fill_reader=_Fills(_fills()), decision_reader=_Decisions((_decision(),)),
        mark_reader=_Marks(), now=NOW + timedelta(minutes=12),
    )
    # A fixture of a pre-version immutable row, not a production migration.
    with sqlite3.connect(tmp_path / "reviews.sqlite3") as conn:
        payload = json.loads(conn.execute("SELECT payload_json FROM exit_reviews").fetchone()[0])
        for key in list(payload):
            if key.startswith("capture_") or key in (
                "excursion_basis", "excursion_coverage", "excursion_max_gap_seconds",
            ):
                del payload[key]
        payload["capture_ratio"] = 4.0 / 3.0
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        conn.execute("UPDATE exit_reviews SET payload_json = ?", (encoded,))
    reopened = SqliteExitReviewStore(tmp_path / "reviews.sqlite3", horizon_bars=1)
    legacy = reopened.read(POSITION)
    assert legacy.capture_ratio == 4.0 / 3.0
    assert legacy.capture_metric_version is None
    assert _payload_json(legacy) == encoded
    assert not reopened.record(legacy)
    for _ in range(2):
        assert reopened.review_matured_positions(
            fill_reader=_Fills(_fills()), decision_reader=_Decisions((_decision(),)),
            mark_reader=_Marks(), now=NOW + timedelta(minutes=20),
        ) == 0
    with sqlite3.connect(tmp_path / "reviews.sqlite3") as conn:
        assert conn.execute("SELECT payload_json FROM exit_reviews").fetchall() == [(encoded,)]


def test_cash_terminal_uses_fees_rebates_and_funding_once_without_r_dependency():
    from auto_trade.research.learn.attribution import derive_cash_capture

    entry, add, close = _fills()
    entry = replace(entry, fee_quote=-0.1)  # signed maker rebate
    add = replace(add, fee_quote=0.3)
    close = replace(close, fee_quote=0.4, allocated_entry_fee_quote=0.2,
                    allocated_funding_quote=-1.0, net_pnl=28.4, net_r=None)
    result = derive_cash_capture((entry, add, close))
    assert result.terminal_net_pnl == pytest.approx(28.4)
    assert result.coverage == "terminal_only"
    assert result.ratio is None


@pytest.mark.parametrize("change,reason", [
    ({"net_pnl": None}, "terminal_cash_missing"),
    ({"net_pnl": float("nan")}, "terminal_cash_missing"),
    ({"net_pnl": 40.0}, "terminal_cash_does_not_reconcile"),
    ({"funding_complete": False}, "funding_incomplete"),
    ({"quantity": 1.5}, "position_not_closed"),
    ({"fee_quote": True}, "terminal_cash_missing"),
])
def test_unreliable_terminal_cash_is_unavailable(change, reason):
    from auto_trade.research.learn.attribution import derive_cash_capture

    entry, add, close = _fills()
    result = derive_cash_capture((entry, add, replace(close, **change)))
    assert result.ratio is None
    assert result.terminal_net_pnl is None
    assert result.coverage == "unavailable"
    assert result.reason == reason


def test_partial_exits_sum_whole_lifecycle_cash_not_last_fill():
    from auto_trade.research.learn.attribution import derive_cash_capture

    entry = _fill("entry", OrderAction.ENTRY, 2, 0, 100, 20)
    first = _fill("first", OrderAction.REDUCE, 1, 4, 120, 10, 20)
    last = _fill("last", OrderAction.PROTECT, 1, 10, 90, 10, -10)
    result = derive_cash_capture((last, entry, first))
    assert result.terminal_net_pnl == 10.0
    assert result.ratio is None


def test_partial_then_add_with_signed_costs_preserves_cash_conservation():
    from auto_trade.research.learn.attribution import derive_cash_capture

    entry = replace(_fill("entry", OrderAction.ENTRY, 2, 0, 100, 20), fee_quote=-0.2)
    partial = replace(_fill("partial", OrderAction.REDUCE, 1, 3, 120, 10, 20),
                      fee_quote=0.2, allocated_entry_fee_quote=-0.1,
                      allocated_funding_quote=0.5, net_pnl=20.4)
    add = replace(_fill("add", OrderAction.ADD, 1, 5, 110, 5), fee_quote=0.3)
    last = replace(_fill("last", OrderAction.PROTECT, 2, 10, 120, 15, 30),
                   fee_quote=0.4, allocated_entry_fee_quote=0.2,
                   allocated_funding_quote=-1.0, net_pnl=28.4)
    result = derive_cash_capture((entry, partial, add, last))
    # Gross 50 - all signed fill fees .7 + settled funding -.5 = 48.8.
    assert result.terminal_net_pnl == pytest.approx(48.8)
    assert result.ratio is None
    assert result.coverage == "terminal_only"


def test_late_available_or_post_close_decisions_never_supply_cash_coverage(tmp_path):
    store = SqliteExitReviewStore(tmp_path / "reviews.sqlite3", horizon_bars=1)
    records = (_decision(), _decision(11, 999),
               replace(_decision(8, 999), available_at=NOW + timedelta(minutes=11)))
    store.review_matured_positions(
        fill_reader=_Fills(_fills()), decision_reader=_Decisions(records),
        mark_reader=_Marks(), now=NOW + timedelta(minutes=12),
    )
    record = store.read(POSITION)
    assert record.peak_favorable_r == 1.5
    assert record.excursion_sample_count == 1
    assert record.excursion_max_gap_seconds == 540.0
    assert record.capture_coverage == "terminal_only"
    assert record.capture_terminal_net_pnl == 30.0
    assert record.capture_ratio is None


@pytest.mark.parametrize("cash", [-30.0, 0.0, 30.0])
def test_terminal_cash_is_preserved_without_clamp(cash):
    from auto_trade.research.learn.attribution import derive_cash_capture

    entry, add, close = _fills()
    result = derive_cash_capture((entry, add, replace(close, realized_pnl=cash, net_pnl=cash)))
    assert result.terminal_net_pnl == cash
    assert result.ratio is None  # terminal is not a substitute for the path maximum


@pytest.mark.parametrize("malform", ["mixed_position", "duplicate_fill"])
def test_cash_evidence_rejects_nonunique_or_cross_position_source(malform):
    from auto_trade.research.learn.attribution import derive_cash_capture

    fills = _fills()
    if malform == "mixed_position":
        fills = (*fills[:-1], replace(fills[-1], position_id="other"))
    else:
        fills = (*fills, fills[0])
    result = derive_cash_capture(fills)
    assert result.terminal_net_pnl is None
    assert result.reason == "fill_identity_invalid"


def test_saved_excursion_gap_is_not_cash_path_coverage():
    from auto_trade.research.learn.excursion_stats import derive_excursion

    result = derive_excursion(
        ((NOW + timedelta(minutes=9), 1.0, 1.0),
         (NOW + timedelta(minutes=1), 0.5, 0.5),
         (NOW + timedelta(minutes=5), None, None)),
        opened_at=NOW, closed_at=NOW + timedelta(minutes=10), peak_favorable_r=1.0,
    )
    assert result.sample_count == 2
    assert result.max_gap_seconds == 480.0
    assert result.coverage == "sampled_only"
    empty = derive_excursion((), opened_at=NOW, closed_at=NOW + timedelta(minutes=10),
                             peak_favorable_r=None)
    assert empty.coverage == "unavailable"
    assert empty.max_gap_seconds is None


def test_finite_cash_terms_that_overflow_are_unavailable():
    from auto_trade.research.learn.attribution import derive_cash_capture

    entry = _fill("entry", OrderAction.ENTRY, 2, 0, 100, 20)
    first = _fill("first", OrderAction.REDUCE, 1, 4, 120, 10, 1e308)
    last = _fill("last", OrderAction.PROTECT, 1, 10, 90, 10, 1e308)
    result = derive_cash_capture((entry, first, last))
    assert result.terminal_net_pnl is None
    assert result.coverage == "unavailable"
    assert result.reason == "terminal_cash_missing"


@pytest.mark.parametrize("change", [
    {"capture_ratio": 0.5}, {"capture_status": "available"},
    {"capture_coverage": "complete"}, {"capture_basis": "entry_r"},
    {"capture_terminal_net_pnl": float("nan")}, {"capture_terminal_net_pnl": True},
    {"capture_terminal_net_pnl": None}, {"capture_metric_version": None},
    {"capture_reason": "terminal_cash_missing"},
])
def test_versioned_record_rejects_false_availability(tmp_path, change):
    store = SqliteExitReviewStore(tmp_path / "reviews.sqlite3", horizon_bars=1)
    store.review_matured_positions(
        fill_reader=_Fills(_fills()), decision_reader=_Decisions((_decision(),)),
        mark_reader=_Marks(), now=NOW + timedelta(minutes=12),
    )
    with pytest.raises(ValueError, match="capture|terminal"):
        replace(store.read(POSITION), **change)
