"""Return Ceiling Decomposition — ORACLE DIAGNOSTIC ONLY. NEVER A STRATEGY INPUT.

Purpose: decompose what caps C-E1's return ceiling into
entry / exit / side(selection) / sizing / regime / filtering, using
perfect-foresight variants of ONE component at a time. Output is used ONLY to
rank research priority (Alpha Opportunity Map). Nothing from this module may
flow into signal generation, parameter choice, or tuning.

Fence:
- every oracle_*() requires diagnostic_only=True (asserts otherwise);
- OracleReport is stamped diagnostic_only and carries no executable signal;
- a Lab test statically forbids imports of this module from
  adapters/, playbooks/, campaign/, management/, execution/.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import LabConfig
from ..data.models import Bar, EntrySignal

ORACLE_FENCE = "ORACLE DIAGNOSTIC ONLY — never a strategy input, never tuning"

#: 1 bar = 15 min assumption for CAGR annualisation (stated, not measured).
BARS_PER_YEAR = 35_040

#: fixed oracle trade horizon (bars), declared upfront, not tuned.
ORACLE_HORIZON = 20

#: entry oracle search window (bars after signal), declared upfront.
ENTRY_WINDOW = 5


@dataclass(frozen=True)
class OracleTrade:
    entry_idx: int
    side: str
    entry_px: float
    exit_idx: int
    exit_px: float
    pnl_net: float


@dataclass
class OracleVariantResult:
    name: str
    component: str
    ev: float
    terminal_multiple: float
    cagr: float
    n_trades: int
    uplift_vs_base: float = 0.0
    note: str = ""


@dataclass
class OracleReport:
    diagnostic_only: bool = True
    fence: str = ORACLE_FENCE
    base_ev: float = 0.0
    variants: list[OracleVariantResult] = field(default_factory=list)

    def ranking(self) -> list[OracleVariantResult]:
        return sorted(self.variants, key=lambda v: v.uplift_vs_base, reverse=True)


def _net(side: str, entry: float, exit_: float, cfg: LabConfig, qty: float = 1.0) -> float:
    gross = (exit_ - entry) * qty if side == "LONG" else (entry - exit_) * qty
    fees = (abs(entry) + abs(exit_)) * qty * cfg.costs.fee_bps / 10_000.0
    slip = (abs(entry) + abs(exit_)) * qty * cfg.costs.slippage_bps / 10_000.0
    return gross - fees - slip


def _cagr(w0: float, ev: float, n_bars: int) -> float:
    term = (w0 + ev) / w0
    if term <= 0 or n_bars <= 0:
        return float("-inf")
    return term ** (BARS_PER_YEAR / n_bars) - 1.0


def _base_trades(bars: list[Bar], signals: list[EntrySignal],
                 cfg: LabConfig) -> list[OracleTrade]:
    """Causal baseline for the decomposition (own consistent baseline, NOT engine E0:
    enter signal close, exit H-bar close, qty 1)."""
    out: list[OracleTrade] = []
    n = len(bars)
    for s in signals:
        t = s.bar_idx
        x = min(t + ORACLE_HORIZON, n - 1)
        e, px = bars[t].close, bars[x].close
        out.append(OracleTrade(t, s.side, e, x, px, _net(s.side, e, px, cfg)))
    return out


def oracle_exit(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                *, diagnostic_only: bool = False) -> list[OracleTrade]:
    """Same entries; exit at most-favourable close within H (perfect exit timing)."""
    assert diagnostic_only, ORACLE_FENCE
    out: list[OracleTrade] = []
    n = len(bars)
    for s in signals:
        t = s.bar_idx
        window = bars[t:min(t + ORACLE_HORIZON, n - 1) + 1]
        if s.side == "LONG":
            bx = max(window, key=lambda b: b.close)
        else:
            bx = min(window, key=lambda b: b.close)
        e = bars[t].close
        out.append(OracleTrade(t, s.side, e, bx.idx, bx.close, _net(s.side, e, bx.close, cfg)))
    return out


def oracle_entry(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                 *, diagnostic_only: bool = False) -> list[OracleTrade]:
    """Same exits (H-bar close); enter at most-favourable price within K bars."""
    assert diagnostic_only, ORACLE_FENCE
    out: list[OracleTrade] = []
    n = len(bars)
    for s in signals:
        t = s.bar_idx
        x = min(t + ORACLE_HORIZON, n - 1)
        win = bars[t:min(t + ENTRY_WINDOW, n - 1) + 1]
        e = min(b.low for b in win) if s.side == "LONG" else max(b.high for b in win)
        out.append(OracleTrade(t, s.side, e, x, bars[x].close, _net(s.side, e, bars[x].close, cfg)))
    return out


def oracle_side(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                *, diagnostic_only: bool = False) -> list[OracleTrade]:
    """Per signal, ex-post profitable side over H (side/asset-selection proxy).
    Trade set changes here by construction (skip if neither side pays)."""
    assert diagnostic_only, ORACLE_FENCE
    out: list[OracleTrade] = []
    n = len(bars)
    for s in signals:
        t = s.bar_idx
        x = min(t + ORACLE_HORIZON, n - 1)
        e, px = bars[t].close, bars[x].close
        pl, ps = _net("LONG", e, px, cfg), _net("SHORT", e, px, cfg)
        if max(pl, ps) <= 0:
            continue
        side = "LONG" if pl >= ps else "SHORT"
        out.append(OracleTrade(t, side, e, x, px, max(pl, ps)))
    return out


def oracle_size(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                *, diagnostic_only: bool = False) -> list[OracleTrade]:
    """Same entries/exits; size from fixed menu {0.5, 1, 2} by ex-post sign
    (winners 2, losers 0.5). Sizing-value diagnostic."""
    assert diagnostic_only, ORACLE_FENCE
    out: list[OracleTrade] = []
    n = len(bars)
    for s in signals:
        t = s.bar_idx
        x = min(t + ORACLE_HORIZON, n - 1)
        e, px = bars[t].close, bars[x].close
        q = 2.0 if _net(s.side, e, px, cfg) > 0 else 0.5
        out.append(OracleTrade(t, s.side, e, x, px, _net(s.side, e, px, cfg, qty=q)))
    return out


def oracle_regime(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                  entry_regime: list[str], *, diagnostic_only: bool = False) -> list[OracleTrade]:
    """Keep only signals in ex-post profitable (causally labelled) regimes.
    Regime labels are causal; choosing WHICH regimes pass uses the future."""
    assert diagnostic_only, ORACLE_FENCE
    from collections import defaultdict
    ev_by_reg: dict[str, float] = defaultdict(float)
    base = _base_trades(bars, signals, cfg)
    for s, tr in zip(signals, base):
        ev_by_reg[entry_regime[s.bar_idx]] += tr.pnl_net
    keep = {r for r, ev in ev_by_reg.items() if ev > 0}
    return [tr for s, tr in zip(signals, base) if entry_regime[s.bar_idx] in keep]


def oracle_filter(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
                  *, diagnostic_only: bool = False) -> list[OracleTrade]:
    """Drop ex-post losers (perfect-filter upper bound; overlaps other oracles)."""
    assert diagnostic_only, ORACLE_FENCE
    return [tr for tr in _base_trades(bars, signals, cfg) if tr.pnl_net > 0]


def decompose(bars: list[Bar], signals: list[EntrySignal], cfg: LabConfig,
              entry_regime: list[str]) -> OracleReport:
    """One-pass ceiling decomposition on the given (touched, non-holdout) bars."""
    rep = OracleReport()
    base = _base_trades(bars, signals, cfg)
    rep.base_ev = sum(t.pnl_net for t in base)
    n = len(bars)
    specs = [
        ("O_exit", "exit", oracle_exit(bars, signals, cfg, diagnostic_only=True),
         "perfect exit timing, same entries"),
        ("O_entry", "entry", oracle_entry(bars, signals, cfg, diagnostic_only=True),
         "perfect entry timing, same exits"),
        ("O_side", "side_selection", oracle_side(bars, signals, cfg, diagnostic_only=True),
         "ex-post profitable side per signal (trade set changes)"),
        ("O_size", "sizing", oracle_size(bars, signals, cfg, diagnostic_only=True),
         "fixed-menu sizing by ex-post sign {0.5,1,2}"),
        ("O_regime", "regime",
         oracle_regime(bars, signals, cfg, entry_regime, diagnostic_only=True),
         "trade only ex-post profitable regimes"),
        ("O_filter", "filtering", oracle_filter(bars, signals, cfg, diagnostic_only=True),
         "drop ex-post losers (upper bound, overlaps others)"),
    ]
    for name, comp, trades, note in specs:
        ev = sum(t.pnl_net for t in trades)
        rep.variants.append(OracleVariantResult(
            name=name, component=comp, ev=ev,
            terminal_multiple=(cfg.initial_cash + ev) / cfg.initial_cash,
            cagr=_cagr(cfg.initial_cash, ev, n),
            n_trades=len(trades), uplift_vs_base=ev - rep.base_ev, note=note))
    return rep
