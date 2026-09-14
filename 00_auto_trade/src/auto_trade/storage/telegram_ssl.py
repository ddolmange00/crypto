"""SSL context for Telegram HTTPS (api.telegram.org).

On some Windows hosts the *default* OpenSSL trust store fails Telegram with
``CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`` while
the Mozilla CA bundle shipped by ``certifi`` verifies cleanly. That is an
environment/trust-store issue (often extra intermediaries in the system store),
not a reason to disable TLS verification.

Policy:
  * Prefer ``certifi`` CA file when importable.
  * Fall back to ``ssl.create_default_context()`` if certifi is absent.
  * Never use an unverified context.
  * Optional override: env ``CRYPTO_TELEGRAM_CA_FILE`` / ``SSL_CERT_FILE`` absolute
    path to a PEM bundle (operator-supplied corporate CA if needed).
"""

from __future__ import annotations

import logging
import os
import ssl
from functools import lru_cache
from pathlib import Path
from typing import Optional
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


def _cafile_override() -> Optional[str]:
    for key in ("CRYPTO_TELEGRAM_CA_FILE", "SSL_CERT_FILE"):
        raw = (os.environ.get(key) or "").strip()
        if not raw:
            continue
        path = Path(raw)
        if path.is_file():
            return str(path)
        logger.warning("telegram SSL CA override %s=%r is not a file — ignoring", key, raw)
    return None


@lru_cache(maxsize=1)
def telegram_ssl_context() -> ssl.SSLContext:
    """Return a verifying SSLContext for Telegram Bot API calls."""
    override = _cafile_override()
    if override is not None:
        ctx = ssl.create_default_context(cafile=override)
        logger.info("telegram SSL: using CA override file")
        return ctx
    try:
        import certifi

        ctx = ssl.create_default_context(cafile=certifi.where())
        logger.info("telegram SSL: using certifi CA bundle")
        return ctx
    except Exception as exc:  # noqa: BLE001 — missing certifi is non-fatal
        logger.warning(
            "telegram SSL: certifi unavailable (%s) — falling back to system default context",
            type(exc).__name__,
        )
        return ssl.create_default_context()


def telegram_urlopen(request: Request, timeout_seconds: float) -> bytes:
    """``urlopen`` with the Telegram SSL context (shared by notify + desk)."""
    with urlopen(request, timeout=timeout_seconds, context=telegram_ssl_context()) as response:  # nosec B310
        return response.read()


__all__ = ["telegram_ssl_context", "telegram_urlopen"]
