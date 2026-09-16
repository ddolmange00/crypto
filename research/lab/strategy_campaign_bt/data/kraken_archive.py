"""Kraken archive handle — read-only/immutable RAW source contract.

The archive (research/lab/Kraken_OHLCVT.zip) is NEVER modified by any code in
this package. Every accessor opens it read-only; writers for manifests and
derived identities live outside the archive path.
"""
from __future__ import annotations

import hashlib
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

LAB_DIR = Path(__file__).resolve().parents[1]  # strategy_campaign_bt
RESEARCH_LAB_DIR = Path(__file__).resolve().parents[2]  # research/lab
ARCHIVE_PATH = RESEARCH_LAB_DIR / "Kraken_OHLCVT.zip"

SOURCE = "Kraken"
EXCHANGE = "kraken"
INSTRUMENT = "spot"  # archive holds spot markets only; no perp/funding/OI

#: Native Kraken OHLC timeframes present in the archive, in minutes.
NATIVE_TF_MINUTES = (1, 5, 15, 30, 60, 240, 720, 1440)

#: Research-supported timeframes. 3m/2h/6h have no native file and are
#: deterministically resampled from a lower native TF (provenance recorded).
SUPPORTED_TF_MINUTES = (1, 3, 5, 15, 30, 60, 120, 240, 360, 720, 1440)
RESAMPLED_TF_MINUTES = (3, 120, 360)

#: Canonical (longest-history) spot pairs per asset.
CANONICAL_PAIRS = {
    "BTC": "XBTUSD",
    "ETH": "ETHUSD",
    "XRP": "XRPUSD",
    "SOL": "SOLUSD",
}

_HASH_CHUNK = 1 << 20


@dataclass(frozen=True)
class ArchiveStat:
    size_bytes: int
    mtime_ns: int


def archive_stat(path: Path = ARCHIVE_PATH) -> ArchiveStat:
    st = path.stat()
    return ArchiveStat(size_bytes=st.st_size, mtime_ns=st.st_mtime_ns)


def calculate_archive_sha256(path: Path = ARCHIVE_PATH) -> str:
    """Stream SHA256 of the archive bytes. Reads only, never writes."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_HASH_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def verify_archive_sha256(expected: str, path: Path = ARCHIVE_PATH) -> None:
    """Raise ValueError when the archive digest differs (tamper/corruption)."""
    actual = calculate_archive_sha256(path)
    if actual != expected:
        raise ValueError(
            f"Kraken archive SHA256 mismatch: expected {expected[:16]}…, "
            f"got {actual[:16]}…"
        )


def split_member_name(arcname: str) -> tuple[str, str | None]:
    """Split 'master_q4/<PAIR>_<TF>.csv' -> (pair, tf_token)."""
    base = arcname
    if "/" in base:
        base = base.rsplit("/", 1)[1]
    if base.endswith(".csv"):
        base = base[: -len(".csv")]
    if "_" not in base:
        return base, None
    pair, tf = base.rsplit("_", 1)
    return pair, tf


@dataclass(frozen=True)
class ArchiveMember:
    arcname: str
    pair: str
    tf_token: str | None
    size_bytes: int

    @property
    def tf_minutes(self) -> int | None:
        if self.tf_token is None or not self.tf_token.isdigit():
            return None
        return int(self.tf_token)


def list_data_members(path: Path = ARCHIVE_PATH) -> list[ArchiveMember]:
    """List NON-MACOSX csv members. Metadata only — no extraction."""
    out: list[ArchiveMember] = []
    with zipfile.ZipFile(path, "r") as zf:
        for info in zf.infolist():
            name = info.filename
            if name.startswith("__MACOSX") or name.endswith("/") or not name.endswith(".csv"):
                continue
            pair, tf = split_member_name(name)
            out.append(ArchiveMember(arcname=name, pair=pair, tf_token=tf,
                                    size_bytes=info.file_size))
    out.sort(key=lambda m: m.arcname)
    return out


def calculate_listing_hash(members: list[ArchiveMember]) -> str:
    canon = "\n".join(f"{m.arcname}|{m.size_bytes}" for m in members)
    return hashlib.sha256(canon.encode()).hexdigest()


def build_acquisition_metadata(archive_sha256: str, size_bytes: int,
                               listing_hash: str, member_count: int) -> dict:
    return {
        "source": SOURCE,
        "exchange": EXCHANGE,
        "instrument": INSTRUMENT,
        "archive_name": ARCHIVE_PATH.name,
        "archive_sha256": archive_sha256,
        "archive_size_bytes": size_bytes,
        "listing_hash": listing_hash,
        "member_count": member_count,
        "native_tf_minutes": list(NATIVE_TF_MINUTES),
        "supported_tf_minutes": list(SUPPORTED_TF_MINUTES),
        "recorded_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "access_mode": "read-only",
    }
