#!/usr/bin/env python3
"""golden primitive ``isolated_liquidation_price`` (I29 C60-05) — Arm A 격리 증거금 청산가.

레거시: ``risk/liquidation.py::projected_liquidation_price`` (유지증거금 정액 생략 = v3 mmr_cum 0 단일 티어).
증거금은 레거시 호출자 규약대로 ``m = q·P / L`` 를 f64로 계산해 넣고(``margin_f64b``), v3 는 같은 L에서
정수 계산한다. MMR = STRATEGY RISK-00 §3 ``mmr_table.v1`` 값.
실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_isolated_liquidation_price.py``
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

PRIMITIVE = "isolated_liquidation_price"
SYMBOL = "risk/liquidation.py::projected_liquidation_price"
MMR_E8 = {"BTC": 400_000, "ETH": 500_000, "SOL": 1_000_000, "XRP": 600_000, "BNB": 1_000_000}

# (case_id, side, entry_e8, qty_e8, leverage, mmr_e8)
CASES = (
    ("btc_long_l10", "LONG", 6_425_050_000_000, 1_500_000, 10, MMR_E8["BTC"]),
    ("btc_short_l10", "SHORT", 6_425_050_000_000, 1_500_000, 10, MMR_E8["BTC"]),
    ("btc_long_l1_is_zero", "LONG", 6_425_050_000_000, 1_500_000, 1, MMR_E8["BTC"]),
    ("btc_short_l1", "SHORT", 6_425_050_000_000, 1_500_000, 1, MMR_E8["BTC"]),
    ("btc_long_l10_mmr_zero", "LONG", 6_425_050_000_000, 1_500_000, 10, 0),
    ("eth_long_l5", "LONG", 315_025_000_000, 25_000_000, 5, MMR_E8["ETH"]),
    ("eth_short_l20", "SHORT", 315_025_000_000, 25_000_000, 20, MMR_E8["ETH"]),
    ("sol_long_l3", "LONG", 14_537_000_000, 350_000_000, 3, MMR_E8["SOL"]),
    ("sol_short_l10", "SHORT", 14_537_000_000, 350_000_000, 10, MMR_E8["SOL"]),
    ("xrp_long_l10", "LONG", 51_230_000, 100_000_000_000, 10, MMR_E8["XRP"]),
    ("xrp_short_l2", "SHORT", 51_230_000, 100_000_000_000, 2, MMR_E8["XRP"]),
    ("bnb_long_l20", "LONG", 59_010_000_000, 50_000_000, 20, MMR_E8["BNB"]),
    ("bnb_short_l5", "SHORT", 59_010_000_000, 50_000_000, 5, MMR_E8["BNB"]),
    # 합산(blended) 좌표: 부모 2@100 + ADD 6@90 → 평단 92.5 · 8개 · L4 (risk/management.py 합산 청산가 사례)
    ("blended_long_l4", "LONG", 9_250_000_000, 800_000_000, 4, MMR_E8["BTC"]),
    ("blended_short_l4", "SHORT", 9_250_000_000, 800_000_000, 4, MMR_E8["BTC"]),
    ("reject_mmr_one", "LONG", 6_425_050_000_000, 1_500_000, 10, 100_000_000),
    ("reject_zero_quantity", "SHORT", 6_425_050_000_000, 0, 10, MMR_E8["BTC"]),
)


def build_cases() -> List[Dict[str, object]]:
    from auto_trade.risk.liquidation import projected_liquidation_price
    from auto_trade.strategies.models import Side

    cases: List[Dict[str, object]] = []
    for case_id, side, entry, qty, leverage, mmr in CASES:
        entry_f = e8_to_float(entry)
        qty_f = e8_to_float(qty)
        margin = qty_f * entry_f / leverage
        payload = {
            "side": side,
            "entry_price_e8": entry,
            "quantity_e8": qty,
            "leverage": leverage,
            "mmr_rate_e8": mmr,
            "margin_f64b": f64b(margin),
            "maintenance_amount_e8": 0,
        }
        price, error = capture(
            lambda: projected_liquidation_price(
                side=Side[side],
                entry_price=entry_f,
                quantity=qty_f,
                margin=margin,
                bracket_mmr=e8_to_float(mmr),
            )
        )
        if error:
            cases.append(golden_case(PRIMITIVE, case_id, SYMBOL, payload, error, "reject"))
            continue
        expected = {
            "liquidation_price_f64b": f64b(price),
            "liquidation_price_e8_round": float_to_e8_round(price),
        }
        cases.append(golden_case(PRIMITIVE, case_id, SYMBOL, payload, expected, "e8_round"))
    # 증거금 0(레버리지 무한) — 레거시 입력 검증이 거부한다.
    zero_margin = {
        "side": "LONG",
        "entry_price_e8": 6_425_050_000_000,
        "quantity_e8": 1_500_000,
        "leverage": None,
        "mmr_rate_e8": MMR_E8["BTC"],
        "margin_f64b": f64b(0.0),
        "maintenance_amount_e8": 0,
    }
    _, error = capture(
        lambda: projected_liquidation_price(
            side=Side.LONG,
            entry_price=e8_to_float(6_425_050_000_000),
            quantity=e8_to_float(1_500_000),
            margin=0.0,
            bracket_mmr=e8_to_float(MMR_E8["BTC"]),
        )
    )
    if error is None:
        raise AssertionError("legacy accepted a zero margin")
    cases.append(golden_case(PRIMITIVE, "reject_zero_margin", SYMBOL, zero_margin, error, "reject"))
    return cases


if __name__ == "__main__":
    raise SystemExit(run_exporter(PRIMITIVE, build_cases))
