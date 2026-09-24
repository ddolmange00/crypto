#!/usr/bin/env python3
"""golden primitive ``venue_qty_filter`` (I29 C60-03) — Arm A stepSize 양자화(snap 1e-9)·최소 수량/명목 필터.

레거시: ``risk/models.py::VenueBracket.{quantize_quantity, meets_venue_minimums}``. 양자화 입력은 float 기원이라
``quantity_f64b``(정확한 비트)로 싣는다 — v3 ``quantize_from_f64_snap``(crypto-py) 전용 의미(ARCH §5-2).
실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_venue_qty_filter.py``
"""

from __future__ import annotations

import math
import sys
from datetime import timedelta
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.research.golden_export_harness import (
    e8_to_float,
    f64b,
    float_to_e8_exact,
    golden_case,
    run_exporter,
    us_to_datetime,
)

PRIMITIVE = "venue_qty_filter"
QUANTIZE = "risk/models.py::VenueBracket.quantize_quantity"
MINIMUMS = "risk/models.py::VenueBracket.meets_venue_minimums"
AS_OF_US = 1_758_758_400_000_000

# (case_id, quantity float, step_e8)
QUANTIZE_CASES = (
    ("exact_multiple", 0.015, 100_000),
    ("ieee_noise_below_multiple_snaps_up", 2.9999999999999996, 100_000),
    ("genuine_shortfall_truncates", 2.9994, 100_000),
    ("sub_step_is_zero", 0.0009, 100_000),
    ("tenth_step", 1234.56789, 10_000_000),
    ("unit_step_integral", 7.0, 100_000_000),
    ("snap_boundary_exactly_1e_9_below", 6.999999999, 100_000_000),
    ("snap_boundary_just_outside", 6.999999998, 100_000_000),
    ("hundredth_step", 0.5000000001, 1_000_000),
    ("large_quantity_fine_step", 12345678.9, 100_000),
    ("tiny_positive_is_zero", 1e-9, 100_000),
    ("zero_is_zero", 0.0, 100_000),
    ("negative_is_zero", -1.0, 100_000),
    ("nan_is_zero", math.nan, 100_000),
    ("inf_is_zero", math.inf, 100_000),
)

# (case_id, quantity_e8, reference_price_e8, step_e8, min_qty_e8, min_notional_e8)
MINIMUM_CASES = (
    ("both_clear", 200_000, 3_000_000_000_000, 100_000, 100_000, 5_000_000_000),
    ("exact_min_notional_boundary_admitted", 100_000, 5_000_000_000_000, 100_000, 100_000, 5_000_000_000),
    ("just_below_min_notional", 100_000, 4_999_999_000_000, 100_000, 100_000, 5_000_000_000),
    ("below_min_quantity", 90_000, 10_000_000_000_000, 10_000, 100_000, 5_000_000_000),
    ("exact_min_quantity_boundary_admitted", 100_000, 10_000_000_000_000, 100_000, 100_000, 5_000_000_000),
    ("eth_min_notional_20", 700_000, 315_025_000_000, 100_000, 100_000, 2_000_000_000),
    ("eth_below_min_notional_20", 600_000, 315_025_000_000, 100_000, 100_000, 2_000_000_000),
    ("zero_quantity", 0, 3_000_000_000_000, 100_000, 100_000, 5_000_000_000),
    ("zero_reference_price", 200_000, 0, 100_000, 100_000, 5_000_000_000),
)


def _bracket(step_e8: int, min_qty_e8: int, min_notional_e8: int):
    from auto_trade.risk.models import VenueBracket

    as_of = us_to_datetime(AS_OF_US)
    return VenueBracket(
        symbol="BTCUSDT",
        version="golden-v1",
        max_notional=1_000_000_000.0,
        max_leverage=20,
        maintenance_margin_rate=0.004,
        maintenance_amount=0.0,
        margin_mode="isolated",
        as_of=as_of,
        expires_at=as_of + timedelta(hours=1),
        step_size=e8_to_float(step_e8),
        min_quantity=e8_to_float(min_qty_e8),
        min_notional=e8_to_float(min_notional_e8),
    )


def build_cases() -> List[Dict[str, object]]:
    cases: List[Dict[str, object]] = []
    for case_id, quantity, step in QUANTIZE_CASES:
        bracket = _bracket(step, step, 5_000_000_000)
        result = bracket.quantize_quantity(quantity)
        payload = {"quantity_f64b": f64b(quantity), "quantity_repr": repr(quantity), "step_size_e8": step}
        expected = {"quantity_e8": float_to_e8_exact(result)}
        cases.append(golden_case(PRIMITIVE, f"quantize_{case_id}", QUANTIZE, payload, expected, "exact"))
    for case_id, quantity, price, step, min_qty, min_notional in MINIMUM_CASES:
        bracket = _bracket(step, min_qty, min_notional)
        admitted = bracket.meets_venue_minimums(e8_to_float(quantity), e8_to_float(price))
        payload = {
            "quantity_e8": quantity,
            "reference_price_e8": price,
            "step_size_e8": step,
            "min_quantity_e8": min_qty,
            "min_notional_e8": min_notional,
        }
        cases.append(
            golden_case(PRIMITIVE, f"minimums_{case_id}", MINIMUMS, payload, {"admitted": admitted}, "exact")
        )
    return cases


if __name__ == "__main__":
    raise SystemExit(run_exporter(PRIMITIVE, build_cases))
