"""IMP-282 — 게이트 3단 필터(drop/shadow/execute) 분류 정책 테스트."""
from __future__ import annotations

import pytest

from trade.entry import gate_policy as gp


@pytest.fixture(autouse=True)
def _clean_gate_env(monkeypatch):
    # .env 누수 차단 — 각 테스트가 모드/임계를 명시 설정.
    for k in ("CRYPTO_GATE_MODE", "CRYPTO_GATE_FEE_EXEC_CEILING",
              "CRYPTO_GATE_FEE_DROP_FLOOR", "CRYPTO_GATE_SEQ_EXEC_RR",
              "CRYPTO_GATE_SEQ_DROP_RR", "CRYPTO_GATE_SEQ_EXEC_SIZE_MULT"):
        monkeypatch.delenv(k, raising=False)


# ─── 모드 ────────────────────────────────────────────────────────────────

def test_default_mode_is_legacy():
    assert gp.gate_mode() == "legacy"
    assert gp.is_data_gen_mode() is False


def test_data_gen_mode(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    assert gp.is_data_gen_mode() is True


def test_unknown_mode_falls_back_legacy(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "garbage")
    assert gp.gate_mode() == "legacy"


# ─── legacy = 항상 shadow (기존 차단동작 보존, no-op) ────────────────────────

def test_legacy_fee_edge_always_shadow():
    # legacy 면 breakeven_wr 무관하게 SHADOW (execute 전환 절대 없음)
    assert gp.classify_fee_edge(0.46).tier == gp.GATE_SHADOW
    assert gp.classify_fee_edge(0.99).tier == gp.GATE_SHADOW
    assert gp.classify_fee_edge(None).tier == gp.GATE_SHADOW


def test_legacy_seq_always_shadow():
    assert gp.classify_seq("SKIP", 2.0).tier == gp.GATE_SHADOW
    assert gp.classify_seq("SKIP", 0.1).tier == gp.GATE_SHADOW
    assert gp.classify_seq("SKIP", None, "momentum Broken").tier == gp.GATE_SHADOW


# ─── data_gen fee_edge 3단 ────────────────────────────────────────────────

def test_data_gen_fee_edge_tiers(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    # 기본 경계 0.55 / 0.62
    assert gp.classify_fee_edge(0.50).tier == gp.GATE_EXECUTE   # ≤0.55
    assert gp.classify_fee_edge(0.55).tier == gp.GATE_EXECUTE   # 경계 포함
    assert gp.classify_fee_edge(0.58).tier == gp.GATE_SHADOW    # 0.55<x≤0.62
    assert gp.classify_fee_edge(0.62).tier == gp.GATE_SHADOW
    assert gp.classify_fee_edge(0.70).tier == gp.GATE_DROP      # >0.62


def test_data_gen_fee_edge_execute_has_full_size(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    v = gp.classify_fee_edge(0.50)
    assert v.tier == gp.GATE_EXECUTE and v.size_mult == 1.0


def test_data_gen_fee_edge_none_is_shadow(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    assert gp.classify_fee_edge(None).tier == gp.GATE_SHADOW


def test_data_gen_fee_edge_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    monkeypatch.setenv("CRYPTO_GATE_FEE_EXEC_CEILING", "0.50")
    monkeypatch.setenv("CRYPTO_GATE_FEE_DROP_FLOOR", "0.60")
    assert gp.classify_fee_edge(0.52).tier == gp.GATE_SHADOW    # 0.50<x≤0.60
    assert gp.classify_fee_edge(0.49).tier == gp.GATE_EXECUTE


def test_env_float_rejects_nan_inf(monkeypatch):
    """W3 마감(gate-env-float-nan): NaN/inf env 오설정은 default 로 접지 — 임계 비교 붕괴 방지.
    구 코드는 float('nan')/float('inf') 를 그대로 통과시켜 classify_* 의 wr<=ceiling 비교가 전부
    False 로 무너져 tier 분류가 조용히 오라우팅됐다(시블링 _env_float 들과 비대칭)."""
    monkeypatch.setenv("CRYPTO_GATE_FEE_EXEC_CEILING", "nan")
    assert gp._fee_exec_ceiling() == 0.55                       # NaN → default 폴백
    monkeypatch.setenv("CRYPTO_GATE_FEE_DROP_FLOOR", "inf")
    assert gp._fee_drop_floor() == 0.62                         # inf → default 폴백
    # data_gen 3단 분류가 NaN 오염으로 무너지지 않고 정상 EXECUTE 유지(회귀 pin).
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    assert gp.classify_fee_edge(0.50).tier == gp.GATE_EXECUTE


# ─── data_gen SEQ 3단 ─────────────────────────────────────────────────────

def test_data_gen_seq_tiers(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    assert gp.classify_seq("SKIP", 1.2).tier == gp.GATE_EXECUTE   # ≥1.0
    assert gp.classify_seq("SKIP", 1.0).tier == gp.GATE_EXECUTE
    assert gp.classify_seq("SKIP", 0.75).tier == gp.GATE_SHADOW   # 0.5≤x<1.0
    assert gp.classify_seq("SKIP", 0.5).tier == gp.GATE_SHADOW
    assert gp.classify_seq("SKIP", 0.3).tier == gp.GATE_DROP      # <0.5


def test_data_gen_seq_execute_size_mult_conservative(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    v = gp.classify_seq("SKIP", 1.5)
    assert v.tier == gp.GATE_EXECUTE and v.size_mult == 0.5  # default 보수


def test_seq_exec_size_mult_clamps_unsafe_values(monkeypatch):
    """0/음수/>1 오설정 → full-size flip 방지 위해 안전 default 0.5 로 보정."""
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    for bad in ("0", "0.0", "-0.3", "1.5", "abc"):
        monkeypatch.setenv("CRYPTO_GATE_SEQ_EXEC_SIZE_MULT", bad)
        v = gp.classify_seq("SKIP", 1.5)
        assert v.tier == gp.GATE_EXECUTE and v.size_mult == 0.5
    monkeypatch.setenv("CRYPTO_GATE_SEQ_EXEC_SIZE_MULT", "0.7")
    assert gp.classify_seq("SKIP", 1.5).size_mult == 0.7


def test_data_gen_seq_momentum_broken_is_drop(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    # 방향 정반대 → drop (RR 무관)
    v = gp.classify_seq("SKIP", 2.0, "momentum Broken (RSI<40 or price<EMA50)")
    assert v.tier == gp.GATE_DROP


def test_data_gen_seq_thin_chase_is_shadow_not_execute(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    # 얇은 추격 → 타이밍 문제 → shadow (RR 높아도 execute 금지)
    v = gp.classify_seq("QUEUE_PULLBACK", 2.0, "얇은 추격 (drift>0 RVOL<1)")
    assert v.tier == gp.GATE_SHADOW


def test_data_gen_seq_none_rr_is_shadow(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    assert gp.classify_seq("SKIP", None).tier == gp.GATE_SHADOW


# ─── fee_edge_breakeven_wr 회귀 (E3: 구 compute_breakeven_wr → cost_R EV 축 동일량) ─────────────

def test_fee_edge_breakeven_wr_matches_formula(monkeypatch):
    """E3: (1+cost_r)/(rr+1) == 구 fee_edge (risk+cost)/(reward+risk) 동일량 (research §C).
    reward 0.6% / risk 0.4% / cost = 2*0.0004(fee) + 0.0005(slippage 승계) = 0.0013."""
    monkeypatch.delenv("FEE_RATE", raising=False)   # 결정론(default 0.0004)
    be_wr = gp.fee_edge_breakeven_wr(100.0, 99.6, 100.6, "long", "scalp")
    assert be_wr is not None
    assert round(be_wr, 4) == round((0.004 + 0.0013) / (0.006 + 0.004), 4)  # == 0.53


def test_fee_edge_breakeven_wr_degenerate_returns_none():
    """degenerate geometry(tp1=0) → compute_rr None → fail-CLOSED(None → 호출부 차단)."""
    assert gp.fee_edge_breakeven_wr(100.0, 99.0, 0.0, "long", "scalp") is None


# ─── executor end-to-end: data_gen execute 전환이 진입 차단을 해제하는지 ──────

def _signal(entry, tp1, sl, score=85):
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(symbol="BTCUSDT", side="long", entry_price=entry,
                       stop_loss=sl, take_profit_1=tp1, take_profit_2=tp1 + (tp1 - entry),
                       reason="gate-test", analysis_score=score)


def _executor_and_context(tmp_path):
    from config.settings import Settings
    from trade.entry.executor import Executor
    from engine.execute.execution.paper_broker import PaperBroker
    from engine.risk.risk.risk_engine import RiskContext, RiskEngine
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    context = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                          mark_prices={"BTCUSDT": 100.0})
    return executor, context


def test_executor_legacy_blocks_marginal_fee_edge(monkeypatch, tmp_path):
    """legacy(default): be_wr≈0.53 marginal 신호 → fee_edge 차단 (기존 동작)."""
    monkeypatch.delenv("CRYPTO_GATE_MODE", raising=False)
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    executor, context = _executor_and_context(tmp_path)
    # reward 0.6% / risk 0.4% → be_wr≈0.53 > ceiling 0.45
    report = executor.execute_signal(_signal(100.0, 100.6, 99.6), context)
    assert report.status == "blocked" and "fee_edge" in report.reason


def test_executor_data_gen_executes_marginal_fee_edge(monkeypatch, tmp_path):
    """data_gen: 동일 marginal 신호(be_wr≈0.53 ≤0.55) → fee_edge 차단 해제(진입 진행)."""
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SEQ_ENABLED", "0")  # SEQ 간섭 제거(fee_edge 단독 검증)
    executor, context = _executor_and_context(tmp_path)
    report = executor.execute_signal(_signal(100.0, 100.6, 99.6), context)
    # fee_edge 로는 더 이상 차단되지 않음 (execute tier).
    assert "fee_edge" not in (report.reason or "")


def test_executor_data_gen_still_drops_garbage_fee_edge(monkeypatch, tmp_path):
    """data_gen: be_wr≈0.94 (RR 0.2 쓰레기) → drop tier → 여전히 차단."""
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1")
    executor, context = _executor_and_context(tmp_path)
    # reward 0.2% / risk 1.0% → be_wr≈0.94 > drop_floor 0.62
    report = executor.execute_signal(_signal(100.0, 100.2, 99.0), context)
    assert report.status == "blocked" and "fee_edge" in report.reason


# ─── alt_gate 3단 (block_kind 분류 + tier 매핑) ─────────────────────────────

def test_alt_block_kind_classification():
    from engine.decide.signal.alt_gate import _classify_block_kind as ck
    assert ck("phase_2d_hard_gate: rvol 1.2x < min 3.0x") == "rvol_low"
    assert ck("phase_2d_hard_gate: quote_vol 5e5 < min 1e6 USDT (1h)") == "liquidity"
    assert ck("phase_2d_hard_gate: spread 0.30% > max 0.10%") == "liquidity"
    assert ck("phase_2d_hard_gate: orderflow_misaligned side=long obi=-0.5") == "orderflow_opposite"
    assert ck("phase_2d_hard_gate: orderflow_unavailable (OBI/TFI missing)") == "liquidity"
    assert ck("phase_2d_hard_gate: liquidation_risk 3e5 >= 2.5e5") == "liquidity"
    assert ck("phase_2d_hard_gate: score 35 < tier_policy.entry_score_min 50") == "score_low"
    assert ck("small_alt_vol_gate: rvol=1.10x < 3.0x (20봉 평균)") == "rvol_low"
    # squeeze reason 에 'rvol' 포함 → squeeze 가 rvol_low 보다 우선
    assert ck("small_alt_short_squeeze_risk: rvol=6.0x >= 5x, btc=up") == "squeeze"
    assert ck("small_alt_grade_c: total_score=42.0, grade=C") == "grade_c"
    assert ck("major_alt_btc_misalign: btc=up, side=short, score=55") == "btc_misalign"
    assert ck("small_alt_block: funding_extreme_crowded: 0.004, side=long") == "funding_extreme"
    assert ck("phase_2d_hard_gate: tier_policy_error:KeyError") == "other"
    assert ck("") == ""


def test_legacy_alt_always_shadow():
    for kind in ("orderflow_opposite", "rvol_low", "score_low", "squeeze", "grade_c"):
        assert gp.classify_alt_gate(kind).tier == gp.GATE_SHADOW


def test_data_gen_alt_tiers(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    # drop: 방향반대/하이진/펀딩극단/기타
    for k in ("orderflow_opposite", "liquidity", "funding_extreme", "other"):
        assert gp.classify_alt_gate(k).tier == gp.GATE_DROP, k
    # margin 후보(score_low·btc_misalign)는 margin 없으면 보수적 shadow (deep-miss execute 방지)
    for k in ("score_low", "btc_misalign"):
        assert gp.classify_alt_gate(k).tier == gp.GATE_SHADOW, k
    # shadow: 저거래량·복합저품질·스퀴즈
    for k in ("rvol_low", "grade_c", "squeeze"):
        assert gp.classify_alt_gate(k).tier == gp.GATE_SHADOW, k
    # 미상 → 보수적 shadow
    assert gp.classify_alt_gate("").tier == gp.GATE_SHADOW
    assert gp.classify_alt_gate("weird").tier == gp.GATE_SHADOW


def test_data_gen_alt_margin_tiers(monkeypatch):
    """IMP-282 핫픽스: EXECUTE 후보는 ratio=value/threshold 로 deep-miss 차단."""
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    # 기본 경계 exec 0.90 / shadow 0.60
    # 임계 근접(ratio≥0.90) → execute
    assert gp.classify_alt_gate("score_low", value=53, threshold=58).tier == gp.GATE_EXECUTE  # 0.91
    assert gp.classify_alt_gate("btc_misalign", value=65, threshold=70).tier == gp.GATE_EXECUTE  # 0.93
    # 중간(0.60~0.90) → shadow
    assert gp.classify_alt_gate("score_low", value=40, threshold=58).tier == gp.GATE_SHADOW  # 0.69
    # deep miss(<0.60) → drop  ← score 0 = ratio 0 = drop (오염 방지 핵심)
    assert gp.classify_alt_gate("score_low", value=0, threshold=58).tier == gp.GATE_DROP
    assert gp.classify_alt_gate("btc_misalign", value=2, threshold=70).tier == gp.GATE_DROP  # 0.03
    # margin 미상/0임계 → 보수적 shadow
    assert gp.classify_alt_gate("score_low", value=None, threshold=58).tier == gp.GATE_SHADOW
    assert gp.classify_alt_gate("score_low", value=50, threshold=0).tier == gp.GATE_SHADOW


def test_data_gen_alt_margin_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_GATE_MODE", "data_gen")
    monkeypatch.setenv("CRYPTO_GATE_ALT_EXEC_RATIO", "0.95")
    monkeypatch.setenv("CRYPTO_GATE_ALT_SHADOW_RATIO", "0.50")
    assert gp.classify_alt_gate("score_low", value=53, threshold=58).tier == gp.GATE_SHADOW  # 0.91<0.95
    assert gp.classify_alt_gate("score_low", value=56, threshold=58).tier == gp.GATE_EXECUTE  # 0.97
