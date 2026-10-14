"""Final one-shot held-out validation (EXPLICIT command only).

Usage:
  run_final.py --candidate A1 --freeze    # freeze manifest (no execution)
  run_final.py --candidate A1             # verify + execute EXACTLY once

Second execution, missing manifest, or any hash drift refuses without running.
Result is appended to alpha/ledger.json under "final_validation" only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.lab.strategy_campaign_bt.adapters.c_e1 import c_e1_signals
from research.lab.strategy_campaign_bt.alpha import candidates as cand
from research.lab.strategy_campaign_bt.alpha import validate as V
from research.lab.strategy_campaign_bt.alpha.parity import require_parity
from research.lab.strategy_campaign_bt.alpha.pipeline import (
    LAB_ROOT, LEDGER_FILE, holdout_segment)
from research.lab.strategy_campaign_bt.config import LabConfig
from research.lab.strategy_campaign_bt.data.causal import detect_pivots
from research.lab.strategy_campaign_bt.data.real_data import dataset_id, load_all
from research.lab.strategy_campaign_bt.experiments.portfolio import run_portfolio
from research.lab.strategy_campaign_bt.validation import holdout_lock as lock

FINAL_ONLY = {"A1", "A2", "A3"}  # A4 is a probe, never a final candidate


def params_hash(cfg: LabConfig, cid: str) -> str:
    spec = next(s for s in cand.CANDIDATE_REGISTRY if s.cid == cid)
    canon = {"candidate": [spec.cid, spec.name, spec.version, spec.hypothesis],
             "ce1": [cfg.ce1.trend_window, cfg.ce1.pullback_window,
                     cfg.ce1.resume_epsilon_bps, cfg.ce1.version],
             "costs": [cfg.costs.fee_bps, cfg.costs.slippage_bps,
                       cfg.costs.funding_per_bar],
             "splits": [cfg.splits.train, cfg.splits.val, cfg.splits.test,
                        cfg.splits.holdout],
             "engine": "E0-equivalent, qty=1.0, max_open_positions=6"}
    return hashlib.sha256(json.dumps(canon, sort_keys=True).encode()).hexdigest()


def evaluate_holdout(cfg: LabConfig, cid: str) -> dict:
    require_parity()
    ds = load_all()
    did = dataset_id()
    per_asset: dict = {}
    c1_sig_all: dict = {}
    cand_sig_all: dict = {}
    for a, d in ds.items():
        bars = d.bars
        ho = holdout_segment(bars, cfg)
        ho_idx = {b.idx for b in ho}
        piv = detect_pivots(bars)
        c1 = [s for s in c_e1_signals(bars, piv, cfg.ce1, side="BOTH")
              if s.bar_idx in ho_idx]
        gen = {"A1": lambda b: cand.a1_sweep_fade(b, piv),
               "A2": cand.a2_squeeze_break,
               "A3": cand.a3_shock_fade}[cid]
        cs = [s for s in gen(bars) if s.bar_idx in ho_idx]
        st = V.standalone(ho, cs, cfg)
        per_asset[a] = {"ev": st["ev"], "n": st["summary"]["count"],
                        "wr": st["summary"]["win_rate"], "fees": st["fees"]}
        c1_sig_all[("C1", a)] = c1
        cand_sig_all[(cid, a)] = cs
    pf = run_portfolio({a: holdout_segment(d.bars, cfg) for a, d in ds.items()},
                       {**c1_sig_all, **cand_sig_all}, cfg)
    return {"candidate": cid, "dataset_id": did, "evidence": "REAL_RESEARCH",
            "per_asset": per_asset,
            "portfolio": {"ev": pf.ev, "counts": pf.counts, "fees": pf.fees,
                          "trades": len(pf.trades)}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--freeze", action="store_true")
    args = ap.parse_args()
    if args.candidate not in FINAL_ONLY:
        print(f"refusing: {args.candidate} is not a final-validation candidate")
        return 2
    cfg = LabConfig()
    spec = next(s for s in cand.CANDIDATE_REGISTRY if s.cid == args.candidate)
    ph, did = params_hash(cfg, args.candidate), dataset_id()
    if args.freeze:
        try:
            m = lock.freeze_manifest(args.candidate, spec.version, ph, did)
        except lock.HoldoutLockError as e:
            print(f"refusing freeze: {e}")
            return 3
        print(f"manifest frozen: {m['manifest_hash'][:16]} "
              f"code={m['code_hash'][:16]} (no execution performed)")
        return 0
    try:
        result = lock.run_final_once(
            lock.DEFAULT_MANIFEST, lock.DEFAULT_LOCK, ph, did,
            lambda: evaluate_holdout(cfg, args.candidate))
    except lock.HoldoutLockError as e:
        print(f"refusing final validation: {e}")
        return 3
    ledger = json.loads(LEDGER_FILE.read_text()) if LEDGER_FILE.exists() else {}
    ledger["final_validation"] = result
    LEDGER_FILE.write_text(json.dumps(ledger, indent=2, default=str))
    print(f"FINAL {args.candidate}: per-asset " +
          ", ".join(f"{a}: ev={v['ev']:+.2f} n={v['n']}"
                    for a, v in result["per_asset"].items()))
    print(f"FINAL portfolio C1+{args.candidate} ev={result['portfolio']['ev']:+.2f} "
          f"trades={result['portfolio']['trades']}")
    print(f"lock written: {lock.DEFAULT_LOCK}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
