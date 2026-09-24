#!/usr/bin/env python3
"""golden primitive ``add_risk_gate`` (I29 C60-07·C60-05, I30 C70-04) — Arm A 위험 증가(ADD) 거절 축.

레거시: ``risk/management.py::evaluate_management_intent``. 대조군(허용) 1벌에서 한 축씩만 교란해 레거시 거절
사유를 동결한다(``deny_superset``). 허용 사례의 수량·사이징(레거시 min-combine·F4 R 순감)은 v3 RISK-00과 달라
동결하지 않는다(``control``). 대조군 수치 = ``tests/auto_trade/risk/test_management_intent.py`` 픽스처와 같은 값
(부모 2@100 · stop 80 · L4 · ADD 밴드 90~100 · 자산 10,000); 레거시 전용 입력(edge·feasibility·RiskLimits)은
``input.legacy_fixture`` 이름으로만 싣는다.
실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_add_risk_gate.py``
"""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.research.golden_export_harness import (
    datetime_to_us,
    e8_to_float,
    golden_case,
    run_exporter,
    us_to_datetime,
)

PRIMITIVE = "add_risk_gate"
SYMBOL = "risk/management.py::evaluate_management_intent"
NOW_US = 1_784_203_320_000_000  # 2026-07-16T12:02:00Z (레거시 테스트 픽스처 시각)
E8 = 100_000_000


def _long_base() -> Dict[str, object]:
    return {
        "side": "LONG",
        "symbol": "BTCUSDT",
        "position": {
            "open_quantity_e8": 2 * E8,
            "entry_price_e8": 100 * E8,
            "current_stop_e8": 80 * E8,
            "leverage": 4,
            "position_version": 7,
            "consumed_leg_ids": [],
            "unknown_order_count": 0,
        },
        "intent": {
            "add_band_e8": [90 * E8, 100 * E8],
            "position_version": 7,
            "planned_add_leg_id": "add-leg-2",
            "created_at_us": NOW_US - 1_000_000,
            "expires_at_us": NOW_US + 60_000_000,
        },
        "portfolio": {
            "equity_e8": 10_000 * E8,
            "protection_debt_quantity_e8": 0,
            "kill_entries": False,
            "allowed_symbols": ["BTCUSDT"],
            "parent_row": {"quantity_e8": 2 * E8, "stop_price_e8": 80 * E8, "leverage": 4, "position_version": 7},
        },
        "bracket": {"maintenance_margin_rate_e8": 400_000, "maintenance_amount_e8": 0},
        "legacy_fixture": "risk_add_gate_default",
        "now_us": NOW_US,
    }


def _short_base() -> Dict[str, object]:
    base = _long_base()
    base["side"] = "SHORT"
    base["position"] = dict(base["position"], current_stop_e8=120 * E8)
    base["intent"] = dict(base["intent"], add_band_e8=[100 * E8, 110 * E8])
    base["portfolio"] = dict(
        base["portfolio"], parent_row=dict(base["portfolio"]["parent_row"], stop_price_e8=120 * E8)
    )
    return base


def _with(base: Dict[str, object], **sections: Dict[str, object]) -> Dict[str, object]:
    out = dict(base)
    for key, patch in sections.items():
        if isinstance(out.get(key), dict) and isinstance(patch, dict):
            out[key] = dict(out[key], **patch)
        else:
            out[key] = patch
    return out


def _blended_long() -> Dict[str, object]:
    base = _long_base()
    return _with(
        base,
        position={"open_quantity_e8": 200 * E8, "current_stop_e8": 90 * E8, "leverage": 20},
        intent={"add_band_e8": [9_050_000_000, 91 * E8]},
        portfolio={"parent_row": {"quantity_e8": 200 * E8, "stop_price_e8": 90 * E8, "leverage": 20, "position_version": 7}},
        legacy_fixture="risk_add_gate_blended_liquidation",
    )


def _blended_short() -> Dict[str, object]:
    base = _short_base()
    return _with(
        base,
        position={"open_quantity_e8": 200 * E8, "current_stop_e8": 110 * E8, "leverage": 20},
        intent={"add_band_e8": [109 * E8, 10_950_000_000]},
        portfolio={"parent_row": {"quantity_e8": 200 * E8, "stop_price_e8": 110 * E8, "leverage": 20, "position_version": 7}},
        legacy_fixture="risk_add_gate_blended_liquidation",
    )


def _cases() -> List[Tuple[str, Dict[str, object], str]]:
    long_base, short_base = _long_base(), _short_base()
    return [
        ("control_long_allowed", long_base, "control"),
        ("protection_debt", _with(long_base, portfolio={"protection_debt_quantity_e8": 10_000_000}), "deny_superset"),
        ("kill_entries", _with(long_base, portfolio={"kill_entries": True}), "deny_superset"),
        ("unknown_orders", _with(long_base, position={"unknown_order_count": 1}), "deny_superset"),
        (
            "unprotected_position",
            _with(long_base, position={"current_stop_e8": None},
                  portfolio={"parent_row": dict(long_base["portfolio"]["parent_row"], stop_price_e8=None)}),
            "deny_superset",
        ),
        (
            "add_band_crosses_stop",
            _with(long_base, position={"current_stop_e8": 9_950_000_000},
                  intent={"add_band_e8": [99 * E8, 101 * E8]},
                  portfolio={"parent_row": dict(long_base["portfolio"]["parent_row"], stop_price_e8=9_950_000_000)}),
            "deny_superset",
        ),
        ("stale_position_version", _with(long_base, position={"position_version": 6}), "deny_superset"),
        ("consumed_leg", _with(long_base, position={"consumed_leg_ids": ["add-leg-2"]}), "deny_superset"),
        ("symbol_not_allowed", _with(long_base, portfolio={"allowed_symbols": ["ETHUSDT"]}), "deny_superset"),
        (
            "intent_expired",
            _with(long_base, intent={"created_at_us": NOW_US - 10_000_000, "expires_at_us": NOW_US - 5_000_000}),
            "deny_superset",
        ),
        ("blended_liquidation_buffer_long", _blended_long(), "deny_superset"),
        (
            "accumulated_debt_kill_unknown",
            _with(long_base, position={"unknown_order_count": 1},
                  portfolio={"protection_debt_quantity_e8": 10_000_000, "kill_entries": True}),
            "deny_superset",
        ),
        ("control_short_allowed", short_base, "control"),
        ("protection_debt_short", _with(short_base, portfolio={"protection_debt_quantity_e8": 10_000_000}), "deny_superset"),
        ("kill_entries_short", _with(short_base, portfolio={"kill_entries": True}), "deny_superset"),
        (
            "add_band_crosses_stop_short",
            _with(short_base, position={"current_stop_e8": 10_050_000_000},
                  intent={"add_band_e8": [99 * E8, 101 * E8]},
                  portfolio={"parent_row": dict(short_base["portfolio"]["parent_row"], stop_price_e8=10_050_000_000)}),
            "deny_superset",
        ),
        ("blended_liquidation_buffer_short", _blended_short(), "deny_superset"),
    ]


def _px(value: Optional[int]) -> Optional[float]:
    return None if value is None else e8_to_float(value)


def _evaluate(spec: Dict[str, object]):
    """레거시 테스트 픽스처와 같은 값으로 ADD 게이트 입력을 조립해 평가한다."""
    from auto_trade.position.intent import ManageIntent
    from auto_trade.risk.management import (
        evaluate_management_intent,
        expected_manage_intent_payload_digest,
    )
    from auto_trade.risk.models import (
        OpenPositionContext,
        PortfolioRiskSnapshot,
        PositionRisk,
        RiskLimits,
        VenueBracket,
    )
    from auto_trade.setup.edge import CellKey, EdgeEstimate
    from auto_trade.setup.feasibility import ExecutionFeasibility, FeasibilityQuality
    from auto_trade.strategies.models import Side

    now = us_to_datetime(spec["now_us"])
    side = Side[spec["side"]]
    position, intent_spec, portfolio_spec = spec["position"], spec["intent"], spec["portfolio"]
    cell_key = CellKey(strategy_id="A_pullback_swing", regime="trend", side=side, style="swing")
    intent = ManageIntent(
        manage_intent_id="mngi-00000000000000000001",
        payload_digest="digest-recomputed-below",
        decision_id="decision-1",
        idempotency_key="idem-1",
        position_id="position-1",
        position_version=intent_spec["position_version"],
        scenario_id="scenario-1",
        leg_id="leg-1",
        planned_add_leg_id=intent_spec["planned_add_leg_id"],
        symbol=spec["symbol"],
        side=side,
        cell_key=cell_key,
        add_band=tuple(e8_to_float(v) for v in intent_spec["add_band_e8"]),
        created_at=us_to_datetime(intent_spec["created_at_us"]),
        expires_at=us_to_datetime(intent_spec["expires_at_us"]),
    )
    intent = replace(intent, payload_digest=expected_manage_intent_payload_digest(intent))
    context = OpenPositionContext(
        position_id="position-1",
        position_version=position["position_version"],
        symbol=spec["symbol"],
        side=side,
        open_quantity=e8_to_float(position["open_quantity_e8"]),
        entry_price=e8_to_float(position["entry_price_e8"]),
        current_stop=_px(position["current_stop_e8"]),
        leverage=float(position["leverage"]),
        consumed_leg_ids=tuple(position["consumed_leg_ids"]),
        unknown_order_count=position["unknown_order_count"],
    )
    edge = EdgeEstimate(
        strategy_id="A_pullback_swing", scenario_id="scenario-1", regime="trend", side=side,
        style="swing", graduated=True, calibration_band="B", liquidity_state="normal", n_eff=100.0,
        gross_r_mean=1.2, cost_r=0.1, funding_r=0.0, net_r_mean=1.1, net_r_lcb=1.0, gross_r_lcb=1.2,
        cost_r_tail=0.2, capacity_notional=100_000.0, calibrated_at=now - timedelta(days=1),
        expires_at=now + timedelta(hours=1), model_version="edge-v1",
        provenance=("locked-walk-forward",),
    )
    feasibility = ExecutionFeasibility(
        scenario_id="scenario-1", as_of=now - timedelta(seconds=1),
        expires_at=now + timedelta(seconds=30), liquidity_state="normal", spread_r=0.01,
        expected_impact_r=0.02, impact_tail_r=0.05, fill_probability=0.8,
        adverse_selection_r=0.02, participation_cap=0.1, capacity_notional=100_000.0,
        assumed_notional=100_000.0, latency_budget_ms=500, gap_through_r=0.1, cancel_risk=0.05,
        quality=FeasibilityQuality.VALID, provenance=("public-depth-replay",), r_denominator_quote=1.0,
    )
    parent = portfolio_spec["parent_row"]
    portfolio = PortfolioRiskSnapshot(
        version=3, as_of=now, equity=e8_to_float(portfolio_spec["equity_e8"]), available_balance=8_000.0,
        daily_pnl=0.0, drawdown_fraction=0.0,
        positions=(
            PositionRisk(
                position_id="position-1", position_version=parent["position_version"],
                symbol=spec["symbol"], side=side, quantity=e8_to_float(parent["quantity_e8"]),
                entry_price=e8_to_float(position["entry_price_e8"]),
                mark_price=e8_to_float(position["entry_price_e8"]),
                stop_price=_px(parent["stop_price_e8"]), leverage=parent["leverage"],
                correlation_cluster="btc-beta",
            ),
        ),
        reservations=(), kill_entries=portfolio_spec["kill_entries"], kill_epoch=4,
        allowed_symbols=frozenset(portfolio_spec["allowed_symbols"]), bracket_version="brackets-v1",
        health_version="health-v1", correlation_clusters={"BTCUSDT": "btc-beta"},
        protection_debt_quantity=e8_to_float(portfolio_spec["protection_debt_quantity_e8"]),
    )
    bracket = VenueBracket(
        symbol="BTCUSDT", version="brackets-v1", max_notional=1_000_000.0, max_leverage=20,
        maintenance_margin_rate=e8_to_float(spec["bracket"]["maintenance_margin_rate_e8"]),
        maintenance_amount=e8_to_float(spec["bracket"]["maintenance_amount_e8"]), margin_mode="isolated",
        as_of=now - timedelta(minutes=1), expires_at=now + timedelta(hours=1),
        step_size=0.001, min_quantity=0.001, min_notional=5.0,
    )
    if spec["legacy_fixture"] == "risk_add_gate_blended_liquidation":
        limits = RiskLimits(
            max_trade_risk_fraction=0.25,
            style_base_r={"scalp": 0.005, "day": 0.25, "swing": 0.21},
            max_portfolio_heat_fraction=0.9,
            max_cluster_heat_fraction=0.9,
            max_total_margin_fraction=1.0,
            max_symbol_notional_fraction=100.0,
            max_leverage=25,
        )
    else:
        limits = RiskLimits()
    return evaluate_management_intent(
        intent, context, edge, feasibility, portfolio, bracket, limits, now
    )


def build_cases() -> List[Dict[str, object]]:
    cases: List[Dict[str, object]] = []
    for case_id, spec, compare in _cases():
        decision = _evaluate(spec)
        allowed = bool(decision.allowed)
        if compare == "control" and not allowed:
            raise AssertionError(f"{case_id}: control fixture must be allowed, got {decision.reasons}")
        if compare == "deny_superset" and allowed:
            raise AssertionError(f"{case_id}: expected a legacy denial")
        expected = {"allowed": allowed, "reasons": list(decision.reasons)}
        cases.append(golden_case(PRIMITIVE, case_id, SYMBOL, spec, expected, compare))
    return cases


if __name__ == "__main__":
    raise SystemExit(run_exporter(PRIMITIVE, build_cases))
