from engine.execute.execution.entry_pipeline import (
    InitialEntryGateResult,
    InitialEntryGateState,
    run_entry_gate_stages,
)
from engine.execute.execution.executor import ExecutionReport


def test_entry_pipeline_exports_initial_gate_state_contract():
    state = InitialEntryGateState()
    assert state.gate_score is None
    assert state.q_cutoff is None
    assert state.grade_decision is None

    grade_decision = object()
    result = InitialEntryGateResult(
        block="blocked",
        gate_score=45.0,
        q_cutoff=40,
        grade_decision=grade_decision,
    )
    assert result.block == "blocked"
    assert result.gate_score == 45.0
    assert result.q_cutoff == 40
    assert result.grade_decision is grade_decision


def test_entry_pipeline_short_circuits_in_caller_provided_order():
    calls = []

    def stage(name, report=None):
        def _run(ctx):
            calls.append(name)
            return report

        return _run

    blocked = ExecutionReport(
        status="blocked",
        symbol="BTCUSDT",
        reason="grade C: below cutoff",
        grade="C",
    )

    result = run_entry_gate_stages(
        object(),
        stages=[
            stage("first_check"),
            stage("second_check"),
            stage("blocking_check", blocked),
            stage("later_check"),
        ],
    )

    assert result is blocked
    assert calls == ["first_check", "second_check", "blocking_check"]


def test_entry_pipeline_never_evaluates_stage_after_block():
    blocked = ExecutionReport(
        status="blocked",
        symbol="BTCUSDT",
        reason="already blocked",
    )

    def block(ctx):
        return blocked

    def must_not_run(ctx):
        raise AssertionError("stage after block was evaluated")

    assert run_entry_gate_stages(object(), stages=[block, must_not_run]) is blocked


def test_entry_pipeline_returns_none_when_all_stages_pass():
    calls = []

    def allow(ctx):
        calls.append(ctx)
        return None

    ctx = object()

    result = run_entry_gate_stages(ctx, stages=[allow, allow])

    assert result is None
    assert calls == [ctx, ctx]
