"""tests/test_exit_reason_taxonomy_pin.py — R0-3 exit-reason 택소노미 고정 (PIPELINE_RESTRUCTURE 안전망).

R2-C(exits/ 패키지 추출)가 청산 reason 을 드롭/리네임하면 회귀로 적발하는 ground-truth.
청산 reason 은 학습 cohort(analyze_*)·대시보드 exit 표시·exit_profile 분기의 join 키라, 추출 중
무심코 바뀌면 학습/표시가 조용히 깨진다. 본 pin 이 그 taxonomy 를 잠근다.

소스-레벨 pin(발행처 문자열 존재) — 동작 테스트(test_exit_accounting_r41 등)와 보완.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# 현재 청산 경로가 발행하는 exit_reason 택소노미(2026-06-13 전수 grep 확정).
# R2-C 추출 시 이 값들이 *그대로* 보존돼야 함(드롭/리네임 = 학습/표시 join 파손).
FROZEN_EXIT_REASONS = {
    # position_monitor 정상 청산
    "TP1_HIT", "TP2_HIT", "TIME_STOP", "FULL_CLOSE", "PARTIAL_CLOSE",
    # 보호/백스톱 (force_close_session 은 backtest/simulator 전용 = 라이브 청산경로 아님, 제외)
    "max_loss_r_backstop",
    # ⑤-S4 thesis 구조무효화 실청산(2026-06-23, mode=enforce 시 발행)
    "THESIS_INVALIDATED",
    # LLM 관리 청산(R4-1)
    "AI_NATIVE_FULL_EXIT", "AI_NATIVE_PARTIAL_EXIT",
    # 이벤트 리듀서(R4-1) — prefix(EVENT_REDUCE:{event})
    "EVENT_REDUCE",
}

# 택소노미가 등장해야 하는 청산-로직 소스(R2-C 추출 대상).
_EXIT_SOURCES = [
    "engine/manage/manage/position_monitor.py",
    "engine/execute/execution/exit_accounting.py",
    "engine/learn/ai_native/action_executor.py",
    "engine/risk/risk/event_position_reducer.py",
]


def _exit_source_text() -> str:
    out = []
    for rel in _EXIT_SOURCES:
        p = ROOT / rel
        if p.exists():
            out.append(p.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(out)


@pytest.mark.parametrize("reason", sorted(FROZEN_EXIT_REASONS))
def test_exit_reason_present_in_source(reason):
    """각 exit_reason 이 청산 로직 소스에 존재 — R2-C 추출이 드롭/리네임하면 실패."""
    src = _exit_source_text()
    assert reason in src, (
        f"exit_reason '{reason}' 가 청산 로직 소스에서 사라짐 — "
        f"R2-C 추출이 taxonomy 를 깨뜨렸거나 reason 이 리네임됨(학습 cohort/대시보드 join 파손 위험)."
    )


def test_close_function_defaults_unchanged():
    """_close_full/_close_partial 기본 exit_reason 이 FULL_CLOSE/PARTIAL_CLOSE 인지 고정."""
    import inspect
    from engine.execute.execution.position_monitor import PositionMonitor
    full_sig = inspect.signature(PositionMonitor._close_full)
    part_sig = inspect.signature(PositionMonitor._close_partial)
    assert full_sig.parameters["exit_reason"].default == "FULL_CLOSE"
    assert part_sig.parameters["exit_reason"].default == "PARTIAL_CLOSE"


def test_exit_accounting_default_reasons():
    """log_position_exit 기본 reason(full/partial) 보존."""
    class _LG:
        def __init__(self): self.kw = None
        def log_trade(self, **kw): self.kw = kw; return "id"
    from engine.execute.execution.exit_accounting import log_position_exit
    lg = _LG()
    log_position_exit(lg, symbol="BTCUSDT", direction="LONG", qty=1, price=100, partial=False)
    assert lg.kw["exit_reason"] == "FULL_CLOSE"
    lg2 = _LG()
    log_position_exit(lg2, symbol="BTCUSDT", direction="LONG", qty=1, price=100, partial=True)
    assert lg2.kw["exit_reason"] == "PARTIAL_CLOSE"
