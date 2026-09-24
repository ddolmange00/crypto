#!/usr/bin/env python3
"""golden primitive ``net_breakeven_line`` (I30 C70-02·C70-10) — Arm A 순손익분기선 닫힌 식.

레거시: ``position/payoff.py::net_breakeven_price`` — 편도 비용 f = 왕복 비용/2 를 양 다리에 대칭으로 물린
X = E(1+f)/(1−f)(롱) · E(1−f)/(1+f)(숏). v3 규칙 C 문턱 ``평단 + c_rt``·절제 ⑦ B 가 이 선을 쓸 때
f_m = f_t = f, slip = 0 에서 같은 값이어야 한다.
실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_net_breakeven_line.py``
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.research.golden_export_harness import (
    capture,
    e8_to_float,
    f64b,
    float_to_e8_round,
    golden_case,
    run_exporter,
)

PRIMITIVE = "net_breakeven_line"
SYMBOL = "position/payoff.py::net_breakeven_price"
LEGACY_FEE_E8 = 100_000  # PayoffConfig.round_trip_fee_fraction 기본 0.0010 (cost >= fee 검증용)

# (case_id, side, entry_e8, round_trip_cost_e8)
CASES = (
    ("btc_long_live_cost", "LONG", 6_425_050_000_000, 120_000),
    ("btc_short_live_cost", "SHORT", 6_425_050_000_000, 120_000),
    ("eth_long_fee_only", "LONG", 315_025_000_000, 100_000),
    ("eth_short_fee_only", "SHORT", 315_025_000_000, 100_000),
    ("sol_long_maker_both", "LONG", 14_537_000_000, 40_000),
    ("sol_short_maker_both", "SHORT", 14_537_000_000, 40_000),
    ("xrp_long_live_cost", "LONG", 51_230_000, 120_000),
    ("xrp_short_live_cost", "SHORT", 51_230_000, 120_000),
    ("bnb_long_high_cost", "LONG", 59_010_000_000, 200_000),
    ("bnb_short_high_cost", "SHORT", 59_010_000_000, 200_000),
    ("unit_long_extreme_cost", "LONG", 100_000_000, 1_000_000),
    ("unit_short_extreme_cost", "SHORT", 100_000_000, 1_000_000),
    ("reject_cost_not_below_one", "LONG", 6_425_050_000_000, 100_000_000),
)


def build_cases() -> List[Dict[str, object]]:
    from auto_trade.position.payoff import PayoffConfig, net_breakeven_price
    from auto_trade.strategies.models import Side

    cases: List[Dict[str, object]] = []
    for case_id, side, entry, cost in CASES:
        payload = {
            "side": side,
            "entry_price_e8": entry,
            "round_trip_cost_rate_e8": cost,
            "entry_leg_cost_rate": "round_trip_cost_rate/2",
            "exit_leg_cost_rate": "round_trip_cost_rate/2",
            "slip_e8": 0,
        }

        def compute():
            config = PayoffConfig(
                round_trip_fee_fraction=e8_to_float(min(LEGACY_FEE_E8, cost)),
                round_trip_cost_fraction=e8_to_float(cost),
            )
            return net_breakeven_price(Side[side], e8_to_float(entry), config)

        line, error = capture(compute)
        if error:
            cases.append(golden_case(PRIMITIVE, case_id, SYMBOL, payload, error, "reject"))
            continue
        expected = {"line_f64b": f64b(line), "line_e8_round": float_to_e8_round(line)}
        cases.append(golden_case(PRIMITIVE, case_id, SYMBOL, payload, expected, "e8_round"))
    return cases


if __name__ == "__main__":
    raise SystemExit(run_exporter(PRIMITIVE, build_cases))
