"""P7 event_position_reducer 의존역전 계약.

risk→execution 역방향 import 제거: 축소 *결정*은 Risk(event_position_reducer),
*실행*(OrderRequest·submit·log_exit)은 Execution(event_reduce_executor)에 IoC 주입.
behavior-preserving(주문/게이트/로깅 byte-identical) — Codex-safety S0/S1=0.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_risk_reducer_has_no_execution_import():
    """역방향 엣지 제거: event_position_reducer 는 engine.execute.execution 을 import 하지 않는다."""
    tree = ast.parse((ROOT / "engine" / "risk" / "risk" / "event_position_reducer.py").read_text())
    offenders = []
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and "engine.execute.execution" in n.module:
            offenders.append(n.module)
        elif isinstance(n, ast.Import):
            offenders += [a.name for a in n.names if "engine.execute.execution" in a.name]
    assert offenders == [], f"risk→execution import 잔존: {offenders}"


def test_executor_lives_in_execution_and_imports_result_from_risk():
    """실행 executor 는 Execution 층, ReduceResult 는 Risk 에서 import(정방향)."""
    from engine.execute.execution.event_reduce_executor import execute_position_reduce  # noqa: F401
    src = (ROOT / "engine" / "execute" / "execution" / "event_reduce_executor.py").read_text()
    assert "from engine.risk.risk.event_position_reducer import ReduceResult" in src


def test_bot_loops_injects_executor():
    """S3 가드(Codex): production 오케스트레이터(bot_loops)가 실행 executor 를 실제 주입하는지 핀.
    이게 빠지면 reduce_executor=None → 축소 무발동(fail-safe)이라 안전하나 기능 죽음 → 회귀로 검출."""
    src = (ROOT / "bot_app" / "loops.py").read_text()
    assert "from engine.execute.execution.event_reduce_executor import execute_position_reduce" in src
    assert "reduce_executor=execute_position_reduce" in src


def test_reduce_qty_decided_in_risk_not_executor():
    """reduce_qty(=original_qty*reduce_pct round)는 Risk 가 결정 — executor 는 재계산/재라운딩 금지(이중라운딩 방지)."""
    risk_src = (ROOT / "engine" / "risk" / "risk" / "event_position_reducer.py").read_text()
    exe_src = (ROOT / "engine" / "execute" / "execution" / "event_reduce_executor.py").read_text()
    assert "reduce_qty = round(original_qty * reduce_pct, 8)" in risk_src
    assert "reduce_qty = round(" not in exe_src  # executor 는 reduce_qty 를 받기만 함
