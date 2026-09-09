"""LIQUIDATION_CASCADE judgment — pure classifier over the force-order read (B1, 2026-07-27).

aibrain orderflow_microstructure.md §1.6, applied LITERALLY (0-A — the spec's numbers, not tuned):

    1분 윈도우 내 ``!forceOrder`` 누계 |notional| ≥ 5M USDT
    ∧ 그 1분의 가격 변동 ≥ 2 × ATR(15m)
    ∧ 1분 마감 후 close 반전 (롱 청산 캐스케이드면 hammer)

Reading the spec's two loose words into checkable forms (문서화된 최소 해석 — 확장은 census 후):

* "가격 변동" = the closed 1m bar's RANGE (``high − low``) — a cascade prints as a wick, and
  range is the only 1-bar quantity that sees it (|close−open| would miss a full-wick recovery).
* "반전 캔들" = the bar CLOSES on the recovering half of its own range: a LONG-liquidation
  cascade (forced sells, price driven down) must close at/above its midpoint (hammer shape);
  short mirror closes at/below. Stronger pattern grammars stay census-pending.

The judged minute is the LAST CLOSED minute and every input is watermark-bounded (the caller
passes the truncated 1m window + the 15m ATR from the same snapshot fetch) — no open-bar reads,
no lookahead. Every abstain carries its reason: a dead feed is ``feed_down``, never a measured
"no cascade" (§3-O② 조용한 폴백 금지 — the fade weapons that BLOCK on this overlay must know
the difference between "measured quiet" and "blind").
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Sequence

from auto_trade.observe.models import CandleBar
from auto_trade.observe.quality import ReceptionStatus
from auto_trade.observe.indicators import wilder_lookback
from auto_trade.observe.sources.binance_ws import (
    CASCADE_NOTIONAL_FLOOR_USDT,
    ForceOrderRead,
)

#: aibrain §1.6 — the 1m bar's range must be at least this multiple of ATR(15m).
CASCADE_RANGE_ATR15_MULT = 2.0
#: ATR period for the 15m yardstick — the shared Wilder default every other consumer uses.
CASCADE_ATR15_PERIOD = 14
#: PINNED closed-bar input window for that ATR. It uses the shared conservative
#: ten-period Wilder convergence policy; the fetch layer adds its own forming-bar margin.
#: 퀀트 S2-2/S2-3: wilder_atr has infinite memory, so an
#: arsenal-dependent window silently moved the 2x threshold whenever a weapon's M15 requirement
#: changed and left zero headroom on the floor path — the capture site slices the LAST this-many
#: bars so the yardstick is roster-independent and replay-stable.
CASCADE_ATR15_WINDOW_BARS = wilder_lookback(CASCADE_ATR15_PERIOD)


@dataclass(frozen=True)
class LiquidationCascadeFact:
    """One symbol's cascade judgment at one frame (pure output — conditions carries it).

    ``active`` is a JUDGMENT (all three spec conditions measured true). ``usable=False`` means
    the judgment could not be made — ``reason`` says why — and the overlay stays inactive with
    that reason in coverage (blind ≠ measured-quiet).
    """

    usable: bool
    active: bool
    reason: str
    #: "long_liquidation" (forced sells, down-wick) / "short_liquidation" mirror — set iff active.
    cascade_side: Optional[str] = None
    #: The dominant side's closed-minute notional (measured, post-cap) — journal/evidence value.
    bucket_liq_usdt: float = 0.0
    reception_status: ReceptionStatus = ReceptionStatus.MISSING
    coverage_start: Optional[datetime] = None
    coverage_end: Optional[datetime] = None
    last_received_at: Optional[datetime] = None
    calculation_version: str = "liquidation_cascade_v3"
    source: str = "unwired"
    available_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str) or not self.reason:
            raise ValueError("reason must be a non-empty string")
        if self.active and not self.usable:
            raise ValueError("an unusable fact cannot be active")
        if self.active and self.cascade_side not in ("long_liquidation", "short_liquidation"):
            raise ValueError("an active fact must carry its cascade side")
        if (
            isinstance(self.bucket_liq_usdt, bool)
            or not isinstance(self.bucket_liq_usdt, (int, float))
            or not math.isfinite(self.bucket_liq_usdt)
            or self.bucket_liq_usdt < 0.0
        ):
            raise ValueError("bucket_liq_usdt must be finite and non-negative")
        for name in ("coverage_start", "coverage_end", "last_received_at"):
            value = getattr(self, name)
            if value is not None and (value.tzinfo is None or value.utcoffset() is None):
                raise ValueError(f"{name} must be timezone-aware when present")
        if self.available_at is not None and (
            self.available_at.tzinfo is None or self.available_at.utcoffset() is None
        ):
            raise ValueError("available_at must be timezone-aware when present")
        if not self.source.strip() or not self.calculation_version.strip():
            raise ValueError("source and calculation_version must be non-empty")


def _read_metadata(read: Optional[ForceOrderRead]) -> dict:
    if read is None:
        return {}
    return {
        "reception_status": read.reception_status,
        "coverage_start": read.coverage_start,
        "coverage_end": read.coverage_end,
        "last_received_at": read.last_received_at,
        "source": read.source,
        "available_at": read.available_at,
    }


def _abstain(reason: str, read: Optional[ForceOrderRead] = None) -> LiquidationCascadeFact:
    return LiquidationCascadeFact(
        usable=False, active=False, reason=reason, **_read_metadata(read)
    )


def classify_liquidation_cascade(
    read: Optional[ForceOrderRead],
    *,
    candles_1m: Sequence[CandleBar],
    atr_15m: Optional[float],
    captured_at: datetime,
) -> LiquidationCascadeFact:
    """Judge the last closed minute for a liquidation cascade (pure, spec-literal).

    ``candles_1m`` must be CLOSED bars truncated to the coherent watermark (caller contract —
    the same closed-bar discipline as every other observe judgment).
    """
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("captured_at must be timezone-aware")
    if read is None:
        return _abstain("no_feed(collector_unwired)")
    if read.as_of > captured_at:
        # Do not propagate metadata from a future read into this older frame.
        return _abstain("feed_future(read_after_capture)")
    if not read.connected:
        return _abstain("feed_down(ws_disconnected)", read)
    if read.closed_minute_start is None:
        # The collector's coverage epoch says this minute was NOT fully observed (warmup /
        # reconnect / partial gap) — 3채널 REFUTE S1: blind must never read as measured-quiet.
        return _abstain("feed_gap(minute_unobserved)", read)
    partially_observed = (
        read.reception_status is ReceptionStatus.CONNECTED
        or (read.coverage_start is not None and read.coverage_start > read.closed_minute_start)
    )
    # A partial sum lower-bounds volume, but not side dominance: omitted BUY
    # liquidations can overturn a measured SELL majority (and its reversal test).
    if partially_observed:
        return _abstain("feed_gap(minute_partially_observed)", read)
    if read.reception_status is ReceptionStatus.NO_EVENT:
        return LiquidationCascadeFact(
            usable=True,
            active=False,
            reason="no_liquidation_event",
            bucket_liq_usdt=0.0,
            **_read_metadata(read),
        )
    long_notional = read.closed_long_liq_notional
    short_notional = read.closed_short_liq_notional
    total = long_notional + short_notional
    if not candles_1m:
        return _abstain("window_absent(m1)", read)
    atr = atr_15m
    if (
        atr is None
        or isinstance(atr, bool)
        or not isinstance(atr, (int, float))
        or not math.isfinite(atr)
        or atr <= 0.0
    ):
        return _abstain("atr_unavailable(m15)", read)

    # The judged bar = the closed 1m candle covering the read's closed minute. The two clocks come
    # from different sources (WS event time vs kline open_time), so require exact minute identity —
    # a mismatch means the kline window lags the bucket (or vice versa) and judging across it would
    # pair a bar with another minute's liquidations.
    bar = candles_1m[-1]
    if bar.open_time != read.closed_minute_start:
        return _abstain("clock_mismatch(m1_vs_bucket)", read)

    # 퀀트 S2-1 (spec literal 복원): the 5M floor gates the minute's SUM ("누계 |notional|") — a
    # max-dominant gate silently excluded exactly the mixed-liquidation whipsaw minutes the fades
    # most need to see. Dominance picks only the SIDE label (tie -> long, documented). 퀀트 S2-5:
    # the floor is the spec's BTC number; for every other symbol it is UNCALIBRATED
    # (census-pending) and the quiet reason says so.
    if total < CASCADE_NOTIONAL_FLOOR_USDT:
        return LiquidationCascadeFact(
            usable=True,
            active=False,
            reason=(
                "below_notional_floor"
                if read.symbol == "BTCUSDT"
                else "below_notional_floor(uncalibrated_floor)"
            ),
            bucket_liq_usdt=total,
            **_read_metadata(read),
        )
    bar_range = bar.high - bar.low
    if bar_range < CASCADE_RANGE_ATR15_MULT * atr:
        return LiquidationCascadeFact(
            usable=True,
            active=False,
            reason="range_below_2x_atr15",
            bucket_liq_usdt=total,
            **_read_metadata(read),
        )
    midpoint = (bar.high + bar.low) / 2.0
    if long_notional >= short_notional:
        cascade_side = "long_liquidation"
        reversed_close = bar.close >= midpoint  # hammer: down-wick, recovering close
    else:
        cascade_side = "short_liquidation"
        reversed_close = bar.close <= midpoint  # mirror: up-wick, fading close
    if not reversed_close:
        return LiquidationCascadeFact(
            usable=True,
            active=False,
            reason="no_reversal_close",
            bucket_liq_usdt=total,
            **_read_metadata(read),
        )
    return LiquidationCascadeFact(
        usable=True,
        active=True,
        reason="cascade_measured",
        cascade_side=cascade_side,
        bucket_liq_usdt=total,
        **_read_metadata(read),
    )


__all__ = [
    "CASCADE_ATR15_PERIOD",
    "CASCADE_ATR15_WINDOW_BARS",
    "CASCADE_RANGE_ATR15_MULT",
    "LiquidationCascadeFact",
    "classify_liquidation_cascade",
]
