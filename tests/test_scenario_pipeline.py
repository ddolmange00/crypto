import logging
import types

from trade.strategy.scenario.pipeline import (
    ScenarioFireContext,
    ScenarioFireOrderResult,
    ScenarioFirePrecheckResult,
    build_scenario_fire_callback,
    build_scenario_fire_callback_if_enabled,
    build_scenario_watcher_maps,
    evaluate_scenario_fire_prechecks,
    execute_scenario_fire_order,
    handle_scenario_fire_post_fill,
    build_news_entry_gate,
    run_scenario_runtime_pass,
    run_scenario_watcher_pass,
)


def test_news_entry_gate_returns_reason_when_blocked():
    gate = build_news_entry_gate(lambda signal_like, now_ts: (True, "macro_event"), logging.getLogger(__name__))

    assert gate({"symbol": "BTCUSDT"}, 100.0) == "macro_event"


def test_news_entry_gate_returns_none_when_allowed():
    gate = build_news_entry_gate(lambda signal_like, now_ts: (False, ""), logging.getLogger(__name__))

    assert gate({"symbol": "BTCUSDT"}, 100.0) is None


def test_news_entry_gate_fail_closed_on_evaluator_error():
    def _boom(signal_like, now_ts):
        raise RuntimeError("news feed down")

    gate = build_news_entry_gate(_boom, logging.getLogger(__name__))

    assert gate({"symbol": "BTCUSDT"}, 100.0) == "news_gate_error"


def test_scenario_fire_context_resolves_snapshots():
    btc = types.SimpleNamespace(symbol="BTCUSDT")
    eth = types.SimpleNamespace(symbol="ETHUSDT")
    ctx = ScenarioFireContext(snapshots={"BTCUSDT": btc, "ETHUSDT": eth})

    assert ctx.snapshot_for("ETHUSDT") is eth
    assert ctx.btc_snapshot() is btc
    assert ctx.snapshot_for("SOLUSDT") is None


def test_build_scenario_watcher_maps_extracts_marks_and_snapshots():
    btc = types.SimpleNamespace(symbol="BTCUSDT", mark_price=100.0)
    missing_mark = types.SimpleNamespace(symbol="ETHUSDT", mark_price=None)
    zero_mark = types.SimpleNamespace(symbol="SOLUSDT", mark_price=0.0)

    marks, snaps = build_scenario_watcher_maps([btc, missing_mark, zero_mark, object()])

    assert marks == {"BTCUSDT": 100.0}
    assert snaps == {"BTCUSDT": btc, "ETHUSDT": missing_mark, "SOLUSDT": zero_mark}


def test_run_scenario_watcher_pass_wires_eval_and_logs_summary():
    calls = {}
    logger_calls = []
    fire_fn = object()
    gate_fn = object()
    btc = types.SimpleNamespace(symbol="BTCUSDT", mark_price=100.0)

    def _evaluate(mark_fn, *, fire_fn=None, snapshot_fn=None, entry_gate_fn=None):
        calls["mark"] = mark_fn("BTCUSDT")
        calls["missing_mark"] = mark_fn("ETHUSDT")
        calls["snapshot"] = snapshot_fn("BTCUSDT")
        calls["missing_snapshot"] = snapshot_fn("ETHUSDT")
        calls["fire_fn"] = fire_fn
        calls["entry_gate_fn"] = entry_gate_fn
        return [{"to": "ENTER_1"}, {"to": "MANAGE"}, {"to": "ABORT"}]

    logger = types.SimpleNamespace(info=lambda msg, *args: logger_calls.append((msg, args)))

    count = run_scenario_watcher_pass(
        {"BTCUSDT": 100.0},
        {"BTCUSDT": btc},
        fire_fn=fire_fn,
        entry_gate_fn=gate_fn,
        logger=logger,
        evaluate_pass_fn=_evaluate,
    )

    assert count == 3
    assert calls == {
        "mark": 100.0,
        "missing_mark": None,
        "snapshot": btc,
        "missing_snapshot": None,
        "fire_fn": fire_fn,
        "entry_gate_fn": gate_fn,
    }
    assert logger_calls[0][1] == (3, 1, 1, 1)


def test_run_scenario_runtime_pass_builds_context_hooks_and_runs_watcher():
    calls = {}
    btc = types.SimpleNamespace(symbol="BTCUSDT", mark_price=100.0)
    settings = types.SimpleNamespace(mode="binance_virtual")
    logger = types.SimpleNamespace(info=lambda *args: None)
    risk_context_cls = object()

    def _build_fire(ctx, risk_cls, log):
        calls["fire_ctx"] = ctx
        calls["risk_cls"] = risk_cls
        calls["fire_logger"] = log
        return "fire-callback"

    def _build_gate(evaluator, log, *, now_fn=None):
        calls["evaluator"] = evaluator
        calls["gate_logger"] = log
        calls["now_fn"] = now_fn
        return "entry-gate"

    def _run(marks, snaps, *, fire_fn=None, entry_gate_fn=None, logger=None):
        calls["marks"] = marks
        calls["snaps"] = snaps
        calls["fire_fn"] = fire_fn
        calls["entry_gate_fn"] = entry_gate_fn
        calls["runner_logger"] = logger
        return 4

    count = run_scenario_runtime_pass(
        [btc],
        settings=settings,
        bias="bias",
        session="session",
        executor="executor",
        broker="broker",
        risk_engine="risk",
        trade_logger="trade_logger",
        position_store="position_store",
        notifier="notifier",
        mark_price_builder="mark_builder",
        position_state_upsert="upsert",
        execution_count_increment="increment",
        risk_context_cls=risk_context_cls,
        evaluate_news_entry_gate="news-evaluator",
        logger=logger,
        now_fn="now-fn",
        build_fire_callback_fn=_build_fire,
        build_entry_gate_fn=_build_gate,
        run_watcher_fn=_run,
    )

    assert count == 4
    assert calls["marks"] == {"BTCUSDT": 100.0}
    assert calls["snaps"] == {"BTCUSDT": btc}
    assert calls["fire_fn"] == "fire-callback"
    assert calls["entry_gate_fn"] == "entry-gate"
    assert calls["risk_cls"] is risk_context_cls
    assert calls["evaluator"] == "news-evaluator"
    assert calls["now_fn"] == "now-fn"
    assert calls["fire_ctx"].settings is settings
    assert calls["fire_ctx"].bias == "bias"
    assert calls["fire_ctx"].session == "session"
    assert calls["fire_ctx"].executor == "executor"
    assert calls["fire_ctx"].position_state_upsert == "upsert"


def test_scenario_fire_context_builds_risk_context():
    class _Broker:
        cash_balance = 123.0
        positions = {"BTCUSDT": object()}

    class _Risk:
        def get_risk_context_update(self):
            return {"daily_pnl": -1.5, "consecutive_losses": 2}

    class _RiskContext:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    def _marks(broker, base_marks):
        assert broker is _Broker
        return {"BTCUSDT": 100.0, **base_marks}

    ctx = ScenarioFireContext(
        broker=_Broker,
        risk_engine=_Risk(),
        mark_price_builder=_marks,
    )

    risk_ctx = ctx.build_risk_context(_RiskContext, "ETHUSDT", 2040.0)

    assert risk_ctx.kwargs == {
        "equity": 123.0,
        "open_positions": {"BTCUSDT": _Broker.positions["BTCUSDT"]},
        "mark_prices": {"BTCUSDT": 100.0, "ETHUSDT": 2040.0},
        "daily_pnl": -1.5,
        "consecutive_losses": 2,
    }


def test_scenario_fire_context_kelly_history_fail_soft():
    class _TradeLogger:
        def get_pnl_r_history_by_signal(self, engine_name, limit=200, *, trade_style=None):
            assert engine_name == "ZoneScenario"
            assert limit == 200
            return [0.5, -0.2]

    ok_ctx = ScenarioFireContext(trade_logger=_TradeLogger())
    assert ok_ctx.kelly_history_for("ZoneScenario") == [0.5, -0.2]

    class _BrokenTradeLogger:
        def get_pnl_r_history_by_signal(self, engine_name, limit=200, *, trade_style=None):
            raise RuntimeError("ledger busy")

    broken_ctx = ScenarioFireContext(trade_logger=_BrokenTradeLogger())
    assert broken_ctx.kelly_history_for("ZoneScenario", logger=logging.getLogger(__name__)) is None


def test_scenario_fire_context_post_fill_helpers():
    calls = []

    class _Notifier:
        def send_entry_alert(self, signal, report, *, mode="", position=None):
            calls.append(("alert", signal.symbol, mode, position))

    broker = types.SimpleNamespace(positions={"ETHUSDT": "position"})
    signal = types.SimpleNamespace(symbol="ETHUSDT")
    report = types.SimpleNamespace(status="filled")

    ctx = ScenarioFireContext(
        broker=broker,
        settings=types.SimpleNamespace(mode="binance_virtual"),
        position_store="store",
        notifier=_Notifier(),
        position_state_upsert=lambda **kwargs: calls.append(("upsert", kwargs)),
    )

    ctx.upsert_position_state(signal)
    ctx.send_entry_alert(signal, report)

    assert calls[0] == (
        "upsert",
        {"position_store": "store", "broker": broker, "signal": signal},
    )
    assert calls[1] == ("alert", "ETHUSDT", "binance_virtual", "position")


def _sig(symbol="ETHUSDT", side="long"):
    return types.SimpleNamespace(symbol=symbol, side=side)


def test_scenario_fire_precheck_skips_when_snapshot_missing():
    result = evaluate_scenario_fire_prechecks(
        ScenarioFireContext(snapshots={}),
        {"symbol": "ETHUSDT"},
        "leg1",
        100.0,
        _sig(),
        logging.getLogger(__name__),
    )

    assert result.status == "skipped"
    assert result.snapshot is None


def test_scenario_fire_precheck_fire_coords_skip_journals():
    events = []
    snap = types.SimpleNamespace(symbol="ETHUSDT")
    result = evaluate_scenario_fire_prechecks(
        ScenarioFireContext(snapshots={"ETHUSDT": snap}),
        {"scenario_id": "s1", "decision_id": "d1", "enter1": 99.0, "tp": 110.0},
        "leg1",
        100.0,
        _sig(),
        logging.getLogger(__name__),
        refresh_fire_coords_fn=lambda rec, mark, snapshot: (None, "tp_room_blocked"),
        journal_event_fn=events.append,
    )

    assert result.status == "skipped"
    assert result.snapshot is snap
    assert events[0]["event"] == "fire_coords_skip"
    assert events[0]["reason"] == "tp_room_blocked"


def test_scenario_fire_precheck_thesis_veto_blocks_and_journals():
    events = []
    snap = types.SimpleNamespace(symbol="ETHUSDT")
    thesis = types.SimpleNamespace(
        is_valid=False,
        regime_verdict_fire="neutral",
        sl=95.0,
        tp=[110.0],
        rr=2.0,
    )
    result = evaluate_scenario_fire_prechecks(
        ScenarioFireContext(snapshots={"ETHUSDT": snap}),
        {"scenario_id": "s1", "decision_id": "d1"},
        "leg1",
        100.0,
        _sig(),
        logging.getLogger(__name__),
        refresh_fire_coords_fn=lambda rec, mark, snapshot: (None, None),
        build_thesis_fn=lambda rec, leg, mark, snapshot=None: (thesis, ["bad_rr"]),
        journal_event_fn=events.append,
    )

    assert result.status == "blocked"
    assert events[0]["event"] == "thesis_veto"
    assert events[0]["disqualifiers"] == ["bad_rr"]


def test_scenario_fire_precheck_zone_aux_block_blocks():
    snap = types.SimpleNamespace(symbol="ETHUSDT")
    result = evaluate_scenario_fire_prechecks(
        ScenarioFireContext(snapshots={"ETHUSDT": snap}),
        {"scenario_id": "s1", "decision_id": "d1"},
        "leg1",
        100.0,
        _sig(),
        logging.getLogger(__name__),
        refresh_fire_coords_fn=lambda rec, mark, snapshot: (None, None),
        build_thesis_fn=lambda rec, leg, mark, snapshot=None: (types.SimpleNamespace(is_valid=True), []),
        evaluate_zone_aux_gates_fn=lambda sig, snapshot, btc_snapshot: {
            "block": True,
            "block_reason": "adx_weak",
        },
    )

    assert result.status == "blocked"


def test_scenario_fire_precheck_zone_aux_error_fail_closed():
    def _boom(sig, snapshot, btc_snapshot):
        raise RuntimeError("aux gate unavailable")

    snap = types.SimpleNamespace(symbol="ETHUSDT")
    result = evaluate_scenario_fire_prechecks(
        ScenarioFireContext(snapshots={"ETHUSDT": snap}),
        {"scenario_id": "s1", "decision_id": "d1"},
        "leg1",
        100.0,
        _sig(),
        logging.getLogger(__name__),
        refresh_fire_coords_fn=lambda rec, mark, snapshot: (None, None),
        build_thesis_fn=lambda rec, leg, mark, snapshot=None: (types.SimpleNamespace(is_valid=True), []),
        evaluate_zone_aux_gates_fn=_boom,
    )

    assert result.status == "blocked"


def test_execute_scenario_fire_order_skips_without_executor_or_broker():
    signal = types.SimpleNamespace(symbol="ETHUSDT", engine_name="ZoneScenario")
    snapshot = types.SimpleNamespace(symbol="ETHUSDT")
    result = execute_scenario_fire_order(
        ScenarioFireContext(executor=None, broker=None),
        signal,
        snapshot,
        "leg1",
        100.0,
        object,
        logging.getLogger(__name__),
    )

    assert result.status == "skipped"
    assert result.report is None


def test_execute_scenario_fire_order_calls_executor_with_risk_context_and_kelly():
    calls = []

    class _Executor:
        def execute_signal(self, signal, risk_context, *, bias=None, session=None, snapshot=None, pnl_r_history=None, score_penalty=0.0):
            calls.append((signal, risk_context, bias, session, snapshot, pnl_r_history))
            return types.SimpleNamespace(status="filled")

    class _Broker:
        cash_balance = 500.0
        positions = {}

    class _Risk:
        def get_risk_context_update(self):
            return {"daily_pnl": 3.0, "consecutive_losses": 1}

    class _RiskContext:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class _TradeLogger:
        def get_pnl_r_history_by_signal(self, engine_name, limit=200, *, trade_style=None):
            return [1.0]

    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long", engine_name="ZoneScenario")
    snapshot = types.SimpleNamespace(symbol="ETHUSDT")
    ctx = ScenarioFireContext(
        executor=_Executor(),
        broker=_Broker(),
        risk_engine=_Risk(),
        trade_logger=_TradeLogger(),
        bias="bias",
        session="session",
        mark_price_builder=lambda broker, base: {"ETHUSDT": base["ETHUSDT"]},
    )

    result = execute_scenario_fire_order(
        ctx,
        signal,
        snapshot,
        "leg1",
        100.0,
        _RiskContext,
        logging.getLogger(__name__),
    )

    assert result.status == "filled"
    assert result.report.status == "filled"
    called_signal, risk_ctx, bias, session, called_snapshot, pnl_r_history = calls[0]
    assert called_signal is signal
    assert risk_ctx.kwargs["equity"] == 500.0
    assert risk_ctx.kwargs["mark_prices"] == {"ETHUSDT": 100.0}
    assert bias == "bias"
    assert session == "session"
    assert called_snapshot is snapshot
    assert pnl_r_history == [1.0]


def test_handle_scenario_fire_post_fill_runs_bookkeeping_then_alert():
    calls = []

    class _Notifier:
        def send_entry_alert(self, signal, report, *, mode="", position=None):
            calls.append(("alert", signal.symbol, mode, position))

    broker = types.SimpleNamespace(positions={"ETHUSDT": "position"})
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")
    report = types.SimpleNamespace(status="filled")
    ctx = ScenarioFireContext(
        broker=broker,
        settings=types.SimpleNamespace(mode="binance_virtual"),
        notifier=_Notifier(),
        position_store="store",
        position_state_upsert=lambda **kwargs: calls.append(("upsert", kwargs)),
        execution_count_increment=lambda: calls.append(("increment",)),
    )

    handled = handle_scenario_fire_post_fill(
        ctx,
        signal,
        report,
        logging.getLogger(__name__),
        check_freq_kill_fn=lambda symbol, action: calls.append(("freq", symbol, action)),
    )

    assert handled is True
    assert calls[0] == ("freq", "ETHUSDT", "BUY")
    assert calls[1] == ("increment",)
    assert calls[2] == (
        "upsert",
        {"position_store": "store", "broker": broker, "signal": signal},
    )
    assert calls[3] == ("alert", "ETHUSDT", "binance_virtual", "position")


def test_handle_scenario_fire_post_fill_skips_non_filled_report():
    calls = []
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")
    report = types.SimpleNamespace(status="blocked")
    ctx = ScenarioFireContext(execution_count_increment=lambda: calls.append("increment"))

    handled = handle_scenario_fire_post_fill(
        ctx,
        signal,
        report,
        logging.getLogger(__name__),
        check_freq_kill_fn=lambda symbol, action: calls.append("freq"),
    )

    assert handled is False
    assert calls == []


def test_handle_scenario_fire_post_fill_still_alerts_if_bookkeeping_fails():
    calls = []

    class _Notifier:
        def send_entry_alert(self, signal, report, *, mode="", position=None):
            calls.append(("alert", signal.symbol))

    def _boom(symbol, action):
        raise RuntimeError("freq guard busy")

    signal = types.SimpleNamespace(symbol="ETHUSDT", side="short")
    report = types.SimpleNamespace(status="partially_filled")
    ctx = ScenarioFireContext(notifier=_Notifier())

    handled = handle_scenario_fire_post_fill(
        ctx,
        signal,
        report,
        logging.getLogger(__name__),
        check_freq_kill_fn=_boom,
    )

    assert handled is True
    assert calls == [("alert", "ETHUSDT")]


def test_build_scenario_fire_callback_runs_pipeline_in_order():
    calls = []
    ctx = ScenarioFireContext()
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")
    snapshot = types.SimpleNamespace(symbol="ETHUSDT")
    report = types.SimpleNamespace(status="filled")

    callback = build_scenario_fire_callback(
        ctx,
        object,
        logging.getLogger(__name__),
        build_scenario_signal_fn=lambda rec, leg, mark: calls.append("build") or signal,
        precheck_fn=lambda fire_ctx, rec, leg, mark, sig, logger: (
            calls.append("precheck") or ScenarioFirePrecheckResult("ready", snapshot)
        ),
        execute_order_fn=lambda fire_ctx, sig, snap, leg, mark, risk_context_cls, logger, score_penalty=0.0: (
            calls.append("execute") or ScenarioFireOrderResult("filled", report)
        ),
        post_fill_fn=lambda fire_ctx, sig, rep, logger: calls.append("postfill"),
    )

    assert callback({"symbol": "ETHUSDT"}, "leg1", 100.0) == "filled"
    assert calls == ["build", "precheck", "execute", "postfill"]


def test_build_scenario_fire_callback_routes_precheck_block_through_entry_runner():
    calls = []
    ctx = ScenarioFireContext()
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")

    def _runner(runner_ctx, *, stages):
        calls.append(("runner", runner_ctx is ctx, len(list(stages))))
        for stage in stages:
            result = stage(runner_ctx)
            if result is not None:
                return result
        return None

    callback = build_scenario_fire_callback(
        ctx,
        object,
        logging.getLogger(__name__),
        build_scenario_signal_fn=lambda rec, leg, mark: calls.append("build") or signal,
        precheck_fn=lambda fire_ctx, rec, leg, mark, sig, logger: (
            calls.append("precheck") or ScenarioFirePrecheckResult("blocked", None)
        ),
        execute_order_fn=lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("execute should not run after precheck block")
        ),
        entry_stage_runner=_runner,
    )

    assert callback({"symbol": "ETHUSDT"}, "leg1", 100.0) == "blocked"
    assert calls == ["build", ("runner", True, 1), "precheck"]


def test_build_scenario_fire_callback_preserves_ready_precheck_snapshot_through_entry_runner():
    calls = []
    ctx = ScenarioFireContext()
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")
    snapshot = types.SimpleNamespace(symbol="ETHUSDT")
    report = types.SimpleNamespace(status="filled")

    def _runner(runner_ctx, *, stages):
        calls.append(("runner", runner_ctx is ctx))
        result = None
        for stage in stages:
            result = stage(runner_ctx)
            if result is not None:
                return result
        return result

    callback = build_scenario_fire_callback(
        ctx,
        object,
        logging.getLogger(__name__),
        build_scenario_signal_fn=lambda rec, leg, mark: calls.append("build") or signal,
        precheck_fn=lambda fire_ctx, rec, leg, mark, sig, logger: (
            calls.append("precheck") or ScenarioFirePrecheckResult("ready", snapshot)
        ),
        execute_order_fn=lambda fire_ctx, sig, snap, leg, mark, risk_context_cls, logger, score_penalty=0.0: (
            calls.append(("execute", snap is snapshot)) or ScenarioFireOrderResult("filled", report)
        ),
        post_fill_fn=lambda fire_ctx, sig, rep, logger: calls.append("postfill"),
        entry_stage_runner=_runner,
    )

    assert callback({"symbol": "ETHUSDT"}, "leg1", 100.0) == "filled"
    assert calls == ["build", ("runner", True), "precheck", ("execute", True), "postfill"]


def test_execute_scenario_fire_order_prefers_entry_plan_entrypoint():
    calls = []
    signal = types.SimpleNamespace(
        symbol="ETHUSDT",
        side="long",
        engine_name="ZoneScenario",
        entry_plan=types.SimpleNamespace(symbol="ETHUSDT"),
    )
    report = types.SimpleNamespace(status="filled")

    class Executor:
        def execute_entry_plan(self, plan, risk_context, **kwargs):
            calls.append(("plan", plan is signal.entry_plan, kwargs.get("snapshot") is snapshot))
            return report

        def execute_signal(self, *args, **kwargs):
            raise AssertionError("execute_signal must not run when entry_plan is present")

    snapshot = types.SimpleNamespace(symbol="ETHUSDT")
    broker = types.SimpleNamespace(cash_balance=10000.0, positions={})
    ctx = ScenarioFireContext(
        executor=Executor(),
        broker=broker,
        risk_engine=None,
    )

    result = execute_scenario_fire_order(
        ctx,
        signal,
        snapshot,
        "leg1",
        100.0,
        risk_context_cls=lambda **kwargs: types.SimpleNamespace(**kwargs),
        logger=logging.getLogger(__name__),
    )

    assert result.status == "filled"
    assert result.report is report
    assert calls == [("plan", True, True)]


def test_build_scenario_fire_callback_skips_when_signal_missing():
    calls = []
    callback = build_scenario_fire_callback(
        ScenarioFireContext(),
        object,
        logging.getLogger(__name__),
        build_scenario_signal_fn=lambda rec, leg, mark: None,
        precheck_fn=lambda *args, **kwargs: calls.append("precheck"),
    )

    assert callback({"symbol": "ETHUSDT"}, "leg1", 100.0) == "skipped"
    assert calls == []


def test_build_scenario_fire_callback_catches_errors():
    def _boom(rec, leg, mark):
        raise RuntimeError("build failed")

    callback = build_scenario_fire_callback(
        ScenarioFireContext(),
        object,
        logging.getLogger(__name__),
        build_scenario_signal_fn=_boom,
    )

    assert callback({"symbol": "ETHUSDT"}, "leg1", 100.0) == "error"


def test_build_scenario_fire_callback_if_enabled_returns_none_when_execute_disabled():
    callback = build_scenario_fire_callback_if_enabled(
        ScenarioFireContext(),
        object,
        logging.getLogger(__name__),
        execute_enabled_fn=lambda: False,
    )

    assert callback is None


def test_build_scenario_fire_callback_if_enabled_builds_when_execute_enabled():
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")
    callback = build_scenario_fire_callback_if_enabled(
        ScenarioFireContext(),
        object,
        logging.getLogger(__name__),
        execute_enabled_fn=lambda: True,
        build_scenario_signal_fn=lambda rec, leg, mark: signal,
        precheck_fn=lambda fire_ctx, rec, leg, mark, sig, logger: ScenarioFirePrecheckResult("ready", object()),
        execute_order_fn=lambda fire_ctx, sig, snap, leg, mark, risk_context_cls, logger, score_penalty=0.0: ScenarioFireOrderResult("blocked", object()),
        post_fill_fn=lambda fire_ctx, sig, rep, logger: None,
    )

    assert callback is not None
    assert callback({"symbol": "ETHUSDT"}, "leg1", 100.0) == "blocked"


def test_scenario_fire_precheck_carries_score_penalty_on_ready():
    """[S4b seam] zone_aux block=False + score_penalty>0 → precheck status='ready' + result.score_penalty 캐리.
    deep-review cov-precheck-penalty-carry: line 280 score_penalty kwarg 회귀(default 0.0)를 잡는 가드."""
    snap = types.SimpleNamespace(symbol="ETHUSDT")
    result = evaluate_scenario_fire_prechecks(
        ScenarioFireContext(snapshots={"ETHUSDT": snap}),
        {"scenario_id": "s1", "decision_id": "d1"},
        "leg1",
        100.0,
        _sig(),
        logging.getLogger(__name__),
        refresh_fire_coords_fn=lambda rec, mark, snapshot: (None, None),
        build_thesis_fn=lambda rec, leg, mark, snapshot=None: (types.SimpleNamespace(is_valid=True), []),
        evaluate_zone_aux_gates_fn=lambda sig, snapshot, btc_snapshot: {
            "block": False,
            "observe": [],
            "score_penalty": 20.0,
            "penalty_breakdown": [{"gate": "adx", "points": 20.0, "reason": "adx_weak"}],
        },
    )
    assert result.status == "ready"
    assert result.score_penalty == 20.0


def test_scenario_fire_callback_forwards_score_penalty_to_execute_order():
    """[S4b seam] callback 이 precheck.score_penalty 를 execute_order 로 포워딩.
    deep-review cov-fire-callback-penalty-forward: line 461 getattr 회귀를 잡는 가드."""
    captured = {}
    ctx = ScenarioFireContext(snapshots={"ETHUSDT": types.SimpleNamespace(symbol="ETHUSDT")})
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")
    snap = types.SimpleNamespace(symbol="ETHUSDT")
    report = types.SimpleNamespace(status="filled")
    callback = build_scenario_fire_callback(
        ctx,
        object,
        logging.getLogger(__name__),
        build_scenario_signal_fn=lambda rec, leg, mark: signal,
        precheck_fn=lambda *a, **k: ScenarioFirePrecheckResult("ready", snap, score_penalty=17.0),
        execute_order_fn=lambda fire_ctx, sig, sn, leg, mark, rc, lg, score_penalty=0.0: (
            captured.update(pen=score_penalty) or ScenarioFireOrderResult("filled", report)
        ),
        post_fill_fn=lambda *a, **k: None,
    )
    assert callback({"symbol": "ETHUSDT"}, "leg1", 100.0) == "filled"
    assert captured["pen"] == 17.0


def test_scenario_fire_precheck_sums_thesis_and_zone_aux_penalty():
    """[S4c] thesis soft penalty + zone_aux penalty 합산 → precheck.score_penalty (단일 차감원)."""
    snap = types.SimpleNamespace(symbol="ETHUSDT")
    valid_thesis = types.SimpleNamespace(is_valid=True, score_penalty=10.0,
                                         soft_disqualifiers=["approach_panic"])
    result = evaluate_scenario_fire_prechecks(
        ScenarioFireContext(snapshots={"ETHUSDT": snap}),
        {"scenario_id": "s1", "decision_id": "d1"},
        "leg1",
        100.0,
        _sig(),
        logging.getLogger(__name__),
        refresh_fire_coords_fn=lambda rec, mark, snapshot: (None, None),
        build_thesis_fn=lambda rec, leg, mark, snapshot=None: (valid_thesis, ["approach_panic"]),
        evaluate_zone_aux_gates_fn=lambda sig, snapshot, btc_snapshot: {
            "block": False, "observe": [], "score_penalty": 10.0,
            "penalty_breakdown": [{"gate": "adx", "points": 10.0, "reason": "adx_weak"}],
        },
    )
    assert result.status == "ready"
    assert result.score_penalty == 20.0   # thesis 10 + zone_aux 10


# ── S3 (전략층 §5.5-4): fire-time 소유권 fresh 재판정 ─────────────────────────────
class _S3Phase:
    """TrendPhaseState favored-props 계약 최소 미러."""
    def __init__(self, phase, bias):
        self.phase = phase
        self.phase_bias = bias

    @property
    def short_favored(self):
        return self.phase_bias <= -0.3

    @property
    def long_favored(self):
        return self.phase_bias >= 0.3


def _s3_fire_harness(monkeypatch, snapshot, captured, journal):
    import trade.strategy.scenario.zone_scenario as zs
    import trade.strategy.scenario.queue as sq
    monkeypatch.setattr(zs, "refresh_fire_coords", lambda rec, mark, snap: ({}, None))
    monkeypatch.setattr(sq, "journal_event", journal.append)
    signal = types.SimpleNamespace(symbol="ETHUSDT", side="long")
    report = types.SimpleNamespace(status="filled")
    return build_scenario_fire_callback(
        ScenarioFireContext(snapshots={"ETHUSDT": snapshot}),
        object,
        logging.getLogger(__name__),
        build_scenario_signal_fn=lambda rec, leg, mark: captured.append(rec) or signal,
        precheck_fn=lambda *a, **k: ScenarioFirePrecheckResult("ready", snapshot),
        execute_order_fn=lambda *a, **k: ScenarioFireOrderResult("filled", report),
        post_fill_fn=lambda *a, **k: None,
    )


def test_fire_time_reresolve_demotes_counter_phase_to_r(monkeypatch):
    """⭐ 역국면 dip 차단 경로: 큐 체류 중 국면이 뒤집힌 전략A 시나리오 → fire 직전 R-fire 강등
    (신호 생존 — 차단 아닌 scout 귀속) + journal strategy_reresolve."""
    captured, journal = [], []
    snap = types.SimpleNamespace(
        symbol="ETHUSDT",
        trend_phase=_S3Phase("markdown_early", -0.7),  # 하락초입(숏우호) — long dip 역국면
        regime="neutral", vol_state="normal",
    )
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
           "scenario_id": "s1", "decision_id": "d1",
           "strategy_id": "A_pullback_swing", "fire_mode": "E"}
    assert callback(rec, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "R_research"
    assert captured[0]["fire_mode"] == "R"
    # deep-review S2 (demote-lost-on-revert) 봉합: 강등을 원본 rec 에 write-back — 구 '큐 비파괴'
    # 계약이 '마지막 증거 기반 판정 영속'으로 교체(block-revert 재시도 후 birth 복권 차단).
    assert rec["strategy_id"] == "R_research"
    assert rec["fire_mode"] == "R"
    ev = [e for e in journal if e.get("event") == "strategy_reresolve"]
    assert len(ev) == 1
    assert ev[0]["old_strategy_id"] == "A_pullback_swing" and ev[0]["strategy_id"] == "R_research"


def test_fire_time_reresolve_keeps_aligned_tags_silent(monkeypatch):
    """순국면(정렬)은 태그 불변 + journal 무소음."""
    captured, journal = [], []
    snap = types.SimpleNamespace(
        symbol="ETHUSDT",
        trend_phase=_S3Phase("markup", +0.6),
        regime="neutral", vol_state="normal",
    )
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
           "strategy_id": "A_pullback_swing", "fire_mode": "E"}
    assert callback(rec, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "A_pullback_swing"
    assert captured[0]["fire_mode"] == "E"
    assert not [e for e in journal if e.get("event") == "strategy_reresolve"]


def test_fire_time_reresolve_promotes_stale_r_tag(monkeypatch):
    """대칭: birth 때 역국면이라 R 로 태깅된 시나리오가 fire 시점 순국면이면 E 로 복권(승격)."""
    captured, journal = [], []
    snap = types.SimpleNamespace(
        symbol="ETHUSDT",
        trend_phase=_S3Phase("markup", +0.6),
        regime="neutral", vol_state="normal",
    )
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
           "strategy_id": "R_research", "fire_mode": "R"}
    assert callback(rec, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "A_pullback_swing"
    assert captured[0]["fire_mode"] == "E"


def test_fire_time_reresolve_skips_without_phase_evidence(monkeypatch):
    """safety 검수 F1 회귀: trend_phase 미산출(관측 결손) = 재판정 skip — birth 강등(R)이
    무증거 fail-open 으로 E 풀사이즈 복권되는 경로 차단(어느 방향으로도 태그 불변)."""
    captured, journal = [], []
    snap = types.SimpleNamespace(symbol="ETHUSDT", trend_phase=None,
                                 regime="neutral", vol_state="normal")
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec_r = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
             "strategy_id": "R_research", "fire_mode": "R"}   # birth 때 역국면 실증 강등분
    assert callback(rec_r, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "R_research"          # 승격 없음
    assert captured[0]["fire_mode"] == "R"
    assert not [e for e in journal if e.get("event") == "strategy_reresolve"]


def test_fire_time_reresolve_failsoft_keeps_birth_tags(monkeypatch):
    """재판정 실패(레지스트리 예외 등) = birth 태그 유지(fail-soft, fire 진행).
    ⚠️ 증거(trend_phase) 있는 스냅샷으로 실제 resolve 호출 경로에서 예외를 발화시켜 검증."""
    captured, journal = [], []
    snap = types.SimpleNamespace(symbol="ETHUSDT", trend_phase=_S3Phase("markdown_early", -0.7),
                                 regime="", vol_state="")
    import trade.strategy.strategies as st
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    monkeypatch.setattr(st, "resolve_signal_owner",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
           "strategy_id": "A_pullback_swing", "fire_mode": "E"}
    assert callback(rec, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "A_pullback_swing"


# ── S4 (§5.6-2): fire-time entry_condition 소유권 필터 ────────────────────────────
def test_fire_time_entry_filter_demotes_mr_scenario_for_b_engine(monkeypatch):
    """전략B 엔진이 MR 기하("")로 fire → B 소속 불가(scenario_types 불일치) → R 강등."""
    captured, journal = [], []
    snap = types.SimpleNamespace(
        symbol="ETHUSDT",
        trend_phase=_S3Phase("markup", +0.6),   # 국면은 정합(B stages/alignment 통과)
        regime="neutral", vol_state="normal",
    )
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "BullFlag",
           "scenario_id": "s1", "decision_id": "d1", "scenario_type": "",
           "strategy_id": "B_breakout_day", "fire_mode": "E"}
    assert callback(rec, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "R_research"
    assert captured[0]["fire_mode"] == "R"
    assert [e for e in journal if e.get("event") == "strategy_reresolve"]


def test_fire_time_entry_filter_keeps_matching_scenario(monkeypatch):
    """실어휘 scenario_type 매치 = 전략B E-fire 유지(무소음)."""
    captured, journal = [], []
    snap = types.SimpleNamespace(
        symbol="ETHUSDT",
        trend_phase=_S3Phase("markup", +0.6),
        regime="neutral", vol_state="normal",
    )
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "BullFlag",
           "scenario_type": "breakout_retest_long",
           "strategy_id": "B_breakout_day", "fire_mode": "E"}
    assert callback(rec, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "B_breakout_day"
    assert captured[0]["fire_mode"] == "E"
    assert not [e for e in journal if e.get("event") == "strategy_reresolve"]


def test_fire_time_min_rr_demotes_thin_rr_from_a(monkeypatch):
    """전략A min_rr=1.3 — 구조 RR 0.6 시나리오는 순국면이어도 A 소속 불가 → R 강등."""
    captured, journal = [], []
    snap = types.SimpleNamespace(
        symbol="ETHUSDT",
        trend_phase=_S3Phase("markup", +0.6),
        regime="neutral", vol_state="normal",
    )
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
           "enter1": 100.0, "structural_sl": 95.0, "tp": 103.0,   # rr = 3/5 = 0.6
           "strategy_id": "A_pullback_swing", "fire_mode": "E"}
    assert callback(rec, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "R_research"
    assert captured[0]["fire_mode"] == "R"


def test_fire_time_entry_demote_only_without_phase_evidence(monkeypatch):
    """phase 증거 결손 = full re-resolve 금지(F1) — 단 entry 증거(rec)는 실존하므로
    birth E owner 의 entry 위반은 R 강등(demote-only). birth R 은 어떤 경우도 승격 없음."""
    captured, journal = [], []
    snap = types.SimpleNamespace(symbol="ETHUSDT", trend_phase=None,
                                 regime="neutral", vol_state="normal")
    callback = _s3_fire_harness(monkeypatch, snap, captured, journal)
    rec_e = {"symbol": "ETHUSDT", "side": "long", "engine": "BullFlag",
             "scenario_type": "",                                   # B 위반(MR)
             "strategy_id": "B_breakout_day", "fire_mode": "E"}
    assert callback(rec_e, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "R_research"               # 강등만
    assert captured[0]["fire_mode"] == "R"
    captured.clear()
    rec_r = {"symbol": "ETHUSDT", "side": "long", "engine": "BullFlag",
             "scenario_type": "breakout_retest_long",               # entry 는 정합
             "strategy_id": "R_research", "fire_mode": "R"}
    assert callback(rec_r, "leg1", 100.0) == "filled"
    assert captured[0]["strategy_id"] == "R_research"               # 무증거 승격 없음
    assert captured[0]["fire_mode"] == "R"


# ── deep-review S2/S3 보완: 강등 write-back(데모 유실 봉합) + demote-only state 검사 ────
def test_fire_time_demotion_persists_across_evidence_gap(monkeypatch):
    """deep-review S2 회귀(demote-lost-on-revert): pass N 증거 강등이 원본 rec 에 write-back →
    pass N+1 증거결손(phase None)에서 birth E 로 무증거 복권되지 않는다."""
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
           "enter1": 100.0, "structural_sl": 95.0, "tp": 110.0,
           "strategy_id": "A_pullback_swing", "fire_mode": "E"}
    # pass N: 역국면 증거 → R 강등 + 원본 write-back
    cap1, jr1 = [], []
    snap_counter = types.SimpleNamespace(
        symbol="ETHUSDT", trend_phase=_S3Phase("markdown_early", -0.7),
        regime="neutral", vol_state="normal")
    cb1 = _s3_fire_harness(monkeypatch, snap_counter, cap1, jr1)
    assert cb1(rec, "leg1", 100.0) == "filled"
    assert rec["strategy_id"] == "R_research" and rec["fire_mode"] == "R"   # write-back
    # pass N+1: 증거결손 → demote-only 는 이제 R(write-back)에서 출발 → 복권 없음
    cap2, jr2 = [], []
    snap_gap = types.SimpleNamespace(
        symbol="ETHUSDT", trend_phase=None, regime="neutral", vol_state="normal")
    cb2 = _s3_fire_harness(monkeypatch, snap_gap, cap2, jr2)
    assert cb2(rec, "leg1", 100.0) == "filled"
    assert cap2[0]["strategy_id"] == "R_research"   # birth(E) 복권 안 됨
    assert cap2[0]["fire_mode"] == "R"


def test_fire_time_demote_only_demotes_disabled_birth_strategy(monkeypatch):
    """deep-review S3(disabled-params): 증거결손 경로에서 birth 전략이 정비 OFF(state≠ACTIVE)면
    R 강등 — §1.5 규칙 5 '정비 OFF=발화 중단' 을 fire 무증거 경로에서도 보존."""
    import dataclasses
    import trade.strategy.strategies as st
    disabled_a = dataclasses.replace(st.STRATEGIES["A_pullback_swing"],
                                     state=st.STRATEGY_DISABLED_MAINTENANCE)
    monkeypatch.setitem(st.STRATEGIES, "A_pullback_swing", disabled_a)
    cap, jr = [], []
    snap = types.SimpleNamespace(
        symbol="ETHUSDT", trend_phase=None, regime="neutral", vol_state="normal")
    cb = _s3_fire_harness(monkeypatch, snap, cap, jr)
    rec = {"symbol": "ETHUSDT", "side": "long", "engine": "TrendPullback",
           "enter1": 100.0, "structural_sl": 95.0, "tp": 110.0,   # entry_condition 은 통과(rr 2.0)
           "strategy_id": "A_pullback_swing", "fire_mode": "E"}
    assert cb(rec, "leg1", 100.0) == "filled"
    assert cap[0]["strategy_id"] == "R_research"   # 정비 OFF birth → R 강등
    assert cap[0]["fire_mode"] == "R"
