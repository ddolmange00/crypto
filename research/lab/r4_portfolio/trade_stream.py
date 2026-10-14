"""R4 trade-stream schema + loader. File-boundary input only.

No imports from other LABs or production. stdlib only.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

VALID_SIDES = ("LONG", "SHORT")


@dataclass(frozen=True)
class Trade:
    alpha_id: str
    asset: str
    side: str
    entry_bar: int
    exit_bar: int
    pnl_net: float
    notional: float = 0.0
    reason: str = ""


def validate_trade(d: dict) -> Trade:
    for k in ("alpha_id", "asset", "side", "entry_bar", "exit_bar", "pnl_net"):
        if k not in d:
            raise ValueError(f"missing field: {k}")
    alpha_id = str(d["alpha_id"])
    asset = str(d["asset"])
    side = str(d["side"])
    if side not in VALID_SIDES:
        raise ValueError(f"bad side: {side}")
    entry_bar = int(d["entry_bar"])
    exit_bar = int(d["exit_bar"])
    if exit_bar <= entry_bar:
        raise ValueError("exit_bar must be > entry_bar")
    pnl_net = float(d["pnl_net"])
    if pnl_net != pnl_net or pnl_net in (float("inf"), float("-inf")):
        raise ValueError("pnl_net must be finite")
    notional = float(d.get("notional", 0.0))
    reason = str(d.get("reason", ""))
    if not alpha_id or not asset:
        raise ValueError("alpha_id/asset must be non-empty")
    return Trade(alpha_id, asset, side, entry_bar, exit_bar,
                 pnl_net, notional, reason)


def load_trades(path: str | Path) -> list[Trade]:
    p = Path(path)
    if p.suffix.lower() == ".json":
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("trade JSON must be a list")
        trades = [validate_trade(d) for d in raw]
    elif p.suffix.lower() == ".csv":
        with p.open("r", encoding="utf-8", newline="") as f:
            trades = [validate_trade(dict(r)) for r in csv.DictReader(f)]
    else:
        raise ValueError("unsupported trade file (use .json or .csv)")
    seen: set[tuple] = set()
    for t in trades:
        key = (t.alpha_id, t.asset, t.entry_bar, t.side)
        if key in seen:
            raise ValueError(f"duplicate trade key: {key}")
        seen.add(key)
    return sorted(trades, key=lambda t: (t.alpha_id, t.asset, t.entry_bar))


def daily_pnl(trades: list[Trade]) -> dict[str, dict[int, float]]:
    """Per-alpha realized pnl keyed by exit_bar. Zero elsewhere (caller fills)."""
    out: dict[str, dict[int, float]] = {}
    for t in trades:
        out.setdefault(t.alpha_id, {}).setdefault(t.exit_bar, 0.0)
        out[t.alpha_id][t.exit_bar] += t.pnl_net
    return out


def bar_range(trades: list[Trade]) -> tuple[int, int]:
    if not trades:
        raise ValueError("no trades")
    lo = min(t.entry_bar for t in trades)
    hi = max(t.exit_bar for t in trades)
    return (lo, hi)
