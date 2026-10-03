"""Alternative.me public path allowlist: guard tests never use the network."""

import pytest

from crypto_etl.sources import alternative_me


def test_allowed_fng_path_passes_path_guard():
    alternative_me._check_allowed("/fng/")


@pytest.mark.parametrize("path", ["/orders", "/accounts", "/fng/../orders", "fng/", ""])
def test_private_or_malformed_paths_are_refused(path):
    with pytest.raises(alternative_me.AlternativeMeError):
        alternative_me._check_allowed(path)


def test_disallowed_path_is_refused_before_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite disallowed path")

    monkeypatch.setattr(alternative_me.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(alternative_me.AlternativeMeError):
        alternative_me.fetch_json("/accounts", {})
