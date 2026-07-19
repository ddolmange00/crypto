"""Rolling flow-observation reader — history rows -> the 42i-h :class:`FlowReads` SSOT.

Bridges the durable :class:`~auto_trade.infra.flow_observations.SqliteFlowObservationStore` history to
the two P2 detectors' caller-supplied flow contract. For one ``(symbol, as_of)`` it derives the five
RAW / signed reads the detector orients by ``side`` (research.md §3/§5):

  * ``oi_delta_z``            — robust rolling z of the 1h open-interest change (coin units).
  * ``price_change_frac``     — signed 1h mark return (fraction; the price-adverse gate for OI/funding).
  * ``taker_ratio_z``         — robust rolling z of the taker buy/sell ratio over distinct 5m buckets.
  * ``taker_ratio_run_signed``— signed consecutive same-side 5m-bucket run (+buy / -sell).
  * ``funding_pct_rank``      — percentile rank of the current funding within its 30d settlement window.

Discipline (research.md §5 "미실측=미확정" + min-n gate):

  * **No z / percentile without a real distribution.** Each derivation ABSTAINS (``None``) until the
    self-collected window holds >= its ``*_min_samples`` distinct observations (``robust_zscore`` /
    the percentile gate return ``None`` below the floor), so the detectors stay dormant while history
    is thin and activate naturally once it accrues — never a fabricated z on 3 points.
  * **No lookahead.** Every query ceilings on ``observed_at <= as_of`` (the decision watermark), and a
    rolling z's baseline is the anchors STRICTLY BEFORE the current one (the "z before record" order
    the divergence producer already uses) — the current observation never enters its own baseline.
  * **Bucket-honest.** taker (5m) and funding (8h) are deduped to distinct source buckets by the
    store, so the ~30s scan cadence cannot inflate a run length or shrink a z's variance.
  * **All thresholds are 09-IC forward-tuning dials.** Window lengths, min-n, and the lookback
    tolerance are :class:`FlowObservationConfig` dials confirmed against paper-measured distributions
    downstream; nothing here is a load-bearing measured magnitude (the detector thresholds are too).

The reader is pure over the injected store + config; a store/DB error propagates to the caller
(``app/manage_execution`` swallows it fail-soft -> ``None`` reads -> abstain), so protection of an
open position is never interrupted by an observation-plane fault.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Protocol, Sequence, Tuple

from auto_trade.manage.flow_facts import FlowReads
from auto_trade.observe.robust_stats import percentile_rank, robust_zscore


@dataclass(frozen=True)
class FlowObservationConfig:
    """Validated rolling-window / min-n dials for the flow reader (all 09-IC forward-tuning dials).

    Defaults chosen so the detectors activate progressively as day-1 history accrues: OI/taker z within
    ~1-2h of runtime (min-n over a dense window), funding percentile within ~7d (min-n over 8h
    settlements). None is a measured magnitude — the real distributions are self-measured from
    collected frames before any threshold is load-bearing (research.md §5).
    """

    # (a) OI unwind — the 1h open-interest change and the rolling window its robust z standardizes it
    # against. The window must exceed the lookback so anchors have a 1h-ago partner.
    oi_return_lookback_sec: float = 3600.0
    oi_z_window_sec: float = 21600.0  # 6h of the ~30s-cadence OI series
    oi_min_samples: int = 20  # matches the divergence producer's _DIVERGENCE_MIN_SAMPLES floor
    # (price) signed 1h mark return — the price-adverse gate shared by OI/funding. No distribution: a
    # single lagged pair, so only the lookback + gap tolerance apply.
    price_return_lookback_sec: float = 3600.0
    # Max staleness of the "N-ago" partner BELOW the exact lookback target: guards a data gap around
    # the 1h-ago point from computing a return/delta over a much longer span. ~4x the 30s cadence.
    lookback_tolerance_sec: float = 120.0
    # (b) taker flip — the rolling window (24h ~= 288 distinct 5m buckets) and the min distinct buckets
    # for a trustworthy z. ``taker_run_max_bars`` caps the consecutive-run scan (>3 already fires).
    taker_z_window_sec: float = 86400.0
    taker_min_samples: int = 20
    taker_run_max_bars: int = 12
    # (c) funding crowding — the 30d percentile window and the min distinct 8h settlements for a
    # trustworthy percentile (>=20 -> the 95th pct is distinguishable at ~5% granularity).
    funding_pct_window_sec: float = 2592000.0  # 30 days
    funding_min_samples: int = 20
    # retention = max factor need + this margin; pruned no more often than this interval on the hot path.
    retention_margin_sec: float = 3600.0
    prune_min_interval_sec: float = 3600.0

    def __post_init__(self) -> None:
        for name in (
            "oi_return_lookback_sec",
            "oi_z_window_sec",
            "price_return_lookback_sec",
            "taker_z_window_sec",
            "funding_pct_window_sec",
            "retention_margin_sec",
            "prune_min_interval_sec",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be a finite positive duration")
        lookback_tol = self.lookback_tolerance_sec
        if (
            isinstance(lookback_tol, bool)
            or not isinstance(lookback_tol, (int, float))
            or not math.isfinite(lookback_tol)
            or lookback_tol < 0
        ):
            raise ValueError("lookback_tolerance_sec must be finite and non-negative")
        for name in ("oi_min_samples", "taker_min_samples", "funding_min_samples"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 2:
                raise ValueError(f"{name} must be an integer >= 2")
        if isinstance(self.taker_run_max_bars, bool) or not isinstance(
            self.taker_run_max_bars, int
        ) or self.taker_run_max_bars < 1:
            raise ValueError("taker_run_max_bars must be a positive integer")
        if self.oi_z_window_sec <= self.oi_return_lookback_sec:
            raise ValueError("oi_z_window_sec must exceed oi_return_lookback_sec")

    @property
    def retention_window_sec(self) -> float:
        """The oldest observation any factor still needs, plus the margin (retention floor)."""
        needs = (
            self.oi_z_window_sec + self.oi_return_lookback_sec + self.lookback_tolerance_sec,
            self.price_return_lookback_sec + self.lookback_tolerance_sec,
            self.taker_z_window_sec,
            self.funding_pct_window_sec,
        )
        return max(needs) + self.retention_margin_sec


class FlowObservationQueries(Protocol):
    """The narrow windowed reads the flow reader needs (satisfied by the sqlite store)."""

    def oi_price_samples(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, Optional[float], Optional[float]]]: ...

    def taker_buckets(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, float]]: ...

    def funding_settlements(
        self, symbol: str, since: datetime, as_of: datetime
    ) -> List[Tuple[float, float]]: ...


# ── pure derivations over (epoch, value) sample series (unit-tested against hand calculations) ──


def _value_at_or_before(
    samples: Sequence[Tuple[float, float]], target_epoch: float
) -> Optional[Tuple[float, float]]:
    """The latest ``(epoch, value)`` with ``epoch <= target_epoch`` in an ascending series, or None."""
    if not samples:
        return None
    keys = [epoch for epoch, _ in samples]
    index = bisect.bisect_right(keys, target_epoch) - 1
    if index < 0:
        return None
    return samples[index]


def _lagged_pair(
    samples: Sequence[Tuple[float, float]],
    anchor_epoch: float,
    lookback: float,
    tolerance: float,
) -> Optional[Tuple[float, float]]:
    """``(current_value, partner_value)`` at ``anchor`` and ~``lookback`` before it, or None.

    ``partner`` is the latest sample at-or-before ``anchor - lookback``; it is rejected (None) when it
    predates ``anchor - lookback - tolerance`` (a data gap around the lagged point would otherwise
    compute a delta/return over a much longer span than the intended horizon).
    """
    current = _value_at_or_before(samples, anchor_epoch)
    if current is None:
        return None
    partner = _value_at_or_before(samples, anchor_epoch - lookback)
    if partner is None or partner[0] < anchor_epoch - lookback - tolerance:
        return None
    return current[1], partner[1]


def windowed_return(
    mark_samples: Sequence[Tuple[float, float]],
    as_of_epoch: float,
    lookback: float,
    tolerance: float,
) -> Optional[float]:
    """Signed fractional return ``(mark_now - mark_lookback_ago) / mark_lookback_ago``, or None."""
    pair = _lagged_pair(mark_samples, as_of_epoch, lookback, tolerance)
    if pair is None:
        return None
    current, prior = pair
    if prior == 0 or not math.isfinite(prior):
        return None
    result = (current - prior) / prior
    return result if math.isfinite(result) else None


def rolling_delta_z(
    oi_samples: Sequence[Tuple[float, float]],
    as_of_epoch: float,
    lookback: float,
    tolerance: float,
    window: float,
    min_samples: int,
) -> Optional[float]:
    """Robust rolling z of the current 1h ΔOI against the window's earlier 1h-ΔOI distribution.

    The current delta is ``OI(now) - OI(~1h ago)``; the baseline is the same delta computed at every
    earlier OI anchor within ``[now - window, now)`` (strictly before the current anchor — no self
    inclusion). Anchors lacking a valid lagged partner are skipped. Returns None below ``min_samples``
    baseline deltas (min-n gate) or when the current delta itself has no partner.
    """
    current_anchor = _value_at_or_before(oi_samples, as_of_epoch)
    current_pair = _lagged_pair(oi_samples, as_of_epoch, lookback, tolerance)
    if current_anchor is None or current_pair is None:
        return None
    current_delta = current_pair[0] - current_pair[1]
    current_epoch = current_anchor[0]
    window_start = as_of_epoch - window
    baseline: List[float] = []
    for epoch, _ in oi_samples:
        if epoch < window_start or epoch >= current_epoch:
            continue
        pair = _lagged_pair(oi_samples, epoch, lookback, tolerance)
        if pair is None:
            continue
        baseline.append(pair[0] - pair[1])
    return robust_zscore(current_delta, baseline, min_samples=min_samples)


def rolling_ratio_z(
    buckets: Sequence[Tuple[float, float]], min_samples: int
) -> Optional[float]:
    """Robust z of the latest distinct bucket ratio against the earlier distinct buckets (baseline)."""
    if not buckets:
        return None
    current = buckets[-1][1]
    baseline = [ratio for _, ratio in buckets[:-1]]
    return robust_zscore(current, baseline, min_samples=min_samples)


def signed_run(buckets: Sequence[Tuple[float, float]], max_bars: int) -> Optional[int]:
    """Signed consecutive same-side run from the newest distinct bucket: +N buy, -N sell, capped.

    A bucket ratio > 1.0 is net buying, < 1.0 net selling; the run counts consecutive newest buckets
    on the SAME side. Exactly 1.0 (balanced) terminates the run. None when there are no buckets.
    """
    if not buckets:
        return None
    last_ratio = buckets[-1][1]
    if last_ratio > 1.0:
        sign = 1
    elif last_ratio < 1.0:
        sign = -1
    else:
        return 0
    count = 0
    for _, ratio in reversed(buckets):
        if count >= max_bars:
            break
        on_side = ratio > 1.0 if sign > 0 else ratio < 1.0
        if not on_side:
            break
        count += 1
    return sign * count


def funding_percentile(
    settlements: Sequence[Tuple[float, float]], min_samples: int
) -> Optional[float]:
    """Percentile rank of the latest settlement's funding within the window, or None below min-n."""
    values = [rate for _, rate in settlements]
    if len(values) < min_samples:
        return None
    current = settlements[-1][1]
    return percentile_rank(values, current)


class FlowObservationReader:
    """Assemble a :class:`FlowReads` for ``(symbol, as_of)`` from the rolling observation window."""

    def __init__(
        self, store: FlowObservationQueries, config: Optional[FlowObservationConfig] = None
    ) -> None:
        self._store = store
        self._config = config or FlowObservationConfig()

    def read(self, symbol: str, as_of: datetime) -> FlowReads:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        config = self._config
        as_of_epoch = as_of.timestamp()

        # OI + mark share one joint window wide enough for the OI z (window + a 1h partner) AND the
        # price return; split into per-field ascending series (drop the NULLs of the other field).
        oi_since = as_of - timedelta(
            seconds=config.oi_z_window_sec
            + config.oi_return_lookback_sec
            + config.lookback_tolerance_sec
        )
        oi_price = self._store.oi_price_samples(symbol, oi_since, as_of)
        oi_samples = [(epoch, oi) for epoch, oi, _ in oi_price if oi is not None]
        mark_samples = [(epoch, mark) for epoch, _, mark in oi_price if mark is not None]

        oi_delta_z = rolling_delta_z(
            oi_samples,
            as_of_epoch,
            config.oi_return_lookback_sec,
            config.lookback_tolerance_sec,
            config.oi_z_window_sec,
            config.oi_min_samples,
        )
        price_change_frac = windowed_return(
            mark_samples,
            as_of_epoch,
            config.price_return_lookback_sec,
            config.lookback_tolerance_sec,
        )

        taker = self._store.taker_buckets(
            symbol, as_of - timedelta(seconds=config.taker_z_window_sec), as_of
        )
        taker_ratio_z = rolling_ratio_z(taker, config.taker_min_samples)
        taker_ratio_run_signed = signed_run(taker, config.taker_run_max_bars)

        funding = self._store.funding_settlements(
            symbol, as_of - timedelta(seconds=config.funding_pct_window_sec), as_of
        )
        funding_pct_rank = funding_percentile(funding, config.funding_min_samples)

        return FlowReads(
            oi_delta_z=oi_delta_z,
            price_change_frac=price_change_frac,
            taker_ratio_z=taker_ratio_z,
            taker_ratio_run_signed=taker_ratio_run_signed,
            funding_pct_rank=funding_pct_rank,
        )


__all__ = [
    "FlowObservationConfig",
    "FlowObservationQueries",
    "FlowObservationReader",
    "funding_percentile",
    "rolling_delta_z",
    "rolling_ratio_z",
    "signed_run",
    "windowed_return",
]
