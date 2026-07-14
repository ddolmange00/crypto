"""P0 Fee-adjusted 손익분기 승률 게이트 — E3(2026-07-12) cost_R EV 축 재배선 후 검증.

구 fee_edge_gate.py(구 risk 층 별도 게이트)는 삭제되고 EV 축(entry_quality_score.cost_r)
으로 통합됐다. 판정량 `breakeven_wr=(1+cost_r)/(rr+1)`은 구 `(risk+cost)/(reward+risk)`와 **동일량**
(research §C). 본 파일은 구 14케이스를 신 경로(gate_policy.fee_edge_* / entry_quality_score.cost_r /
executor._evaluate_fee_edge_ev)로 이식(의미 보존) + E3 등가 pin·cost_r 단위 테스트를 추가한다.

근거: pre-fee EV +0.024% 인데 왕복 수수료 0.08% + slippage 0.05% 가 EV 를 뒤집음. 게이트는 신호 RR +
수수료만으로 손익분기 승률을 산출, 상한(0.45) 초과 시 진입 차단. slippage 0.0005 포함이 parity 조건.
"""
from __future__ import annotations

import pytest

from trade.entry import gate_policy as gp
from trade.entry.entry_quality_score import (
    breakeven_win_rate, cost_r, cost_r_from_geometry, entry_ev,
)


class _Sig:
    """entry/tp1/sl/side 만 보유한 경량 신호 스텁."""

    def __init__(self, entry, tp1, sl, side=None):
        self.entry_price = entry
        self.take_profit_1 = tp1
        self.stop_loss = sl
        self.symbol = "BTCUSDT"
        self.side = side if side is not None else ("long" if tp1 >= entry else "short")
        self.trade_style = "scalp"


FEE = 0.0004     # settings.fee_rate (편도 0.04%, 왕복 0.08%)
SLIP = 0.0005    # slippage_buffer 승계 상수 (parity 조건)


def _old_fee_edge_breakeven_wr(entry, tp1, sl, fee=FEE, slippage=SLIP):
    """구 fee_edge_gate.compute_breakeven_wr 참조식(모듈 삭제 → 인라인 재현): (risk+cost)/(reward+risk).
    등가 pin 의 ground-truth. funding 미반영(구 게이트도 무funding)."""
    reward_pct = abs(tp1 - entry) / entry
    risk_pct = abs(entry - sl) / entry
    cost_pct = 2.0 * fee + slippage
    return (risk_pct + cost_pct) / (reward_pct + risk_pct)


@pytest.fixture(autouse=True)
def _clean_fee_env(monkeypatch):
    monkeypatch.delenv("FEE_RATE", raising=False)                    # cost_r fee 결정론
    monkeypatch.delenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", raising=False)


# ─── ① gate toggle (구 case 1,2,10) ─────────────────────────────────────────

def test_enabled_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_FEE_EDGE_GATE_ENABLED", raising=False)
    assert gp.is_fee_edge_gate_enabled() is True


def test_explicit_off_disables(monkeypatch):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    assert gp.is_fee_edge_gate_enabled() is False


# ─── ② breakeven_wr geometry (구 case 3,4,5) ─────────────────────────────────

def test_blocks_tier1_like_negative_ev():
    """reward 0.6% / risk 0.4% / cost 0.13% → be_wr≈0.53 > ceiling 0.45 → 차단 대상.
    실측 tier1 funding_cliff 기하. 승률 47.3% 와 일치."""
    be_wr = gp.fee_edge_breakeven_wr(100.0, 99.6, 100.6, "long", "scalp")
    assert be_wr is not None
    assert be_wr > gp.fee_edge_breakeven_ceiling()   # 0.53 > 0.45


def test_allows_good_rr():
    """reward 1.2% / risk 0.4% → be_wr≈0.30 < ceiling → 통과."""
    be_wr = gp.fee_edge_breakeven_wr(100.0, 99.6, 101.2, "long", "scalp")
    assert be_wr is not None
    assert be_wr <= gp.fee_edge_breakeven_ceiling()


def test_short_side_symmetry():
    """숏: tp1<entry, sl>entry. reward 0.6% / risk 0.4% → 롱과 동일 be_wr(차단 대상)."""
    be_long = gp.fee_edge_breakeven_wr(100.0, 99.6, 100.6, "long", "scalp")   # (entry, sl, tp1, ...)
    be_short = gp.fee_edge_breakeven_wr(100.0, 100.4, 99.4, "short", "scalp")   # short: sl>entry>tp1
    assert be_short is not None and be_long is not None
    assert round(be_short, 6) == round(be_long, 6)
    assert be_short > gp.fee_edge_breakeven_ceiling()


# ─── ③ fail-CLOSED (구 case 6,7,8,9 — degenerate/non-finite/wrong-side → None) ──

def test_fail_closed_on_missing_data():
    """entry=0 → compute_rr None → be_wr None → 호출부 fail-CLOSED 차단(IMP-309 승계)."""
    assert gp.fee_edge_breakeven_wr(0.0, 99.6, 100.6, "long", "scalp") is None


def test_fail_closed_on_degenerate_geometry():
    """tp1==entry (reward=0) → compute_rr None → be_wr None."""
    assert gp.fee_edge_breakeven_wr(100.0, 99.6, 100.0, "long", "scalp") is None


def test_fail_closed_on_nan_tp():
    """NaN TP → compute_rr None(non-finite 거부) → be_wr None."""
    assert gp.fee_edge_breakeven_wr(100.0, 99.6, float("nan"), "long", "scalp") is None


def test_fail_closed_on_wrong_side_tp():
    """long 인데 tp1<entry(손실방향) / short 인데 tp1>entry → compute_rr None → be_wr None."""
    assert gp.fee_edge_breakeven_wr(100.0, 99.6, 99.0, "long", "scalp") is None      # long, tp1<entry
    assert gp.fee_edge_breakeven_wr(100.0, 100.4, 101.0, "short", "scalp") is None   # short, tp1>entry


# ─── ④ ceiling (구 case 11,12) ───────────────────────────────────────────────

def test_ceiling_env_override(monkeypatch):
    """ceiling 을 be_wr(0.53) 위로 올리면 tier1-like 가 통과 대상으로 전환.
    (구 test 는 slippage=0 env 로 be_wr 를 0.48 로 낮췄으나, slippage 는 이제 고정 상수라 ceiling 으로 검증.)"""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", "0.55")
    be_wr = gp.fee_edge_breakeven_wr(100.0, 99.6, 100.6, "long", "scalp")
    assert be_wr is not None and be_wr <= gp.fee_edge_breakeven_ceiling()   # 0.53 <= 0.55 → pass


def test_invalid_ceiling_falls_back(monkeypatch):
    """범위 밖 ceiling → default 0.45 보정 → 차단 대상 유지."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", "9.9")
    assert gp.fee_edge_breakeven_ceiling() == 0.45
    be_wr = gp.fee_edge_breakeven_wr(100.0, 99.6, 100.6, "long", "scalp")
    assert be_wr > gp.fee_edge_breakeven_ceiling()


# ─── ⑤ executor 통합 (구 case 13,14 — execute_signal end-to-end) ─────────────

def _tier1_like_signal():
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0,
        stop_loss=99.6, take_profit_1=100.6, take_profit_2=101.2,
        reason="tier1-like", analysis_score=85,   # A+ → grade 통과
    )


def _executor_and_context(tmp_path):
    from config.settings import Settings
    from trade.entry.executor import Executor
    from trade.execute.paper_broker import PaperBroker
    from trade.risk.risk_engine import RiskContext, RiskEngine
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    context = RiskContext(
        equity=broker.cash_balance,
        open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    return executor, context


def test_executor_fee_edge_marginal_not_blocked(monkeypatch, tmp_path):
    """단일 경로: marginal(be_wr~0.53) 은 fee_edge 사유로 차단하지 않음(사이즈 soft)."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_SOFT_SIZE_MULT", "0.5")
    executor, context = _executor_and_context(tmp_path)
    report = executor.execute_signal(_tier1_like_signal(), context)
    assert "fee_edge" not in (report.reason or "")


def test_executor_fee_edge_blocks_garbage_rr(monkeypatch, tmp_path):
    """be_wr > drop_floor(저 RR) → fee_edge HARD block."""
    from trade.strategy.engines.trend_pullback import TradeSignal

    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SEQ_ENABLED", "0")
    executor, context = _executor_and_context(tmp_path)
    garbage = TradeSignal(
        symbol="BTCUSDT",
        side="long",
        entry_price=100.0,
        stop_loss=99.0,
        take_profit_1=100.2,
        take_profit_2=100.3,
        reason="garbage_rr",
        analysis_score=85,
        trade_style="scalp",
    )
    be = gp.fee_edge_breakeven_wr(100.0, 99.0, 100.2, "long", "scalp")
    assert be is not None and be > gp.fee_edge_drop_floor()
    report = executor.execute_signal(garbage, context)
    assert report.status == "blocked"
    assert "fee_edge" in (report.reason or "")


def test_executor_no_fee_block_when_gate_off(monkeypatch, tmp_path):
    """게이트 OFF → 동일 신호가 fee_edge 사유로는 차단되지 않음."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    executor, context = _executor_and_context(tmp_path)
    report = executor.execute_signal(_tier1_like_signal(), context)
    assert "fee_edge" not in (report.reason or "")


# ─── E3 신규 ①: 등가 pin (신 EV breakeven == 구 fee_edge 공식, slippage 포함) ─────

@pytest.mark.parametrize("side", ["long", "short"])
@pytest.mark.parametrize("style", ["scalp", "day", "swing"])
@pytest.mark.parametrize("risk_frac", [0.004, 0.01, 0.02])
@pytest.mark.parametrize("rr_target", [0.5, 1.0, 1.5, 2.0, 3.0])
def test_ev_breakeven_equals_fee_edge_formula(side, style, risk_frac, rr_target):
    """⭐구조 등가 pin: gp.fee_edge_breakeven_wr == 구 (risk+cost)/(reward+risk) (funding=None parity).
    compute_rr round-3 로 near-parity(<2e-3, research §C 경계군). style 무관(funding 미주입=parity)."""
    entry = 100.0
    if side == "long":
        sl = entry * (1.0 - risk_frac)
        tp1 = entry + rr_target * (entry - sl)
    else:
        sl = entry * (1.0 + risk_frac)
        tp1 = entry - rr_target * (sl - entry)
    new_be = gp.fee_edge_breakeven_wr(entry, sl, tp1, side, style)
    old_be = _old_fee_edge_breakeven_wr(entry, tp1, sl)
    assert new_be is not None
    assert abs(new_be - old_be) < 2e-3, f"{side}/{style}/{risk_frac}/{rr_target}: {new_be} vs {old_be}"
    # 결정 등가(경계 회피 격자 → block 판정 일치, 일방 stricter-superset).
    ceiling = gp.fee_edge_breakeven_ceiling()
    if abs(old_be - ceiling) > 3e-3:   # 경계 1e-3 근방 제외(round-3 flip 허용)
        assert (new_be > ceiling) == (old_be > ceiling)


def test_ev_breakeven_funding_parity_style_invariant():
    """funding 미주입(parity) 시 cost_r 은 style 무관 — scalp/day/swing be_wr 동일."""
    args = (100.0, 99.6, 100.6, "long")
    vals = {s: gp.fee_edge_breakeven_wr(*args, s) for s in ("scalp", "day", "swing")}
    assert len({round(v, 9) for v in vals.values()}) == 1


# ─── E3 신규 ②: cost_r 단위 (div0 · funding 부호 · scalp/day 교차 0) ─────────────

def test_cost_r_divzero_guard():
    """risk_pct ≤ 0/비유한 → 0.0 (호출부가 compute_rr None 으로 fail-CLOSED — cost_r 은 유효 geometry 페어)."""
    assert cost_r("scalp", 0.0) == 0.0
    assert cost_r("scalp", -0.01) == 0.0
    assert cost_r("scalp", float("nan")) == 0.0


def test_cost_r_base_value():
    """funding None → cost_r = (2·fee + slippage)/risk_pct = 0.0013/0.004 = 0.325."""
    assert cost_r("scalp", 0.004) == pytest.approx((2 * FEE + SLIP) / 0.004)


def test_cost_r_scalp_day_funding_crossings_zero():
    """scalp/day 는 settle 교차 0 → funding 무영향(§A-3). swing 만 funding 반영."""
    base = cost_r("scalp", 0.01)
    assert cost_r("scalp", 0.01, side="long", funding_rate=0.0001) == pytest.approx(base)
    assert cost_r("day", 0.01, side="long", funding_rate=0.0001) == pytest.approx(base)
    # swing: max_hold 1440min // 480 = 3 crossings → funding term = +0.0001*3 = 0.0003(long).
    swing_fund = cost_r("swing", 0.01, side="long", funding_rate=0.0001)
    assert swing_fund > base
    assert swing_fund == pytest.approx((2 * FEE + SLIP + 0.0001 * 3) / 0.01)


def test_cost_r_funding_sign_long_vs_short():
    """funding 부호: long +1(비용) / short −1(수취). 양(+) funding → long cost > short cost."""
    long_c = cost_r("swing", 0.01, side="long", funding_rate=0.0002)
    short_c = cost_r("swing", 0.01, side="short", funding_rate=0.0002)
    no_fund = cost_r("swing", 0.01)
    assert long_c > no_fund > short_c   # long 은 비용 가산, short 는 수취로 차감


def test_cost_r_explicit_crossings_override():
    """expected_settle_crossings 명시 시 style 유도 대신 그 값 사용."""
    c = cost_r("scalp", 0.01, side="long", funding_rate=0.0001, expected_settle_crossings=5)
    assert c == pytest.approx((2 * FEE + SLIP + 0.0001 * 5) / 0.01)


# ─── E3 신규: breakeven_win_rate / entry_ev cost_r 항 ───────────────────────

def test_breakeven_win_rate_identity():
    assert breakeven_win_rate(1.5, 0.325) == pytest.approx(1.325 / 2.5)   # 0.53
    assert breakeven_win_rate(1.0, 0.0) == pytest.approx(0.5)
    assert breakeven_win_rate(None) is None


def test_entry_ev_cost_r_default_byte_identical():
    """cost_r 기본 0.0 → 기존 EV 와 byte-identical (기존 호출부 무영향)."""
    assert entry_ev(2.0, 0.5) == entry_ev(2.0, 0.5, cost_r=0.0)
    assert entry_ev(2.0, 0.5, cost_r=0.5) == pytest.approx(0.5 * 2 - 0.5 - 0.5)   # 0.0


def test_cost_r_from_geometry_degenerate():
    """entry≤0/비유한 → 0.0 (fail-CLOSED 는 호출부 compute_rr 이 담당)."""
    assert cost_r_from_geometry(0.0, 99.0, "scalp", "long") == 0.0
    assert cost_r_from_geometry(100.0, 100.0, "scalp", "long") == 0.0   # risk_pct 0 → 0.0
