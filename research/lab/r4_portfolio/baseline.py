"""B0 shared-capital baseline combine (trade-stream replay).

신호를 재생성하지 않는다. 입력 trade stream의 (entry_bar, exit_bar) 구간을
그대로 겹쳐 공유 cap/충돌 규칙으로 admit/skip만 판정한다. 결정적 순서 보장.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .registry import get as get_rule
from .trade_stream import Trade


@dataclass
class CombineResult:
    rule_id: str
    ev: float
    equity_curve: list[float] = field(default_factory=list)
    admitted: list[Trade] = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def run_baseline(trades: list[Trade], initial_cash: float = 10_000.0,
                 rule_id: str = "B0") -> CombineResult:
    rule = get_rule(rule_id)
    if rule.status != "ACTIVE":
        raise ValueError(f"rule {rule_id} is not ACTIVE (status={rule.status})")
    if rule.correlation_guard != "none" or rule.per_asset_cap is not None:
        raise ValueError(f"rule {rule_id} needs its own runner (not B0 path)")
    ordered = sorted(trades, key=lambda t: (t.entry_bar, t.alpha_id, t.asset))
    if not ordered:
        return CombineResult(rule_id, 0.0, [initial_cash], [], {
            "admitted": 0, "skipped_exposure": 0, "skipped_conflict": 0,
            "peak_open": 0})
    lo = min(t.entry_bar for t in ordered)
    hi = max(t.exit_bar for t in ordered)
    admitted: list[Trade] = []
    open_trades: list[Trade] = []  # admitted & not yet exited at bar t
    skipped_exposure = 0
    skipped_conflict = 0
    by_entry: dict[int, list[Trade]] = {}
    for t in ordered:
        by_entry.setdefault(t.entry_bar, []).append(t)
    realized = 0.0
    curve: list[float] = []
    for bar in range(lo, hi + 1):
        # exits settle first (free capacity before new admits same bar)
        for t in [o for o in open_trades if o.exit_bar == bar]:
            realized += t.pnl_net
            open_trades.remove(t)
        for t in by_entry.get(bar, []):
            live = [o for o in open_trades if o.entry_bar <= bar < o.exit_bar]
            if len(live) >= rule.max_open_positions:
                skipped_exposure += 1
                continue
            if any(o.asset == t.asset and o.side != t.side for o in live):
                skipped_conflict += 1
                continue
            admitted.append(t)
            open_trades.append(t)
        curve.append(initial_cash + realized)
    peak = 0
    for bar in range(lo, hi + 1):
        n = sum(1 for t in admitted if t.entry_bar <= bar < t.exit_bar)
        peak = max(peak, n)
    ev = realized
    return CombineResult(rule_id, ev, curve, admitted, {
        "admitted": len(admitted),
        "skipped_exposure": skipped_exposure,
        "skipped_conflict": skipped_conflict,
        "peak_open": peak,
        "bars": hi - lo + 1,
    })
