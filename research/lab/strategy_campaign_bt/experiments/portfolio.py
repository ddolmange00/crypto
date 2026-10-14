"""Shared-capital portfolio simulation (final combine evaluation).

One cash ledger shared by all (strategy, asset) slots. Each slot runs
E0-equivalent management (single open layer, 2ATR stop, 2R target, invalidate
exit, conservative same-bar rule, 50-bar cooldown) — the single-strategy /
single-asset case MUST match baseline E0 exactly (parity test enforces; the
ATR formula below must stay identical to baseline._atr).

Execution chronology (R6-F1): signal at bar-p close is executable at bar
``e = p + 1`` open at the earliest. Slot entries open at ``bars[e].open``
with ATR measured at the signal bar ``p``; resolution starts at ``e`` so the
signal bar's pre-close high/low is never used for that entry.

On top of the standalone economics this adds what additive EV cannot:
shared cash, simultaneous positions, exposure cap, per-asset conflict rule
(opposite side while occupied -> skip), per-bar combined equity.
The old additive combine (validate.combine) remains as a SCREENING-ONLY
reference and is labelled as such wherever printed.

LIMITATION (stated, not hidden): sizing is fixed qty=1.0 per slot to stay
E0-equivalent, so cross-asset notionals differ (1 BTC >> 1 XRP) and no margin
model is applied. Exposure is capped by open-position COUNT
(max_open_positions), not by notional. Results compare strategies, not
account realism. Cross-asset POOLING of raw qty=1 dollar PnL for ranking or
evidence gates is BANNED (R6-F2 erratum): pooled evidence must use the
equal-notional normalized basis in alpha/validate.py; raw sums are
screening-only display.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..campaign.events import is_invalidate
from ..config import LabConfig
from ..data.models import Bar, EntrySignal
from ..execution.accounting import Ledger, position_pnl
from ..execution.costs import fee, slip_fill_price
from ..execution.fills import earliest_executable_pos, resolve_bar


def _atr(bars: list[Bar], i: int, n: int = 14) -> float:
    # MUST match experiments.baseline._atr — parity test enforces.
    lo = max(1, i - n + 1)
    trs = []
    for j in range(lo, i + 1):
        trs.append(max(bars[j].high - bars[j].low,
                       abs(bars[j].high - bars[j - 1].close),
                       abs(bars[j].low - bars[j - 1].close)))
    return sum(trs) / len(trs) if trs else bars[i].high - bars[i].low


@dataclass
class OpenLayer:
    strategy: str
    asset: str
    side: str
    entry_idx: int
    entry_price: float
    quantity: float
    protection: float
    invalidate_price: float
    entry_fee: float


@dataclass
class ClosedTrade:
    strategy: str
    asset: str
    side: str
    entry_idx: int
    entry_price: float
    exit_idx: int
    exit_price: float
    pnl_gross: float
    fees: float
    reason: str


@dataclass
class PortfolioResult:
    ev: float
    equity_curve: list[float] = field(default_factory=list)
    trades: list[ClosedTrade] = field(default_factory=list)
    counts: dict = field(default_factory=dict)
    fees: float = 0.0


def run_portfolio(bars_by_asset: dict[str, list[Bar]],
                  signals: dict[tuple[str, str], list[EntrySignal]],
                  cfg: LabConfig,
                  max_open_positions: int | None = 6) -> PortfolioResult:
    assets = sorted(bars_by_asset)
    n = len(bars_by_asset[assets[0]])
    for a in assets:  # calendar alignment is a precondition, not a guess
        if len(bars_by_asset[a]) != n:
            raise ValueError("asset bar counts differ")
        if [b.ts for b in bars_by_asset[a]] != [b.ts for b in bars_by_asset[assets[0]]]:
            raise ValueError("asset calendars differ")
    sig_by_slot_bar: dict[tuple[str, str, int], list[EntrySignal]] = {}
    for (strat, asset), sigs in signals.items():
        pos_of = {b.idx: p for p, b in enumerate(bars_by_asset[asset])}
        for s in sigs:
            if s.bar_idx not in pos_of:  # signal outside this segment
                continue
            sig_by_slot_bar.setdefault(
                (strat, asset, pos_of[s.bar_idx]), []).append(s)

    ledger = Ledger(cfg.initial_cash)
    open_layers: dict[tuple[str, str], OpenLayer] = {}
    cooldown: dict[tuple[str, str], int] = {}
    used: set[str] = set()
    trades: list[ClosedTrade] = []
    curve: list[float] = []
    skipped_exposure = 0
    skipped_conflict = 0

    for i in range(n):
        # entries (deterministic slot order).
        # Chronology: signals at pos (i-1) close are executable at pos i open.
        # Signals on the last bar have no executable bar in-segment (no peek).
        for strat in sorted({k[0] for k in signals}):
            for asset in assets:
                slot = (strat, asset)
                if slot in open_layers or i <= cooldown.get(slot, -1):
                    continue
                if i < 1:
                    continue
                for s in sig_by_slot_bar.get((strat, asset, i - 1), []):
                    key = f"{strat}:{asset}:{s.bar_idx}:{s.side}"
                    if key in used:
                        continue
                    bars = bars_by_asset[asset]
                    bar = bars[i]
                    signal_bar = bars[i - 1]
                    assert earliest_executable_pos(i - 1) == i
                    if max_open_positions is not None and \
                            len(open_layers) >= max_open_positions:
                        skipped_exposure += 1
                        continue
                    if any(l.asset == asset and l.side != s.side
                           for l in open_layers.values()):
                        skipped_conflict += 1
                        continue
                    atr = _atr(bars, i - 1)
                    fill = slip_fill_price(s.side, bar.open, cfg.costs, is_buy=True)
                    stop = fill - 2 * atr if s.side == "LONG" \
                        else fill + 2 * atr
                    f = fee(fill, cfg.costs)
                    ledger.fees += f
                    inv = (s.anchor_low or signal_bar.close * 0.97) if s.side == "LONG" \
                        else (s.anchor_high or signal_bar.close * 1.03)
                    open_layers[slot] = OpenLayer(strat, asset, s.side, bar.idx, fill,
                                                 1.0, stop, inv, f)
                    used.add(key)
                    break  # one signal per slot-bar max
        # resolution per open layer (same order as baseline: invalidate first;
        # chronology: never resolve on bars before the executable entry bar).
        for slot in sorted(open_layers):
            layer = open_layers[slot]
            bars = bars_by_asset[layer.asset]
            bar = bars[i]
            if bar.idx < layer.entry_idx:
                continue  # chronology tripwire (must never fire post-fix)
            r0 = abs(layer.entry_price - layer.protection) or bar.close * 0.01
            tgt = layer.entry_price + 2 * r0 if layer.side == "LONG" \
                else layer.entry_price - 2 * r0
            outcome = resolve_bar(layer.side, bar, layer.entry_price,
                                  layer.protection, tgt)
            if outcome == "ORDER_AMBIGUOUS":
                outcome = "STOP"
            exit_px = reason = None
            if is_invalidate(layer.side, bar.close, layer.invalidate_price):
                exit_px, reason = bar.close, "ORIGINAL_THESIS_INVALID"
            elif outcome == "STOP":
                exit_px, reason = layer.protection, "STOP"
            elif outcome == "TARGET":
                exit_px, reason = tgt, "TARGET"
            if exit_px is not None:
                fill = slip_fill_price(layer.side, exit_px, cfg.costs, is_buy=False)
                pnl = position_pnl(layer.side, layer.entry_price, fill,
                                   layer.quantity)
                f = fee(fill * layer.quantity, cfg.costs)
                ledger.realized += pnl
                ledger.fees += f
                trades.append(ClosedTrade(
                    layer.strategy, layer.asset, layer.side, layer.entry_idx,
                    layer.entry_price, bar.idx, fill, pnl, layer.entry_fee + f, reason or "?"))
                del open_layers[slot]
                cooldown[slot] = i + 50  # E0-equivalent reentry cooldown
        mtm = sum(position_pnl(l.side, l.entry_price,
                               bars_by_asset[l.asset][i].close, l.quantity)
                  for l in open_layers.values())
        curve.append(ledger.wallet + mtm)
    # period-end mark (never delete open inventory)
    mtm = sum(position_pnl(l.side, l.entry_price,
                           bars_by_asset[l.asset][n - 1].close, l.quantity)
              for l in open_layers.values())
    ev = ledger.wallet + mtm - cfg.initial_cash
    return PortfolioResult(ev=ev, equity_curve=curve, trades=trades,
                           counts={"trades": len(trades),
                                   "open_at_end": len(open_layers),
                                   "skipped_exposure": skipped_exposure,
                                   "skipped_conflict": skipped_conflict,
                                   "mtm": mtm,
                                   "equity": ledger.wallet + mtm},
                           fees=ledger.fees)
