"""Binance Vision public archive over HTTPS: sequential GET client and bucket listing (PLAN I21 C20-01 · I23 C30-04).

**Endpoints (public GET only)**: objects at ``https://data.binance.vision/<key>`` and the public bucket listing the
site itself reads (``BUCKET_URL`` of https://data.binance.vision/index.html =
``https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix=…``). Any other host or scheme is
refused before a request is built; no account, order or signed endpoint exists here. HTTP = stdlib urllib,
sequential, retry with exponential backoff on 429/5xx and transport errors, a descriptive User-Agent.

Split out of :mod:`crypto_etl.sources.binance_vision` (2026-09-25, 500-line file limit) without behaviour change;
that module re-exports these names for ``crypto_etl lake`` and its tests.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib.metadata
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, TypeVar

OBJECT_URL = "https://data.binance.vision"
LISTING_URL = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ALLOWED_HOSTS = frozenset({"data.binance.vision", "s3-ap-northeast-1.amazonaws.com"})
USER_AGENT = f"crypto_etl/{importlib.metadata.version('crypto-python')} (CRYPTO_PROJECT v3 H1 lake; public archive GET only)"
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
_S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_CHUNK = 1 << 20
T = TypeVar("T")


class ArchiveError(Exception):
    """A request, listing, checksum or manifest problem; the command stops (exit 2)."""


class ArchiveClient:
    """Sequential GET of public archive objects with retry/backoff (``open_url`` is injectable for tests)."""

    def __init__(
        self,
        open_url: Callable[..., Any] = urllib.request.urlopen,
        *,
        retries: int = 4,
        backoff_s: float = 2.0,
        timeout_s: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._open_url, self._retries, self._backoff_s, self._timeout_s, self._sleep = open_url, retries, backoff_s, timeout_s, sleep

    def fetch_bytes(self, url: str) -> tuple[bytes, dict[str, str]]:
        return self._with_retries(url, lambda response: (response.read(), dict(response.headers)))

    def fetch_to_file(self, url: str, path: Path) -> tuple[str, int, dict[str, str]]:
        """Streams the object into ``path``; returns (sha256, bytes, headers)."""

        def copy(response: Any) -> tuple[str, int, dict[str, str]]:
            digest, size = hashlib.sha256(), 0
            with open(path, "wb") as target:
                for chunk in iter(lambda: response.read(_CHUNK), b""):
                    digest.update(chunk)
                    target.write(chunk)
                    size += len(chunk)
                target.flush()
                os.fsync(target.fileno())
            return digest.hexdigest(), size, dict(response.headers)

        return self._with_retries(url, copy)

    def _with_retries(self, url: str, action: Callable[[Any], T]) -> T:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
            raise ArchiveError(f"{url}: only https GET of {sorted(ALLOWED_HOSTS)} is allowed")
        request = urllib.request.Request(url, method="GET", headers={"User-Agent": USER_AGENT})
        for attempt in range(self._retries + 1):
            try:
                with self._open_url(request, timeout=self._timeout_s) as response:
                    return action(response)
            except urllib.error.HTTPError as error:
                if error.code not in RETRY_STATUS or attempt == self._retries:
                    raise ArchiveError(f"{url}: HTTP {error.code}") from error
            except (OSError, http.client.HTTPException) as error:  # URLError, timeouts, resets, incomplete reads
                if attempt == self._retries:
                    raise ArchiveError(f"{url}: {error}") from error
            self._sleep(self._backoff_s * 2**attempt)
        raise ArchiveError(f"{url}: retries exhausted")


@dataclass(frozen=True)
class ListedObject:
    key: str
    size: int
    last_modified: str


def fetch_listing(client: ArchiveClient, prefix: str, marker: str | None = None) -> list[ListedObject]:
    """Every key under ``prefix`` (after ``marker``) from the public bucket listing, following truncation."""
    objects: list[ListedObject] = []
    while True:
        query = {"delimiter": "/", "prefix": prefix} | ({} if marker is None else {"marker": marker})
        body, _ = client.fetch_bytes(f"{LISTING_URL}?{urllib.parse.urlencode(query)}")
        tree, page = _read_listing_page(prefix, body)
        objects.extend(page)
        if tree.findtext(f"{_S3}IsTruncated") != "true":
            return objects
        if not page:
            raise ArchiveError(f"listing {prefix}: truncated page without keys")
        marker = tree.findtext(f"{_S3}NextMarker") or page[-1].key


def _read_listing_page(prefix: str, body: bytes) -> tuple[ET.Element, list[ListedObject]]:
    try:
        tree = ET.fromstring(body)
        page = [
            ListedObject(item.findtext(f"{_S3}Key"), int(item.findtext(f"{_S3}Size")), item.findtext(f"{_S3}LastModified"))
            for item in tree.iter(f"{_S3}Contents")
        ]
    except (ET.ParseError, TypeError, ValueError) as error:
        raise ArchiveError(f"listing {prefix}: not an S3 ListBucketResult ({error})") from error
    if any(not item.key or not item.last_modified for item in page):
        raise ArchiveError(f"listing {prefix}: an entry without Key or LastModified")
    return tree, page
