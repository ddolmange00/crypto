"""Pinned, credential-free Hyperliquid public-data endpoints.

Only the stats snapshots and ``POST /info`` are represented here.  The trading
endpoint (``/exchange``) is deliberately absent and callers cannot supply an
arbitrary path.
"""

from __future__ import annotations

HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"
HYPERLIQUID_LEADERBOARD_URL = (
    "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
)
HYPERLIQUID_VAULTS_URL = "https://stats-data.hyperliquid.xyz/Mainnet/vaults"

# Read-only types used by the wallet cohort and instrument catalogue.  Adding a
# type is a security-sensitive change because the transport rejects everything
# outside this set before opening the socket.
HYPERLIQUID_INFO_TYPES = frozenset(
    {
        "allPerpMetas",
        "clearinghouseState",
        "metaAndAssetCtxs",
        "perpCategories",
        "perpConciseAnnotations",
        "perpDexs",
        "portfolio",
        "userFillsByTime",
        "vaultDetails",
    }
)

__all__ = [
    "HYPERLIQUID_INFO_TYPES",
    "HYPERLIQUID_INFO_URL",
    "HYPERLIQUID_LEADERBOARD_URL",
    "HYPERLIQUID_VAULTS_URL",
]
