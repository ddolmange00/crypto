"""Deterministic coherent SymbolSnapshot assembly from normalized facts."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import FrozenSet, Mapping, Optional, Sequence, Tuple

from auto_trade.market_data.health import (
    FUTURE_SKEW_TOLERANCE_SECONDS,
    DataHealth,
    DataHealthState,
    FieldRequirement,
    assess_fields,
)
from auto_trade.market_data.indicators import (
    DEFAULT_EMA_STACK_PERIODS,
    build_bar_flow_facts,
    build_range_vol_facts,
    build_trend_facts,
)
from auto_trade.market_data.kinetics import build_kinetics_facts
from auto_trade.market_data.models import (
    CandleBar,
    FundingSettlementFact,
    FundingScheduleFact,
    MarketConditionSet,
    OrderBookImbalanceFact,
    SymbolSnapshot,
    Timeframe,
    candle_admission_bound,
)
from auto_trade.market_data.quality import Observed


def coherent_watermark(
    fields: Mapping[str, Observed[object]],
    requirements: Tuple[FieldRequirement, ...],
    captured_at: datetime,
) -> datetime:
    """The coherent watermark = ``min(captured_at, required-field event_times)``.

    Every closed candle newer than this is truncated (below, and at the capture
    call-site before it hands the H1 window to the O5 classifier). This is the single
    SSOT both truncation sites derive from — capture re-derives it against the same
    ``fields``/``requirements`` so the H1 the classifier sees is byte-identical to the
    H1 the snapshot stores (double-locked by test_capture rederivation + this SSOT).
    """
    required_times = []
    for requirement in requirements:
        if not requirement.required:
            continue
        observed = fields.get(requirement.name)
        if observed is not None and observed.meta.event_time is not None:
            required_times.append(observed.meta.event_time)
    return min((captured_at, *required_times))


def build_symbol_snapshot(
    *,
    symbol: str,
    fields: Mapping[str, Observed[object]],
    candles: Mapping[Timeframe, Tuple[CandleBar, ...]],
    requirements: Tuple[FieldRequirement, ...],
    market_conditions: MarketConditionSet,
    captured_at: datetime,
    monotonic_now: float,
    allowed_fields: Optional[FrozenSet[str]] = None,
    klines_received_times: Optional[Mapping[Timeframe, datetime]] = None,
    funding_settlements: Tuple[FundingSettlementFact, ...] = (),
    funding_schedule: Optional[FundingScheduleFact] = None,
    orderbook_imbalance: Optional[OrderBookImbalanceFact] = None,
    trend_ema_periods: Optional[Mapping[Timeframe, Sequence[int]]] = None,
    kinetics_tick_series: Optional[
        Mapping[str, Sequence[Tuple[float, Optional[float]]]]
    ] = None,
) -> SymbolSnapshot:
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("captured_at must be timezone-aware")
    copied_fields = dict(fields)
    requirements = tuple(requirements)
    health = assess_fields(
        copied_fields,
        requirements,
        now=captured_at,
        monotonic_now=monotonic_now,
    )
    # 무결성 guard (fail-closed): a field observed after capture (beyond the shared
    # future-skew tolerance — same constant the quality contract accepts as normal
    # clock skew, so no dual standard) is a temporal impossibility (lookahead), a
    # field with an unknown event_time is temporally unverifiable, and an undeclared
    # field breaks the schema when an allowlist (O7 registry hook) is supplied. Any
    # violation forces UNUSABLE and records the offending names — candles are
    # truncated by the watermark, but point-in-time fields are flagged.
    future_boundary = captured_at + timedelta(seconds=FUTURE_SKEW_TOLERANCE_SECONDS)
    contracted_names = frozenset(requirement.name for requirement in requirements)

    def _violates_temporal_integrity(name: str, observed: Observed[object]) -> bool:
        if observed.meta.event_time is None:
            # Contracted None-time fields are already graded by assess_fields
            # (UNKNOWN_TIME -> invalid, required flag decides UNUSABLE/PARTIAL), so
            # they can never reach HEALTHY. Only uncontracted None-time fields could
            # ride along unassessed — block those here (fail-closed) without
            # collapsing optional-missing -> PARTIAL degradation into UNUSABLE.
            return name not in contracted_names
        return observed.meta.event_time > future_boundary

    temporal_violations = tuple(
        name
        for name, observed in copied_fields.items()
        if _violates_temporal_integrity(name, observed)
    )
    unknown_fields = (
        tuple(name for name in copied_fields if name not in allowed_fields)
        if allowed_fields is not None
        else ()
    )
    integrity_violations = temporal_violations + tuple(
        name for name in unknown_fields if name not in temporal_violations
    )
    if integrity_violations:
        merged_invalid = health.invalid_fields + tuple(
            name for name in integrity_violations if name not in health.invalid_fields
        )
        health = DataHealth(
            state=DataHealthState.UNUSABLE,
            missing_fields=health.missing_fields,
            stale_fields=health.stale_fields,
            invalid_fields=merged_invalid,
            gapped_fields=health.gapped_fields,
            unassessed_fields=tuple(
                name
                for name in health.unassessed_fields
                if name not in integrity_violations
            ),
        )
    watermark = coherent_watermark(copied_fields, requirements, captured_at)

    def _closed_bound(timeframe: Timeframe) -> datetime:
        # A bar may be trusted as closed only if it had already closed when its kline window was
        # RECEIVED — not merely by the later single capture clock. Because the klines GET completes
        # before the capture clock is read, a bar still forming at receive time can otherwise slip
        # under the watermark and be promoted to a closed bar carrying a stale prefix (repaint). The
        # per-timeframe receive clock caps admission below the watermark; when unsupplied the bound
        # is the watermark alone (byte-identical to the prior behaviour).
        received = (
            None if klines_received_times is None
            else klines_received_times.get(timeframe)
        )
        return candle_admission_bound(watermark, received)

    closed_candles = {
        timeframe: tuple(
            candle for candle in series if candle.close_time <= _closed_bound(timeframe)
        )
        for timeframe, series in candles.items()
    }

    def _field_identity(observed: Observed[object]) -> dict:
        """Hash additive contract metadata only when it differs from legacy defaults."""

        payload = {
            "value": observed.value,
            "source": observed.meta.source,
            "event_time": (
                observed.meta.event_time.isoformat()
                if observed.meta.event_time is not None
                else None
            ),
            "received_time": observed.meta.received_time.isoformat(),
            "sequence": observed.meta.sequence,
            "quality": observed.meta.quality.value,
        }
        if observed.meta.available_at != observed.meta.received_time:
            payload["available_at"] = observed.meta.available_at.isoformat()
        if observed.meta.reception_status.value != "delivered":
            payload["reception_status"] = observed.meta.reception_status.value
        if observed.meta.coverage != "point":
            payload["coverage"] = observed.meta.coverage
        if observed.meta.calculation_version != "raw_v1":
            payload["calculation_version"] = observed.meta.calculation_version
        return payload

    identity = {
        "symbol": symbol.strip().upper(),
        "captured_at": captured_at.isoformat(),
        "watermark": watermark.isoformat(),
        "fields": {
            name: _field_identity(observed)
            for name, observed in sorted(copied_fields.items())
        },
        "candles": {
            timeframe.value: [
                (
                    candle.open_time.isoformat(),
                    candle.close_time.isoformat(),
                    candle.open,
                    candle.high,
                    candle.low,
                    candle.close,
                    candle.volume,
                )
                for candle in series
            ]
            for timeframe, series in sorted(
                closed_candles.items(), key=lambda item: item[0].value
            )
        },
        "condition_revision": market_conditions.revision,
        # Deliberately ABSENT from the fingerprint: the DC-4 ``trend_facts`` block, the DC-2
        # ``bar_flow_facts`` block, the S1a ``range_vol_facts`` block, and the DC-1 per-bar flow
        # fields they derive from (one rationale for all four). The frame_id identifies the
        # *market frame*, and every derived fact is a pure function of the closed candles already
        # hashed above plus statically declared periods — adding it would contribute zero
        # discriminating power while breaking byte-identity with every pre-DC-4 frame_id (and with
        # every persisted
        # decision that references one). Note this also means the SAME OHLCV window fingerprints
        # identically whether or not the source carried the taker aggregates.
    }
    # Preserve the historical frame identity when no settlement source was mounted.  A non-empty
    # settlement set is raw point-in-time market evidence (not a candle-derived advisory), so it
    # must participate in identity; the absent optional source must not rewrite every legacy frame.
    witnesses = market_conditions.witnesses_json()
    if witnesses is not None:
        identity["condition_witnesses"] = json.loads(witnesses)
    if funding_settlements:
        identity["funding_settlements"] = [
            {
                "settlement_at": item.settlement_at.isoformat(),
                "funding_rate": item.funding_rate,
                "mark_price": item.mark_price,
                "available_at": item.available_at.isoformat(),
                "source": item.source,
            }
            for item in funding_settlements
        ]
    if funding_schedule is not None:
        identity["funding_schedule"] = {
            "interval_hours": funding_schedule.interval_hours,
            "anchor_settlement_at": funding_schedule.anchor_settlement_at.isoformat(),
            "available_at": funding_schedule.available_at.isoformat(),
            "source": funding_schedule.source,
        }
    if orderbook_imbalance is not None:
        identity["orderbook_imbalance"] = {
            "usable": orderbook_imbalance.usable,
            "reason": orderbook_imbalance.reason,
            "formula_version": orderbook_imbalance.formula_version,
            "window_bps": orderbook_imbalance.window_bps,
            "bid_notional": orderbook_imbalance.bid_notional,
            "ask_notional": orderbook_imbalance.ask_notional,
            "imbalance": orderbook_imbalance.imbalance,
            "spread_bps": orderbook_imbalance.spread_bps,
            "bid_levels": orderbook_imbalance.bid_levels,
            "ask_levels": orderbook_imbalance.ask_levels,
            "last_update_id": orderbook_imbalance.last_update_id,
            "received_at": (
                None
                if orderbook_imbalance.received_at is None
                else orderbook_imbalance.received_at.isoformat()
            ),
            "requested_limit": orderbook_imbalance.requested_limit,
            "bid_band_covered": orderbook_imbalance.bid_band_covered,
            "ask_band_covered": orderbook_imbalance.ask_band_covered,
            "book_kind": orderbook_imbalance.book_kind,
            "sync_state": orderbook_imbalance.sync_state,
            "gap_count": orderbook_imbalance.gap_count,
            "resync_count": orderbook_imbalance.resync_count,
            "coverage": orderbook_imbalance.coverage,
            "reception_status": orderbook_imbalance.reception_status.value,
        }
    encoded = json.dumps(
        identity, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str
    )
    frame_id = f"frame-{hashlib.sha256(encoded.encode()).hexdigest()[:24]}"
    return SymbolSnapshot(
        frame_id=frame_id,
        symbol=symbol,
        captured_at=captured_at,
        coherent_watermark=watermark,
        fields=copied_fields,
        candles=closed_candles,
        data_health=health,
        market_conditions=market_conditions,
        # Derived from the truncated closed window (not the raw fetch), so the stack/slope a
        # consumer reads is computed over exactly the bars the snapshot exposes.
        trend_facts={
            timeframe: build_trend_facts(
                series,
                # 지평이 시간 선언이므로 TF 없이는 봉 수가 나오지 않는다(horizons.bars_for).
                tf=timeframe,
                ema_periods=(
                    trend_ema_periods[timeframe]
                    if trend_ema_periods is not None and timeframe in trend_ema_periods
                    else DEFAULT_EMA_STACK_PERIODS
                ),
            )
            for timeframe, series in closed_candles.items()
        },
        # Same window, same anti-lookahead guarantee as the trend block above: the per-bar taker
        # delta / CVD reads are derived from the truncated closed candles, never the raw fetch.
        bar_flow_facts={
            timeframe: build_bar_flow_facts(series, tf=timeframe)
            for timeframe, series in closed_candles.items()
        },
        # Same window, same anti-lookahead guarantee as the two blocks above: the OHLC range-volatility
        # estimators read the truncated closed candles, never the raw fetch (a still-forming bar's
        # high/low repaints, so feeding it here would be a lookahead-class error).
        range_vol_facts={
            timeframe: build_range_vol_facts(series)
            for timeframe, series in closed_candles.items()
        },
        # U4: the change-rate organ. Bar-aligned series come from the SAME truncated closed window
        # as the three blocks above (same anti-lookahead guarantee); tick series come from the
        # caller-supplied point-in-time history (``(source event epoch, value)`` pairs already
        # filtered to what this frame could know) and are differentiated on their OWN source clock
        # — never interpolated onto the bar grid. Absent history yields an abstaining reading with
        # its reason, never a fabricated rate.
        kinetics_facts=build_kinetics_facts(
            closed_candles, tick_series=kinetics_tick_series
        ),
        # The transport clock the truncation above used, carried forward so a consumer can judge
        # candle freshness against the instant the window was observable instead of the capture
        # clock read after every later field GET. Restricted to the timeframes actually stored so
        # the snapshot never claims a receive clock for a window it does not carry.
        klines_received_times=(
            {}
            if klines_received_times is None
            else {
                timeframe: received
                for timeframe, received in klines_received_times.items()
                if timeframe in closed_candles
            }
        ),
        funding_settlements=funding_settlements,
        funding_schedule=funding_schedule,
        orderbook_imbalance=orderbook_imbalance,
    )


__all__ = ["build_symbol_snapshot", "coherent_watermark"]
