"""Config-derived venue bracket adapter (VenueBracketPort) — I-4a + the ADD-1 quantity filters.

``leverageBracket`` is a SIGNED Binance endpoint (no public unauthenticated GET — outside the
observe transport allowlist), so there is no live producer. Until a real per-notional-tier
bracket source exists this adapter serves ONE static, conservative :class:`VenueBracket` per
configured symbol so the entry lane's ``VenueBracketPort`` (``app/entry_execution.py:118-121``)
is satisfiable offline.

The ORDER QUANTITY FILTERS on that bracket (``step_size`` / ``min_quantity`` / ``min_notional``,
ADD-1 2026-07-27) are a different story: ``/fapi/v1/exchangeInfo`` IS a public unauthenticated GET
and is already on the transport allowlist (``infra/market_data.py``), so those values have a real
live source. :func:`fetch_venue_quantity_filters` reads it ONCE at composition and the parsed map is
injected here; any failure (no network, a malformed body, a symbol the venue does not list) falls
back per-symbol to :data:`_MEASURED_QUANTITY_FILTERS`, a MEASURED snapshot (see its provenance
note) — never to a permissive guess. The fetch stays at composition, never inside
:meth:`ConfigVenueBracketPort.current`, because ``current`` is called on the risk path of every entry
and manage tick and must not do I/O.

D-6 (2026-09-05) adds ``PRICE_FILTER.tickSize`` to that same parse — the venue's PRICE grid, which
the row already carried and nobody read. It is COLLECTED here and reachable through
:func:`resolve_venue_quantity_filters`, but it is NOT yet wired to a consumer, and that is a
deliberate stop rather than an oversight: the only tick reference in the tree is
``levels/config.LevelConfig.tick_size`` (a hardcoded 0.01 for every symbol, with ZERO readers —
``levels/round_grid.py``:47-50 records the decision not to consume it). Feeding it per-symbol means
a per-symbol ``LevelConfig``, and ``LevelConfig.fingerprint`` is stamped into every ``LevelBook``,
``VolumeProfile`` and naked-POC record as ``config_fingerprint`` — i.e. replay identity — while
``app/bootstrap.py``:924 deliberately builds ONE shared instance so the scan and manage lanes cannot
fingerprint-drift (``app/manage_execution.py``:1076-1084). That is a replay/SSOT decision, not a
data-collection one, so it is surfaced for the owner instead of being made here.

Values are STATIC CONSERVATIVE placeholders — paper-tuning targets, NOT a performance claim;
the real per-tier venue bracket is a follow-up slice:
  * ``margin_mode`` is fixed ``"isolated"`` — the risk engine only accepts isolated brackets
    (``risk/models.py:357-364`` ``VenueBracket.usable``), matching the runtime's isolated
    posture.
  * ``maintenance_margin_rate`` uses the V2 demo-fapi measured table (CLAUDE.md
    ``CRYPTO_LIQ_GATE_MMR_BY_SYMBOL``: BTC 0.004 / ETH 0.005 / SOL 0.010 / XRP 0.006) with a
    conservative fallback (``CRYPTO_LIQ_GATE_MMR=0.01``) for a symbol with no measured row.
  * ``maintenance_amount`` is 0.0 — the most conservative choice (the notional offset only
    REDUCES required maintenance margin, so omitting it maximizes the liquidation buffer;
    ``risk/liquidation.py:46-52``).
  * ``max_leverage`` is a conservative venue cap; the risk engine independently floors
    leverage at ``RiskLimits.max_leverage`` and the liquidation buffer
    (``risk/liquidation.py:35``), so this bracket cap never over-permits.

The bracket ``version`` is derived deterministically from the RuntimeConfig
(``config_bracket_version``). I-4b publish obligation: the loop assembly MUST publish this
SAME string to the authority ``bracket_version`` — ``VenueBracket.usable`` requires
``bracket.version == portfolio.bracket_version``, so the two must be wired from this single
source or every bracket reads stale and entries fail closed.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Iterable, Mapping, Optional

from auto_trade.storage.config import VENUE_MAX_NOTIONAL_KEY, RuntimeConfig
from auto_trade.storage.market_data import PublicMarketDataRequestBuilder
from auto_trade.risk.models import VenueBracket

logger = logging.getLogger(__name__)

#: The allowlisted public exchange-metadata path (``infra/market_data._PUBLIC_REST_PATHS``).
EXCHANGE_INFO_PATH = "/fapi/v1/exchangeInfo"

# V2 demo-fapi measured maintenance-margin-rate table (see module docstring for provenance).
_MEASURED_MMR_BY_SYMBOL: Mapping[str, float] = MappingProxyType(
    {
        "BTCUSDT": 0.004,
        "ETHUSDT": 0.005,
        "SOLUSDT": 0.010,
        "XRPUSDT": 0.006,
    }
)
# Conservative fallback for a configured symbol with no measured row (V2 CRYPTO_LIQ_GATE_MMR).
_CONSERVATIVE_FALLBACK_MMR: float = 0.01
# Conservative static venue-cap placeholders (paper-tuning targets). max_leverage sits above
# the RiskLimits policy cap (default 10) so venue policy never binds before the risk engine's
# own leverage floor. ``_CONSERVATIVE_MAX_NOTIONAL`` is the consumer-side *default* for the
# ``venue.max_notional_usdt`` NUMERIC_TUNING dial (config owns only the key + bounds) — a
# placeholder single-tier cap, NOT the real per-tier bracket. It rarely binds in practice: the
# risk engine's ``RiskLimits.max_symbol_notional_fraction`` (default 2.0 of equity) is the
# leading notional constraint that binds first. LATENT (tier-MMR, quant): this flat cap carries
# ONE ``maintenance_margin_rate``, so once a position's notional crosses a real venue tier
# (e.g. tier-1 ~50k USDT) the flat MMR understates the tiered MMR — the real per-tier bracket
# slice MUST select ``maintenance_margin_rate`` by notional tier, not serve one flat rate up to
# this cap.
_CONSERVATIVE_MAX_LEVERAGE: int = 20
_CONSERVATIVE_MAX_NOTIONAL: float = 1_000_000.0
# Refresh window: the adapter stamps as_of=now and expires_at=now+ttl; usable() is checked at
# the same tick clock (entry_execution.py:401), so any positive ttl satisfies the freshness
# window. Kept short so a future live producer's staleness contract stays conservative.
_DEFAULT_BRACKET_TTL = timedelta(minutes=5)


@dataclass(frozen=True)
class VenueQuantityFilter:
    """One symbol's exchange order-quantity grid (LOT_SIZE + MARKET_LOT_SIZE + MIN_NOTIONAL).

    ``step_size`` / ``min_quantity`` take the CONSERVATIVE (larger) of the LOT_SIZE and
    MARKET_LOT_SIZE filters, so ONE filter set is valid for both order kinds.

    DELIBERATE OVER-RESTRICTION (FIX-C, codex S3 — availability, not safety). The risk-increasing lanes
    submit MARKET orders today (``OrderKind.MARKET`` in ``app/entry_service`` and the 08 ADD lane), for
    which MARKET_LOT_SIZE is the authoritative filter; taking the max of both can therefore refuse a
    size a MARKET order would have accepted. That is accepted because:
      * it is measurably INERT on the live book — on all six CORE_SYMBOLS the two filters were
        IDENTICAL at the 2026-07-27 read (LOT_SIZE == MARKET_LOT_SIZE on step AND minQty), so the max
        is a no-op today; and
      * the error direction is a refused small order (availability), never an unsubmittable one.
    RE-CHECK MARKER: if a resting-LIMIT entry/add path is ever wired (the MK-1 family), split this into
    a per-order-kind selection instead of one max — at that point the two filters genuinely differ in
    which one applies, and keeping the max would silently under-size the LIMIT lane too.
    """

    step_size: float
    min_quantity: float
    min_notional: float
    #: PRICE_FILTER.tickSize — the venue's PRICE grid (D-6, additive 2026-09-05). The three fields
    #: above are the QUANTITY grid; the venue publishes the price grid in the same exchangeInfo row
    #: and it was simply not being read, so the only tick reference in the codebase was
    #: ``LevelConfig.tick_size``: one hardcoded 0.01 for every symbol (真 values span 0.1 for BTC to
    #: 0.0001 for XRP — three orders of magnitude).
    #:
    #: OPTIONAL BY CONSTRUCTION. A row missing PRICE_FILTER must NOT be dropped: dropping it would
    #: newly reject rows the resolver accepts today and push those symbols onto the fallback
    #: snapshot, i.e. a collection improvement would have degraded live sizing. ``None`` therefore
    #: means "the venue did not publish a usable tick for this row", never "the tick is 1.0".
    #: Consumers must treat ``None`` as unknown and fail closed on it rather than defaulting.
    tick_size: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("step_size", "min_quantity", "min_notional"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
            object.__setattr__(self, name, float(value))
        if self.tick_size is not None:
            if (
                isinstance(self.tick_size, bool)
                or not isinstance(self.tick_size, (int, float))
                or not math.isfinite(self.tick_size)
                or self.tick_size <= 0
            ):
                raise ValueError("tick_size must be finite and positive when present")
            object.__setattr__(self, "tick_size", float(self.tick_size))


# MEASURED fallback snapshot — Binance USD-M ``GET /fapi/v1/exchangeInfo``, read 2026-07-27
# (serverTime 1785088817221) for the six CORE_SYMBOLS. Each row is the exchange's own reply, not an
# estimate: LOT_SIZE.stepSize == MARKET_LOT_SIZE.stepSize == minQty on every core symbol at that
# instant, and MIN_NOTIONAL.notional is per-symbol (BTC 50 / ETH 20 / rest 5 — the flat "5.0 for
# everything" table in the retired V2 ``config/universe.py`` was already WRONG for BTC and ETH,
# which is why the live fetch is the primary source and this is only the fallback).
#
# ⚠️ A SNAPSHOT IS NOT A BOUND (FIX-B, codex S2). These are the values of ONE instant, so a venue that
# later RAISES a minimum or coarsens a step leaves this table permissive — a stale row would then admit
# an order the exchange rejects (fail-OPEN, the exact class ADD-1 exists to close). Every non-fetched
# row is therefore served through :func:`_with_fallback_headroom`; the raw table is never handed out.
_MEASURED_QUANTITY_FILTERS: Mapping[str, VenueQuantityFilter] = MappingProxyType(
    {
        "BTCUSDT": VenueQuantityFilter(step_size=0.001, min_quantity=0.001, min_notional=50.0),
        "ETHUSDT": VenueQuantityFilter(step_size=0.001, min_quantity=0.001, min_notional=20.0),
        "SOLUSDT": VenueQuantityFilter(step_size=0.01, min_quantity=0.01, min_notional=5.0),
        "XRPUSDT": VenueQuantityFilter(step_size=0.1, min_quantity=0.1, min_notional=5.0),
        "BNBUSDT": VenueQuantityFilter(step_size=0.01, min_quantity=0.01, min_notional=5.0),
        "DOGEUSDT": VenueQuantityFilter(step_size=1.0, min_quantity=1.0, min_notional=5.0),
    }
)
# A configured symbol with neither a fetched nor a measured row. Each axis is the MAXIMUM observed
# across the measured table (verified against it: coarsest step 1.0 = DOGE, largest minQty 1.0 = DOGE,
# largest minNotional 50 = BTC), so it is an ENVELOPE of the six core symbols rather than any one
# symbol's row — an unknown symbol is under-permitted rather than dust-permitted. Like every other
# non-fetched row it is additionally served with the FIX-B headroom, because an unlisted symbol is
# MORE unknown than a stale-known one, not less.
_UNLISTED_SYMBOL_FILTER = VenueQuantityFilter(
    step_size=1.0, min_quantity=1.0, min_notional=50.0
)
#: Multiplier applied to the MINIMUMS of any non-fetched (fallback) row — FIX-B, codex S2.
#:
#: DIRECTION ARGUMENT (why 2x is the safe way to be wrong): in this filter "conservative" means a
#: HIGHER minimum. Over-stating a minimum refuses a small order = availability lost; under-stating one
#: admits an order the venue rejects = an unsubmittable order in the ledger, which is the failure ADD-1
#: was written to remove. So a stale snapshot must be biased UP, never left flat. 2x is chosen as the
#: smallest multiple that covers a venue re-tier of the observed magnitude (BTC's own minNotional sits
#: at 50 against 5 for the small caps — a 10x spread across symbols, so a single re-tier step is well
#: inside 2x) while staying far below the live sizes this account trades.
#:
#: ``step_size`` is deliberately NOT multiplied: a step is a GRID, not a threshold, and doubling it
#: would quantize onto points the venue does not accept (0.002 is not a multiple of a 0.001 grid in the
#: other direction either — a coarser grid is only valid if the venue's own grid divides it, which a
#: blind 2x cannot guarantee). The doubled minimums already defend the dust direction, which is what
#: this filter is for; a genuinely coarsened step is caught by the live fetch on the next boot.
_FALLBACK_MINIMUM_HEADROOM = 2.0


def _with_fallback_headroom(row: VenueQuantityFilter) -> VenueQuantityFilter:
    """Bias a FALLBACK row's minimums upward (see :data:`_FALLBACK_MINIMUM_HEADROOM`)."""
    return VenueQuantityFilter(
        step_size=row.step_size,
        min_quantity=row.min_quantity * _FALLBACK_MINIMUM_HEADROOM,
        min_notional=row.min_notional * _FALLBACK_MINIMUM_HEADROOM,
        # ``tick_size`` is carried through unscaled and stays ``None`` for every measured row: the
        # 2026-07-27 snapshot recorded only the quantity filters, so there is no measured tick to
        # bias. A guessed tick would be worse than an absent one (it is a GRID, not a threshold —
        # the same argument that keeps ``step_size`` unmultiplied above).
        tick_size=row.tick_size,
    )


def _filter_value(entries: Iterable[Mapping[str, object]], filter_type: str, key: str) -> Optional[float]:
    """The numeric ``key`` of the named exchangeInfo filter entry, or ``None`` when absent."""
    for entry in entries:
        if not isinstance(entry, Mapping) or entry.get("filterType") != filter_type:
            continue
        raw = entry.get(key)
        if raw is None:
            return None
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) and value > 0 else None
    return None


def parse_venue_quantity_filters(
    payload: Mapping[str, object], symbols: Iterable[str]
) -> Mapping[str, VenueQuantityFilter]:
    """Parse the requested symbols' quantity filters out of an ``exchangeInfo`` body.

    A symbol is included ONLY when every required value is present and positive — a partial row is
    dropped so the caller falls back to a measured row instead of mixing a live step with a guessed
    minimum. ``step_size`` / ``min_quantity`` take the conservative max over LOT_SIZE and
    MARKET_LOT_SIZE — see :class:`VenueQuantityFilter` for the direction argument and the MK-1
    (resting-LIMIT) re-check marker.
    """
    wanted = {str(symbol).strip().upper() for symbol in symbols}
    rows = payload.get("symbols")
    if not isinstance(rows, list):
        raise ValueError("exchangeInfo payload has no symbols array")
    parsed: dict[str, VenueQuantityFilter] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        symbol = str(row.get("symbol", "")).strip().upper()
        if symbol not in wanted or symbol in parsed:
            continue
        entries = row.get("filters")
        if not isinstance(entries, list):
            continue
        lot_step = _filter_value(entries, "LOT_SIZE", "stepSize")
        lot_min = _filter_value(entries, "LOT_SIZE", "minQty")
        market_step = _filter_value(entries, "MARKET_LOT_SIZE", "stepSize")
        market_min = _filter_value(entries, "MARKET_LOT_SIZE", "minQty")
        min_notional = _filter_value(entries, "MIN_NOTIONAL", "notional")
        # D-6: the price grid rides in the same row. Deliberately NOT part of the completeness
        # test below — see ``VenueQuantityFilter.tick_size``: a row without PRICE_FILTER is still
        # a fully usable QUANTITY row, and rejecting it would turn a data-collection fix into a
        # live sizing regression.
        tick_size = _filter_value(entries, "PRICE_FILTER", "tickSize")
        steps = [value for value in (lot_step, market_step) if value is not None]
        minimums = [value for value in (lot_min, market_min) if value is not None]
        if not steps or not minimums or min_notional is None:
            continue  # incomplete row -> fall back to the measured snapshot for this symbol
        parsed[symbol] = VenueQuantityFilter(
            step_size=max(steps),
            min_quantity=max(minimums),
            min_notional=min_notional,
            tick_size=tick_size,
        )
    return parsed


def fetch_venue_quantity_filters(
    transport, symbols: Iterable[str], *, builder: Optional[PublicMarketDataRequestBuilder] = None
) -> Mapping[str, VenueQuantityFilter]:
    """ONE public GET of ``/fapi/v1/exchangeInfo`` -> the configured symbols' quantity filters.

    Credential-free and read-only: the request is built by the allowlisting
    :class:`~auto_trade.storage.market_data.PublicMarketDataRequestBuilder` (no signing, no account
    surface), exactly like every other market-data read. Called ONCE from the composition root.

    Returns an EMPTY mapping on any failure (transport error, non-200, unparseable body) rather than
    raising: the boot must not die because exchange metadata was briefly unreachable, and the caller
    resolves every missing symbol from the measured fallback. The failure is logged, never silent.
    """
    request_builder = builder or PublicMarketDataRequestBuilder.binance_usdm()
    request = request_builder.rest(EXCHANGE_INFO_PATH, {})
    try:
        response = transport.fetch(request)
        if response.status_code != 200:
            raise ValueError(f"exchangeInfo status {response.status_code}")
        payload = json.loads(response.body)
        if not isinstance(payload, Mapping):
            raise ValueError("exchangeInfo payload is not an object")
        return parse_venue_quantity_filters(payload, symbols)
    except Exception:  # noqa: BLE001 — metadata is fallback-covered; boot must not die on it
        logger.warning(
            "venue quantity filters unavailable from exchangeInfo; using the measured fallback",
            exc_info=True,
        )
        return {}


def resolve_venue_quantity_filters(
    symbols: Iterable[str],
    fetched: Optional[Mapping[str, VenueQuantityFilter]] = None,
) -> Mapping[str, VenueQuantityFilter]:
    """Per-symbol filter resolution: fetched row -> measured row -> unlisted envelope.

    Resolution is PER SYMBOL (not all-or-nothing), so one symbol missing from a live reply does not
    push the whole book onto the fallback snapshot.

    FIX-B: a LIVE row is used verbatim (it is the venue's current truth); every FALLBACK row is served
    through :func:`_with_fallback_headroom`, because a snapshot is not a bound. Falling back is
    reported at WARNING with the symbols and the effective minimums — a silent fallback would be a
    "false normal" (§3-O②), and the operator needs to know the book is running on biased metadata.
    """
    live = dict(fetched or {})
    resolved: dict[str, VenueQuantityFilter] = {}
    fell_back: list[str] = []
    for raw in symbols:
        symbol = str(raw).strip().upper()
        row = live.get(symbol)
        if row is not None:
            resolved[symbol] = row
            continue
        measured = _MEASURED_QUANTITY_FILTERS.get(symbol)
        if measured is None:
            logger.warning(
                "no venue quantity filter for %s (neither fetched nor measured); using the "
                "conservative unlisted-symbol envelope",
                symbol,
            )
            measured = _UNLISTED_SYMBOL_FILTER
        resolved[symbol] = _with_fallback_headroom(measured)
        fell_back.append(symbol)
    if fell_back:
        logger.warning(
            "venue quantity filters FELL BACK for %s — minimums biased x%.1f "
            "(effective: %s). The live /fapi/v1/exchangeInfo read did not supply these rows, so "
            "small orders are refused more readily than the venue itself would.",
            ",".join(sorted(fell_back)),
            _FALLBACK_MINIMUM_HEADROOM,
            {
                symbol: (resolved[symbol].min_quantity, resolved[symbol].min_notional)
                for symbol in sorted(fell_back)
            },
        )
    return MappingProxyType(resolved)


def config_bracket_version(config: RuntimeConfig) -> str:
    """Deterministic bracket version for a config (published to authority by the assembly)."""
    if not isinstance(config, RuntimeConfig):
        raise TypeError("config must be a RuntimeConfig")
    return f"config-bracket:{config.digest}"


class ConfigVenueBracketPort:
    """Per-symbol ``VenueBracketPort``: static leverage/MMR bracket + real venue quantity filters.

    ``quantity_filters`` is the ADD-1 order-grid source (see the module docstring): the composition
    root hands in the map :func:`resolve_venue_quantity_filters` produced from ONE boot-time
    ``exchangeInfo`` GET plus the measured fallback. Omitting it (tests, a direct construction)
    resolves purely from the measured snapshot — never from a permissive default, so the dust filter
    can never be silently disabled by a construction path.
    """

    def __init__(
        self,
        config: RuntimeConfig,
        *,
        ttl: timedelta = _DEFAULT_BRACKET_TTL,
        max_leverage: int = _CONSERVATIVE_MAX_LEVERAGE,
        max_notional: float | None = None,
        maintenance_margin_rate_by_symbol: Mapping[str, float] = _MEASURED_MMR_BY_SYMBOL,
        fallback_maintenance_margin_rate: float = _CONSERVATIVE_FALLBACK_MMR,
        quantity_filters: Optional[Mapping[str, VenueQuantityFilter]] = None,
    ) -> None:
        if not isinstance(config, RuntimeConfig):
            raise TypeError("config must be a RuntimeConfig")
        if ttl.total_seconds() <= 0:
            raise ValueError("bracket ttl must be positive")
        if isinstance(max_leverage, bool) or not isinstance(max_leverage, int) or max_leverage < 1:
            raise ValueError("max_leverage must be a positive integer")
        self._version = config_bracket_version(config)
        self._allowed_symbols = frozenset(config.symbols)  # config normalizes to upper
        self._ttl = ttl
        self._max_leverage = max_leverage
        # Resolve the notional cap from the ``venue.max_notional_usdt`` dial (unset -> the
        # conservative consumer-side default); an explicit override wins for tests. Config
        # bounds already enforce it positive; VenueBracket re-validates (_positive) too.
        self._max_notional = (
            float(max_notional)
            if max_notional is not None
            else config.numeric_tuning.get(VENUE_MAX_NOTIONAL_KEY, _CONSERVATIVE_MAX_NOTIONAL)
        )
        self._mmr_by_symbol = MappingProxyType(
            {str(key).strip().upper(): float(value)
             for key, value in maintenance_margin_rate_by_symbol.items()}
        )
        self._fallback_mmr = float(fallback_maintenance_margin_rate)
        # Resolved ONCE per port (never inside ``current`` — no I/O and no per-tick work on the risk
        # path), covering exactly the configured symbols so a lookup can never miss.
        self._quantity_filters = resolve_venue_quantity_filters(
            config.symbols, quantity_filters
        )

    @property
    def version(self) -> str:
        """The stamped bracket version — publish this same string to the authority store."""
        return self._version

    def current(self, symbol: str, now: datetime) -> VenueBracket:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        normalized = symbol.strip().upper()
        if normalized not in self._allowed_symbols:
            # Fail closed: brackets exist only for configured symbols (symbol restriction).
            raise ValueError(f"symbol not configured for bracket: {symbol}")
        maintenance_margin_rate = self._mmr_by_symbol.get(normalized, self._fallback_mmr)
        quantity_filter = self._quantity_filters[normalized]
        return VenueBracket(
            symbol=normalized,
            version=self._version,
            max_notional=self._max_notional,
            max_leverage=self._max_leverage,
            maintenance_margin_rate=maintenance_margin_rate,
            maintenance_amount=0.0,
            margin_mode="isolated",
            as_of=now,
            expires_at=now + self._ttl,
            step_size=quantity_filter.step_size,
            min_quantity=quantity_filter.min_quantity,
            min_notional=quantity_filter.min_notional,
        )


__all__ = [
    "EXCHANGE_INFO_PATH",
    "ConfigVenueBracketPort",
    "VenueQuantityFilter",
    "config_bracket_version",
    "fetch_venue_quantity_filters",
    "parse_venue_quantity_filters",
    "resolve_venue_quantity_filters",
]
