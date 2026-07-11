import types

from config.settings import Settings
from engine.execute.execution.entry_reprice import REPRICE_OK, RepriceResult
from engine.execute.execution import executor as executor_module
from engine.execute.execution.executor import ExecutionReport, Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from engine.decide.signal.grade import GradeDecision
from trade.strategy.engines.trend_pullback import TradeSignal


def _signal():
    return TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=100,
        stop_loss=95,
        take_profit_1=105,
        take_profit_2=110,
        reason="test",
        analysis_score=85,
    )


def _risk_context(broker):
    return RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )


def test_executor_initial_entry_gates_run_through_entry_stage_runner(monkeypatch, tmp_path):
    calls = []

    def spy_runner(context, *, stages):
        calls.append(("runner", context.gate_score, context.q_cutoff))
        result = None
        for stage in stages:
            result = stage(context)
            if result is not None:
                return result
        return result

    monkeypatch.setattr(executor_module, "run_entry_gate_stages", spy_runner, raising=False)

    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))

    def regime_engine(signal, snapshot):
        calls.append("regime_engine")
        return 0.0, ""   # S4d: (penalty, reason) 계약 — 무감점

    def regime_side(signal, snapshot, tier_policy):
        calls.append("regime_side")
        return None, 60.0

    def reversal(signal, snapshot, tier_policy):
        calls.append("reversal")
        return None

    def support_resistance(signal, snapshot, tier_policy):
        calls.append("support_resistance")
        return None

    def setup_quality(signal, snapshot, tier_policy, gate_score):
        calls.append(("setup_quality", gate_score))
        return None, 45.0, 50

    monkeypatch.setattr(executor, "_apply_regime_engine_gate", regime_engine)
    monkeypatch.setattr(executor, "_apply_regime_side_gate", regime_side)
    monkeypatch.setattr(executor, "_apply_reversal_gate", reversal)
    monkeypatch.setattr(executor, "_apply_sr_gate", support_resistance)
    monkeypatch.setattr(executor, "_apply_setup_quality_gate", setup_quality)

    signal = _signal()
    context = _risk_context(broker)

    report = executor.execute_signal(signal, context)

    # P1a: grade C 는 더이상 차단 사유 아님(scout). 본 테스트 요지=runner 가 게이트 스테이지를 순서대로 오케스트레이션.
    assert "grade C" not in (report.reason or "")
    assert calls == [
        ("runner", None, None),
        "regime_engine",
        "regime_side",
        "reversal",
        "support_resistance",
        ("setup_quality", 60.0),
    ]


def test_executor_delegates_initial_gate_group_before_grade(monkeypatch, tmp_path):
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = _signal()
    context = _risk_context(broker)

    helper_block = ExecutionReport(
        status="blocked",
        symbol=signal.symbol,
        reason="initial_gate_helper_block",
    )
    direct_block = ExecutionReport(
        status="blocked",
        symbol=signal.symbol,
        reason="direct_regime_gate_block",
    )
    calls = []

    def helper(sig, snapshot, tier_policy, *, grade_style, grade_regime, score_penalty=0.0):
        calls.append((
            "helper",
            sig is signal,
            snapshot is None,
            tier_policy is not None,
            grade_style,
            grade_regime,
        ))
        return types.SimpleNamespace(block=helper_block, gate_score=999.0, q_cutoff=999)

    monkeypatch.setattr(executor, "_run_initial_entry_gates", helper, raising=False)
    monkeypatch.setattr(executor, "_apply_regime_engine_gate", lambda sig, snapshot: direct_block)

    report = executor.execute_signal(signal, context)

    assert report is helper_block
    assert calls == [("helper", True, True, True, "scalp", "neutral")]
    assert broker.positions == {}


def test_executor_initial_gate_runner_uses_stage_builder(monkeypatch, tmp_path):
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = _signal()
    direct_block = ExecutionReport(
        status="blocked",
        symbol=signal.symbol,
        reason="direct_stage_block",
    )
    builder_block = ExecutionReport(
        status="blocked",
        symbol=signal.symbol,
        reason="builder_stage_block",
    )
    calls = []

    def builder(sig, snapshot, tier_policy):
        calls.append(("builder", sig is signal, snapshot is None, tier_policy is not None))

        def custom_stage(state):
            calls.append(("custom_stage", type(state).__name__))
            return builder_block

        return (custom_stage,)

    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages", builder, raising=False)
    monkeypatch.setattr(executor, "_apply_regime_engine_gate", lambda sig, snapshot: direct_block)

    result = executor._run_initial_entry_gates(signal, None, object())

    assert result.block is builder_block
    assert calls == [
        ("builder", True, True, True),
        ("custom_stage", "InitialEntryGateState"),
    ]


def test_executor_initial_entry_gates_use_typed_state_context(monkeypatch, tmp_path):
    seen = []

    def spy_runner(context, *, stages):
        seen.append(
            (
                type(context).__name__,
                hasattr(context, "gate_score"),
                hasattr(context, "q_cutoff"),
                isinstance(context, dict),
            )
        )
        return ExecutionReport(
            status="blocked",
            symbol="BTCUSDT",
            reason="typed_state_probe",
        )

    monkeypatch.setattr(executor_module, "run_entry_gate_stages", spy_runner, raising=False)

    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))

    report = executor.execute_signal(_signal(), _risk_context(broker))

    assert report.reason == "typed_state_probe"
    assert seen == [("InitialEntryGateState", True, True, False)]


def test_executor_blocks_when_initial_entry_gate_state_is_incomplete(monkeypatch, tmp_path):
    def skip_stages(context, *, stages):
        return None

    def fail_submit(*args, **kwargs):
        raise AssertionError("broker.submit_order must not run with incomplete initial gate state")

    monkeypatch.setattr(executor_module, "run_entry_gate_stages", skip_stages, raising=False)

    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    monkeypatch.setattr(broker, "submit_order", fail_submit)
    executor = Executor(settings, broker, RiskEngine(settings))

    report = executor.execute_signal(_signal(), _risk_context(broker))

    assert report.status == "blocked"
    assert report.reason == "initial_entry_gates_incomplete"
    assert broker.positions == {}


def test_executor_initial_gate_block_short_circuits_before_grade_and_submit(monkeypatch, tmp_path):
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    blocked = ExecutionReport(
        status="blocked",
        symbol="BTCUSDT",
        reason="reversal_gate_block",   # S4d: regime_engine 은 더는 차단 안 함 → reversal 로 블록주입
    )

    def fail_later_stage(*args, **kwargs):
        raise AssertionError("later initial gate stage must not run after block")

    def fail_classify_grade(*args, **kwargs):
        raise AssertionError("grade must not run after initial gate block")

    def fail_submit(*args, **kwargs):
        raise AssertionError("broker.submit_order must not run after initial gate block")

    # regime_engine(1)·regime_side(2) 는 통과, reversal(3) 가 차단 → sr(4)/setup_quality(5)/guards/grade/submit 미실행.
    monkeypatch.setattr(executor, "_apply_regime_engine_gate", lambda signal, snapshot: (0.0, ""))
    monkeypatch.setattr(executor, "_apply_regime_side_gate", lambda signal, snapshot, tier_policy: (None, 60.0))
    monkeypatch.setattr(executor, "_apply_reversal_gate", lambda signal, snapshot, tier_policy: blocked)
    monkeypatch.setattr(executor, "_apply_sr_gate", fail_later_stage)
    monkeypatch.setattr(executor, "_apply_setup_quality_gate", fail_later_stage)
    monkeypatch.setattr(executor, "_apply_entry_guards", fail_later_stage)
    monkeypatch.setattr(executor_module, "classify_grade", fail_classify_grade)
    monkeypatch.setattr(broker, "submit_order", fail_submit)

    report = executor.execute_signal(_signal(), _risk_context(broker))

    assert report is blocked
    assert broker.positions == {}


def test_executor_initial_gate_block_result_keeps_non_optional_defaults(monkeypatch, tmp_path):
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    blocked = ExecutionReport(
        status="blocked",
        symbol="BTCUSDT",
        reason="first_stage_block",
    )

    # S4d: regime_engine 은 더는 차단 안 함 → gate_score 설정 *전* 차단하는 커스텀 first-stage 로
    # "block 시 gate_score/q_cutoff 미설정 → default 0" 불변식을 핀(빌더 교체).
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        lambda sig, snap, tp: (lambda state: blocked,))

    result = executor._run_initial_entry_gates(_signal(), None, object())

    assert result.block is blocked
    assert result.gate_score == 0.0
    assert result.q_cutoff == 0


def test_executor_entry_stage_runner_preserves_q_cutoff_for_grade(monkeypatch, tmp_path):
    calls = []
    grade_calls = []

    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    original_classify_grade = executor_module.classify_grade

    def spy_classify_grade(score, *args, **kwargs):
        grade_calls.append((score, kwargs.get("entry_score_min")))
        return original_classify_grade(score, *args, **kwargs)

    def fail_submit(*args, **kwargs):
        raise AssertionError("broker.submit_order must not run after entry guard block")

    monkeypatch.setattr(executor_module, "classify_grade", spy_classify_grade)
    monkeypatch.setattr(broker, "submit_order", fail_submit)

    monkeypatch.setattr(executor, "_apply_regime_engine_gate", lambda signal, snapshot: (0.0, ""))
    monkeypatch.setattr(
        executor,
        "_apply_regime_side_gate",
        lambda signal, snapshot, tier_policy: (None, 60.0),
    )
    monkeypatch.setattr(executor, "_apply_reversal_gate", lambda signal, snapshot, tier_policy: None)
    monkeypatch.setattr(executor, "_apply_sr_gate", lambda signal, snapshot, tier_policy: None)
    monkeypatch.setattr(
        executor,
        "_apply_setup_quality_gate",
        lambda signal, snapshot, tier_policy, gate_score: (None, 45.0, 40),
    )

    def block_after_grade(signal, grade_decision):
        calls.append(("entry_guard", grade_decision.grade))
        return ExecutionReport(
            status="blocked",
            symbol=signal.symbol,
            reason="entry_guard_after_grade",
            grade=grade_decision.grade,
        )

    monkeypatch.setattr(executor, "_apply_entry_guards", block_after_grade)

    signal = _signal()
    context = _risk_context(broker)

    report = executor.execute_signal(signal, context)

    assert report.status == "blocked"
    assert report.reason == "entry_guard_after_grade"
    assert grade_calls == [(45, 40)]
    assert calls == [("entry_guard", report.grade)]
    assert broker.positions == {}


def test_executor_uses_initial_entry_gate_grade_decision_before_duplicate_guard(monkeypatch, tmp_path):
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = _signal()
    context = _risk_context(broker)
    pipeline_grade = GradeDecision("B", True, "pipeline grade")
    calls = []

    def helper(sig, snapshot, tier_policy, *, grade_style, grade_regime, score_penalty=0.0):
        calls.append(("helper", sig is signal, grade_style, grade_regime))
        return types.SimpleNamespace(
            block=None,
            gate_score=65.0,
            q_cutoff=40,
            grade_decision=pipeline_grade,
        )

    def fail_classify_grade(*args, **kwargs):
        raise AssertionError("grade must be produced by the initial entry pipeline result")

    def block_after_grade(sig, grade_decision):
        calls.append(("entry_guard", grade_decision is pipeline_grade))
        return ExecutionReport(
            status="blocked",
            symbol=sig.symbol,
            reason="entry_guard_after_pipeline_grade",
            grade=grade_decision.grade,
        )

    monkeypatch.setattr(executor, "_run_initial_entry_gates", helper, raising=False)
    monkeypatch.setattr(executor_module, "classify_grade", fail_classify_grade)
    monkeypatch.setattr(executor, "_apply_entry_guards", block_after_grade)
    monkeypatch.setattr(
        broker,
        "submit_order",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("broker.submit_order must not run")),
    )

    report = executor.execute_signal(signal, context, bias=types.SimpleNamespace(verdict="neutral"))

    assert report.status == "blocked"
    assert report.reason == "entry_guard_after_pipeline_grade"
    assert report.grade == "B"
    assert calls == [("helper", True, "scalp", "neutral"), ("entry_guard", True)]
    assert broker.positions == {}


def test_executor_blocks_missing_initial_entry_grade_before_downstream_gates(monkeypatch, tmp_path):
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))

    def helper(sig, snapshot, tier_policy, *, grade_style, grade_regime, score_penalty=0.0):
        return types.SimpleNamespace(
            block=None,
            gate_score=65.0,
            q_cutoff=40,
            grade_decision=None,
        )

    def fail_downstream(*args, **kwargs):
        raise AssertionError("downstream gate must not run without an initial pipeline grade")

    monkeypatch.setattr(executor, "_run_initial_entry_gates", helper, raising=False)
    monkeypatch.setattr(executor, "_apply_entry_guards", fail_downstream)
    monkeypatch.setattr(executor_module, "evaluate_entry_reprice", fail_downstream)
    monkeypatch.setattr(executor, "_apply_seq_gate", fail_downstream)
    monkeypatch.setattr(broker, "submit_order", fail_downstream)

    report = executor.execute_signal(_signal(), _risk_context(broker))

    assert report.status == "blocked"
    assert report.reason == "initial_entry_grade_missing"
    assert broker.positions == {}


def test_executor_grade_c_from_initial_pipeline_is_scout_not_block(monkeypatch, tmp_path):
    """P1a(2026-06-29): 초기 파이프라인 grade C(setup cond_sat 39 < cutoff 40) = **scout 진입**(allow_entry=True),
    차단 아님. 구 'grade C 가 downstream 前 차단' 폐기 — 방향-편향 score 절대차단=directional veto(도리#1)였음.
    이제 grade 로 차단 안 함(block=None) → 하류 게이트/진짜 -EV·risk 가 판정. _run_initial_entry_gates 직접 검증."""
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))

    monkeypatch.setattr(executor, "_apply_regime_engine_gate", lambda signal, snapshot: (0.0, ""))
    monkeypatch.setattr(
        executor,
        "_apply_regime_side_gate",
        lambda signal, snapshot, tier_policy: (None, 60.0),
    )
    monkeypatch.setattr(executor, "_apply_reversal_gate", lambda signal, snapshot, tier_policy: None)
    monkeypatch.setattr(executor, "_apply_sr_gate", lambda signal, snapshot, tier_policy: None)
    monkeypatch.setattr(
        executor,
        "_apply_setup_quality_gate",
        lambda signal, snapshot, tier_policy, gate_score: (None, 39.0, 40),
    )

    r = executor._run_initial_entry_gates(_signal(), None, object(), score_penalty=0.0)

    assert r.block is None                          # P1a: grade 로 차단 안 함(scout)
    assert r.grade_decision.grade == "C"
    assert r.grade_decision.allow_entry is True     # scout 진입(구 False=차단 폐기)
    assert r.gate_score == 39.0


def test_executor_preserves_downstream_order_after_initial_pipeline_grade(monkeypatch, tmp_path):
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = _signal()
    context = _risk_context(broker)
    pipeline_grade = GradeDecision("B", True, "pipeline grade")
    calls = []

    def helper(sig, snapshot, tier_policy, *, grade_style, grade_regime, score_penalty=0.0):
        calls.append("initial_pipeline")
        return types.SimpleNamespace(
            block=None,
            gate_score=65.0,
            q_cutoff=40,
            grade_decision=pipeline_grade,
        )

    def allow_entry_guard(sig, grade_decision):
        calls.append("entry_guards")
        assert grade_decision is pipeline_grade
        return None

    def allow_reprice(sig, risk_context, snapshot, *, enabled):
        calls.append("entry_reprice")
        assert sig is signal
        assert risk_context is context
        return RepriceResult(
            REPRICE_OK,
            sig,
            live_ref=100.0,
            drift_bps=0.0,
            threshold_bps=30.0,
            reason="test_ok",
        )

    def block_seq(sig, snapshot, fire_ts, original_entry_price, grade_decision, tier_policy):
        calls.append("seq")
        assert grade_decision is pipeline_grade
        return (
            ExecutionReport(
                status="blocked",
                symbol=sig.symbol,
                reason="seq_after_reprice",
                grade=grade_decision.grade,
            ),
            1.0,
            "ENTER_NOW",
        )

    def fail_submit(*args, **kwargs):
        raise AssertionError("broker.submit_order must not run after seq block")

    monkeypatch.setattr(executor, "_run_initial_entry_gates", helper, raising=False)
    monkeypatch.setattr(executor, "_apply_entry_guards", allow_entry_guard)
    monkeypatch.setattr(executor_module, "evaluate_entry_reprice", allow_reprice)
    monkeypatch.setattr(executor, "_apply_seq_gate", block_seq)
    monkeypatch.setattr(broker, "submit_order", fail_submit)

    report = executor.execute_signal(signal, context)

    assert report.status == "blocked"
    assert report.reason == "seq_after_reprice"
    assert report.grade == "B"
    assert calls == ["initial_pipeline", "entry_guards", "entry_reprice", "seq"]
    assert broker.positions == {}


def _executor_with_fixed_score(monkeypatch, tmp_path, *, score, cutoff):
    """gate stages 를 score/cutoff 고정 stub 으로 대체한 Executor (penalty 격리 테스트용)."""
    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    executor = Executor(settings, PaperBroker(settings), RiskEngine(settings))

    def builder(sig, snapshot, tier_policy):
        def fixed_stage(state):
            state.gate_score = float(score)
            state.q_cutoff = int(cutoff)
            return None
        return (fixed_stage,)

    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages", builder, raising=False)
    return executor


def test_score_penalty_flips_grade_pass_to_scout(monkeypatch, tmp_path):
    """[S4b→P1a] score_penalty 가 gate_score 를 깎아 단일 classify_grade 등급을 낮춘다.
    P1a(2026-06-29): penalty 가 pass→**scout**(낮은 사이즈) 로 flip(구 pass→block 폐기 — grade 하드차단 제거).
    score=70, cutoff=58: penalty 0 → B(70>=58) / penalty 15 → 55<58 → C scout(allow_entry True·작은 사이즈)."""
    # penalty=0 → B 통과 (byte-identical)
    ex0 = _executor_with_fixed_score(monkeypatch, tmp_path, score=70, cutoff=58)
    r0 = ex0._run_initial_entry_gates(_signal(), None, object(), score_penalty=0.0)
    assert r0.block is None
    assert r0.grade_decision.allow_entry is True
    assert r0.gate_score == 70.0          # 미차감

    # penalty=15 → 55 < 58 → C scout(차단 아님, 사이즈만 축소). gate_score 차감은 불변.
    ex1 = _executor_with_fixed_score(monkeypatch, tmp_path, score=70, cutoff=58)
    r1 = ex1._run_initial_entry_gates(_signal(), None, object(), score_penalty=15.0)
    assert r1.grade_decision.allow_entry is True   # P1a: scout(구 False=block 폐기)
    assert r1.grade_decision.grade == "C"
    assert r1.gate_score == 55.0          # 70-15 차감


def test_score_penalty_single_miss_survives_strong_signal(monkeypatch, tmp_path):
    """[S4b soft-AND] 강신호(여유 큰 score)는 1-miss penalty 를 견딘다 — 단일 veto 면 죽었을 진입 생존."""
    ex = _executor_with_fixed_score(monkeypatch, tmp_path, score=80, cutoff=58)
    r = ex._run_initial_entry_gates(_signal(), None, object(), score_penalty=10.0)
    assert r.grade_decision.allow_entry is True   # 80-10=70 >= 58 → 통과(과거 binary veto 면 무조건 차단)
    assert r.gate_score == 70.0


def test_score_penalty_clamps_at_zero(monkeypatch, tmp_path):
    """penalty 가 score 를 음수로 만들지 않음(>=0 clamp) — journal 위생."""
    ex = _executor_with_fixed_score(monkeypatch, tmp_path, score=10, cutoff=58)
    r = ex._run_initial_entry_gates(_signal(), None, object(), score_penalty=999.0)
    assert r.gate_score == 0.0                       # 요지: >=0 clamp(journal 위생)
    assert r.grade_decision.allow_entry is True      # P1a: gate_score 0 도 scout 진입(차단 폐기). -EV/risk 가 별도 차단.


# ── S4d: regime_engine_gate binary suppress → score_penalty 강등 ──
def test_regime_engine_suppress_returns_penalty_not_block(monkeypatch, tmp_path):
    """[S4d] regime_engine suppress → (penalty>0, reason) 반환(ExecutionReport block 아님). off→(0,"")."""
    import engine.risk.risk.regime_engine_gate as reg
    settings = Settings(paper_positions_path=tmp_path / "p.json", paper_order_log=tmp_path / "o.jsonl").validate()
    executor = Executor(settings, PaperBroker(settings), RiskEngine(settings))
    fit = types.SimpleNamespace(suppress=True, reason="trend_engine+range", engine_class="trend",
                               adx_value=15.0, vol_state="range", enabled=True)
    monkeypatch.setattr(reg, "evaluate_regime_fit", lambda snap, eng: fit)
    pen, reason = executor._apply_regime_engine_gate(_signal(), types.SimpleNamespace())
    assert pen > 0 and "regime_engine_gate" in reason
    # suppress=False → 무감점
    fit2 = types.SimpleNamespace(suppress=False, reason="", engine_class="trend",
                                adx_value=30.0, vol_state="trend", enabled=True)
    monkeypatch.setattr(reg, "evaluate_regime_fit", lambda snap, eng: fit2)
    assert executor._apply_regime_engine_gate(_signal(), types.SimpleNamespace()) == (0.0, "")


def test_internal_gate_penalty_reduces_score(monkeypatch, tmp_path):
    """[S4d] state.gate_penalty(regime_engine 등 executor 내부 감점)도 gate_score 에서 차감 → classify_grade flip."""
    settings = Settings(paper_positions_path=tmp_path / "p.json", paper_order_log=tmp_path / "o.jsonl").validate()
    executor = Executor(settings, PaperBroker(settings), RiskEngine(settings))

    def builder(sig, snap, tp):
        def stage(state):
            state.gate_score = 70.0
            state.q_cutoff = 58
            state.gate_penalty = 15.0   # 내부 게이트 감점(regime_engine 모사)
            return None
        return (stage,)

    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages", builder, raising=False)
    r = executor._run_initial_entry_gates(_signal(), None, object())
    assert r.gate_score == 55.0                       # 요지: 내부 penalty 도 gate_score 차감(70-15)
    assert r.grade_decision.allow_entry is True        # P1a: 55<58 → C scout(차단 폐기, 사이즈만 축소)
    assert r.grade_decision.grade == "C"


def test_regime_engine_stage_closure_e2e(monkeypatch, tmp_path):
    """[S4d e2e] real _regime_engine_stage 클로저(우회 아님): evaluate_regime_fit suppress →
    state.gate_penalty 누적(+=) + funnel 'penalty' 기록 + journal 'regime_engine_penalty'(signal_blocked 아님).
    deep-review cov-regime-engine-stage-closure: autouse 픽스처가 게이트 OFF 라 실클로저 미커버였던 갭."""
    import engine.risk.risk.regime_engine_gate as reg
    import engine.decide.signal.score_funnel as sf
    from engine.execute.execution.entry_pipeline import InitialEntryGateState
    from engine.decide.signal.score_funnel import aggregate_funnel, quality_penalty

    funnel_log = tmp_path / "funnel_e2e.jsonl"
    monkeypatch.setattr(sf, "_DEFAULT_FUNNEL_LOG", funnel_log, raising=True)
    monkeypatch.setattr(reg, "evaluate_regime_fit", lambda snap, eng: types.SimpleNamespace(
        suppress=True, reason="trend_in_range", engine_class="trend",
        adx_value=15.0, vol_state="range", enabled=True))

    settings = Settings(paper_positions_path=tmp_path / "p.json", paper_order_log=tmp_path / "o.jsonl").validate()
    executor = Executor(settings, PaperBroker(settings), RiskEngine(settings))
    events = []
    monkeypatch.setattr(executor, "_journal",
                        types.SimpleNamespace(append_event=lambda et, p: events.append(et)), raising=False)

    stages = executor._build_initial_entry_gate_stages(_signal(), types.SimpleNamespace(), object())
    state = InitialEntryGateState()
    assert stages[0](state) is None                       # regime_engine stage 는 차단 안 함
    assert state.gate_penalty == quality_penalty()        # 실 클로저가 gate_penalty 누적(+=)
    assert "regime_engine_penalty" in events              # journal 이름변경(signal_blocked 아님)
    assert "signal_blocked" not in events
    agg = aggregate_funnel(log_path=funnel_log)
    assert agg.get("regime_engine_gate", {}).get("penalty") == 1.0   # funnel 기록


# ── S3 (전략층 §1.5 규칙 3): R-fire = grade 강제 C(scout) ─────────────────────────
def _s3_executor(tmp_path):
    settings = Settings(paper_positions_path=tmp_path / "p.json",
                        paper_order_log=tmp_path / "o.jsonl").validate()
    return Executor(settings, PaperBroker(settings), RiskEngine(settings))


def _s3_stage_builder(score=85.0, cutoff=60):
    """gate 스테이지 우회 — gate_score/q_cutoff 만 세팅(무차단)해 classify_grade 직행."""
    def builder(sig, snapshot, tier_policy):
        def stage(state):
            state.gate_score = score
            state.q_cutoff = cutoff
            return None
        return (stage,)
    return builder


def test_r_fire_forces_scout_grade(monkeypatch, tmp_path):
    """R-fire(strategy_id truthy) = 고득점이어도 grade 강제 C(scout 0.25×). allow_entry 불변."""
    executor = _s3_executor(tmp_path)
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        _s3_stage_builder(), raising=False)
    events = []
    monkeypatch.setattr(executor, "_journal",
                        types.SimpleNamespace(append_event=lambda et, p: events.append((et, p))),
                        raising=False)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t",
                      analysis_score=85, strategy_id="R_research", fire_mode="R")
    result = executor._run_initial_entry_gates(sig, None, object())
    assert result.block is None
    assert result.grade_decision.grade == "C"
    assert result.grade_decision.allow_entry is True          # 차단 아님 — scout 진입
    assert "scout_only 강제" in result.grade_decision.reason  # S4: spec.grade_curve 소비로 일반화
    assert any(et == "r_fire_scout_grade" and p["pre_grade"] == "A+" for et, p in events)


def test_e_fire_untagged_grade_unchanged(monkeypatch, tmp_path):
    """E-fire 미태깅(§6 parity)은 grade 무개입 — 전면 scout 화 방지(R-2 폴백은 R-fire 전용)."""
    executor = _s3_executor(tmp_path)
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        _s3_stage_builder(), raising=False)
    e_sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                        take_profit_1=105, take_profit_2=110, reason="t",
                        analysis_score=85, strategy_id="A_pullback_swing", fire_mode="E")
    assert executor._run_initial_entry_gates(e_sig, None, object()).grade_decision.grade == "A+"


def test_r_fire_orphan_forces_scout_fallback(monkeypatch, tmp_path):
    """R-2 근본원인③: (None,"R") 오펀(strategy_id 공백, fire_mode="R") = catchall 전략R 정비
    OFF → 미검증 탐사 신호. 구 §6 parity(풀사이즈 A+)는 deep-review 가 지목한 '리스크 방향
    역전'이라 R_research scout_only 보수 폴백으로 grade C 강제(fail-safe)."""
    executor = _s3_executor(tmp_path)
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        _s3_stage_builder(), raising=False)
    orphan = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                         take_profit_1=105, take_profit_2=110, reason="t",
                         analysis_score=85, strategy_id="", fire_mode="R")
    result = executor._run_initial_entry_gates(orphan, None, object())
    assert result.grade_decision.grade == "C"
    assert result.grade_decision.allow_entry is True   # scout 진입(차단 아님)


def test_r_fire_orphan_no_force_when_catchall_stripped(monkeypatch, tmp_path):
    """R_research 가 레지스트리에서 제거된 진짜 stripped 상태(get_strategy None) → 폴백 무발동
    (§6 parity 유지 — scout catchall 미선언 시 전면 scout 화 방지)."""
    executor = _s3_executor(tmp_path)
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        _s3_stage_builder(), raising=False)
    import trade.strategy.strategies as _cs
    monkeypatch.setattr(_cs, "get_strategy", lambda _sid: None)
    orphan = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                         take_profit_1=105, take_profit_2=110, reason="t",
                         analysis_score=85, strategy_id="", fire_mode="R")
    assert executor._run_initial_entry_gates(orphan, None, object()).grade_decision.grade == "A+"


def test_r_fire_already_c_no_double_journal(monkeypatch, tmp_path):
    """이미 C 인 R-fire 는 재강제/이벤트 없음(무의미 journal 소음 차단)."""
    executor = _s3_executor(tmp_path)
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        _s3_stage_builder(score=40.0), raising=False)
    events = []
    monkeypatch.setattr(executor, "_journal",
                        types.SimpleNamespace(append_event=lambda et, p: events.append(et)),
                        raising=False)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t",
                      analysis_score=40, strategy_id="R_research", fire_mode="R")
    result = executor._run_initial_entry_gates(sig, None, object())
    assert result.grade_decision.grade == "C"
    assert "r_fire_scout_grade" not in events


# ── S4 (전략층 §5.6): scout_only spec 소비 일반화 + 전략 max_concurrent 캡 ─────────
def test_scout_only_spec_forces_c_even_for_e_fire(monkeypatch, tmp_path):
    """S4 일반화: grade 강제의 근거 = fire_mode 하드코딩이 아니라 **소유 spec 의
    grade_curve=='scout_only'** — scout_only 전략은 E-fire 라도 C 강제."""
    executor = _s3_executor(tmp_path)
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        _s3_stage_builder(), raising=False)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t",
                      analysis_score=85, strategy_id="R_research", fire_mode="E")
    result = executor._run_initial_entry_gates(sig, None, object())
    assert result.grade_decision.grade == "C"
    assert result.grade_decision.allow_entry is True


def test_unknown_strategy_id_r_fire_forces_scout_fallback(monkeypatch, tmp_path):
    """레지스트리에 없는 strategy_id(구 큐 잔재/롤백 후)라도 fire_mode="R" 이면 R_research
    scout_only 폴백으로 grade C 강제(R-2 근본원인③ fail-safe — 미검증 신호 풀사이즈 차단).
    ⚠️ E-fire(정상 소속)는 본 폴백 대상 아님 — fire_mode 게이트로 분리(전면 scout 화 방지)."""
    executor = _s3_executor(tmp_path)
    monkeypatch.setattr(executor, "_build_initial_entry_gate_stages",
                        _s3_stage_builder(), raising=False)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t",
                      analysis_score=85, strategy_id="GHOST_removed", fire_mode="R")
    result = executor._run_initial_entry_gates(sig, None, object())
    assert result.grade_decision.grade == "C"


def _s4_cap_harness(monkeypatch, tmp_path, positions):
    """max_concurrent 캡 지점(entry_guards 직후)까지 도달하는 최소 하니스."""
    # strategy_max_concurrent 캡은 2026-07-10부터 enforce_position_count_caps 마스터 하에서만 발동.
    settings = Settings(paper_positions_path=tmp_path / "p.json",
                        paper_order_log=tmp_path / "o.jsonl",
                        enforce_position_count_caps=True).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    monkeypatch.setattr(
        executor, "_run_initial_entry_gates",
        lambda sig, snapshot, tier_policy, **kw: types.SimpleNamespace(
            block=None, gate_score=85.0, q_cutoff=60,
            grade_decision=GradeDecision("C", True, "scout")),
        raising=False)
    monkeypatch.setattr(executor, "_apply_entry_guards", lambda sig, gd: None)
    context = RiskContext(equity=10_000.0, open_positions=positions,
                          mark_prices={"BTCUSDT": 100})
    return executor, context


def test_strategy_max_concurrent_blocks_same_style(monkeypatch, tmp_path):
    """전략R(max_concurrent=1) — 같은 (strategy_id, style) 오픈 포지션 존재 시 차단(§1.5 규칙 3)."""
    held = {"ETHUSDT": types.SimpleNamespace(strategy_id="R_research", trade_style="scalp")}
    executor, context = _s4_cap_harness(monkeypatch, tmp_path, held)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85,
                      strategy_id="R_research", fire_mode="R")
    report = executor.execute_signal(sig, context)
    assert report.status == "blocked"
    assert "strategy_max_concurrent" in report.reason


def _s4_downstream_sentinel(monkeypatch, executor):
    """캡 통과 증거 — 캡 바로 하류(reprice→seq)에 도달하면 고유 reason 으로 차단."""
    monkeypatch.setattr(
        executor_module, "evaluate_entry_reprice",
        lambda sig, risk_context, snapshot, *, enabled: RepriceResult(
            REPRICE_OK, sig, live_ref=100.0, drift_bps=0.0,
            threshold_bps=30.0, reason="test_ok"))
    monkeypatch.setattr(
        executor, "_apply_seq_gate",
        lambda sig, snapshot, fire_ts, original_entry_price, grade_decision, tier_policy: (
            ExecutionReport(status="blocked", symbol=sig.symbol, reason="sentinel_reached"),
            1.0, "ENTER_NOW"))


def test_strategy_max_concurrent_ignores_other_style_and_untagged(monkeypatch, tmp_path):
    """다른 style·미태깅("") 포지션은 캡 미집계(fail-open — 레거시 포지션이 신규를 안 잠금)."""
    held = {
        "ETHUSDT": types.SimpleNamespace(strategy_id="R_research", trade_style="swing"),
        "XRPUSDT": types.SimpleNamespace(strategy_id="", trade_style="scalp"),
    }
    executor, context = _s4_cap_harness(monkeypatch, tmp_path, held)
    _s4_downstream_sentinel(monkeypatch, executor)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85,
                      strategy_id="R_research", fire_mode="R")
    report = executor.execute_signal(sig, context)
    assert report.reason == "sentinel_reached"   # 캡 통과(미차단) 후 하류 도달


def test_no_cap_when_spec_has_no_max_concurrent(monkeypatch, tmp_path):
    """max_concurrent 미선언 전략(전략A) = 캡 무발동(전역 캡만)."""
    held = {"ETHUSDT": types.SimpleNamespace(strategy_id="A_pullback_swing", trade_style="scalp")}
    executor, context = _s4_cap_harness(monkeypatch, tmp_path, held)
    _s4_downstream_sentinel(monkeypatch, executor)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85,
                      strategy_id="A_pullback_swing", fire_mode="E")
    report = executor.execute_signal(sig, context)
    assert report.reason == "sentinel_reached"


def test_order_request_carries_strategy_tags():
    """OrderRequest/Position 태그 필드 계약(S5 귀속 토대) — default "" 하위호환."""
    from engine.execute.execution.base import OrderRequest, OrderSide
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0,
                       strategy_id="A_pullback_swing", fire_mode="E")
    assert req.strategy_id == "A_pullback_swing" and req.fire_mode == "E"
    bare = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0)
    assert bare.strategy_id == "" and bare.fire_mode == ""


def _capture_order_request(monkeypatch, tmp_path):
    """execute_signal 이 조립해 리스크 게이트(evaluate_order)로 넘기는 OrderRequest 캡처.
    evaluate_order 는 :982 지점 — 생성자(:933)+scenario replace(:972) 직후·submit(:1000) 직전
    이라 broker 가 받는 request 와 동일 객체. 하류 게이트 통과 여부와 무관하게 seam 만 검증."""
    executor, context = _s4_cap_harness(monkeypatch, tmp_path, {})
    monkeypatch.setattr(
        executor_module, "evaluate_entry_reprice",
        lambda sig, risk_context, snapshot, *, enabled: RepriceResult(
            REPRICE_OK, sig, live_ref=100.0, drift_bps=0.0,
            threshold_bps=30.0, reason="test_ok"))
    monkeypatch.setattr(executor, "_apply_seq_gate",
                        lambda *a, **k: (None, 1.0, "ENTER_NOW"), raising=False)
    # seq→construction 사이 게이트/사이징 passthrough(seam 만 격리 — 거동 검증 아님).
    monkeypatch.setattr(executor, "_apply_low_vol_gate",
                        lambda *a, **k: (None, 1.0), raising=False)
    monkeypatch.setattr(executor, "_apply_over_extension_gate",
                        lambda *a, **k: (None, 1.0), raising=False)
    monkeypatch.setattr(executor, "_apply_fee_edge_gate",
                        lambda *a, **k: None, raising=False)
    monkeypatch.setattr(executor, "_position_size",
                        lambda *a, **k: 0.1, raising=False)
    captured = []
    real_eval = executor._risk_engine.evaluate_order
    monkeypatch.setattr(
        executor._risk_engine, "evaluate_order",
        lambda request, ctx: captured.append(request) or real_eval(request, ctx),
        raising=False)
    return executor, context, captured


def test_execute_signal_carries_strategy_id_to_order_request(monkeypatch, tmp_path):
    """P3-1: 발화 소유 strategy_id/fire_mode 가 OrderRequest 생성자 seam 으로 carry(broker→Position 토대)."""
    executor, context, captured = _capture_order_request(monkeypatch, tmp_path)
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                      take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85,
                      strategy_id="A_pullback_swing", fire_mode="E")
    executor.execute_signal(sig, context)
    assert captured, "evaluate_order 미도달(생성자 상류 차단?)"
    assert captured[0].strategy_id == "A_pullback_swing"
    assert captured[0].fire_mode == "E"


def test_execute_signal_untagged_order_request_defaults_empty(monkeypatch, tmp_path):
    """미태깅 signal → OrderRequest.strategy_id/fire_mode == "" (거동 무변경)."""
    executor, context, captured = _capture_order_request(monkeypatch, tmp_path)
    executor.execute_signal(_signal(), context)   # _signal() = strategy_id/fire_mode 미설정
    assert captured and captured[0].strategy_id == ""
    assert captured[0].fire_mode == ""


def _seq_gate_captures_engine(monkeypatch, tmp_path, signal):
    """_apply_seq_gate 가 resolve_entry_p_win 에 넘기는 엔진 키를 캡처(A: source_engine SSOT)."""
    import engine.decide.grade.win_prior as _wp
    import engine.risk.risk.seq_quality as _seq

    captured = {}

    def _fake_resolve(engine, trade_style=""):
        captured["engine"] = engine
        return 0.5
    monkeypatch.setattr(_wp, "resolve_entry_p_win", _fake_resolve)
    # compute_signal_health/decide_entry_mode 는 게이트를 실제로 통과시킬 필요 없음 — health 스텁.
    monkeypatch.setattr(executor_module, "compute_signal_health",
                        lambda *a, **k: _seq.SignalHealth(
                            age_min=1.0, age_score=90, age_label="Fresh",
                            drift_quality="보통 지속", momentum="Intact",
                            live_rr=2.0, rvol=1.5, data_complete=True))
    monkeypatch.setenv("CRYPTO_SEQ_HEALTH_OBSERVE_ENABLED", "0")

    settings = Settings(
        paper_positions_path=tmp_path / "positions.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    executor._apply_seq_gate(signal, None, fire_ts=0.0, original_entry_price=100.0,
                             grade_decision=None, tier_policy=None)
    return captured


def test_seq_gate_uses_source_engine_for_zone_fire(monkeypatch, tmp_path):
    """A(S1): zone-fire 신호(engine_name=ZoneScenario, source_engine=원엔진)는 seq p_win 을
    **원엔진 키**로 resolve — enqueue/fire D2 와 3지점 SSOT 통일(마진락 완화 경로 방지)."""
    sig = _signal()
    object.__setattr__(sig, "engine_name", "ZoneScenario")
    object.__setattr__(sig, "source_engine", "TrendPullback")
    captured = _seq_gate_captures_engine(monkeypatch, tmp_path, sig)
    assert captured["engine"] == "TrendPullback"   # 원엔진 축(ZoneScenario 아님)


def test_seq_gate_falls_back_to_engine_name_when_no_source(monkeypatch, tmp_path):
    """A(S1): source_engine 빈값(비-scenario 신호)이면 engine_name 폴백(무회귀)."""
    sig = _signal()
    object.__setattr__(sig, "engine_name", "Breakdown")
    object.__setattr__(sig, "source_engine", "")
    captured = _seq_gate_captures_engine(monkeypatch, tmp_path, sig)
    assert captured["engine"] == "Breakdown"
