"""Zoo Phase 1 signal generators — one minimal mechanism per family.

Causality contract (tested): every signal uses only bars[0..t] (closed),
available_at == bar_idx. Truncation test: signals(full) restricted to a
prefix equal signals(prefix). No tuning knobs — params come from prereg.py.
"""
from __future__ import annotations

from ...data.models import Bar, EntrySignal
from ...state.market_state import classify_stage
from .prereg import PREREG_VERSION

_EPS_BPS = 5.0


def _eps(px: float) -> float:
    return px * _EPS_BPS / 10_000.0


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    return s[len(s) // 2]


def z1_donchian_break(bars: list[Bar], lookback: int = 40,
                      inv_win: int = 20) -> list[EntrySignal]:
    """Z1 Trend/Momentum: close beyond N-bar extreme close, no pullback needed."""
    out: list[EntrySignal] = []
    for t in range(lookback, len(bars)):
        closes = [b.close for b in bars[t - lookback:t]]
        b = bars[t]
        if b.close > max(closes):
            out.append(EntrySignal(t, t, "LONG", b.close,
                                   f"Z1/donchian40-break-{PREREG_VERSION}",
                                   anchor_low=min(x.low for x in bars[t - inv_win:t])))
        elif b.close < min(closes):
            out.append(EntrySignal(t, t, "SHORT", b.close,
                                   f"Z1/donchian40-break-{PREREG_VERSION}",
                                   anchor_high=max(x.high for x in bars[t - inv_win:t])))
    return out


def z2_squeeze_break(bars: list[Bar], look: int = 20, med_win: int = 60,
                     ratio: float = 0.5, min_squeeze: int = 5) -> list[EntrySignal]:
    """Z2 Breakout/Vol-Expansion: >=min_squeeze contracted bars, then 20-bar break."""
    out: list[EntrySignal] = []
    ranges = [b.high - b.low for b in bars]
    contracted = [False] * len(bars)
    for t in range(med_win, len(bars)):
        med = _median(ranges[t - med_win:t - 1])
        contracted[t] = med > 0 and ranges[t] < ratio * med
    for t in range(med_win + look, len(bars)):
        if not contracted[t - 1]:
            continue
        run = 0
        k = t - 1
        while k >= med_win and contracted[k]:
            run += 1
            k -= 1
        if run < min_squeeze:
            continue
        hh = max(b.high for b in bars[t - look:t])
        ll = min(b.low for b in bars[t - look:t])
        b = bars[t]
        if b.close > hh + _eps(b.close):
            out.append(EntrySignal(t, t, "LONG", b.close,
                                   f"Z2/squeeze5-break20-{PREREG_VERSION}",
                                   anchor_low=(hh + ll) / 2.0))
        elif b.close < ll - _eps(b.close):
            out.append(EntrySignal(t, t, "SHORT", b.close,
                                   f"Z2/squeeze5-break20-{PREREG_VERSION}",
                                   anchor_high=(hh + ll) / 2.0))
    return out


def z3_range_fade(bars: list[Bar], range_win: int = 60,
                  quiet_win: int = 20) -> list[EntrySignal]:
    """Z3 Mean-Reversion: quiet 60-bar range edge touch + reclaim close."""
    out: list[EntrySignal] = []
    for t in range(range_win, len(bars)):
        hh = max(b.high for b in bars[t - range_win:t])
        ll = min(b.low for b in bars[t - range_win:t])
        if hh <= ll:
            continue
        if max(b.high for b in bars[t - quiet_win:t]) >= hh:
            continue
        if min(b.low for b in bars[t - quiet_win:t]) <= ll:
            continue
        b = bars[t]
        if b.low <= ll and b.close > ll + _eps(b.close):
            out.append(EntrySignal(t, t, "LONG", b.close,
                                   f"Z3/range60-edge-fade-{PREREG_VERSION}",
                                   anchor_low=ll))
        elif b.high >= hh and b.close < hh - _eps(b.close):
            out.append(EntrySignal(t, t, "SHORT", b.close,
                                   f"Z3/range60-edge-fade-{PREREG_VERSION}",
                                   anchor_high=hh))
    return out


def z4_btc_lead(btc: list[Bar], target: list[Bar], asset: str,
                lead_look: int = 20) -> list[EntrySignal]:
    """Z4 Cross-Asset Lead-Lag: BTC 20-bar extreme close unconfirmed by target
    same bar → enter target in BTC direction. Same-ts closed bars only."""
    assert len(btc) == len(target)
    assert [b.ts for b in btc] == [b.ts for b in target]
    out: list[EntrySignal] = []
    for t in range(lead_look, len(btc)):
        btc_hh = max(b.close for b in btc[t - lead_look:t])
        btc_ll = min(b.close for b in btc[t - lead_look:t])
        tgt_hh = max(b.close for b in target[t - lead_look:t])
        tgt_ll = min(b.close for b in target[t - lead_look:t])
        b = target[t]
        if btc[t].close > btc_hh and b.close <= tgt_hh:
            out.append(EntrySignal(t, t, "LONG", b.close,
                                   f"Z4/btc-lead3-{PREREG_VERSION}",
                                   anchor_low=min(x.low for x in target[t - lead_look:t])))
        elif btc[t].close < btc_ll and b.close >= tgt_ll:
            out.append(EntrySignal(t, t, "SHORT", b.close,
                                   f"Z4/btc-lead3-{PREREG_VERSION}",
                                   anchor_high=max(x.high for x in target[t - lead_look:t])))
    return out


def z5_exhaustion(bars: list[Bar], med_win: int = 20,
                  range_mult: float = 2.5) -> list[EntrySignal]:
    """Z5 Crash/Recovery: SHOCK bar with range > mult x median range → fade."""
    out: list[EntrySignal] = []
    ranges = [b.high - b.low for b in bars]
    for t in range(max(med_win, 21), len(bars)):
        if classify_stage(bars, t).value != "SHOCK":
            continue
        med = _median(ranges[t - med_win:t])
        if med <= 0 or ranges[t] <= range_mult * med:
            continue
        b = bars[t]
        if b.close < b.open:
            out.append(EntrySignal(t, t, "LONG", b.close,
                                   f"Z5/exhaustion-reversal-{PREREG_VERSION}",
                                   anchor_low=b.low))
        elif b.close > b.open:
            out.append(EntrySignal(t, t, "SHORT", b.close,
                                   f"Z5/exhaustion-reversal-{PREREG_VERSION}",
                                   anchor_high=b.high))
    return out


GENERATORS = {"Z1": z1_donchian_break, "Z2": z2_squeeze_break,
              "Z3": z3_range_fade, "Z5": z5_exhaustion}
