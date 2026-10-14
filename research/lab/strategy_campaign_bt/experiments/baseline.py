"""Baseline backtest loop (causal; same data/cost/signals for all E-levels).

Execution chronology (R6-F1): a signal final at bar-p close is executable at
bar ``e = p + 1`` open at the earliest. Entries open at ``bars[e].open`` with
ATR measured at the signal bar ``p`` (all inputs known at entry); resolution
starts at ``e`` so the signal bar's pre-close high/low is never used for that
entry's stop/target. Conservative same-bar rule inside the entry bar onward:
AMBIGUOUS -> STOP branch (never the favorable path).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..campaign.engine import on_invalidate, transition
from ..campaign.events import is_invalidate
from ..campaign.layers import build_layer
from ..campaign.models import Campaign
from ..config import LabConfig
from ..data.causal import detect_pivots, visible_pivots
from ..data.models import Bar, EntrySignal
from ..execution.accounting import Ledger, position_pnl
from ..execution.costs import fee, slip_fill_price
from ..execution.fills import earliest_executable_pos, resolve_bar
from ..execution.funding import accrue
from ..management.matrix import decide
from ..management.structural_stop import structural_stop_long, structural_stop_short
from ..playbooks.base import ManagementEvent
from ..playbooks.pb01 import PB01Memory
from ..state.models import CampaignLifecycle
from ..state.structure import NoiseBuffer

FLAGS = {
    "E0": dict(protection=False, build=False, pyramid=False, partial=False,
               trail=False, reentry=False),
    "E1": dict(protection=True, build=False, pyramid=False, partial=False,
               trail=False, reentry=False),
    "E2": dict(protection=True, build=True, pyramid=False, partial=False,
               trail=False, reentry=False),
    "E3": dict(protection=True, build=True, pyramid=True, partial=False,
               trail=False, reentry=False),
    "E4": dict(protection=True, build=True, pyramid=True, partial=True,
               trail=False, reentry=False),
    "E5": dict(protection=True, build=True, pyramid=True, partial=True,
               trail=True, reentry=False),
    "E6": dict(protection=True, build=True, pyramid=True, partial=True,
               trail=True, reentry=True),
    "E7": dict(protection=True, build=True, pyramid=True, partial=True,
               trail=True, reentry=True),
}


def _atr(bars: list[Bar], i: int, n: int = 14) -> float:
    lo = max(1, i - n + 1)
    trs = []
    for j in range(lo, i + 1):
        trs.append(max(bars[j].high - bars[j].low,
                       abs(bars[j].high - bars[j - 1].close),
                       abs(bars[j].low - bars[j - 1].close)))
    return sum(trs) / len(trs) if trs else bars[i].high - bars[i].low


@dataclass
class RunResult:
    exp_id: str
    side_filter: str
    campaigns: list[Campaign] = field(default_factory=list)
    ledger: Ledger = field(default_factory=lambda: Ledger(10_000.0))
    equity_curve: list[float] = field(default_factory=list)
    layer_stats: list[dict] = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def run(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
        exp_id: str, side_filter: str = "BOTH") -> RunResult:
    flags = FLAGS[exp_id]
    pivots = detect_pivots(bars)
    pos_of = {bar.idx: pos for pos, bar in enumerate(bars)}
    sig_by_bar: dict[int, list[EntrySignal]] = {}
    for s in signals:
        if side_filter != "BOTH" and s.side != side_filter:
            continue
        if s.bar_idx not in pos_of:
            continue
        sig_by_bar.setdefault(pos_of[s.bar_idx], []).append(s)
    ledger = Ledger(cfg.initial_cash)
    campaigns: list[Campaign] = []
    layer_stats: list[dict] = []
    active: Campaign | None = None
    cooldown_until = -1
    n_build = n_pyramid = n_partial = n_trail = n_reentry = 0
    mem = PB01Memory()
    n_campaigns = 0

    def open_campaign(sig: EntrySignal, exec_bar: Bar, signal_pos: int,
                        exec_pos: int) -> Campaign:
        nonlocal n_campaigns
        n_campaigns += 1
        # Chronology: signal-bar inputs only (p), entry fill at executable open (e).
        signal_bar = bars[signal_pos]
        c = Campaign(campaign_id=f"C{n_campaigns:03d}-{sig.side}", symbol="SYN",
                     side=sig.side, thesis=sig.thesis_id,
                     invalidate_price=(sig.anchor_low or signal_bar.close * 0.97)
                     if sig.side == "LONG" else (sig.anchor_high or signal_bar.close * 1.03))
        transition(c, CampaignLifecycle.WORKING.value)
        transition(c, CampaignLifecycle.OPEN.value)
        atr = _atr(bars, signal_pos)
        fill = slip_fill_price(sig.side, exec_bar.open, cfg.costs, is_buy=True)
        stop = fill - 2 * atr if sig.side == "LONG" else fill + 2 * atr
        f = fee(fill, cfg.costs)
        ledger.fees += f
        c.fees_paid += f
        layer = build_layer(c.campaign_id, "INITIAL", "PULLBACK_RESUME",
                            exec_pos, fill, 1.0, sig.side, stop)
        c.layers.append(layer)
        c.consumed_keys.add(f"{sig.bar_idx}:{sig.side}")
        return c

    for i, bar in enumerate(bars):
        # funding on open inventory
        if active is not None and active.is_open():
            ledger.funding += accrue(active.open_qty()
                                     * (1 if active.side == "LONG" else -1),
                                     cfg.costs.funding_per_bar)
        # entries: signals final at bar (i-1) close are executable at bar i open.
        # A signal on the last bar has no executable bar inside this segment
        # (never peek into the next split/holdout).
        if active is None and i > cooldown_until and i >= 1:
            for sig in sig_by_bar.get(i - 1, []):
                key = f"{sig.bar_idx}:{sig.side}"
                used = any(key in c.consumed_keys for c in campaigns)
                if used:
                    continue
                # Explicit chronology guard: executable must be after signal pos.
                assert earliest_executable_pos(i - 1) == i
                active = open_campaign(sig, bar, i - 1, i)
                campaigns.append(active)
                break
        if active is None:
            ledger.equity(0.0)
            continue
        c = active
        # track memory for pyramid gate (causal pivots only)
        vis = visible_pivots(pivots, i)
        lows = sorted([p for p in vis if p.kind == "LOW"], key=lambda p: p.idx)
        highs = sorted([p for p in vis if p.kind == "HIGH"], key=lambda p: p.idx)
        if lows:
            mem.pullback_low = lows[-1].price
        if len(highs) >= 1 and lows:
            after = [p for p in highs if lows and p.idx > lows[-1].idx]
            if after:
                mem.internal_lh = after[-1].price
                mem.stage = "RESUME"
        # structural protection update
        if flags["protection"] or flags["trail"]:
            atr = _atr(bars, i)
            buf = NoiseBuffer(tick_resolution=bar.close * 0.0005,
                              anchor_uncertainty=atr * 0.1,
                              volatility_component=atr * 0.25)
            for layer in c.layers:
                if layer.exit_time is not None:
                    continue
                if c.side == "LONG" and mem.pullback_low:
                    s = structural_stop_long(mem.pullback_low, buf, layer.protection)
                    if isinstance(s, float) and s > layer.protection and s < bar.close:
                        layer.protection = s
                        n_trail += 1
                elif c.side == "SHORT" and highs:
                    s = structural_stop_short(highs[-1].price, buf, layer.protection)
                    if isinstance(s, float) and s < layer.protection and s > bar.close:
                        layer.protection = s
                        n_trail += 1
        # per-layer bar resolution (chronology: never resolve on bars before
        # the layer's executable entry bar; signal-bar range is excluded by
        # construction since entry_time is the executable pos e = p + 1).
        r0 = abs(c.layers[0].entry_price - c.layers[0].protection) or bar.close * 0.01
        for layer in list(c.layers):
            if layer.exit_time is not None:
                continue
            if i < layer.entry_time:
                continue  # chronology tripwire (must never fire post-fix)
            tgt = (layer.entry_price + 2 * r0 if c.side == "LONG"
                   else layer.entry_price - 2 * r0)
            outcome = resolve_bar(c.side, bar, layer.entry_price,
                                  layer.protection, tgt)
            if outcome == "ORDER_AMBIGUOUS":
                outcome = "STOP"  # conservative branch
            exit_px = None
            reason = None
            if is_invalidate(c.side, bar.close, c.invalidate_price):
                for act in decide(ManagementEvent.ORIGINAL_THESIS_INVALID.value):
                    if act == "EXIT":
                        exit_px, reason = bar.close, "ORIGINAL_THESIS_INVALID"
                on_invalidate(c)
            elif outcome == "STOP":
                exit_px, reason = layer.protection, "STOP"
            elif outcome == "TARGET":
                if flags["partial"]:
                    # PARTIAL 50% once per layer, rest trails
                    if not any("PARTIAL" in e for e in layer.effect_lineage):
                        q = layer.quantity * 0.5
                        fill = slip_fill_price(c.side, tgt, cfg.costs, is_buy=False)
                        pnl = position_pnl(c.side, layer.entry_price, fill, q)
                        f = fee(fill * q, cfg.costs)
                        ledger.realized += pnl
                        ledger.fees += f
                        c.realized_pnl += pnl
                        c.fees_paid += f
                        layer.quantity -= q
                        layer.effect_lineage += (f"{layer.layer_id}:PARTIAL@{i}",)
                        n_partial += 1
                        continue
                exit_px, reason = tgt, "TARGET"
            if exit_px is not None:
                fill = slip_fill_price(c.side, exit_px, cfg.costs, is_buy=False)
                pnl = position_pnl(c.side, layer.entry_price, fill, layer.quantity)
                f = fee(fill * layer.quantity, cfg.costs)
                ledger.realized += pnl
                ledger.fees += f
                c.realized_pnl += pnl
                c.fees_paid += f
                hi = max(b.high for b in bars[layer.entry_time:i + 1])
                lo = min(b.low for b in bars[layer.entry_time:i + 1])
                if c.side == "LONG":
                    mfe = (hi - layer.entry_price) * layer.quantity
                    mae = (layer.entry_price - lo) * layer.quantity
                else:
                    mfe = (layer.entry_price - lo) * layer.quantity
                    mae = (hi - layer.entry_price) * layer.quantity
                layer_stats.append({"side": c.side, "pnl": pnl, "mfe": mfe,
                                    "mae": mae, "hold": i - layer.entry_time,
                                    "purpose": layer.purpose})
                layer.exit_time = i
                layer.exit_price = fill
                layer.exit_reason = reason
                layer.effect_lineage += (f"{layer.layer_id}:CLOSE@{i}@{fill}",)
        # pyramid / build adds (structural only, never price/R alone)
        if c.is_open():
            if flags["pyramid"] and mem.stage == "RESUME" and len(
                    [l for l in c.layers if l.exit_time is None]) < cfg.max_layers:
                if i > c.layers[-1].entry_time + 5:
                    atr = _atr(bars, i)
                    stop = (mem.pullback_low or bar.close - 2 * atr) - atr * 0.25 \
                        if c.side == "LONG" else \
                        (highs[-1].price if highs else bar.close + 2 * atr) + atr * 0.25
                    fill = slip_fill_price(c.side, bar.close, cfg.costs, is_buy=True)
                    f = fee(fill, cfg.costs)
                    ledger.fees += f
                    c.fees_paid += f
                    c.layers.append(build_layer(c.campaign_id, "PYRAMID",
                                                "PULLBACK_RESUME", i, fill, 0.5,
                                                c.side, stop))
                    n_pyramid += 1
                    mem.stage = "ADVANCE"
            elif flags["build"] and not flags["pyramid"]:
                if len([l for l in c.layers if l.exit_time is None]) < cfg.max_layers \
                        and i > c.layers[-1].entry_time + 10:
                    atr = _atr(bars, i)
                    stop = bar.close - 2 * atr if c.side == "LONG" else bar.close + 2 * atr
                    fill = slip_fill_price(c.side, bar.close, cfg.costs, is_buy=True)
                    f = fee(fill, cfg.costs)
                    ledger.fees += f
                    c.fees_paid += f
                    c.layers.append(build_layer(c.campaign_id, "BUILD",
                                                "RECLAIM", i, fill, 0.5, c.side, stop))
                    n_build += 1
        # campaign close?
        if all(l.exit_time is not None for l in c.layers):
            try:
                transition(c, CampaignLifecycle.CLOSED.value)
            except ValueError:
                pass
            active = None
            cooldown_until = i if flags["reentry"] else i + 50
            if flags["reentry"]:
                n_reentry += 1
        # mark equity
        open_pnl = sum(position_pnl(l.side, l.entry_price, bar.close, l.quantity)
                       for l in (c.layers if c.is_open() else []) if l.exit_time is None)
        res = RunResult(exp_id, side_filter, campaigns, ledger, [], layer_stats,
                        {"campaigns": len(campaigns), "build": n_build,
                         "pyramid": n_pyramid, "partial": n_partial,
                         "trail": n_trail, "reentry": n_reentry})
    # period-end: mark remaining inventory, never delete
    last = bars[-1].close
    mtm = 0.0
    for c in campaigns:
        if c.is_open():
            for layer in c.layers:
                if layer.exit_time is None:
                    mtm += position_pnl(layer.side, layer.entry_price, last,
                                        layer.quantity)
    eq = ledger.equity(mtm)
    return RunResult(exp_id, side_filter, campaigns, ledger, [eq], layer_stats,
                     {"campaigns": len(campaigns), "build": n_build,
                      "pyramid": n_pyramid, "partial": n_partial,
                      "trail": n_trail, "reentry": n_reentry,
                      "mtm": mtm, "equity": eq})
