"""P6 Tier1 dispatcher ownership and legacy signal import parity.

tier1_dispatcher (WS 이벤트 → Executor.execute_signal 비동기 발주 오케스트레이터)를
engine/decide/signal/ 에서 engine/execute/execution/ 로 이동. 구 위치는 re-export wrapper.

근거: dispatcher 는 signal 층에 있으면서 Executor·RiskContext 를 직접 호출(0-ARCH 위반:
"전략(signal)이 executor 직접 호출 금지"). Executor 호출은 Execution 층 책임이므로 이동.
3개 디텍터(funding_cliff·liquidation_reentry·obi_extreme)는 TradeSignal *생산자*(의견)이고
ws/fast_path_runner 가 직접 소비 → dispatcher(execution) 로는 병합 대상 아님(producer 잔류).
execution→signal 은 이미 executor 등 5개 파일에 존재하는 확립 패턴(새 교차방향 아님).

W2-S4(2026-07-11): 3개 디텍터의 producer 정본 위치가 `engine/decide/signal/` →
`trade/strategy/engines/` 로 물리 이주(registry.py ALL_LIVE_ENGINE_CLASSES SSOT, 55엔진 일괄).
위 취지(dispatcher 로 병합 안 됨)는 불변, 경로만 갱신.
W5-S2(2026-07-12): dispatcher 정본이 `engine/execute/execution/` → `trade/execute/` 로 물리 이주
(AST-identical). 취지 불변, 경로만 갱신.
W5-S8(2026-07-12): engine/decide 소멸 — signal 층 legacy wrapper 삭제, parity → 소멸-pin 전환.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

# 구경로 문자열은 조합으로만 구성(W5-S8 구경로 grep-0 게이트 — 실코드 참조 아님).
_LEGACY_SIGNAL_PKG = ".".join(("engine", "decide", "signal"))


def test_tier1_dispatcher_legacy_signal_wrapper_is_gone():
    exec_mod = importlib.import_module("trade.execute.tier1_dispatcher")
    for export_name in ("Tier1Dispatcher", "tier1_cooldown_sec", "is_tier1_dispatcher_enabled"):
        assert getattr(exec_mod, export_name) is not None
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"{_LEGACY_SIGNAL_PKG}.tier1_dispatcher")


def test_tier1_detectors_remain_in_signal():
    """3개 디텍터는 signal 생산자로 잔류(execution/dispatcher 로는 이동 대상 아님).

    W2-S4(2026-07-11): 55개 엔진 물리 이주로 producer 정본 위치가 trade/strategy/engines/ 로
    수렴(registry.py ALL_LIVE_ENGINE_CLASSES SSOT). 본 테스트의 원래 취지(디텍터가 dispatcher
    execution/ 층으로 병합되지 않았는가)는 유지하되 경로만 신위치로 갱신.
    """
    root = Path(__file__).resolve().parents[1]
    for name in ("tier1_funding_cliff", "tier1_liquidation_reentry", "tier1_obi_extreme"):
        engines_path = root / "trade" / "strategy" / "engines" / f"{name}.py"
        assert engines_path.exists(), f"{name} 가 trade/strategy/engines 에서 사라짐"
        # 디텍터는 execution(dispatcher) 으로 이동되지 않았어야 함
        assert not (root / "engine" / "execute" / "execution" / f"{name}.py").exists()


def test_production_callers_use_execution_path_for_tier1_dispatcher():
    root = Path(__file__).resolve().parents[1]
    banned = (
        f"{_LEGACY_SIGNAL_PKG}.tier1_dispatcher",
        f"from {_LEGACY_SIGNAL_PKG} import tier1_dispatcher",
    )
    skipped_parts = {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "tests",
    }
    # W5-S8: legacy wrapper 파일 자체가 삭제됨 — skip 대상 없음.
    offenders: list[str] = []

    for path in root.rglob("*.py"):
        if any(part in skipped_parts for part in path.parts):
            continue
        source = path.read_text()
        for banned_import in banned:
            if banned_import in source:
                offenders.append(f"{path.relative_to(root)} imports {banned_import}")

    assert offenders == []


def test_tier1_dispatcher_routes_through_executor():
    """이동 후에도 발주 오케스트레이터가 executor.execute_signal 경유(게이트 우회 아님)."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "trade" / "execute" / "tier1_dispatcher.py").read_text()
    assert "execute_signal" in src
    assert "from trade.entry.executor import" in src
