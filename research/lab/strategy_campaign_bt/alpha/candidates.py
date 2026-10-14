"""Independent alpha candidates — NEW files only, C-E1 untouched.

Each candidate is a causal EntrySignal generator with frozen params declared
upfront (no tuning). Mechanisms are structurally distinct from C-E1's
trend-pullback-resume so low correlation is plausible, never assumed.

Pre-registered PASS rule (applied once, on untouched HOLDOUT at the end;
10x/1000% is a research direction, NOT a pass criterion):
  (a) TRAIN+VAL standalone E0 EV > 0
  (b) |rho vs C-E1| < 0.4 on TRAIN per-bar trade-pnl series
  (c) EV > 0 at 2x cost stress
  (d) HOLDOUT single-look E0 EV > 0
FAIL otherwise, with cause recorded in the ledger (failures included).
"""
from __future__ import annotations

from dataclasses import dataclass

from ..data.causal import detect_pivots, visible_pivots
from ..data.models import Bar, EntrySignal
from ..state.market_state import classify_stage


@dataclass(frozen=True)
class CandidateSpec:
    cid: str
    name: str
    hypothesis: str
    fail_rule: str
    version: str = "v1-frozen"


CANDIDATE_REGISTRY: list[CandidateSpec] = [
    CandidateSpec(
        "A1", "sweep-fade",
        "Confirmed-extreme sweeps that reclaim intrabar trap breakout traders; "
        "fading the sweep is structurally opposite to C-E1 continuation.",
        "FAIL if HOLDOUT EV<=0 or |rho|>=0.4 or 2x-cost EV<=0."),
    CandidateSpec(
        "A2", "squeeze-break",
        "Volatility-contraction (range < 0.5x median of prior 60) followed by "
        "20-bar close-break rides expansion; trigger (contraction, not pullback).",
        "FAIL if HOLDOUT EV<=0 or |rho|>=0.4 or 2x-cost EV<=0."),
    CandidateSpec(
        "A3", "shock-fade",
        "SHOCK-stage bars over-extend; fading the shock close with the engine's "
        "fixed 2ATR/2R exits harvests reversion C-E1 never touches.",
        "FAIL if HOLDOUT EV<=0 or |rho|>=0.4 or 2x-cost EV<=0."),
    CandidateSpec(
        "A4", "anti-c1-probe",
        "DIAGNOSTIC PROBE, not an alpha claim: fade every C-E1 signal. "
        "Profitable => C-E1 edge sign is negative on this harness.",
        "FAIL (as alpha) always unless it inverts the C-E1 thesis with evidence; "
        "record outcome as diagnostic."),
]

_EPS_BPS = 5.0


def _eps(px: float) -> float:
    return px * _EPS_BPS / 10_000.0


def a1_sweep_fade(bars: list[Bar], pivots: list | None = None) -> list[EntrySignal]:
    """Fade intrabar sweep of last confirmed pivot extreme with reclaim close."""
    pivots = detect_pivots(bars) if pivots is None else pivots
    out: list[EntrySignal] = []
    for t in range(60, len(bars)):
        vis = visible_pivots(pivots, t)
        lows = [p for p in vis if p.kind == "LOW"]
        highs = [p for p in vis if p.kind == "HIGH"]
        if not lows or not highs:
            continue
        b = bars[t]
        last_lo = max(lows, key=lambda p: p.idx).price
        last_hi = max(highs, key=lambda p: p.idx).price
        if b.low < last_lo and b.close > last_lo + _eps(b.close):
            out.append(EntrySignal(t, t, "LONG", b.close, "A1/sweep-fade-v1",
                                   anchor_low=b.low))
        elif b.high > last_hi and b.close < last_hi - _eps(b.close):
            out.append(EntrySignal(t, t, "SHORT", b.close, "A1/sweep-fade-v1",
                                   anchor_high=b.high))
    return out


def a2_squeeze_break(bars: list[Bar], look: int = 20, med_win: int = 60,
                     ratio: float = 0.5) -> list[EntrySignal]:
    """Range contraction then 20-bar close-break in break direction."""
    out: list[EntrySignal] = []
    ranges = [b.high - b.low for b in bars]
    for t in range(med_win + look, len(bars)):
        hist = sorted(ranges[t - med_win:t - 1])
        med = hist[len(hist) // 2]
        if med <= 0:
            continue
        if ranges[t - 1] >= ratio * med:
            continue  # not contracted
        hh = max(b.high for b in bars[t - look:t])
        ll = min(b.low for b in bars[t - look:t])
        b = bars[t]
        if b.close > hh + _eps(b.close):
            out.append(EntrySignal(t, t, "LONG", b.close, "A2/squeeze-break-v1",
                                   anchor_low=ll))
        elif b.close < ll - _eps(b.close):
            out.append(EntrySignal(t, t, "SHORT", b.close, "A2/squeeze-break-v1",
                                   anchor_high=hh))
    return out


def a3_shock_fade(bars: list[Bar]) -> list[EntrySignal]:
    """Fade the close of a causally labelled SHOCK bar."""
    out: list[EntrySignal] = []
    for t in range(21, len(bars)):
        if classify_stage(bars, t).value != "SHOCK":
            continue
        b = bars[t]
        if b.close >= b.open:
            out.append(EntrySignal(t, t, "SHORT", b.close, "A3/shock-fade-v1",
                                   anchor_high=b.high))
        else:
            out.append(EntrySignal(t, t, "LONG", b.close, "A3/shock-fade-v1",
                                   anchor_low=b.low))
    return out


def a4_anti_c1(c1_signals: list[EntrySignal], bars: list[Bar]) -> list[EntrySignal]:
    """Fade every C-E1 signal (opposite side, same bar). Diagnostic probe."""
    out: list[EntrySignal] = []
    for s in c1_signals:
        side = "SHORT" if s.side == "LONG" else "LONG"
        out.append(EntrySignal(s.bar_idx, s.available_at, side,
                               bars[s.bar_idx].close, "A4/anti-c1-probe-v1"))
    return out


GENERATORS = {"A1": a1_sweep_fade, "A2": a2_squeeze_break, "A3": a3_shock_fade}
