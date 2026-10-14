"""Alpha screening entrypoint — E2E pipeline, TRAIN/VAL/TEST only.

No held-out evaluation here by construction (see run_final.py).
Results: screening ledger (alpha/ledger.json). Status stays screening-only.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.lab.strategy_campaign_bt.alpha.pipeline import run_screening
from research.lab.strategy_campaign_bt.config import LabConfig


def main() -> int:
    ledger = run_screening(LabConfig())
    print("== pooled opportunity map ==")
    for row in ledger["ceiling"]["_pooled_map"]:
        print(f"  #{row['rank']} {row['component']}: uplift={row['uplift']:+.2f} "
              f"candidates={row['candidates']}")
    for cid, crow in ledger["candidates"].items():
        print(f"\n== {cid} {crow['name']} (SCREENING ONLY) ==")
        for a, s in crow["assets"].items():
            print(f"  {a}: TV-E0 ev={s['standalone_ev']:+.2f} n={s['n']} "
                  f"rho={s['rho_vs_c1']:+.3f} 2x={s['cost2x']:+.2f} "
                  f"5x={s['cost5x']:+.2f}")
    print("\n== shared-capital portfolio (final combine evaluation) ==")
    for split, blk in ledger["portfolio"].items():
        b = blk["C1_only"]
        print(f"  {split} C1_only ev={b['ev']:+.2f} "
              f"mult={b['curve']['terminal_multiple']:.4f} "
              f"CAGR={b['curve']['cagr']:.3f} mdd={b['curve']['mdd']:.3f} "
              f"skip_exp={b['counts']['skipped_exposure']} "
              f"skip_conf={b['counts']['skipped_conflict']}")
        for cid, r in blk["combined"].items():
            print(f"  {split} C1+{cid} ev={r['ev']:+.2f} "
                  f"mult={r['curve']['terminal_multiple']:.4f} "
                  f"CAGR={r['curve']['cagr']:.3f} mdd={r['curve']['mdd']:.3f}")
    print(f"\nstatus: {ledger['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
