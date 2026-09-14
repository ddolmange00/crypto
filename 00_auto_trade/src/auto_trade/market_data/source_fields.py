"""Transport-free source/field-name constants — the 01 API surface weapons may import.

Split out of ``observe/sources/binance_rest.py`` (2026-08-01): weapon manifests need the
SOURCE_NAME / field-name strings to declare ``StrategyFieldRequirement``s, but importing them
from the transport module put a network-capable module on the 02/03 import graph — exactly
what the 01 Goal contract ("02/03이 본 층 API만 읽음, 직접 REST 우회 0") forbids and what the
arch test ``tests/auto_trade/strategies/test_architecture.py::
test_levels_strategy_weapons_never_import_observe_transport`` now locks. The transport module
re-imports these names, so every existing producer-side reference stays byte-identical.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

SOURCE_NAME = "binance_usdm_public_rest"
#: Provenance stamped on every field the PUBLIC STREAM plane produces
#: (``observe/sources/binance_streams.py``). Distinct from :data:`SOURCE_NAME` (the REST producer)
#: so a snapshot field's ORIGIN — "which transport actually carried this mark" — is readable after
#: the fact. Defined HERE (a leaf module) so the manage layer can name it without importing the
#: network-capable stream module (the same reason this file exists at all — see the docstring).
STREAM_SOURCE_NAME = "binance_usdm_public_ws"
#: Provenance of a ``mark`` field the live decision frame (``observe/live_frame``) re-anchored on the
#: stream plane's bookTicker QUOTE MID. Distinct from :data:`STREAM_SOURCE_NAME` on purpose: that
#: label means "a genuine premiumIndex mark carried by the stream", this one means "a quote mid
#: standing in for the mark" — the overlay must never treat its own output as a streamed mark
#: (and must never replace a genuine streamed mark with a mid), so the two are told apart by source.
STREAM_QUOTE_MID_SOURCE_NAME = "binance_usdm_public_ws:quote_mid"
SPOT_STREAM_SOURCE_NAME = "binance_spot_public_ws"
#: Definition labels for "which price did this consumer actually judge on". The two are NOT the
#: same number and must never be silently swapped (§3-O② 조용한 대체 금지):
#:   * ``snapshot_mark`` — the venue's premiumIndex MARK, an INDEX-anchored fair price. This is the
#:     field the coherent 45s scan snapshot carries (:data:`MARK_FIELD`).
#:   * ``quote_mid``     — the midpoint of the last top-of-book QUOTE. A TRADEABLE coordinate off the
#:     same book ``execute/shadow`` walks, and on this host the only one the stream plane can serve
#:     at sub-second age (the mark stream delivers nothing here — ``binance_streams`` docstring).
#: They differ by the basis (mark - mid), which is small for a liquid perp but is NOT zero, so any
#: consumer that substitutes one for the other records the label it used
#: (``manage/ports.ManageFrame.mark_basis``). Leaf-defined for the same import-graph reason as
#: :data:`STREAM_SOURCE_NAME`; the stream module re-exports them.
SNAPSHOT_MARK_BASIS = "snapshot_mark"
QUOTE_MID_BASIS = "quote_mid"

#: Live decision frame identity (``observe/live_frame``). A scan frame re-anchored on the stream
#: quote carries ``~live:<quote event ms>`` INSIDE its id; the manage lane further wraps the whole
#: thing as ``manage:<scan frame>~live:<ms>:<position_id>``. Every consumer that must think in SCAN
#: OBSERVATION WINDOWS (the ADD-permission latch, the stop-no-effect census, the lifecycle-prior
#: restore in ``infra/decision_journal``) strips exactly that segment and nothing else — splitting
#: on the marker would swallow the ``:<position_id>`` suffix on live frames only and make a live and
#: a non-live tick of ONE window disagree about their identity (2026-09-05 safety REFUTE S1-1).
#: Leaf-defined so ``infra``/``manage`` can name it without importing the observation modules.
LIVE_FRAME_MARKER = "~live:"
_LIVE_FRAME_SEGMENT = re.compile(r"~live:\d+")


def base_frame_id(frame_id: str) -> str:
    """``frame_id`` with any ``~live:<ms>`` segment removed — the SCAN observation window's id.

    Idempotent on a base id, and position-suffix preserving on the manage lane's composite id.
    """
    return _LIVE_FRAME_SEGMENT.sub("", frame_id)


def is_live_frame(frame_id: str) -> bool:
    """True when ``frame_id`` names a quote-anchored derived frame (its ``mark`` is a quote mid)."""
    return _LIVE_FRAME_SEGMENT.search(frame_id) is not None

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
class SourceCapability:
    """Static source identity and authority for one observation capability."""

    field_name: str
    source: str
    market: str
    transport: str
    authority: str
    reception_semantics: str
    coverage: str
    calculation_version: str = "raw_v1"
    producer_status: str = "wired"

    def __post_init__(self) -> None:
        for name in (
            "field_name",
            "source",
            "market",
            "transport",
            "authority",
            "reception_semantics",
            "coverage",
            "calculation_version",
            "producer_status",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must be non-empty")


_SOURCE_CAPABILITIES = (
    SourceCapability("kline", SOURCE_NAME, "usdm_futures", "rest", "authoritative", "request_response", "closed_bars"),
    SourceCapability("mark_price", SOURCE_NAME, "usdm_futures", "rest", "authoritative", "request_response", "point"),
    SourceCapability("aggregate_trade", SOURCE_NAME, "usdm_futures", "rest", "authoritative", "request_response", "trade_id_range"),
    SourceCapability("kline_crosscheck", STREAM_SOURCE_NAME, "usdm_futures", "websocket", "crosscheck_only", "expected_cadence", "closed_bars"),
    SourceCapability("mark_price_crosscheck", STREAM_SOURCE_NAME, "usdm_futures", "websocket", "crosscheck_only", "expected_cadence", "point"),
    SourceCapability("aggregate_trade_crosscheck", STREAM_SOURCE_NAME, "usdm_futures", "websocket", "crosscheck_only", "expected_cadence", "trade_id_range", producer_status="not_wired"),
    SourceCapability("spot_aggregate_trade", SPOT_STREAM_SOURCE_NAME, "spot", "websocket", "spot_only", "expected_cadence", "trade_id_range", producer_status="not_wired"),
    SourceCapability("book_ticker", STREAM_SOURCE_NAME, "usdm_futures", "websocket", "authoritative_when_fresh", "expected_cadence", "top_of_book"),
    SourceCapability("depth_partial", SOURCE_NAME, "usdm_futures", "rest", "snapshot", "request_response", "partial_depth5_or_limit"),
    SourceCapability("depth_incremental", STREAM_SOURCE_NAME, "usdm_futures", "websocket", "authoritative_when_synced", "expected_cadence", "sequence_contiguous_local_book"),
    SourceCapability("force_order", STREAM_SOURCE_NAME, "usdm_futures", "websocket", "authoritative", "event_driven", "closed_minute"),
)

SOURCE_CAPABILITIES: Mapping[str, SourceCapability] = MappingProxyType(
    {capability.field_name: capability for capability in _SOURCE_CAPABILITIES}
)


def source_capability(field_name: str) -> SourceCapability:
    try:
        return SOURCE_CAPABILITIES[field_name]
    except KeyError as exc:
        raise KeyError(f"no source capability registered for field: {field_name}") from exc


def validate_source_identity(field_name: str, *, source: str, market: str) -> None:
    """Reject source/market substitution (notably spot trades posing as futures trades)."""

    capability = source_capability(field_name)
    if source != capability.source or market != capability.market:
        raise ValueError(
            f"source identity mismatch for {field_name}: "
            f"expected {capability.source}/{capability.market}, got {source}/{market}"
        )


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
    "LIVE_FRAME_MARKER",
    "MARK_FIELD",
    "QUOTE_MID_BASIS",
    "SNAPSHOT_MARK_BASIS",
    "STREAM_QUOTE_MID_SOURCE_NAME",
    "SPOT_STREAM_SOURCE_NAME",
    "STREAM_SOURCE_NAME",
    "base_frame_id",
    "is_live_frame",
    "PRODUCED_SOURCE_FIELD_NAMES",
    "PRODUCER_MARK_FIELD",
    "PRODUCER_TO_SNAPSHOT_FIELD",
    "SOURCE_FIELD_POLICIES",
    "SourceFieldFreshnessPolicy",
    "SourceCapability",
    "SOURCE_CAPABILITIES",
    "INDEX_PRICE_FIELD",
    "CROWD_TOP_ACCOUNT_DIVERGENCE_FIELD",
    "CROWD_TOP_ACCOUNT_DIVERGENCE_Z_FIELD",
    "CROWD_TOP_DIVERGENCE_FIELD",
    "CROWD_TOP_DIVERGENCE_Z_FIELD",
    "SOURCE_NAME",
    "TOP_LONG_SHORT_RATIO_FIELD",
    "field_freshness_policy",
    "mark_max_age_for_scan_cadence",
    "source_capability",
    "validate_source_identity",
]
