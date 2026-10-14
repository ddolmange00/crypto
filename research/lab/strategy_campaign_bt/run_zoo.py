"""Zoo Phase 1 screening entrypoint — TRAIN/VAL/TEST only, RESEARCH/PROVISIONAL.

No held-out evaluation here by construction (see validation/holdout_lock.py
+ run_final.py; the new untouched OOS stays closed until Phase-1 freeze).
Writes alpha/zoo/ledger_zoo.json + prints the Alpha Matrix.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.lab.strategy_campaign_bt.alpha.zoo.matrix import build_matrix
from research.lab.strategy_campaign_bt.alpha.zoo.runner import ZOO_LEDGER_FILE, run_zoo
from research.lab.strategy_campaign_bt.config import LabConfig


def main() -> int:
    ledger = run_zoo(LabConfig())
    matrix = build_matrix(ledger)
    cols = matrix["columns"]
    print(" | ".join(cols))
    for r in matrix["rows"]:
        print(" | ".join(str(r[c]) for c in cols))
    print("\n-- pooled --")
    for p in matrix["pooled"]:
        print(p)
    print("\n-- combos (distinct PnL sources, rule-gated) --")
    for c in matrix["combos"]:
        print(c)
    print(f"\nstatus: {matrix['status']}")
    print(f"ledger: {ZOO_LEDGER_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
