"""Rolling flow-observation reader — history rows -> the 42i-h :class:`FlowReads` SSOT.

Bridges the durable :class:`~auto_trade.storage.flow_observations.SqliteFlowObservationStore` history to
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
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Protocol, Sequence, Tuple

from auto_trade.storage.flow_observations import FlowObservationWindow
from auto_trade.position.flow_facts import FlowMetricEvidence, FlowReads
from auto_trade.market_data.robust_stats import MAD_TO_SIGMA, median_sorted, percentile_rank, robust_zscore
from auto_trade.market_data.source_fields import MARK_FIELD, field_freshness_policy


_OI_POLICY = field_freshness_policy("open_interest")
_MARK_POLICY = field_freshness_policy(MARK_FIELD)
_TAKER_POLICY = field_freshness_policy("taker_buy_sell_ratio")
_FUNDING_POLICY = field_freshness_policy("funding_rate")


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
    # Current-anchor ceilings come from the central per-field registry. They are
    # independent of the rolling distribution window: a 30d funding baseline may be
    # valid while its newest reading is stale, in which case the current factor abstains.
    oi_current_max_age_sec: float = _OI_POLICY.max_event_age_seconds
    mark_current_max_age_sec: float = _MARK_POLICY.max_event_age_seconds
    taker_current_max_age_sec: float = _TAKER_POLICY.max_event_age_seconds
    funding_current_max_age_sec: float = _FUNDING_POLICY.max_event_age_seconds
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
            "oi_current_max_age_sec",
            "mark_current_max_age_sec",
            "taker_current_max_age_sec",
            "funding_current_max_age_sec",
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
    """The atomic PIT window read the flow reader needs (satisfied by the sqlite store)."""

    def read_window_snapshot(
        self,
        symbol: str,
        *,
        oi_since: datetime,
        taker_since: datetime,
        funding_since: datetime,
        as_of: datetime,
    ) -> FlowObservationWindow: ...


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


def _sample_digest(samples: Sequence[Sequence[object]]) -> str:
    """Digest the exact PIT sample without duplicating the raw window in every decision record."""
    encoded = json.dumps(list(samples), separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _robust_summary(values: Sequence[float]) -> Tuple[Optional[float], Optional[float]]:
    finite = [float(value) for value in values if math.isfinite(value)]
    if not finite:
        return None, None
    center = median_sorted(sorted(finite))
    mad = median_sorted(sorted(abs(value - center) for value in finite))
    return center, mad * MAD_TO_SIGMA


def _status_reason(
    value: Optional[float],
    *,
    current_present: bool,
    lag_present: bool = True,
    baseline_n: int = 0,
    minimum_n: int = 0,
    scale: Optional[float] = None,
    needs_scale: bool = False,
    current_fresh: bool = True,
) -> Tuple[str, Optional[str]]:
    if value is not None and math.isfinite(value):
        return "measured", None
    if not current_present:
        return "unevaluable", "missing_current"
    if not current_fresh:
        return "unevaluable", "stale_current"
    if not lag_present:
        return "unevaluable", "missing_lag"
    if baseline_n < minimum_n:
        return "unevaluable", "insufficient_baseline"
    if needs_scale and (scale is None or scale <= 0.0):
        return "unevaluable", "degenerate_scale"
    return "unevaluable", "nonfinite"


def _current_anchor_is_fresh(
    samples: Sequence[Tuple[float, float]],
    as_of_epoch: float,
    max_age_seconds: float,
) -> bool:
    """Whether the newest strictly causal source anchor is current enough to decide from."""

    anchor = _value_at_or_before(samples, as_of_epoch)
    if anchor is None:
        return False
    age = as_of_epoch - anchor[0]
    return 0.0 <= age <= max_age_seconds


def _strictly_causal_samples(
    samples: Sequence[Tuple[float, float]], as_of_epoch: float
) -> List[Tuple[float, float]]:
    """Drop source-time rows that did not yet exist at the decision instant.

    The store may admit a tiny future timestamp to tolerate venue/host skew for capture health.
    That transport tolerance is not permission to use the row in a replay or decision statistic.
    """

    return [(epoch, value) for epoch, value in samples if epoch <= as_of_epoch]


def _event_epoch_is_fresh(
    event_epoch: Optional[float], as_of_epoch: float, max_age_seconds: float
) -> bool:
    if event_epoch is None or not math.isfinite(event_epoch):
        return False
    age = as_of_epoch - event_epoch
    return 0.0 <= age <= max_age_seconds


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

        # One atomic store read returns independent per-field source-time series. The lower ceiling
        # is wide enough for both the OI z (window + a 1h partner) and the mark return.
        oi_since = as_of - timedelta(
            seconds=config.oi_z_window_sec
            + config.oi_return_lookback_sec
            + config.lookback_tolerance_sec
        )
        taker_since = as_of - timedelta(seconds=config.taker_z_window_sec)
        funding_since = as_of - timedelta(seconds=config.funding_pct_window_sec)
        snapshot = self._store.read_window_snapshot(
            symbol,
            oi_since=oi_since,
            taker_since=taker_since,
            funding_since=funding_since,
            as_of=as_of,
        )
        # Capture accepts a tiny source-clock lead, but judgment remains strictly causal. Filtering
        # once here gives freshness, rolling statistics, evidence counts and digests one shared
        # ``event_time <= as_of`` input rather than letting each consumer choose a different anchor.
        oi_samples = _strictly_causal_samples(snapshot.oi, as_of_epoch)
        mark_samples = _strictly_causal_samples(snapshot.mark, as_of_epoch)
        oi_current_fresh = _current_anchor_is_fresh(
            oi_samples, as_of_epoch, config.oi_current_max_age_sec
        )
        mark_current_fresh = _current_anchor_is_fresh(
            mark_samples, as_of_epoch, config.mark_current_max_age_sec
        )

        oi_delta_z = (
            rolling_delta_z(
                oi_samples,
                as_of_epoch,
                config.oi_return_lookback_sec,
                config.lookback_tolerance_sec,
                config.oi_z_window_sec,
                config.oi_min_samples,
            )
            if oi_current_fresh
            else None
        )
        price_change_frac = (
            windowed_return(
                mark_samples,
                as_of_epoch,
                config.price_return_lookback_sec,
                config.lookback_tolerance_sec,
            )
            if mark_current_fresh
            else None
        )

        taker = _strictly_causal_samples(snapshot.taker, as_of_epoch)
        taker_current_fresh = _current_anchor_is_fresh(
            taker, as_of_epoch, config.taker_current_max_age_sec
        )
        taker_ratio_z = (
            rolling_ratio_z(taker, config.taker_min_samples)
            if taker_current_fresh
            else None
        )
        taker_ratio_run_signed = (
            signed_run(taker, config.taker_run_max_bars) if taker_current_fresh else None
        )

        funding = snapshot.funding
        # The SQL reader filters raw source time before grid selection. For injected readers,
        # also reject a future current representative even when its grid epoch looks causal.
        # Its predecessor's raw event clock is unavailable here, so keep the factor unavailable
        # rather than relabeling an older representative as a fresh current reading.
        if (
            snapshot.funding_current_event_time is not None
            and snapshot.funding_current_event_time > as_of_epoch
        ):
            funding = funding[:-1]
        funding = _strictly_causal_samples(funding, as_of_epoch)
        funding_current_fresh = _event_epoch_is_fresh(
            snapshot.funding_current_event_time,
            as_of_epoch,
            config.funding_current_max_age_sec,
        )
        funding_pct_rank = (
            funding_percentile(funding, config.funding_min_samples)
            if funding_current_fresh
            else None
        )

        oi_anchor = _value_at_or_before(oi_samples, as_of_epoch)
        oi_pair = _lagged_pair(
            oi_samples,
            as_of_epoch,
            config.oi_return_lookback_sec,
            config.lookback_tolerance_sec,
        )
        oi_baseline: List[float] = []
        if oi_anchor is not None:
            for epoch, _ in oi_samples:
                if epoch < as_of_epoch - config.oi_z_window_sec or epoch >= oi_anchor[0]:
                    continue
                pair = _lagged_pair(
                    oi_samples,
                    epoch,
                    config.oi_return_lookback_sec,
                    config.lookback_tolerance_sec,
                )
                if pair is not None:
                    oi_baseline.append(pair[0] - pair[1])
        oi_center, oi_scale = _robust_summary(oi_baseline)
        oi_status, oi_reason = _status_reason(
            oi_delta_z,
            current_present=oi_anchor is not None,
            lag_present=oi_pair is not None,
            baseline_n=len(oi_baseline),
            minimum_n=config.oi_min_samples,
            scale=oi_scale,
            needs_scale=True,
            current_fresh=oi_current_fresh,
        )

        mark_pair = _lagged_pair(
            mark_samples,
            as_of_epoch,
            config.price_return_lookback_sec,
            config.lookback_tolerance_sec,
        )
        price_status, price_reason = _status_reason(
            price_change_frac,
            current_present=_value_at_or_before(mark_samples, as_of_epoch) is not None,
            lag_present=mark_pair is not None,
            current_fresh=mark_current_fresh,
        )

        taker_baseline = [ratio for _, ratio in taker[:-1]]
        taker_center, taker_scale = _robust_summary(taker_baseline)
        taker_status, taker_reason = _status_reason(
            taker_ratio_z,
            current_present=bool(taker),
            baseline_n=len(taker_baseline),
            minimum_n=config.taker_min_samples,
            scale=taker_scale,
            needs_scale=True,
            current_fresh=taker_current_fresh,
        )
        run_status, run_reason = _status_reason(
            float(taker_ratio_run_signed) if taker_ratio_run_signed is not None else None,
            current_present=bool(taker),
            baseline_n=len(taker),
            minimum_n=1,
            current_fresh=taker_current_fresh,
        )

        funding_values = [rate for _, rate in funding]
        funding_center, funding_scale = _robust_summary(funding_values)
        funding_status, funding_reason = _status_reason(
            funding_pct_rank,
            current_present=bool(funding),
            baseline_n=len(funding_values),
            minimum_n=config.funding_min_samples,
            current_fresh=funding_current_fresh,
        )

        evidence = (
            FlowMetricEvidence(
                metric_id="oi_delta_z",
                status=oi_status,
                value=oi_delta_z,
                sample_n=len(oi_samples),
                baseline_n=len(oi_baseline),
                minimum_n=config.oi_min_samples,
                window_seconds=config.oi_z_window_sec,
                window_start_epoch=as_of_epoch - config.oi_z_window_sec,
                window_end_epoch=as_of_epoch,
                support_start_epoch=oi_since.timestamp(),
                support_end_epoch=as_of_epoch,
                available_at_epoch=snapshot.oi_available_at,
                current_raw=(oi_pair[0] if oi_pair is not None else None),
                lag_raw=(oi_pair[1] if oi_pair is not None else None),
                baseline_center=oi_center,
                baseline_scale=oi_scale,
                sample_digest=_sample_digest(oi_samples),
                missing_reason=oi_reason,
            ),
            FlowMetricEvidence(
                metric_id="price_change_frac",
                status=price_status,
                value=price_change_frac,
                sample_n=len(mark_samples),
                baseline_n=0,
                minimum_n=0,
                window_seconds=config.price_return_lookback_sec,
                window_start_epoch=as_of_epoch - config.price_return_lookback_sec,
                window_end_epoch=as_of_epoch,
                support_start_epoch=oi_since.timestamp(),
                support_end_epoch=as_of_epoch,
                available_at_epoch=snapshot.mark_available_at,
                current_raw=(mark_pair[0] if mark_pair is not None else None),
                lag_raw=(mark_pair[1] if mark_pair is not None else None),
                sample_digest=_sample_digest(mark_samples),
                missing_reason=price_reason,
            ),
            FlowMetricEvidence(
                metric_id="taker_ratio_z",
                status=taker_status,
                value=taker_ratio_z,
                sample_n=len(taker),
                baseline_n=len(taker_baseline),
                minimum_n=config.taker_min_samples,
                window_seconds=config.taker_z_window_sec,
                window_start_epoch=as_of_epoch - config.taker_z_window_sec,
                window_end_epoch=as_of_epoch,
                support_start_epoch=taker_since.timestamp(),
                support_end_epoch=as_of_epoch,
                available_at_epoch=snapshot.taker_available_at,
                current_raw=(taker[-1][1] if taker else None),
                baseline_center=taker_center,
                baseline_scale=taker_scale,
                sample_digest=_sample_digest(taker),
                missing_reason=taker_reason,
            ),
            FlowMetricEvidence(
                metric_id="taker_ratio_run_signed",
                status=run_status,
                value=(
                    float(taker_ratio_run_signed)
                    if taker_ratio_run_signed is not None
                    else None
                ),
                sample_n=len(taker),
                baseline_n=len(taker),
                minimum_n=1,
                window_seconds=config.taker_z_window_sec,
                window_start_epoch=as_of_epoch - config.taker_z_window_sec,
                window_end_epoch=as_of_epoch,
                support_start_epoch=taker_since.timestamp(),
                support_end_epoch=as_of_epoch,
                available_at_epoch=snapshot.taker_available_at,
                current_raw=(taker[-1][1] if taker else None),
                sample_digest=_sample_digest(taker),
                missing_reason=run_reason,
            ),
            FlowMetricEvidence(
                metric_id="funding_pct_rank",
                status=funding_status,
                value=funding_pct_rank,
                sample_n=len(funding),
                baseline_n=len(funding_values),
                minimum_n=config.funding_min_samples,
                window_seconds=config.funding_pct_window_sec,
                window_start_epoch=as_of_epoch - config.funding_pct_window_sec,
                window_end_epoch=as_of_epoch,
                support_start_epoch=funding_since.timestamp(),
                support_end_epoch=as_of_epoch,
                available_at_epoch=snapshot.funding_available_at,
                current_raw=(funding[-1][1] if funding else None),
                baseline_center=funding_center,
                baseline_scale=funding_scale,
                sample_digest=_sample_digest(funding),
                missing_reason=funding_reason,
            ),
        )

        return FlowReads(
            oi_delta_z=oi_delta_z,
            price_change_frac=price_change_frac,
            taker_ratio_z=taker_ratio_z,
            taker_ratio_run_signed=taker_ratio_run_signed,
            funding_pct_rank=funding_pct_rank,
            evidence=evidence,
            source_status="measured",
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
