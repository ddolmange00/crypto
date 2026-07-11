from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest

from config.settings import Settings
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


@pytest.fixture(autouse=True)
def _disable_new_entry_gates(monkeypatch):
    # 이 파일은 fee_edge/stop_floor 게이트 도입 *이전* 의 사이징/notional/grade/duplicate
    # 동작을 검증한다. 2026-05-29 default-ON 전환된 두 게이트를 명시적으로 OFF 고정해
    # 원래 검증 의도를 보존(게이트 자체는 전용 테스트에서 검증). 추정 아닌 격리.
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")


class _TradeLoggerStub:
    def __init__(self):
        self.calls = []

    def log_trade(self, **kwargs):
        self.calls.append(kwargs)
        return "tl_1"


def _sizing_setup(tmp_path):
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
                         take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85)
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100})
    return executor, signal, ctx


def test_size_scale_scales_budget_and_combined_mult_invariant(tmp_path, monkeypatch):
    """SIZE 노브 회귀방지(2026-07-08 2-lens REFUTE 적발): kelly-ON(기본)에서 SIZE 가 상쇄되면 안 됨.
    버그(kelly base=effective)면 kelly_factor=risk_pct/effective 로 size_scale 만큼 축소돼
    risk_budget 의 effective 와 상쇄 → SIZE 무효. 수정(kelly base=unscaled) 검증:
    (1) combined_mult(kelly_factor 포함)은 size_scale 에 **불변**(상쇄면 cm3<cm1),
    (2) _position_size 는 size_scale 로 **선형 스케일**(risk-bound 구간)."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_KELLY_MIN_SAMPLE", "20")
    hist = [2.0] * 14 + [-1.0] * 6           # p=0.7,b=2 → f*=0.55 → positive-edge kelly_factor>1
    grade = type("G", (), {"grade": "B"})()
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=100, stop_loss=90,
                      take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85)

    def _exec(scale):
        s = Settings(paper_order_log=tmp_path / f"o{scale}.jsonl", size_scale=scale).validate()
        b = PaperBroker(s)
        return Executor(s, b, RiskEngine(s)), b

    e1, b1 = _exec(1.0)
    e3, b3 = _exec(3.0)
    ctx1 = RiskContext(equity=b1.cash_balance, open_positions=b1.positions, mark_prices={"BTCUSDT": 100})
    ctx3 = RiskContext(equity=b3.cash_balance, open_positions=b3.positions, mark_prices={"BTCUSDT": 100})

    # (1) combined_mult 은 size_scale 에 불변 — 상쇄 버그면 cm3 = cm1/3 로 작아짐
    cm1 = e1._compute_combined_mult(sig, ctx1, None, grade, 1.0, 1.0, hist)
    cm3 = e3._compute_combined_mult(sig, ctx3, None, grade, 1.0, 1.0, hist)
    assert cm1 == pytest.approx(cm3)
    assert cm1 > 1.0                          # positive-edge kelly path 실제 탐(무의미 통과 아님)

    # (2) risk-bound(stop 10%·leverage 20 → notional 여유): SIZE 3× → 포지션 3×
    q1 = e1._position_size(sig, ctx1, 20, size_multiplier=1.0)
    q3 = e3._position_size(sig, ctx3, 20, size_multiplier=1.0)
    assert q1 > 0
    assert q3 == pytest.approx(3.0 * q1)


def test_position_size_zero_multiplier_returns_zero(tmp_path):
    """IMP-308 S1: size_multiplier<=0(kelly no-entry 등) → 0 qty(skip). 이전엔 1.0 뒤집힘 버그."""
    executor, signal, ctx = _sizing_setup(tmp_path)
    assert executor._position_size(signal, ctx, 1, size_multiplier=0.0) == 0.0
    assert executor._position_size(signal, ctx, 1, size_multiplier=-0.5) == 0.0


def test_position_size_nan_inf_multiplier_falls_back(tmp_path):
    """NaN/Inf(장애)는 1.0 fallback — 정상 base size 산출(0 아님)."""
    executor, signal, ctx = _sizing_setup(tmp_path)
    base = executor._position_size(signal, ctx, 1, size_multiplier=1.0)
    assert executor._position_size(signal, ctx, 1, size_multiplier=float("nan")) == base
    assert executor._position_size(signal, ctx, 1, size_multiplier=float("inf")) == base
    assert base > 0


def test_position_size_none_stop_returns_zero(tmp_path):
    """IMP-308 S2: stop_loss None → 산술 예외 전 0 qty."""
    executor, signal, ctx = _sizing_setup(tmp_path)
    import dataclasses
    sig_no_stop = dataclasses.replace(signal, stop_loss=None)
    assert executor._position_size(sig_no_stop, ctx, 1, size_multiplier=1.0) == 0.0


def test_executor_sizes_position_from_stop_loss_risk(tmp_path):
    """등급 차등 시스템 도입 후 — A+ 등급 진입 시 BTC swing 5x 적용."""
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=100,
        stop_loss=95,
        take_profit_1=105,
        take_profit_2=110,
        reason="test",
        analysis_score=85,  # → A+ 등급
    )
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )

    report = executor.execute_signal(signal, context)

    assert report.status == "filled"
    assert report.grade == "A+"
    # TradeSignal default trade_style="scalp" → A+ scalp BTC = 10x
    assert report.leverage == 10
    # risk 1.5% × balance 10000 / risk(5) = 30 units
    # notional cap = 0.25 × leverage 10 = 2.5 → 25000 / 100 = 250. cap에 안 걸림.
    assert broker.positions["BTCUSDT"].quantity == 30


def test_executor_reports_trade_log_id_for_entry_param_link(tmp_path):
    """entry_params links must use TradeLogger id, not broker order id."""
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    trade_logger = _TradeLoggerStub()
    executor = Executor(settings, broker, RiskEngine(settings), trade_logger=trade_logger)
    signal = TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=100,
        stop_loss=95,
        take_profit_1=105,
        take_profit_2=110,
        reason="test",
        analysis_score=85,
    )
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )

    report = executor.execute_signal(signal, context)

    assert report.status == "filled"
    assert report.trade_log_id == "tl_1"
    assert report.order_id is not None
    assert report.trade_log_id != report.order_id
    assert trade_logger.calls[0]["symbol"] == "BTCUSDT"


def test_executor_grade_c_enters_scout(tmp_path):
    """P1a(2026-06-29): 등급 C (score < cutoff) = **scout 소액 진입**(구 차단 폐기).

    방향-편향 analysis_score 에 절대 cutoff 차단 = de-facto directional veto(도리#1)+0-fill 원인이었음.
    이제 C 도 진입(allow_entry=True)·scout 사이즈. RR=(105-100)/(100-95)=1.0≥1 → -EV 플로어 통과.
    진짜 -EV(RR<1/invalid SL) 차단은 test_executor_blocks_invalid_stop_loss 가 별도 보존.
    """
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=100,
        stop_loss=95,
        take_profit_1=105,
        take_profit_2=110,
        reason="test",
        analysis_score=45,  # → C 등급 (cutoff 50 미만)
    )
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )

    report = executor.execute_signal(signal, context)

    # P1a: C 는 더이상 grade 사유로 차단되지 않음(scout 진입). "grade C" 차단 사유 부재 확인.
    assert "grade C" not in (report.reason or "")
    assert report.status != "blocked"


def test_executor_blocks_invalid_stop_loss(tmp_path):
    # 격리: paper_positions_path 를 tmp 로 — 기본 data/positions_paper.json(라이브 봇 런타임
    # 상태)을 로드하면 stale BTCUSDT/BNBUSDT 포지션이 duplicate guard 를 먼저 발동시켜
    # 'Invalid position size' 검증이 가려진다(테스트가 라이브 상태에 오염됨).
    settings = Settings(
        paper_positions_path=tmp_path / "pos.json",
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=100,
        stop_loss=101,  # 잘못된 SL (long인데 entry 위)
        take_profit_1=105,
        take_profit_2=110,
        reason="test",
        analysis_score=85,
    )
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100},
    )

    report = executor.execute_signal(signal, context)

    assert report.status == "blocked"
    assert "Invalid position size" in report.reason


def test_executor_floors_quantity_at_notional_cap_boundary(tmp_path):
    """notional cap 자체 검증 — leverage=1로 강제."""
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        max_leverage=1,
        default_leverage=1,
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    signal = TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=65_000,
        stop_loss=64_999,
        take_profit_1=65_001,
        take_profit_2=65_002,
        reason="test",
        analysis_score=85,
    )
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 65_000},
    )

    report = executor.execute_signal(signal, context)

    assert report.status == "filled"
    # max_leverage=1 → notional 25% cap → ≤ 2500
    assert broker.positions["BTCUSDT"].quantity * 65_000 <= 2_500


def test_executor_serializes_concurrent_duplicate_same_symbol_entry(tmp_path):
    """Same-symbol entry races must produce one fill and one duplicate block."""
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    risk = RiskEngine(settings)
    first_executor = Executor(settings, broker, risk)
    second_executor = Executor(settings, broker, risk)
    signal = TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=100,
        stop_loss=95,
        take_profit_1=105,
        take_profit_2=110,
        reason="race-test",
        analysis_score=85,
    )
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions={},
        mark_prices={"BTCUSDT": 100},
    )

    original_submit = broker.submit_order
    first_submit_started = threading.Event()
    submit_lock = threading.Lock()
    submit_calls = 0

    def slow_first_submit(request, market_price):
        nonlocal submit_calls
        with submit_lock:
            submit_calls += 1
            call_index = submit_calls
        if call_index == 1:
            first_submit_started.set()
            time.sleep(0.10)
        return original_submit(request, market_price)

    broker.submit_order = slow_first_submit  # type: ignore[method-assign]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(first_executor.execute_signal, signal, context)
        assert first_submit_started.wait(timeout=1.0)
        second = pool.submit(second_executor.execute_signal, signal, context)
        reports = [first.result(timeout=2.0), second.result(timeout=2.0)]

    filled = [r for r in reports if r.status == "filled"]
    blocked = [r for r in reports if r.status == "blocked"]

    assert len(filled) == 1
    assert len(blocked) == 1
    assert "duplicate_position" in (blocked[0].reason or "")
    assert submit_calls == 1
    assert len(broker.orders) == 1
    assert broker.positions["BTCUSDT"].quantity == 30
