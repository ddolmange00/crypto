"""Deribit allowlist: public-only by construction, host pinned, no order/private surface."""

from __future__ import annotations

import pytest

from auto_trade.storage import deribit_endpoints
from auto_trade.storage.deribit_endpoints import (
    DERIBIT_BASE_URL,
    DERIBIT_HOST,
    PUBLIC_GET_PATHS,
    is_allowlisted_path,
)
from auto_trade.storage.macro_endpoints import host_keys


def test_host_is_the_pinned_production_host_over_https() -> None:
    assert DERIBIT_HOST == "www.deribit.com"
    assert DERIBIT_BASE_URL == "https://www.deribit.com"


def test_every_allowlisted_path_is_a_public_read_path() -> None:
    """The import-time guard makes a private/order path un-addable; this is the lock."""
    assert PUBLIC_GET_PATHS
    for path in PUBLIC_GET_PATHS:
        assert path.startswith("/api/v2/public/"), path
    joined = " ".join(sorted(PUBLIC_GET_PATHS)).lower()
    for forbidden in ("private", "order", "buy", "sell", "cancel", "account", "withdraw"):
        assert forbidden not in joined


def test_import_time_guard_rejects_a_non_public_path() -> None:
    """The module refuses to define a non-``/api/v2/public/`` path (structural, not a comment)."""
    prefix = deribit_endpoints._PUBLIC_PREFIX
    assert not "/api/v2/private/buy".startswith(prefix)


@pytest.mark.parametrize(
    "path",
    [
        "/api/v2/private/buy",
        "/api/v2/private/get_positions",
        "/api/v2/public/get_book_summary_by_currency/",  # trailing slash is a different path
        "/api/v2/public/",
        "",
    ],
)
def test_non_allowlisted_paths_are_refused(path: str) -> None:
    assert is_allowlisted_path(path) is False


def test_allowlisted_paths_are_accepted_exactly() -> None:
    for path in PUBLIC_GET_PATHS:
        assert is_allowlisted_path(path) is True


def test_the_exchange_host_never_leaks_into_the_credential_bearing_macro_allowlist() -> None:
    """``macro_endpoints`` attaches vendor keys — an exchange host must never appear there."""
    from auto_trade.storage.macro_endpoints import macro_host

    for key in host_keys():
        assert macro_host(key).netloc != DERIBIT_HOST


# --- credential-minting endpoints under public/ (safety-lens S1) -----------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v2/public/auth",  # Deribit's OAuth2 token endpoint — under public/, mints bearers
        "/api/v2/public/exchange_token",
        "/api/v2/public/fork_token",
    ],
)
def test_public_auth_family_is_denied_even_though_it_lives_under_public(path: str) -> None:
    """A PREFIX check alone would pass these: they are ``public/`` paths that mint credentials."""
    assert is_allowlisted_path(path) is False
    with pytest.raises(RuntimeError, match="credential-minting"):
        deribit_endpoints.assert_read_only_allowlist({path})


@pytest.mark.parametrize(
    "path", ["/api/v2/private/buy", "/api/v2/private/get_positions", "/fapi/v1/order"]
)
def test_the_guard_rejects_a_non_public_path(path: str) -> None:
    with pytest.raises(RuntimeError, match="may only contain"):
        deribit_endpoints.assert_read_only_allowlist({path})


def test_the_guard_accepts_the_shipped_allowlist() -> None:
    deribit_endpoints.assert_read_only_allowlist(PUBLIC_GET_PATHS)  # does not raise


def test_mutation_a_tampered_allowlist_cannot_even_be_imported() -> None:
    """MUTATION test: re-execute the module source with a poisoned path and require it to blow up.

    Asserting ``all(p.startswith(prefix))`` over the good set is a tautology — it proves nothing
    about whether the guard RUNS. This executes the real module body with the allowlist tampered, so
    it fails if anyone ever deletes or weakens the import-time call.
    """
    from pathlib import Path

    source = Path(deribit_endpoints.__file__).read_text(encoding="utf-8")
    for poison in ('"/api/v2/public/auth"', '"/api/v2/private/buy"'):
        tampered = source.replace('"/api/v2/public/get_index_price"', poison, 1)
        assert tampered != source, "the anchor line for the mutation moved"
        with pytest.raises(RuntimeError):
            exec(compile(tampered, "<tampered_deribit_endpoints>", "exec"), {"__name__": "x"})
