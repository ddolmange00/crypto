"""Codex 안전감사 강건화 (2026-06-05) — IMP-361~365 ON/OFF 양방향 검증.

각 항목은 default ON(정합성/버그 수정). OFF 면 기존(취약) 동작으로 롤백되는지도 검증한다.
- IMP-361 [S0] kill_switch 손상 시 진입 fail-closed (청산은 허용)
- IMP-362 [S1] equity<=0 에서 reduce_only 청산 면제
- IMP-363 [S1] universe 밖 reduce_only 청산 면제 (risk_engine + broker preflight)
- IMP-364 [S1] portfolio heat 전 오픈 포지션 포함 (mark 누락 시 추적가 fallback)
- IMP-365 [S1] daily_pnl/연속손실 디스크 영속 (재시작 보존)
"""
from __future__ import annotations

import json
from pathlib import Path

from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, Position, PositionSide
import engine.risk.risk.kill_switch as ks_module
from engine.risk.risk.kill_switch import should_block_entry, should_block_exit, set_kill
from engine.risk.risk.risk_engine import RiskContext, RiskEngine


def _patch_kill_path(monkeypatch, tmp_path: Path) -> Path:
    kill_file = tmp_path / "kill_switch.json"
    monkeypatch.setattr(ks_module, "_KILL_PATH", str(kill_file))
    return kill_file


# ── IMP-361 [S0] kill_switch fail-closed ─────────────────────────────────────


def test_imp361_corrupt_file_blocks_entry_failclosed(monkeypatch, tmp_path):
    """파일은 존재하나 JSON 손상 → 진입 FAIL-CLOSED (default ON)."""
    monkeypatch.delenv("CRYPTO_KILL_FAIL_CLOSED_ENABLED", raising=False)
    kill_file = _patch_kill_path(monkeypatch, tmp_path)
    kill_file.write_text("{not valid json", encoding="utf-8")
    assert should_block_entry() is True


def test_imp361_corrupt_file_does_not_block_exit(monkeypatch, tmp_path):
    """손상 시에도 청산(should_block_exit)은 막지 않는다 (포지션 갇힘 방지)."""
    monkeypatch.delenv("CRYPTO_KILL_FAIL_CLOSED_ENABLED", raising=False)
    kill_file = _patch_kill_path(monkeypatch, tmp_path)
    kill_file.write_text("{broken", encoding="utf-8")
    assert should_block_exit() is False


def test_imp361_flag_off_restores_fail_open(monkeypatch, tmp_path):
    """OFF → 손상 시 기존 fail-OPEN 동작 (진입 통과)."""
    monkeypatch.setenv("CRYPTO_KILL_FAIL_CLOSED_ENABLED", "0")
    kill_file = _patch_kill_path(monkeypatch, tmp_path)
    kill_file.write_text("{broken", encoding="utf-8")
    assert should_block_entry() is False


def test_imp361_missing_file_allows_entry(monkeypatch, tmp_path):
    """파일 미존재(정상 미발동) → 진입 허용."""
    monkeypatch.delenv("CRYPTO_KILL_FAIL_CLOSED_ENABLED", raising=False)
    _patch_kill_path(monkeypatch, tmp_path)
    assert should_block_entry() is False


def test_imp361_valid_active_blocks_entry(monkeypatch, tmp_path):
    """정상 active kill → 진입 차단 (기존 동작 유지)."""
    monkeypatch.delenv("CRYPTO_KILL_FAIL_CLOSED_ENABLED", raising=False)
    _patch_kill_path(monkeypatch, tmp_path)
    set_kill(True, reason="test", mode="entry_only")
    assert should_block_entry() is True


# ── IMP-362 [S1] equity<=0 reduce_only 청산 면제 ──────────────────────────────


def _short_position():
    return {"BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 3, PositionSide.LONG)}


def test_imp362_zero_equity_allows_reduce_only_exit():
    risk = RiskEngine(Settings().validate())
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, reduce_only=True)
    ctx = RiskContext(equity=0.0, open_positions=_short_position(), mark_prices={"BTCUSDT": 65_000})
    decision = risk.evaluate_order(req, ctx)
    assert decision.allowed, decision.reasons
    assert not any("Equity must be positive" in r for r in decision.reasons)


def test_imp362_flag_off_blocks_reduce_only_exit():
    risk = RiskEngine(Settings(reduce_only_equity_exempt_enabled=False).validate())
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, reduce_only=True)
    ctx = RiskContext(equity=0.0, open_positions=_short_position(), mark_prices={"BTCUSDT": 65_000})
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("Equity must be positive" in r for r in decision.reasons)


def test_imp362_zero_equity_still_blocks_new_entry():
    """equity<=0 에서 신규(non-reduce) 진입은 여전히 차단."""
    risk = RiskEngine(Settings().validate())
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    ctx = RiskContext(equity=0.0, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("Equity must be positive" in r for r in decision.reasons)


# ── IMP-363 [S1] universe 밖 reduce_only 청산 면제 ────────────────────────────


def _outside_long():
    # DOGEUSDT 는 default symbols(BTCUSDT, ETHUSDT) 밖
    return {"DOGEUSDT": Position("DOGEUSDT", 100.0, 0.10, 3, PositionSide.LONG)}


def test_imp363_outside_universe_allows_reduce_only_exit():
    risk = RiskEngine(Settings().validate())
    req = OrderRequest(symbol="DOGEUSDT", side=OrderSide.SELL, quantity=100.0, reduce_only=True)
    ctx = RiskContext(equity=10_000, open_positions=_outside_long(), mark_prices={"DOGEUSDT": 0.10})
    decision = risk.evaluate_order(req, ctx)
    assert decision.allowed, decision.reasons
    assert not any("outside approved universe" in r for r in decision.reasons)


def test_imp363_flag_off_blocks_outside_universe_exit():
    risk = RiskEngine(Settings(reduce_only_symbol_exempt_enabled=False).validate())
    req = OrderRequest(symbol="DOGEUSDT", side=OrderSide.SELL, quantity=100.0, reduce_only=True)
    ctx = RiskContext(equity=10_000, open_positions=_outside_long(), mark_prices={"DOGEUSDT": 0.10})
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("outside approved universe" in r for r in decision.reasons)


def test_imp363_outside_universe_still_blocks_entry():
    risk = RiskEngine(Settings().validate())
    req = OrderRequest(symbol="DOGEUSDT", side=OrderSide.BUY, quantity=100.0, stop_loss=0.09)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"DOGEUSDT": 0.10})
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("outside approved universe" in r for r in decision.reasons)


def test_imp363_broker_preflight_exempts_reduce_only():
    """paper_broker preflight: universe 밖 reduce_only 청산은 ON 시 통과, OFF 시 거부.

    Codex F5: 플래그는 env 직접이 아니라 settings(SSOT) 에서 읽는다 → risk_engine 과 정합.
    """
    from engine.execute.execution.paper_broker import PaperBroker
    req = OrderRequest(symbol="DOGEUSDT", side=OrderSide.SELL, quantity=100.0, reduce_only=True)

    # ON(default): universe 검사 면제 → universe 사유로는 거부되지 않음 (포지션 부재 등
    #              다른 사유는 별개 — 본 테스트는 universe 면제만 검증).
    broker_on = PaperBroker(Settings().validate())
    rej_on = broker_on._preflight_rejection(req, 0.10) or ""
    assert "outside the approved universe" not in rej_on

    # OFF: universe 검사가 먼저 → universe 사유로 즉시 거부.
    broker_off = PaperBroker(Settings(reduce_only_symbol_exempt_enabled=False).validate())
    rej_off = broker_off._preflight_rejection(req, 0.10)
    assert rej_off is not None and "outside the approved universe" in rej_off


# ── IMP-364 [S1] portfolio heat 전 포지션 포함 ────────────────────────────────


def _heat_setup():
    # 오픈 BTC long: heat_i = (recent_high 65000 - stop 55000)*0.1 = 1000 → /10000 = 0.10
    open_pos = {
        "BTCUSDT": Position(
            "BTCUSDT", 0.1, 60_000, 3, PositionSide.LONG,
            stop_loss=55_000, recent_high=65_000,
        )
    }
    # 신규 ETH 진입. mark_prices 에 BTC 없음 → BTC mark 누락 상황 재현.
    req = OrderRequest(symbol="ETHUSDT", side=OrderSide.BUY, quantity=0.1, stop_loss=2_900)
    ctx = RiskContext(equity=10_000, open_positions=open_pos, mark_prices={"ETHUSDT": 3_000})
    return req, ctx


def test_imp364_heat_includes_missing_mark_position_blocks():
    """ON: mark 누락 BTC 포지션을 추적가 fallback 으로 포함 → heat 0.10 > 0.05 cap → 차단."""
    risk = RiskEngine(Settings(max_portfolio_heat_pct=0.05).validate())
    req, ctx = _heat_setup()
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("portfolio_heat_cap" in r for r in decision.reasons)


def test_imp364_flag_off_undercounts_and_passes_heat():
    """OFF: mark 누락 포지션 skip(과소계산) → current_heat 0 → heat cap 통과 (기존 버그 동작)."""
    risk = RiskEngine(
        Settings(max_portfolio_heat_pct=0.05, portfolio_heat_failclosed_enabled=False).validate()
    )
    req, ctx = _heat_setup()
    decision = risk.evaluate_order(req, ctx)
    assert not any("portfolio_heat_cap" in r for r in decision.reasons)


def test_imp364_no_extreme_failclosed_not_entry_price():
    """Codex F4: mark 누락 + 추적 extreme 없음(pre-TP1) → entry_price 과소계산 대신 fail-closed."""
    risk = RiskEngine(Settings(max_portfolio_heat_pct=0.05).validate())
    # recent_high None (pre-TP1). entry_price 100 만 있으면 과거엔 (100-90)*0.1=0.10 계산했으나
    # 이제 extreme 없으므로 fail-closed 여야 함.
    open_pos = {
        "BTCUSDT": Position("BTCUSDT", 0.1, 100.0, 3, PositionSide.LONG, stop_loss=90.0)
    }
    req = OrderRequest(symbol="ETHUSDT", side=OrderSide.BUY, quantity=0.1, stop_loss=2_900)
    ctx = RiskContext(equity=10_000, open_positions=open_pos, mark_prices={"ETHUSDT": 3_000})
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("portfolio_heat_unknown_mark" in r for r in decision.reasons)


def test_imp364_supplied_mark_used_over_extreme():
    """mark_prices 에 값이 있으면 그걸 사용(producer 보강 경로). heat=(64000-55000)*0.1/1e4=0.09<0.05? 아니오 → 차단."""
    risk = RiskEngine(Settings(max_portfolio_heat_pct=0.05).validate())
    open_pos = {
        "BTCUSDT": Position("BTCUSDT", 0.1, 60_000, 3, PositionSide.LONG, stop_loss=55_000)
    }
    req = OrderRequest(symbol="ETHUSDT", side=OrderSide.BUY, quantity=0.1, stop_loss=2_900)
    # producer 가 BTC mark 채움 → (64000-55000)*0.1=900 → /10000=0.09 > 0.05 → 차단
    ctx = RiskContext(
        equity=10_000, open_positions=open_pos,
        mark_prices={"ETHUSDT": 3_000, "BTCUSDT": 64_000},
    )
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("portfolio_heat_cap" in r for r in decision.reasons)


# ── Codex F1: 내부 SSOT loss-gate 병합 (context 누락/stale 우회 방지) ──────────


def test_f1_internal_loss_state_enforced_when_context_omits():
    """context.daily_pnl 미전달(0)이어도 내부 누적 손실로 daily loss gate 발동."""
    risk = RiskEngine(Settings().validate())
    # 내부 상태에 큰 손실 기록 (max_daily_loss_pct=0.03 → equity 10000 의 -300 이 한도)
    risk.record_trade_result(-400.0)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    # context 는 손실 누락 (WS 경로 모사)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("Daily loss limit reached" in r for r in decision.reasons)


def test_f1_context_worse_than_internal_still_triggers():
    """context 가 내부보다 더 나쁜 손실을 들고오면(기존 테스트 패턴) 그대로 발동."""
    risk = RiskEngine(Settings().validate())  # 내부 0
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    ctx = RiskContext(
        equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000},
        daily_pnl=-500.0,
    )
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("Daily loss limit reached" in r for r in decision.reasons)


def test_f1_internal_consecutive_losses_enforced():
    risk = RiskEngine(Settings().validate())  # max_consecutive_losses=3
    for _ in range(3):
        risk.record_trade_result(-10.0)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    decision = risk.evaluate_order(req, ctx)
    assert not decision.allowed
    assert any("Consecutive loss limit reached" in r for r in decision.reasons)


# ── IMP-365 [S1] risk-state 디스크 영속 ──────────────────────────────────────


def test_imp365_persists_and_restores_same_day(tmp_path):
    path = str(tmp_path / "risk_state.json")
    risk1 = RiskEngine(Settings().validate())
    risk1.enable_persistence(path, mode="paper")
    risk1.record_trade_result(-150.0)
    risk1.record_trade_result(-50.0)

    risk2 = RiskEngine(Settings().validate())
    risk2.enable_persistence(path, mode="paper")
    state = risk2.get_risk_context_update()
    assert state["daily_pnl"] == -200.0
    assert state["consecutive_losses"] == 2


def test_imp365_mode_mismatch_ignored(tmp_path):
    path = str(tmp_path / "risk_state.json")
    risk1 = RiskEngine(Settings().validate())
    risk1.enable_persistence(path, mode="paper")
    risk1.record_trade_result(-150.0)

    # 다른 venue 로 로드 → 무시 (carry 방지)
    risk2 = RiskEngine(Settings().validate())
    risk2.enable_persistence(path, mode="binance_virtual")
    assert risk2.get_risk_context_update()["daily_pnl"] == 0.0


def test_imp365_stale_date_resets(tmp_path):
    path = Path(tmp_path / "risk_state.json")
    path.write_text(
        json.dumps({"date": "2000-01-01", "daily_pnl": -999.0,
                    "consecutive_losses": 9, "mode": "paper"}),
        encoding="utf-8",
    )
    risk = RiskEngine(Settings().validate())
    risk.enable_persistence(str(path), mode="paper")
    state = risk.get_risk_context_update()
    assert state["daily_pnl"] == 0.0
    assert state["consecutive_losses"] == 0


def test_imp365_no_persistence_no_disk_io(tmp_path):
    """enable_persistence 미호출 → 디스크 I/O 없음 (기존 동작)."""
    risk = RiskEngine(Settings().validate())
    risk.record_trade_result(-100.0)
    # 파일이 생성되지 않아야 함
    assert not (tmp_path / "risk_state.json").exists()


# ── Codex G1: 손상 risk_state → 진입 fail-closed (청산 허용) + 복구 ───────────


def test_g1_corrupt_persistence_failcloses_entry(tmp_path):
    path = Path(tmp_path / "risk_state.json")
    path.write_text("{garbage not json", encoding="utf-8")
    risk = RiskEngine(Settings().validate())
    risk.enable_persistence(str(path), mode="paper")

    # 신규 진입 차단
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    assert any("risk_state corrupt" in r for r in d.reasons)

    # 청산(reduce_only)은 허용 (포지션 갇힘 방지)
    pos = {"BTCUSDT": Position("BTCUSDT", 0.01, 65_000, 3, PositionSide.LONG)}
    req_exit = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, reduce_only=True)
    ctx_exit = RiskContext(equity=10_000, open_positions=pos, mark_prices={"BTCUSDT": 65_000})
    d_exit = risk.evaluate_order(req_exit, ctx_exit)
    assert d_exit.allowed, d_exit.reasons


def test_g1_recovers_after_record(tmp_path):
    path = Path(tmp_path / "risk_state.json")
    path.write_text("{bad json", encoding="utf-8")
    risk = RiskEngine(Settings().validate())
    risk.enable_persistence(str(path), mode="paper")
    # valid 재기록 → corrupt 해제 → 진입 재개
    risk.record_trade_result(0.0)
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    d = risk.evaluate_order(req, ctx)
    assert d.allowed, d.reasons


def test_h1_save_failure_keeps_corrupt(tmp_path):
    """Codex H1: 디스크 저장 실패면 corrupt 플래그 해제 금지 (fail-closed 유지)."""
    corrupt_file = Path(tmp_path / "risk_state.json")
    corrupt_file.write_text("{bad", encoding="utf-8")
    risk = RiskEngine(Settings().validate())
    risk.enable_persistence(str(corrupt_file), mode="paper")
    # 저장 불가 경로로 교체: 부모가 파일이라 makedirs 실패 → _save 실패
    blocker = Path(tmp_path / "blocker")
    blocker.write_text("x", encoding="utf-8")
    risk._persist_path = str(blocker / "risk_state.json")
    risk.record_trade_result(-10.0)
    # 저장 실패 → 여전히 corrupt → 진입 차단
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    assert any("risk_state corrupt" in r for r in d.reasons)


def test_g1_missing_file_not_corrupt(tmp_path):
    """파일 미존재(첫 실행)는 손상 아님 → 진입 허용."""
    path = str(tmp_path / "risk_state.json")
    risk = RiskEngine(Settings().validate())
    risk.enable_persistence(path, mode="paper")
    req = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    assert risk.evaluate_order(req, ctx).allowed


# ── Codex G3: stale 공급 mark 보다 보수적 extreme 우선 ────────────────────────


def test_g3_stale_mark_uses_conservative_extreme():
    """공급 mark 가 stale(저평가)이면 recent_high 와 max 취해 과대평가측(안전)으로 heat 계산."""
    risk = RiskEngine(Settings(max_portfolio_heat_pct=0.05).validate())
    # long entry 100, stop 90, recent_high 150 (monitor 갱신), 공급 mark 110 (stale)
    pos = {
        "BTCUSDT": Position(
            "BTCUSDT", 10.0, 100.0, 3, PositionSide.LONG,
            stop_loss=90.0, recent_high=150.0,
        )
    }
    req = OrderRequest(symbol="ETHUSDT", side=OrderSide.BUY, quantity=0.001, stop_loss=2_900)
    # stale-only 면 (110-90)*10/1e4=0.02<0.05 통과. conservative max(110,150)=150 →
    # (150-90)*10/1e4=0.06>0.05 → 차단.
    ctx = RiskContext(
        equity=10_000, open_positions=pos,
        mark_prices={"ETHUSDT": 3_000.0, "BTCUSDT": 110.0},
    )
    d = risk.evaluate_order(req, ctx)
    assert not d.allowed
    assert any("portfolio_heat_cap" in r for r in d.reasons)
