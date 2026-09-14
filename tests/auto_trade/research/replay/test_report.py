"""Replay 정량 성적표 계약 잠금 — 손계산 대조 · 레짐/시장방향 분해 · 재현성 · 네트워크 0.

데이터는 전부 **합성 run store** 다(tmp_path 에 실제 스키마의 sqlite 를 만든다): 스키마는
프로덕션 store 클래스가 직접 만들고(``SqliteEffectStore`` / ``SqliteObservationSnapshotStore`` /
``SqliteRiskDecisionStore``), 행만 이 파일이 넣는다. 그래서 스키마가 바뀌면 이 테스트가 먼저
깨지고, 지표 수식이 바뀌면 손계산 상수가 먼저 깨진다.

손계산 픽스처(모든 기대값은 이 표에서 손으로 계산한 것이다):

===== ===== ======== ======== ========== ======== =============================== =========
거래  심볼  진입     청산     net_pnl    net_r    청산 사유                        레짐
===== ===== ======== ======== ========== ======== =============================== =========
P1    BTC   10:00    11:00    +200        +2.0    take_profit                     trend(주문사실)
P2    BTC   12:00    13:00    -100        -1.0    protective_stop                 range(주문사실)
P3    ETH   14:00    16:00     -50        -0.5    manage:time_budget_exhausted    range(관측)
P4    ETH   13:30    18:00    +150        +1.5    manage:signal_decay             미기록
P5    BTC   15:00    16:30     +30(부분)  —       manage:tp1_reached              (열린 채 잔존)
===== ===== ======== ======== ========== ======== =============================== =========
"""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.research.learn.risk_decisions import (
    RiskDecisionRecord,
    RiskLane,
    RiskVerdict,
    SqliteRiskDecisionStore,
)
from auto_trade.research.replay import report as report_module
from auto_trade.research.replay import driver as driver_module
from auto_trade.research.learn.calibration import SqliteCalibrationStore
from auto_trade.research.learn.excursion_stats import (
    PositionExcursion,
    SqlitePositionExcursionStore,
)
from auto_trade.research.replay.report import (
    CALIBRATION_DB_FILENAME,
    EXCURSION_HIT_RATE_NOTE,
    LEARNING_DB_FILENAME,
    CONSISTENCY_EXPECTANCY_UNRECORDED,
    CONSISTENCY_INSUFFICIENT_N,
    CONSISTENCY_LEARNING_NOT_FROZEN,
    CONSISTENCY_UNAVAILABLE,
    EXIT_FAMILY_KILL,
    EXIT_FAMILY_OTHER,
    EXIT_FAMILY_SIGNAL,
    EXIT_FAMILY_STOP,
    EXIT_FAMILY_TAKE_PROFIT,
    EXIT_FAMILY_TIME,
    LEARNING_STATE_FROZEN,
    LEARNING_STATE_IN_RUN_FITTED,
    MARKET_DIRECTION_DOWN,
    MARKET_DIRECTION_FLAT,
    MARKET_DIRECTION_UNRECORDED,
    MARKET_DIRECTION_UP,
    OBSERVATION_SNAPSHOTS_DB_FILENAME,
    OOS_HOLDOUT_FRACTION,
    RISK_DECISIONS_DB_FILENAME,
    RUNTIME_DB_FILENAME,
    SPLIT_ATTRIBUTION,
    SPLIT_REASON_WINDOW_NOT_FORWARD,
    SPLIT_REASON_WINDOW_UNRECORDED,
    UNRECORDED,
    QuantReportRefused,
    build_quant_report,
)
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

SEED = 10_000.0
RISK_CASH = 100.0  # 1R = 100 USDT → net_r = net_pnl / 100 (손계산이 자명해지도록)
DAY = datetime(2026, 7, 1, tzinfo=timezone.utc)

DATASET_META = {
    "dataset_id": "BTCUSDT_2026-07-01_2026-07-02_abcdef123456",
    "digest": "d" * 64,
    "symbols": ["BTCUSDT", "ETHUSDT"],
    "window_start": datetime(2026, 7, 1, tzinfo=timezone.utc),
    "window_end": datetime(2026, 7, 2, tzinfo=timezone.utc),
    "step_interval": "15m",
}

#: IS/OOS 분할 픽스처 — 창을 옮겨 **경계 시각만** 바꾼다(트레이드는 그대로).
#: 경계 = window_start + 0.8 × 창길이.
#: * ``_SPLIT_META`` = 22:00(전일) ~ 18:00, 창 20h → 경계 **14:00**
#:   → IS {P1 10:00, P2 12:00, P4 13:30}, OOS {P3 14:00}. P4 는 13:30 진입·18:00 청산으로
#:     경계를 **걸쳐** 열려 있던 포지션이다 = 진입 시각 배정 규칙의 시험대.
#: * ``_SPLIT_META_EARLY`` = 17:00(전일) ~ 18:00, 창 25h → 경계 **13:00**
#:   → IS {P1, P2}, OOS {P4, P3} — 두 구간 기대값이 둘 다 +0.5R 인 배치.
_SPLIT_META = {
    **DATASET_META,
    "window_start": datetime(2026, 6, 30, 22, tzinfo=timezone.utc),
    "window_end": datetime(2026, 7, 1, 18, tzinfo=timezone.utc),
}
_SPLIT_META_EARLY = {
    **DATASET_META,
    "window_start": datetime(2026, 6, 30, 17, tzinfo=timezone.utc),
    "window_end": datetime(2026, 7, 1, 18, tzinfo=timezone.utc),
}
FIDELITY = {
    "candles": "ARCHIVE_EXACT",
    "execution": "MODELED",
    "top_of_book": "ABSENT",
    "unserved_path_requests": {"/fapi/v1/depth": 12},
}


def _at(hour: int, minute: int = 0) -> datetime:
    return DAY + timedelta(hours=hour, minutes=minute)


# ── 합성 run store ────────────────────────────────────────────────────────────────
def _insert_fill(
    connection: sqlite3.Connection,
    *,
    event_id: str,
    position_id: str,
    action: OrderAction,
    side: str,
    quantity: float,
    price: float,
    observed_at: datetime,
    fee_quote: float = 0.0,
    net_pnl: float | None = None,
    net_r: float | None = None,
    close_reason: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO shadow_account_fills (
            event_id, client_order_id, position_id, action, side, quantity, price,
            realized_pnl, fee_quote, initial_risk_cash, allocated_entry_fee_quote,
            net_pnl, net_r, observed_at, allocated_funding_quote, close_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            f"coid-{event_id}",
            position_id,
            action.value,
            side,
            quantity,
            price,
            0.0 if net_pnl is None else net_pnl,
            fee_quote,
            RISK_CASH,
            0.0,
            net_pnl,
            net_r,
            observed_at.isoformat(),
            0.0,
            close_reason,
        ),
    )


def _insert_order_facts(
    connection: sqlite3.Connection,
    *,
    event_id: str,
    symbol: str,
    position_side: str,
    strategy_id: str | None,
    regime: str | None,
) -> None:
    connection.execute(
        """
        INSERT INTO execution_order_facts (
            client_order_id, scenario_id, leg_id, symbol, position_side,
            strategy_id, regime, style, leverage, order_kind
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"coid-{event_id}",
            f"scenario-{event_id}",
            "leg1",
            symbol,
            position_side,
            strategy_id,
            regime,
            "scalp",
            1,
            "market",
        ),
    )


def _snapshot(
    store: SqliteObservationSnapshotStore, symbol: str, at: datetime, mark: float, regime: str
) -> None:
    store.record(
        symbol,
        at,
        captured_at=at,
        frame_id=f"{symbol}:{at.isoformat()}",
        data_health="valid",
        regime=regime,
        overlays="",
        condition_evidence="",
        condition_revision=1,
        level_book_quality="valid",
        levels_json="{}",
        mark_price=mark,
    )


def _history_snapshot(store, frame, *, captured, mark=100.0, regime="trend", observed=DAY):
    assert store.record(
        "BTCUSDT", observed, captured_at=captured, frame_id=frame, mark_price=mark,
        regime=regime, data_health="valid", overlays="", condition_evidence="",
        condition_revision=1, level_book_quality="valid", levels_json="{}",
    )


def test_observation_history_applies_knowledge_cut_before_revision_rank(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    now = [DAY]
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: now[0])
    at = lambda seconds: DAY + timedelta(seconds=seconds)
    _history_snapshot(store, "first", captured=DAY)
    now[0] = at(30)
    _history_snapshot(store, "late-write", captured=at(10), mark=200, regime="range")
    # Later insertion with older captured time must not outrank late-write.
    now[0] = at(35)
    _history_snapshot(store, "old-capture", captured=at(5), mark=150, regime="old")
    now[0] = at(40)
    _history_snapshot(store, "same-capture", captured=at(10), mark=300, regime="new")
    marks, regimes = report_module._read_observations(path)
    assert len(marks["BTCUSDT"][0]) == 4  # No pre-collapse of future revisions.
    for cut, expected, regime in [(0, 100, "trend"), (29, 100, "trend"),
                                  (30, 200, "range"), (35, 200, "range"), (40, 300, "new")]:
        assert report_module._value_at(marks["BTCUSDT"], at(cut).timestamp()) == expected
        assert report_module._value_at(regimes["BTCUSDT"], at(cut).timestamp()) == regime


@pytest.mark.parametrize("invalid_mark", [None, 0, -1, float("inf"), float("nan"), "bad"])
def test_observation_history_null_or_invalid_revision_is_a_tombstone(
    tmp_path: Path, invalid_mark,
) -> None:
    path = tmp_path / "history.sqlite3"
    now = [DAY]
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: now[0])
    _history_snapshot(store, "first", captured=DAY)
    now[0] = DAY + timedelta(seconds=10)
    _history_snapshot(store, "missing", captured=DAY, mark=None, regime="")
    # SQLite can contain malformed historical numeric data; retain the row's absence.
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE observation_snapshots SET mark_price=? WHERE frame_id='missing'",
                           (invalid_mark,))
    marks, regimes = report_module._read_observations(path)
    before = (now[0] - timedelta(microseconds=1)).timestamp()
    assert report_module._value_at(marks["BTCUSDT"], before) == 100
    assert report_module._value_at(marks["BTCUSDT"], now[0].timestamp()) is None
    assert report_module._value_at(regimes["BTCUSDT"], now[0].timestamp()) is None
    assert report_module._market_return(
        "BTCUSDT", opened_at=DAY, closed_at=now[0], marks=marks,
    ) is None


def test_observation_history_unsealed_row_waits_for_restart_seal(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "history.sqlite3"
    now = [DAY]
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: now[0])
    _history_snapshot(store, "first", captured=DAY)
    now[0] = DAY + timedelta(seconds=10)
    monkeypatch.setattr(store, "_seal_after_commit", lambda connection: None)
    _history_snapshot(store, "unsealed", captured=DAY, mark=200)
    marks, _ = report_module._read_observations(path)
    assert len(marks["BTCUSDT"][0]) == 1
    now[0] += timedelta(seconds=20)
    SqliteObservationSnapshotStore(path, knowledge_clock=lambda: now[0])
    marks, _ = report_module._read_observations(path)
    assert len(marks["BTCUSDT"][0]) == 2
    assert report_module._value_at(marks["BTCUSDT"], (now[0] - timedelta(seconds=1)).timestamp()) == 100
    assert report_module._value_at(marks["BTCUSDT"], now[0].timestamp()) == 200


@pytest.mark.parametrize("nullable_clocks", [False, True])
def test_observation_history_legacy_unknown_clocks_use_captured_time(
    tmp_path: Path, nullable_clocks: bool,
) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE observation_snapshots (seq INTEGER PRIMARY KEY, symbol TEXT, "
                           "observed_at REAL, captured_at REAL, mark_price REAL, regime TEXT)")
        connection.executemany("INSERT INTO observation_snapshots VALUES (?, 'BTCUSDT', ?, ?, ?, ?)",
                               [(1, 1, 2, 100, "trend"), (2, 1, 4, None, None)])
        if nullable_clocks:
            connection.execute("ALTER TABLE observation_snapshots ADD COLUMN written_at REAL")
            connection.execute("ALTER TABLE observation_snapshots ADD COLUMN visible_at REAL")
    marks, regimes = report_module._read_observations(path)
    assert report_module._value_at(marks["BTCUSDT"], 1) is None
    assert report_module._value_at(marks["BTCUSDT"], 3) == 100
    assert report_module._value_at(regimes["BTCUSDT"], 3) == "trend"
    assert report_module._value_at(marks["BTCUSDT"], 4) is None
    assert report_module._value_at(regimes["BTCUSDT"], 4) is None


def test_observation_history_missing_mark_cannot_fill_midnight_equity(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    now = [DAY + timedelta(hours=2)]
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: now[0])
    _history_snapshot(store, "priced", observed=now[0], captured=now[0], mark=110)
    now[0] = DAY + timedelta(hours=14)
    _history_snapshot(store, "missing", observed=DAY + timedelta(hours=2),
                      captured=now[0], mark=None)
    marks, _ = report_module._read_observations(path)
    curve = report_module.reconstruct_daily_equity(
        fills=[_fill(event_id="entry", position_id="p1", action="entry", side="long",
                     quantity=1, price=100, observed_at=DAY + timedelta(hours=1), fee_quote=0)],
        settlements=(), marks=marks, seed_equity=10_000,
        window_start=DAY, window_end=DAY + timedelta(days=2),
    )
    assert curve.baseline_equity is None  # Never carry the old 110 mark into 10,010 equity.
    assert curve.days and all(point.equity is None for point in curve.days)


def test_observation_history_partial_clock_schema_is_unavailable(tmp_path: Path, caplog) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE observation_snapshots (seq INTEGER PRIMARY KEY, symbol TEXT, "
                           "observed_at REAL, captured_at REAL, mark_price REAL, regime TEXT, written_at REAL)")
        connection.execute("INSERT INTO observation_snapshots VALUES (1, 'BTCUSDT', 1, 1, 100, 'trend', 2)")
    assert report_module._read_observations(path) == ({}, {})
    assert "partial observation knowledge-clock schema" in caplog.text


def _schema_migration_reader(path, migrate, trigger):
    """Actual SQLite interleave after PRAGMA consumption, before the history SELECT."""
    class RaceCursor(sqlite3.Cursor):
        def execute(self, statement, parameters=()):
            self.connection.interleave(statement)
            return super().execute(statement, parameters)

    class RaceConnection(sqlite3.Connection):
        fired = False
        transaction_at_close = None

        def interleave(self, statement):
            if not self.fired and statement.lstrip().startswith(trigger):
                self.fired = True
                migrate()

        def cursor(self, factory=RaceCursor):
            return super().cursor(factory)

        def execute(self, statement, parameters=()):
            self.interleave(statement)
            return super().execute(statement, parameters)

        def close(self):
            self.transaction_at_close = self.in_transaction
            return super().close()

    reader = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, factory=RaceConnection)
    reader.row_factory = sqlite3.Row
    return reader


def test_observation_history_schema_migration_cannot_leak_future_clock(tmp_path, monkeypatch):
    from tests.auto_trade.storage.test_observation_snapshots import _legacy_database

    path = tmp_path / "legacy-race.sqlite3"
    _legacy_database(path)
    with sqlite3.connect(path) as setup:
        setup.execute("PRAGMA journal_mode=WAL")
    setup.close()

    def migrate():
        store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: DAY + timedelta(seconds=20))
        try:
            _history_snapshot(store, "future-clock", captured=DAY, mark=900)
        finally:
            store.close()

    reader = _schema_migration_reader(path, migrate, "SELECT symbol, observed_at")
    monkeypatch.setattr(report_module, "_connect_readonly", lambda path: reader)
    marks, _ = report_module._read_observations(path)
    assert reader.fired  # Real migration and committed future-clock insert ran inside the seam.
    assert report_module._value_at(marks["BTCUSDT"], (DAY + timedelta(seconds=5)).timestamp()) == 123.5
    assert reader.transaction_at_close is False
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        reader.execute("SELECT 1")
    with sqlite3.connect(path) as verified:
        assert verified.execute("SELECT visible_at FROM observation_snapshots WHERE frame_id='future-clock'").fetchone()[0] == (DAY + timedelta(seconds=20)).timestamp()


def _risk_record(
    verdict: RiskVerdict,
    *,
    lane: RiskLane = RiskLane.ENTRY,
    intent_id: str,
    reasons: tuple = (),
) -> RiskDecisionRecord:
    allowed = verdict is RiskVerdict.ALLOWED
    return RiskDecisionRecord(
        lane=lane,
        verdict=verdict,
        symbol="BTCUSDT",
        side=Side.LONG,
        cell_key=CellKey(strategy_id="A", regime="trend", side=Side.LONG, style="scalp"),
        intent_id=intent_id,
        decision_id=f"decision-{intent_id}",
        scenario_id=f"scenario-{intent_id}",
        evaluated_at=_at(10),
        available_at=_at(10),
        reasons=reasons,
        approval_id=f"approval-{intent_id}" if allowed else None,
        quantity=1.0 if allowed else None,
    )


def _build_run_store(
    run_dir: Path, *, with_observations: bool = True, with_risk_plane: bool = True
) -> Path:
    """위 표 그대로의 격리 run store 를 만든다 (스키마는 프로덕션 store 가 만든다).

    **쓰기 store 는 반환 전에 전부 닫는다** — 프로덕션도 그렇다: ``driver.run_replay`` 가
    ``runtime.close()``(``replay/driver.py:1061``) 로 런을 정지시킨 뒤에야 성적표를 만든다.
    닫지 않으면 WAL 이 체크포인트되지 않은 채 남고, 그 열린 핸들은 **참조가 끊겨도 refcount 로
    회수되지 않는다**(sqlite3 statement-cache 자기순환 — ``infra/sqlite_conn.py`` 모듈 docstring).
    그러면 나중 임의 시점의 순환 GC 패스가 핸들을 닫으며 체크포인트를 돌려 본체 DB 바이트를
    바꾼다(file change counter·page count). 그 창이 측정 구간과 겹치면 성적표가 아무것도 쓰지
    않았는데도 :func:`test_report_reads_the_store_read_only` 가 깨진다(2026-09-14 실측 —
    shard D 전체 실행에서만 재현, 파일 단독 실행은 통과).
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    effects = SqliteEffectStore(run_dir / RUNTIME_DB_FILENAME, shadow_seed_equity=SEED)

    connection = sqlite3.connect(run_dir / RUNTIME_DB_FILENAME)
    connection.row_factory = sqlite3.Row
    with connection:
        # P1 — BTC 롱 승리, TP 청산, 주문사실 레짐 trend.
        _insert_fill(
            connection,
            event_id="p1-entry",
            position_id="scenario-1:leg1:BTCUSDT:long",
            action=OrderAction.ENTRY,
            side="long",
            quantity=1.0,
            price=100.0,
            observed_at=_at(10),
            fee_quote=1.0,
        )
        _insert_order_facts(
            connection,
            event_id="p1-entry",
            symbol="BTCUSDT",
            position_side="long",
            strategy_id="A",
            regime="trend",
        )
        _insert_fill(
            connection,
            event_id="p1-close",
            position_id="scenario-1:leg1:BTCUSDT:long",
            action=OrderAction.PROTECT,
            side="long",
            quantity=1.0,
            price=110.0,
            observed_at=_at(11),
            fee_quote=2.0,
            net_pnl=200.0,
            net_r=2.0,
            close_reason="take_profit",
        )
        # P2 — BTC 숏 패배, 보호손절.
        _insert_fill(
            connection,
            event_id="p2-entry",
            position_id="scenario-2:leg1:BTCUSDT:short",
            action=OrderAction.ENTRY,
            side="short",
            quantity=1.0,
            price=110.0,
            observed_at=_at(12),
        )
        _insert_order_facts(
            connection,
            event_id="p2-entry",
            symbol="BTCUSDT",
            position_side="short",
            strategy_id="A",
            regime="range",
        )
        _insert_fill(
            connection,
            event_id="p2-close",
            position_id="scenario-2:leg1:BTCUSDT:short",
            action=OrderAction.PROTECT,
            side="short",
            quantity=1.0,
            price=105.0,
            observed_at=_at(13),
            net_pnl=-100.0,
            net_r=-1.0,
            close_reason="protective_stop",
        )
        # P3 — ETH 롱 패배, 시간 계열 청산. 주문사실 regime=NULL → 관측 스냅샷 폴백.
        _insert_fill(
            connection,
            event_id="p3-entry",
            position_id="scenario-3:leg1:ETHUSDT:long",
            action=OrderAction.ENTRY,
            side="long",
            quantity=2.0,
            price=2000.0,
            observed_at=_at(14),
        )
        _insert_order_facts(
            connection,
            event_id="p3-entry",
            symbol="ETHUSDT",
            position_side="long",
            strategy_id="B",
            regime=None,
        )
        _insert_fill(
            connection,
            event_id="p3-close",
            position_id="scenario-3:leg1:ETHUSDT:long",
            action=OrderAction.REDUCE,
            side="long",
            quantity=2.0,
            price=1900.0,
            observed_at=_at(16),
            net_pnl=-50.0,
            net_r=-0.5,
            close_reason="manage:time_budget_exhausted",
        )
        # P4 — ETH 롱 승리, 신호 계열 청산. 주문사실 행 자체가 없다(심볼·전략·레짐 폴백 경로).
        _insert_fill(
            connection,
            event_id="p4-entry",
            position_id="scenario-4:leg1:ETHUSDT:long",
            action=OrderAction.ENTRY,
            side="long",
            quantity=1.0,
            price=1980.0,
            observed_at=_at(13, 30),
        )
        _insert_fill(
            connection,
            event_id="p4-close",
            position_id="scenario-4:leg1:ETHUSDT:long",
            action=OrderAction.PROTECT,
            side="long",
            quantity=1.0,
            price=2100.0,
            observed_at=_at(18),
            net_pnl=150.0,
            net_r=1.5,
            close_reason="manage:signal_decay",
        )
        # P5 — 부분 청산 후 **열린 채 잔존**: 트레이드 아님, 그러나 자본 곡선에는 반영된다.
        _insert_fill(
            connection,
            event_id="p5-entry",
            position_id="scenario-5:leg1:BTCUSDT:long",
            action=OrderAction.ENTRY,
            side="long",
            quantity=2.0,
            price=104.0,
            observed_at=_at(15),
        )
        _insert_order_facts(
            connection,
            event_id="p5-entry",
            symbol="BTCUSDT",
            position_side="long",
            strategy_id="A",
            regime="trend",
        )
        _insert_fill(
            connection,
            event_id="p5-partial",
            position_id="scenario-5:leg1:BTCUSDT:long",
            action=OrderAction.REDUCE,
            side="long",
            quantity=1.0,
            price=107.0,
            observed_at=_at(16, 30),
            net_pnl=30.0,
            net_r=0.3,
            close_reason="manage:tp1_reached",
        )
        connection.execute(
            """
            INSERT INTO shadow_account_positions (
                position_id, symbol, side, quantity, average_entry_price
            ) VALUES (?, ?, ?, ?, ?)
            """,
            ("scenario-5:leg1:BTCUSDT:long", "BTCUSDT", "long", 1.0, 104.0),
        )
        connection.execute(
            "UPDATE shadow_account_state SET realized_pnl = ?, fees_paid = ?, funding_pnl = ? "
            "WHERE singleton_id = 1",
            (233.0, 3.0, 0.0),
        )
    connection.close()
    effects.close()

    if with_observations:
        store = SqliteObservationSnapshotStore(
            run_dir / OBSERVATION_SNAPSHOTS_DB_FILENAME, knowledge_clock=lambda: DAY,
        )
        _snapshot(store, "BTCUSDT", _at(10), 100.0, "trend")
        _snapshot(store, "BTCUSDT", _at(11), 110.0, "trend")
        _snapshot(store, "BTCUSDT", _at(12), 110.0, "range")
        _snapshot(store, "BTCUSDT", _at(13), 105.0, "range")
        # ETH 관측은 14:00 부터 시작한다 → 13:30 에 진입한 P4 는 레짐·시장방향 모두 미기록.
        _snapshot(store, "ETHUSDT", _at(14), 2000.0, "range")
        _snapshot(store, "ETHUSDT", _at(16), 1900.0, "range")
        _snapshot(store, "ETHUSDT", _at(18), 1950.0, "trend")
        store.close()

    if with_risk_plane:
        risk_store = SqliteRiskDecisionStore(run_dir / RISK_DECISIONS_DB_FILENAME)
        risk_store.record(_risk_record(RiskVerdict.ALLOWED, intent_id="i1"))
        risk_store.record(
            _risk_record(
                RiskVerdict.DENY, intent_id="i2", reasons=("kill_entries_active",)
            )
        )
        risk_store.record(
            _risk_record(
                RiskVerdict.DENY,
                intent_id="i3",
                reasons=("kill_entries_active", "heat_exhausted"),
            )
        )
        # ADD 레인은 진입 깔때기가 아니다 — 세지 않아야 한다.
        risk_store.record(
            _risk_record(
                RiskVerdict.DENY,
                lane=RiskLane.ADD,
                intent_id="i4",
                reasons=("no_addable_quantity",),
            )
        )
    return run_dir


@pytest.fixture()
def run_dir(tmp_path: Path) -> Path:
    return _build_run_store(tmp_path / "replay-run")


def _report(run_dir: Path, **kwargs):
    return build_quant_report(
        run_dir,
        seed_capital=SEED,
        dataset_meta=DATASET_META,
        fidelity=FIDELITY,
        **kwargs,
    )


def _cell(cells, label: str):
    matches = [cell for cell in cells if cell.label == label]
    assert len(matches) == 1, f"cell {label!r} not found in {[c.label for c in cells]}"
    return matches[0]


# ── 1. 기본 지표 (손계산) ─────────────────────────────────────────────────────────
def test_overall_metrics_match_hand_calculation(run_dir: Path) -> None:
    overall = _report(run_dir).overall

    assert overall.trades == 4  # P5 는 열린 채 잔존 → 트레이드 아님
    assert (overall.wins, overall.losses, overall.scratches) == (2, 2, 0)
    assert overall.win_rate == pytest.approx(0.5)
    assert overall.net_pnl_sum == pytest.approx(200.0)  # +200 −100 −50 +150
    assert overall.gross_profit == pytest.approx(350.0)
    assert overall.gross_loss == pytest.approx(150.0)
    assert overall.profit_factor == pytest.approx(350.0 / 150.0)
    assert overall.net_r_samples == 4
    assert overall.net_r_sum == pytest.approx(2.0)  # +2.0 −1.0 −0.5 +1.5
    assert overall.net_r_average == pytest.approx(0.5)
    assert overall.small_sample is True  # 4 < 30


def test_scratch_trades_leave_the_win_rate_denominator(tmp_path: Path) -> None:
    """정확히 0 인 트레이드를 패배로 세면 승률이 아래로 왜곡된다 — 분모는 승패가 갈린 건수다."""
    run = tmp_path / "scratch"
    run.mkdir()
    SqliteEffectStore(run / RUNTIME_DB_FILENAME, shadow_seed_equity=SEED)
    connection = sqlite3.connect(run / RUNTIME_DB_FILENAME)
    with connection:
        for index, net_pnl in enumerate((100.0, -100.0, 0.0)):
            position = f"scenario-s{index}:leg1:BTCUSDT:long"
            _insert_fill(
                connection,
                event_id=f"s{index}-entry",
                position_id=position,
                action=OrderAction.ENTRY,
                side="long",
                quantity=1.0,
                price=100.0,
                observed_at=_at(10 + index),
            )
            _insert_fill(
                connection,
                event_id=f"s{index}-close",
                position_id=position,
                action=OrderAction.PROTECT,
                side="long",
                quantity=1.0,
                price=100.0,
                observed_at=_at(10 + index, 30),
                net_pnl=net_pnl,
                net_r=net_pnl / RISK_CASH,
                close_reason="take_profit",
            )
    connection.close()

    overall = _report(run).overall

    assert (overall.trades, overall.wins, overall.losses, overall.scratches) == (3, 1, 1, 1)
    assert overall.win_rate == pytest.approx(0.5)  # 1/2 — 1/3 이 아니다
    assert overall.net_r_samples == 3  # R 통계에는 스크래치도 표본으로 들어간다
    assert overall.net_r_average == pytest.approx(0.0)


def test_expectancy_is_identical_to_the_mean_r(run_dir: Path) -> None:
    """기대값(R) = p·평균승R + (1−p)·평균패R 은 표본 평균과 항등이어야 한다."""
    report = _report(run_dir)
    distribution = report.distribution

    assert distribution.average_win_r == pytest.approx(1.75)  # (2.0 + 1.5) / 2
    assert distribution.average_loss_r == pytest.approx(-0.75)  # (−1.0 − 0.5) / 2
    assert distribution.payoff_ratio == pytest.approx(1.75 / 0.75)
    assert distribution.expectancy_r == pytest.approx(0.5)
    assert distribution.expectancy_r == pytest.approx(report.overall.net_r_average)


# ── 2. 자본 시뮬 ──────────────────────────────────────────────────────────────────
def test_capital_curve_and_drawdown_match_hand_calculation(run_dir: Path) -> None:
    """곡선: 10000 → 10200 → 10100 → 10050 → 10080 → 10230 (부분청산 +30 포함)."""
    capital = _report(run_dir).capital

    assert [point.equity for point in capital.curve] == pytest.approx(
        [10200.0, 10100.0, 10050.0, 10080.0, 10230.0]
    )
    assert [point.at for point in capital.curve] == [
        _at(11),
        _at(13),
        _at(16),
        _at(16, 30),
        _at(18),
    ]
    assert capital.final_capital == pytest.approx(10230.0)
    assert capital.return_pct == pytest.approx(2.3)
    # 고점 10200(11:00) → 저점 10050(16:00) = 150 = 1.4705882…%
    assert capital.max_drawdown_quote == pytest.approx(150.0)
    assert capital.max_drawdown_pct == pytest.approx(150.0 / 10200.0 * 100.0)
    # 낙폭 지속: 11:00 고점 → 마지막 미회복 지점 16:30 = 5.5시간
    assert capital.longest_drawdown_seconds == pytest.approx(5.5 * 3600.0)
    assert capital.longest_drawdown_ongoing is False  # 18:00 에 신고점
    assert capital.seed_matches_ledger is True
    assert capital.ledger_seed_equity == pytest.approx(SEED)
    assert capital.fees_quote_total == pytest.approx(3.0)  # 1.0 + 2.0
    assert capital.ledger_fees_paid == pytest.approx(3.0)


def test_drawdown_is_measured_at_its_own_peak_not_the_final_one(tmp_path: Path) -> None:
    """마지막 고점으로 낙폭을 환산하면 안 된다(다른 시점의 두 사실을 곱하는 것)."""
    run = tmp_path / "run"
    run.mkdir()
    SqliteEffectStore(run / RUNTIME_DB_FILENAME, shadow_seed_equity=SEED)
    connection = sqlite3.connect(run / RUNTIME_DB_FILENAME)
    with connection:
        for index, (net_pnl, hour) in enumerate(
            [(1000.0, 10), (-500.0, 11), (5000.0, 12)]
        ):
            position = f"scenario-{index}:leg1:BTCUSDT:long"
            _insert_fill(
                connection,
                event_id=f"e{index}",
                position_id=position,
                action=OrderAction.ENTRY,
                side="long",
                quantity=1.0,
                price=100.0,
                observed_at=_at(hour) - timedelta(minutes=5),
            )
            _insert_fill(
                connection,
                event_id=f"c{index}",
                position_id=position,
                action=OrderAction.PROTECT,
                side="long",
                quantity=1.0,
                price=100.0,
                observed_at=_at(hour),
                net_pnl=net_pnl,
                net_r=net_pnl / RISK_CASH,
                close_reason="take_profit",
            )
    connection.close()

    capital = _report(run).capital

    # 낙폭은 고점 11000 기준 500 = 4.5454…% (최종 고점 16000 기준 3.125% 가 아니다).
    assert capital.max_drawdown_quote == pytest.approx(500.0)
    assert capital.max_drawdown_pct == pytest.approx(500.0 / 11000.0 * 100.0)
    assert capital.final_capital == pytest.approx(15500.0)


# ── 3. 레짐 · 시장 방향 분해 (대표님 핵심 요구) ───────────────────────────────────
def test_regime_breakdown_prefers_the_entry_order_fact_then_the_observation(
    run_dir: Path,
) -> None:
    report = _report(run_dir)

    assert _cell(report.by_regime, "trend").trades == 1  # P1 (주문사실)
    assert _cell(report.by_regime, "range").trades == 2  # P2 (주문사실) + P3 (관측 폴백)
    assert _cell(report.by_regime, UNRECORDED).trades == 1  # P4 (둘 다 없음)
    assert dict(report.regime_source_counts) == {
        "entry_order_fact": 2,
        "observation_snapshot": 1,
        UNRECORDED: 1,
    }
    p3 = next(trade for trade in report.trades if trade.position_id.startswith("scenario-3"))
    assert (p3.regime, p3.regime_source) == ("range", "observation_snapshot")
    p4 = next(trade for trade in report.trades if trade.position_id.startswith("scenario-4"))
    assert (p4.regime, p4.regime_source) == (None, UNRECORDED)


def test_regime_never_uses_a_snapshot_recorded_after_the_entry(run_dir: Path) -> None:
    """PIT: P4 진입(13:30) 이후의 ETH 스냅샷(14:00 range)을 끌어오면 안 된다."""
    report = _report(run_dir)
    p4 = next(trade for trade in report.trades if trade.position_id.startswith("scenario-4"))
    assert p4.regime is None


def test_market_direction_breakdown_answers_the_down_leg(run_dir: Path) -> None:
    """하락 구간 성적 = '하락장 대비'의 답. 매매 방향과 독립인 축이다."""
    report = _report(run_dir)

    up = _cell(report.by_market_direction, MARKET_DIRECTION_UP)
    down = _cell(report.by_market_direction, MARKET_DIRECTION_DOWN)
    unrecorded = _cell(report.by_market_direction, MARKET_DIRECTION_UNRECORDED)

    assert up.trades == 1 and up.net_r_sum == pytest.approx(2.0)  # P1 (100 → 110)
    # P2 (110 → 105, 숏이라 하락장에서 진 것이 아니라 이겼어야 하나 이 픽스처는 손실) + P3 (2000 → 1900)
    assert down.trades == 2
    assert down.net_r_sum == pytest.approx(-1.5)
    assert down.net_pnl_sum == pytest.approx(-150.0)
    assert down.win_rate == pytest.approx(0.0)
    assert unrecorded.trades == 1  # P4 — 진입 시각 이전 마크 없음

    p2 = next(trade for trade in report.trades if trade.position_id.startswith("scenario-2"))
    assert p2.market_return == pytest.approx((105.0 - 110.0) / 110.0)
    assert p2.side == "short"  # 시장 방향과 매매 방향은 별개 축


def test_flat_band_is_a_caller_dial_not_an_invented_threshold(run_dir: Path) -> None:
    """밴드 0(기본) = 순수 부호. 밴드를 크게 주면 같은 트레이드가 횡보로 재분류된다."""
    assert not [
        cell
        for cell in _report(run_dir).by_market_direction
        if cell.label == MARKET_DIRECTION_FLAT
    ]

    banded = _report(run_dir, flat_band_fraction=0.2)
    flat = _cell(banded.by_market_direction, MARKET_DIRECTION_FLAT)
    assert flat.trades == 3  # |수익률| ≤ 20% 인 P1·P2·P3 전부


# ── 4. 분포 · 분해 ────────────────────────────────────────────────────────────────
def test_distribution_quantiles_and_extremes(run_dir: Path) -> None:
    distribution = _report(run_dir).distribution

    # 정렬된 R = [−1.0, −0.5, 1.5, 2.0] · inclusive 사분위(선형 보간)
    assert distribution.net_r_minimum == pytest.approx(-1.0)
    assert distribution.net_r_q1 == pytest.approx(-0.625)
    assert distribution.net_r_median == pytest.approx(0.5)
    assert distribution.net_r_q3 == pytest.approx(1.625)
    assert distribution.net_r_maximum == pytest.approx(2.0)
    assert distribution.best_net_r == pytest.approx(2.0)
    assert distribution.worst_net_r == pytest.approx(-1.0)
    assert [trade.net_r for trade in distribution.top_trades] == pytest.approx(
        [2.0, 1.5, -0.5, -1.0]
    )
    assert [trade.net_r for trade in distribution.bottom_trades] == pytest.approx(
        [-1.0, -0.5, 1.5, 2.0]
    )
    # 보유시간 = 1h, 1h, 2h, 4.5h → 평균 2.125h · 중앙값 1.5h
    assert distribution.holding_seconds_samples == 4
    assert distribution.holding_seconds_average == pytest.approx(2.125 * 3600.0)
    assert distribution.holding_seconds_median == pytest.approx(1.5 * 3600.0)


def test_top_n_bounds_the_extreme_lists(run_dir: Path) -> None:
    distribution = _report(run_dir, top_n=2).distribution
    assert [trade.net_r for trade in distribution.top_trades] == pytest.approx([2.0, 1.5])
    assert [trade.net_r for trade in distribution.bottom_trades] == pytest.approx([-1.0, -0.5])


def test_exit_symbol_and_strategy_breakdowns(run_dir: Path) -> None:
    report = _report(run_dir)

    assert {cell.label: cell.trades for cell in report.by_exit_family} == {
        EXIT_FAMILY_TAKE_PROFIT: 1,
        EXIT_FAMILY_STOP: 1,
        EXIT_FAMILY_TIME: 1,
        EXIT_FAMILY_SIGNAL: 1,
    }
    assert {cell.label: cell.trades for cell in report.by_symbol} == {
        "BTCUSDT": 2,
        "ETHUSDT": 2,
    }
    # P4 는 주문사실 행이 없다 → 전략 미기록, 심볼은 position_id 에서 복원.
    assert {cell.label: cell.trades for cell in report.by_strategy} == {
        "A": 2,
        "B": 1,
        UNRECORDED: 1,
    }
    assert dict(report.close_reason_counts) == {
        "manage:signal_decay": 1,
        "manage:time_budget_exhausted": 1,
        "protective_stop": 1,
        "take_profit": 1,
    }


def test_exit_family_vocabulary_follows_the_real_producers() -> None:
    """어휘 SSOT = execute/models.py + app/manage_execution.py 가 실제로 쓰는 문자열."""
    assert report_module._exit_family("protective_stop") == EXIT_FAMILY_STOP
    assert report_module._exit_family("take_profit") == EXIT_FAMILY_TAKE_PROFIT
    assert report_module._exit_family("kill_flatten") == EXIT_FAMILY_KILL
    assert report_module._exit_family("manage:scenario_expired") == EXIT_FAMILY_TIME
    assert report_module._exit_family("manage:time_budget_exhausted") == EXIT_FAMILY_TIME
    assert report_module._exit_family("manage:reversal_evidence") == EXIT_FAMILY_SIGNAL
    assert report_module._exit_family("liquidated_by_venue") == EXIT_FAMILY_OTHER
    assert report_module._exit_family(None) == UNRECORDED


# ── 5. 깔때기 ─────────────────────────────────────────────────────────────────────
def test_entry_funnel_counts_only_the_entry_lane(run_dir: Path) -> None:
    funnel = _report(run_dir).funnel

    assert funnel.risk_plane_available is True
    assert funnel.entry_evaluations == 3  # ADD 레인 1건은 제외
    assert (funnel.entry_allowed, funnel.entry_denied, funnel.entry_no_inputs) == (1, 2, 0)
    assert funnel.top_deny_reasons == (("kill_entries_active", 2), ("heat_exhausted", 1))
    assert funnel.entry_fills == 5
    assert funnel.add_fills == 0
    assert funnel.closing_fills == 5
    assert funnel.positions_opened == 5
    assert funnel.positions_closed == 4
    assert funnel.open_positions_at_end == 1
    assert funnel.partially_closed_open_positions == 1


def test_driver_and_report_agree_after_partial_remainder_fully_closes(
    run_dir: Path,
) -> None:
    """A close fill is not a closed position until no remainder stays open."""

    def driver_funnel():
        with sqlite3.connect(run_dir / RUNTIME_DB_FILENAME) as connection:
            fill_rows = connection.execute(
                "SELECT position_id, action FROM shadow_account_fills"
            ).fetchall()
            open_rows = connection.execute(
                "SELECT position_id FROM shadow_account_positions"
            ).fetchall()
        fills = tuple(
            SimpleNamespace(position_id=row[0], action=OrderAction(row[1]))
            for row in fill_rows
        )
        account = SimpleNamespace(
            open_positions=tuple(
                SimpleNamespace(position_id=row[0]) for row in open_rows
            )
        )
        runtime = SimpleNamespace(
            scan_disposition_store=None,
            risk_decision_store=None,
            decision_journal=SimpleNamespace(suppression_counts=lambda _prefix: {}),
        )
        return driver_module._funnel(
            runtime,
            fills=fills,
            ticks=0,
            account=account,
        )

    partial_driver = driver_funnel()
    partial_report = _report(run_dir).funnel
    assert (
        partial_driver.closing_fills,
        partial_driver.positions_closed,
        partial_driver.open_positions_at_end,
    ) == (5, 4, 1)
    assert partial_driver.positions_closed == partial_report.positions_closed

    with sqlite3.connect(run_dir / RUNTIME_DB_FILENAME) as connection:
        _insert_fill(
            connection,
            event_id="p5-final",
            position_id="scenario-5:leg1:BTCUSDT:long",
            action=OrderAction.REDUCE,
            side="long",
            quantity=1.0,
            price=109.0,
            observed_at=_at(17),
            net_pnl=50.0,
            net_r=0.5,
            close_reason="manage:final_target_reached",
        )
        connection.execute(
            "DELETE FROM shadow_account_positions WHERE position_id = ?",
            ("scenario-5:leg1:BTCUSDT:long",),
        )

    closed_driver = driver_funnel()
    closed_report = _report(run_dir).funnel
    assert (
        closed_driver.positions_closed,
        closed_driver.open_positions_at_end,
    ) == (5, 0)
    assert closed_driver.positions_closed == closed_report.positions_closed


# ── 6. 정직성 (없는 것은 미기록, 합성 금지) ───────────────────────────────────────
def test_warnings_label_every_honest_gap(run_dir: Path) -> None:
    codes = {code for code, _ in _report(run_dir).warnings}
    assert "small_sample" in codes
    assert "regime_unrecorded" in codes
    assert "market_direction_unrecorded" in codes
    assert "open_positions_at_end" in codes
    assert "partially_closed_open_positions" in codes
    assert "no_trades" not in codes
    assert "mark_series_unavailable" not in codes
    assert "seed_capital_ledger_mismatch" not in codes
    assert "risk_plane_absent" not in codes


def test_absent_observation_plane_reports_unrecorded_instead_of_synthesizing(
    tmp_path: Path,
) -> None:
    run = _build_run_store(tmp_path / "no-observations", with_observations=False)
    report = _report(run)

    assert {cell.label for cell in report.by_market_direction} == {MARKET_DIRECTION_UNRECORDED}
    # 주문사실 레짐은 관측 평면과 무관하게 남는다(다른 출처).
    assert _cell(report.by_regime, "trend").trades == 1
    assert _cell(report.by_regime, UNRECORDED).trades == 2  # P3(폴백 불가) + P4
    assert "mark_series_unavailable" in {code for code, _ in report.warnings}


def test_absent_risk_plane_is_reported_not_zero_filled(tmp_path: Path) -> None:
    run = _build_run_store(tmp_path / "no-risk", with_risk_plane=False)
    report = _report(run)

    assert report.funnel.risk_plane_available is False
    assert report.funnel.entry_evaluations == 0
    assert report.funnel.top_deny_reasons == ()
    assert "risk_plane_absent" in {code for code, _ in report.warnings}
    # 체결 축은 그대로 살아 있다(판정 평면 부재가 성적표 전체를 죽이지 않는다).
    assert report.overall.trades == 4


def test_seed_mismatch_with_the_ledger_is_surfaced(run_dir: Path) -> None:
    report = build_quant_report(
        run_dir, seed_capital=5_000.0, dataset_meta=DATASET_META, fidelity=FIDELITY
    )
    assert report.capital.seed_matches_ledger is False
    assert report.capital.ledger_seed_equity == pytest.approx(SEED)
    assert "seed_capital_ledger_mismatch" in {code for code, _ in report.warnings}


def test_empty_run_reports_no_trades_without_fabricating_metrics(tmp_path: Path) -> None:
    run = tmp_path / "empty"
    run.mkdir()
    SqliteEffectStore(run / RUNTIME_DB_FILENAME, shadow_seed_equity=SEED)

    report = _report(run)

    assert report.overall.trades == 0
    assert report.overall.win_rate is None
    assert report.overall.profit_factor is None
    assert report.overall.net_r_sum is None
    assert report.distribution.expectancy_r is None
    assert report.capital.final_capital == pytest.approx(SEED)
    assert report.capital.max_drawdown_pct == pytest.approx(0.0)
    assert report.capital.curve == ()
    assert "no_trades" in {code for code, _ in report.warnings}


def test_provenance_is_mandatory(run_dir: Path) -> None:
    with pytest.raises(QuantReportRefused, match="digest"):
        build_quant_report(
            run_dir,
            seed_capital=SEED,
            dataset_meta={"dataset_id": "x"},
            fidelity=FIDELITY,
        )
    with pytest.raises(QuantReportRefused, match="execution"):
        build_quant_report(
            run_dir,
            seed_capital=SEED,
            dataset_meta=DATASET_META,
            fidelity={"candles": "ARCHIVE_EXACT"},
        )


def test_refuses_a_missing_store_or_an_impossible_seed(tmp_path: Path, run_dir: Path) -> None:
    with pytest.raises(QuantReportRefused, match="run directory"):
        _report(tmp_path / "does-not-exist")
    with pytest.raises(QuantReportRefused, match=RUNTIME_DB_FILENAME):
        _report(tmp_path)
    for bad_seed in (0.0, -1.0, float("nan")):
        with pytest.raises(QuantReportRefused, match="seed_capital"):
            build_quant_report(
                run_dir,
                seed_capital=bad_seed,
                dataset_meta=DATASET_META,
                fidelity=FIDELITY,
            )


# ── 7. 재현성 · 인용 · 안전 ───────────────────────────────────────────────────────
def test_same_inputs_produce_byte_identical_json(run_dir: Path) -> None:
    first = _report(run_dir).to_json()
    second = _report(run_dir).to_json()
    assert first == second

    document = json.loads(first)
    # 벽시계 필드가 새어 들어오면 재현성이 깨진다 — 상위 키 전수 확인.
    assert set(document) == {
        "capital",
        "dataset",
        "distribution",
        "acceptance",  # 인수 입력 생산 현황 (S05 — 승격 판정 ≠ 연구 재생)
            "allocation",  # 배분 축 (S07 — 노출 R 곡선·defer census·짝 상태, 정책 A/B 비교면)
        "breakdowns",
        "daily_equity",  # W_d KST 자정 평가자산 경로 (S05 — R4 §4 비교 단위)
        "excursions",  # 여정 평면 요약 (MFE/MAE — 관리 축 채점 입력)
        "fidelity",
        "funnel",
        "overall",
        "report_version",
        "small_sample_minimum",
        "split",  # IS/OOS 홀드아웃 분할 (A6 — 과적합 가드 측정면)
        "system_close_excluded",  # 코호트 위생 표면화 (grok T5 S1, 2026-08-04)
        "trades",
        "warnings",
    }
    assert document["dataset"]["digest"] == DATASET_META["digest"]
    assert document["fidelity"]["execution"] == "MODELED"
    # datetime 인용은 ISO 문자열로 정규화된다(JSON 안전).
    assert document["dataset"]["window_start"] == "2026-07-01T00:00:00+00:00"


def test_report_reads_the_store_read_only(run_dir: Path) -> None:
    """성적표를 만드는 행위가 런 store 를 바꾸면 '같은 런 = 같은 리포트'가 깨진다."""
    # DB 본체와 WAL(=durable 내용) 전량을 대조한다. ``-shm`` 은 WAL 인덱스를 담는 **휘발성
    # 공유메모리 스크래치**라 read-only 리더도 자기 슬롯을 표시하며(실측), 그 파일은 WAL 에서
    # 언제든 재생성된다 — 데이터가 아니므로 대조 대상이 아니다.
    def _durable_bytes() -> dict:
        return {
            path.name: path.read_bytes()
            for path in sorted(run_dir.iterdir())
            if path.is_file() and not path.name.endswith("-shm")
        }

    # 측정의 전제: 런이 정지해 있어야 한다(쓰기 핸들 0 = WAL 체크포인트 완료). 살아 있는 쓰기
    # 핸들이 하나라도 남아 있으면 그 핸들을 닫는 순환 GC 패스가 아래 두 줄 사이에서 본체 DB 를
    # 고쳐 쓰고, 성적표가 결백해도 이 단언이 깨진다 — ``_build_run_store`` docstring 참조.
    assert not [path.name for path in run_dir.iterdir() if path.name.endswith("-wal")], (
        "run store is not quiesced: an open writer would mutate it independently of the report"
    )

    before = _durable_bytes()
    _report(run_dir)
    assert _durable_bytes() == before


def test_non_json_safe_provenance_is_refused_not_stringified(run_dir: Path) -> None:
    with pytest.raises(QuantReportRefused, match="JSON-safe"):
        build_quant_report(
            run_dir,
            seed_capital=SEED,
            dataset_meta={"digest": "d" * 64, "opaque": object()},
            fidelity=FIDELITY,
        )


def test_module_has_no_network_surface() -> None:
    source = Path(report_module.__file__).read_text(encoding="utf-8")
    for banned in ("import socket", "import urllib", "import requests", "http"):
        assert banned not in source, f"report module must stay offline (found {banned!r})"


def test_multi_slice_close_net_r_uses_the_learning_ssot_formula() -> None:
    """grok T5 S1(2026-08-04): 포지션 net-R = sum(exit net_pnl) / sum(exit initial_risk_cash)
    (attribution/calibration 동일식). 구식 sum(per-fill net_r)은 균등 2-슬라이스 청산에서
    정확히 2배(0.2)로 부풀었다 — SSOT 는 0.1 이다."""
    from datetime import datetime, timezone

    from auto_trade.research.replay.report import _trade

    now = datetime(2026, 7, 1, tzinfo=timezone.utc)

    def _fill(action, *, qty, price, net_pnl, net_r, risk, offset):
        return {
            "event_id": f"e{offset}",
            "position_id": "long:BTCUSDT:1",
            "action": action,
            "side": "long",
            "quantity": qty,
            "price": price,
            "realized_pnl": net_pnl if net_pnl is not None else 0.0,
            "fee_quote": 0.0,
            "net_pnl": net_pnl,
            "net_r": net_r,
            "initial_risk_cash": risk,
            "funding_quote": 0.0,
            "close_reason": "protective_stop" if action == "protect" else None,
            "observed_at": now.replace(minute=offset),
            "symbol": "BTCUSDT",
            "strategy_id": "A_pullback_swing",
            "regime": "trend",
            "style": "swing",
        }

    fills = [
        _fill("entry", qty=1.0, price=100.0, net_pnl=None, net_r=None, risk=100.0, offset=0),
        # 균등 2-슬라이스 청산: 슬라이스 리스크 50 씩, 각 net_pnl 5 → fill net_r 0.1 씩
        _fill("reduce", qty=0.5, price=110.0, net_pnl=5.0, net_r=0.1, risk=50.0, offset=1),
        _fill("protect", qty=0.5, price=110.0, net_pnl=5.0, net_r=0.1, risk=50.0, offset=2),
    ]
    closes = fills[1:]

    trade = _trade(
        "long:BTCUSDT:1", fills, closes,
        marks={}, regime_series={}, flat_band_fraction=0.0,
    )
    assert trade.net_pnl == 10.0
    assert trade.net_r == pytest.approx(0.1)  # NOT 0.2


# ── 8. IS/OOS 홀드아웃 분할 (A6 — 과적합 가드) ────────────────────────────────────
def _split(run_dir: Path, meta: dict, **kwargs):
    return build_quant_report(
        run_dir, seed_capital=SEED, dataset_meta=meta, fidelity=FIDELITY, **kwargs
    ).split


def test_split_boundary_is_a_declared_timestamp_derived_only_from_the_window(
    run_dir: Path, tmp_path: Path
) -> None:
    """경계는 창에서만 나온다 — 같은 데이터셋이면 트레이드가 무엇이든 같은 시각이다.

    트레이드 분위수로 잘랐다면 전략을 고칠 때마다 경계가 움직여 두 성적표를 나란히 놓을 수 없다.
    """
    split = _split(run_dir, _SPLIT_META)
    assert split.available is True
    assert split.fraction == pytest.approx(OOS_HOLDOUT_FRACTION)
    assert split.attribution == SPLIT_ATTRIBUTION == "entry_fill_time"
    # 22:00 + 0.8 × 20h = 14:00 (창에서 손계산)
    assert split.boundary_at == datetime(2026, 7, 1, 14, tzinfo=timezone.utc)

    # ① 같은 입력 재계산 = 같은 경계  ② 체결이 0건인 다른 런도 같은 창이면 같은 경계
    assert _split(run_dir, _SPLIT_META).boundary_at == split.boundary_at
    empty = tmp_path / "empty-window"
    empty.mkdir()
    SqliteEffectStore(empty / RUNTIME_DB_FILENAME, shadow_seed_equity=SEED)
    assert _split(empty, _SPLIT_META).boundary_at == split.boundary_at


def test_cohorts_partition_by_entry_fill_time_even_across_the_boundary(
    run_dir: Path,
) -> None:
    """경계를 걸쳐 열려 있던 포지션(P4: 13:30 진입 · 18:00 청산)은 **IS** 다.

    청산 시각으로 배정하면 경계 이전 정보로 내린 결정이 홀드아웃 성적에 섞인다(정보 누수).
    """
    split = _split(run_dir, _SPLIT_META, small_sample_minimum=1)
    in_sample, out_of_sample = split.in_sample, split.out_of_sample

    assert in_sample.performance.trades == 3  # P1 · P2 · P4(경계 걸침)
    assert out_of_sample.performance.trades == 1  # P3(14:00 진입 = 경계 시각 = OOS 첫 순간)
    assert split.unattributed_trades == 0
    # 코호트 합 = 헤드라인 모집단(분할이 다른 모수를 세지 않는다).
    assert (
        in_sample.performance.trades
        + out_of_sample.performance.trades
        + split.unattributed_trades
        == split.full.performance.trades
    )
    assert in_sample.last_close_at == _at(18)  # 청산은 경계 뒤인데도 IS 코호트
    assert out_of_sample.first_entry_at == _at(14)

    # 경제 지표 손계산: IS = +200 −100 +150, OOS = −50
    assert in_sample.performance.net_pnl_sum == pytest.approx(250.0)
    assert in_sample.performance.net_r_average == pytest.approx((2.0 - 1.0 + 1.5) / 3)
    assert out_of_sample.performance.net_pnl_sum == pytest.approx(-50.0)
    assert out_of_sample.performance.net_r_average == pytest.approx(-0.5)
    assert in_sample.performance.win_rate == pytest.approx(2 / 3)
    assert out_of_sample.performance.profit_factor == pytest.approx(0.0)  # 이익 0 / 손실 50
    # ① 비교용 낙폭 = R 공간: IS 는 +2.0 → +1.0(−1R) → +2.5, OOS 는 −0.5 하나.
    assert in_sample.max_drawdown_r == pytest.approx(1.0)
    assert out_of_sample.max_drawdown_r == pytest.approx(0.5)
    # ② 견적 낙폭은 seed 재시작 기준이라 이름이 그렇게 말한다(코호트 간 비교 불가 — 문서 고정).
    assert in_sample.max_drawdown_pct_seed_restarted == pytest.approx(
        100.0 / 10_200.0 * 100.0
    )
    assert out_of_sample.max_drawdown_pct_seed_restarted == pytest.approx(0.5)


def test_full_cohort_is_the_headline_cohort(run_dir: Path) -> None:
    report = build_quant_report(
        run_dir, seed_capital=SEED, dataset_meta=_SPLIT_META, fidelity=FIDELITY
    )
    assert replace(report.split.full.performance, label="all") == report.overall


def test_consistency_labels_the_sign_pair_without_gating(run_dir: Path) -> None:
    """SYSTEM_AUDIT §15 의 '두 독립 구간 일관' 기준의 기계화 — 라벨일 뿐 통과/탈락이 아니다."""
    mixed = _split(run_dir, _SPLIT_META, small_sample_minimum=1).consistency
    assert mixed.label == "is+oos-"
    assert mixed.sign_agreement is False
    assert mixed.both_positive is False
    assert mixed.in_sample_expectancy_r == pytest.approx((2.0 - 1.0 + 1.5) / 3)
    assert mixed.out_of_sample_expectancy_r == pytest.approx(-0.5)

    # 경계를 13:00 으로 옮기면 IS{P1,P2} = +0.5R, OOS{P4,P3} = +0.5R — 두 구간 모두 +.
    both = _split(run_dir, _SPLIT_META_EARLY, small_sample_minimum=1).consistency
    assert both.label == "is+oos+"
    assert (both.sign_agreement, both.both_positive) == (True, True)
    assert both.in_sample_expectancy_r == pytest.approx(0.5)
    assert both.out_of_sample_expectancy_r == pytest.approx(0.5)


def test_insufficient_cohort_sample_is_labelled_not_scored(run_dir: Path) -> None:
    """표본이 최소선 미만이면 부호를 읽지 않는다 — 수는 그대로 싣되 라벨이 경고한다."""
    report = build_quant_report(
        run_dir, seed_capital=SEED, dataset_meta=_SPLIT_META, fidelity=FIDELITY
    )
    consistency = report.split.consistency  # 기본 최소표본 30 > IS 3 / OOS 1
    assert consistency.label == CONSISTENCY_INSUFFICIENT_N
    assert consistency.minimum_cohort_trades == 30
    assert consistency.sign_agreement is None
    assert consistency.both_positive is None
    # 판단 근거가 된 수는 숨기지 않는다.
    assert consistency.out_of_sample_expectancy_r == pytest.approx(-0.5)
    assert "holdout_split_insufficient_n" in {code for code, _ in report.warnings}


def test_an_unquotable_window_refuses_to_invent_a_boundary(run_dir: Path) -> None:
    """창을 모르면 경계를 지어내지 않는다(조용한 폴백 금지) — 사유와 경고로 낸다."""
    no_end = {key: value for key, value in DATASET_META.items() if key != "window_end"}
    report = build_quant_report(
        run_dir, seed_capital=SEED, dataset_meta=no_end, fidelity=FIDELITY
    )
    split = report.split
    assert split.available is False
    assert split.reason == SPLIT_REASON_WINDOW_UNRECORDED
    assert (split.boundary_at, split.in_sample, split.out_of_sample) == (None, None, None)
    assert split.consistency.label == CONSISTENCY_UNAVAILABLE
    assert split.full.performance.trades == 4  # 전체 성적은 그대로 살아 있다
    assert "holdout_split_unavailable" in {code for code, _ in report.warnings}

    backwards = {**DATASET_META, "window_end": DATASET_META["window_start"]}
    assert (
        _split(run_dir, backwards).reason == SPLIT_REASON_WINDOW_NOT_FORWARD
    )


def test_r_space_drawdown_is_scale_free_and_ordered_by_entry(run_dir: Path) -> None:
    """코호트 간 비교 가능한 낙폭은 R 공간 하나다(quant REFUTE F1).

    견적 낙폭은 체결 금액 → 그 시점 복리 자본에 비례하므로 seed 재시작으로도 정규화되지 않는다.
    R 은 진입 시점 리스크로 이미 나뉜 값이라 자본 규모가 10배여도 곡선이 그대로다.
    """
    from auto_trade.research.replay.report import _drawdown_r

    base = _report(run_dir).trades[0]

    def _t(name: str, net_r, hour: int, net_pnl: float):
        return replace(
            base,
            position_id=name,
            net_r=net_r,
            net_pnl=net_pnl,
            opened_at=_at(hour),
            closed_at=_at(hour, 30),
        )

    # R 경로: +1.0(고점 1.0) → −2.0(누적 −1.0 = 낙폭 2.0) → +0.5 → net-R 미기록 1건(제외)
    sequence = [
        _t("a", 1.0, 1, 100.0),
        _t("b", -2.0, 2, -200.0),
        _t("c", 0.5, 3, 50.0),
        _t("d", None, 4, 0.0),
    ]
    # 입력 순서를 뒤집어도 같다 — 정렬은 함수가 진입 시각으로 한다.
    assert _drawdown_r(list(reversed(sequence))) == pytest.approx(2.0)
    # 자본이 10배인 세계(견적 손익만 커진다)에서도 R 낙폭은 불변.
    scaled = [replace(trade, net_pnl=(trade.net_pnl or 0.0) * 10) for trade in sequence]
    assert _drawdown_r(scaled) == pytest.approx(_drawdown_r(sequence))
    assert _drawdown_r([]) == pytest.approx(0.0)


def test_the_sample_gate_counts_recorded_net_r_not_just_closes(run_dir: Path) -> None:
    """45건 중 net-R 5건인 코호트에 '표본 충분' 도장을 찍지 않는다(quant REFUTE F2)."""
    from auto_trade.research.replay.report import _consistency

    split = _split(run_dir, _SPLIT_META, small_sample_minimum=1)
    in_sample, out_of_sample = split.in_sample, split.out_of_sample

    def _sized(cohort, *, trades: int, samples: int):
        return replace(
            cohort,
            performance=replace(cohort.performance, trades=trades, net_r_samples=samples),
        )

    thin = _consistency(
        _sized(in_sample, trades=45, samples=5),
        _sized(out_of_sample, trades=45, samples=45),
        minimum=10,
        learning_state=LEARNING_STATE_FROZEN,
    )
    assert thin.label == CONSISTENCY_INSUFFICIENT_N

    fat = _consistency(
        _sized(in_sample, trades=45, samples=45),
        _sized(out_of_sample, trades=45, samples=45),
        minimum=10,
        learning_state=LEARNING_STATE_FROZEN,
    )
    assert fat.label == "is+oos-"


def test_learning_state_is_probed_from_the_run_store_not_assumed(
    run_dir: Path, tmp_path: Path
) -> None:
    """분할의 전제(OOS 가 파라미터를 만들지 않았다)를 store 로 확인한다(quant REFUTE F3).

    리플레이 드라이버의 틱 목록에는 캘리브레이션 레인이 없어 현재는 항상 frozen 이지만,
    나중에 그 레인이 배선되면 이 라벨이 **스스로** 바뀌어야 한다(문서만으로는 조용히 거짓이 된다).
    """
    frozen = _split(run_dir, _SPLIT_META, small_sample_minimum=1)
    assert frozen.learning_state == LEARNING_STATE_FROZEN
    assert frozen.consistency.label == "is+oos-"

    fitted_dir = _build_run_store(tmp_path / "fitted")
    store = SqliteCalibrationStore(fitted_dir / CALIBRATION_DB_FILENAME)
    connection = sqlite3.connect(fitted_dir / CALIBRATION_DB_FILENAME)
    with connection:
        connection.execute(
            "INSERT INTO calibration_observations (position_id, strategy_id, regime, side, "
            "style, net_r, cost_r, opened_at, observed_at, correlation_cluster, "
            "source_event_ids) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "scenario-1:leg1:BTCUSDT:long", "A", "trend", "long", "swing", 2.0, 0.1,
                _at(10).isoformat(), _at(11).isoformat(), "btc", "[]",
            ),
        )
    connection.close()
    del store

    report = build_quant_report(
        fitted_dir,
        seed_capital=SEED,
        dataset_meta=_SPLIT_META,
        fidelity=FIDELITY,
        small_sample_minimum=1,
    )
    assert report.split.learning_state == LEARNING_STATE_IN_RUN_FITTED
    # 부호 라벨은 붙지 않는다 — 이 런에서 홀드아웃은 파라미터를 만든 구간이다.
    assert report.split.consistency.label == CONSISTENCY_LEARNING_NOT_FROZEN
    assert report.split.consistency.sign_agreement is None
    assert "holdout_learning_not_frozen" in {code for code, _ in report.warnings}


def test_expectancy_unrecorded_is_warned_not_scored(run_dir: Path) -> None:
    """표본은 충분한데 net-R 평균이 비면 0 으로 위장하지 않고 라벨·경고로 낸다(quant REFUTE F5)."""
    from auto_trade.research.replay.report import _consistency, _warnings

    split = _split(run_dir, _SPLIT_META, small_sample_minimum=1)

    def _blank(cohort):
        return replace(
            cohort,
            performance=replace(
                cohort.performance, trades=40, net_r_samples=40, net_r_average=None
            ),
        )

    verdict = _consistency(
        _blank(split.in_sample),
        _blank(split.out_of_sample),
        minimum=10,
        learning_state=LEARNING_STATE_FROZEN,
    )
    assert verdict.label == CONSISTENCY_EXPECTANCY_UNRECORDED
    assert (verdict.sign_agreement, verdict.both_positive) == (None, None)

    report = _report(run_dir)
    codes = {
        code
        for code, _ in _warnings(
            trades=report.trades,
            overall=report.overall,
            capital=report.capital,
            funnel=report.funnel,
            split=replace(split, consistency=verdict),
            marks_available=True,
            risk_available=True,
            minimum=10,
        )
    }
    assert "holdout_split_expectancy_unrecorded" in codes


def test_an_impossible_split_fraction_is_refused(run_dir: Path) -> None:
    for bad in (0.0, 1.0, -0.2, float("nan")):
        with pytest.raises(QuantReportRefused, match="oos_fraction"):
            build_quant_report(
                run_dir,
                seed_capital=SEED,
                dataset_meta=DATASET_META,
                fidelity=FIDELITY,
                oos_fraction=bad,
            )


# ── 8. 여정 평면 (MFE/MAE — 관리 축 채점의 입력) ─────────────────────────────────
#: 손계산 픽스처. mfe_r = [0.4, 1.2, 2.0, 3.4] → 정렬 그대로.
#:   min 0.4 · max 3.4 · mean (0.4+1.2+2.0+3.4)/4 = 1.75
#:   inclusive 4분위(statistics.quantiles n=4 method="inclusive"):
#:     Q1 = 0.4 + 0.75*(1.2-0.4) = 1.0 · median = (1.2+2.0)/2 = 1.6
#:     Q3 = 2.0 + 0.25*(3.4-2.0) = 2.35
#:   1R 이상 도달 = 3/4 = 0.75
_EXCURSION_MFE = (0.4, 1.2, 2.0, 3.4)
_EXCURSION_MAE = (0.9, 0.2, 0.5, 0.1)
_EXCURSION_GIVEBACK = (0.4, 0.3, 1.1, 0.6)
#: 정점 시각은 두 행만 실린다(나머지는 NULL) — 중앙값 분모가 4 가 아니라 2 여야 한다.
_EXCURSION_TIME_TO_PEAK = (60.0, None, 180.0, None)


def _seed_excursions(run_dir: Path, *, rows: int = 4) -> None:
    """런 store 의 학습 평면에 여정 행을 넣는다 (스키마·검증은 프로덕션 store 소유)."""
    store = SqlitePositionExcursionStore(run_dir / LEARNING_DB_FILENAME)
    for index in range(rows):
        store.record(
            PositionExcursion(
                position_id=f"scenario-{index}:leg1:BTCUSDT:long",
                strategy_id="A",
                regime="trend",
                side="long",
                style="scalp",
                correlation_cluster="crypto-majors",
                net_r=0.5,
                mfe_r=_EXCURSION_MFE[index],
                mae_r=_EXCURSION_MAE[index],
                peak_giveback_r=_EXCURSION_GIVEBACK[index],
                time_to_peak_seconds=_EXCURSION_TIME_TO_PEAK[index],
                holding_seconds=3600.0,
                sample_count=12,
                opened_at=_at(10),
                closed_at=_at(11),
                available_at=_at(12),
            )
        )


def test_excursion_census_summarises_the_recorded_journeys(run_dir: Path) -> None:
    """실현 R 만으로는 관리를 채점할 수 없다 — "얼마까지 갔다가 얼마를 반납했나"가 실린다."""
    _seed_excursions(run_dir)
    document = json.loads(_report(run_dir).to_json())["excursions"]

    assert document["available"] is True
    assert document["count"] == 4
    assert document["mfe_r"] == {
        "min": 0.4,
        "p25": 1.0,
        "median": 1.6,
        "p75": 2.35,
        "max": 3.4,
        "mean": 1.75,
    }
    assert document["mae_r"]["min"] == 0.1
    assert document["mae_r"]["max"] == 0.9
    assert document["mae_r"]["median"] == pytest.approx(0.35)
    assert document["peak_giveback_r"]["median"] == pytest.approx(0.5)
    # NULL 인 정점 시각은 분모에서 빠진다(0 초로 위장 금지).
    assert document["time_to_peak_seconds"] == {"median": 120.0, "samples": 2}
    # TP1 좌표는 원장에 없다 — 1R 도달률이라는 **대리 지표**이며 이름과 주석이 그 차이를 말한다.
    assert document["hit_rate_mfe_ge_1r"] == pytest.approx(0.75)
    assert document["hit_rate_note"] == EXCURSION_HIT_RATE_NOTE


def test_an_empty_excursion_plane_is_zero_not_absent(run_dir: Path) -> None:
    """평면은 있는데 행이 0 — 그리고 **왜** 0 인지를 네 번째 상태가 말한다 (S05).

    구판은 여기서 ``{available, count}`` 두 키가 전부였다. 그런데 이 픽스처의 런은 종결
    트레이드를 가지고 있으므로 "되돌림이 0 이었다"가 아니라 "아직 아무도 복기하지 않았다"가
    참이다 — ``pending`` 이 그 크기를, ``pending_reason`` 이 그 이유를 싣는다.
    """
    from auto_trade.research.learn.exit_review import SqliteExitReviewStore

    SqlitePositionExcursionStore(run_dir / LEARNING_DB_FILENAME)
    SqliteExitReviewStore(run_dir / LEARNING_DB_FILENAME)  # 실런처럼 verdict 평면도 존재
    document = json.loads(_report(run_dir).to_json())["excursions"]

    assert document["available"] is True
    assert document["count"] == 0
    # 이 픽스처의 종결 트레이드 전량이 미복기 상태다 — 0 행이 곧 "관리 성적 0" 이 아니다.
    assert document["pending"] == len(json.loads(_report(run_dir).to_json())["trades"])
    assert document["pending"] > 0
    assert "not reviewed yet" in document["pending_reason"]


def test_an_absent_excursion_plane_says_why_instead_of_scoring_zero(run_dir: Path) -> None:
    """평면 자체가 없는 런을 "MFE 0" 으로 채점하면 성적표가 거짓말한다(조용한 폴백 금지)."""
    assert not (run_dir / LEARNING_DB_FILENAME).exists()
    document = json.loads(_report(run_dir).to_json())["excursions"]

    assert document["available"] is False
    assert LEARNING_DB_FILENAME in document["reason"]
    assert "count" not in document
    # 평면이 없어도 pending 은 말한다 — 종결은 종결이고, 복기가 없다는 사실이 곧 크기다.
    assert document["pending"] > 0


def test_an_excursion_table_absent_from_the_plane_is_reported_not_swallowed(
    run_dir: Path,
) -> None:
    """학습 DB 는 있는데 여정 테이블이 없는 세대의 런 — 사유와 함께 available=False."""
    connection = sqlite3.connect(run_dir / LEARNING_DB_FILENAME)
    with connection:
        connection.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
    connection.close()

    document = json.loads(_report(run_dir).to_json())["excursions"]
    assert document["available"] is False
    assert "position_excursions" in document["reason"]


# ── 8. W_d 일별 평가자산 · 승격 평가 분리 (S05 · R4 §4) ───────────────────────────
def _fill(
    *,
    event_id: str,
    position_id: str,
    action: str,
    side: str,
    quantity: float,
    price: float,
    observed_at: datetime,
    realized_pnl: float = 0.0,
    fee_quote: float = 0.0,
    symbol: str = "BTCUSDT",
    available_at: datetime | None = None,
) -> dict:
    """``report._read_fills`` 가 만드는 것과 같은 모양의 정규화된 체결 하나.

    ``available_at`` 을 안 주면 관측시각과 같다(= 그 순간 바로 원장에 실린 체결).
    """
    return {
        "event_id": event_id,
        "position_id": position_id,
        "action": action,
        "side": side,
        "quantity": quantity,
        "price": price,
        "realized_pnl": realized_pnl,
        "fee_quote": fee_quote,
        "net_pnl": None,
        "net_r": None,
        "initial_risk_cash": 100.0,
        "funding_quote": 0.0,
        "close_reason": None,
        "observed_at": observed_at,
        "available_at": observed_at if available_at is None else available_at,
        "symbol": symbol,
        "strategy_id": "A5_htf_day_pullback",
        "regime": "trend",
        "style": "day",
    }


def _marks(*points: tuple) -> dict:
    """심볼 → (관측시각, 마크, **수집시각**) 평행 배열 (``report._read_observations`` 계약).

    항목은 ``(symbol, observed_at, mark)`` 또는 ``(symbol, observed_at, mark, captured_at)``.
    수집시각을 안 주면 관측시각과 같다(= 그 순간 바로 손에 들어온 행).
    """
    series: dict = {}
    for point in points:
        symbol, at, mark = point[0], point[1], point[2]
        captured = point[3] if len(point) > 3 else at
        times, values, stamps = series.setdefault(symbol.upper(), ([], [], []))
        times.append(at.timestamp())
        values.append(mark)
        stamps.append(captured.timestamp())
    return series


@pytest.mark.parametrize("amount", [1e-7, -1e-7, 0.0])
def test_daily_log_return_json_preserves_producer_precision(amount) -> None:
    start = datetime(2026, 6, 1, 15, tzinfo=timezone.utc)
    at = start + timedelta(hours=12)
    curve = report_module.reconstruct_daily_equity(
        fills=[], marks={}, seed_equity=10_000.0,
        settlements=[report_module.FundingSettlement("p", at, at, at, amount)],
        window_start=start - timedelta(milliseconds=1), window_end=start + timedelta(days=1),
    )
    point = curve.days[0]
    document = json.loads(json.dumps(curve.as_document(), allow_nan=False))
    assert document["days"][0]["log_return"].hex() == point.log_return.hex()
    assert point.log_return == math.log((10_000.0 + amount) / 10_000.0)
    # Financial display precision remains the existing contract.
    assert document["days"][0]["funding"] == round(amount, 10)


@pytest.mark.parametrize("zone", [timezone.utc, timezone(timedelta(hours=9))])
@pytest.mark.parametrize("start_us", [-1000, -1, 0, 1, 1000])
@pytest.mark.parametrize("end_us", [-1000, -1, 0, 1, 1000])
def test_midnight_instants_obey_exact_microsecond_window(zone, start_us, end_us):
    first = datetime(2026, 9, 2, 15, tzinfo=timezone.utc)
    last = first + timedelta(days=7)
    start = (first + timedelta(microseconds=start_us)).astimezone(zone)
    end = (last + timedelta(microseconds=end_us)).astimezone(zone)
    expected = tuple(first + timedelta(days=i) for i in range(8)
                     if start <= first + timedelta(days=i) <= end)
    actual = report_module._kst_midnights(start, end)
    assert actual == expected
    assert all(start <= instant <= end for instant in actual)
    # A zero-duration window includes a midnight only at that exact instant.
    assert report_module._kst_midnights(start, start) == ((first,) if start_us == 0 else ())


@pytest.mark.parametrize("zone", [timezone.utc, timezone(timedelta(hours=9))])
@pytest.mark.parametrize("pnl", [-100.0, 0.0, 100.0])
def test_exact_seven_day_window_includes_first_day_pnl_and_idle_days(zone, pnl):
    start = datetime(2026, 9, 2, 15, tzinfo=timezone.utc).astimezone(zone)
    end = start + timedelta(days=7)
    fills = [] if pnl == 0 else [
        _fill(event_id=action, position_id="p", action=action, side="long",
              quantity=1.0, price=100.0, observed_at=start + timedelta(hours=hour),
              realized_pnl=value)
        for action, hour, value in [("entry", 1, 0.0), ("reduce", 2, pnl)]
    ]
    curve = report_module.reconstruct_daily_equity(
        fills=fills, settlements=(), marks={}, seed_equity=10_000.0,
        window_start=start, window_end=end,
    )
    assert curve.baseline_equity == 10_000.0
    assert [point.day for point in curve.days] == [f"2026-09-{i:02d}" for i in range(3, 10)]
    expected = math.log((10_000.0 + pnl) / 10_000.0)
    assert curve.days[0].log_return == expected
    assert sum(point.log_return for point in curve.days) == expected
    assert all(point.log_return == 0.0 for point in curve.days[1:])
    assert curve.as_document()["no_trade_days"] == (7 if pnl == 0 else 6)
    assert json.loads(json.dumps(curve.as_document()))["days"][0]["log_return"] == expected


@pytest.mark.parametrize("before_us", [1, 1000])
@pytest.mark.parametrize("plane", ["fee", "funding"])
def test_end_before_midnight_excludes_future_day_and_its_economics(before_us, plane):
    midnight = datetime(2026, 9, 9, 15, tzinfo=timezone.utc)
    start = midnight - timedelta(days=2, hours=1)
    end = midnight - timedelta(microseconds=before_us)
    fills = [] if plane == "funding" else [
        _fill(event_id=action, position_id="p", action=action, side="long",
              quantity=1.0, price=100.0, observed_at=midnight,
              fee_quote=100.0 if action == "entry" else 0.0)
        for action in ("entry", "reduce")
    ]
    settlements = [] if plane == "fee" else [
        report_module.FundingSettlement("p", midnight, midnight, midnight, -25.0)
    ]
    curve = report_module.reconstruct_daily_equity(
        fills=fills, settlements=settlements, marks={}, seed_equity=10_000.0,
        window_start=start, window_end=end,
    )
    assert len(curve.days) == 1
    assert curve.days[0].at == midnight - timedelta(days=1)
    assert curve.days[0].equity == 10_000.0
    assert all(point.at <= end for point in curve.days)
    inclusive = report_module.reconstruct_daily_equity(
        fills=fills, settlements=settlements, marks={}, seed_equity=10_000.0,
        window_start=start, window_end=midnight,
    )
    assert len(inclusive.days) == 2
    assert inclusive.days[-1].equity == (9900.0 if plane == "fee" else 9975.0)


def test_partial_first_day_still_uses_first_inside_midnight_baseline():
    midnight = datetime(2026, 9, 2, 15, tzinfo=timezone.utc)
    at = midnight + timedelta(hours=1)
    curve = report_module.reconstruct_daily_equity(
        fills=(), settlements=[report_module.FundingSettlement("p", at, at, at, -100.0)],
        marks={}, seed_equity=10_000.0, window_start=midnight + timedelta(microseconds=1),
        window_end=midnight + timedelta(days=3),
    )
    assert curve.baseline_equity == 9900.0
    assert [point.day for point in curve.days] == ["2026-09-04", "2026-09-05"]
    assert all(point.log_return == 0.0 for point in curve.days)


def test_daily_equity_matches_the_hand_computed_marked_identity() -> None:
    """손계산 대조 — W_d = cash + funding + unrealized, KST 자정마다.

    픽스처(모든 기대값을 손으로 계산한다). 창 = 06-10 00:00 UTC(=09:00 KST) ~ 06-13 00:00 UTC,
    그 안의 KST 자정 = 06-10 15:00 · 06-11 15:00 · 06-12 15:00 UTC 셋:

    * seed = 10,000.
    * 06-10 06:00 UTC: BTC 1.0 을 100.0 에 진입, 수수료 1.0 → cash = 10,000 − 1 = 9,999.
    * **첫 자정(06-10 15:00 UTC)은 행이 아니라 기준선이다** — 그 자정으로 끝나는 06-10 은
      창이 09:00 KST 에 시작해 15 시간짜리 토막이고 완전한 달력일이 아니다. 그 시점 마크
      110.0 → unrealized +10.0 → **W_0(기준선) = 9,999 + 0 + 10 = 10,009.0**.
    * 06-11 03:00 UTC: 펀딩 정산 −2.0.
    * 06-11 06:00 UTC: 1.0 을 120.0 에 청산 → realized +20.0, 수수료 1.2
      → cash = 9,999 + 20 − 1.2 = 10,017.8, 열린 포지션 0 → unrealized = 0.
    * **첫 행 = 06-11**(06-10 15:00 ~ 06-11 15:00 UTC = 완전한 KST 하루).
      → **W_1 = 10,017.8 + (−2.0) + 0 = 10,015.8**, ℓ_1 = ln(10,015.8 / 10,009).
    * 06-12 는 체결도 정산도 없다 — 그래도 달력일이므로 행이 있고 자산은 그대로다.
      → **W_2 = 10,015.8**, ℓ_2 = ln(1) = 0.
    """
    seed = 10_000.0
    fills = [
        _fill(
            event_id="e1",
            position_id="p1",
            action="entry",
            side="long",
            quantity=1.0,
            price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc),
            fee_quote=1.0,
        ),
        _fill(
            event_id="e2",
            position_id="p1",
            action="reduce",
            side="long",
            quantity=1.0,
            price=120.0,
            observed_at=datetime(2026, 6, 11, 6, tzinfo=timezone.utc),
            realized_pnl=20.0,
            fee_quote=1.2,
        ),
    ]
    settlements = [
        report_module.FundingSettlement(
            position_id="p1",
            settlement_at=datetime(2026, 6, 11, 3, tzinfo=timezone.utc),
            observed_at=datetime(2026, 6, 11, 3, tzinfo=timezone.utc),
            available_at=datetime(2026, 6, 11, 3, tzinfo=timezone.utc),
            amount=-2.0,
        )
    ]
    marks = _marks(
        ("BTCUSDT", datetime(2026, 6, 10, 14, tzinfo=timezone.utc), 110.0),
        ("BTCUSDT", datetime(2026, 6, 11, 14, tzinfo=timezone.utc), 130.0),
    )

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=settlements,
        marks=marks,
        seed_equity=seed,
        window_start=datetime(2026, 6, 10, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 13, tzinfo=timezone.utc),
    )

    assert curve.available is True
    days = curve.days
    # 앞 토막(06-10)은 완전한 달력일이 아니므로 행이 아니다 — 기준선만 만든다.
    assert [day.day for day in days] == ["2026-06-11", "2026-06-12"]
    assert [day.at.isoformat() for day in days] == [
        "2026-06-11T15:00:00+00:00",
        "2026-06-12T15:00:00+00:00",
    ]
    assert curve.baseline_equity == pytest.approx(10_009.0)

    assert days[0].cash == pytest.approx(10_017.8)
    assert days[0].funding == pytest.approx(-2.0)
    assert days[0].unrealized == pytest.approx(0.0)
    assert days[0].equity == pytest.approx(10_015.8)
    # 첫 ℓ_d 의 분모는 seed 가 아니라 **전일 자정 자산**이다.
    assert days[0].log_return == pytest.approx(math.log(10_015.8 / 10_009.0))
    assert days[0].traded is True

    # 무거래일도 달력에서 빠지지 않는다 — 자산은 그대로이고 로그수익은 정확히 0 이다.
    assert days[1].traded is False
    assert days[1].equity == pytest.approx(10_015.8)
    assert days[1].log_return == pytest.approx(0.0)
    assert curve.as_document()["no_trade_days"] == 1
    assert curve.as_document()["baseline_equity"] == pytest.approx(10_009.0)


def test_a_midnight_without_a_mark_for_an_open_position_is_missing_not_zero() -> None:
    """자정에 열린 포지션의 마크가 없으면 그 날은 **결측**이다 (0 채움·마지막 값 끌기 금지)."""
    fills = [
        _fill(
            event_id="e1",
            position_id="p1",
            action="entry",
            side="long",
            quantity=1.0,
            price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc),
            fee_quote=1.0,
        )
    ]

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=(),
        marks={},  # 관측 평면이 비어 있다
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, tzinfo=timezone.utc),
        # 자정 3개 = 완전한 달력일 2개(06-11 · 06-12). 앞 토막 06-10 은 기준선 자리다.
        window_end=datetime(2026, 6, 13, tzinfo=timezone.utc),
    )

    assert curve.available is True
    day = curve.days[0]
    assert day.equity is None
    assert day.unrealized is None
    assert day.log_return is None
    assert "BTCUSDT" in day.reason
    # 결측은 사슬을 끊는다 — 다음 날의 ℓ_d 를 결측 자산과 비교하지 않는다.
    assert curve.days[1].log_return is None
    document = curve.as_document()
    assert document["missing_days"] == 2
    assert document["terminal_day"] is None
    # 기준선 자정도 마크가 없어 결측이다 — 없는 것을 seed 로 메우지 않는다.
    assert curve.baseline_equity is None


def test_a_bankrupt_account_is_a_terminal_row_not_a_finite_return() -> None:
    """계좌 0 이하 = log 0 = −∞ — 유한 페널티로 바꾸지 않고 terminal 로 남긴다 (R4 §4)."""
    fills = [
        _fill(
            event_id="e1",
            position_id="p1",
            action="entry",
            side="long",
            quantity=1.0,
            price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc),
        ),
        _fill(
            event_id="e2",
            position_id="p1",
            action="reduce",
            side="long",
            quantity=1.0,
            price=1.0,
            observed_at=datetime(2026, 6, 10, 12, tzinfo=timezone.utc),
            realized_pnl=-1_000.0,
        ),
    ]

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=(),
        marks={},
        seed_equity=900.0,  # 실현 −1,000 → cash = −100
        # 자정 3개(06-09·06-10·06-11 15:00 UTC) → 기준선 + 완전한 달력일 2개.
        window_start=datetime(2026, 6, 9, 12, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 12, tzinfo=timezone.utc),
    )

    assert curve.baseline_equity == pytest.approx(900.0)  # 체결 전이라 seed 그대로
    first, second = curve.days
    assert first.equity == pytest.approx(-100.0)
    assert first.terminal == report_module.DAILY_EQUITY_TERMINAL_BANKRUPT
    assert first.log_return is None
    # 파산 이후의 날도 사라지지 않는다 — 계속 terminal 로 달력에 남는다.
    assert second.terminal == report_module.DAILY_EQUITY_TERMINAL_BANKRUPT
    assert second.equity is None
    assert curve.as_document()["terminal_day"] == "2026-06-10"


def test_a_window_without_a_full_kst_day_says_so_instead_of_inventing_one() -> None:
    curve = report_module.reconstruct_daily_equity(
        fills=(),
        settlements=(),
        marks={},
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, 16, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 11, 2, tzinfo=timezone.utc),
    )
    assert curve.available is False
    assert "full KST calendar day" in curve.reason
    assert curve.days == ()


def test_a_window_with_a_single_midnight_carries_no_complete_calendar_day() -> None:
    """자정 직전 1분짜리 창도 하루가 아니다 — 자정이 **둘** 있어야 하루가 닫힌다.

    구판은 창 안의 자정 개수만 셌으므로 이 창(자정 하나)이 완전일 1행이 되고, 그 행의 ℓ_d 는
    전일 자정이 아니라 seed 대비였다(2026-09-08 검수 S1 #7). 1 분짜리 창이 하루로 계상되면
    ``calendar_days`` 가 창 길이와 무관하게 부풀고 그 위에 인수 판정이 선다.
    """
    curve = report_module.reconstruct_daily_equity(
        fills=(),
        settlements=(),
        marks={},
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, 14, 59, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 10, 15, 1, tzinfo=timezone.utc),
    )
    assert curve.available is False
    assert "full KST calendar day" in curve.reason
    assert curve.days == ()
    assert curve.baseline_equity is None


def test_a_mark_captured_after_the_midnight_is_not_in_that_midnights_equity() -> None:
    """자정 뒤에 **수집된** 마크는 그 자정의 W_d 에 들어가지 않는다 (S0 — PIT).

    관측 원장의 PIT 계약은 두 시계다: ``observed_at ≤ until AND captured_at ≤ until``
    (``infra/observation_snapshots.py:406-408``). 구판 리포트는 ``captured_at`` 을 버리고
    관측시각만 봤으므로, 자정 10 초 뒤에 도착한 백필 행이 자정 평가자산에 섞였다.

    픽스처: seed 10,000, BTC 1.0 @ 100.0 보유(수수료 0).
    * 06-10 14:59:50 UTC 관측 · **06-10 15:00:10 UTC 수집** 의 마크 150.0 — 자정에 아직 없다.
    * 06-10 14:00 UTC 관측·수집의 마크 110.0 — 자정에 손에 있던 마지막 값.
    → W_0(기준선) = 10,000 + 1.0×(110−100) = **10,010.0** (150 을 썼다면 10,050 이 된다).
    """
    fills = [
        _fill(
            event_id="e1",
            position_id="p1",
            action="entry",
            side="long",
            quantity=1.0,
            price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc),
            fee_quote=0.0,
        )
    ]
    marks = _marks(
        ("BTCUSDT", datetime(2026, 6, 10, 14, tzinfo=timezone.utc), 110.0),
        (
            "BTCUSDT",
            datetime(2026, 6, 10, 14, 59, 50, tzinfo=timezone.utc),
            150.0,
            datetime(2026, 6, 10, 15, 0, 10, tzinfo=timezone.utc),
        ),
        # 다음 자정에는 그 백필 행이 이미 손에 있다.
        ("BTCUSDT", datetime(2026, 6, 11, 14, tzinfo=timezone.utc), 120.0),
    )

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=(),
        marks=marks,
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 12, tzinfo=timezone.utc),
    )

    assert curve.baseline_equity == pytest.approx(10_010.0)
    assert curve.baseline_equity != pytest.approx(10_050.0)
    # 다음 자정은 그 시점에 손에 있던 마지막 마크(120.0)를 쓴다 — 행이 사라지지는 않는다.
    assert curve.days[0].unrealized == pytest.approx(20.0)


def _closed_trade(position_id: str, symbol: str, opened, closed, net_r: float):
    """`_acceptance_readiness` 가 읽는 축(심볼·구간·net_r)만 채운 종결 트레이드."""
    return report_module.TradeRecord(
        position_id=position_id,
        symbol=symbol,
        side="long",
        strategy_id="A_pullback_swing",
        regime="trend",
        regime_source="order_fact",
        opened_at=opened,
        closed_at=closed,
        holding_seconds=(closed - opened).total_seconds(),
        quantity=1.0,
        entry_price=100.0,
        exit_price=101.0,
        net_pnl=net_r,
        net_r=net_r,
        fees_quote=0.0,
        funding_quote=0.0,
        close_reason="take_profit",
        exit_family="take_profit",
        market_return=None,
        market_direction=report_module.MARKET_DIRECTION_UNRECORDED,
        economics_complete=True,
    )


def _equity_curve(*values: float) -> "report_module.DailyEquityCurve":
    """자산 값 열 → 완전일 곡선 (첫 값 = 기준선, 나머지가 행)."""
    baseline, *rest = values
    days = []
    previous = baseline
    for index, equity in enumerate(rest):
        days.append(
            report_module.DailyEquityPoint(
                day=f"2026-06-{10 + index:02d}",
                at=datetime(2026, 6, 11 + index, 15, tzinfo=timezone.utc),
                equity=equity,
                cash=equity,
                funding=0.0,
                unrealized=0.0,
                log_return=math.log(equity / previous),
                traded=True,
            )
        )
        previous = equity
    return report_module.DailyEquityCurve(
        available=True, days=tuple(days), baseline_equity=baseline
    )


def test_a_first_day_loss_is_a_drawdown_not_a_new_peak() -> None:
    """낙폭 경로의 시작 고점은 **기준선**이다 — 첫날 −10% 가 0 으로 보고되면 안 된다.

    구판은 ``peak = -inf`` 로 시작해 첫 행이 무조건 신고점이 됐다(2026-09-08 검수 S2 #9).
    기준선 10,000 → 첫날 9,000 이면 낙폭은 정확히 0.1 이고 그 상태가 1 일 이어진다.
    """
    curve = _equity_curve(10_000.0, 9_000.0)

    readiness = report_module._acceptance_readiness(daily_equity=curve, trades=())

    assert readiness.produced["max_drawdown_fraction"] == pytest.approx(0.1)
    assert readiness.produced["max_drawdown_duration_days"] == 1


def test_the_daily_tail_is_reported_in_its_own_unit_not_as_an_r_threshold_input() -> None:
    """일 로그수익 꼬리는 **R 임계와 비교되지 않는다** (2026-09-08 검수 S1 #3).

    ``maximum_expected_shortfall_r`` = 2.0 의 단위는 R 인데 이 리포트가 재는 것은 일 로그수익의
    꼬리다 — 그 둘을 같은 게이트에 넣으면 어떤 값이든 통과하는 상시-통과 게이트가 된다. 그래서
    R 칸은 미생산이고, 잰 값은 단위를 이름에 박아 ``observed`` 로 나간다.

    산식 대조: 20 일 수익 중 최악 5% = 1 일 → 그 하루의 값 그대로. 손실만 골라 tail 로 나누는
    구판과 달리 **정렬한 하위 5% 의 평균**이다.
    """
    equities = [10_000.0]
    # 19 일 +0.1%, 1 일 −5%: 최악 5%(=1일) 평균 = ln(0.95).
    for _ in range(19):
        equities.append(equities[-1] * 1.001)
    equities.append(equities[-1] * 0.95)
    curve = _equity_curve(*equities)

    readiness = report_module._acceptance_readiness(daily_equity=curve, trades=())

    assert "expected_shortfall_r" not in readiness.produced
    assert "expected_shortfall_r" in readiness.unproduced
    assert "metric_not_produced:expected_shortfall_r" in readiness.reasons
    assert readiness.observed[
        report_module.OBSERVED_DAILY_TAIL_FIELD
    ] == pytest.approx(math.log(0.95))
    assert readiness.as_document()["observed"][
        report_module.OBSERVED_DAILY_TAIL_FIELD
    ] == pytest.approx(math.log(0.95), abs=1e-9)


def test_concurrent_positions_in_one_correlation_cluster_are_not_three_samples() -> None:
    """유효표본의 군집 축은 **상관 클러스터**다 (심볼이 아니다 — 2026-09-08 검수 S2 #9).

    같은 시각에 열려 같은 충격을 맞는 세 심볼을 심볼 축으로 세면 n_eff = 3 이 되어 인수 판정이
    실제보다 강한 증거를 주장한다. 라이브 조립의 맵(``app/bootstrap.correlation_clusters_for``)
    은 현재 전 심볼을 ``crypto-majors`` 하나에 넣으므로, 완전히 겹치는 셋의 정직한 값은 1 이다.
    """
    opened = datetime(2026, 6, 10, 6, tzinfo=timezone.utc)
    closed = datetime(2026, 6, 10, 12, tzinfo=timezone.utc)
    trades = [
        _closed_trade("p1", "BTCUSDT", opened, closed, 1.0),
        _closed_trade("p2", "ETHUSDT", opened, closed, -0.5),
        _closed_trade("p3", "SOLUSDT", opened, closed, 0.25),
    ]

    readiness = report_module._acceptance_readiness(
        daily_equity=report_module.DailyEquityCurve(available=False, reason="none"),
        trades=trades,
    )

    assert readiness.produced["n_eff"] == pytest.approx(1.0)


def test_the_report_never_prints_an_acceptance_verdict_it_cannot_support(
    run_dir: Path,
) -> None:
    """승격 평가 분리 (S05): 생산 못 한 입력에 임의 통과값을 넣지 않는다."""
    document = json.loads(_report(run_dir).to_json())["acceptance"]

    assert document["mode"] == report_module.ACCEPTANCE_MODE_RESEARCH
    assert document["disposition"] == "inconclusive"
    # 생산자가 없는 축은 이름 그대로 사유가 된다 — 통과도 탈락도 아니다.
    for field_name in report_module.ACCEPTANCE_UNPRODUCED_FIELDS:
        assert field_name in document["unproduced"]
        assert f"metric_not_produced:{field_name}" in document["reasons"]
        assert field_name not in document["produced"]
    # DSR/PBO/fill-rate 자리에 숫자가 들어가 있으면 그 자체가 위반이다.
    assert "dsr_probability" not in document["produced"]
    assert "reported_fill_rate" not in document["produced"]
    # 실제로 만든 것은 만들었다고 말한다(빈 보고가 아니다).
    assert "n_eff" in document["produced"]
    assert document["produced"]["n_eff"] >= 0
    assert document["spec_version"] == "stage-one-v1"


def test_funding_recognised_after_a_backdated_close_never_reaches_the_equity_path() -> None:
    """소급 청산 뒤에 **인식된** 정산은 W_d 의 funding 에 들어가지 않는다 (검수 S2 #9).

    라이브 원장은 청산이 과거 봉으로 소급되면 그 뒤 인식된 정산을 ``funding_pnl`` 에서 빼낸다
    (``infra/effect_store.py:9337-9406``) — 그 포지션은 실제로 그 정산을 들고 있지 않았다.
    ``shadow_funding_settlements`` 행은 감사 증거로 **남으므로**, 오프라인이 그 행을 그대로
    더하면 W_d 의 funding 이 리듀서의 값보다 크다.

    픽스처: seed 10,000. p1 을 06-10 06:00 에 열고 **06-10 08:00 로 소급 청산**(realized 0,
    수수료 0). 정산 두 건 모두 06-10 09:00 경계지만 인식 시각이 다르다 — 07:00 인식분(−1.0)은
    보유 중이었고, 10:00 인식분(−5.0)은 청산 뒤다.
    → W_d 의 funding = **−1.0**(−6.0 이 아니다).
    """
    fills = [
        _fill(
            event_id="e1", position_id="p1", action="entry", side="long",
            quantity=1.0, price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc), fee_quote=0.0,
        ),
        _fill(
            event_id="e2", position_id="p1", action="reduce", side="long",
            quantity=1.0, price=100.0,
            observed_at=datetime(2026, 6, 10, 8, tzinfo=timezone.utc),
            realized_pnl=0.0, fee_quote=0.0,
        ),
    ]
    settlements = [
        report_module.FundingSettlement(
            position_id="p1",
            settlement_at=datetime(2026, 6, 10, 9, tzinfo=timezone.utc),
            observed_at=datetime(2026, 6, 10, 7, tzinfo=timezone.utc),
            available_at=datetime(2026, 6, 10, 9, tzinfo=timezone.utc),
            amount=-1.0,
        ),
        report_module.FundingSettlement(
            position_id="p1",
            settlement_at=datetime(2026, 6, 10, 9, tzinfo=timezone.utc),
            observed_at=datetime(2026, 6, 10, 10, tzinfo=timezone.utc),
            available_at=datetime(2026, 6, 10, 10, tzinfo=timezone.utc),
            amount=-5.0,
        ),
    ]

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=settlements,
        marks={},
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 12, tzinfo=timezone.utc),
    )

    assert curve.baseline_equity == pytest.approx(9_999.0)  # 10,000 − 1.0
    assert curve.days[0].funding == pytest.approx(-1.0)


def test_a_funding_settlement_known_only_after_midnight_stays_out_of_that_equity() -> None:
    """정산 시각이 자정 이전이어도 **원장이 그것을 알기 전**이면 그 자정 자산에 없다 (R2 S0).

    라이브의 정산 계약은 두 시계를 다 본다(``infra/effect_store.py:6503`` —
    ``settlement_at <= now AND available_at <= now``). 오프라인 W_d 가 정산 시각만 보면 UTC
    17:00 에 원장에 실린 +500 이 UTC 15:00(KST 자정) 자산에 미리 유입돼 그 날의 ℓ_d 가 미래를
    먹는다(2026-09-08 R2 검수 S0 재현: 10,000 → 10,500).

    픽스처: seed 10,000 · 06-10 06:00 UTC 에 BTC 1.0 을 100.0 에 진입(수수료 0, 마크 100.0
    고정이라 미실현 0, 포지션은 창 끝까지 열려 있다) · 정산 +500 은 06-11 08:00 에 정산됐지만
    원장 가용 시각은 06-11 17:00.
    → 06-11 15:00 자정(days[0]) 자산 = **10,000**(그 자정엔 아직 모른다) ·
      06-12 15:00 자정(days[1]) 자산 = 10,500.
    """
    fills = [
        _fill(
            event_id="e1", position_id="p1", action="entry", side="long",
            quantity=1.0, price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc), fee_quote=0.0,
        ),
    ]
    settlements = [
        report_module.FundingSettlement(
            position_id="p1",
            settlement_at=datetime(2026, 6, 11, 8, tzinfo=timezone.utc),
            observed_at=datetime(2026, 6, 11, 8, tzinfo=timezone.utc),
            available_at=datetime(2026, 6, 11, 17, tzinfo=timezone.utc),
            amount=500.0,
        )
    ]
    marks = _marks(("BTCUSDT", datetime(2026, 6, 10, 0, tzinfo=timezone.utc), 100.0))

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=settlements,
        marks=marks,
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 13, tzinfo=timezone.utc),
    )

    assert [day.day for day in curve.days] == ["2026-06-11", "2026-06-12"]
    assert curve.days[0].funding == pytest.approx(0.0)
    assert curve.days[0].equity == pytest.approx(10_000.0)
    assert curve.days[1].funding == pytest.approx(500.0)
    assert curve.days[1].equity == pytest.approx(10_500.0)


def test_a_fill_the_ledger_learned_after_midnight_stays_out_of_that_cash() -> None:
    """체결 행도 같은 두 시계 계약을 쓴다 — 원장이 알기 전의 체결은 그 자정 현금이 아니다.

    ``shadow_account_fills`` 는 관측시각과 별개로 ``available_at`` 을 싣는다
    (``infra/effect_store.py:9513``). 그것을 버리면 자정 뒤에 원장에 들어온 청산의 실현손익이
    자정 자산에 미리 잡힌다 — 펀딩 정산과 같은 종류의 미래 섭취다(R2 검수 S0 동류).

    픽스처: seed 10,000 · 06-10 06:00 에 1.0 을 100.0 에 진입 · 06-11 08:00 에 전량 청산해
    실현 +300(수수료 0)이지만 그 체결의 원장 가용 시각은 06-11 17:00 · 마크 100.0 고정.
    → 06-11 15:00 자정(days[0]) = 10,000(포지션이 아직 열린 것으로 보인다) ·
      06-12 15:00 자정(days[1]) = 10,300.
    """
    fills = [
        _fill(
            event_id="e1", position_id="p1", action="entry", side="long",
            quantity=1.0, price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc), fee_quote=0.0,
        ),
        _fill(
            event_id="e2", position_id="p1", action="reduce", side="long",
            quantity=1.0, price=130.0,
            observed_at=datetime(2026, 6, 11, 8, tzinfo=timezone.utc),
            realized_pnl=300.0, fee_quote=0.0,
            available_at=datetime(2026, 6, 11, 17, tzinfo=timezone.utc),
        ),
    ]
    marks = _marks(("BTCUSDT", datetime(2026, 6, 10, 0, tzinfo=timezone.utc), 100.0))

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=(),
        marks=marks,
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 13, tzinfo=timezone.utc),
    )

    assert [day.day for day in curve.days] == ["2026-06-11", "2026-06-12"]
    assert curve.days[0].cash == pytest.approx(10_000.0)
    assert curve.days[0].equity == pytest.approx(10_000.0)
    assert curve.days[1].cash == pytest.approx(10_300.0)
    assert curve.days[1].equity == pytest.approx(10_300.0)


def test_a_backdated_close_the_ledger_learns_after_midnight_cannot_erase_that_days_funding() -> None:
    """소급 청산의 funding 역보정도 **그 자정에 보이는 체결로만** 판정한다 (R3 검수 S0).

    역보정 자체는 옳다(``_funding_accrued``) — 그러나 그 판정의 입력인 "포지션이 언제 0 이
    됐나"를 **전체** 체결로 만들면, 자정 **뒤에** 원장이 알게 된 소급 청산이 자정 **전** 자산에
    소급 적용된다: 그 자정엔 아직 열려 있던 포지션의 펀딩 손실이 그 자정 W_d 에서 사라진다.
    체결·정산 두 평면이 ``available_at`` 을 지키는데 그 사이의 파생값 하나가 미래를 먹는 경로다
    (Codex R3 재현: 9,500 → 10,000).

    픽스처: seed 10,000 · 06-10 06:00 에 BTC 1.0 을 100.0 에 진입(수수료 0, 마크 100.0 고정이라
    미실현 0) · 펀딩 −500 은 06-11 08:00 에 정산·인식·가용(= 그 자정에 이미 원장의 사실) ·
    청산 체결은 06-11 07:00 로 **소급**됐고(펀딩 인식보다 앞) 원장 가용 시각은 06-11 17:00.
    → 06-11 15:00 자정(days[0]) = **9,500** — 그 자정엔 청산을 모르므로 펀딩이 accrue 돼 있다 ·
      06-12 15:00 자정(days[1]) = 10,000 — 청산이 원장에 실린 뒤 역보정이 반영된다.
    """
    fills = [
        _fill(
            event_id="e1", position_id="p1", action="entry", side="long",
            quantity=1.0, price=100.0,
            observed_at=datetime(2026, 6, 10, 6, tzinfo=timezone.utc), fee_quote=0.0,
        ),
        _fill(
            event_id="e2", position_id="p1", action="reduce", side="long",
            quantity=1.0, price=100.0,
            observed_at=datetime(2026, 6, 11, 7, tzinfo=timezone.utc),
            realized_pnl=0.0, fee_quote=0.0,
            available_at=datetime(2026, 6, 11, 17, tzinfo=timezone.utc),
        ),
    ]
    settlements = [
        report_module.FundingSettlement(
            position_id="p1",
            settlement_at=datetime(2026, 6, 11, 8, tzinfo=timezone.utc),
            observed_at=datetime(2026, 6, 11, 8, tzinfo=timezone.utc),
            available_at=datetime(2026, 6, 11, 8, tzinfo=timezone.utc),
            amount=-500.0,
        )
    ]
    marks = _marks(("BTCUSDT", datetime(2026, 6, 10, 0, tzinfo=timezone.utc), 100.0))

    curve = report_module.reconstruct_daily_equity(
        fills=fills,
        settlements=settlements,
        marks=marks,
        seed_equity=10_000.0,
        window_start=datetime(2026, 6, 10, tzinfo=timezone.utc),
        window_end=datetime(2026, 6, 13, tzinfo=timezone.utc),
    )

    assert [day.day for day in curve.days] == ["2026-06-11", "2026-06-12"]
    assert curve.days[0].funding == pytest.approx(-500.0)
    assert curve.days[0].equity == pytest.approx(9_500.0)
    assert curve.days[1].funding == pytest.approx(0.0)
    assert curve.days[1].equity == pytest.approx(10_000.0)


def test_the_allocation_census_labels_cash_as_cash_not_as_r(run_dir) -> None:
    """S07 배분 축의 **단위 라벨** 계약.

    노출 곡선은 트레이드별 ``initial_risk_cash`` 를 원장 항등식(``net_r = net_pnl /
    initial_risk_cash``)으로 역산해 세운다 — 그것은 **quote 현금**이지 R 이 아니다. 리포트는 그
    시점의 R 분모(자본 x style_base_r)를 싣지 않으므로 R 로 환산할 수 없고, 현금을 ``_r`` 로
    부르면 두 정책을 다른 자로 비교하게 만드는 거짓 라벨이 된다(구현 중 실제로 한 번 그렇게
    나왔고 A/B 실측에서 잡혔다). 무차원 비교 축은 시드 자본 대비 비율이다.
    """
    census = _report(run_dir).as_document()["allocation"]
    assert census["available"] in (True, False)
    for cash_key in ("peak_gross_risk_cash", "peak_long_risk_cash", "peak_short_risk_cash"):
        assert cash_key in census, cash_key
    assert "peak_gross_fraction_of_seed" in census
    # R 라벨이 되살아나지 않는다.
    for retired in ("peak_gross_r", "peak_long_r", "peak_short_r"):
        assert retired not in census, retired
    for point in census["exposure_curve"]:
        assert set(point) == {
            "at", "long_risk_cash", "short_risk_cash", "gross_risk_cash", "open_positions"
        }
    # 부재는 빈 census 가 아니라 사유로 말한다(§3-O②).
    if not census["available"]:
        assert census["unavailable_reason"]
