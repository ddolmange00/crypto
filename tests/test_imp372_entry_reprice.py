"""IMP-372: 진입 stale 체결가 → 가짜 0분 TP1 → 학습오염 수정 테스트.

검증 축:
- entry_reprice 단위: drift reject(SHORT/LONG) / 소drift re-anchor(R·부호 보존) /
  invalid mark fail-closed / flag OFF passthrough / malformed SL repair 안 함.
- executor 통합: drift reject → blocked / 소drift → re-anchored entry 로 체결 /
  flag OFF → 기존(신호가) 동작.
- 학습 격리: 진입 stale fake-win(opener a17d0fed) 가 build_learning_positions/
  Kelly 가드 코호트에서 제외 / 정상(legit) 포지션은 보존 / flag OFF 면 미격리.
"""

import pytest

from config.settings import Settings
from engine.execute.execution.entry_reprice import (
    REPRICE_DISABLED,
    REPRICE_OK,
    REPRICE_REANCHORED,
    REPRICE_REJECT_DRIFT,
    REPRICE_REJECT_NO_MARK,
    evaluate_entry_reprice,
    reanchor_to_live,
    resolve_live_entry_ref,
)
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.learn.review.position_reconstructor import (
    apply_fill_artifact_guard,
    reconstruct_positions,
)
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from engine.decide.signal.trend_pullback import TradeSignal


def _sig(side, entry, sl, tp1, tp2, symbol="BTCUSDT", score=85, engine=""):
    return TradeSignal(
        symbol=symbol, side=side, entry_price=entry, stop_loss=sl,
        take_profit_1=tp1, take_profit_2=tp2, reason="t",
        analysis_score=score, engine_name=engine,
    )


class _Ctx:
    def __init__(self, marks):
        self.mark_prices = marks


class _Snap:
    def __init__(self, mp):
        self.mark_price = mp


# ── entry_reprice 단위 ───────────────────────────────────────────────────────
def test_short_small_drift_reanchor_preserves_geometry():
    sig = _sig("short", 61808.6185, 62730.7739, 60898.8261, 59799.6575)
    R = abs(sig.entry_price - sig.stop_loss)
    tp1_dist = abs(sig.take_profit_1 - sig.entry_price)
    live = 61800.0  # ~1.4bps < BTC 30bps
    res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REANCHORED
    ns = res.signal
    assert ns.entry_price == pytest.approx(live)
    assert abs(ns.entry_price - ns.stop_loss) == pytest.approx(R)          # R 보존
    assert abs(ns.take_profit_1 - ns.entry_price) == pytest.approx(tp1_dist)
    # SHORT geometry 유효: SL>entry, TP1<entry
    assert ns.stop_loss > ns.entry_price
    assert ns.take_profit_1 < ns.entry_price


def test_long_small_drift_reanchor_preserves_geometry():
    sig = _sig("long", 100.0, 98.0, 103.0, 106.0, symbol="ETHUSDT")
    R = abs(sig.entry_price - sig.stop_loss)
    live = 100.2  # 20bps < ETH 35bps
    res = evaluate_entry_reprice(sig, _Ctx({"ETHUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REANCHORED
    ns = res.signal
    assert abs(ns.entry_price - ns.stop_loss) == pytest.approx(R)
    assert ns.stop_loss < ns.entry_price
    assert ns.take_profit_1 > ns.entry_price


def test_short_drift_reject():
    sig = _sig("short", 61808.6185, 62730.7739, 60898.8261, 59799.6575)
    live = 60816.0  # 163bps >> BTC 30bps
    res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REJECT_DRIFT
    assert res.blocked
    assert res.drift_bps > 100
    assert "entry_stale_signal_drift" in res.reason


def test_long_drift_reject():
    sig = _sig("long", 100.0, 98.0, 103.0, 106.0, symbol="ETHUSDT")
    live = 99.0  # 100bps >> ETH 35bps
    res = evaluate_entry_reprice(sig, _Ctx({"ETHUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REJECT_DRIFT
    assert res.blocked


def test_invalid_mark_fail_closed():
    sig = _sig("short", 61808.0, 62730.0, 60898.0, 59799.0)
    # context mark 없음 + snapshot 없음 → fail-closed (signal.entry_price fallback 금지)
    res = evaluate_entry_reprice(sig, _Ctx({}), None, enabled=True)
    assert res.status == REPRICE_REJECT_NO_MARK
    assert res.blocked
    assert res.reason == "entry_live_mark_unavailable"


def test_invalid_mark_nonpositive_fail_closed():
    sig = _sig("short", 61808.0, 62730.0, 60898.0, 59799.0)
    for bad in (0.0, -5.0, float("nan"), float("inf")):
        res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": bad}), _Snap(bad), enabled=True)
        assert res.status == REPRICE_REJECT_NO_MARK, bad


def test_snapshot_fallback_when_context_mark_missing():
    # context mark 없음 → snapshot.mark_price fallback
    assert resolve_live_entry_ref("XRPUSDT", _Ctx({}), _Snap(100.05)) == pytest.approx(100.05)


def test_snapshot_fallback_when_context_mark_invalid():
    # codex S3-4: context mark 가 0/nan/inf(invalid)이어도 valid snapshot 으로 fallback.
    for bad in (0.0, -1.0, float("nan"), float("inf")):
        ref = resolve_live_entry_ref("BTCUSDT", _Ctx({"BTCUSDT": bad}), _Snap(60816.0))
        assert ref == pytest.approx(60816.0), bad


def test_both_invalid_returns_none():
    assert resolve_live_entry_ref("BTCUSDT", _Ctx({"BTCUSDT": 0.0}), _Snap(0.0)) is None
    assert resolve_live_entry_ref("BTCUSDT", _Ctx({}), _Snap(float("nan"))) is None
    assert resolve_live_entry_ref("BTCUSDT", _Ctx({}), None) is None


def test_context_mark_uppercase_key_match():
    # mark_prices 키가 대문자만 있어도 매칭
    assert resolve_live_entry_ref("btcusdt", _Ctx({"BTCUSDT": 60800.0}), None) == pytest.approx(60800.0)


def test_flag_off_passthrough():
    sig = _sig("short", 61808.0, 62730.0, 60898.0, 59799.0)
    live = 60816.0  # 큰 drift 이지만 flag OFF → passthrough
    res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": live}), _Snap(live), enabled=False)
    assert res.status == REPRICE_DISABLED
    assert res.signal is sig
    assert not res.blocked


def test_reanchor_does_not_repair_malformed_sl():
    # LONG 인데 SL>entry (malformed) → 평행이동은 부호 보존 → 여전히 malformed (repair 안 함)
    sig = _sig("long", 100.0, 101.0, 105.0, 110.0)
    new_sig, detail = reanchor_to_live(sig, 100.0)  # delta=0
    assert detail is not None
    assert new_sig.stop_loss > new_sig.entry_price  # 여전히 invalid (repair 안 됨)


# ── executor 통합 ────────────────────────────────────────────────────────────
def _exec(tmp_path, monkeypatch, *, flag=True):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SEQ_ENABLED", "0")  # SEQ 격리(reprice 만 검증)
    monkeypatch.setenv("CRYPTO_DUPLICATE_GUARD_ENABLED", "0")  # 테스트간 교차 차단
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        # ⚠️ 실거래 paper state(data/positions_paper.json) 오염 방지 — tmp 격리 필수.
        paper_positions_path=tmp_path / "positions_paper.json",
        entry_live_mark_reprice_enabled=flag,
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    return executor, broker


def test_executor_drift_reject_blocks(tmp_path, monkeypatch):
    executor, broker = _exec(tmp_path, monkeypatch, flag=True)
    sig = _sig("short", 61808.6185, 62730.7739, 60898.8261, 59799.6575)
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 60816.0})  # 163bps
    report = executor.execute_signal(sig, ctx)
    assert report.status == "blocked"
    assert "reject_drift" in report.reason or "entry_stale_signal_drift" in report.reason


def test_executor_small_drift_reanchors_fill(tmp_path, monkeypatch):
    executor, broker = _exec(tmp_path, monkeypatch, flag=True)
    sig = _sig("long", 100.0, 95.0, 105.0, 110.0)
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.2})  # 20bps < 30
    report = executor.execute_signal(sig, ctx)
    assert report.status == "filled"
    pos = broker.positions.get("BTCUSDT")
    assert pos is not None
    # 체결가가 신호가(100.0) 아닌 live mark(100.2) 기준이어야 함(slippage ±)
    assert pos.entry_price > 100.1


def test_executor_flag_off_zero_divergence_fills(tmp_path, monkeypatch):
    # flag OFF + mark==신호가 → reprice 무간섭, 정상 체결(기존 동작 보존).
    executor, broker = _exec(tmp_path, monkeypatch, flag=False)
    sig = _sig("long", 100.0, 95.0, 105.0, 110.0)
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.0})
    report = executor.execute_signal(sig, ctx)
    assert report.status == "filled"
    assert broker.positions.get("BTCUSDT") is not None


def test_executor_reprice_resolves_sizing_riskgate_desync(tmp_path, monkeypatch):
    """버그의 핵심 desync: sizing 은 entry(신호가), risk gate 는 mark 로 risk 산출 → 괴리 시
    risk-cap 오차단. flag ON 의 re-anchor 가 둘을 live mark 로 정렬 → 정상 체결.
    flag OFF(기존) 는 동일 입력에서 'risk exceeds cap' 으로 차단됨(=desync 재현)."""
    sig = _sig("long", 100.0, 95.0, 105.0, 110.0)
    ex_on, b_on = _exec(tmp_path / "on", monkeypatch, flag=True)
    ctx_on = RiskContext(equity=b_on.cash_balance, open_positions=b_on.positions,
                         mark_prices={"BTCUSDT": 100.2})  # 20bps < 임계
    assert ex_on.execute_signal(sig, ctx_on).status == "filled"

    ex_off, b_off = _exec(tmp_path / "off", monkeypatch, flag=False)
    ctx_off = RiskContext(equity=b_off.cash_balance, open_positions=b_off.positions,
                          mark_prices={"BTCUSDT": 100.2})
    rep_off = ex_off.execute_signal(sig, ctx_off)
    # flag OFF: sizing(entry)↔risk gate(mark) desync → 오차단(기존 취약 동작).
    assert rep_off.status == "blocked"


# ── 학습 격리 (entry-stale fake-win) ──────────────────────────────────────────
def _contaminated_trades():
    """실오염 건(a17d0fed/aee9f23b) 재현: SHORT 진입 stale → 6초만에 TP1 partial."""
    opener = dict(
        id="a17d0fed", ts="2026-06-05T22:57:59+09:00", symbol="BTCUSDT", side="SELL",
        direction="SHORT", qty=0.04092, price=61808.6185, signal="Breakdown",
        pair_id="2c4173ef", stop_loss=62730.7739, tp1=60898.8261, tp2=59799.6575,
        fee=1.0117, initial_entry_price=61808.6185, initial_stop_loss=62730.7739)
    partial = dict(
        id="aee9f23b", ts="2026-06-05T22:58:05+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.02046, price=60822.2816, signal="Breakdown",
        pair_id="a17d0fed", fee=0.498, trigger_price=60816.2, fill_vs_trigger_bps=1.0,
        exit_reason="TP1_HIT", note="partial_close")
    final = dict(
        id="2c4173ef", ts="2026-06-05T23:58:00+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.02046, price=60800.0, signal="Breakdown",
        pair_id="a17d0fed", fee=0.498, trigger_price=60800.0, fill_vs_trigger_bps=1.0,
        exit_reason="FULL_CLOSE", note="full_close")
    return [opener, partial, final]


def test_quarantine_flags_contaminated(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    res = reconstruct_positions(_contaminated_trades())
    assert len(res.positions) == 1
    assert res.positions[0].entry_stale_fake_win is True
    # 학습 가드 적용 → 제외
    assert apply_fill_artifact_guard(res.positions) == []


def test_quarantine_off_keeps_contaminated(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_FILL_DIVERGENCE_GUARD_ENABLED", "0")
    res = reconstruct_positions(_contaminated_trades())
    # 플래그 OFF → 학습 격리 안 함 (flag 으로 롤백 가능)
    assert len(apply_fill_artifact_guard(res.positions)) == 1


def test_quarantine_keeps_legit_slow_tp1(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    trades = _contaminated_trades()
    # TP1 을 15분 뒤로(window 밖) → fake-win 아님
    trades[1]["ts"] = "2026-06-05T23:13:05+09:00"
    trades[1]["id"] = "legitpart"
    res = reconstruct_positions(trades)
    assert res.positions[0].entry_stale_fake_win is False
    assert len(apply_fill_artifact_guard(res.positions)) == 1


def test_quarantine_keeps_legit_fast_entry_at_mark(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    # 진입가 ≈ live mark(trigger≈tp1) → entry_bps 미미 → 격리 안 함(정상 빠른 익절).
    opener = dict(id="legit2", ts="2026-06-05T10:00:00+09:00", symbol="BTCUSDT", side="SELL",
        direction="SHORT", qty=0.01, price=60905.0, signal="Breakdown", pair_id="c3",
        stop_loss=61500.0, tp1=60898.8261, tp2=60000.0, fee=0.1,
        initial_entry_price=60905.0, initial_stop_loss=61500.0)
    partial = dict(id="cp3", ts="2026-06-05T10:00:30+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.005, price=60898.0, pair_id="legit2", fee=0.05,
        trigger_price=60899.0, exit_reason="TP1_HIT", note="partial_close")
    final = dict(id="c3", ts="2026-06-05T10:30:00+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.005, price=60898.0, pair_id="legit2", fee=0.05,
        trigger_price=60898.0, exit_reason="FULL_CLOSE", note="full_close")
    res = reconstruct_positions([opener, partial, final])
    assert res.positions[0].entry_stale_fake_win is False
