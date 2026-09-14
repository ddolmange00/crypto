"""Immutable leaf models for normalized market facts."""

from __future__ import annotations

import math
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Context, Decimal, InvalidOperation, localcontext
from enum import Enum
from types import MappingProxyType
from typing import Iterable, Mapping, Optional, Tuple

from auto_trade.market_data.health import (
    FUTURE_SKEW_TOLERANCE_SECONDS,
    DataHealth,
    DataHealthState,
)
from auto_trade.market_data.quality import Observed, ReceptionStatus
from auto_trade.market_data.source_fields import STREAM_SOURCE_NAME, validate_source_identity

#: 빗각이 **정책 시간 지평**으로 옮겨간 판(U9-b2). v2 는 전 TF 공통 14봉 인덱스축 OLS 였고
#: v3 는 ``observe/horizons`` 의 TF 별 S/M/L 초 선언 + 실제 timestamp 축 회귀다 — 같은 필드명이
#: 다른 창을 뜻하므로 버전을 올린다(구 판 값과 섞여 풀링되면 그 자체가 오염이다).
TREND_FACT_VERSION = "trend_policy_horizon_v3"
BAR_FLOW_FACT_VERSION = "bar_flow_prior_baseline_v1"
RANGE_VOL_FACT_VERSION = "range_vol_prior_baseline_v1"
KINETICS_FACT_VERSION = "kinetics_time_horizon_v1"
DERIVED_FACT_CUTOFF_LATEST = "include_latest_closed"


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _finite_non_negative(value: float, name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


@dataclass(frozen=True)
class SourceMetricIdentity:
    """A metric definition, independent of observation, revision and delivery."""

    provider: str
    metric: str
    asset: str
    chain: Optional[str]
    venue: Optional[str]
    population: str
    population_version: str
    period: str
    query_definition_digest: str
    unit: str
    method_version: str

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if name in {"chain", "venue"} and value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonempty metric identity")

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(
            asdict(self), sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode()).hexdigest()


@dataclass(frozen=True)
class SourceAvailability:
    """Causal metadata for one delivery; freshness is evaluated at decision time.

    Vendor revision order must be proven by the adapter. Delivery order is never
    substituted for it. ``available_at`` is sealed by the durable store after
    the raw capture commits, not backdated to the measurement timestamp.
    """

    identity: SourceMetricIdentity
    observation_key: str
    evidence_kind: str
    measurement_start: Optional[datetime]
    measurement_end: Optional[datetime]
    model_issued_at: Optional[datetime]
    forecast_target_start: Optional[datetime]
    forecast_target_end: Optional[datetime]
    computed_at: Optional[datetime]
    published_at: Optional[datetime]
    received_at: datetime
    available_at: datetime
    revision_id: str
    supersedes_revision_id: Optional[str]
    revision_order: Optional[int]
    receipt_id: str
    raw_digest: str
    status: str
    coverage_basis: str
    coverage_domain_digest: str
    coverage_numerator: Optional[int]
    coverage_denominator: Optional[int]
    exhaustive: bool
    proxy_definition_digest: Optional[str]
    computation_admissibility: str
    admissibility_reason: str
    # Explicit knowledge expiry; a successful poll must not renew old market data.
    expires_at: Optional[datetime] = None
    historical_visibility: str = "received_only"

    def __post_init__(self) -> None:
        if not isinstance(self.identity, SourceMetricIdentity):
            raise ValueError("identity must be SourceMetricIdentity")
        for name in ("observation_key", "revision_id", "receipt_id", "raw_digest",
                     "coverage_basis", "coverage_domain_digest", "admissibility_reason"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be nonempty")
        # ``estimate`` (U5) is THIS runtime's own assumption-conditional output — a surface built
        # from declared, unverified priors (leverage mix, maintenance bracket, direction prior).
        # It is deliberately a SEPARATE kind from ``model``, which names a VENDOR's published
        # model output (CoinGlass heatmap): collapsing the two would let a reader — or a chart
        # legend — read our own priors as somebody else's published model, which is the exact
        # confusion the whole estimate plane exists to prevent.
        if self.evidence_kind not in {"observation", "proxy", "model", "estimate"}:
            raise ValueError("unknown evidence_kind")
        if self.status not in {"current", "stale", "missing", "unsupported", "auth_required",
                               "rate_limited", "invalid", "error"}:
            raise ValueError("unknown source status")
        if self.computation_admissibility not in {"usable", "partial", "unusable", "unknown"}:
            raise ValueError("unknown computation admissibility")
        if self.historical_visibility not in {"received_only", "recorded_publication", "pit_archive"}:
            raise ValueError("unknown historical visibility")
        for name in ("measurement_start", "measurement_end", "model_issued_at",
                     "forecast_target_start", "forecast_target_end", "computed_at",
                     "published_at", "received_at", "available_at", "expires_at"):
            value = getattr(self, name)
            if value is not None:
                _aware(value, name)
        if self.available_at < self.received_at:
            raise ValueError("availability precedes receipt")
        for start, end in ((self.measurement_start, self.measurement_end),
                           (self.forecast_target_start, self.forecast_target_end)):
            if start is not None and end is not None and start > end:
                raise ValueError("measurement/forecast window is reversed")
        if self.evidence_kind != "model" and (
            self.forecast_target_start is not None or self.forecast_target_end is not None
        ):
            raise ValueError("only models may carry a forecast target")
        if self.evidence_kind == "proxy" and not self.proxy_definition_digest:
            raise ValueError("proxy requires its calculation definition")
        if self.supersedes_revision_id == self.revision_id:
            raise ValueError("revision cannot supersede itself")
        if self.revision_order is not None and (
            type(self.revision_order) is not int or self.revision_order < 0
        ):
            raise ValueError("revision_order must be a proven nonnegative integer")
        if type(self.exhaustive) is not bool:
            raise ValueError("exhaustive must be boolean")
        for name in ("coverage_numerator", "coverage_denominator"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{name} must be a nonnegative count or unknown")
        if (self.coverage_numerator is not None and self.coverage_denominator is not None
                and self.coverage_numerator > self.coverage_denominator):
            raise ValueError("coverage numerator exceeds denominator")

    def status_at(self, decision_at: datetime) -> str:
        _aware(decision_at, "decision_at")
        if self.available_at > decision_at:
            return "missing"
        if self.status == "current" and self.expires_at is not None and decision_at >= self.expires_at:
            return "stale"
        return self.status


def eligible_for_decision(observation: SourceAvailability, decision_at: datetime) -> bool:
    """Strict knowledge/input cutoff; future model targets are not observations.

    Partial coverage remains displayable but cannot silently enter a computation
    that needs a complete window. A caller may explicitly compute a separately
    defined partial metric and give that metric its own identity/admissibility.
    """
    _aware(decision_at, "decision_at")
    if observation.status_at(decision_at) != "current":
        return False
    if observation.computation_admissibility != "usable":
        return False
    for value in (observation.measurement_start, observation.measurement_end,
                  observation.computed_at, observation.published_at,
                  observation.model_issued_at, observation.received_at):
        if value is not None and value > decision_at:
            return False
    if observation.evidence_kind == "model" and observation.model_issued_at is None:
        return False
    if observation.evidence_kind == "estimate":
        # Hard floor, not a policy dial: an assumption-conditional surface this runtime built
        # from its OWN unverified priors never enters a decision. Promoting one is a deliberate
        # slice (calibrate the priors, then delete this line), never a producer-side flag flip.
        return False
    return True


@dataclass(frozen=True)
class MarketEvidenceItem:
    ref_id: str
    group: str
    timeframe: str
    role: str
    strength: Optional[float]
    raw_digest: str
    available_at: datetime
    expires_at: datetime
    reason: str
    structural_direction: Optional[str] = None

    def __post_init__(self) -> None:
        for name in ("ref_id", "group", "timeframe", "role", "raw_digest", "reason"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        _aware(self.available_at, "available_at")
        _aware(self.expires_at, "expires_at")
        if self.structural_direction not in {None, "up", "down"}:
            raise ValueError("unknown evidence structural direction")
        if self.strength is not None and (
            not math.isfinite(self.strength) or not -1 <= self.strength <= 1
        ):
            raise ValueError("evidence strength must be finite in [-1,1] or unknown")


@dataclass(frozen=True)
class MarketEvidenceState:
    symbol: str
    as_of: datetime
    horizon: str
    trend_strength: Optional[float]
    reversal_pressure: Optional[float]
    regime: str
    evidence_refs: Tuple[str, ...]
    counter_evidence_refs: Tuple[str, ...]
    unavailable_refs: Tuple[str, ...]
    previous_state_digest: Optional[str]
    policy_version: str
    transition_reason: str
    items: Tuple[MarketEvidenceItem, ...] = ()
    overlays: Tuple[str, ...] = ()
    source_provenance: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _aware(self.as_of, "as_of")
        for name in ("trend_strength", "reversal_pressure"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or not -1 <= value <= 1):
                raise ValueError(f"{name} must be finite in [-1,1] or unknown")
        if any(item.available_at > self.as_of for item in self.items):
            raise ValueError("market evidence cannot contain future knowledge")
        for name in ("evidence_refs", "counter_evidence_refs", "unavailable_refs", "overlays", "source_provenance"):
            values = tuple(getattr(self, name))
            if len(set(values)) != len(values):
                raise ValueError(f"{name} must not repeat evidence")
            object.__setattr__(self, name, values)
        object.__setattr__(self, "items", tuple(self.items))

    def payload(self) -> dict:
        result = asdict(self)
        result["as_of"] = self.as_of.astimezone(timezone.utc).isoformat()
        result["items"] = [dict(asdict(item), available_at=item.available_at.astimezone(timezone.utc).isoformat(),
                                 expires_at=item.expires_at.astimezone(timezone.utc).isoformat()) for item in self.items]
        return result

    @property
    def digest(self) -> str:
        # Polling time and ancestry describe an event, not a new piece of evidence.
        result = self.payload()
        for key in ("as_of", "previous_state_digest", "transition_reason"):
            result.pop(key)
        for item in result["items"]:
            item.pop("available_at")  # delivery clock is preserved in payload, not a new fact
        return hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":"),
                                         allow_nan=False).encode()).hexdigest()

    @classmethod
    def from_payload(cls, payload: Mapping) -> "MarketEvidenceState":
        values = dict(payload)
        values["as_of"] = datetime.fromisoformat(values["as_of"])
        values["items"] = tuple(MarketEvidenceItem(
            **dict(item, available_at=datetime.fromisoformat(item["available_at"]),
                   expires_at=datetime.fromisoformat(item["expires_at"]))
        ) for item in values.get("items", ()))
        return cls(**values)


class Timeframe(str, Enum):
    M1 = "1m"
    M3 = "3m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"
    W1 = "1w"
    MO1 = "1M"


_TIMEFRAME_SECONDS = {
    Timeframe.M1: 60,
    Timeframe.M3: 180,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.M30: 1800,
    Timeframe.H1: 3600,
    Timeframe.H4: 14400,
    Timeframe.D1: 86400,
    Timeframe.W1: 604800,
}
#: 역방향 조회 — **같은 표에서 파생**한다(두 번째 표를 적는 순간 그것이 이원화다).
_SECONDS_TO_TIMEFRAME = {seconds: tf for tf, seconds in _TIMEFRAME_SECONDS.items()}


def timeframe_seconds(timeframe: Timeframe) -> int:
    """Cadence length of a closed bar, in seconds (SSOT for close_time derivation).

    Shares the ``_TIMEFRAME_SECONDS`` map that ``candle_cadence_errors`` grades
    against, so a converter that stamps ``close_time = open_time + interval`` and the
    cadence validator can never disagree. Timeframes without a fixed cadence length
    (e.g. calendar month ``MO1``) raise — a fixed close_time cannot be derived, so
    fail closed rather than guess.
    """
    seconds = _TIMEFRAME_SECONDS.get(timeframe)
    if seconds is None:
        raise ValueError(f"timeframe has no fixed cadence length: {timeframe.value}")
    return seconds


def timeframe_of(candles: Iterable["CandleBar"]) -> Optional[Timeframe]:
    """봉 자체가 말하는 TF(``close_time - open_time``), 또는 판정 불가면 ``None``.

    시간 지평 정책(``observe/horizons``)은 봉 수를 TF 로 나눠 파생하므로, TF 를 인자로 받지 못한
    소비자도 **창을 보고** 자기 지평을 알 수 있어야 한다. 같은 ``_TIMEFRAME_SECONDS`` 표를 쓰므로
    :func:`timeframe_seconds` 와 왕복이 정확하고(이원화 없음), 고정 cadence 가 없는 TF(MO1 등)는
    표에 없어 자연히 ``None`` 이다. 창이 비었거나 cadence 가 섞였으면 ``None`` — 섞인 창에 하나의
    TF 를 붙이는 것은 지어내기다(0-A).
    """
    spans = {
        int((candle.close_time - candle.open_time).total_seconds()) for candle in candles
    }
    if len(spans) != 1:
        return None
    return _SECONDS_TO_TIMEFRAME.get(spans.pop())


class MarketRegime(str, Enum):
    TREND = "trend"
    RANGE = "range"
    TRANSITION = "transition"
    UNKNOWN = "unknown"


class MarketOverlay(str, Enum):
    VOL_SHOCK = "vol_shock"
    LIQUIDITY_DROUGHT = "liquidity_drought"
    LIQUIDATION_CASCADE = "liquidation_cascade"
    DERIVATIVE_DISLOCATION = "derivative_dislocation"
    CONTAGION = "contagion"
    EVENT_WINDOW = "event_window"
    DATA_DEGRADED = "data_degraded"
    EXCHANGE_DEGRADED = "exchange_degraded"


# ── Overlay gating policy SSOT (대표님 2026-07-21: "섀도우 모드고 보수적으로 갈 필요가 없다") ──
#
# An overlay listed here is DEMOTED from "gate" to "record": it is still detected, still carried on
# the snapshot, and still stamped onto every scenario it was active for
# (``ScenarioCandidate.market_overlays``) — but it can no longer make a detector abstain (03) or a
# materialization DEFER (04).
#
# Why VOL_SHOCK. observe/conditions.py:101-103 derives it as a ROLLING PERCENTILE of ATR%/price over
# the trailing ``_VOL_LOOKBACK`` (=100) bars — a purely RELATIVE rank with no absolute volatility
# anchor, so a fixed fraction of all bars is "shock" by construction (measured duty cycle 20~24%,
# with 4 of 6 symbols sitting near the MEDIAN of their own 986-bar distribution while flagged). Its
# V2 ancestor (``trade/observe/analysis/vol_state.py``, purged in 5dbc104) fed the same thresholds
# into SL/TP geometry MULTIPLIERS — a soft dial. V3 repurposed them as a BINARY veto, which is what
# turned a median-volatility bar into a scenario blackout: ``defer:market_state_unsupported`` was
# the sole reason scenarios stopped accumulating, and the net-R needed to decide which weapon is
# actually unprofitable under VOL_SHOCK cannot be collected while VOL_SHOCK blocks collection. This
# demotion breaks that circular dependency; the recorded stamp is what makes the answer derivable.
#
# Why EVENT_WINDOW (P2-O6, 2026-07-26). The scheduled-macro window (FOMC/CPI/NFP) became a REAL
# published fact in this slice (``observe/event_window.py``), and the doctrine for it — settled
# 2026-07-15 and encoded in ``risk/event_window_policy.py`` — is "발표 당일에만, 차단이 아니라
# 사이즈 축소": it is a SIZE dial (×0.5 on the notional policy), never an entry veto. Every weapon
# blanket-declares EVENT_WINDOW in its blocked set (a declaration written while the overlay could
# never fire), so activating the fact WITHOUT this demotion would silence the whole arsenal for
# ~4-7 hours around each release — turning a size dial into a blackout, which is exactly the
# VOL_SHOCK mistake above. Demoted = the window is recorded on the snapshot and the scenario and
# priced by 06 sizing, while the firing surface is unchanged.
#
# NOT demoted: DERIVATIVE_DISLOCATION (an ABSOLUTE |funding| >= 0.003 threshold — a real, rare,
# unambiguous state) and the remaining unimplemented overlays
# (``conditions._UNIMPLEMENTED_OVERLAYS``), which stay fail-closed for whenever their feeds get built.
#
# REVERSAL POINT: this frozenset is the single switch. Emptying it restores the pre-2026-07-21
# blocking behaviour at BOTH layers at once (no env toggle — 방식 개편은 코드 상수 SSOT로).
OBSERVE_ONLY_OVERLAYS: frozenset["MarketOverlay"] = frozenset(
    {MarketOverlay.VOL_SHOCK, MarketOverlay.EVENT_WINDOW}
)


def gating_overlays(
    active: Iterable["MarketOverlay"],
    blocked: Iterable["MarketOverlay"],
) -> frozenset["MarketOverlay"]:
    """The active overlays that actually gate a decision, after the observe-only demotion.

    Single funnel for every overlay veto in the system (03 detectors, 04 materializer, C-family
    common gates). Routing all of them through one function is what makes ``OBSERVE_ONLY_OVERLAYS``
    a true SSOT: a demotion cannot be honoured at one layer and silently ignored at another, which
    is exactly the drift that made blueprint-level ``allowed_overlays`` declarations a no-op for the
    weapons whose detector had already abstained.

    There is deliberately NO per-caller opt-out parameter: a demotion-override channel with zero
    declared consumers would be a new BLOCKING capability nobody asked for (P2-O6 review, 2026-07-26).
    If a weapon ever needs to stand down inside a demoted overlay rather than merely size smaller,
    that is its own designed slice — contract and evidence first, then the mechanism.
    """
    return (frozenset(active) & frozenset(blocked)) - OBSERVE_ONLY_OVERLAYS


FORCE_ORDER_PROXY_CAP_USDT = 50_000_000.0
FORCE_ORDER_SNAPSHOT_LIMIT = 128
FORCE_ORDER_RAW_LIMIT = 16_384  # Unicode characters, not UTF-8 bytes; bounded even for non-ASCII bodies
_FORCE_ORDER_V4_FIELDS = (
    "snapshots", "uncapped_long_proxy_usdt", "uncapped_short_proxy_usdt",
    "snapshot_diagnostic", "dropped_snapshot_count", "deduplication_semantics", "cap_semantics",
)


def _strict_evidence_json(value: str, *, decimal_numbers: bool = False):
    def unique_object(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError(f"duplicate condition witness key: {key}")
            result[key] = item
        return result

    def invalid_constant(constant):
        raise ValueError(f"non-finite condition witness: {constant}")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            invalid_constant(value)
        return number

    return json.loads(value, object_pairs_hook=unique_object, parse_constant=invalid_constant,
                      parse_float=Decimal if decimal_numbers else finite_float)


def _snapshot_canonical_json(value) -> str:
    """Canonical key/whitespace representation without rounding wire JSON numbers to floats."""
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(key) + ":" + _snapshot_canonical_json(value[key])
                              for key in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_snapshot_canonical_json(item) for item in value) + "]"
    if type(value) is int or isinstance(value, Decimal):
        number = Decimal(value)
        if not number.is_finite():
            raise ValueError("non-finite snapshot number")
        sign, digits, exponent = number.as_tuple()
        coefficient = "".join(map(str, digits))
        if not any(digits):
            return "0"
        trimmed = coefficient.rstrip("0")
        exponent += len(coefficient) - len(trimmed)
        return ("-" if sign else "") + trimmed + "e" + str(exponent)
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def _exact_proxy_add(left: Decimal, right: Decimal) -> Decimal:
    # Allocate precision from the actual coefficients/exponents, never ambient context.
    with localcontext(Context()) as context:
        context.prec = max(left.adjusted(), right.adjusted()) - min(
            left.as_tuple().exponent, right.as_tuple().exponent
        ) + 2
        return left + right


def _project_force_order_proxy(long: Decimal, short: Decimal,
                               cap: float = FORCE_ORDER_PROXY_CAP_USDT) -> tuple[float, float]:
    total = _exact_proxy_add(long, short)
    with localcontext(Context()) as context:
        context.prec = 80
        if total <= Decimal(str(cap)):
            projected = [float(long), float(short)]
        else:
            # Calculate the smaller side directly, preserving tiny nonzero ratios.
            smaller = float(Decimal(str(cap)) * min(long, short) / total)
            projected = [cap - smaller, smaller] if long >= short else [smaller, cap - smaller]
    # A float tie must not reverse the exact raw dominance at the classifier boundary.
    if long != short and projected[0] == projected[1]:
        smaller_index = 1 if long > short else 0
        projected[smaller_index] = math.nextafter(projected[smaller_index], 0.0)
    return projected[0], projected[1]


@dataclass(frozen=True)
class ForceOrderSnapshot:
    """One retained content identity, not an exchange order or fill identity.

    l * ap is a snapshot proxy: ap is the ORDER average, not the last fill price.
    Rejected recognized bodies remain raw evidence with a derived diagnostic.
    """

    raw_json: str
    first_received_at: datetime
    last_received_at: datetime
    duplicate_count: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.raw_json, str) or not 0 < len(self.raw_json) <= FORCE_ORDER_RAW_LIMIT:
            raise ValueError("snapshot raw body exceeds retention contract")
        for name in ("first_received_at", "last_received_at"):
            value = getattr(self, name)
            if not isinstance(value, datetime):
                raise ValueError(f"snapshot {name} must be a datetime")
            _aware(value, name)
        if self.last_received_at < self.first_received_at:
            raise ValueError("snapshot last receipt cannot precede first receipt")
        if type(self.duplicate_count) is not int or self.duplicate_count < 0:
            raise ValueError("snapshot duplicate count must be a non-negative integer")
        if self.duplicate_count == 0 and self.first_received_at != self.last_received_at:
            raise ValueError("unique snapshot must have one receipt")

    @property
    def payload_digest(self) -> str:
        try:
            canonical = _snapshot_canonical_json(_strict_evidence_json(self.raw_json, decimal_numbers=True))
        except (ValueError, TypeError, RecursionError):
            canonical = "invalid_raw:" + self.raw_json
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def proxy_fields(self) -> tuple[str, str, int, Decimal]:
        """Validate measured operands; q/p/E are never substitutes for l/ap/T."""
        symbol, side, trade_ms, quantity, price, _status = self._validated_order()
        with localcontext(Context()) as context:
            context.prec = sum(len(value.as_tuple().digits) for value in (quantity, price))
            proxy = quantity * price
        return symbol, side, trade_ms, proxy

    def print_fields(self) -> tuple[str, str, int, float, float, Optional[str]]:
        """The individual PRINT behind the proxy: ``(symbol, side, T, price, quantity, X)``.

        Same strict validation as :meth:`proxy_fields` (one parser, so a body that grades as an
        unusable proxy can never be recorded as a usable print) — it only stops short of
        multiplying the operands, because the durable print plane stores the two measured legs
        instead of their product. ``X`` (order status) rides along as declared text or ``None``;
        it is evidence, not a measured operand, so a missing/odd value never invalidates the print.
        """
        symbol, side, trade_ms, quantity, price, status = self._validated_order()
        return symbol, side, trade_ms, float(price), float(quantity), status

    def _validated_order(self) -> tuple[str, str, int, Decimal, Decimal, Optional[str]]:
        """Strictly parse the retained body into ``(symbol, side, T, l, ap, X)``; raise otherwise."""
        try:
            payload = _strict_evidence_json(self.raw_json, decimal_numbers=True)
        except (ValueError, RecursionError) as exc:
            raise ValueError("invalid_snapshot_json") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("o"), dict):
            raise ValueError("invalid_snapshot_order")
        if "st" in payload and (type(payload["st"]) is not int or payload["st"] != 1):
            raise ValueError("unsupported_snapshot_market_type")
        if payload.get("e") != "forceOrder":
            raise ValueError("invalid_snapshot_event_type")
        if type(payload.get("E")) is not int or not 0 < payload["E"] < 253402300800000:
            raise ValueError("invalid_snapshot_event_clock")
        order = payload["o"]
        symbol, side, trade_ms = order.get("s"), order.get("S"), order.get("T")
        if not isinstance(symbol, str) or not symbol or symbol != symbol.strip().upper():
            raise ValueError("invalid_snapshot_symbol")
        if side not in ("SELL", "BUY"):
            raise ValueError("invalid_snapshot_side")
        if type(trade_ms) is not int or not 0 < trade_ms < 253402300800000:
            raise ValueError("invalid_snapshot_trade_clock")
        operands = []
        for field in ("l", "ap"):
            value = order.get(field)
            if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)) or len(str(value)) > 128:
                raise ValueError(f"invalid_snapshot_{field}")
            try:
                decimal = Decimal(str(value))
                bounded = float(decimal)
            except (ValueError, InvalidOperation, OverflowError) as exc:
                raise ValueError(f"invalid_snapshot_{field}") from exc
            if not decimal.is_finite() or not math.isfinite(bounded) or bounded <= 0:
                raise ValueError(f"invalid_snapshot_{field}")
            operands.append(decimal)
        status = order.get("X")
        return (
            symbol,
            side,
            trade_ms,
            operands[0],
            operands[1],
            status if isinstance(status, str) and status.strip() else None,
        )

    @property
    def diagnostic(self) -> Optional[str]:
        try:
            self.proxy_fields()
        except ValueError as exc:
            return str(exc)
        return None

    @classmethod
    def from_payload(cls, payload: Mapping) -> "ForceOrderSnapshot":
        values = dict(payload)
        for name in ("first_received_at", "last_received_at"):
            values[name] = datetime.fromisoformat(values[name])
        return cls(**values)


@dataclass(frozen=True)
class LiquidationPrint:
    """One forced-liquidation PRINT, the durable unit behind the 1-minute cascade buckets (U4).

    The cascade classifier needs only "how much was force-closed in the last closed minute", so the
    collector folds prints into per-minute notional buckets and keeps the raw bodies for 30 minutes
    in memory. That is enough to JUDGE and nothing at all to STUDY: where the liquidations sat in
    price, whether they clustered, how a cascade unwound — none of it survives the process. This is
    the leaf the durable print plane stores so those questions become answerable.

    ``side`` is the exchange's ORDER side, kept verbatim: ``SELL`` = a LONG position was force-closed,
    ``BUY`` = a SHORT was (:attr:`liquidated_side` names it without the reader having to remember).
    ``price``/``quantity`` are the order's average fill price (``ap``) and last filled quantity
    (``l``) — the two measured legs whose product the in-memory bucket already sums, stored
    separately here because a heat map needs the PRICE, which a notional destroys.

    ``received_at`` is the receive clock of the frame that carried it (point-in-time: it is when the
    process could first have known), and ``payload_digest`` is the collector's own content identity,
    so a print recorded twice from two deliveries of one body is provably the same event.
    """

    symbol: str
    event_time_ms: int
    received_at: datetime
    side: str
    price: float
    quantity: float
    payload_digest: str
    order_status: Optional[str] = None

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("liquidation print symbol must be non-empty")
        if type(self.event_time_ms) is not int or not 0 < self.event_time_ms < 253402300800000:
            raise ValueError("liquidation print event_time_ms must be a positive epoch ms")
        _aware(self.received_at, "received_at")
        if self.side not in ("SELL", "BUY"):
            raise ValueError("liquidation print side must be SELL or BUY")
        for name in ("price", "quantity"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"liquidation print {name} must be finite and positive")
            object.__setattr__(self, name, float(value))
        digest = self.payload_digest.strip()
        if not digest:
            raise ValueError("liquidation print payload_digest must be non-empty")
        status = None if self.order_status is None else self.order_status.strip()
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "payload_digest", digest)
        object.__setattr__(self, "order_status", status or None)

    @property
    def notional_usdt(self) -> float:
        """``price * quantity`` — the same proxy the in-memory bucket sums, per print."""
        return self.price * self.quantity

    @property
    def liquidated_side(self) -> str:
        """Which SIDE of the book was forced out: a SELL order liquidates a LONG."""
        return "long" if self.side == "SELL" else "short"

    @property
    def event_time(self) -> datetime:
        return datetime.fromtimestamp(self.event_time_ms / 1000, tz=timezone.utc)


@dataclass(frozen=True)
class ForceOrderRead:
    """Point-in-time view of one symbol's liquidation flow (the classifier's only input).

    ``closed_*`` fields describe the LAST CLOSED minute strictly before ``as_of``'s minute — and
    they are populated ONLY when that minute was actually OBSERVED (3채널 REFUTE S1 봉합): observed
    = the link was up for the minute's WHOLE span (``covered_since <= minute start``) or events for
    it were actually folded. A warmup/reconnect/partial-gap minute returns
    ``closed_minute_start=None`` so the classifier abstains — blind is NEVER measured-quiet.
    ``connected`` reports the current link only if its epoch began by ``as_of``;
    past connection epochs are not reconstructed. Data recency alone cannot prove
    a quiet event-driven feed is disconnected.
    """

    symbol: str
    as_of: datetime
    connected: bool
    closed_minute_start: Optional[datetime]
    closed_long_liq_notional: float
    closed_short_liq_notional: float
    reception_status: ReceptionStatus = ReceptionStatus.MISSING
    coverage_start: Optional[datetime] = None
    coverage_end: Optional[datetime] = None
    last_received_at: Optional[datetime] = None
    calculation_version: str = "force_order_closed_minute_v3"
    source: str = STREAM_SOURCE_NAME
    available_at: Optional[datetime] = None
    source_kind: str = "representative_snapshot"
    exhaustive: bool = False
    notional_semantics: str = "capped_observed_sum"
    connection_started_at: Optional[datetime] = None
    bucket_received_at: Optional[datetime] = None
    discarded_through_minute: Optional[int] = None  # UTC epoch minute, inclusive
    recovered_as_of: Optional[datetime] = None
    recovered_evidence_id: Optional[str] = None
    snapshots: Tuple[ForceOrderSnapshot, ...] = ()
    uncapped_long_proxy_usdt: Optional[str] = None
    uncapped_short_proxy_usdt: Optional[str] = None
    snapshot_diagnostic: Optional[str] = None
    dropped_snapshot_count: int = 0
    deduplication_semantics: Optional[str] = None
    cap_semantics: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol or self.symbol != self.symbol.strip().upper():
            raise ValueError("force-order symbol must be normalized and non-empty")
        if type(self.connected) is not bool:
            raise ValueError("force-order connected must be boolean")
        for name in ("closed_long_liq_notional", "closed_short_liq_notional"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0.0
            ):
                raise ValueError(f"{name} must be finite and non-negative")
        for name in ("as_of", "closed_minute_start", "coverage_start", "coverage_end",
                     "last_received_at", "connection_started_at", "bucket_received_at",
                     "recovered_as_of"):
            value = getattr(self, name)
            if value is not None and (value.tzinfo is None or value.utcoffset() is None):
                raise ValueError(f"{name} must be timezone-aware when present")
            if name != "as_of" and value is not None and value > self.as_of:
                raise ValueError(f"{name} cannot follow as_of")
        if self.available_at is None:
            object.__setattr__(self, "available_at", self.as_of)
        elif self.available_at.tzinfo is None or self.available_at.utcoffset() is None:
            raise ValueError("available_at must be timezone-aware")
        if self.available_at > self.as_of:
            raise ValueError("force-order availability cannot follow as_of")
        if (
            self.coverage_start is not None
            and self.coverage_end is not None
            and self.coverage_end < self.coverage_start
        ):
            raise ValueError("force-order coverage_end cannot precede coverage_start")
        if not isinstance(self.reception_status, ReceptionStatus):
            object.__setattr__(
                self, "reception_status", ReceptionStatus(self.reception_status)
            )
        if not self.calculation_version.strip():
            raise ValueError("calculation_version must be non-empty")
        if self.source != STREAM_SOURCE_NAME:
            raise ValueError("force-order source must retain Binance USD-M WS provenance")
        is_v4 = self.calculation_version == "force_order_closed_minute_v4"
        expected_semantics = "proportional_capped_l_times_ap_proxy" if is_v4 else "capped_observed_sum"
        if (self.source_kind != "representative_snapshot" or self.exhaustive is not False
                or self.notional_semantics != expected_semantics):
            raise ValueError("force-order observations cannot claim exhaustive liquidation flow")
        if self.discarded_through_minute is not None and (
            type(self.discarded_through_minute) is not int
            or not 0 <= self.discarded_through_minute < int(self.as_of.timestamp() // 60)
        ):
            raise ValueError("discarded boundary must be a closed UTC epoch minute")
        if (self.recovered_as_of is None) != (self.recovered_evidence_id is None):
            raise ValueError("recovery cutoff and evidence identity must be paired")
        if self.recovered_evidence_id is not None and (
            len(self.recovered_evidence_id) != 64
            or any(c not in "0123456789abcdef" for c in self.recovered_evidence_id)
        ):
            raise ValueError("recovery identity must be a SHA-256 digest")
        if is_v4:
            self._validate_snapshots()
        elif any(getattr(self, name) not in (None, (), 0) for name in _FORCE_ORDER_V4_FIELDS):
            raise ValueError("legacy force-order witness cannot claim v4 evidence")

    def _validate_snapshots(self) -> None:
        if (self.deduplication_semantics != "canonical_full_payload_once_per_epoch"
                or self.cap_semantics != "single_proportional_50000000_usdt"):
            raise ValueError("unsupported snapshot arithmetic semantics")
        if type(self.snapshots) is not tuple or len(self.snapshots) > FORCE_ORDER_SNAPSHOT_LIMIT:
            raise ValueError("snapshot retention must be an immutable bounded tuple")
        if type(self.dropped_snapshot_count) is not int or self.dropped_snapshot_count < 0:
            raise ValueError("invalid dropped snapshot count")
        if self.snapshot_diagnostic is not None and (
            not isinstance(self.snapshot_diagnostic, str) or not self.snapshot_diagnostic
        ):
            raise ValueError("invalid snapshot diagnostic")
        if self.snapshots:
            if not all(isinstance(item, ForceOrderSnapshot) for item in self.snapshots):
                raise ValueError("snapshot evidence must be typed")
            latest_receipt = max(item.last_received_at for item in self.snapshots)
            if (self.bucket_received_at is None or self.bucket_received_at < latest_receipt
                    or (not self.dropped_snapshot_count and self.bucket_received_at != latest_receipt)
                    or self.last_received_at is None or self.last_received_at < self.bucket_received_at):
                raise ValueError("snapshot receipts disagree with bucket receipt")
            if self.reception_status is ReceptionStatus.NO_EVENT:
                raise ValueError("retained snapshots cannot claim no event")
        if self.closed_minute_start is not None and (
            self.closed_minute_start.timestamp() != (int(self.as_of.timestamp() // 60) - 1) * 60
        ):
            raise ValueError("snapshot read must describe the last closed minute")
        seen = set()
        long, short = Decimal(0), Decimal(0)
        invalid = False
        for snapshot in self.snapshots:
            if not isinstance(snapshot, ForceOrderSnapshot):
                raise ValueError("snapshot evidence must be typed")
            if snapshot.last_received_at > self.as_of:
                raise ValueError("snapshot receipt cannot follow as_of")
            if self.connection_started_at is not None and snapshot.first_received_at < self.connection_started_at:
                raise ValueError("snapshot receipt cannot precede its connection epoch")
            # Also check clocks/symbol on rejected bodies; a diagnostic is evidence,
            # not permission to carry future or another symbol's raw input.
            try:
                raw = _strict_evidence_json(snapshot.raw_json, decimal_numbers=True)
            except (ValueError, RecursionError):
                raw = None
            if isinstance(raw, dict) and isinstance(raw.get("o"), dict):
                raw_symbol = raw["o"].get("s")
                if not isinstance(raw_symbol, str) or raw_symbol.strip().upper() != self.symbol:
                    raise ValueError("snapshot symbol disagrees with read")
                for source_ms in (raw.get("E"), raw["o"].get("T")):
                    if type(source_ms) is int and source_ms > self.as_of.timestamp() * 1000:
                        raise ValueError("snapshot source clock cannot follow as_of")
            digest = snapshot.payload_digest
            if digest in seen:
                raise ValueError("duplicate snapshot identity in witness")
            seen.add(digest)
            try:
                symbol, side, trade_ms, proxy = snapshot.proxy_fields()
            except ValueError:
                invalid = True
                continue
            if symbol != self.symbol:
                raise ValueError("snapshot symbol disagrees with read")
            if trade_ms > self.as_of.timestamp() * 1000:
                raise ValueError("snapshot trade clock cannot follow as_of")
            if self.closed_minute_start is not None and trade_ms // 60000 != int(self.closed_minute_start.timestamp() // 60):
                raise ValueError("snapshot minute disagrees with read")
            if side == "SELL":
                long = _exact_proxy_add(long, proxy)
            else:
                short = _exact_proxy_add(short, proxy)
        tainted = invalid or self.dropped_snapshot_count > 0 or self.snapshot_diagnostic is not None
        if tainted:
            if (self.snapshot_diagnostic is None or self.closed_minute_start is not None
                    or self.reception_status is not ReceptionStatus.MISSING
                    or self.closed_long_liq_notional or self.closed_short_liq_notional
                    or self.uncapped_long_proxy_usdt is not None or self.uncapped_short_proxy_usdt is not None):
                raise ValueError("rejected snapshots must remain unavailable, not measured")
            return
        if self.closed_minute_start is None:
            if (self.snapshots or self.uncapped_long_proxy_usdt is not None
                    or self.uncapped_short_proxy_usdt is not None
                    or self.closed_long_liq_notional or self.closed_short_liq_notional):
                raise ValueError("unavailable read cannot claim snapshot measurements")
            return
        for name, expected in (("uncapped_long_proxy_usdt", long), ("uncapped_short_proxy_usdt", short)):
            value = getattr(self, name)
            try:
                if not isinstance(value, str) or Decimal(value) != expected:
                    raise ValueError("snapshot raw sum disagrees with witness")
            except InvalidOperation as exc:
                raise ValueError("invalid snapshot raw sum") from exc
        if (self.closed_long_liq_notional, self.closed_short_liq_notional) != _project_force_order_proxy(long, short):
            raise ValueError("snapshot projection disagrees with witness")

    def payload(self) -> dict:
        values = asdict(self)
        if self.calculation_version != "force_order_closed_minute_v4":
            for name in _FORCE_ORDER_V4_FIELDS:
                del values[name]
        return json.loads(_witness_json(values))

    @property
    def evidence_id(self) -> str:
        return hashlib.sha256(_witness_json(self.payload()).encode("utf-8")).hexdigest()

    @classmethod
    def from_payload(cls, payload: Mapping) -> "ForceOrderRead":
        values = dict(payload)
        for name in ("as_of", "closed_minute_start", "coverage_start", "coverage_end",
                     "last_received_at", "available_at", "connection_started_at",
                     "bucket_received_at", "recovered_as_of"):
            if values.get(name) is not None:
                values[name] = datetime.fromisoformat(values[name])
        if "snapshots" in values:
            values["snapshots"] = tuple(ForceOrderSnapshot.from_payload(item) for item in values["snapshots"])
        return cls(**values)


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
    #: Sum of BOTH sides' closed-minute values, post-cap; observation versions define the units.
    bucket_liq_usdt: float = 0.0
    reception_status: ReceptionStatus = ReceptionStatus.MISSING
    coverage_start: Optional[datetime] = None
    coverage_end: Optional[datetime] = None
    last_received_at: Optional[datetime] = None
    calculation_version: str = "liquidation_cascade_v3"
    source: str = "unwired"
    available_at: Optional[datetime] = None
    observation: Optional[ForceOrderRead] = None

    def __post_init__(self) -> None:
        if type(self.usable) is not bool or type(self.active) is not bool:
            raise ValueError("cascade usable and active must be boolean")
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
        if (self.coverage_start is not None and self.coverage_end is not None
                and self.coverage_end < self.coverage_start):
            raise ValueError("cascade coverage_end cannot precede coverage_start")
        if self.observation is not None:
            if not isinstance(self.observation, ForceOrderRead):
                raise ValueError("cascade observation must be a ForceOrderRead")
            for name in ("reception_status", "coverage_start", "coverage_end",
                         "last_received_at", "source", "available_at"):
                if getattr(self, name) != getattr(self.observation, name):
                    raise ValueError(f"cascade witness disagrees with observation: {name}")

    def validate_as_of(self, captured_at: datetime) -> None:
        _aware(captured_at, "captured_at")
        for name in ("available_at", "coverage_start", "coverage_end", "last_received_at"):
            value = getattr(self, name)
            if value is not None and value > captured_at:
                raise ValueError(f"condition witness {name} cannot follow captured_at")
        if self.observation is not None and self.observation.as_of > captured_at:
            raise ValueError("condition observation cannot follow captured_at")

    def payload(self) -> dict:
        values = asdict(self)
        if self.observation is not None:
            values["observation"] = self.observation.payload()
        return json.loads(_witness_json(values))

    @classmethod
    def from_payload(cls, payload: Mapping) -> "LiquidationCascadeFact":
        values = dict(payload)
        for name in ("coverage_start", "coverage_end", "last_received_at", "available_at"):
            if values.get(name) is not None:
                values[name] = datetime.fromisoformat(values[name])
        values["reception_status"] = ReceptionStatus(values["reception_status"])
        if values.get("observation") is not None:
            values["observation"] = ForceOrderRead.from_payload(values["observation"])
        return cls(**values)


def _witness_json(payload: Mapping) -> str:
    def encode(value):
        if isinstance(value, datetime):
            return value.isoformat()
        raise TypeError(f"unsupported condition witness value: {type(value).__name__}")
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=encode)


def condition_witnesses_from_json(value: str) -> Mapping[str, LiquidationCascadeFact]:
    """Decode the versioned external condition evidence recorded by scan."""
    payload = _strict_evidence_json(value)
    if (not isinstance(payload, dict) or type(payload.get("version")) is not int
            or payload["version"] != 1 or set(payload) != {"version", "liquidation_cascade"}):
        raise ValueError("unsupported condition witness schema")
    return {"liquidation_cascade": LiquidationCascadeFact.from_payload(
        payload["liquidation_cascade"])}


@dataclass(frozen=True)
class MarketConditionSet:
    primary_regime: MarketRegime
    overlays: frozenset[MarketOverlay]
    evidence: Tuple[str, ...]
    entered_at: datetime
    revision: int
    liquidation_cascade: Optional[LiquidationCascadeFact] = None

    def __post_init__(self) -> None:
        _aware(self.entered_at, "entered_at")
        if self.revision < 0:
            raise ValueError("condition revision must be non-negative")
        if any(not item.strip() for item in self.evidence):
            raise ValueError("condition evidence must be non-empty strings")
        if self.liquidation_cascade is not None and not isinstance(
            self.liquidation_cascade, LiquidationCascadeFact
        ):
            raise ValueError("liquidation_cascade must be a typed fact")

    def witnesses_json(self) -> Optional[str]:
        if self.liquidation_cascade is None:
            return None
        return _witness_json({"version": 1,
                              "liquidation_cascade": self.liquidation_cascade.payload()})


@dataclass(frozen=True)
class CandleBar:
    open_time: datetime
    close_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    # ── Additive per-bar order-flow block (optional, default absent) ───────────
    # The same Binance USD-M kline response that carries OHLCV already carries these
    # four aggregates (wire indices 7..10), so they cost zero extra requests. They are
    # additive and default ``None`` — every pre-existing six-field construction stays
    # valid, and ``None`` means "the source did not carry it", never 0.0 (a 0.0 taker
    # buy volume is a real, fully sell-side bar and must stay distinguishable from an
    # unknown one). Derived reads (taker delta / CVD / average trade size) live in
    # ``observe/indicators.py``; this model owns only the value invariants.
    quote_volume: Optional[float] = None
    trade_count: Optional[int] = None
    taker_buy_volume: Optional[float] = None
    taker_buy_quote_volume: Optional[float] = None

    def __post_init__(self) -> None:
        _aware(self.open_time, "open_time")
        _aware(self.close_time, "close_time")
        if self.close_time <= self.open_time:
            raise ValueError("close_time must be after open_time")
        prices = (self.open, self.high, self.low, self.close)
        if any(not math.isfinite(value) or value <= 0 for value in prices):
            raise ValueError("OHLC prices must be finite and positive")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be the greatest OHLC value")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low must be the least OHLC value")
        _finite_non_negative(self.volume, "volume")
        for name in ("quote_volume", "taker_buy_volume", "taker_buy_quote_volume"):
            value = getattr(self, name)
            if value is not None:
                _finite_non_negative(value, name)
        if self.trade_count is not None and (
            isinstance(self.trade_count, bool)
            or not isinstance(self.trade_count, int)
            or self.trade_count < 0
        ):
            raise ValueError("trade_count must be a non-negative integer")
        # Taker buys are a subset of the bar's total volume on both axes, so an
        # excess is physically impossible — reject it here (same stance as the OHLC
        # coherence guard) rather than let it reach the delta math, where it would
        # read as more buying than there was trading. The kline parser drops such a
        # field to ``None`` before construction, so a well-formed feed never trips this.
        if self.taker_buy_volume is not None and self.taker_buy_volume > self.volume:
            raise ValueError("taker_buy_volume cannot exceed volume")
        if (
            self.taker_buy_quote_volume is not None
            and self.quote_volume is not None
            and self.taker_buy_quote_volume > self.quote_volume
        ):
            raise ValueError("taker_buy_quote_volume cannot exceed quote_volume")


def candle_admission_bound(
    watermark: datetime, received: Optional[datetime]
) -> datetime:
    """The instant a timeframe's closed window was actually observable — the SSOT bound.

    A bar may be trusted as closed only if it had already closed when its kline window was
    RECEIVED, not merely by the later single capture clock (``observe/builder.py`` truncates on
    exactly this bound, and ``SymbolSnapshot`` re-validates against it). Because that same bound
    is what decides which bar the snapshot *carries*, it is also the only honest reference for
    judging whether that bar is stale: measuring the newest closed bar's age against the capture
    clock instead compares the series to an instant it was never allowed to see, and reports the
    pipeline's own admission latency as a data fault (``strategy/requirements.py``).
    ``received is None`` = the producer supplied no transport clock, so the watermark alone bounds
    admission (byte-identical to the pre-2026-09 behaviour).
    """
    _aware(watermark, "watermark")
    if received is None:
        return watermark
    _aware(received, "klines_received_time")
    return min(watermark, received)


def validate_closed_candles(candles: Iterable[CandleBar], *, watermark: datetime) -> None:
    _aware(watermark, "watermark")
    previous_open = None
    for candle in candles:
        if candle.close_time > watermark:
            raise ValueError("closed candle extends beyond coherent watermark")
        if previous_open is not None and candle.open_time <= previous_open:
            raise ValueError("candle open_time must be strictly increasing")
        previous_open = candle.open_time


def candle_cadence_errors(
    candles: Iterable[CandleBar], timeframe: Timeframe
) -> Tuple[str, ...]:
    series = tuple(candles)
    expected_seconds = _TIMEFRAME_SECONDS.get(timeframe)
    if expected_seconds is None:
        return ()
    errors = []
    if any(left.close_time != right.open_time for left, right in zip(series, series[1:])):
        errors.append("gapped")
    if any(
        (candle.close_time - candle.open_time).total_seconds() != expected_seconds
        for candle in series
    ):
        errors.append("wrong_duration")
    if expected_seconds <= 14400 and any(
        candle.open_time.microsecond != 0
        or int(candle.open_time.timestamp()) % expected_seconds != 0
        for candle in series
    ):
        errors.append("misaligned")
    return tuple(errors)


@dataclass(frozen=True)
class TrendFacts:
    """Per-timeframe direction facts of one closed-bar window: EMA stack + 빗각 (DC-4).

    Values only — the *ordering* of the stack and the sign of the slope are facts; whether
    either supports a side is a judgment owned by 03/08. Produced by
    ``observe/indicators.py::build_trend_facts`` (the single EMA/slope definition); every
    member abstains independently with ``None`` so a short window is a well-formed fact
    with absent members, never a fabricated number.

    ``slope_atr_per_bar`` is dimensionless (least-squares price slope per bar divided by
    the window's own Wilder ATR), so it is comparable across symbols and timeframes.

    빗각 계약 (U9-b2, 대표님 2026-09-13 "1분봉 14개로 빗각을 그릴 수 없다"):

    * ``angles`` / ``angle_windows`` = ``observe/horizons.TREND_ANGLE`` 의 S/M/L 세 **시간**
      지평 판독과 그 지평의 보유량 판정. 키는 정책 역할 라벨("S"/"M"/"L")이다.
    * ``slope_lookback`` / ``slope_atr_per_bar`` 는 이제 **M(중기) 지평**의 값이다 — 이름은
      기존 소비자 호환을 위해 유지하되 뜻이 바뀌었다. ``slope_lookback`` 은 그 지평이 이 TF 에서
      **요구하는** 봉 수(파생값)이고, 창이 모자라면 줄지 않는다: 대신 ``slope_atr_per_bar`` 가
      ``None`` 으로 기권하고 ``angle_windows["M"].status`` 가 ``insufficient_history`` 라고
      말한다. 짧은 창을 짧은 지평으로 바꿔치기하는 것(구 14봉)이 이 슬라이스가 없앤 결함이다.
    """

    ema_periods: Tuple[int, ...]
    ema_values: Tuple[Optional[float], ...]
    slope_lookback: int
    slope_atr_per_bar: Optional[float]
    prior_ema_values: Tuple[Optional[float], ...] = ()
    formula_version: str = TREND_FACT_VERSION
    cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST
    #: 정책 S/M/L 빗각 판독(``observe/regression.TrendAngleReading``), 짧은→긴 순서.
    #: ``Mapping`` 이 아니라 **튜플**인 이유 둘: ``MappingProxyType`` 은 ``dataclasses.asdict``
    #: 에 넣을 수 없고(evidence digest 가 그 경로로 이 사실을 해시한다), 역할 라벨이 판독 안에
    #: 이미 들어 있어 별도 키가 중복이기 때문이다. 역할로 찾을 때는 :meth:`angle` 을 쓴다.
    angles: Tuple["object", ...] = ()
    #: 이 사실이 선 TF 값(``"15m"`` 등). 지평은 TF 없이는 뜻이 없으므로 값과 함께 싣는다.
    timeframe: Optional[str] = None
    #: 산출에 쓴 지평 정책의 버전(``horizons.POLICY_VERSION``). 정책이 움직이면 값도 움직인다.
    horizon_policy_version: str = ""

    def __post_init__(self) -> None:
        periods = tuple(self.ema_periods)
        if not periods:
            raise ValueError("trend facts must declare at least one EMA period")
        for period in periods:
            if isinstance(period, bool) or not isinstance(period, int) or period < 2:
                raise ValueError("trend facts EMA periods must be integers of at least two")
        if any(left >= right for left, right in zip(periods, periods[1:])):
            raise ValueError("trend facts EMA periods must be strictly ascending")
        values = tuple(self.ema_values)
        if len(values) != len(periods):
            raise ValueError("trend facts EMA values must align 1:1 to the periods")
        for value in values:
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError("trend facts EMA values must be finite and positive")
        prior_values = tuple(self.prior_ema_values)
        if prior_values and len(prior_values) != len(periods):
            raise ValueError("trend facts prior EMA values must align 1:1 to the periods")
        for value in prior_values:
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError("trend facts prior EMA values must be finite and positive")
        if (
            isinstance(self.slope_lookback, bool)
            or not isinstance(self.slope_lookback, int)
            or self.slope_lookback < 2
        ):
            raise ValueError("trend facts slope_lookback must be an integer of at least two")
        if self.slope_atr_per_bar is not None and not math.isfinite(self.slope_atr_per_bar):
            raise ValueError("trend facts slope_atr_per_bar must be finite when present")
        version = self.formula_version.strip()
        cutoff = self.cutoff_policy.strip()
        if not version or not cutoff:
            raise ValueError("trend facts formula_version and cutoff_policy must be non-empty")
        angles = tuple(self.angles)
        roles = tuple(getattr(reading, "role", None) for reading in angles)
        # 역할은 정책 라벨이고 **순서가 계약**이다(짧은→긴). 순서가 흔들리면 "M 지평"을 읽는
        # 소비자가 다른 창을 받아 들고도 모른다 — 구 14봉 결함과 같은 계열의 조용한 치환이다.
        if roles != tuple(label for label in ("S", "M", "L") if label in roles):
            raise ValueError("trend facts angle readings must be the S/M/L policy roles in order")
        if len(set(roles)) != len(roles):
            raise ValueError("trend facts angle readings must not repeat a role")
        object.__setattr__(self, "ema_periods", periods)
        object.__setattr__(self, "ema_values", values)
        object.__setattr__(self, "prior_ema_values", prior_values)
        object.__setattr__(self, "formula_version", version)
        object.__setattr__(self, "cutoff_policy", cutoff)
        object.__setattr__(self, "angles", angles)

    def angle(self, role: str):
        """그 역할의 빗각 판독, 또는 이 사실이 그 지평을 싣지 않았으면 ``None``.

        ``None`` 은 "이 사실에 그 지평이 없다"이고, 판독이 있는데 값이 없는 경우(창 부족)는
        판독의 ``status``/``angle`` 이 말한다 — 둘을 한 값으로 뭉개지 않는다.
        """
        for reading in self.angles:
            if getattr(reading, "role", None) == role:
                return reading
        return None

    def ema(
        self, period: int, *, cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST
    ) -> Optional[float]:
        """The current EMA of ``period``, or ``None`` when the window was too short.

        Raises for a period this fact does not carry: an undeclared period is a wiring
        error, and returning ``None`` for it would be indistinguishable from "declared but
        not yet seeded" (fail-closed rather than silently neutral).
        """
        if cutoff_policy == DERIVED_FACT_CUTOFF_LATEST:
            values = self.ema_values
        elif cutoff_policy == "prior_prefix":
            if not self.prior_ema_values:
                return None
            values = self.prior_ema_values
        else:
            raise ValueError(f"unsupported trend EMA cutoff policy {cutoff_policy}")
        for declared, value in zip(self.ema_periods, values):
            if declared == period:
                return value
        raise ValueError(f"trend facts carry no EMA period {period}")


@dataclass(frozen=True)
class BarFlowFacts:
    """Per-timeframe order-flow facts of one closed-bar window: taker delta + CVD reads (DC-2).

    Values only — whether "price made a high the flow did not confirm" *matters* is a judgment owned
    by 03/08; this fact carries only the measured readings. Produced by
    ``observe/indicators.py::build_bar_flow_facts`` from the DC-1 per-bar taker aggregates (the same
    kline response that carries OHLCV), so a consumer never re-derives the delta math. Every member
    abstains independently with ``None`` — a window whose source carried no taker aggregate, or one
    shorter than ``lookback``, is a well-formed fact with absent members, never a fabricated 0.0
    (0.0 delta is a REAL perfectly-balanced bar and must stay distinguishable from an unknown one).

    Every member is dimensionless, so the readings are comparable across symbols and timeframes:

    * ``delta_ratio`` — the newest bar's taker imbalance ``delta / volume`` in ``[-1, +1]``
      (-1 = every contract traded into the bid, +1 = into the ask).
    * ``delta_z`` — robust (median/MAD) z of the newest bar's taker delta against the STRICTLY
      EARLIER bars of the window (no self-inclusion), gated by a min-n floor.
    * ``delta_z_baseline_bars`` — how many earlier bars that z actually standardized against. NOT
      decoration: the supplied window length varies by timeframe and by whatever the deployed arsenal
      requires (``app/scan.py::_derive_fetch_limits``), so pooling z values measured against baselines
      of different sizes compares differently-scaled statistics. Recording it beside the z is what makes
      a later pooled measurement valid — and it cannot be reconstructed after the fact, so an
      unrecorded sample size is a permanent loss. Present even when ``delta_z`` is ``None`` (it then
      explains WHY: below the min-n floor).
    * ``cvd_slope`` — least-squares slope per bar of the cumulative volume delta over ``lookback``
      bars, in units of that window's own mean bar volume.
    * ``divergence`` — the rank gap ``price_rank - cvd_rank`` in ``[-1, +1]``, each rank being the
      min-max position of the last value inside its own ``lookback`` window: positive = price sits
      higher in its range than the CVD does in its (a high unconfirmed by flow), negative = the
      mirror. No threshold is applied — the gap is the fact.
    """

    lookback: int
    delta_ratio: Optional[float]
    delta_z: Optional[float]
    delta_z_baseline_bars: int
    cvd_slope: Optional[float]
    divergence: Optional[float]
    formula_version: str = BAR_FLOW_FACT_VERSION
    cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST

    def __post_init__(self) -> None:
        if (
            isinstance(self.lookback, bool)
            or not isinstance(self.lookback, int)
            or self.lookback < 2
        ):
            raise ValueError("bar flow facts lookback must be an integer of at least two")
        if (
            isinstance(self.delta_z_baseline_bars, bool)
            or not isinstance(self.delta_z_baseline_bars, int)
            or self.delta_z_baseline_bars < 0
        ):
            raise ValueError(
                "bar flow facts delta_z_baseline_bars must be a non-negative integer"
            )
        for name in ("delta_ratio", "delta_z", "cvd_slope", "divergence"):
            value = getattr(self, name)
            if value is not None and not math.isfinite(value):
                raise ValueError(f"bar flow facts {name} must be finite when present")
        # Both of these are BOUNDED ratios by construction (an imbalance share and a rank gap), so an
        # out-of-band value is a wiring/derivation defect rather than an extreme market — fail closed
        # here (same stance as the OHLC coherence guard) instead of letting it reach a consumer that
        # would read, say, a 1.5 imbalance as "more one-sided than fully one-sided".
        for name in ("delta_ratio", "divergence"):
            value = getattr(self, name)
            if value is not None and not -1.0 <= value <= 1.0:
                raise ValueError(f"bar flow facts {name} must lie in [-1, +1]")
        version = self.formula_version.strip()
        cutoff = self.cutoff_policy.strip()
        if not version or not cutoff:
            raise ValueError("bar flow facts formula_version and cutoff_policy must be non-empty")
        object.__setattr__(self, "formula_version", version)
        object.__setattr__(self, "cutoff_policy", cutoff)


@dataclass(frozen=True)
class RangeVolFacts:
    """Per-timeframe OHLC RANGE volatility facts of one closed-bar window (S1a).

    Values only — how WIDE the bars are is a fact; what a wide tape means for size or for a gate is a
    judgment owned by 06/03. Produced by ``observe/indicators.py::build_range_vol_facts`` from the
    Garman-Klass and Rogers-Satchell single-bar estimators, which read the high and the low a
    close-to-close volatility discards. Every member abstains independently with ``None`` — a window
    shorter than the smoothing period is a well-formed fact with absent members, never a fabricated
    0.0 (0.0 is a REAL zero-range reading and must stay distinguishable from an unknown one, the same
    rule :class:`BarFlowFacts` carries).

    * ``gk_vol`` — ``sqrt(mean(GK variance))`` over the newest ``samples`` bars, in log-return units
      (dimensionless), so it is comparable across symbols and price levels. Per-BAR, not annualized.
    * ``rs_vol`` — the same smoothing of the Rogers-Satchell estimator, which stays unbiased under a
      drift where GK does not; recorded beside GK because their GAP is the drift information.
    * ``gk_pct`` — midrank percentile (0..100) of ``gk_vol`` inside its own prior distribution: the
      preceding ``baseline_bars`` smoothed GK readings, the current one EXCLUDED. "Wide" only means
      something against the instrument's own history, and the absolute level cannot supply that.
    * ``samples`` — how many bars the smoothing actually consumed. NOT decoration: it is the horizon
      the reading was measured over, so it is exactly what makes two readings poolable (the same
      argument :class:`BarFlowFacts` records ``delta_z_baseline_bars`` for — an unrecorded window is
      unrecoverable once the frame is gone). Present even when the estimators abstained, where it
      then explains WHY (it fell short of the period).
    * ``baseline_bars`` — how many prior smoothed readings were AVAILABLE to rank against, the same
      pooling-validity contract as ``samples``. Recorded even when ``gk_pct`` abstained, because the
      pairing explains WHY: a small ``baseline_bars`` beside an absent percentile is the min-sample
      floor, a full one is a zero-dispersion prior (every prior reading equal — rank undefined). It
      is 0 only when no prior smoothed reading existed at all.
    """

    gk_vol: Optional[float]
    rs_vol: Optional[float]
    gk_pct: Optional[float]
    samples: int
    baseline_bars: int
    formula_version: str = RANGE_VOL_FACT_VERSION
    cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST

    def __post_init__(self) -> None:
        for name in ("samples", "baseline_bars"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(
                    f"range vol facts {name} must be a non-negative integer"
                )
        # A volatility is a root of a mean of non-negative variances, so a negative reading is a
        # derivation defect rather than an extreme market — fail closed here (same stance as the OHLC
        # coherence guard) instead of letting it reach a consumer that would size off a negative width.
        for name in ("gk_vol", "rs_vol"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ValueError(
                    f"range vol facts {name} must be finite and non-negative when present"
                )
        if self.gk_pct is not None:
            if not math.isfinite(self.gk_pct) or not 0.0 <= self.gk_pct <= 100.0:
                raise ValueError("range vol facts gk_pct must be a percentile in [0, 100]")
            # A percentile without a baseline is not a weak reading, it is an impossible one: the
            # producer gates on a min-sample floor, so this pairing can only arrive from a wiring
            # defect that would otherwise persist a rank nothing ranked.
            if self.baseline_bars <= 0:
                raise ValueError(
                    "range vol facts gk_pct cannot be present with an empty baseline"
                )
        version = self.formula_version.strip()
        cutoff = self.cutoff_policy.strip()
        if not version or not cutoff:
            raise ValueError("range vol facts formula_version and cutoff_policy must be non-empty")
        object.__setattr__(self, "formula_version", version)
        object.__setattr__(self, "cutoff_policy", cutoff)


# ──────────── 관측 kinetics — level / velocity / acceleration (U4) ────────────
#
# 대표님 의도: "지금은 수치값 하나만 나와서 매매에 참고가 안 된다 — 변화율이 중요하다."
# Every organ above reports a LEVEL. A level alone cannot say whether open interest is being
# built or unwound, whether funding is heating or cooling, whether the book is tilting toward a
# side or away from it — that is the DERIVATIVE, and the tree had it only ad hoc inside the
# manage lane (``app/flow_reader`` rolling z of a 1h OI delta) and never a SECOND derivative.
#
# Two invariants make this trustworthy rather than decorative:
#   * differentiation is over ACTUAL elapsed time (or actual elapsed bars / traded volume),
#     never an assumed cadence — the scan tick is nominally ~30-45s but drifts, and a fixed-
#     cadence formula silently reports a velocity that never happened;
#   * a repeated identical source bucket is NOT a new observation. The LSR/taker endpoints
#     republish the same 5m bucket every tick, so deduplication is by SOURCE event time:
#     a genuinely new observation carrying the same VALUE is an observation (0.0 change is a
#     real reading), a re-delivery of the same bucket is not.
#
# Values only, like every organ above: how fast something is moving is a fact; whether that
# speed supports a side is a judgment owned by 03/08.
_KINETICS_BASES = frozenset({"bar", "event_time"})
_KINETICS_UNITS = frozenset({"per_bar", "per_second", "per_traded_base_volume"})
#: The series the kinetics organ measures. Bar-aligned series are differentiated on the closed-bar
#: clock, tick series on their own source event time (never interpolated onto a bar grid).
KINETICS_BAR_SERIES: Tuple[str, ...] = (
    "price_log_return",
    "atr_close",
    "gk_vol",
    "rs_vol",
    "cvd",
)
KINETICS_TICK_SERIES: Tuple[str, ...] = (
    "open_interest",
    "funding_estimated",
    "funding_settled",
    "global_lsr",
    "top_position_lsr",
    "taker_ratio",
    "orderbook_imbalance",
    "basis",
)
KINETICS_SERIES: Tuple[str, ...] = KINETICS_BAR_SERIES + KINETICS_TICK_SERIES
#: Readings a weapon may declare as an organ member (see :func:`kinetics_member_error`).
KINETICS_SCALAR_READINGS: Tuple[str, ...] = ("level", "level_z")
KINETICS_HORIZON_READINGS: Tuple[str, ...] = ("velocity", "velocity_z", "acceleration")


def kinetics_member_error(member: str) -> Optional[str]:
    """``None`` when ``member`` is a well-formed kinetics organ member, else the reason.

    Grammar (one string so a manifest can declare it without a nested schema):

    * ``"<series>.level"`` / ``"<series>.level_z"`` — the point reads;
    * ``"<series>.velocity@<seconds>"`` (and ``velocity_z`` / ``acceleration``) — the horizon
      reads, addressed by the horizon's TIME meaning in seconds, never a bar count. Bar counts
      are derived per timeframe at use time, so the same declaration means the same DURATION on
      every timeframe (the 2026-09-13 horizon-policy directive).
    """
    if not isinstance(member, str) or member.count(".") != 1:
        return "member must be '<series>.<reading>[@seconds]'"
    series, reading = member.split(".", 1)
    if series not in KINETICS_SERIES:
        return f"unknown kinetics series '{series}'"
    if "@" in reading:
        name, _, horizon = reading.partition("@")
        if name not in KINETICS_HORIZON_READINGS:
            return f"unknown kinetics horizon reading '{name}'"
        if not horizon.isdigit() or int(horizon) <= 0:
            return "kinetics horizon must be a positive integer number of seconds"
        return None
    if reading not in KINETICS_SCALAR_READINGS:
        return f"unknown kinetics reading '{reading}'"
    return None


def _kinetics_finite(value: Optional[float], name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite when present")
    return float(value)


def _kinetics_horizon_map(
    values: Mapping[int, Optional[float]], horizons: Tuple[int, ...], name: str
) -> Mapping[int, Optional[float]]:
    copied = dict(values)
    if tuple(sorted(copied)) != horizons:
        raise ValueError(f"kinetics {name} must carry exactly the declared horizons")
    return MappingProxyType(
        {
            horizon: _kinetics_finite(copied[horizon], f"kinetics {name}")
            for horizon in horizons
        }
    )


@dataclass(frozen=True)
class KineticsReading:
    """One series' level + its first and second derivative over each declared horizon.

    ``basis`` says WHICH clock the derivative was taken on — ``"bar"`` for a klines-derived
    series (the horizon resolves to a whole number of closed bars) and ``"event_time"`` for a
    tick series (the horizon resolves to seconds of source event time). ``unit`` says what the
    velocity is PER: a bar, a second, or (CVD only) a unit of traded base volume — the flow
    normalization the research pins, so a busy window and a quiet one are comparable.

    Absence is always explicit and never a fabricated zero:

    * ``level`` is ``None`` for a window-relative cumulative series (cumulative log return, CVD):
      its absolute value is slice-relative, so only the offset-invariant derivatives are exposed —
      the same stance ``indicators._flow_window`` already takes for the CVD level.
    * a ``velocity`` / ``acceleration`` entry is ``None`` when the history does not reach back far
      enough, when the two anchors share an instant (no elapsed time -> no rate), or when the
      series has a hole there. ``insufficient_history`` then names WHICH requirement was short.
    * a ``*_z`` entry is ``None`` when the normalization baseline is below the min-sample floor or
      has zero dispersion (MAD 0 -> z undefined), exactly like every other robust z in the tree.

    ``independent_samples`` counts DISTINCT source observations (repeated deliveries of one bucket
    collapse to one), ``max_gap_seconds`` the widest hole between two of them, ``span_seconds`` how
    far back the deduplicated history actually reaches. ``bars_available`` / ``bars_required`` are
    the bar-basis counterpart and are ``None`` for a tick series (it is not bar-counted).
    ``z_baseline_samples`` is how many samples the LEVEL normalization actually standardized
    against, and ``velocity_baseline_samples`` the same count PER HORIZON — they are different
    numbers, because a long horizon has a measurable velocity at far fewer baseline anchors than a
    short one (A3 #7: a level baseline of 60 can sit beside a horizon baseline of 30 or 0). Each
    z is gated on its OWN count against the min-sample floor, so both are recorded rather than
    assumed: pooling z values measured against differently-sized baselines compares
    differently-scaled statistics, and neither count is recoverable once the frame is gone.
    """

    series: str
    basis: str
    unit: str
    level: Optional[float]
    level_z: Optional[float]
    velocity: Mapping[int, Optional[float]]
    velocity_z: Mapping[int, Optional[float]]
    acceleration: Mapping[int, Optional[float]]
    independent_samples: int
    max_gap_seconds: Optional[float]
    span_seconds: Optional[float]
    required_seconds: int
    bars_available: Optional[int] = None
    bars_required: Optional[int] = None
    z_baseline_samples: int = 0
    velocity_baseline_samples: Mapping[int, int] = MappingProxyType({})
    insufficient_history: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.series not in KINETICS_SERIES:
            raise ValueError(f"unknown kinetics series '{self.series}'")
        if self.basis not in _KINETICS_BASES:
            raise ValueError("kinetics basis must be 'bar' or 'event_time'")
        if self.unit not in _KINETICS_UNITS:
            raise ValueError(f"unknown kinetics unit '{self.unit}'")
        for name in ("independent_samples", "required_seconds", "z_baseline_samples"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"kinetics {name} must be a non-negative integer")
        for name in ("bars_available", "bars_required"):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ValueError(f"kinetics {name} must be a non-negative integer when present")
        for name in ("max_gap_seconds", "span_seconds"):
            value = _kinetics_finite(getattr(self, name), f"kinetics {name}")
            if value is not None and value < 0:
                raise ValueError(f"kinetics {name} must be non-negative when present")
            object.__setattr__(self, name, value)
        object.__setattr__(self, "level", _kinetics_finite(self.level, "kinetics level"))
        object.__setattr__(self, "level_z", _kinetics_finite(self.level_z, "kinetics level_z"))
        horizons = tuple(sorted(dict(self.velocity)))
        if any(
            isinstance(horizon, bool) or not isinstance(horizon, int) or horizon <= 0
            for horizon in horizons
        ):
            raise ValueError("kinetics horizons must be positive integers of seconds")
        for name in ("velocity", "velocity_z", "acceleration"):
            object.__setattr__(
                self, name, _kinetics_horizon_map(getattr(self, name), horizons, name)
            )
        counts = dict(self.velocity_baseline_samples)
        if counts and tuple(sorted(counts)) != horizons:
            raise ValueError(
                "kinetics velocity_baseline_samples must carry exactly the declared horizons"
            )
        for horizon in horizons:
            count = counts.get(horizon, 0)
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise ValueError(
                    "kinetics velocity_baseline_samples must be non-negative integers"
                )
            counts[horizon] = count
        object.__setattr__(self, "velocity_baseline_samples", MappingProxyType(counts))
        reasons = tuple(self.insufficient_history)
        if any(not isinstance(reason, str) or not reason.strip() for reason in reasons):
            raise ValueError("kinetics insufficient_history entries must be non-empty strings")
        object.__setattr__(self, "insufficient_history", reasons)

    @property
    def horizons(self) -> Tuple[int, ...]:
        return tuple(sorted(self.velocity))

    def payload(self) -> dict:
        return {
            "series": self.series,
            "basis": self.basis,
            "unit": self.unit,
            "level": self.level,
            "level_z": self.level_z,
            "velocity": {str(key): value for key, value in sorted(self.velocity.items())},
            "velocity_z": {str(key): value for key, value in sorted(self.velocity_z.items())},
            "acceleration": {
                str(key): value for key, value in sorted(self.acceleration.items())
            },
            "independent_samples": self.independent_samples,
            "max_gap_seconds": self.max_gap_seconds,
            "span_seconds": self.span_seconds,
            "required_seconds": self.required_seconds,
            "bars_available": self.bars_available,
            "bars_required": self.bars_required,
            "z_baseline_samples": self.z_baseline_samples,
            "velocity_baseline_samples": {
                str(key): value
                for key, value in sorted(self.velocity_baseline_samples.items())
            },
            "insufficient_history": list(self.insufficient_history),
        }

    @classmethod
    def from_payload(cls, payload: Mapping) -> "KineticsReading":
        values = dict(payload)
        for name in ("velocity", "velocity_z", "acceleration"):
            values[name] = {int(key): value for key, value in dict(values[name]).items()}
        values["velocity_baseline_samples"] = {
            int(key): int(value)
            for key, value in dict(values.get("velocity_baseline_samples", {})).items()
        }
        values["insufficient_history"] = tuple(values.get("insufficient_history", ()))
        return cls(**values)


@dataclass(frozen=True)
class KineticsFacts:
    """Per-timeframe kinetics of every measured series (U4).

    One fact per timeframe, because a horizon means a DURATION and each timeframe reads that
    duration through its own lens (1m = execution, 5m = trigger, 15m = setup, 1h = structure,
    4h = regime). The tick series are shared across timeframes and differ only in which horizons
    are asked of them — that IS the "TF별로 데이터를 어떻게 활용할지" the owner asked for.

    ``horizon_seconds`` / ``z_window_seconds`` are recorded on the fact, not merely applied: a
    later pooled measurement over two frames whose horizon policy differed would otherwise compare
    two different statistics, and neither number is recoverable once the frame is gone (the same
    argument ``BarFlowFacts`` records ``delta_z_baseline_bars`` for).
    """

    timeframe: "Timeframe"
    horizon_seconds: Tuple[int, ...]
    z_window_seconds: int
    readings: Mapping[str, KineticsReading]
    formula_version: str = KINETICS_FACT_VERSION
    cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST

    def __post_init__(self) -> None:
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("kinetics facts timeframe must be a Timeframe")
        horizons = tuple(self.horizon_seconds)
        if not horizons or any(
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
            for value in horizons
        ):
            raise ValueError("kinetics horizons must be positive integers of seconds")
        if any(left >= right for left, right in zip(horizons, horizons[1:])):
            raise ValueError("kinetics horizons must be strictly ascending")
        if (
            isinstance(self.z_window_seconds, bool)
            or not isinstance(self.z_window_seconds, int)
            or self.z_window_seconds <= 0
        ):
            raise ValueError("kinetics z_window_seconds must be a positive integer")
        readings = dict(self.readings)
        for name, reading in readings.items():
            if not isinstance(reading, KineticsReading):
                raise ValueError("kinetics readings values must be KineticsReading")
            if reading.series != name:
                raise ValueError("kinetics reading key must match its series name")
            if reading.horizons != horizons:
                raise ValueError("kinetics reading horizons must match the declared horizons")
        version = self.formula_version.strip()
        cutoff = self.cutoff_policy.strip()
        if not version or not cutoff:
            raise ValueError("kinetics facts formula_version and cutoff_policy must be non-empty")
        object.__setattr__(self, "horizon_seconds", horizons)
        object.__setattr__(self, "readings", MappingProxyType(readings))
        object.__setattr__(self, "formula_version", version)
        object.__setattr__(self, "cutoff_policy", cutoff)

    def member(self, member: str) -> Optional[float]:
        """One declared organ member's value, or ``None`` when that reading abstained.

        Raises for a member this fact structurally cannot carry (unknown series/reading, or a
        horizon this timeframe does not measure) — an undeclared member is a wiring error, and
        returning ``None`` for it would be indistinguishable from "measured but absent"
        (fail-closed, the same stance as :meth:`TrendFacts.ema`).
        """
        error = kinetics_member_error(member)
        if error is not None:
            raise ValueError(f"unsupported kinetics organ member '{member}': {error}")
        series, reading_name = member.split(".", 1)
        reading = self.readings.get(series)
        if reading is None:
            return None
        if "@" not in reading_name:
            return getattr(reading, reading_name)
        name, _, horizon = reading_name.partition("@")
        seconds = int(horizon)
        if seconds not in self.horizon_seconds:
            raise ValueError(
                f"kinetics facts carry no {seconds}s horizon on {self.timeframe.value}"
            )
        return getattr(reading, name)[seconds]

    def payload(self) -> dict:
        return {
            "timeframe": self.timeframe.value,
            "horizon_seconds": list(self.horizon_seconds),
            "z_window_seconds": self.z_window_seconds,
            "formula_version": self.formula_version,
            "cutoff_policy": self.cutoff_policy,
            "readings": {
                name: reading.payload() for name, reading in sorted(self.readings.items())
            },
        }

    @classmethod
    def from_payload(cls, payload: Mapping) -> "KineticsFacts":
        values = dict(payload)
        return cls(
            timeframe=Timeframe(values["timeframe"]),
            horizon_seconds=tuple(int(value) for value in values["horizon_seconds"]),
            z_window_seconds=int(values["z_window_seconds"]),
            readings={
                name: KineticsReading.from_payload(reading)
                for name, reading in dict(values["readings"]).items()
            },
            formula_version=values.get("formula_version", KINETICS_FACT_VERSION),
            cutoff_policy=values.get("cutoff_policy", DERIVED_FACT_CUTOFF_LATEST),
        )


@dataclass(frozen=True)
class BookLevel:
    price: float
    quantity: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("book price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("book quantity must be finite and positive")


def _strictly_descending(levels: Tuple[BookLevel, ...]) -> bool:
    return all(left.price > right.price for left, right in zip(levels, levels[1:]))


def _strictly_ascending(levels: Tuple[BookLevel, ...]) -> bool:
    return all(left.price < right.price for left, right in zip(levels, levels[1:]))


@dataclass(frozen=True)
class OrderBookSnapshot:
    last_update_id: int
    bids: Tuple[BookLevel, ...]
    asks: Tuple[BookLevel, ...]
    # Local wall-clock instant the book was received (the fetcher stamps it from
    # ``TransportResponse.received_time``). A shadow fill anchors its acceptance and
    # lookahead guard to this real receive time — never a re-labelled tick clock — so a
    # book that arrived AFTER a decision cannot masquerade as coincident with it. Left
    # ``None`` only by non-fill producers that never feed the lookahead-sensitive fill path;
    # the fill assembler fails closed on a ``None`` here. The WS diff-stream view
    # (``observe/orderbook.LocalOrderBook.view``) leaves it ``None`` by default and stamps it
    # only when its caller supplies the LOCAL receipt of the last applied diff — the D6 depth
    # census does, because it grades staleness; nothing on the fill path reads that view today.
    received_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        if self.last_update_id < 0:
            raise ValueError("last_update_id must be non-negative")
        if not _strictly_descending(self.bids):
            raise ValueError("bids must be strictly descending and unique")
        if not _strictly_ascending(self.asks):
            raise ValueError("asks must be strictly ascending and unique")
        if self.bids and self.asks and self.bids[0].price >= self.asks[0].price:
            raise ValueError("crossed order book")
        if self.received_at is not None:
            _aware(self.received_at, "received_at")


#: Which book an OBI census measured — see ``OrderBookImbalanceFact.source``.
OBI_SOURCES = frozenset({"rest_depth", "local_book", "none"})
OBI_BOOK_KINDS = frozenset({"partial_snapshot", "incremental_local_book", "unavailable"})
OBI_SYNC_STATES = frozenset(
    {"snapshot_only", "empty", "buffering", "synced", "gapped", "resyncing", "unavailable"}
)


@dataclass(frozen=True)
class OrderBookImbalanceFact:
    """Sign-free D6 depth census fact over one symmetric mid-price band."""

    symbol: str
    usable: bool
    reason: str
    formula_version: str
    window_bps: float
    bid_notional: Optional[float]
    ask_notional: Optional[float]
    imbalance: Optional[float]
    spread_bps: Optional[float]
    bid_levels: int
    ask_levels: int
    last_update_id: Optional[int]
    received_at: Optional[datetime]
    available_at: datetime
    fresh_until: Optional[datetime]
    requested_limit: int = 100
    bid_band_covered: bool = False
    ask_band_covered: bool = False
    # PROVENANCE (2026-09-05 quant REFUTE S3-3 → 대표님 지시로 생산자에 추가): which book this
    # census measured. ``rest_depth`` = the REST ``depth`` photograph (``requested_limit`` levels),
    # ``local_book`` = the synchronized public diff-stream book (full depth; ``requested_limit`` is
    # then only the REST fallback size, not what was measured), ``none`` = no book at all (fetch
    # failed). Before this field a consumer could only GUESS from ``bid_levels > requested_limit``.
    source: str = "rest_depth"
    book_kind: str = "partial_snapshot"
    sync_state: str = "snapshot_only"
    gap_count: int = 0
    resync_count: int = 0
    coverage: str = "symmetric_price_band"
    reception_status: ReceptionStatus = ReceptionStatus.DELIVERED

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        reason = self.reason.strip()
        version = self.formula_version.strip()
        if not symbol or not reason or not version:
            raise ValueError("OBI symbol, reason and formula_version must be non-empty")
        if self.source not in OBI_SOURCES:
            raise ValueError(f"OBI source must be one of {sorted(OBI_SOURCES)}")
        if self.book_kind not in OBI_BOOK_KINDS:
            raise ValueError(f"OBI book_kind must be one of {sorted(OBI_BOOK_KINDS)}")
        if self.sync_state not in OBI_SYNC_STATES:
            raise ValueError(f"OBI sync_state must be one of {sorted(OBI_SYNC_STATES)}")
        if not self.coverage.strip():
            raise ValueError("OBI coverage must be non-empty")
        if not isinstance(self.reception_status, ReceptionStatus):
            object.__setattr__(
                self, "reception_status", ReceptionStatus(self.reception_status)
            )
        if not math.isfinite(self.window_bps) or self.window_bps <= 0:
            raise ValueError("OBI window_bps must be finite and positive")
        for name in (
            "bid_levels",
            "ask_levels",
            "requested_limit",
            "gap_count",
            "resync_count",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"OBI {name} must be an integer")
        if min(self.bid_levels, self.ask_levels, self.gap_count, self.resync_count) < 0 or self.requested_limit <= 0:
            raise ValueError("OBI level counts must be non-negative")
        if not isinstance(self.bid_band_covered, bool) or not isinstance(
            self.ask_band_covered, bool
        ):
            raise ValueError("OBI band coverage flags must be bools")
        _aware(self.available_at, "available_at")
        if self.received_at is not None:
            _aware(self.received_at, "received_at")
        if self.fresh_until is not None:
            _aware(self.fresh_until, "fresh_until")
        if self.last_update_id is not None and (
            isinstance(self.last_update_id, bool)
            or not isinstance(self.last_update_id, int)
            or self.last_update_id < 0
        ):
            raise ValueError("OBI last_update_id must be a non-negative integer")
        numeric = (self.bid_notional, self.ask_notional, self.imbalance, self.spread_bps)
        if any(value is not None and not math.isfinite(value) for value in numeric):
            raise ValueError("OBI numeric values must be finite or None")
        if self.imbalance is not None and not -1.0 <= self.imbalance <= 1.0:
            raise ValueError("OBI imbalance must be in [-1, 1]")
        if self.bid_notional is not None and self.bid_notional < 0:
            raise ValueError("OBI bid_notional must be non-negative")
        if self.ask_notional is not None and self.ask_notional < 0:
            raise ValueError("OBI ask_notional must be non-negative")
        if self.spread_bps is not None and self.spread_bps < 0:
            raise ValueError("OBI spread_bps must be non-negative")
        if (
            self.received_at is not None
            and self.fresh_until is not None
            and self.fresh_until < self.received_at
        ):
            raise ValueError("OBI fresh_until cannot precede received_at")
        if self.usable:
            if any(value is None for value in numeric):
                raise ValueError("usable OBI fact requires every numeric value")
            if self.received_at is None or self.fresh_until is None or self.last_update_id is None:
                raise ValueError("usable OBI fact requires sequence and freshness coordinates")
            if self.available_at != self.received_at:
                raise ValueError("REST OBI availability must equal physical receive time")
            if self.reason != "observed":
                raise ValueError("usable OBI reason must be observed")
            if not self.bid_band_covered or not self.ask_band_covered:
                raise ValueError("usable OBI requires full symmetric-band coverage")
            if (self.bid_notional or 0.0) + (self.ask_notional or 0.0) <= 0.0:
                raise ValueError("usable OBI requires positive total notional")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "formula_version", version)


@dataclass(frozen=True)
class PublicAggregateTrade:
    """One ``/fapi/v1/aggTrades`` row — Binance 의 100ms 압축 체결 (maker 캠페인 슬라이스 A).

    개별 프린트(:class:`~auto_trade.execution.shadow.PublicTrade`)와 **다른 계약**이다
    (설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §② — 1개 프린트로 포장 기각):
    같은 가격·같은 taker 방향의 100ms 체결 묶음이라 ①aggressor 방향(``buyer_is_maker``)이
    큐 차감 판정에 필수고(LONG bid 는 seller-taker 만, SHORT ask 는 buyer-taker 만 큐를
    먹는다) ②``first_trade_id..last_trade_id`` 범위 안의 내부 순서는 소실돼 있다(cancel
    race 는 보수 방향으로만 판정 가능). ``aggregate_id`` 연속성이 tape 무결성의 축.
    """

    symbol: str
    aggregate_id: int
    first_trade_id: int
    last_trade_id: int
    price: float
    quantity: float
    event_time: datetime
    #: True = 매수자가 maker = **매도자가 taker** (seller-aggressor).
    buyer_is_maker: bool
    source: str = "binance_usdm_public_rest"
    market: str = "usdm_futures"
    available_at: Optional[datetime] = None
    #: Binance nq: quantity excluding RPI trades. Missing is NOT an observed zero.
    normal_quantity: Optional[float] = None
    reception_basis: str = "request_response"

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("aggregate trade symbol must be non-empty")
        object.__setattr__(self, "symbol", symbol)
        for name in ("aggregate_id", "first_trade_id", "last_trade_id"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if self.last_trade_id < self.first_trade_id:
            raise ValueError("last_trade_id cannot precede first_trade_id")
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("aggregate trade price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("aggregate trade quantity must be finite and positive")
        if self.normal_quantity is not None and (
            isinstance(self.normal_quantity, bool)
            or not isinstance(self.normal_quantity, (int, float))
            or not math.isfinite(self.normal_quantity)
            or not 0 <= self.normal_quantity <= self.quantity
        ):
            raise ValueError("normal_quantity must be finite and in [0, quantity]")
        _aware(self.event_time, "event_time")
        if not isinstance(self.buyer_is_maker, bool):
            raise ValueError("buyer_is_maker must be a boolean")
        validate_source_identity(
            "aggregate_trade", source=self.source, market=self.market
        )
        if self.available_at is not None:
            _aware(self.available_at, "available_at")
        if self.reception_basis not in ("request_response", "archive_event_time_assumed"):
            raise ValueError("unsupported aggregate reception_basis")

    @property
    def queue_quantity(self) -> float:
        """Visible-book model volume; legacy q is an assumption when nq is absent."""
        return self.quantity if self.normal_quantity is None else self.normal_quantity

    @property
    def queue_quantity_basis(self) -> str:
        return "legacy_total_quantity_assumed" if self.normal_quantity is None else "non_rpi_quantity"


_NO_TREND_FACTS: Mapping[Timeframe, "TrendFacts"] = MappingProxyType({})
_NO_BAR_FLOW_FACTS: Mapping[Timeframe, "BarFlowFacts"] = MappingProxyType({})
_NO_RANGE_VOL_FACTS: Mapping[Timeframe, "RangeVolFacts"] = MappingProxyType({})
_NO_KINETICS_FACTS: Mapping[Timeframe, "KineticsFacts"] = MappingProxyType({})
_NO_KLINES_RECEIVED: Mapping[Timeframe, datetime] = MappingProxyType({})


@dataclass(frozen=True)
class FundingSettlementFact:
    """One venue-published funding charge with its exact charge mark and knowledge clock."""

    settlement_at: datetime
    funding_rate: float
    mark_price: float
    available_at: datetime
    source: str = "binance_usdm_funding_history"

    def __post_init__(self) -> None:
        _aware(self.settlement_at, "settlement_at")
        _aware(self.available_at, "available_at")
        if self.available_at + timedelta(seconds=FUTURE_SKEW_TOLERANCE_SECONDS) < self.settlement_at:
            raise ValueError("funding settlement cannot be available before its event")
        if not math.isfinite(self.funding_rate):
            raise ValueError("funding_rate must be finite")
        if not math.isfinite(self.mark_price) or self.mark_price <= 0:
            raise ValueError("mark_price must be finite and positive")
        source = self.source.strip()
        if not source:
            raise ValueError("source must be non-empty")
        object.__setattr__(self, "source", source)

    @property
    def digest(self) -> str:
        encoded = json.dumps(
            {
                "settlement_at": self.settlement_at.isoformat(),
                "funding_rate": self.funding_rate,
                "mark_price": self.mark_price,
                "source": self.source,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FundingScheduleFact:
    """Venue funding cadence anchored to the newest published settlement.

    Binance's public ``fundingInfo`` response carries the current per-symbol interval but no
    source event clock.  ``available_at`` is therefore the physical response clock, while
    ``anchor_settlement_at`` is an exact event from ``fundingRate`` history.  Consumers may use
    the pair to enumerate settlements that *should* exist; they must never invent a rate or mark.
    """

    interval_hours: int
    anchor_settlement_at: datetime
    available_at: datetime
    historical_settlements: Tuple[datetime, ...] = ()
    source: str = "binance_usdm_funding_info"

    def __post_init__(self) -> None:
        if isinstance(self.interval_hours, bool) or not isinstance(self.interval_hours, int):
            raise ValueError("funding interval_hours must be an integer")
        if not 1 <= self.interval_hours <= 24:
            raise ValueError("funding interval_hours must be in [1, 24]")
        _aware(self.anchor_settlement_at, "anchor_settlement_at")
        _aware(self.available_at, "available_at")
        normalized_history = tuple(self.historical_settlements)
        if any(item.tzinfo is None or item.utcoffset() is None for item in normalized_history):
            raise ValueError("historical funding settlements must be timezone-aware")
        if tuple(sorted(set(normalized_history))) != normalized_history:
            raise ValueError("historical funding settlements must be unique and ascending")
        if normalized_history and normalized_history[-1] != self.anchor_settlement_at:
            raise ValueError("funding schedule anchor must equal the newest historical settlement")
        object.__setattr__(self, "historical_settlements", normalized_history)
        source = self.source.strip()
        if not source:
            raise ValueError("source must be non-empty")
        object.__setattr__(self, "source", source)

    @property
    def digest(self) -> str:
        encoded = json.dumps(
            {
                "interval_hours": self.interval_hours,
                "anchor_settlement_at": self.anchor_settlement_at.isoformat(),
                "historical_settlements": tuple(
                    item.isoformat() for item in self.historical_settlements
                ),
                "source": self.source,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def expected_between(self, opened_at: datetime, closed_at: datetime) -> Tuple[datetime, ...]:
        """Enumerate venue boundaries in ``[opened_at, closed_at]`` without pricing them.

        Historical boundaries come from the exact funding-history response, so a past cadence
        change is never rewritten using today's interval.  The current interval is used only to
        project forward from the newest published settlement.  Legacy/test facts without a
        history retain the former single-cadence behavior but are not produced by the live source.
        """
        _aware(opened_at, "opened_at")
        _aware(closed_at, "closed_at")
        if closed_at < opened_at:
            raise ValueError("closed_at cannot precede opened_at")
        if self.historical_settlements:
            if self.historical_settlements[0] > opened_at:
                raise ValueError("funding history does not cover the position open time")
            expected = [
                item
                for item in self.historical_settlements
                if opened_at <= item <= closed_at
            ]
            step = timedelta(hours=self.interval_hours)
            boundary = self.historical_settlements[-1] + step
            for _ in range(4096):
                if boundary > closed_at:
                    break
                expected.append(boundary)
                boundary += step
            else:  # pragma: no cover - defensive bound
                raise ValueError("funding schedule exceeds supported forward horizon")
            return tuple(expected)
        step = timedelta(hours=self.interval_hours)
        boundary = self.anchor_settlement_at
        # One public history page supplies far more than a normal paper-shadow holding horizon,
        # but keep malformed/extreme inputs bounded and fail loudly rather than loop forever.
        for _ in range(4096):
            if boundary < opened_at:
                boundary += step
                break
            boundary -= step
        else:  # pragma: no cover - defensive bound
            raise ValueError("funding schedule exceeds supported history horizon")
        expected: list[datetime] = []
        for _ in range(4096):
            if boundary > closed_at:
                break
            expected.append(boundary)
            boundary += step
        else:  # pragma: no cover - defensive bound
            raise ValueError("funding schedule exceeds supported forward horizon")
        return tuple(expected)


@dataclass(frozen=True)
class SymbolSnapshot:
    frame_id: str
    symbol: str
    captured_at: datetime
    coherent_watermark: datetime
    fields: Mapping[str, Observed[object]]
    candles: Mapping[Timeframe, Tuple[CandleBar, ...]]
    data_health: DataHealth
    market_conditions: MarketConditionSet
    # ── Additive derived direction block (DC-4, optional, default absent) ──────
    # One :class:`TrendFacts` per timeframe the snapshot carries candles for, derived by
    # ``observe/builder.py`` from the SAME watermark-truncated closed window stored above
    # (so a consumer can never read a stack computed over a different window than the bars
    # it sees). Additive with an empty default: every pre-DC-4 construction stays valid and
    # an empty mapping means "this producer did not derive them", never "flat trend".
    # NOT part of the frame_id fingerprint — see the rationale in builder.py's identity dict.
    trend_facts: Mapping[Timeframe, "TrendFacts"] = _NO_TREND_FACTS
    # ── Additive derived order-flow block (DC-2, optional, default absent) ─────
    # One :class:`BarFlowFacts` per timeframe with candles, derived by ``observe/builder.py`` from the
    # SAME watermark-truncated closed window as ``trend_facts`` above (same mount contract, same
    # anti-lookahead guarantee) out of the DC-1 per-bar taker aggregates. Additive with an empty
    # default: an empty mapping means "this producer did not derive them", never "balanced flow".
    # Also OUTSIDE the frame_id fingerprint (same rationale as the trend block).
    bar_flow_facts: Mapping[Timeframe, "BarFlowFacts"] = _NO_BAR_FLOW_FACTS
    # ── Additive derived range-volatility block (S1a, optional, default absent) ─
    # One :class:`RangeVolFacts` per timeframe with candles, derived by ``observe/builder.py`` from the
    # SAME watermark-truncated closed window as the two blocks above (same mount contract, same
    # anti-lookahead guarantee) out of the bars' own OHLC. Additive with an empty default: an empty
    # mapping means "this producer did not derive them", never "a calm tape".
    # Also OUTSIDE the frame_id fingerprint (same rationale as the trend block).
    range_vol_facts: Mapping[Timeframe, "RangeVolFacts"] = _NO_RANGE_VOL_FACTS
    # ── Additive derived kinetics block (U4, optional, default absent) ─────────
    # One :class:`KineticsFacts` per timeframe the horizon policy covers, derived by
    # ``observe/builder.py`` from the SAME watermark-truncated closed window as the three blocks
    # above PLUS the point-in-time tick history the caller supplied (flow-observation rows whose
    # ``available_at`` precedes this frame's decision instant — never a fresh fetch). Additive with
    # an empty default: an empty mapping means "this producer did not derive them", never
    # "nothing is moving". Also OUTSIDE the frame_id fingerprint (same rationale as the trend
    # block): it is a pure function of already-hashed candles plus PIT history, so hashing it
    # would add zero discriminating power while breaking byte-identity with every prior frame_id.
    kinetics_facts: Mapping[Timeframe, "KineticsFacts"] = _NO_KINETICS_FACTS
    # ── Per-timeframe kline transport receive clock (optional, default absent) ─
    # The instant each closed window was RECEIVED. It is the producer's half of the admission
    # bound the builder already truncates on (``candle_admission_bound``) — carried here so a
    # consumer can ask the same question the builder answered: "at the moment this window was
    # observable, was its newest closed bar the current one?". Without it, freshness could only be
    # judged against ``captured_at`` (read AFTER every later field GET), which charges the frame's
    # own assembly latency to the market data. An absent entry means "this producer supplied no
    # transport clock", never "received now" — the watermark alone then bounds admission, which is
    # byte-identical to the pre-2026-09 behaviour. Deliberately OUTSIDE the frame_id fingerprint:
    # a transport clock is not market data, and ``captured_at`` already discriminates two frames
    # over the same window.
    klines_received_times: Mapping[Timeframe, datetime] = _NO_KLINES_RECEIVED
    funding_settlements: Tuple[FundingSettlementFact, ...] = ()
    funding_schedule: Optional[FundingScheduleFact] = None
    orderbook_imbalance: Optional[OrderBookImbalanceFact] = None
    source_availability: Tuple[SourceAvailability, ...] = ()
    market_evidence: Optional[MarketEvidenceState] = None

    def __post_init__(self) -> None:
        frame_id = self.frame_id.strip()
        if not frame_id:
            raise ValueError("frame_id must be non-empty")
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol must be non-empty")
        _aware(self.captured_at, "captured_at")
        _aware(self.coherent_watermark, "coherent_watermark")
        if any(item.available_at > self.captured_at for item in self.source_availability):
            raise ValueError("source availability cannot follow snapshot capture")
        if self.market_evidence is not None and (
            self.market_evidence.symbol != symbol or self.market_evidence.as_of > self.captured_at
        ):
            raise ValueError("market evidence must match snapshot symbol and cutoff")
        object.__setattr__(self, "source_availability", tuple(self.source_availability))
        if self.captured_at < self.coherent_watermark:
            raise ValueError("captured_at cannot precede coherent_watermark")
        if self.market_conditions.entered_at > self.captured_at:
            raise ValueError("market condition entered_at cannot follow captured_at")
        cascade = self.market_conditions.liquidation_cascade
        if cascade is not None:
            cascade.validate_as_of(self.captured_at)
            if cascade.observation is not None:
                if cascade.observation.symbol != symbol:
                    raise ValueError("condition witness symbol must match snapshot")

        copied_fields = dict(self.fields)
        if any(not name.strip() for name in copied_fields):
            raise ValueError("field names must be non-empty")
        # R6 불변식: a HEALTHY snapshot must not carry a field whose event_time is
        # unknown (temporally unverifiable) or later than captured_at plus the shared
        # future-skew tolerance (lookahead). Candles are truncated to the watermark;
        # fields are point-in-time, so coherence is enforced against captured_at
        # (+skew, same constant the quality contract accepts as normal clock skew).
        if self.data_health.state is DataHealthState.HEALTHY:
            no_lookahead_boundary = self.captured_at + timedelta(
                seconds=FUTURE_SKEW_TOLERANCE_SECONDS
            )
            for name, observed in copied_fields.items():
                event_time = observed.meta.event_time
                if event_time is None or event_time > no_lookahead_boundary:
                    raise ValueError(
                        f"healthy snapshot field '{name}' violates the no-lookahead "
                        "boundary: event_time must be known and at most captured_at "
                        f"+ {FUTURE_SKEW_TOLERANCE_SECONDS}s future-skew tolerance"
                    )
        copied_candles = {timeframe: tuple(series) for timeframe, series in self.candles.items()}
        copied_received = dict(self.klines_received_times)
        for timeframe, received in copied_received.items():
            if not isinstance(timeframe, Timeframe):
                raise ValueError("klines_received_times keys must be Timeframe")
            _aware(received, "klines_received_time")
        for timeframe, series in copied_candles.items():
            # Validate on the SAME bound the builder truncated with, not the watermark alone:
            # ``strategy/requirements.py`` measures candle freshness from this instant, so an
            # inconsistent construction (a bar newer than its own window's receive clock) must be
            # rejected here rather than surfacing later as a negative age.
            validate_closed_candles(
                series,
                watermark=candle_admission_bound(
                    self.coherent_watermark, copied_received.get(timeframe)
                ),
            )

        copied_trend = dict(self.trend_facts)
        for timeframe, facts in copied_trend.items():
            if not isinstance(facts, TrendFacts):
                raise ValueError("trend_facts values must be TrendFacts")
            if timeframe not in copied_candles:
                raise ValueError(
                    f"trend_facts carry timeframe '{timeframe.value}' with no candles"
                )

        copied_flow = dict(self.bar_flow_facts)
        for timeframe, flow_facts in copied_flow.items():
            if not isinstance(flow_facts, BarFlowFacts):
                raise ValueError("bar_flow_facts values must be BarFlowFacts")
            if timeframe not in copied_candles:
                raise ValueError(
                    f"bar_flow_facts carry timeframe '{timeframe.value}' with no candles"
                )

        copied_range_vol = dict(self.range_vol_facts)
        for timeframe, range_vol_facts in copied_range_vol.items():
            if not isinstance(range_vol_facts, RangeVolFacts):
                raise ValueError("range_vol_facts values must be RangeVolFacts")
            if timeframe not in copied_candles:
                raise ValueError(
                    f"range_vol_facts carry timeframe '{timeframe.value}' with no candles"
                )

        copied_kinetics = dict(self.kinetics_facts)
        for timeframe, kinetics_facts in copied_kinetics.items():
            if not isinstance(kinetics_facts, KineticsFacts):
                raise ValueError("kinetics_facts values must be KineticsFacts")
            if kinetics_facts.timeframe is not timeframe:
                raise ValueError("kinetics_facts key must match the fact's own timeframe")
            if timeframe not in copied_candles:
                raise ValueError(
                    f"kinetics_facts carry timeframe '{timeframe.value}' with no candles"
                )

        copied_funding = tuple(self.funding_settlements)
        if tuple(sorted(copied_funding, key=lambda item: item.settlement_at)) != copied_funding:
            raise ValueError("funding_settlements must be ordered by settlement_at")
        if len({item.digest for item in copied_funding}) != len(copied_funding):
            raise ValueError("funding_settlements must be unique")
        if any(item.available_at > self.captured_at for item in copied_funding):
            raise ValueError("funding settlement cannot be known after snapshot capture")
        if self.funding_schedule is not None:
            if not isinstance(self.funding_schedule, FundingScheduleFact):
                raise ValueError("funding_schedule must be FundingScheduleFact")
            if self.funding_schedule.available_at > self.captured_at:
                raise ValueError("funding schedule cannot be known after snapshot capture")
        if self.orderbook_imbalance is not None:
            if not isinstance(self.orderbook_imbalance, OrderBookImbalanceFact):
                raise ValueError("orderbook_imbalance must be an OrderBookImbalanceFact")
            if self.orderbook_imbalance.symbol != symbol:
                raise ValueError("orderbook_imbalance symbol differs from snapshot")
            if self.orderbook_imbalance.available_at > self.captured_at:
                raise ValueError("orderbook_imbalance is future-dated")

        object.__setattr__(self, "frame_id", frame_id)
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "fields", MappingProxyType(copied_fields))
        object.__setattr__(self, "candles", MappingProxyType(copied_candles))
        object.__setattr__(self, "trend_facts", MappingProxyType(copied_trend))
        object.__setattr__(self, "bar_flow_facts", MappingProxyType(copied_flow))
        object.__setattr__(self, "range_vol_facts", MappingProxyType(copied_range_vol))
        object.__setattr__(self, "kinetics_facts", MappingProxyType(copied_kinetics))
        object.__setattr__(
            self, "klines_received_times", MappingProxyType(copied_received)
        )
        object.__setattr__(self, "funding_settlements", copied_funding)

    def candle_observed_at(self, timeframe: Timeframe) -> datetime:
        """The instant this timeframe's closed window was observable (its admission bound).

        Every bar in ``candles[timeframe]`` closed at or before this instant (the invariant above
        enforces it), so it is the point-in-time reference a freshness judgment must use. Consumers
        that measure age from ``captured_at`` instead charge the frame's own assembly latency to
        the market data.
        """
        return candle_admission_bound(
            self.coherent_watermark, self.klines_received_times.get(timeframe)
        )
