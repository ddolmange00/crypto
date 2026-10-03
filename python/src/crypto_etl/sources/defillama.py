"""DefiLlama stablecoin public read-only client (public GET only)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

API_ROOT = "https://stablecoins.llama.fi"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
ALLOWED_PATH_PREFIXES = ("/stablecoincharts/",)
REQUEST_SPACING_S = 0.2  # unverified initial: polite spacing; endpoint rate guidance not confirmed.


class DefiLlamaError(RuntimeError):
    """A refused or failed DefiLlama request."""


def _check_allowed(path: str) -> None:
    parts = path.split("/")
    if (not path.startswith("/") or ".." in parts or "." in parts or "?" in path or "#" in path
            or not any(path.startswith(prefix) for prefix in ALLOWED_PATH_PREFIXES)):
        raise DefiLlamaError(f"path {path!r} is not in ALLOWED_PATH_PREFIXES")


def fetch_json(path: str, *, timeout_s: float = 30.0, attempts: int = 3) -> Any:
    """Fetch an allowed public endpoint; reject every other path before opening a socket."""
    _check_allowed(path)
    request = urllib.request.Request(f"{API_ROOT}{path}", headers={"User-Agent": USER_AGENT})
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                body = response.read()
            break
        except urllib.error.HTTPError as error:
            detail = error.read()[:200].decode("utf-8", "replace")
            raise DefiLlamaError(f"DefiLlama {path}: HTTP {error.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise DefiLlamaError(f"DefiLlama {path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
        finally:
            time.sleep(REQUEST_SPACING_S)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise DefiLlamaError(f"DefiLlama {path}: body is not JSON") from None


def fetch_stablecoin_charts() -> list[dict[str, Any]]:
    """Fetch all stablecoin aggregate chart rows from the public endpoint."""
    document = fetch_json("/stablecoincharts/all")
    if not isinstance(document, list):
        raise DefiLlamaError("DefiLlama stablecoincharts/all: payload is not a list")
    return document
