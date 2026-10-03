"""DefiLlama public path allowlist: guard tests never use the network."""

import pytest

from crypto_etl.sources import defillama


def test_allowed_stablecoin_path_passes_path_guard():
    defillama._check_allowed("/stablecoincharts/all")


@pytest.mark.parametrize("path", ["/orders", "/accounts", "/stablecoincharts/../orders", "stablecoincharts/all", ""])
def test_private_or_malformed_paths_are_refused(path):
    with pytest.raises(defillama.DefiLlamaError):
        defillama._check_allowed(path)


def test_disallowed_path_is_refused_before_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite disallowed path")

    monkeypatch.setattr(defillama.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(defillama.DefiLlamaError):
        defillama.fetch_json("/accounts")
