"""Assumption-conditional ESTIMATE of where leveraged positions would be liquidated.

THIS IS NOT A LIQUIDATION LEDGER. Nothing in this module observes a position, a trader's
leverage, or a maintenance bracket. It takes public aggregates the runtime already collects
(open interest, mark, per-bar taker aggregates, ATR) and propagates them through a stack of
DECLARED, UNVERIFIED assumptions — a leverage prior, a maintenance-margin table, a direction
prior, a bin policy, a decay half-life — into a price-binned notional surface. Change any
assumption and the surface changes; that is the point, and it is why every assumption is
carried out of here in :attr:`LiquidationEstimate.assumptions` so the store, the metric
identity and the screen all repeat the same list back to the reader.

What the research says we may and may not claim (R1 §1.1-1.7, 2026-09-13):

* vendors (CoinGlass "Model 1", Hyblock) publish the SHAPE of this computation and none of the
  coefficients, so this is a peer estimate of the same KIND, never a reproduction of theirs;
* ``ΔOI > 0`` does NOT mean "longs increased" — one contract of OI is a long AND a short, so
  taker flow can only supply a PROBABILISTIC direction prior (§1.2), never an attribution;
* real per-trader leverage is unobservable on public data, so the leverage grid + weights are
  an ENGINEERING PRIOR to be calibrated, not a measurement (§1.3);
* ``leverageBracket`` is a signed endpoint, so the maintenance table is a local cache with a
  version and an effective date — a symbol without one gets NO estimate (§1.4);
* ``!forceOrder@arr`` pushes at most ONE liquidation order per symbol per 1000 ms, so realized
  prints are a SAMPLE. "capture ratio" is a ratio within that sample and must never be phrased
  as a share of true liquidations (§1.3, §1.7).

Observation-only in this slice: the estimate is registered with
``computation_admissibility="unusable"`` so :func:`auto_trade.market_data.models.eligible_for_decision`
refuses it, and no scenario/risk/execute path imports this module.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Mapping, Optional, Sequence, Tuple

from auto_trade.market_data.models import CandleBar, LiquidationPrint

#: Bumped whenever the ESTIMATOR's shape changes (not when a coefficient is re-fit — that is
#: the prior version). Stamped into the metric identity's ``method_version`` so a surface built
#: by a different algorithm can never silently continue an older series.
#: ``v2`` (A6b, 2026-09-13): consumption became CHRONOLOGICAL and the post-hoc score moved onto
#: the REMAINING distribution. Both are shape changes, so a v1 surface and a v2 surface are
#: different claims and must not continue one series — which is exactly what this constant is for.
LIQUIDATION_ESTIMATE_POLICY_VERSION = "liquidation_estimate_v2"

#: The metric name the durable series and the Desk both key on. ``auto_trade`` (not a vendor)
#: is the provider, so a vendor model and this estimate can never collapse into one series.
LIQUIDATION_ESTIMATE_METRIC = "liquidation_estimate_v1"
LIQUIDATION_ESTIMATE_PROVIDER = "auto_trade"
LIQUIDATION_ESTIMATE_UNIT = "quote_notional_usdt"

#: The evidence kind this surface is registered under. Deliberately NOT ``model`` (which the
#: catalog uses for a VENDOR's published model output) and never ``observation``.
LIQUIDATION_ESTIMATE_EVIDENCE_KIND = "estimate"

#: Denominator label carried on every evaluation. The realized side of the comparison is the
#: Binance all-market liquidation stream, which is sampled (one print per symbol per second at
#: most), so no evaluation number here may be described as a share of true liquidations.
FORCE_ORDER_DENOMINATOR_BASIS = "binance_sampled_force_order_stream_max_one_per_symbol_per_1000ms"

#: Stream sampling ceiling used to report saturation alongside every evaluation.
FORCE_ORDER_MAX_PRINTS_PER_SECOND = 1.0


def _aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _positive(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return result


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Assumption 1 — leverage prior (R1 §1.3, UNVERIFIED engineering prior)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LeverageBucket:
    """One named leverage band, its grid points and the prior mass on the band."""

    name: str
    levels: Tuple[float, ...]
    weight: float

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("leverage bucket name must be non-empty")
        if not self.levels:
            raise ValueError("leverage bucket must carry at least one level")
        levels = tuple(_positive(level, "leverage level") for level in self.levels)
        if any(level <= 1.0 for level in levels):
            # At 1x there is no liquidation price in the isolated model (margin == notional),
            # so admitting it would emit a cell the model cannot place.
            raise ValueError("leverage levels must exceed 1x")
        if list(levels) != sorted(set(levels)):
            raise ValueError("leverage levels must be strictly ascending and unique")
        weight = float(self.weight)
        if not math.isfinite(weight) or weight < 0:
            raise ValueError("leverage bucket weight must be finite and non-negative")
        object.__setattr__(self, "levels", levels)
        object.__setattr__(self, "weight", weight)


@dataclass(frozen=True)
class LeveragePrior:
    """A complete leverage distribution: buckets whose weights sum to exactly 1.

    Mass inside a bucket is spread UNIFORMLY over its grid points. That intra-bucket rule is
    itself an unverified assumption and is declared as ``intra_bucket_weighting`` so a later
    calibration slice can replace it without the reader having to infer what was done.
    """

    version: str
    buckets: Tuple[LeverageBucket, ...]
    intra_bucket_weighting: str = "uniform"

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("leverage prior version must be non-empty")
        if not self.buckets:
            raise ValueError("leverage prior must carry buckets")
        if self.intra_bucket_weighting != "uniform":
            raise ValueError("only uniform intra-bucket weighting is implemented")
        names = [bucket.name for bucket in self.buckets]
        if len(set(names)) != len(names):
            raise ValueError("leverage bucket names must be unique")
        total = math.fsum(bucket.weight for bucket in self.buckets)
        # Exact-ish: a prior that does not sum to 1 silently rescales every expected notional,
        # so it is rejected rather than normalized (a normalized typo is an invisible one).
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"leverage prior weights must sum to 1 (got {total!r})")
        object.__setattr__(self, "buckets", tuple(self.buckets))

    def weighted_levels(self) -> Tuple[Tuple[str, float, float], ...]:
        """``(bucket name, leverage, weight)`` with the bucket mass spread over its grid."""
        result = []
        for bucket in self.buckets:
            share = bucket.weight / len(bucket.levels)
            for level in bucket.levels:
                result.append((bucket.name, level, share))
        return tuple(result)

    def payload(self) -> dict:
        return {
            "version": self.version,
            "intra_bucket_weighting": self.intra_bucket_weighting,
            "buckets": [
                {"name": bucket.name, "levels": list(bucket.levels), "weight": bucket.weight}
                for bucket in self.buckets
            ],
            "basis": "engineering_prior_unverified",
            "source": "R1_data_features_gpt_luna.md#1.3",
        }


# unverified initial — R1 §1.3 "초기 engineering prior ... 검증되지 않았습니다".
# BTC/ETH: 2-5x 40% / 10-25x 40% / 50-100x 20%; grid 2,3,5,10,20,25,50,100.
MAJOR_LEVERAGE_PRIOR = LeveragePrior(
    version="engineering_prior_v1_major",
    buckets=(
        LeverageBucket("low_2_5x", (2.0, 3.0, 5.0), 0.40),
        LeverageBucket("mid_10_25x", (10.0, 20.0, 25.0), 0.40),
        LeverageBucket("high_50_100x", (50.0, 100.0), 0.20),
    ),
)
# unverified initial — R1 §1.3 alts: 55/35/10, grid stops at 50x.
ALT_LEVERAGE_PRIOR = LeveragePrior(
    version="engineering_prior_v1_alt",
    buckets=(
        LeverageBucket("low_2_5x", (2.0, 3.0, 5.0), 0.55),
        LeverageBucket("mid_10_25x", (10.0, 20.0, 25.0), 0.35),
        LeverageBucket("high_50x", (50.0,), 0.10),
    ),
)
#: Which symbols R1 treats as "majors" for the prior above. Everything else takes the alt prior.
_MAJOR_ASSETS = frozenset({"BTC", "ETH"})


def leverage_prior_for(symbol: str) -> LeveragePrior:
    """The declared prior for one symbol — majors vs alts, exactly R1 §1.3's two rows."""
    asset = symbol.strip().upper()
    for suffix in ("USDT", "USDC", "BUSD"):
        if asset.endswith(suffix) and len(asset) > len(suffix):
            asset = asset[: -len(suffix)]
            break
    return MAJOR_LEVERAGE_PRIOR if asset in _MAJOR_ASSETS else ALT_LEVERAGE_PRIOR


# ---------------------------------------------------------------------------
# Assumption 2 — maintenance-margin brackets (R1 §1.4)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MaintenanceBracketTier:
    """One notional tier of ``MM(N) = rate*N - amount`` (Binance USD-M form)."""

    max_notional: float
    maintenance_margin_rate: float
    maintenance_amount: float

    def __post_init__(self) -> None:
        _positive(self.max_notional, "max_notional")
        rate = float(self.maintenance_margin_rate)
        if not math.isfinite(rate) or not 0 < rate < 1:
            raise ValueError("maintenance_margin_rate must lie in (0, 1)")
        amount = float(self.maintenance_amount)
        if not math.isfinite(amount) or amount < 0:
            raise ValueError("maintenance_amount must be finite and non-negative")
        object.__setattr__(self, "max_notional", float(self.max_notional))
        object.__setattr__(self, "maintenance_margin_rate", rate)
        object.__setattr__(self, "maintenance_amount", amount)


@dataclass(frozen=True)
class MaintenanceBracketTable:
    """One symbol's maintenance ladder, with the provenance the reader needs to judge it.

    ``source`` and ``effective_date`` are REQUIRED because the real table is only obtainable
    from a signed endpoint (R1 §1.4): whatever is here came from somewhere else, and the
    reader is owed the "somewhere else" before believing a liquidation price built on it.
    """

    symbol: str
    version: str
    source: str
    effective_date: str
    tiers: Tuple[MaintenanceBracketTier, ...]
    basis: str = "unverified_local_cache"

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("bracket table symbol must be non-empty")
        for name in ("version", "source", "effective_date", "basis"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"bracket table {name} must be non-empty")
        if not self.tiers:
            raise ValueError("bracket table must carry at least one tier")
        caps = [tier.max_notional for tier in self.tiers]
        if caps != sorted(set(caps)):
            raise ValueError("bracket tiers must ascend by max_notional and be unique")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "tiers", tuple(self.tiers))

    def tier_for(self, notional: float) -> MaintenanceBracketTier:
        """The tier covering ``notional``; the top tier also covers anything above it.

        Extending the last tier upward is the CONSERVATIVE reading for an estimate (a real
        ladder's rate only rises with notional, and a higher rate moves the liquidation price
        toward entry) and it is declared in the assumption payload as
        ``top_tier_extends_above_cap``.
        """
        for tier in self.tiers:
            if notional <= tier.max_notional:
                return tier
        return self.tiers[-1]

    def payload(self) -> dict:
        return {
            "symbol": self.symbol,
            "version": self.version,
            "source": self.source,
            "effective_date": self.effective_date,
            "basis": self.basis,
            "top_tier_extends_above_cap": True,
            "tiers": [
                {
                    "max_notional": tier.max_notional,
                    "maintenance_margin_rate": tier.maintenance_margin_rate,
                    "maintenance_amount": tier.maintenance_amount,
                }
                for tier in self.tiers
            ],
        }


#: How many times :func:`projected_liquidation_price_bracketed` may re-solve after the solved
#: price moves the position into a different tier (R1 §1.4 steps 1-4). Each pass strictly
#: changes the tier or stops, and a ladder has finitely many tiers, so this only ever bounds a
#: rate/amount combination that oscillates between two tiers — which is then reported as a
#: non-convergence rather than silently taking the last value.
_BRACKET_MAX_ITERATIONS = 8


def projected_liquidation_price_bracketed(
    *,
    is_long: bool,
    entry_price: float,
    quantity: float,
    leverage: float,
    table: MaintenanceBracketTable,
) -> Optional[float]:
    """Isolated-equivalent liquidation price, re-solved until the notional tier is stable.

    Same isolated-margin balance the risk lane's ``risk/liquidation.projected_liquidation_price``
    solves (posted margin + unrealized pnl == maintenance margin), with two differences that
    belong to an ESTIMATE rather than to a live guard:

    * ``maintenance_amount`` IS applied here. The risk lane drops it deliberately to make its own
      guard conservative; an estimate that wants to sit where the venue would actually fire must
      use the venue's form ``MM(N) = rate*N - amount``.
    * the tier is re-selected at the SOLVED notional and the solve repeated (R1 §1.4), because a
      liquidation price changes the position's notional and therefore possibly its tier.

    Returns ``None`` when the balance has no positive solution (e.g. an effectively unleveraged
    hypothetical) or when the tier oscillates instead of converging — never a fabricated price.

    LONG:   ``m + q(P - E) = rate*q*P - amount``  ->  ``P = (q*E - m - amount) / (q*(1 - rate))``
    SHORT:  ``m + q(E - P) = rate*q*P - amount``  ->  ``P = (m + q*E + amount) / (q*(1 + rate))``
    """
    entry = _positive(entry_price, "entry_price")
    qty = _positive(quantity, "quantity")
    lev = _positive(leverage, "leverage")
    if lev <= 1.0:
        return None
    notional = qty * entry
    margin = notional / lev
    tier = table.tier_for(notional)
    for _ in range(_BRACKET_MAX_ITERATIONS):
        rate = tier.maintenance_margin_rate
        amount = tier.maintenance_amount
        if is_long:
            denominator = qty * (1.0 - rate)
            if denominator <= 0:
                return None
            price = (notional - margin - amount) / denominator
        else:
            price = (margin + notional + amount) / (qty * (1.0 + rate))
        if not math.isfinite(price) or price <= 0:
            return None
        next_tier = table.tier_for(qty * price)
        if next_tier is tier:
            return price
        tier = next_tier
    return None


# ---------------------------------------------------------------------------
# Assumption 3-5 — direction prior, bin policy, decay (R1 §1.2, §1.5, §1.6)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LiquidationEstimatePolicy:
    """Every scalar the surface depends on, in one declared, hashable object.

    NONE of these values is measured. They are the starting points R1 names, and each is
    carried into the estimate payload so a reader can see precisely which numbers produced the
    picture in front of them.
    """

    # p_long_t = sigmoid(a0 + a1*z(CVD/quote_volume) + a2*z(log return))  — R1 §1.2.
    # unverified initial: R1 gives the FORM and no coefficients. a1 > a2 encodes "aggressive
    # flow carries more direction information than the price move it already caused"; a0 = 0
    # keeps the uninformative case at exactly 0.5 (max entropy, no baked-in long bias).
    p_long_intercept: float = 0.0
    p_long_flow_coefficient: float = 0.9
    p_long_return_coefficient: float = 0.6
    # Bounded so no single bar can attribute 100% of new notional to one side — the prior is a
    # tilt, never an attribution (R1 §1.2: "ΔOI>0만으로 롱이 늘었다고 말할 수 없습니다").
    p_long_bound: float = 0.85
    # bin_width = max(atr_multiple * ATR_1h, min_bin_fraction * mark) — R1 §1.5.
    # unverified initial: 0.15 is the midpoint of R1's 0.10-0.25 range; the fraction floor is
    # R1's lower percentage edge (majors 0.05%, alts 0.10%) used as a FLOOR so a dead-calm ATR
    # cannot collapse the grid. R1's "1-3 ticks" alternative is not used: the tree has no
    # per-symbol tick size (levels/config.LevelConfig.tick_size is one hardcoded 0.01 with zero
    # readers), and inventing one per symbol would be exactly the fabrication this module bans.
    bin_atr_multiple: float = 0.15
    min_bin_fraction: float = 0.0005
    # How far from mark the grid extends. 2-5x leverage liquidates ~20-50% away, so a narrower
    # span would silently drop the whole low-leverage bucket. unverified initial.
    price_span_fraction: float = 0.60
    # H_t+d = H_t * exp(-d / tau), tau = half_life / ln2 — R1 §1.6. 8h is the midpoint of R1's
    # 4h-12h band for the 1m/5m cluster horizon this scan-cadence surface lives at. unverified.
    decay_half_life_seconds: float = 28800.0
    # Ignore an OI step whose |ΔOI| is below this fraction of the standing open interest: at a
    # ~30s cadence most steps are quote noise, and binning noise produces a smooth fake surface.
    # The gate sits on the QUANTITY axis (contracts), never on ``Δ(OI x mark)`` — otherwise a pure
    # price move both opens and closes the gate (A6 #1). unverified initial.
    min_step_fraction: float = 0.0002
    # How far back the ΔOI attribution window reaches. Longer than the decay half-life is wasted
    # work (the weight is already < 0.2); shorter throws away visible history. unverified.
    attribution_window_seconds: float = 21600.0
    # Cells below this share of the largest cell are dropped before storage: they are numerically
    # real and visually and statistically meaningless, and they dominate a top-k metric's tail.
    min_cell_fraction_of_peak: float = 0.01

    def __post_init__(self) -> None:
        for name in ("p_long_flow_coefficient", "p_long_return_coefficient"):
            value = float(getattr(self, name))
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if not math.isfinite(self.p_long_intercept):
            raise ValueError("p_long_intercept must be finite")
        if not 0.5 < float(self.p_long_bound) < 1.0:
            raise ValueError("p_long_bound must lie in (0.5, 1)")
        for name in (
            "bin_atr_multiple", "min_bin_fraction", "price_span_fraction",
            "decay_half_life_seconds", "min_step_fraction", "attribution_window_seconds",
        ):
            _positive(getattr(self, name), name)
        fraction = float(self.min_cell_fraction_of_peak)
        if not math.isfinite(fraction) or not 0 <= fraction < 1:
            raise ValueError("min_cell_fraction_of_peak must lie in [0, 1)")
        if float(self.price_span_fraction) >= 1.0:
            raise ValueError("price_span_fraction must stay below 1 (a bin cannot cross zero)")

    def payload(self) -> dict:
        return {
            "policy_version": LIQUIDATION_ESTIMATE_POLICY_VERSION,
            "basis": "engineering_prior_unverified",
            "source": "R1_data_features_gpt_luna.md#1.2,#1.5,#1.6",
            "p_long": {
                "form": "sigmoid(a0 + a1*z(cvd/quote_volume) + a2*z(log_return))",
                "a0_intercept": self.p_long_intercept,
                "a1_flow": self.p_long_flow_coefficient,
                "a2_return": self.p_long_return_coefficient,
                "bound": self.p_long_bound,
                "omitted_terms": ["funding_z", "top_long_short_ratio_z"],
                "omitted_reason": "R1_1_2_funding_is_not_directional_evidence_and_lsr_is_unwired",
            },
            "bins": {
                "atr_multiple": self.bin_atr_multiple,
                "min_bin_fraction": self.min_bin_fraction,
                "price_span_fraction": self.price_span_fraction,
                "tick_grid": "not_used_no_per_symbol_tick_size_in_tree",
            },
            "decay": {
                "half_life_seconds": self.decay_half_life_seconds,
                "form": "H*exp(-age/tau), tau=half_life/ln2",
            },
            "attribution": {
                "window_seconds": self.attribution_window_seconds,
                "min_step_fraction": self.min_step_fraction,
                "min_step_basis": "abs_delta_open_interest_over_previous_open_interest",
                "quantity_axis": "delta_open_interest_contracts",
                "new_notional_form": "max(delta_open_interest,0) * mark_at_step",
                "revaluation_handling": "reported_never_a_new_cell",
                "entry_price_proxy": "mark_at_step",
                "reduction_handling": "counted_as_reduction_never_a_new_cell",
                "accrued_funding": "ignored",
                "fees": "ignored",
                "margin_mode": "isolated_equivalent_hypothetical_position",
            },
            "consumption": {
                "open_interest_reduction": (
                    "proportional_to_the_share_of_open_interest_that_closed"
                ),
                "realized_force_order_prints": (
                    "spent_chronologically_on_the_bin_that_contains_the_print_"
                    "split_over_what_stood_at_the_print_time"
                ),
                "ordering": "inflow_reduction_and_consumption_applied_in_source_time_order",
                # R1 §1.6's crossed_fraction term needs the bar range a cell saw AFTER it was
                # created. This surface is REBUILT from the window every tick, so a cell has no
                # post-creation range to measure against; applying the window's whole range would
                # consume clusters with price moves that happened before they existed. Declared
                # off rather than approximated.
                "price_traversal": "not_applied_surface_is_rebuilt_each_tick",
            },
            "pruning": {"min_cell_fraction_of_peak": self.min_cell_fraction_of_peak},
        }


DEFAULT_LIQUIDATION_ESTIMATE_POLICY = LiquidationEstimatePolicy()

#: Alt symbols get the wider percentage floor R1 §1.5 names (0.10% vs the majors' 0.05%).
ALT_POLICY_MIN_BIN_FRACTION = 0.001


def policy_for(symbol: str, base: LiquidationEstimatePolicy | None = None) -> LiquidationEstimatePolicy:
    """The declared policy for one symbol — only the bin floor differs (R1 §1.5)."""
    policy = base or DEFAULT_LIQUIDATION_ESTIMATE_POLICY
    if leverage_prior_for(symbol) is MAJOR_LEVERAGE_PRIOR:
        return policy
    return replace(policy, min_bin_fraction=max(policy.min_bin_fraction, ALT_POLICY_MIN_BIN_FRACTION))


def decay_factor(age_seconds: float, half_life_seconds: float) -> float:
    """``exp(-age / tau)`` with ``tau = half_life / ln 2`` (R1 §1.6); clamped to [0, 1]."""
    half_life = _positive(half_life_seconds, "half_life_seconds")
    if not math.isfinite(age_seconds):
        raise ValueError("age_seconds must be finite")
    if age_seconds <= 0:
        return 1.0
    tau = half_life / math.log(2.0)
    return math.exp(-float(age_seconds) / tau)


def _spend_over_standing(standing: Mapping[object, float], amount: float) -> dict:
    """Split ONE realized print across what each cell of its bin still stands at (R1 §1.6).

    The split is proportional to what each cell still holds and capped at that holding, so a
    print can neither be spent twice nor drive a cell past empty. ``standing`` is keyed by
    whatever the caller uses to identify a cell (an accumulator key while the surface is being
    built, a list index once it is a tuple of cells) — the rule is the same either way, and it
    lives here once so the two call sites cannot drift apart.
    """
    total = float(amount)
    if not math.isfinite(total) or total <= 0:
        return {}
    pool = math.fsum(value for value in standing.values() if value > 0)
    if pool <= 0:
        return {}
    return {
        key: min(value, total * (value / pool))
        for key, value in standing.items()
        if value > 0
    }


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-min(value, 60.0)))
    exponential = math.exp(max(value, -60.0))
    return exponential / (1.0 + exponential)


def _zscores(values: Sequence[float]) -> Tuple[float, ...]:
    """Sample z-scores; an under-populated or degenerate window yields all zeros.

    All-zero is the honest answer, not a failure: it drives ``p_long`` to ``sigmoid(a0)`` =
    exactly 0.5 at the default intercept, i.e. "this window carries no direction information".
    """
    finite = [float(value) for value in values if math.isfinite(value)]
    if len(finite) < 3:
        return tuple(0.0 for _ in values)
    mean = math.fsum(finite) / len(finite)
    variance = math.fsum((value - mean) ** 2 for value in finite) / (len(finite) - 1)
    deviation = math.sqrt(variance)
    if not math.isfinite(deviation) or deviation <= 0:
        return tuple(0.0 for _ in values)
    return tuple(
        (float(value) - mean) / deviation if math.isfinite(value) else 0.0 for value in values
    )


@dataclass(frozen=True)
class DirectionPriorBar:
    """One closed bar's direction inputs, already reduced to the two R1 §1.2 ratios."""

    open_time: datetime
    close_time: datetime
    flow_ratio: float   # (taker buy quote - taker sell quote) / quote volume, in [-1, 1]
    log_return: float

    def __post_init__(self) -> None:
        _aware(self.open_time, "open_time")
        _aware(self.close_time, "close_time")
        if self.close_time <= self.open_time:
            raise ValueError("bar close must follow its open")
        for name in ("flow_ratio", "log_return"):
            value = float(getattr(self, name))
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
            object.__setattr__(self, name, value)
        if not -1.0 <= self.flow_ratio <= 1.0:
            raise ValueError("flow_ratio must lie in [-1, 1]")


def direction_prior_bars(
    candles: Sequence[CandleBar], *, decision_at: datetime
) -> Tuple[DirectionPriorBar, ...]:
    """Reduce CLOSED bars to the two direction ratios, dropping any bar without the aggregates.

    Point-in-time: a bar is used only when ``close_time <= decision_at``. A bar whose taker
    aggregates are absent (the source did not carry indices 7..10) is DROPPED rather than
    treated as balanced — an unknown split is not a 50/50 split.
    """
    cutoff = _aware(decision_at, "decision_at")
    bars = []
    for candle in candles:
        if candle.close_time > cutoff:
            continue
        quote_volume = candle.quote_volume
        taker_buy_quote = candle.taker_buy_quote_volume
        if quote_volume is None or taker_buy_quote is None or quote_volume <= 0:
            continue
        if taker_buy_quote > quote_volume:
            # A malformed row (buy side above the total) cannot be repaired, only excluded.
            continue
        # signed = buy - sell = buy - (total - buy) = 2*buy - total   (R1 §1.2 CVD form)
        flow_ratio = (2.0 * taker_buy_quote - quote_volume) / quote_volume
        if candle.open <= 0 or candle.close <= 0:
            continue
        bars.append(
            DirectionPriorBar(
                open_time=candle.open_time,
                close_time=candle.close_time,
                flow_ratio=max(-1.0, min(1.0, flow_ratio)),
                log_return=math.log(candle.close / candle.open),
            )
        )
    bars.sort(key=lambda bar: bar.close_time)
    return tuple(bars)


def long_probabilities(
    bars: Sequence[DirectionPriorBar], policy: LiquidationEstimatePolicy
) -> Tuple[float, ...]:
    """``p_long`` per bar — R1 §1.2's sigmoid, bounded so neither side is ever fully attributed."""
    flow = _zscores([bar.flow_ratio for bar in bars])
    returns = _zscores([bar.log_return for bar in bars])
    bound = float(policy.p_long_bound)
    result = []
    for flow_z, return_z in zip(flow, returns):
        raw = _sigmoid(
            policy.p_long_intercept
            + policy.p_long_flow_coefficient * flow_z
            + policy.p_long_return_coefficient * return_z
        )
        result.append(min(bound, max(1.0 - bound, raw)))
    return tuple(result)


# ---------------------------------------------------------------------------
# The surface
# ---------------------------------------------------------------------------

#: Side labels, matching R1 §1.5's ``long_liq``/``short_liq``. ``long_liq`` names the price
#: where LONG positions are forced out, which is BELOW the entry mark; ``short_liq`` is above.
SIDE_LONG_LIQ = "long_liq"
SIDE_SHORT_LIQ = "short_liq"

CELL_STATUS_OPEN = "open"
CELL_STATUS_CONSUMED = "consumed"

ESTIMATE_STATUS_ESTIMATED = "estimated"
ESTIMATE_STATUS_REFUSED = "refused"


@dataclass(frozen=True)
class LiquidationCell:
    """One price bin's expected liquidation notional — R1 §1.5's ``LiquidationCell``."""

    venue: str
    symbol: str
    side: str
    price_bin_low: float
    price_bin_high: float
    leverage_bucket: str
    expected_notional: float
    confidence: float
    created_at: datetime
    available_at: datetime
    asof_decision_time: datetime
    source_receipt_ids: Tuple[str, ...]
    decay_half_life_seconds: float
    consumed_notional: float = 0.0
    status: str = CELL_STATUS_OPEN

    def __post_init__(self) -> None:
        for name in ("venue", "symbol", "leverage_bucket"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"cell {name} must be non-empty")
        if self.side not in (SIDE_LONG_LIQ, SIDE_SHORT_LIQ):
            raise ValueError("cell side must be long_liq or short_liq")
        if self.status not in (CELL_STATUS_OPEN, CELL_STATUS_CONSUMED):
            raise ValueError("cell status must be open or consumed")
        _positive(self.price_bin_low, "price_bin_low")
        _positive(self.price_bin_high, "price_bin_high")
        if self.price_bin_high <= self.price_bin_low:
            raise ValueError("price bin high must exceed low")
        _positive(self.expected_notional, "expected_notional")
        confidence = float(self.confidence)
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("cell confidence must lie in [0, 1]")
        consumed = float(self.consumed_notional)
        if not math.isfinite(consumed) or consumed < 0:
            raise ValueError("consumed_notional must be finite and non-negative")
        if consumed > self.expected_notional + 1e-9:
            # The consumption cap is the whole point of R1 §1.6 ("100% 소진시키면 과대소진"):
            # a cell can never give up more than it ever held.
            raise ValueError("consumed_notional cannot exceed expected_notional")
        _positive(self.decay_half_life_seconds, "decay_half_life_seconds")
        for name in ("created_at", "available_at", "asof_decision_time"):
            object.__setattr__(self, name, _aware(getattr(self, name), name))
        object.__setattr__(self, "source_receipt_ids", tuple(self.source_receipt_ids))
        object.__setattr__(self, "confidence", confidence)
        object.__setattr__(self, "consumed_notional", consumed)

    @property
    def price_bin_mid(self) -> float:
        return 0.5 * (self.price_bin_low + self.price_bin_high)

    @property
    def remaining_notional(self) -> float:
        return max(0.0, self.expected_notional - self.consumed_notional)

    def contains(self, price: float) -> bool:
        return self.price_bin_low <= float(price) <= self.price_bin_high

    def payload(self) -> dict:
        return {
            "venue": self.venue,
            "symbol": self.symbol,
            "side": self.side,
            "price_bin_low": self.price_bin_low,
            "price_bin_high": self.price_bin_high,
            "leverage_bucket": self.leverage_bucket,
            "expected_notional": self.expected_notional,
            "confidence": self.confidence,
            "created_at": self.created_at.isoformat(),
            "available_at": self.available_at.isoformat(),
            "asof_decision_time": self.asof_decision_time.isoformat(),
            "source_receipt_ids": list(self.source_receipt_ids),
            "decay_half_life_seconds": self.decay_half_life_seconds,
            "consumed_notional": self.consumed_notional,
            "status": self.status,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> "LiquidationCell":
        return cls(
            venue=str(payload["venue"]),
            symbol=str(payload["symbol"]),
            side=str(payload["side"]),
            price_bin_low=float(payload["price_bin_low"]),
            price_bin_high=float(payload["price_bin_high"]),
            leverage_bucket=str(payload["leverage_bucket"]),
            expected_notional=float(payload["expected_notional"]),
            confidence=float(payload["confidence"]),
            created_at=datetime.fromisoformat(str(payload["created_at"])),
            available_at=datetime.fromisoformat(str(payload["available_at"])),
            asof_decision_time=datetime.fromisoformat(str(payload["asof_decision_time"])),
            source_receipt_ids=tuple(str(item) for item in payload.get("source_receipt_ids", ())),
            decay_half_life_seconds=float(payload["decay_half_life_seconds"]),
            consumed_notional=float(payload.get("consumed_notional", 0.0)),
            status=str(payload.get("status", CELL_STATUS_OPEN)),
        )


@dataclass(frozen=True)
class LiquidationEstimate:
    """One symbol's assumption-conditional surface at one decision instant.

    ``status == "refused"`` with an empty ``cells`` is a FIRST-CLASS outcome, not a failure to
    be smoothed over: a symbol without a maintenance table, without OI history, or without a
    mark gets a stated reason and no numbers. The alternative — a default bracket, a default
    direction — would put a picture on the screen that no input supports.
    """

    symbol: str
    venue: str
    decision_at: datetime
    mark: Optional[float]
    cells: Tuple[LiquidationCell, ...]
    assumptions: Mapping[str, object]
    policy_version: str
    status: str
    reason: str

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("estimate symbol must be non-empty")
        if not self.venue.strip():
            raise ValueError("estimate venue must be non-empty")
        if self.status not in (ESTIMATE_STATUS_ESTIMATED, ESTIMATE_STATUS_REFUSED):
            raise ValueError("estimate status must be estimated or refused")
        if not self.reason.strip():
            raise ValueError("estimate reason must be non-empty")
        if self.status == ESTIMATE_STATUS_REFUSED and self.cells:
            raise ValueError("a refused estimate cannot carry cells")
        if self.mark is not None:
            _positive(self.mark, "mark")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "decision_at", _aware(self.decision_at, "decision_at"))
        object.__setattr__(self, "cells", tuple(self.cells))
        object.__setattr__(self, "assumptions", MappingProxyType(dict(self.assumptions)))

    @property
    def total_expected_notional(self) -> float:
        """Everything the surface ever attributed, consumed or not (the denominator)."""
        return math.fsum(cell.expected_notional for cell in self.cells)

    @property
    def total_remaining_notional(self) -> float:
        """What is still standing after decay and consumption — what the picture shows."""
        return math.fsum(cell.remaining_notional for cell in self.cells)

    @property
    def estimate_digest(self) -> str:
        """Content identity of the surface AND the assumptions that produced it.

        The assumptions are inside the digest on purpose: the same cells produced under a
        different leverage prior are a DIFFERENT claim, and a digest that could not tell them
        apart would let a prior change slip into a series unnoticed.
        """
        return _digest(
            {
                "symbol": self.symbol,
                "venue": self.venue,
                "decision_at": self.decision_at.isoformat(),
                "mark": self.mark,
                "policy_version": self.policy_version,
                "status": self.status,
                "reason": self.reason,
                "assumptions": dict(self.assumptions),
                "cells": [cell.payload() for cell in self.cells],
            }
        )

    def payload(self) -> dict:
        return {
            "symbol": self.symbol,
            "venue": self.venue,
            "decision_at": self.decision_at.isoformat(),
            "mark": self.mark,
            "policy_version": self.policy_version,
            "status": self.status,
            "reason": self.reason,
            "assumptions": dict(self.assumptions),
            "cells": [cell.payload() for cell in self.cells],
            "estimate_digest": self.estimate_digest,
        }

    def heatmap_value(self) -> dict:
        """``{x_axis, y_axis, amounts}`` in the grid shape the Desk heatmap already draws.

        One column (this decision instant) x one row per price bin midpoint, with long-side and
        short-side cells sharing the price axis (they never overlap — long liquidations sit below
        mark and short liquidations above). An unoccupied coordinate stays ``None`` = UNOBSERVED,
        which the renderer draws as a blank, never as a dark zero.

        The amount is the cell's REMAINING notional, not everything it ever held: a cluster that
        realized prints already emptied is gone from the book, and drawing it at full size would
        show the reader a wall that is not there (A6 #2 — the consumption rule existed with no
        production consumer). A cell consumed to zero keeps its coordinate at ``0.0``, which says
        "measured and empty" — distinct from ``None`` = never occupied.
        """
        prices = sorted({cell.price_bin_mid for cell in self.cells})
        column = [None] * len(prices)
        index = {price: position for position, price in enumerate(prices)}
        for cell in self.cells:
            position = index[cell.price_bin_mid]
            current = column[position]
            remaining = cell.remaining_notional
            column[position] = remaining if current is None else current + remaining
        return {
            "x_axis": [self.decision_at.timestamp()],
            "y_axis": prices,
            "amounts": [column],
        }


def _refusal(
    symbol: str, venue: str, decision_at: datetime, reason: str, assumptions: Mapping[str, object],
    mark: Optional[float] = None,
) -> LiquidationEstimate:
    return LiquidationEstimate(
        symbol=symbol, venue=venue, decision_at=decision_at, mark=mark, cells=(),
        assumptions=assumptions, policy_version=LIQUIDATION_ESTIMATE_POLICY_VERSION,
        status=ESTIMATE_STATUS_REFUSED, reason=reason,
    )


#: Which assumption families DEFINE the series — the policy a reader would have to change their
#: mind about — as opposed to describing one OBSERVATION of it. Everything outside this list
#: (``coverage``: sample counts, bin width, ATR; ``confidence``: present only once cells exist)
#: varies tick to tick on identical policy, and hashing it into a series identity mints a brand
#: new time series every scan (A6 #7).
_SERIES_DEFINITION_KEYS: Tuple[str, ...] = (
    "declaration",
    "leverage_prior",
    "maintenance_bracket",
    "policy",
    "realized_comparison_denominator",
)
#: Bracket fields that are observation metadata rather than table identity. ``effective_date``
#: carries the port's ``as_of``, which ``app/venue_bracket.ConfigVenueBracketPort.current`` stamps
#: with ``now`` on every call — the table's CONTENT (version, rate, cap, amount) is what makes two
#: surfaces the same claim, and that content stays in the digest.
_BRACKET_OBSERVATION_KEYS: Tuple[str, ...] = ("effective_date",)


def estimate_definition_payload(assumptions: Mapping[str, object]) -> dict:
    """The POLICY half of an assumption payload — what makes two surfaces the same SERIES.

    The estimator's own ``method_version`` covers a change of SHAPE; this covers a change of the
    declared numbers (prior version and weights, maintenance rate/cap, every policy coefficient).
    A reader who wants the per-observation metadata reads ``assumptions['coverage']``, which is
    stored verbatim on the row either way — this only decides what the series identity is keyed on.
    """
    definition = {
        key: assumptions[key] for key in _SERIES_DEFINITION_KEYS if key in assumptions
    }
    bracket = definition.get("maintenance_bracket")
    if isinstance(bracket, Mapping):
        definition["maintenance_bracket"] = {
            key: value for key, value in bracket.items() if key not in _BRACKET_OBSERVATION_KEYS
        }
    return definition


def _assumption_payload(
    *,
    policy: LiquidationEstimatePolicy,
    prior: LeveragePrior,
    table: Optional[MaintenanceBracketTable],
    coverage: Mapping[str, object],
) -> dict:
    return {
        "declaration": (
            "ASSUMPTION-CONDITIONAL ESTIMATE. Not a liquidation ledger, not a vendor model, "
            "not an order gate. Every number below is an unverified prior."
        ),
        "leverage_prior": prior.payload(),
        "maintenance_bracket": None if table is None else table.payload(),
        "policy": policy.payload(),
        "coverage": dict(coverage),
        "realized_comparison_denominator": FORCE_ORDER_DENOMINATOR_BASIS,
    }


def estimate_liquidation_distribution(
    *,
    symbol: str,
    decision_at: datetime,
    mark: Optional[float],
    oi_mark_samples: Sequence[Tuple[float, Optional[float], Optional[float]]],
    candles: Sequence[CandleBar],
    atr_1h: Optional[float],
    bracket_table: Optional[MaintenanceBracketTable],
    leverage_prior: Optional[LeveragePrior] = None,
    policy: Optional[LiquidationEstimatePolicy] = None,
    venue: str = "binance_usdm",
    source_receipt_ids: Sequence[str] = (),
    available_at: Optional[datetime] = None,
    liquidation_prints: Sequence[LiquidationPrint] = (),
) -> LiquidationEstimate:
    """Build one symbol's assumption-conditional liquidation surface (R1 §1.2-1.6).

    ``oi_mark_samples`` is the point-in-time ``(epoch, open_interest, mark)`` history the flow
    plane already stores per scan tick. OI and mark are taken from the SAME ROW on purpose: the
    step's entry price is the mark that stood beside that open interest, and pairing two
    independently clocked series would build a step out of a context that never existed.

    Two axes, deliberately never fused (R1 §1.2). ``ΔOI`` is the QUANTITY axis — the only thing
    that can open or close a position — and the step's new notional is ``max(ΔOI, 0) x mark``.
    The mark's own move revalues the inventory that was ALREADY open; it is summed into
    ``coverage.revaluation_notional`` and can never mint a cell. A falling ``ΔOI`` consumes
    standing inventory in proportion to the share of open interest that closed.

    ``liquidation_prints`` are REALIZED force-order prints the caller has already bounded by its
    knowledge clock. Those inside the attribution window are spent against the bin that contains
    them (R1 §1.6), so a cluster the market has already emptied stops being drawn at full size.

    Every path that cannot produce a defensible surface returns a REFUSED estimate carrying the
    reason — a missing bracket table, a missing mark, too little OI history, or a window in
    which open interest only fell. None of them fall back to a default.
    """
    normalized = symbol.strip().upper()
    cutoff = _aware(decision_at, "decision_at")
    sealed_at = _aware(available_at, "available_at") if available_at is not None else cutoff
    effective_policy = policy or policy_for(normalized)
    prior = leverage_prior or leverage_prior_for(normalized)
    receipts = tuple(str(item) for item in source_receipt_ids if str(item).strip())

    # Filter the history FIRST, so even a refusal's coverage block reports real, point-in-time
    # counts. Counting the SUPPLIED rows instead would put rows from after the decision instant
    # into the assumption payload — and therefore into the estimate digest, which is the one
    # place a future row must never be able to reach.
    window_start = cutoff - timedelta(seconds=effective_policy.attribution_window_seconds)
    samples = []
    known_rows = 0
    for entry in oi_mark_samples:
        epoch, open_interest, step_mark = entry
        if not math.isfinite(epoch):
            continue
        moment = datetime.fromtimestamp(float(epoch), tz=timezone.utc)
        if moment > cutoff:
            continue
        known_rows += 1
        if moment < window_start:
            continue
        if open_interest is None or step_mark is None:
            continue
        if not math.isfinite(open_interest) or not math.isfinite(step_mark):
            continue
        if open_interest <= 0 or step_mark <= 0:
            continue
        samples.append((moment, float(open_interest), float(step_mark)))
    samples.sort(key=lambda item: item[0])

    # Realized prints, filtered on the SAME point-in-time window as the OI history. The caller
    # owns the knowledge clock (``available_at <= now``); this bound is the market clock.
    prints_in_window = []
    for item in liquidation_prints:
        if not isinstance(item, LiquidationPrint):
            raise ValueError("liquidation_prints must be LiquidationPrint")
        if item.symbol != normalized:
            raise ValueError("liquidation print symbol does not match the estimate")
        if window_start <= item.event_time <= cutoff:
            prints_in_window.append(item)

    base_coverage = {
        "oi_samples_known_at_cutoff": known_rows,
        "oi_samples_in_window": len(samples),
        "direction_bars_used": 0,
        "steps_total": 0,
        "steps_attributed": 0,
        "steps_reduced": 0,
        "steps_direction_informed": 0,
        "reduction_notional": 0.0,
        "revaluation_notional": 0.0,
        "liquidation_prints_in_window": len(prints_in_window),
        "liquidation_prints_spent": 0,
        "consumed_notional": 0.0,
    }
    if bracket_table is None:
        # R1 §1.4: the real per-trader bracket is behind a signed endpoint. Without a declared
        # local table there is no maintenance rate, and a liquidation price without one is an
        # invention. Refuse by name rather than substitute a default rate.
        return _refusal(
            normalized, venue, cutoff, "maintenance_bracket_table_missing",
            _assumption_payload(policy=effective_policy, prior=prior, table=None, coverage=base_coverage),
            mark=mark,
        )
    if bracket_table.symbol != normalized:
        return _refusal(
            normalized, venue, cutoff, "maintenance_bracket_table_symbol_mismatch",
            _assumption_payload(policy=effective_policy, prior=prior, table=bracket_table, coverage=base_coverage),
            mark=mark,
        )
    if mark is None or not math.isfinite(float(mark)) or float(mark) <= 0:
        return _refusal(
            normalized, venue, cutoff, "mark_unavailable",
            _assumption_payload(policy=effective_policy, prior=prior, table=bracket_table, coverage=base_coverage),
        )
    mark_price = float(mark)

    if len(samples) < 2:
        return _refusal(
            normalized, venue, cutoff, "insufficient_open_interest_history",
            _assumption_payload(policy=effective_policy, prior=prior, table=bracket_table, coverage=base_coverage),
            mark=mark_price,
        )

    bars = direction_prior_bars(candles, decision_at=cutoff)
    probabilities = long_probabilities(bars, effective_policy)
    base_coverage["direction_bars_used"] = len(bars)

    def direction_for(moment: datetime) -> Optional[float]:
        """The p_long of the closed bar covering ``moment`` — never an extrapolated one."""
        for bar, probability in zip(bars, probabilities):
            if bar.open_time <= moment < bar.close_time:
                return probability
        return None

    bin_width = max(
        effective_policy.bin_atr_multiple * float(atr_1h) if atr_1h and math.isfinite(float(atr_1h)) and atr_1h > 0 else 0.0,
        effective_policy.min_bin_fraction * mark_price,
    )
    if not math.isfinite(bin_width) or bin_width <= 0:
        return _refusal(
            normalized, venue, cutoff, "bin_width_unresolvable",
            _assumption_payload(policy=effective_policy, prior=prior, table=bracket_table, coverage=base_coverage),
            mark=mark_price,
        )
    span_low = mark_price * (1.0 - effective_policy.price_span_fraction)
    span_high = mark_price * (1.0 + effective_policy.price_span_fraction)

    def bin_index(price: float) -> int:
        """Bins are anchored on the CURRENT mark, so bin edges are stable across a tick's cells."""
        return math.floor((price - mark_price) / bin_width)

    half_life = effective_policy.decay_half_life_seconds
    weighted = prior.weighted_levels()
    # key -> [expected, informed_notional, decayed_notional, raw_notional]
    accumulator: dict = {}
    # key -> notional a REALIZED print has already removed. Kept beside the accumulator rather
    # than inside them so the confidence ratios (informed / decayed / raw) stay untouched by
    # consumption: what was liquidated says nothing about how well the flow prior read it.
    consumed: dict = {}
    reduction_notional = 0.0
    revaluation_notional = 0.0
    steps_attributed = 0
    steps_reduced = 0
    steps_direction_informed = 0
    prints_spent = 0

    # ONE chronological timeline (A6b #2). Summing every inflow first and only then spending the
    # prints threw the print's own clock away: astra's 11:54 print consumed inventory attributed
    # at 12:00 — positions that did not exist when it fired — and the surface fell 10,000 ->
    # 9,333.33 on a step that had not happened yet. Walking inflow, reduction and consumption in
    # SOURCE-TIME order makes "a print may only consume what stood at the print's timestamp" a
    # property of the traversal instead of a promise. Ties put the STEP first: inventory
    # attributed at the same instant did stand when the print fired, so it is consumable.
    timeline = [
        (moment, 0, (previous_oi, previous_mark, moment, open_interest, step_mark))
        for (previous_at, previous_oi, previous_mark), (moment, open_interest, step_mark)
        in zip(samples, samples[1:])
    ]
    timeline.extend((item.event_time, 1, item) for item in prints_in_window)
    timeline.sort(key=lambda entry: (entry[0], entry[1]))

    for _event_at, kind, payload in timeline:
        if kind == 1:
            # R1 §1.6's realized-print term, applied where the clock information still exists.
            item = payload
            side = SIDE_LONG_LIQ if item.liquidated_side == "long" else SIDE_SHORT_LIQ
            landed = bin_index(item.price)
            standing = {
                key: max(0.0, accumulator[key][0] - consumed.get(key, 0.0))
                for key in accumulator
                if key[0] == side and key[1] == landed
            }
            spent = _spend_over_standing(standing, item.notional_usdt)
            for key, amount in spent.items():
                consumed[key] = consumed.get(key, 0.0) + amount
            if spent:
                prints_spent += 1
            continue
        previous_oi, previous_mark, moment, open_interest, step_mark = payload
        base_coverage["steps_total"] += 1
        if previous_oi <= 0:
            continue
        # The two axes R1 §1.2 keeps apart. QUANTITY (contracts) is the only thing that can open
        # or close a position; the mark only says what the already-open inventory is worth.
        # ``Δ(OI x mark)`` fuses them, and the fusion was wrong in both directions (A6 #1): a flat
        # OI at a mark of 100 -> 110 minted 10,000 of "new" notional, and OI FALLING 1000 -> 990
        # on that same move still minted 8,900. The revaluation term is reported, never attributed.
        delta_quantity = open_interest - previous_oi
        revaluation_notional += previous_oi * (step_mark - previous_mark)
        if abs(delta_quantity) < effective_policy.min_step_fraction * previous_oi:
            continue
        if delta_quantity <= 0:
            # R1 §1.2: "treat as position reduction; consume existing long/short inventory".
            # Closures are drawn from the WHOLE open book, so the share of open interest that
            # closed is the share this window's attributed inventory loses. Recording the
            # reduction and moving on (the pre-A6 behaviour) left OI 1000->1100->1000 and
            # 1000->1100->1100 with byte-identical surfaces.
            closed = -delta_quantity
            reduction_notional += closed * step_mark
            steps_reduced += 1
            survival = max(0.0, 1.0 - closed / previous_oi)
            for row in accumulator.values():
                for slot in range(len(row)):
                    row[slot] *= survival
            # The consumed share scales with the claim it belongs to, so ``remaining`` shrinks by
            # exactly ``survival`` and ``consumed <= expected`` survives every reduction.
            for key in consumed:
                consumed[key] *= survival
            continue
        # NEW notional = the quantity that actually appeared, valued at the mark that stood
        # beside it (the entry price of the hypothetical positions this step stands for).
        delta = delta_quantity * step_mark
        probability = direction_for(moment)
        informed = probability is not None
        if informed:
            steps_direction_informed += 1
        else:
            # No closed bar covers this step: maximum entropy, explicitly counted as uninformed
            # so the cell's confidence reports how much of it rests on an actual flow reading.
            probability = 0.5
        steps_attributed += 1
        weight = decay_factor((cutoff - moment).total_seconds(), half_life)
        entry_price = step_mark
        for side, share in (
            (SIDE_LONG_LIQ, probability), (SIDE_SHORT_LIQ, 1.0 - probability),
        ):
            side_notional = delta * share
            if side_notional <= 0:
                continue
            for bucket_name, leverage, level_weight in weighted:
                notional = side_notional * level_weight
                if notional <= 0:
                    continue
                quantity = notional / entry_price
                price = projected_liquidation_price_bracketed(
                    is_long=side == SIDE_LONG_LIQ,
                    entry_price=entry_price,
                    quantity=quantity,
                    leverage=leverage,
                    table=bracket_table,
                )
                if price is None or not (span_low <= price <= span_high):
                    continue
                key = (side, bin_index(price), bucket_name)
                row = accumulator.get(key)
                if row is None:
                    row = [0.0, 0.0, 0.0, 0.0]
                    accumulator[key] = row
                decayed = notional * weight
                row[0] += decayed
                row[1] += decayed if informed else 0.0
                row[2] += decayed
                row[3] += notional

    base_coverage["steps_attributed"] = steps_attributed
    base_coverage["steps_reduced"] = steps_reduced
    base_coverage["steps_direction_informed"] = steps_direction_informed
    base_coverage["reduction_notional"] = reduction_notional
    base_coverage["revaluation_notional"] = revaluation_notional
    base_coverage["bin_width"] = bin_width
    base_coverage["atr_1h"] = None if atr_1h is None else float(atr_1h)

    assumptions = _assumption_payload(
        policy=effective_policy, prior=prior, table=bracket_table, coverage=base_coverage
    )
    if not accumulator:
        reason = (
            "open_interest_only_fell_in_window" if reduction_notional > 0
            else "no_attributable_open_interest_growth"
        )
        return _refusal(normalized, venue, cutoff, reason, assumptions, mark=mark_price)

    peak = max(row[0] for row in accumulator.values())
    floor = peak * effective_policy.min_cell_fraction_of_peak
    cells = []
    for key, row in sorted(accumulator.items(), key=lambda item: item[0][1]):
        side, index, bucket_name = key
        expected, informed_notional, decayed_notional, raw_notional = row
        if expected <= 0 or expected < floor:
            continue
        low = mark_price + index * bin_width
        high = low + bin_width
        if low <= 0:
            continue
        # Declared composite (unverified initial): how much of this cell came from a step whose
        # direction an actual closed bar informed, times how fresh those steps are.
        informed_share = informed_notional / expected if expected > 0 else 0.0
        freshness = decayed_notional / raw_notional if raw_notional > 0 else 0.0
        confidence = max(0.0, min(1.0, informed_share * freshness))
        spent = min(consumed.get(key, 0.0), expected)
        cells.append(
            LiquidationCell(
                venue=venue, symbol=normalized, side=side,
                price_bin_low=low, price_bin_high=high, leverage_bucket=bucket_name,
                expected_notional=expected, confidence=confidence,
                created_at=cutoff, available_at=sealed_at, asof_decision_time=cutoff,
                source_receipt_ids=receipts, decay_half_life_seconds=half_life,
                consumed_notional=spent,
                status=CELL_STATUS_CONSUMED if spent >= expected - 1e-9 else CELL_STATUS_OPEN,
            )
        )
    if not cells:
        return _refusal(normalized, venue, cutoff, "every_cell_below_pruning_floor", assumptions, mark=mark_price)
    assumptions["coverage"]["liquidation_prints_spent"] = prints_spent
    assumptions["coverage"]["consumed_notional"] = math.fsum(
        cell.consumed_notional for cell in cells
    )
    assumptions["confidence"] = {
        "form": "informed_notional_share * decayed_over_raw_notional",
        "basis": "engineering_composite_unverified",
    }
    return LiquidationEstimate(
        symbol=normalized, venue=venue, decision_at=cutoff, mark=mark_price,
        cells=tuple(cells), assumptions=assumptions,
        policy_version=LIQUIDATION_ESTIMATE_POLICY_VERSION,
        status=ESTIMATE_STATUS_ESTIMATED, reason="assumption_conditional_estimate",
    )


# ---------------------------------------------------------------------------
# Decay + consumption (R1 §1.6)
# ---------------------------------------------------------------------------


def apply_decay_and_consumption(
    cells: Sequence[LiquidationCell],
    *,
    from_at: datetime,
    to_at: datetime,
    price_low: Optional[float] = None,
    price_high: Optional[float] = None,
    observed_prints: Sequence[Tuple[str, float, float]] = (),
) -> Tuple[LiquidationCell, ...]:
    """Age each cell, then consume it by price traversal plus observed force-order notional.

    R1 §1.6 exactly, including the part that is easy to get wrong::

        crossed_fraction = overlap(price_bar_range, price_bin) / bin_width
        consumed = min(expected, expected*crossed_fraction + observed_force_order_notional)

    The ``min`` is load-bearing: price merely TOUCHING a bin does not remove the whole cluster
    ("단순히 가격이 닿았다고 100% 소진시키면 과대소진됩니다"), and the observed notional is a
    sample that must not be able to drive a cell negative either.

    ``observed_prints`` are ``(side, price, notional)`` triples. The PRICE is part of the input
    because R1's rule is "실제 forceOrder가 **cluster에서** 관측되면": a print empties the bin it
    landed in, not the side at large. Each print is split across the cells of its side whose bin
    contains it, in proportion to what each still holds, so one print can never be spent twice —
    and the term is independent of ``price_low``/``price_high``, because a realized print IS the
    evidence of a traversal and does not need a bar range to be believed.

    SCOPE. This is R1 §1.6 for a surface that PERSISTS and is updated incrementally: it ages a
    cell across a window and reads a bar range it saw after it was created. The production
    estimator rebuilds its surface from the attribution window every tick, so it cannot use
    either of those terms honestly (a rebuilt cell has no post-creation bar range) and applies
    the print term chronologically inside its own walk instead — through the same
    :func:`_spend_over_standing` rule, so the split has exactly one implementation. There is
    therefore no production caller of THIS function today; see the U5c report.
    """
    start = _aware(from_at, "from_at")
    end = _aware(to_at, "to_at")
    if end < start:
        raise ValueError("consumption window is reversed")
    if (price_low is None) != (price_high is None):
        raise ValueError("a price range needs both bounds")
    if price_low is not None:
        low = _positive(price_low, "price_low")
        high = _positive(price_high, "price_high")
        if high < low:
            raise ValueError("price range is reversed")
    else:
        low = high = None
    prints = []
    for entry in observed_prints:
        side, price, notional = entry
        if side not in (SIDE_LONG_LIQ, SIDE_SHORT_LIQ):
            raise ValueError("observed print side must be long_liq or short_liq")
        _positive(price, "observed print price")
        amount = float(notional)
        if not math.isfinite(amount) or amount <= 0:
            continue
        prints.append((side, float(price), amount))
    age = (end - start).total_seconds()

    aged = []
    for cell in cells:
        factor = decay_factor(age, cell.decay_half_life_seconds)
        expected = cell.expected_notional * factor
        consumed = min(cell.consumed_notional * factor, expected)
        aged.append((cell, expected, consumed))

    # Proportional split of each print over the cells of its side whose bin contains its price,
    # through the one shared rule (:func:`_spend_over_standing`).
    observed_share = [0.0] * len(aged)
    for side, price, amount in prints:
        standing = {
            index: max(0.0, expected - consumed)
            for index, (cell, expected, consumed) in enumerate(aged)
            if cell.side == side and cell.price_bin_low <= price <= cell.price_bin_high
        }
        for index, share in _spend_over_standing(standing, amount).items():
            observed_share[index] += share

    result = []
    for index, (cell, expected, consumed) in enumerate(aged):
        if expected <= 0:
            continue
        crossed_fraction = 0.0
        if low is not None:
            overlap = min(cell.price_bin_high, high) - max(cell.price_bin_low, low)
            width = cell.price_bin_high - cell.price_bin_low
            if overlap > 0 and width > 0:
                crossed_fraction = min(1.0, overlap / width)
        total_consumed = min(
            expected, consumed + expected * crossed_fraction + observed_share[index]
        )
        status = CELL_STATUS_CONSUMED if total_consumed >= expected - 1e-9 else CELL_STATUS_OPEN
        result.append(
            replace(
                cell,
                expected_notional=expected,
                consumed_notional=total_consumed,
                status=status,
            )
        )
    return tuple(result)


# ---------------------------------------------------------------------------
# Sealed post-hoc evaluation against realized force-order prints (R1 §1.7)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LiquidationEstimateEvaluation:
    """Scores one SEALED estimate against the prints realized inside its horizon.

    The realized side is a SAMPLE (see :data:`FORCE_ORDER_DENOMINATOR_BASIS`), so every ratio
    here is "within the observed sample" and the print count is reported as a lower bound with
    no upper bound. Phrasing any of this as a share of true liquidations would be false.
    """

    estimate_digest: str
    symbol: str
    decision_at: datetime
    horizon_seconds: int
    evaluated_at: datetime
    prints_observed: int
    prints_notional: float
    captured_notional: float
    capture_ratio: Optional[float]
    topk: int
    topk_precision: Optional[float]
    topk_recall: Optional[float]
    price_err_atr_median: Optional[float]
    brier: Optional[float]
    sampling_saturation: Optional[float]
    #: How many of the sealed surface's cells were still STANDING when it was scored. A capture
    #: ratio of 0 reads very differently at 12 live cells than at 0, and without this the reader
    #: cannot tell "the model was wrong" from "the surface had already been emptied".
    cells_scored: Optional[int] = None
    denominator_basis: str = FORCE_ORDER_DENOMINATOR_BASIS

    def payload(self) -> dict:
        return {
            "estimate_digest": self.estimate_digest,
            "symbol": self.symbol,
            "decision_at": self.decision_at.isoformat(),
            "horizon_seconds": self.horizon_seconds,
            "evaluated_at": self.evaluated_at.isoformat(),
            "prints_observed": self.prints_observed,
            "prints_notional": self.prints_notional,
            "captured_notional": self.captured_notional,
            "capture_ratio": self.capture_ratio,
            "topk": self.topk,
            "topk_precision": self.topk_precision,
            "topk_recall": self.topk_recall,
            "price_err_atr_median": self.price_err_atr_median,
            "brier": self.brier,
            "sampling_saturation": self.sampling_saturation,
            "cells_scored": self.cells_scored,
            "scored_distribution": "remaining_notional_after_decay_and_consumption",
            "denominator_basis": self.denominator_basis,
            "prints_lower_bound": self.prints_observed,
            "prints_upper_bound": None,
            "bound_reason": "sampled_stream_has_no_derivable_upper_bound",
        }


#: Default evaluation horizons, R1 §1.7's "creation_time + horizon" clock.
DEFAULT_EVALUATION_HORIZONS_SECONDS: Tuple[int, ...] = (3600, 14400, 86400)
#: How many of the largest cells the top-k metrics score. unverified initial.
DEFAULT_EVALUATION_TOPK = 5


def _median(values: Sequence[float]) -> Optional[float]:
    ordered = sorted(value for value in values if math.isfinite(value))
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return 0.5 * (ordered[middle - 1] + ordered[middle])


def evaluate_liquidation_estimate(
    estimate: LiquidationEstimate,
    prints: Sequence[LiquidationPrint],
    *,
    horizon_seconds: int,
    evaluated_at: datetime,
    atr_1h: Optional[float] = None,
    topk: int = DEFAULT_EVALUATION_TOPK,
) -> LiquidationEstimateEvaluation:
    """Score a sealed estimate against realized prints, under a hard point-in-time gate.

    Two independent refusals, both raising rather than degrading:

    * ``evaluated_at`` must be at or after ``decision_at + horizon`` — scoring a prediction
      before its horizon closes would grade it on a window that is still being written;
    * every supplied print's EVENT time must fall inside ``(decision_at, decision_at+horizon]``
      — a print outside the window is not evidence about this estimate. The caller's store read
      separately enforces ``available_at <= evaluated_at`` (the knowledge clock), which is the
      half this pure function cannot see.

    The scored distribution is the surface's REMAINING notional, cell for cell the same numbers
    :meth:`LiquidationEstimate.heatmap_value` draws (A6b #3). A cell the sealed surface had
    already consumed to zero is not on the screen and is not in the score.
    """
    if isinstance(horizon_seconds, bool) or not isinstance(horizon_seconds, int) or horizon_seconds <= 0:
        raise ValueError("horizon_seconds must be a positive integer")
    if topk < 1:
        raise ValueError("topk must be positive")
    moment = _aware(evaluated_at, "evaluated_at")
    horizon_end = estimate.decision_at + timedelta(seconds=horizon_seconds)
    if moment < horizon_end:
        raise ValueError("estimate cannot be evaluated before its horizon closes")
    rows = []
    for item in prints:
        if item.symbol != estimate.symbol:
            raise ValueError("evaluation print symbol does not match the estimate")
        event_time = item.event_time
        if event_time <= estimate.decision_at or event_time > horizon_end:
            raise ValueError("evaluation print lies outside the estimate horizon")
        rows.append(item)

    # The surface that was actually STANDING at the seal — the same numbers the heat map draws
    # (A6b #3). Scoring the gross distribution graded predictions the surface had already
    # withdrawn: astra's cell A (gross 100, consumed 100) drew as 0 yet scored capture=1,
    # precision=1, recall=1, error=0 on a future print inside it. A cluster the market already
    # emptied is not a prediction that a later print can confirm.
    cells = tuple(cell for cell in estimate.cells if cell.remaining_notional > 0)
    prints_notional = math.fsum(item.notional_usdt for item in rows)
    by_side = {SIDE_LONG_LIQ: [], SIDE_SHORT_LIQ: []}
    for cell in cells:
        by_side[cell.side].append(cell)

    hit_cells = set()
    captured = 0.0
    errors = []
    for item in rows:
        side = SIDE_LONG_LIQ if item.liquidated_side == "long" else SIDE_SHORT_LIQ
        matched = [cell for cell in by_side[side] if cell.contains(item.price)]
        if matched:
            captured += item.notional_usdt
            for cell in matched:
                hit_cells.add(id(cell))
        if atr_1h and math.isfinite(float(atr_1h)) and float(atr_1h) > 0 and by_side[side]:
            nearest = min(abs(item.price - cell.price_bin_mid) for cell in by_side[side])
            errors.append(nearest / float(atr_1h))

    ranked = sorted(cells, key=lambda cell: cell.remaining_notional, reverse=True)[:topk]
    top_hits = sum(1 for cell in ranked if id(cell) in hit_cells)
    topk_precision = top_hits / len(ranked) if ranked else None
    topk_recall = None
    if ranked and prints_notional > 0:
        top_captured = 0.0
        for item in rows:
            side = SIDE_LONG_LIQ if item.liquidated_side == "long" else SIDE_SHORT_LIQ
            if any(cell.side == side and cell.contains(item.price) for cell in ranked):
                top_captured += item.notional_usdt
        topk_recall = top_captured / prints_notional

    brier = None
    if cells:
        peak = max(cell.remaining_notional for cell in cells)
        if peak > 0:
            # Declared intensity mapping (unverified initial): a cell's predicted probability of
            # carrying at least one print is its share of the largest cell. It is a RANKING made
            # comparable, not a calibrated probability, and the Brier score reads accordingly.
            brier = math.fsum(
                (cell.remaining_notional / peak - (1.0 if id(cell) in hit_cells else 0.0)) ** 2
                for cell in cells
            ) / len(cells)

    return LiquidationEstimateEvaluation(
        estimate_digest=estimate.estimate_digest,
        symbol=estimate.symbol,
        decision_at=estimate.decision_at,
        horizon_seconds=horizon_seconds,
        evaluated_at=moment,
        prints_observed=len(rows),
        prints_notional=prints_notional,
        captured_notional=captured,
        capture_ratio=(captured / prints_notional) if prints_notional > 0 else None,
        topk=topk,
        topk_precision=topk_precision,
        topk_recall=topk_recall,
        price_err_atr_median=_median(errors),
        brier=brier,
        cells_scored=len(cells),
        sampling_saturation=(
            len(rows) / (horizon_seconds * FORCE_ORDER_MAX_PRINTS_PER_SECOND)
            if horizon_seconds > 0 else None
        ),
    )


__all__ = [
    "ALT_LEVERAGE_PRIOR",
    "CELL_STATUS_CONSUMED",
    "CELL_STATUS_OPEN",
    "DEFAULT_EVALUATION_HORIZONS_SECONDS",
    "DEFAULT_EVALUATION_TOPK",
    "DEFAULT_LIQUIDATION_ESTIMATE_POLICY",
    "DirectionPriorBar",
    "ESTIMATE_STATUS_ESTIMATED",
    "ESTIMATE_STATUS_REFUSED",
    "FORCE_ORDER_DENOMINATOR_BASIS",
    "LIQUIDATION_ESTIMATE_EVIDENCE_KIND",
    "LIQUIDATION_ESTIMATE_METRIC",
    "LIQUIDATION_ESTIMATE_POLICY_VERSION",
    "LIQUIDATION_ESTIMATE_PROVIDER",
    "LIQUIDATION_ESTIMATE_UNIT",
    "LeverageBucket",
    "LeveragePrior",
    "LiquidationCell",
    "LiquidationEstimate",
    "LiquidationEstimateEvaluation",
    "LiquidationEstimatePolicy",
    "MAJOR_LEVERAGE_PRIOR",
    "MaintenanceBracketTable",
    "MaintenanceBracketTier",
    "SIDE_LONG_LIQ",
    "SIDE_SHORT_LIQ",
    "apply_decay_and_consumption",
    "decay_factor",
    "direction_prior_bars",
    "estimate_definition_payload",
    "estimate_liquidation_distribution",
    "evaluate_liquidation_estimate",
    "leverage_prior_for",
    "long_probabilities",
    "policy_for",
    "projected_liquidation_price_bracketed",
]
