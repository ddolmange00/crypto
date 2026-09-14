"""관측 kinetics — 시리즈별 level / velocity / acceleration (U4, pure).

A derived organ, not a new fetch: every series here is already observed somewhere in the tree
(closed klines, the durable flow-observation rows, the in-memory LSR windows the positioning GET
already returns). What was missing is the DERIVATIVE — 대표님: "수치값 하나만 나와서 매매에 참고가
안 된다 — 변화율이 중요하다."

Three rules make the readings trustworthy rather than decorative.

1. **Differentiate over ACTUAL elapsed time.** ``velocity = (x_t − x_{t−h}) / (t − t_{h})`` where
   ``t`` is the SOURCE clock (bar index for klines-derived series, event-time seconds for tick
   series), never an assumed 45 s cadence. Acceleration is the same operation applied to two
   consecutive velocities, divided by the distance between their MIDPOINTS — the correct central
   form for irregular sampling, so a series that ramps linearly in time reads constant velocity and
   zero acceleration however unevenly its samples arrived.
2. **A re-delivered bucket is not a new observation.** The ``/futures/data`` ratio endpoints
   republish the same 5 m bucket on every scan tick; deduplication is therefore by SOURCE ``t``
   (last value wins for one ``t``). A genuinely new observation carrying the SAME value is kept —
   "no change" is a real reading, and collapsing it would fabricate a longer flat stretch.
3. **No window is silently shortened.** Horizons and normalization windows are declared in SECONDS
   (their meaning), and the bar count is derived per timeframe at use time. When the available
   history does not reach a declared horizon the reading is ``None`` and ``insufficient_history``
   names the requirement that was short, with ``bars_available`` / ``bars_required`` beside it —
   a shorter substitute window would be a different statistic wearing the same name.

Normalization is the tree's ONE robust z (``observe/robust_stats.robust_zscore``: median + MAD)
against a baseline that EXCLUDES the current anchor — the same ordering
``indicators.bar_delta_robust_z`` and ``app/flow_reader`` already use.

Pure and replay-deterministic: no clock, no I/O, no config. The caller owns point-in-time slicing
(feeding an unclosed bar, or a history row the frame could not yet know, is a lookahead-class
error this module cannot detect).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

from auto_trade.market_data.indicators import (
    RANGE_VOL_PERIOD,
    TREND_ATR_PERIOD,
    _range_variances,
    _range_vol,
    cumulative_volume_delta,
    wilder_atr_series,
)
from auto_trade.market_data.models import (
    KINETICS_BAR_SERIES,
    KINETICS_TICK_SERIES,
    CandleBar,
    KineticsFacts,
    KineticsReading,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.market_data.robust_stats import robust_zscore

# ──────────── 지평선 정책 (SSOT — 이 표 하나만 고치면 전 소비자가 따라온다) ────────────
#
# 2026-09-13 대표님 지시: 분석마다 봉 수를 박아두지 말 것("14봉을 모든 TF에 똑같이" 기각). 지평선의
# 의미는 시간이고, 봉 수는 TF 별로 유도되는 파생값이다 — 그래야 같은 선언이 모든 TF 에서 같은
# "기간"을 뜻한다. 후속 horizon-policy 슬라이스가 이 표 하나를 교체하면 전 소비자가 함께 움직인다.
#
# TF 별 시간 의미 (# unverified initial — 문헌/실측 검증 전 초기값):
#   * 1m  = 집행(execution)  — 분·십분 단위 미시 변화율. 맥락 창 ≈ 1~4 h.
#   * 5m  = 트리거(trigger)   — 십분~시간 단위. 맥락 창 ≈ 4~24 h.
#   * 15m = 셋업(setup)      — 시간~반나절. 맥락 창 ≈ 1~4 d.
#   * 1h  = 구조(structure)  — 반나절~하루. 맥락 창 ≈ 1~4 w.
#   * 4h  = 레짐(regime)     — 하루~수일. 맥락 창 ≈ 30~90 d.
#
# ``KINETICS_HORIZON_SECONDS`` = 미분 지평선(변화율을 재는 구간). ``KINETICS_Z_WINDOW_SECONDS`` =
# 정규화(robust z) 맥락 창 — 위 "맥락 창" 범위의 **하한**을 취한다(상한은 현재 fetch 창이 닿지
# 않아 전부 ``insufficient_history`` 가 되므로, 늘리는 것은 캔들 이력 확장 슬라이스의 몫이다).
# 3m/30m/1d 는 표에 없다 = 그 TF 의 지평선 의미가 아직 정해지지 않았다는 뜻이고, 임의로 만들어
# 넣지 않는다(0-A: 추정 금지). 그 TF 는 kinetics 블록을 생산하지 않는다.
KINETICS_HORIZON_SECONDS: Mapping[Timeframe, Tuple[int, ...]] = {
    Timeframe.M1: (180, 300, 900),
    Timeframe.M5: (300, 900, 1800, 3600),
    Timeframe.M15: (900, 1800, 3600, 7200),
    Timeframe.H1: (3600, 7200, 14400, 28800),
    Timeframe.H4: (14400, 28800, 43200, 86400),
}
KINETICS_Z_WINDOW_SECONDS: Mapping[Timeframe, int] = {
    Timeframe.M1: 3600,        # 1 h
    Timeframe.M5: 14400,       # 4 h
    Timeframe.M15: 86400,      # 1 d
    Timeframe.H1: 604800,      # 1 w
    Timeframe.H4: 2592000,     # 30 d
}
#: Minimum baseline samples before a robust z is trustworthy. NOT a new dial — it is the floor the
#: tree's other robust-z consumers already fixed (``binance_rest._DIVERGENCE_MIN_SAMPLES = 20``,
#: ``indicators.BAR_FLOW_MIN_SAMPLES = 20``, ``app/flow_reader`` ``*_min_samples``).
KINETICS_MIN_SAMPLES = 20
#: Upper bound on how many samples a robust-z baseline actually evaluates. NOT a shortened window:
#: the samples are drawn EVENLY ACROSS the declared normalization span (a newest-tail cap would be
#: the silent shortening the horizon policy forbids), so the median/MAD still describe the whole
#: window's distribution. The bound exists because the tick planes are sampled per scan tick — a
#: 30-day window is ~86k rows, and evaluating a velocity at every one of them for every horizon on
#: every timeframe would cost millions of operations per symbol per tick for a statistic that is
#: already saturated. The number is the rolling-window row count the positioning producer already
#: standardizes its own robust z against (``binance_rest._DIVERGENCE_HISTORY_LIMIT`` = 288), and it
#: is an order of magnitude above the min-n floor above. ``KineticsReading.z_baseline_samples`` and
#: ``velocity_baseline_samples`` record what was actually used, so a later pooled measurement is
#: never guessing.
#:
#: MEASURED (2026-09-13, this host, the live worst case of ~20k per-tick samples over the 7-day
#: read cap, H1 horizons): the capped baseline costs 8.3-9.6 ms and reads ``level_z = 1.2173``; the
#: full window costs 50.6-52.1 ms and reads ``1.3357``. So the cap is ~6x cheaper and lands within
#: ~9% of the full-window statistic — where the previous FIXED stride, on a periodic input, was off
#: by three orders of magnitude (A3 #7). Full-window stats are not affordable per symbol per tick
#: across 13 series x 5 timeframes; this is the measurement behind keeping a cap at all. Identical
#: under PYTHONHASHSEED 0/7/999 — the draw is replay-stable across processes, not just within one.
KINETICS_Z_MAX_BASELINE = 288
#: Ratio series measured in LOG space: a ratio's arithmetic change is asymmetric (1.0 -> 1.5 and
#: 1.5 -> 1.0 are the same move in opposite directions but differ in magnitude), so the crowd/taker
#: ratios are differentiated on ``ln(ratio)`` — the same transform the divergence producer applies
#: (``binance_rest._log_divergence``).
KINETICS_LOG_RATIO_SERIES = frozenset({"global_lsr", "top_position_lsr", "taker_ratio"})
#: Series whose LEVEL is window-relative (a cumulative sum whose origin is the slice's first bar),
#: so only the offset-invariant derivatives are exposed. Same stance as ``indicators._flow_window``.
KINETICS_CUMULATIVE_SERIES = frozenset({"price_log_return", "cvd"})

_UNIT_BY_BASIS = {"bar": "per_bar", "event_time": "per_second"}
_CVD_UNIT = "per_traded_base_volume"


def _clean_points(
    points: Iterable[Tuple[float, Optional[float]]]
) -> Tuple[Tuple[float, ...], Tuple[float, ...], Optional[float]]:
    """Finite, ascending, one value per distinct source ``t`` — plus the NEWEST DECLARED ``t``.

    The dedup key is the SOURCE coordinate, never the value: a republished 5 m bucket collapses to
    one observation, while two distinct observations that happen to carry the same number stay two
    (0.0 change is a real reading — see the module docstring, rule 2).

    The third return value is the newest timestamp the caller DECLARED, whether or not a value came
    with it. Dropping an absent value is right (it carries no information), but dropping its SLOT
    silently promotes an older observation to "newest" — after a CVD hole that returned a
    25-hour-old velocity as the current reading with nothing marked short (A3 #3). The anchor is
    therefore the declared newest instant, and :func:`series_kinetics` abstains when no value sits
    on it.
    """
    collected: dict[float, float] = {}
    newest: Optional[float] = None
    for point in points:
        if point is None:
            continue
        stamp, value = point
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
            continue
        stamp = float(stamp)
        if not math.isfinite(stamp):
            continue
        if newest is None or stamp > newest:
            newest = stamp
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        value = float(value)
        if not math.isfinite(value):
            continue
        collected[stamp] = value
    ordered = sorted(collected)
    return tuple(ordered), tuple(collected[stamp] for stamp in ordered), newest


def _at_or_before(stamps: Sequence[float], target: float) -> Optional[int]:
    """Index of the newest sample at or before ``target``, or ``None`` when history stops short."""
    position = bisect_right(stamps, target) - 1
    return position if position >= 0 else None


def _rate(
    stamps: Sequence[float],
    values: Sequence[float],
    newer: int,
    older: int,
    denominators: Optional[Sequence[float]],
) -> Optional[float]:
    """``Δvalue / Δdenominator`` between two anchors, or ``None`` when the span is degenerate.

    ``denominators`` lets a series be differentiated against something other than its own clock —
    CVD is differentiated against TRADED VOLUME (research: net aggressor flow only means something
    relative to how much traded), so a busy window and a quiet one are comparable.
    """
    span = (
        stamps[newer] - stamps[older]
        if denominators is None
        else denominators[newer] - denominators[older]
    )
    if not math.isfinite(span) or span <= 0:
        return None
    value = (values[newer] - values[older]) / span
    return value if math.isfinite(value) else None


def _baseline_indices(
    stamps: Sequence[float], anchor: int, window: float, *, cap: int
) -> Tuple[int, ...]:
    """Indices strictly EARLIER than ``anchor`` inside the normalization window, at most ``cap``.

    The anchor is never part of its own baseline (the "z before record" ordering the divergence
    producer, the DC-2 delta z and the 42i-h flow reader all use). ``stamps`` is sorted, so the
    window start is a bisect rather than a walk — the series can be 30 days of per-tick rows.

    When the window holds more samples than ``cap``, it is split into ``cap`` equal strata and ONE
    index is drawn from each — so the sample still spans the whole window (keeping only the newest
    ``cap`` would quietly answer a different question over a shorter span) while its offset inside
    each stratum varies deterministically.

    The offset is the point (A3 #7). A FIXED stride is phase-locked: on a periodic series whose
    period divides the stride it samples one phase only, the MAD collapses toward zero and the z
    explodes (measured: 2.363 against the full baseline vs 3371.779 against a 4-aliased stride).
    The offset here is a deterministic function of the stratum and of the anchor's own timestamp —
    replay-stable (same frame in, same indices out; no RNG, no clock) yet not aligned to any
    period of the data.
    """
    start = bisect_left(stamps, stamps[anchor] - window)
    if start >= anchor:
        return ()
    count = anchor - start
    if count <= cap:
        return tuple(range(start, anchor))
    # SplitMix-style integer mixer: cheap, deterministic, and decorrelated between neighbouring
    # strata (a linear offset would re-introduce the very aliasing this exists to break). Built from
    # plain integer arithmetic rather than ``hash()`` — CPython does not randomize int/tuple hashes
    # today, but it does not CONTRACT that either, and a replay whose baseline shifted with the
    # interpreter would be irreproducible for a reason nothing in the data explains.
    seed = (
        (int(stamps[anchor] * 1000.0) * 0x9E3779B97F4A7C15)
        ^ (count * 0xC2B2AE3D27D4EB4F)
        ^ (cap * 0x165667B19E3779F9)
    ) & 0xFFFFFFFFFFFFFFF
    chosen = set()
    for step in range(cap):
        lower = start + (step * count) // cap
        upper = start + ((step + 1) * count) // cap
        if upper <= lower:
            continue
        mixed = (seed ^ (step * 0x9E3779B97F4A7C15)) & 0xFFFFFFFFFFFFFFF
        mixed ^= mixed >> 29
        mixed = (mixed * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFF
        mixed ^= mixed >> 32
        chosen.add(lower + mixed % (upper - lower))
    return tuple(sorted(chosen))


def series_kinetics(
    points: Iterable[Tuple[float, Optional[float]]],
    horizons: Sequence[int],
    *,
    series: str,
    basis: str,
    bar_seconds: int,
    z_window_seconds: int,
    min_samples: int = KINETICS_MIN_SAMPLES,
    max_baseline: int = KINETICS_Z_MAX_BASELINE,
    denominators: Optional[Sequence[Optional[float]]] = None,
    expose_level: bool = True,
    unit: Optional[str] = None,
) -> KineticsReading:
    """Level + first/second derivative of ONE series over each declared horizon (pure).

    ``points`` are ``(t, value)`` pairs on the series' own clock — NOMINAL BARS
    (``close_time / bar_seconds``) for ``basis="bar"``, event-time SECONDS for
    ``basis="event_time"`` — in any order, with duplicates and holes allowed (both are handled
    explicitly, see :func:`_clean_points`). ``horizons`` are durations in SECONDS; the bar-basis
    lookback is ``horizon // bar_seconds`` bars, so one declaration means the same elapsed time on
    every timeframe. A point may carry ``None``: its slot still fixes the newest instant, so an
    absent newest value abstains instead of promoting an older reading.

    ``denominators`` (optional, aligned 1:1 to the DEDUPLICATED points via the same ``t`` order)
    replaces the clock in the velocity divisor — supplied only for CVD, which is normalized by
    traded volume rather than by time.

    Every reading abstains independently with ``None``; nothing is ever fabricated, and no window
    is silently shortened (a horizon the history cannot reach is named in
    ``insufficient_history``).
    """
    if basis not in _UNIT_BY_BASIS:
        raise ValueError("kinetics basis must be 'bar' or 'event_time'")
    if isinstance(bar_seconds, bool) or not isinstance(bar_seconds, int) or bar_seconds <= 0:
        raise ValueError("kinetics bar_seconds must be a positive integer")
    declared = tuple(sorted(int(horizon) for horizon in horizons))
    if not declared or any(horizon <= 0 for horizon in declared):
        raise ValueError("kinetics horizons must be positive integers of seconds")

    raw = list(points)
    stamps, values, newest_declared = _clean_points(raw)
    denominator_series: Optional[Tuple[float, ...]] = None
    if denominators is not None:
        lookup = {}
        for (stamp, value), denominator in zip(raw, denominators):
            if value is None or denominator is None:
                continue
            lookup[float(stamp)] = float(denominator)
        if all(stamp in lookup for stamp in stamps):
            denominator_series = tuple(lookup[stamp] for stamp in stamps)

    samples = len(stamps)
    gaps = tuple(right - left for left, right in zip(stamps, stamps[1:]))
    # ``t`` is bars on the bar basis, so a gap of 2 bars on a 15m window is 1800 s — the reported
    # gap is always SECONDS so two series on different clocks stay comparable.
    seconds_per_unit = float(bar_seconds) if basis == "bar" else 1.0
    max_gap_seconds = max(gaps) * seconds_per_unit if gaps else None
    span_seconds = (stamps[-1] - stamps[0]) * seconds_per_unit if samples >= 2 else None
    # The lookback for one horizon, in the series' OWN clock units.
    def _lookback(horizon: int) -> float:
        return float(horizon // bar_seconds) if basis == "bar" else float(horizon)

    required_seconds = max(max(declared), int(z_window_seconds))
    bars_available = samples if basis == "bar" else None
    bars_required = (
        max(required_seconds // bar_seconds, 1) if basis == "bar" else None
    )
    z_window_units = z_window_seconds / seconds_per_unit

    velocity: dict[int, Optional[float]] = {}
    velocity_z: dict[int, Optional[float]] = {}
    acceleration: dict[int, Optional[float]] = {}
    short: List[str] = []

    # The anchor must sit on the newest DECLARED instant. A series whose newest value is absent is
    # blind NOW — returning the newest value it still has would report an old rate as the current
    # one (A3 #3). Both abstentions name themselves so "never observed" and "observed, unreadable"
    # stay distinguishable.
    if samples == 0 or (newest_declared is not None and stamps[-1] != newest_declared):
        empty = {horizon: None for horizon in declared}
        return KineticsReading(
            series=series,
            basis=basis,
            unit=unit or _UNIT_BY_BASIS[basis],
            level=None,
            level_z=None,
            velocity=dict(empty),
            velocity_z=dict(empty),
            acceleration=dict(empty),
            independent_samples=samples,
            max_gap_seconds=max_gap_seconds,
            span_seconds=span_seconds,
            required_seconds=required_seconds,
            bars_available=bars_available,
            bars_required=bars_required,
            z_baseline_samples=0,
            velocity_baseline_samples={horizon: 0 for horizon in declared},
            insufficient_history=("no_samples",) if samples == 0 else ("anchor_absent",),
        )

    anchor = samples - 1
    level = values[anchor] if expose_level else None
    # A3 #2: a z is a position inside a DECLARED distribution. When the history does not reach back
    # across that window the distribution was never observed, so no z is published — recording
    # ``z_window`` beside a number standardized against 1/1000th of the declared width told a
    # consumer the reading was weak while still handing it the number. The level and the velocity
    # are still real measurements; only the standardization is withheld.
    z_window_covered = span_seconds is not None and span_seconds >= z_window_seconds
    if not z_window_covered:
        short.append("z_window")
    # Drawing the baseline at all is skipped when nothing will be standardized against it — the 4h
    # lens is permanently uncovered under the 7-day read cap, so this is the common path, not a
    # corner.
    baseline_indices = (
        _baseline_indices(stamps, anchor, z_window_units, cap=max(1, int(max_baseline)))
        if z_window_covered
        else ()
    )
    level_baseline = [values[index] for index in baseline_indices]
    level_z = (
        robust_zscore(level, level_baseline, min_samples=min_samples)
        if expose_level and z_window_covered
        else None
    )
    velocity_baseline_samples: dict[int, int] = {}

    for horizon in declared:
        lookback = _lookback(horizon)
        if lookback <= 0:
            # The horizon is shorter than one bar of this timeframe — it cannot be measured HERE
            # (a finer timeframe owns it), and rounding it up to one bar would silently answer a
            # different question.
            velocity[horizon] = None
            velocity_z[horizon] = None
            acceleration[horizon] = None
            velocity_baseline_samples[horizon] = 0
            short.append(f"horizon_below_one_bar:{horizon}")
            continue

        def _partner(index: int) -> Optional[int]:
            """The older anchor of this horizon, or ``None`` when it is not measurable there.

            ``_at_or_before`` guarantees the partner is at least ``lookback`` back, never less —
            so on a GAPPY bar window it can be far more. On the bar basis the cadence is known, so
            an overshoot beyond half a bar means bars are missing inside the window and the reading
            would be a much longer velocity wearing this horizon's label (A3 #6: a 180 s horizon
            whose partner sat 49 bars back). That is refused rather than relabelled. The tick basis
            has no nominal cadence, so there the at-or-before partner is the contract.
            """
            older = _at_or_before(stamps, stamps[index] - lookback)
            if older is None or older == index:
                return None
            if basis == "bar" and abs((stamps[index] - stamps[older]) - lookback) > 0.5:
                return None
            return older

        def _velocity_at(index: int) -> Optional[float]:
            older = _partner(index)
            if older is None:
                return None
            return _rate(stamps, values, index, older, denominator_series)

        anchor_partner = _at_or_before(stamps, stamps[anchor] - lookback)
        current = _velocity_at(anchor)
        velocity[horizon] = current
        if current is None:
            short.append(
                f"cadence_gap:{horizon}"
                if anchor_partner is not None and anchor_partner != anchor
                else f"horizon:{horizon}"
            )
        horizon_baseline = [
            value
            for value in (_velocity_at(index) for index in baseline_indices)
            if value is not None
        ]
        velocity_baseline_samples[horizon] = len(horizon_baseline)
        velocity_z[horizon] = (
            robust_zscore(current, horizon_baseline, min_samples=min_samples)
            if z_window_covered
            else None
        )

        # Acceleration = the change between two CONSECUTIVE horizon velocities, divided by the
        # distance between their midpoints — the central form, so a linear ramp reads exactly zero
        # whatever the sampling irregularity.
        acceleration[horizon] = None
        middle = _partner(anchor)
        if current is not None and middle is not None and middle != anchor:
            previous = _velocity_at(middle)
            if previous is not None:
                oldest = _partner(middle)
                if oldest is not None and oldest != middle:
                    separation = (stamps[anchor] - stamps[oldest]) / 2.0
                    if denominator_series is not None:
                        separation = (
                            denominator_series[anchor] - denominator_series[oldest]
                        ) / 2.0
                    if math.isfinite(separation) and separation > 0:
                        value = (current - previous) / separation
                        acceleration[horizon] = value if math.isfinite(value) else None

    return KineticsReading(
        series=series,
        basis=basis,
        unit=unit or _UNIT_BY_BASIS[basis],
        level=level,
        level_z=level_z,
        velocity=velocity,
        velocity_z=velocity_z,
        acceleration=acceleration,
        independent_samples=samples,
        max_gap_seconds=max_gap_seconds,
        span_seconds=span_seconds,
        required_seconds=required_seconds,
        bars_available=bars_available,
        bars_required=bars_required,
        z_baseline_samples=len(level_baseline),
        velocity_baseline_samples=velocity_baseline_samples,
        insufficient_history=tuple(short),
    )


# ──────────── 시리즈 조립 (봉 기반) ────────────


def _bar_points(
    series: Sequence[CandleBar], values: Sequence[Optional[float]], *, bar_seconds: int
) -> Tuple[Tuple[float, Optional[float]], ...]:
    """``(bar clock, value)`` pairs aligned 1:1 to the closed window (holes stay ``None``).

    The clock is the bar's own ``close_time`` expressed in NOMINAL BARS
    (``close_time_epoch / bar_seconds``), not its ordinal. On a gapless window the two are identical
    up to a constant offset — every difference is exactly 1 per bar — so the per-bar velocity unit
    and every existing reading are preserved. On a window with MISSING bars they differ, and only
    the time coordinate is honest: four M1 bars at ordinals 0, 1, 50, 51 span 3060 s, which the
    ordinal clock reported as 180 s with a 60 s max gap (A3 #6).
    """
    return tuple(
        (bar.close_time.timestamp() / bar_seconds, value)
        for bar, value in zip(series, values)
    )


def _log_price_series(series: Sequence[CandleBar]) -> Tuple[Optional[float], ...]:
    """Cumulative log return vs the window's first close — the price series' integrator.

    Differentiating it gives the mean log return per bar (offset-invariant), which is why the level
    itself is never exposed: it is relative to whichever bar the fetched window happens to start on.
    """
    if not series:
        return ()
    base = series[0].close
    if base <= 0:
        return tuple(None for _ in series)
    return tuple(math.log(bar.close / base) for bar in series)


def _atr_close_series(
    series: Sequence[CandleBar], *, period: int = TREND_ATR_PERIOD
) -> Tuple[Optional[float], ...]:
    """Wilder ATR expressed as a fraction of the bar's own close (dimensionless width)."""
    atr = wilder_atr_series(series, period)
    return tuple(
        None if value is None or bar.close <= 0 else value / bar.close
        for value, bar in zip(atr, series)
    )


def _range_vol_series(
    series: Sequence[CandleBar], *, period: int = RANGE_VOL_PERIOD
) -> Tuple[Tuple[Optional[float], ...], Tuple[Optional[float], ...]]:
    """Rolling Garman-Klass / Rogers-Satchell width at every bar with a FULL ``period`` window.

    Reuses the S1a estimators and their single smoothing definition (``indicators._range_vol``), so
    the value differentiated here is byte-identical to the one ``RangeVolFacts`` reports.
    """
    pairs = _range_variances(series)
    if len(pairs) < len(series):
        # A dropped bar would misalign the series against the bar index; the estimators only drop a
        # malformed bar, which the CandleBar invariants make unreachable — fail closed rather than
        # emit a silently shifted series.
        return tuple(None for _ in series), tuple(None for _ in series)
    gk: List[Optional[float]] = []
    rs: List[Optional[float]] = []
    for end in range(len(pairs)):
        if end + 1 < period:
            gk.append(None)
            rs.append(None)
            continue
        window = pairs[end + 1 - period : end + 1]
        gk.append(_range_vol([value for value, _ in window]))
        rs.append(_range_vol([value for _, value in window]))
    return tuple(gk), tuple(rs)


def _bar_readings(
    series: Sequence[CandleBar],
    *,
    horizons: Sequence[int],
    bar_seconds: int,
    z_window_seconds: int,
    min_samples: int,
    max_baseline: int,
) -> dict:
    """Every bar-aligned series' reading for ONE timeframe's closed window."""
    gk, rs = _range_vol_series(series)
    cvd = cumulative_volume_delta(series)
    volumes: List[Optional[float]] = []
    running = 0.0
    for bar in series:
        running += bar.volume
        volumes.append(running)
    columns = {
        "price_log_return": _log_price_series(series),
        "atr_close": _atr_close_series(series),
        "gk_vol": gk,
        "rs_vol": rs,
        "cvd": tuple(cvd),
    }
    readings = {}
    for name in KINETICS_BAR_SERIES:
        values = columns[name]
        readings[name] = series_kinetics(
            _bar_points(series, values, bar_seconds=bar_seconds),
            horizons,
            series=name,
            basis="bar",
            bar_seconds=bar_seconds,
            z_window_seconds=z_window_seconds,
            min_samples=min_samples,
            max_baseline=max_baseline,
            denominators=volumes if name == "cvd" else None,
            expose_level=name not in KINETICS_CUMULATIVE_SERIES,
            unit=_CVD_UNIT if name == "cvd" else None,
        )
    return readings


def _tick_readings(
    tick_series: Mapping[str, Sequence[Tuple[float, Optional[float]]]],
    *,
    horizons: Sequence[int],
    bar_seconds: int,
    z_window_seconds: int,
    min_samples: int,
    max_baseline: int,
) -> dict:
    """Every tick series' reading, differentiated on its own SOURCE event clock."""
    readings = {}
    for name in KINETICS_TICK_SERIES:
        points = tuple(tick_series.get(name) or ())
        if name in KINETICS_LOG_RATIO_SERIES:
            points = tuple(
                (stamp, math.log(value))
                for stamp, value in points
                if value is not None
                and not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(float(value))
                and float(value) > 0
            )
        readings[name] = series_kinetics(
            points,
            horizons,
            series=name,
            basis="event_time",
            bar_seconds=bar_seconds,
            z_window_seconds=z_window_seconds,
            min_samples=min_samples,
            max_baseline=max_baseline,
        )
    return readings


def build_kinetics_facts(
    closed_candles: Mapping[Timeframe, Sequence[CandleBar]],
    *,
    tick_series: Optional[Mapping[str, Sequence[Tuple[float, Optional[float]]]]] = None,
    horizon_seconds: Mapping[Timeframe, Tuple[int, ...]] = KINETICS_HORIZON_SECONDS,
    z_window_seconds: Mapping[Timeframe, int] = KINETICS_Z_WINDOW_SECONDS,
    min_samples: int = KINETICS_MIN_SAMPLES,
    max_baseline: int = KINETICS_Z_MAX_BASELINE,
) -> Mapping[Timeframe, KineticsFacts]:
    """One :class:`KineticsFacts` per timeframe the horizon policy covers.

    ``closed_candles`` must already be truncated to the frame's coherent watermark (the builder
    hands the SAME window the snapshot exposes) and ``tick_series`` must already be filtered to
    what the frame could know — this module cannot detect a lookahead, it only measures.

    A timeframe absent from the horizon policy produces NO fact (rather than a fact measured over
    invented horizons), and a timeframe with no candles is skipped: the snapshot contract forbids
    a fact for a timeframe it carries no window for.
    """
    tick = dict(tick_series or {})
    facts = {}
    for timeframe, horizons in horizon_seconds.items():
        series = tuple(closed_candles.get(timeframe) or ())
        if not series:
            continue
        bar_seconds = timeframe_seconds(timeframe)
        window = int(z_window_seconds[timeframe])
        readings = _bar_readings(
            series,
            horizons=horizons,
            bar_seconds=bar_seconds,
            z_window_seconds=window,
            min_samples=min_samples,
            max_baseline=max_baseline,
        )
        readings.update(
            _tick_readings(
                tick,
                horizons=horizons,
                bar_seconds=bar_seconds,
                z_window_seconds=window,
                min_samples=min_samples,
                max_baseline=max_baseline,
            )
        )
        facts[timeframe] = KineticsFacts(
            timeframe=timeframe,
            horizon_seconds=tuple(sorted(horizons)),
            z_window_seconds=window,
            readings=readings,
        )
    return facts


__all__ = [
    "KINETICS_HORIZON_SECONDS",
    "KINETICS_Z_MAX_BASELINE",
    "KINETICS_LOG_RATIO_SERIES",
    "KINETICS_MIN_SAMPLES",
    "KINETICS_Z_WINDOW_SECONDS",
    "build_kinetics_facts",
    "series_kinetics",
]
