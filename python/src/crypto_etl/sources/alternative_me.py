"""Alternative.me Fear & Greed public read-only client (public GET only)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_ROOT = "https://api.alternative.me"
USER_AGENT = "crypto-etl/0.1 (research; read-only)"
ALLOWED_PATH_PREFIXES = ("/fng/",)
REQUEST_SPACING_S = 0.2  # unverified initial: polite spacing; endpoint rate guidance not confirmed.


class AlternativeMeError(RuntimeError):
    """A refused or failed Alternative.me request."""


def _check_allowed(path: str) -> None:
    parts = path.split("/")
    if (not path.startswith("/") or ".." in parts or "." in parts or "?" in path or "#" in path
            or not any(path.startswith(prefix) for prefix in ALLOWED_PATH_PREFIXES)):
        raise AlternativeMeError(f"path {path!r} is not in ALLOWED_PATH_PREFIXES")


def fetch_json(path: str, params: dict[str, str], *, timeout_s: float = 30.0, attempts: int = 3) -> Any:
    """Fetch an allowed public endpoint; reject every other path before opening a socket."""
    _check_allowed(path)
    query = urllib.parse.urlencode(params)
    url = f"{API_ROOT}{path}?{query}" if query else f"{API_ROOT}{path}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    body = b""
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                body = response.read()
            break
        except urllib.error.HTTPError as error:
            detail = error.read()[:200].decode("utf-8", "replace")
            raise AlternativeMeError(f"Alternative.me {path}: HTTP {error.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt == attempts:
                raise AlternativeMeError(f"Alternative.me {path}: {type(error).__name__} after {attempts} attempts") from None
            time.sleep(3.0 * attempt)
        finally:
            time.sleep(REQUEST_SPACING_S)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise AlternativeMeError(f"Alternative.me {path}: body is not JSON") from None


def fetch_fear_greed() -> list[dict[str, Any]]:
    """Fetch the complete daily Fear & Greed history from the public endpoint."""
    document = fetch_json("/fng/", {"limit": "0", "format": "json"})
    if not isinstance(document, dict) or not isinstance(document.get("data"), list):
        raise AlternativeMeError("Alternative.me fng: payload has no data list")
    metadata = document.get("metadata")
    if isinstance(metadata, dict) and metadata.get("error"):
        raise AlternativeMeError(f"Alternative.me fng: API error {metadata['error']!r}")
    return document["data"]
