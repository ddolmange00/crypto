"""Risk-gate 일경계(KST) rollover gap 회귀 테스트.

버그(2026-06-08): daily_pnl/consecutive_losses 의 일경계 리셋이 record_trade_result(체결 시)
에서만 일어나, 자정 이후 무체결(flat) 상태면 전일 한도가 신규 진입을 영구 차단했다(close 없음 →
record 미호출 → 리셋 안 됨 = 재시작 전까지 데드락). 수정: 읽기 경로(get_risk_context_update /
evaluate_order)도 _maybe_rollover_locked() 로 lazy 리셋. today_kst 를 patch 해 날짜 경계를 모사."""
from __future__ import annotations

import engine.risk.risk.risk_engine as risk_mod
from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide
from engine.risk.risk.risk_engine import RiskContext, RiskEngine


def _entry_req():
    return OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, stop_loss=64_000)


def _entry_ctx(daily_pnl=0.0, consec=0):
    # caller context 는 의도적으로 깨끗(0)하게 둬서 *내부 SSOT* rollover 만 검증.
    return RiskContext(
        equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000},
        daily_pnl=daily_pnl, consecutive_losses=consec,
    )


def _set_day(monkeypatch, day: str):
    monkeypatch.setattr(risk_mod, "today_kst", lambda: day)


def test_consec_limit_blocks_same_day(monkeypatch):
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    for _ in range(3):
        risk.record_trade_result(-100.0)
    decision = risk.evaluate_order(_entry_req(), _entry_ctx())
    assert not decision.allowed
    assert any("Consecutive loss limit reached" in r for r in decision.reasons)


def test_consec_limit_auto_clears_on_new_day_via_gate(monkeypatch):
    # 핵심 회귀: 전일 연속손실 한도가 자정 후 무체결 상태에서 신규 진입을 막으면 안 됨.
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    for _ in range(3):
        risk.record_trade_result(-100.0)
    assert not risk.evaluate_order(_entry_req(), _entry_ctx()).allowed  # 당일 차단 확인

    # 자정 경과 → 새 날. 체결(record_trade_result) 없이 곧장 진입 평가.
    _set_day(monkeypatch, "2026-06-08")
    decision = risk.evaluate_order(_entry_req(), _entry_ctx())
    assert not any("Consecutive loss limit reached" in r for r in decision.reasons), decision.reasons


def test_daily_loss_limit_auto_clears_on_new_day_via_gate(monkeypatch):
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_daily_loss_pct=0.03).validate())
    # equity 10_000 × 3% = 300 한도. -400 손실 → 당일 차단.
    risk.record_trade_result(-400.0)
    assert any(
        "Daily loss limit reached" in r
        for r in risk.evaluate_order(_entry_req(), _entry_ctx()).reasons
    )
    # 새 날 → 무체결 상태에서 daily loss 한도 자동 해제.
    _set_day(monkeypatch, "2026-06-08")
    decision = risk.evaluate_order(_entry_req(), _entry_ctx())
    assert not any("Daily loss limit reached" in r for r in decision.reasons), decision.reasons


def test_get_risk_context_update_rolls_over(monkeypatch):
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    risk.record_trade_result(-100.0)
    risk.record_trade_result(-100.0)
    upd_same = risk.get_risk_context_update()
    assert upd_same["consecutive_losses"] == 2 and upd_same["daily_pnl"] == -200.0

    _set_day(monkeypatch, "2026-06-08")
    upd_new = risk.get_risk_context_update()
    assert upd_new["consecutive_losses"] == 0 and upd_new["daily_pnl"] == 0.0


def test_same_day_read_preserves_counters(monkeypatch):
    # 같은 날엔 읽기 경로 rollover 가 no-op (한도 유지 — 우회 방지).
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    for _ in range(3):
        risk.record_trade_result(-50.0)
    # 같은 날 여러 번 읽어도 카운터 보존.
    for _ in range(3):
        upd = risk.get_risk_context_update()
        assert upd["consecutive_losses"] == 3
    assert not risk.evaluate_order(_entry_req(), _entry_ctx()).allowed


def test_record_trade_result_still_resets_cross_day(monkeypatch):
    # write 경로의 기존 일경계 리셋 동작 보존(_maybe_rollover_locked 로 추출 후에도).
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    risk.record_trade_result(-100.0)
    risk.record_trade_result(-100.0)
    assert risk.get_risk_context_update()["daily_pnl"] == -200.0

    _set_day(monkeypatch, "2026-06-08")
    risk.record_trade_result(-50.0)  # 새 날 첫 체결 → 직전 누적 리셋 후 가산.
    upd = risk.get_risk_context_update()
    assert upd["daily_pnl"] == -50.0 and upd["consecutive_losses"] == 1


def test_persist_failure_marks_corrupt_failclosed(monkeypatch, tmp_path):
    # Codex S1(2026-06-08): persist 활성인데 save 실패 → 방금 기록한 당일 손실이 메모리에만
    # 존재 → 재시작 시 손실 유실 우회. fail-closed(_risk_state_corrupt=True) → 신규 진입 차단.
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    risk.enable_persistence(str(tmp_path / "risk_state.json"), mode="paper")
    # save 강제 실패.
    monkeypatch.setattr(risk, "_save_persisted_state", lambda: False)
    risk.record_trade_result(-100.0)
    # 신규 진입은 corrupt fail-closed 로 차단.
    decision = risk.evaluate_order(_entry_req(), _entry_ctx())
    assert not decision.allowed
    assert any("corrupt" in r for r in decision.reasons), decision.reasons


def test_persist_failure_then_recovery_clears_corrupt(monkeypatch, tmp_path):
    # self-healing: save 회복 후 record(예: reduce_only close)면 corrupt 해제 → 진입 재개.
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    risk.enable_persistence(str(tmp_path / "risk_state.json"), mode="paper")
    monkeypatch.setattr(risk, "_save_persisted_state", lambda: False)
    risk.record_trade_result(-100.0)
    assert not risk.evaluate_order(_entry_req(), _entry_ctx()).allowed  # 차단 확인

    # 디스크 회복 → 성공 저장.
    monkeypatch.setattr(risk, "_save_persisted_state", lambda: True)
    risk.record_trade_result(50.0)  # 이익 close(연속손실 리셋) + save 성공 → corrupt 해제.
    decision = risk.evaluate_order(_entry_req(), _entry_ctx())
    assert not any("corrupt" in r for r in decision.reasons), decision.reasons


def test_no_persist_mode_never_corrupts_on_record(monkeypatch):
    # 영속 비활성(_persist_path None)이면 save 는 no-op True → corrupt 설정 안 함(기존 동작).
    _set_day(monkeypatch, "2026-06-07")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    risk.record_trade_result(-100.0)
    decision = risk.evaluate_order(_entry_req(), _entry_ctx())
    assert not any("corrupt" in r for r in decision.reasons), decision.reasons


def test_rollover_persists_via_load_consistency_on_restart(monkeypatch, tmp_path):
    # 읽기 경로 rollover 는 in-memory 만 — 디스크 정합은 재시작 load 가 stale date 리셋으로 보장.
    _set_day(monkeypatch, "2026-06-07")
    state_path = str(tmp_path / "risk_state.json")
    risk = RiskEngine(Settings(max_consecutive_losses=3).validate())
    risk.enable_persistence(state_path, mode="paper")
    for _ in range(3):
        risk.record_trade_result(-100.0)  # 디스크에 date=2026-06-07, consec=3 영속.

    # 새 날 재시작 모사 → load 가 stale date 감지 → 카운터 0.
    _set_day(monkeypatch, "2026-06-08")
    risk2 = RiskEngine(Settings(max_consecutive_losses=3).validate())
    risk2.enable_persistence(state_path, mode="paper")
    upd = risk2.get_risk_context_update()
    assert upd["consecutive_losses"] == 0 and upd["daily_pnl"] == 0.0
