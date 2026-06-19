"""IMP-357: Low-vol Entry Sufficiency Gate — observe-first 테스트.

저변동·압축 SL 로 왕복비용이 R 을 잠식하는(cost_r 높은) fee-drag 진입을 표적.
observe = 행동 무변경(would-action 기록만), enforce = block/size_down.
helper 결정 로직 + executor 배선(observe no-op / enforce block·size_down / OFF) 검증.
"""
import pytest

from config.settings import Settings
from engine.execute.execution import low_vol_entry_gate as gate
from engine.execute.execution.low_vol_entry_gate import (
    EntrySufficiencyVerdict,
    evaluate_entry_sufficiency,
)
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from engine.decide.signal.trend_pullback import TradeSignal


# ────────────────────────── helper 단위 테스트 ──────────────────────────

def _eval(entry, sl, tp1, zone, **env):
    return evaluate_entry_sufficiency(
        side="long", entry_price=entry, stop_loss=sl, take_profit_1=tp1,
        volatility_zone=zone, atr_pct=0.2, percentile=10.0,
        fee_rate=0.0004, slippage_bps=1.0,
    )


def test_cost_r_formula():
    # SL 0.3% → cost(0.1%)/0.003 = 0.333. quiet 면 [0.22,0.35) → size_down.
    v = _eval(100.0, 99.7, 100.45, "quiet")
    assert v.cost_r == pytest.approx(0.3333, abs=1e-3)
    assert v.tp1_r == pytest.approx(1.5, abs=1e-3)
    assert v.action == "size_down"
    assert v.size_mult == 0.5


def test_block_on_very_tight_stop():
    # sub-noise scalp SL 0.06% → cost_r≈1.67 ≥ 0.35 → block.
    v = _eval(100.0, 99.94, 100.09, "quiet")
    assert v.cost_r > 0.35
    assert v.action == "block"


def test_pass_on_wide_stop_quiet():
    # SL 3% → cost_r≈0.033 → pass (비용이 R 대비 작음).
    v = _eval(100.0, 97.0, 104.5, "quiet")
    assert v.action == "pass"


def test_zone_gating_non_quiet_passes():
    # 동일 cost_r 0.333 이라도 normal zone 은 표적 아님 → pass (지표는 기록).
    v = _eval(100.0, 99.7, 100.45, "normal")
    assert v.cost_r == pytest.approx(0.3333, abs=1e-3)
    assert v.action == "pass"


def test_invalid_geometry_passes():
    v = _eval(0.0, 99.7, 100.45, "quiet")
    assert v.action == "pass"
    assert v.cost_r is None
    v2 = evaluate_entry_sufficiency(
        side="long", entry_price=100.0, stop_loss=100.0, take_profit_1=101.0,
        volatility_zone="quiet", atr_pct=None, percentile=None,
        fee_rate=0.0004, slippage_bps=1.0,
    )
    assert v2.action == "pass"  # zero sl_risk


def test_short_side_symmetric():
    # SHORT: SL 위(0.3%) → cost_r 동일 산식.
    v = evaluate_entry_sufficiency(
        side="short", entry_price=100.0, stop_loss=100.3, take_profit_1=99.55,
        volatility_zone="quiet", atr_pct=0.2, percentile=10.0,
        fee_rate=0.0004, slippage_bps=1.0,
    )
    assert v.cost_r == pytest.approx(0.3333, abs=1e-3)
    assert v.action == "size_down"


def test_env_threshold_override(monkeypatch):
    # block 임계를 0.30 으로 낮추면 cost_r 0.333 이 block 으로.
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_COST_R_BLOCK", "0.30")
    v = _eval(100.0, 99.7, 100.45, "quiet")
    assert v.action == "block"


def test_env_zone_override(monkeypatch):
    # zones 에 normal 추가 → normal 도 표적.
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_ZONES", "quiet,normal")
    v = _eval(100.0, 99.7, 100.45, "normal")
    assert v.action == "size_down"


def test_size_down_mult_clamp(monkeypatch):
    # 비정상 size_down_mult(0/음수/>1)은 1.0 으로 클램프(사이즈 폭주/소멸 방지).
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SIZE_DOWN_MULT", "0")
    v = _eval(100.0, 99.7, 100.45, "quiet")
    assert v.action == "size_down"
    assert v.size_mult == 1.0  # clamp → no-op


def test_mode_default_observe_and_enforce(monkeypatch):
    monkeypatch.delenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", raising=False)
    assert gate.mode() == "observe"
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "enforce")
    assert gate.mode() == "enforce"
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "garbage")
    assert gate.mode() == "observe"  # unknown → safe observe


# ────────────────────────── executor 배선 통합 테스트 ──────────────────────────

@pytest.fixture(autouse=True)
def _isolate_gates(monkeypatch):
    # 다른 진입 게이트 OFF 로 격리 + IMP-357 ON.
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "1")


def _setup(tmp_path):
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100, stop_loss=95,
        take_profit_1=105, take_profit_2=110, reason="t", analysis_score=85,
    )
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100})
    return ex, broker, sig, ctx


def _block_verdict(**_):
    return EntrySufficiencyVerdict(
        action="block", size_mult=1.0, volatility_zone="quiet", atr_pct=0.1,
        percentile=5.0, sl_risk_pct=0.0006, tp1_r=1.0, cost_r=1.6, reason="test block",
    )


def _size_down_verdict(**_):
    return EntrySufficiencyVerdict(
        action="size_down", size_mult=0.5, volatility_zone="quiet", atr_pct=0.2,
        percentile=10.0, sl_risk_pct=0.003, tp1_r=1.5, cost_r=0.30, reason="test sd",
    )


def test_observe_block_does_not_change_behavior(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "observe")
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _block_verdict)
    ex, broker, sig, ctx = _setup(tmp_path)
    report = ex.execute_signal(sig, ctx)
    # observe: would-block 이어도 진입 진행 (행동 무변경).
    assert report.status == "filled"
    assert "BTCUSDT" in broker.positions


def test_observe_identical_to_disabled_baseline(tmp_path, monkeypatch):
    """Codex S3-3: observe(would-block) 의 qty/SL/TP 가 gate-disabled baseline 과 동일.

    행동 무변경을 'filled+존재'가 아니라 사이징/geometry 동일성으로 강하게 검증."""
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _block_verdict)

    # baseline: 게이트 OFF
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "0")
    ex_a, broker_a, sig_a, ctx_a = _setup(tmp_path / "base")
    assert ex_a.execute_signal(sig_a, ctx_a).status == "filled"
    pa = broker_a.positions["BTCUSDT"]

    # observe: 게이트 ON + would-block mock
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "observe")
    ex_b, broker_b, sig_b, ctx_b = _setup(tmp_path / "obs")
    assert ex_b.execute_signal(sig_b, ctx_b).status == "filled"
    pb = broker_b.positions["BTCUSDT"]

    assert pb.quantity == pytest.approx(pa.quantity, rel=1e-9)
    assert pb.stop_loss == pytest.approx(pa.stop_loss, rel=1e-9)
    assert pb.take_profit_1 == pytest.approx(pa.take_profit_1, rel=1e-9)
    assert pb.take_profit_2 == pytest.approx(pa.take_profit_2, rel=1e-9)


def test_env_threshold_non_finite_falls_back(monkeypatch):
    """Codex S3-2: nan/inf/역순 임계 → default 폴백(거동 오염 차단)."""
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_COST_R_BLOCK", "nan")
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_COST_R_SIZE_DOWN", "nan")
    # default(0.35/0.22) 복구 → cost_r 0.333 은 size_down.
    v = _eval(100.0, 99.7, 100.45, "quiet")
    assert v.action == "size_down"
    # 역순(block<size_down) → default 쌍 복구.
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_COST_R_BLOCK", "0.10")
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_COST_R_SIZE_DOWN", "0.40")
    v2 = _eval(100.0, 99.7, 100.45, "quiet")
    assert v2.action == "size_down"  # default 0.35/0.22 로 복구되어 size_down


def test_non_finite_geometry_passes():
    """Codex S3-1: nan entry/SL 은 pass + cost_r=None (journal NaN 오염 차단)."""
    v = evaluate_entry_sufficiency(
        side="long", entry_price=float("nan"), stop_loss=99.7, take_profit_1=100.45,
        volatility_zone="quiet", atr_pct=0.2, percentile=10.0,
        fee_rate=0.0004, slippage_bps=1.0,
    )
    assert v.action == "pass"
    assert v.cost_r is None


def test_enforce_block_blocks_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "enforce")
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _block_verdict)
    ex, broker, sig, ctx = _setup(tmp_path)
    report = ex.execute_signal(sig, ctx)
    assert report.status == "blocked"
    assert "low_vol_entry_sufficiency" in report.reason
    assert "BTCUSDT" not in broker.positions


def test_enforce_size_down_reduces_qty(tmp_path, monkeypatch):
    # observe(전량) vs enforce size_down(0.5) qty 비교.
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _size_down_verdict)

    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "observe")
    ex_a, broker_a, sig_a, ctx_a = _setup(tmp_path / "a")
    rep_a = ex_a.execute_signal(sig_a, ctx_a)
    assert rep_a.status == "filled"
    qty_full = broker_a.positions["BTCUSDT"].quantity

    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "enforce")
    ex_b, broker_b, sig_b, ctx_b = _setup(tmp_path / "b")
    rep_b = ex_b.execute_signal(sig_b, ctx_b)
    assert rep_b.status == "filled"
    qty_sd = broker_b.positions["BTCUSDT"].quantity

    assert qty_sd == pytest.approx(qty_full * 0.5, rel=1e-6)
    assert qty_sd > 0


def test_disabled_gate_is_noop(tmp_path, monkeypatch):
    # ENABLED=0 → 게이트 미호출 → would-block mock 무시하고 진입.
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_MODE", "enforce")
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _block_verdict)
    ex, broker, sig, ctx = _setup(tmp_path)
    report = ex.execute_signal(sig, ctx)
    assert report.status == "filled"
    assert "BTCUSDT" in broker.positions
