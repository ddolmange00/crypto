"""C-E1 golden parity gate.

Scope fact (searched 2026-09-16, range: repo minus research/lab): no executable
production module named C-E1 exists (the two outside hits were byte-fragment
false positives; production analogue family is strategies/trend_resume, which
runs on production MarketFrames — a different input contract, so exact
signal/trade/equity parity against it is not constructible read-only).
The frozen C-E1 specification of record is therefore:
  adapters/c_e1.py + playbooks/pb01.py + config.CE1FrozenParams(c-e1-frozen-v1).

This gate pins that reimplementation to a committed golden vector
(data/c1_golden_v2.json: fixture bars -> signals -> E0 trades -> equity) plus a
source fingerprint of the frozen files. ANY drift — logic edit, param change,
dependency drift in the frozen path — fails parity, and every Lab entrypoint
(run.py, run_alpha.py, run_final.py) calls require_parity() FIRST and refuses
to generate results on mismatch.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

from ..adapters.c_e1 import c_e1_signals
from ..config import CE1FrozenParams, LabConfig
from ..data.causal import detect_pivots
from ..data.models import Bar
from ..experiments.baseline import run

LAB_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_FILE = LAB_ROOT / "data" / "c1_golden_v2.json"

#: Files whose bytes are pinned by the freeze. NEVER edit these without a
#: frozen-spec change procedure (none exists yet — treat any diff as blocking).
FROZEN_FILES = ("adapters/c_e1.py", "playbooks/pb01.py")


class ParityError(RuntimeError):
    pass


def spec_fingerprint() -> dict:
    h = hashlib.sha256()
    for rel in FROZEN_FILES:
        h.update((LAB_ROOT / rel).read_bytes())
    p = CE1FrozenParams()
    return {"files_sha256": h.hexdigest(),
            "params": dataclasses.asdict(p),
            "params_version": p.version}


def _trades_of(res) -> list[dict]:
    closed = sorted(
        (l for c in res.campaigns for l in c.layers if l.exit_time is not None),
        key=lambda l: (l.exit_time, l.layer_id))
    if len(closed) != len(res.layer_stats):
        raise ParityError("trade/stat count diverged in parity build")
    out = []
    for layer, st in zip(closed, res.layer_stats):
        out.append({"entry_idx": layer.entry_time, "side": layer.side,
                    "entry_px": round(layer.entry_price, 6),
                    "exit_idx": layer.exit_time,
                    "exit_px": round(layer.exit_price or 0.0, 6),
                    "pnl": round(st["pnl"], 6),
                    "reason": layer.exit_reason})
    return out


def build_golden(bars: list[Bar]) -> dict:
    cfg = LabConfig()
    pivots = detect_pivots(bars)
    sigs = c_e1_signals(bars, pivots, cfg.ce1, side="BOTH")
    res = run(bars, sigs, cfg, "E0", "BOTH")
    ev = res.ledger.wallet + res.counts.get("mtm", 0.0) - cfg.initial_cash
    return {
        "bars": [[b.open, b.high, b.low, b.close, b.volume] for b in bars],
        "signals": [[s.bar_idx, s.side] for s in sigs],
        "trades": _trades_of(res),
        "fees": round(res.ledger.fees, 6),
        "ev": round(ev, 6),
        "equity": round(res.counts.get("equity", cfg.initial_cash), 6),
        "spec": spec_fingerprint(),
    }


def verify(bars: list[Bar], golden: dict, tol: float = 1e-6) -> list[str]:
    """Return list of mismatch descriptions (empty = parity holds)."""
    problems: list[str] = []
    if golden.get("spec") != spec_fingerprint():
        problems.append("spec fingerprint mismatch (frozen C-E1 files or params changed)")
        return problems  # no point comparing vectors against a moved spec
    live = build_golden(bars)
    if live["signals"] != golden["signals"]:
        problems.append(f"signals differ: live={len(live['signals'])} "
                        f"golden={len(golden['signals'])}")
    lt, gt = live["trades"], golden["trades"]
    if len(lt) != len(gt):
        problems.append(f"trade count differs: live={len(lt)} golden={len(gt)}")
    else:
        for a, b in zip(lt, gt):
            if a["entry_idx"] != b["entry_idx"] or a["side"] != b["side"] \
                    or a["exit_idx"] != b["exit_idx"] or a["reason"] != b["reason"]:
                problems.append(f"trade structure differs at entry {a['entry_idx']}")
                break
            for k in ("entry_px", "exit_px", "pnl"):
                if abs(a[k] - b[k]) > tol:
                    problems.append(f"trade {k} differs at entry {a['entry_idx']}")
                    break
    for k in ("fees", "ev", "equity"):
        if abs(live[k] - golden[k]) > tol:
            problems.append(f"{k} differs: live={live[k]} golden={golden[k]}")
    return problems


def fixture_bars() -> list[Bar]:
    g = json.loads(GOLDEN_FILE.read_text())
    return [Bar(idx=i, ts=i, open=r[0], high=r[1], low=r[2], close=r[3],
                volume=r[4]) for i, r in enumerate(g["bars"])]


def require_parity() -> None:
    if not GOLDEN_FILE.exists():
        raise ParityError("c1_golden.json missing — result generation blocked")
    golden = json.loads(GOLDEN_FILE.read_text())
    problems = verify(fixture_bars(), golden)
    if problems:
        raise ParityError("C-E1 PARITY FAILED — result generation blocked: "
                          + "; ".join(problems[:5]))
