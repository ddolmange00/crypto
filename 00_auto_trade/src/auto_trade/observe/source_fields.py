"""Transport-free source/field-name constants — the 01 API surface weapons may import.

Split out of ``observe/sources/binance_rest.py`` (2026-08-01): weapon manifests need the
SOURCE_NAME / field-name strings to declare ``StrategyFieldRequirement``s, but importing them
from the transport module put a network-capable module on the 02/03 import graph — exactly
what the 01 Goal contract ("02/03이 본 층 API만 읽음, 직접 REST 우회 0") forbids and what the
arch test ``tests/auto_trade/strategy/test_architecture.py::
test_levels_strategy_weapons_never_import_observe_transport`` now locks. The transport module
re-imports these names, so every existing producer-side reference stays byte-identical.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

SOURCE_NAME = "binance_usdm_public_rest"

# Producer -> snapshot naming has one intentional reconciliation: Binance names the
# premium-index value ``mark_price`` while every V3 consumer reads ``mark``.
PRODUCER_MARK_FIELD = "mark_price"
MARK_FIELD = "mark"

CORE_FIELD_NAMES = (
    "mark_price",
    "funding_rate",
    "long_short_ratio",
    "taker_buy_sell_ratio",
    "open_interest",
)
# Additive positioning fields (not part of the CORE contract): the top-trader
# ("smart money") ratio and the derived crowd<->smart-money divergence pair.
TOP_LONG_SHORT_RATIO_FIELD = "top_long_short_ratio"
CROWD_TOP_DIVERGENCE_FIELD = "crowd_top_divergence"
CROWD_TOP_DIVERGENCE_Z_FIELD = "crowd_top_divergence_z"
# Unit-matched divergence pair (D-3, 2026-09-05). The pair above compares the global
# ACCOUNT ratio (globalLongShortAccountRatio — how many accounts are long) against the
# top-trader POSITION ratio (topLongShortPositionRatio — how much notional is long), so
# its logarithm mixes two different units. Binance also publishes the top-trader ACCOUNT
# ratio (topLongShortAccountRatio), which is the same unit as the crowd leg; this pair is
# ln(crowd account ratio / top account ratio). Both pairs are produced: the original one
# keeps its consumers (weapons/RF3) and its rolling z baseline continuous, and this one is
# the unit-coherent reading beside it.
CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD = "crowd_top_account_divergence"
CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD = "crowd_top_account_divergence_z"
# basis 축(2026-08-02): premiumIndex 응답의 현물 지수가 — CORE 계약 밖 additive 필드
# (요건 미선언 = 부재/실패가 어떤 게이트도 흔들지 않는다). basis = (mark-index)/index.
INDEX_PRICE_FIELD = "index_price"


@dataclass(frozen=True)
class SourceFieldFreshnessPolicy:
    """One produced scalar's freshness ownership and hard age ceilings.

    ``coherent_required`` is deliberately true for exactly one field: the universal
    mark anchor.  Every other field is consumer-owned and therefore must never pull
    the snapshot watermark backwards.  Its ceiling still lives here so non-strategy
    consumers (notably the rolling flow reader) cannot silently re-time an old but
    producer-VALID value to the current scan tick.

    ``scan_cadence_multiplier`` is used only by mark.  The effective mark ceiling is
    ``min(scan cadence * multiplier, max_event_age_seconds)``; the latter is the
    policy cap, so slowing the scheduler can never make arbitrarily old prices valid.
    """

    producer_name: str
    snapshot_name: str
    freshness_owner: str
    max_event_age_seconds: float
    max_receive_age_seconds: float
    coherent_required: bool = False
    scan_cadence_multiplier: Optional[float] = None

    def __post_init__(self) -> None:
        if not self.producer_name or not self.snapshot_name:
            raise ValueError("source-field policy names must be non-empty")
        if self.freshness_owner not in {"universal", "consumer"}:
            raise ValueError("freshness_owner must be universal or consumer")
        for name in ("max_event_age_seconds", "max_receive_age_seconds"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} must be finite and positive")
        if self.scan_cadence_multiplier is not None and (
            not math.isfinite(self.scan_cadence_multiplier)
            or self.scan_cadence_multiplier <= 0.0
        ):
            raise ValueError("scan_cadence_multiplier must be finite and positive")


# These are every scalar field BinancePublicRestSource can produce for the coherent
# snapshot plane (including the additive top-ratio method even though capture currently
# consumes it only through the derived divergence pair).  Adding a producer without a
# policy must fail the registry-completeness test instead of becoming freshness-implicit.
PRODUCED_SOURCE_FIELD_NAMES: Tuple[str, ...] = (
    *CORE_FIELD_NAMES,
    TOP_LONG_SHORT_RATIO_FIELD,
    CROWD_TOP_DIVERGENCE_FIELD,
    CROWD_TOP_DIVERGENCE_Z_FIELD,
    CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
    CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
    INDEX_PRICE_FIELD,
)

_FIELD_POLICIES = (
    SourceFieldFreshnessPolicy(
        producer_name=PRODUCER_MARK_FIELD,
        snapshot_name=MARK_FIELD,
        freshness_owner="universal",
        max_event_age_seconds=90.0,
        max_receive_age_seconds=90.0,
        coherent_required=True,
        scan_cadence_multiplier=3.0,
    ),
    SourceFieldFreshnessPolicy("funding_rate", "funding_rate", "consumer", 180.0, 180.0),
    SourceFieldFreshnessPolicy("index_price", "index_price", "consumer", 180.0, 180.0),
    SourceFieldFreshnessPolicy("open_interest", "open_interest", "consumer", 180.0, 180.0),
    # /futures/data 5m buckets: LSR/top/divergence can legitimately age through
    # ~596s and taker through ~896s; the extra 60s is the existing transfer margin.
    SourceFieldFreshnessPolicy("long_short_ratio", "long_short_ratio", "consumer", 660.0, 180.0),
    SourceFieldFreshnessPolicy(
        TOP_LONG_SHORT_RATIO_FIELD, TOP_LONG_SHORT_RATIO_FIELD, "consumer", 660.0, 180.0
    ),
    SourceFieldFreshnessPolicy(
        CROWD_TOP_DIVERGENCE_FIELD,
        CROWD_TOP_DIVERGENCE_FIELD,
        "consumer",
        660.0,
        180.0,
    ),
    SourceFieldFreshnessPolicy(
        CROWD_TOP_DIVERGENCE_Z_FIELD,
        CROWD_TOP_DIVERGENCE_Z_FIELD,
        "consumer",
        660.0,
        180.0,
    ),
    # The unit-matched pair rides the SAME two /futures/data 5m buckets (crowd account +
    # top account), so it inherits the identical ceilings — a different number here would
    # make one of two readings of the same instant expire before the other.
    SourceFieldFreshnessPolicy(
        CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD,
        "consumer",
        660.0,
        180.0,
    ),
    SourceFieldFreshnessPolicy(
        CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
        CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD,
        "consumer",
        660.0,
        180.0,
    ),
    SourceFieldFreshnessPolicy(
        "taker_buy_sell_ratio", "taker_buy_sell_ratio", "consumer", 960.0, 180.0
    ),
)

SOURCE_FIELD_POLICIES: Mapping[str, SourceFieldFreshnessPolicy] = MappingProxyType(
    {policy.snapshot_name: policy for policy in _FIELD_POLICIES}
)
PRODUCER_TO_SNAPSHOT_FIELD: Mapping[str, str] = MappingProxyType(
    {policy.producer_name: policy.snapshot_name for policy in _FIELD_POLICIES}
)


def field_freshness_policy(snapshot_name: str) -> SourceFieldFreshnessPolicy:
    """Return the declared policy for a canonical snapshot field; unknown is an error."""

    try:
        return SOURCE_FIELD_POLICIES[snapshot_name]
    except KeyError as exc:
        raise KeyError(f"no freshness policy registered for field: {snapshot_name}") from exc


def mark_max_age_for_scan_cadence(scan_interval_seconds: float) -> float:
    """Effective mark age = cadence-derived allowance bounded by the policy ceiling."""

    if (
        isinstance(scan_interval_seconds, bool)
        or not isinstance(scan_interval_seconds, (int, float))
        or not math.isfinite(scan_interval_seconds)
        or scan_interval_seconds <= 0.0
    ):
        raise ValueError("scan_interval_seconds must be finite and positive")
    policy = field_freshness_policy(MARK_FIELD)
    multiplier = policy.scan_cadence_multiplier
    if multiplier is None:  # construction invariant; kept explicit for a truthful failure.
        raise RuntimeError("mark policy is missing scan_cadence_multiplier")
    return min(float(scan_interval_seconds) * multiplier, policy.max_event_age_seconds)


if {policy.producer_name for policy in _FIELD_POLICIES} != set(PRODUCED_SOURCE_FIELD_NAMES):
    raise RuntimeError("source-field freshness registry does not own every produced field")
if tuple(policy.snapshot_name for policy in _FIELD_POLICIES if policy.coherent_required) != (
    MARK_FIELD,
):
    raise RuntimeError("mark must be the only universal coherent field")

__all__ = [
    "CORE_FIELD_NAMES",
    "MARK_FIELD",
    "PRODUCED_SOURCE_FIELD_NAMES",
    "PRODUCER_MARK_FIELD",
    "PRODUCER_TO_SNAPSHOT_FIELD",
    "SOURCE_FIELD_POLICIES",
    "SourceFieldFreshnessPolicy",
    "INDEX_PRICE_FIELD",
    "CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD",
    "CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD",
    "CROWD_TOP_DIVERGENCE_FIELD",
    "CROWD_TOP_DIVERGENCE_Z_FIELD",
    "SOURCE_NAME",
    "TOP_LONG_SHORT_RATIO_FIELD",
    "field_freshness_policy",
    "mark_max_age_for_scan_cadence",
]
