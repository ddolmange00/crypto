"""Deribit client allowlist guard (PLAN I38-e C90-22; STRATEGY §2 "public market-data GET… allowlist"). Pure (no
network): every method this module can call is checked against :data:`ALLOWED_METHODS` before any socket opens."""

from __future__ import annotations

import pytest

from crypto_etl.sources import deribit


def test_allowed_methods_are_not_refused_before_the_network_call():
    for method in deribit.ALLOWED_METHODS:
        deribit._check_allowed(method)  # no exception


@pytest.mark.parametrize(
    "method",
    [
        "private/buy",
        "private/sell",
        "private/edit",
        "private/cancel",
        "private/cancel_all",
        "private/get_position",
        "private/get_account_summary",
        "public/auth",
        "",
    ],
)
def test_private_and_unknown_methods_are_refused(method):
    with pytest.raises(deribit.DeribitError):
        deribit._check_allowed(method)


def test_fetch_json_refuses_before_opening_a_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite a disallowed method")

    monkeypatch.setattr(deribit.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(deribit.DeribitError):
        deribit.fetch_json("private/buy", {})
