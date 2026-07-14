"""tests/test_path_gate_coverage_pin.py — R0-1 진입 path×gate 커버리지 고정 (PIPELINE_RESTRUCTURE 안전망).

R2(executor 분해)가 진입 게이트를 *드롭/우회*하면 회귀로 적발하는 ground-truth. 진입 게이트는
파산방지선(kill_switch·risk)·자본보호(SEQ·fee_edge·duplicate·over_ext·구조SL·stop_floor)라, 추출
중 무심코 빠지면 나쁜 진입이 새거나 좋은 진입이 막힌다. 본 pin 이 main-path 게이트 셋 + extract-method
호출부를 잠근다(소스-레벨 — 동작 테스트 test_executor/fee_edge/duplicate/cap_binding_pin 과 보완).
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_EXECUTOR = ROOT / "trade" / "entry" / "executor.py"

# executor.execute_signal 진입 경로가 적용해야 하는 게이트(드롭=자본/파산선 위험).
ENTRY_GATES = {
    "is_duplicate_entry": "중복 포지션 가드(영구 중복 차단)",
    "decide_entry_mode": "SEQ 진입품질 게이트(4-mode 결정 + graded −EV soft 사이징, 2026-07-15)",
    "_evaluate_fee_edge_ev": "fee-adjusted 손익분기 승률 게이트(E3: cost_R EV 축 재배선)",
    "over_extension_gate": "끝물 FOMO 진입 차단(2-factor)",
    "evaluate_sr_entry_gate": "S/R 인식 게이트(지지선 숏/저항선 롱 차단)",
    "evaluate_reversal_entry_gate": "G-REVERSAL 게이트(추세전환 역행 차단)",
    "evaluate_regime_side": "regime 방향대칭 게이트(side_permission)",
    "evaluate_regime_fit": "AB-0031 regime-engine fit 게이트",
    "evaluate_setup_quality": "setup_quality 게이트(cond_sat·RR)",
    "submit_order_with_risk_gate": "RiskEngine 주문 관문(kill_switch·심볼·일손실·correlation·notional cap)",
}

# R2-B extract-method 로 분리된 stage — *호출부*가 _execute_signal_locked 에 살아있어야(드롭 금지).
EXTRACTED_STAGE_CALLS = {
    "self._apply_structural_stop_stage(": "구조 SL widen (R2-B)",
    "self._apply_stop_floor_stage(": "최소 스탑 floor (R2-B)",
    "self._compute_size_mult(": "단일 Kelly 사이징 (E6)",
    "self._apply_seq_gate(": "SEQ 게이트 (R2-B)",
    "self._apply_entry_guards(": "중복/maker 가드 (R2-B)",
    "self._apply_sr_gate(": "S/R 게이트 (R2-B)",
    "self._apply_reversal_gate(": "G-REVERSAL 게이트 (R2-B)",
    "self._apply_regime_side_gate(": "regime 방향대칭 (R2-B)",
    "self._apply_regime_engine_gate(": "regime-engine fit (R2-B)",
    "self._apply_setup_quality_gate(": "setup_quality (R2-B)",
    "self._apply_over_extension_gate(": "끝물 FOMO 게이트 (R7 추출, 2026-06-22)",
    "self._apply_fee_edge_gate(": "fee 손익분기 게이트 (R7 추출, 2026-06-22)",
    "self._apply_low_vol_gate(": "저변동 진입충분성 게이트 (R7 추출, 2026-06-22)",
    # R2-B submit: 발주 후 부수효과 헬퍼(드롭=learning 귀속 누락[S1]/측정 누락).
    "self._log_entry_trade(": "trade_logger 진입후크 = learning attribution join (R2-B submit)",
    "self._log_maker_shadow(": "maker shadow 측정 (R2-B submit)",
    "self._run_entry_llm_sanity(": "LLM entry sanity fire-and-forget (R2-B submit)",
}


def _src() -> str:
    return _EXECUTOR.read_text(encoding="utf-8", errors="ignore")


@pytest.mark.parametrize("gate", sorted(ENTRY_GATES))
def test_entry_gate_present(gate):
    """진입 게이트가 executor 에 존재 — R2 추출이 드롭/우회하면 실패."""
    assert gate in _src(), (
        f"진입 게이트 '{gate}'({ENTRY_GATES[gate]})가 executor 에서 사라짐 — "
        f"R2 추출이 게이트를 드롭/우회함(자본보호·파산선 위험)."
    )


@pytest.mark.parametrize("call", sorted(EXTRACTED_STAGE_CALLS))
def test_extracted_stage_called(call):
    """R2-B 추출 stage 의 호출부가 _execute_signal_locked 에 살아있는지(추출 후 호출 누락 방지)."""
    assert call in _src(), (
        f"추출 stage 호출 '{call}'({EXTRACTED_STAGE_CALLS[call]})가 사라짐 — "
        f"extract-method 후 호출부 누락 = 해당 stage 가 진입경로에서 실행 안 됨."
    )


def test_structural_stop_stage_precedes_stop_floor_stage():
    """F14: 진입경로에서 _apply_structural_stop_stage 호출이 _apply_stop_floor_stage 호출보다 앞
    (구조 SL widen → 그 위에 최소거리 floor). 순서가 뒤집히면 sl_basis last-writer 체인(structural→floor,
    basis.py)과 어긋난다. 기존 presence-only pin(EXTRACTED_STAGE_CALLS) 강화 = 순서까지 고정."""
    src = _src()
    i_struct = src.find("self._apply_structural_stop_stage(")
    i_floor = src.find("self._apply_stop_floor_stage(")
    assert i_struct != -1 and i_floor != -1, "두 stage 호출부가 모두 존재해야 함."
    assert i_struct < i_floor, (
        "structural_stop stage 가 stop_floor stage 보다 먼저 호출돼야 함 — 순서 역전 시 "
        "sl_basis 체인(structural→floor)·이중 widen 회귀."
    )


def test_entry_paths_route_through_execute_signal():
    """5 진입경로(scan/WS/Tier1/main.py/scenario)가 executor.execute_signal 또는 scenario_fire 경유."""
    paths = {
        "bot.py": "WS 1m + loops + 오케스트레이션",
        "bot_scan.py": "scan core (→_maybe_scenario_pass→scenario 게이트)",  # P8 Tier5b: scan core 이동
        "engine/execute/execution/tier1_dispatcher.py": "Tier1 fast-path",  # P6: signal→execution 이동
        "main.py": "--once CLI",
        "trade/strategy/scenario/fire.py": "zone scenario",  # Wave 2 S1: decide/scenario→trade/strategy/scenario 이주
    }
    # scan core 는 _maybe_scenario_pass 로 scenario 게이트(→build_scenario_signal/execute_signal)를 경유한다.
    for rel, desc in paths.items():
        p = ROOT / rel
        if not p.exists():
            continue
        src = p.read_text(encoding="utf-8", errors="ignore")
        assert (
            ("execute_signal" in src)
            or ("build_scenario_signal" in src)
            or ("_maybe_scenario_pass" in src)
        ), (
            f"진입경로 {rel}({desc})가 execute_signal/scenario 관문을 경유하지 않음 — "
            f"게이트 우회 경로 위험."
        )
