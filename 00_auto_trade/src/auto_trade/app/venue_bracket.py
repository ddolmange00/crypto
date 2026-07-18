"""Static config-derived venue bracket adapter (VenueBracketPort) — I-4a.

``leverageBracket`` is a SIGNED Binance endpoint (no public unauthenticated GET — outside the
observe transport allowlist), so there is no live producer. Until a real per-notional-tier
bracket source exists this adapter serves ONE static, conservative :class:`VenueBracket` per
configured symbol so the entry lane's ``VenueBracketPort`` (``app/entry_execution.py:118-121``)
is satisfiable offline.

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

from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Mapping

from auto_trade.infra.config import VENUE_MAX_NOTIONAL_KEY, RuntimeConfig
from auto_trade.risk.models import VenueBracket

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


def config_bracket_version(config: RuntimeConfig) -> str:
    """Deterministic bracket version for a config (published to authority by the assembly)."""
    if not isinstance(config, RuntimeConfig):
        raise TypeError("config must be a RuntimeConfig")
    return f"config-bracket:{config.digest}"


class ConfigVenueBracketPort:
    """Static per-symbol conservative ``VenueBracketPort`` derived from RuntimeConfig."""

    def __init__(
        self,
        config: RuntimeConfig,
        *,
        ttl: timedelta = _DEFAULT_BRACKET_TTL,
        max_leverage: int = _CONSERVATIVE_MAX_LEVERAGE,
        max_notional: float | None = None,
        maintenance_margin_rate_by_symbol: Mapping[str, float] = _MEASURED_MMR_BY_SYMBOL,
        fallback_maintenance_margin_rate: float = _CONSERVATIVE_FALLBACK_MMR,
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
        )


__all__ = ["ConfigVenueBracketPort", "config_bracket_version"]
