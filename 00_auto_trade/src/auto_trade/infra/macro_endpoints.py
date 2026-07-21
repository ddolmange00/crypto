"""Read-only endpoint allowlist for the O6 macro-context feeds (Stage 1).

WHY THIS IS SEPARATE FROM ``infra/endpoints.py``
================================================
``infra/endpoints.py`` pins the *credential-free* public Binance market-data hosts,
and ``infra/market_data.py`` forbids any request that carries a credential parameter
(``api_key``/``apikey``/``signature``/…). That contract is load-bearing for the 실거래
영구 차단 guarantee and must never be relaxed.

The macro feeds (Finnhub ETF quotes, FRED daily series) are the opposite shape: they
are **third-party market-data APIs that require a query-string key**. Mixing them into
the Binance allowlist would force a hole in the credential guard. So they live here, on
their own allowlist, with their own transport (``observe/sources/macro_transport.py``),
and this module is the SSOT that pins:

  * exactly two external hosts (Finnhub, FRED) — no exchange host may appear here,
  * a small set of read-only GET paths (quote / earnings calendar / FRED observations),
  * the *name* of the credential query parameter each host expects (``token`` for
    Finnhub, ``api_key`` for FRED) — the value is never stored here; it is injected at
    fetch time from ``os.getenv`` by the transport and redacted from every log line.

There is deliberately **no order / account / signing surface** — every path is a public
GET against a data vendor, and the transport re-validates host + path + method before a
byte reaches the wire. These keys are DATA-READ keys for third-party vendors; they are
not exchange credentials and grant no trading capability.

FRED HOST REGRESSION LOCK (2026-07-21)
======================================
V2 called ``api.fred.stlouisfed.org`` — a host that does NOT exist (NXDOMAIN) — and its
fetch swallowed the failure to ``None``, so ``yield_pressure`` was silently NEUTRAL
forever. The correct host is ``api.stlouisfed.org`` with the ``/fred/...`` path prefix
(verified HTTP 200 in the design probe). That exact host is pinned below so the typo can
never recur, and the collector surfaces a dead feed as ``MacroFreshness.DEAD`` (a logged
alert state) instead of silent ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Tuple


# Public data-vendor hosts. NO exchange host may ever be added here — the macro transport
# is a separate network surface from the exchange market-data transport by design.
FINNHUB_HOST = "finnhub.io"
FRED_HOST = "api.stlouisfed.org"

FINNHUB_BASE_URL = f"https://{FINNHUB_HOST}"
FRED_BASE_URL = f"https://{FRED_HOST}"


@dataclass(frozen=True)
class MacroHost:
    """One allowlisted macro data host: its base URL, GET paths, and key-param name."""

    key: str
    base_url: str
    netloc: str
    credential_param: str
    paths: frozenset


_FINNHUB = MacroHost(
    key="finnhub",
    base_url=FINNHUB_BASE_URL,
    netloc=FINNHUB_HOST,
    # Finnhub authenticates data reads with a ``token`` query parameter.
    credential_param="token",
    paths=frozenset(
        {
            "/api/v1/quote",  # ETF proxy quotes (SPY/QQQ/UUP/TLT/VIXY) — {c,d,dp,h,l,o,pc,t}
            "/api/v1/calendar/earnings",  # crypto-correlated tickers (MSTR/COIN/MARA/RIOT)
            "/api/v1/news",  # crypto headline feed (category=crypto) — DISPLAY-ONLY observation
        }
    ),
)

_FRED = MacroHost(
    key="fred",
    base_url=FRED_BASE_URL,
    netloc=FRED_HOST,
    # FRED authenticates with an ``api_key`` query parameter.
    credential_param="api_key",
    paths=frozenset(
        {
            "/fred/series/observations",  # daily macro series (DGS10, VIXCLS, …)
        }
    ),
)

_HOSTS: Mapping[str, MacroHost] = MappingProxyType({_FINNHUB.key: _FINNHUB, _FRED.key: _FRED})

# The credential-parameter names the transport injects — reused as a "must never appear in
# the caller-supplied params" guard so a caller can never smuggle a second key or override
# the injected one.
_CREDENTIAL_PARAM_NAMES = frozenset(host.credential_param for host in _HOSTS.values())


def macro_host(host_key: str) -> MacroHost:
    """Return the allowlisted :class:`MacroHost` for ``host_key`` (``"finnhub"``/``"fred"``)."""
    try:
        return _HOSTS[host_key]
    except KeyError:
        raise ValueError(f"unknown macro host key: {host_key!r}") from None


def host_keys() -> Tuple[str, ...]:
    return tuple(_HOSTS.keys())


def credential_param_names() -> frozenset:
    return _CREDENTIAL_PARAM_NAMES


__all__ = [
    "FINNHUB_BASE_URL",
    "FINNHUB_HOST",
    "FRED_BASE_URL",
    "FRED_HOST",
    "MacroHost",
    "credential_param_names",
    "host_keys",
    "macro_host",
]
