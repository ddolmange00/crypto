"""IMP-357: Low-vol Entry Sufficiency Gate — on/off live 테스트 (R9 2026-06-23 observe 제거).

저변동·압축 SL 로 왕복비용이 R 을 잠식하는(cost_r 높은) fee-drag 진입을 표적.
enabled(default ON)=live block/size_down, off=rollback(미평가).
helper 결정 로직 + executor 배선(ON block·size_down / OFF no-op) 검증.
"""
import pytest

from config.settings import Settings
from engine.execute.execution import low_vol_entry_gate as gate
from engine.execute.execution.low_vol_entry_gate import (
    EntrySufficiencyVerdict,
    evaluate_entry_sufficiency,
)
from trade.entry.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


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


def test_enabled_default_on(monkeypatch):
    """R9(2026-06-23): MODE 폐기 → is_enabled default ON(live)."""
    monkeypatch.delenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", raising=False)
    assert gate.is_enabled() is True
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "0")
    assert gate.is_enabled() is False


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


def test_disabled_identical_to_baseline(tmp_path, monkeypatch):
    """R9: OFF(ENABLED=0) 의 qty/SL/TP 가 would-block mock 무시하고 baseline 과 동일(rollback 검증)."""
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _block_verdict)

    # baseline: 게이트 OFF (no mock 영향)
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "0")
    ex_a, broker_a, sig_a, ctx_a = _setup(tmp_path / "base")
    assert ex_a.execute_signal(sig_a, ctx_a).status == "filled"
    pa = broker_a.positions["BTCUSDT"]

    # OFF 재확인: would-block mock 이어도 진입 진행(rollback)
    ex_b, broker_b, sig_b, ctx_b = _setup(tmp_path / "off")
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


def test_enabled_block_blocks_entry(tmp_path, monkeypatch):
    # R9: ENABLED=1(fixture) → live block(MODE 토글 없음).
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _block_verdict)
    ex, broker, sig, ctx = _setup(tmp_path)
    report = ex.execute_signal(sig, ctx)
    assert report.status == "blocked"
    assert "low_vol_entry_sufficiency" in report.reason
    assert "BTCUSDT" not in broker.positions


def test_enabled_size_down_reduces_qty(tmp_path, monkeypatch):
    # OFF(전량) vs ON size_down(0.5) qty 비교.
    # E6(2026-07-12): 사이징=단일 Kelly. lves size_down 은 frac_eff(min-결합)로 들어가 size_pct 를
    # 낮추며, 최종 qty 감소는 **Kelly size_pct 가 per-trade cap(EFF) 아래일 때** 나타난다
    # (risk_budget=equity·min(size_pct,EFF)·sym — lead 공식·백서 §2-3③). 따라서 base Kelly 가
    # cap 아래가 되도록 약-edge 시그널(prior_revert 0.51 → rr1 f≈0.02 → size_pct 0.01<EFF 0.015)로
    # size_down 이 선형으로 관측되게 한다(강-edge 시 size_down 은 cap 에 가려짐 = 의도된 거동).
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _size_down_verdict)
    monkeypatch.setenv("CRYPTO_EV_PRIOR_REVERT", "0.51")

    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "0")
    ex_a, broker_a, sig_a, ctx_a = _setup(tmp_path / "a")
    rep_a = ex_a.execute_signal(sig_a, ctx_a)
    assert rep_a.status == "filled"
    qty_full = broker_a.positions["BTCUSDT"].quantity

    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "1")
    ex_b, broker_b, sig_b, ctx_b = _setup(tmp_path / "b")
    rep_b = ex_b.execute_signal(sig_b, ctx_b)
    assert rep_b.status == "filled"
    qty_sd = broker_b.positions["BTCUSDT"].quantity

    assert qty_sd == pytest.approx(qty_full * 0.5, rel=1e-6)
    assert qty_sd > 0


def test_disabled_gate_is_noop(tmp_path, monkeypatch):
    # ENABLED=0 → 게이트 미호출 → would-block mock 무시하고 진입(rollback).
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "0")
    monkeypatch.setattr(gate, "evaluate_entry_sufficiency", _block_verdict)
    ex, broker, sig, ctx = _setup(tmp_path)
    report = ex.execute_signal(sig, ctx)
    assert report.status == "filled"
    assert "BTCUSDT" in broker.positions
