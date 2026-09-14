"""Read-only endpoint allowlist for the Deribit options-chain feed (GEX observation).

WHY A THIRD ALLOWLIST MODULE
============================
The two existing allowlists have contracts that this feed fits NEITHER of:

  * ``infra/endpoints.py`` + ``infra/market_data.py`` pin the Binance public USD-M host and its
    exact market-data paths. Deribit paths cannot be added there without widening the one
    allowlist that the 실거래 영구 차단 guard re-validates against.
  * ``infra/macro_endpoints.py`` is for data VENDORS that require a query-string key, and its
    docstring states the load-bearing rule "NO exchange host may ever be added here" — putting an
    exchange host on a credential-ATTACHING transport is exactly the hole that rule exists to
    prevent.

Deribit's options data is the opposite shape from both: an EXCHANGE host, but strictly
key-less/unauthenticated public GET. So it gets its own tiny allowlist and its own transport
(``observe/sources/deribit_transport.py``) which can attach no credential at all — there is no
credential parameter, no signing, no header injection, and no private path reachable from here.

STRUCTURAL GUARANTEE (not a comment — enforced at import)
========================================================
Two checks run at import time, and either one raises :class:`RuntimeError` so a bad allowlist
cannot even be loaded:

  1. every path must start with ``/api/v2/public/`` — Deribit's account/order methods live under
     ``/api/v2/private/...``, so this closes the order surface;
  2. no path may contain an ``auth``/``token`` segment. THE PREFIX CHECK ALONE IS NOT ENOUGH:
     Deribit's credential-exchange methods are ``/api/v2/public/auth``,
     ``/api/v2/public/exchange_token`` and ``/api/v2/public/fork_token`` — they sit UNDER
     ``public/`` and would sail past a prefix-only guard. Those endpoints mint bearer tokens, i.e.
     they are the on-ramp to the private surface, so they are denied by segment name.

``tests/auto_trade/storage/test_deribit_endpoints.py`` locks both invariants, including a mutation
test that tampers with the allowlist and re-imports to prove the guards actually execute.
"""

from __future__ import annotations


# Production host. Deribit's test environment (``test.deribit.com``) is deliberately absent: V3 has
# no testnet adapter of any kind (구조확정 4, binance_virtual 은퇴 2026-07-17).
DERIBIT_HOST = "www.deribit.com"
DERIBIT_BASE_URL = f"https://{DERIBIT_HOST}"

# The mandatory prefix — the reason no private/order path can live in this module.
_PUBLIC_PREFIX = "/api/v2/public/"
# Segment names that mint or exchange credentials even though they live under ``public/``
# (``auth``, ``exchange_token``, ``fork_token``). Matched per path SEGMENT with substring checks on
# the segment itself, so ``exchange_token`` and ``fork_token`` are both caught by ``token``.
_DENIED_SEGMENT_SUBSTRINGS = ("auth", "token")

# Option chain quotes: open_interest, mark_iv, underlying_price (the expiry's forward),
# interest_rate and creation_timestamp for every listed instrument of one currency, in ONE GET.
BOOK_SUMMARY_PATH = "/api/v2/public/get_book_summary_by_currency"
# Authoritative instrument geometry: strike, expiration_timestamp, option_type, contract_size.
# Joined to the book summary by instrument_name so strike/expiry are never inferred by parsing an
# instrument-name string.
INSTRUMENTS_PATH = "/api/v2/public/get_instruments"
# Spot index (``btc_usd`` / ``eth_usd``) — the reference price GEX and the gamma-flip grid anchor
# on. The per-expiry ``underlying_price`` is a forward, not spot, so it cannot serve this role.
INDEX_PRICE_PATH = "/api/v2/public/get_index_price"

PUBLIC_GET_PATHS = frozenset({BOOK_SUMMARY_PATH, INSTRUMENTS_PATH, INDEX_PRICE_PATH})


def is_allowlisted_path(path: str) -> bool:
    """True only for an exact member of :data:`PUBLIC_GET_PATHS` (no prefix matching)."""
    return path in PUBLIC_GET_PATHS


def assert_read_only_allowlist(paths) -> None:
    """Raise :class:`RuntimeError` unless every path is a public, non-credential read path.

    Exposed (not inlined) so a mutation test can feed it a tampered set and prove the guard
    actually rejects — a guard that is only ever called with the good set is untested.
    """
    for path in paths:
        if not path.startswith(_PUBLIC_PREFIX):
            raise RuntimeError(
                f"deribit allowlist may only contain {_PUBLIC_PREFIX!r} paths; got {path!r}"
            )
        for segment in path[len(_PUBLIC_PREFIX):].split("/"):
            lowered = segment.strip().lower()
            if any(denied in lowered for denied in _DENIED_SEGMENT_SUBSTRINGS):
                raise RuntimeError(
                    "deribit allowlist may not contain a credential-minting endpoint "
                    f"(auth/token segment); got {path!r}"
                )


# Import-time enforcement — the allowlist cannot even be loaded if it violates either rule.
assert_read_only_allowlist(PUBLIC_GET_PATHS)


__all__ = [
    "BOOK_SUMMARY_PATH",
    "DERIBIT_BASE_URL",
    "DERIBIT_HOST",
    "INDEX_PRICE_PATH",
    "INSTRUMENTS_PATH",
    "PUBLIC_GET_PATHS",
    "assert_read_only_allowlist",
    "is_allowlisted_path",
]
