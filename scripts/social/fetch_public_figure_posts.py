#!/usr/bin/env python3
"""Collect verified institution/person originals into a dedicated append-only Desk store."""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping


PROJECT_ROOT = Path(__file__).resolve().parents[2]
AUTO_TRADE_SRC = PROJECT_ROOT / "00_auto_trade" / "src"
for candidate in (PROJECT_ROOT, AUTO_TRADE_SRC):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from auto_trade.storage.briefing_observations import BriefingObservationStore


_MAX_RESPONSE_BYTES = 1_000_000
_UA = "crypto-desk/1.0 (observation-only verified public feeds)"
_VERIFICATIONS = frozenset(
    {"DOMAIN_OWNED", "ACCOUNT_CROSS_LINKED", "PLATFORM_VERIFIED_OFFICIAL"}
)
_FORBIDDEN_QUERY_KEY = re.compile(
    r"api[_-]?key|secret|token|authorization|account_no|bearer", re.IGNORECASE
)


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


def _published(value: str | None) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        parsed = None
    if parsed is None:
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        try:
            parsed = datetime.fromisoformat(iso)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _plain_text(value: str | None) -> str:
    without_tags = re.sub(r"<[^>]+>", " ", html.unescape(str(value or "")))
    return " ".join(without_tags.split())


def _excerpt(value: str | None) -> str:
    return " ".join(_plain_text(value).split()[:25])


def _public_url(value: str | None) -> str:
    parsed = urllib.parse.urlsplit(str(value or "").strip())
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("UNSAFE_SOURCE_URL")
    query = urllib.parse.urlencode(
        [
            (key, item)
            for key, item in urllib.parse.parse_qsl(
                parsed.query, keep_blank_values=True
            )
            if not _FORBIDDEN_QUERY_KEY.search(key)
        ],
        doseq=True,
    )
    return urllib.parse.urlunsplit(("https", parsed.netloc, parsed.path, query, ""))


def _child_text(node: ET.Element, names: tuple[str, ...]) -> str:
    for child in list(node):
        local = child.tag.rsplit("}", 1)[-1].lower()
        if local in names and child.text:
            return child.text.strip()
    return ""


def _entry_link(node: ET.Element) -> str:
    direct = _child_text(node, ("link",))
    if direct:
        return direct
    for child in list(node):
        if child.tag.rsplit("}", 1)[-1].lower() == "link":
            href = str(child.attrib.get("href") or "").strip()
            if href:
                return href
    return ""


def parse_public_feed(
    source: Mapping[str, Any], raw: bytes, *, collected_at: datetime
) -> list[dict[str, Any]]:
    verification = str(source.get("verification") or "")
    if verification not in _VERIFICATIONS:
        raise ValueError("UNVERIFIED_IDENTITY")
    _public_url(str(source.get("url") or ""))  # noqa: B018 — 부수효과(검증/출력) 유지, 미사용 바인딩 제거(ruff F841 sweep 2026-09-05)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("FEED_SIZE_CAP")
    root = ET.fromstring(raw)
    nodes = [node for node in root.iter() if node.tag.rsplit("}", 1)[-1].lower() in {"item", "entry"}]
    posts: list[dict[str, Any]] = []
    for node in nodes:
        title = _plain_text(_child_text(node, ("title",)))
        raw_link = _entry_link(node)
        if not title:
            continue
        try:
            link = _public_url(raw_link)
        except ValueError:
            continue
        published = _published(_child_text(node, ("pubdate", "published", "updated")))
        if published is None or published > collected_at.astimezone(timezone.utc):
            continue
        description = _child_text(node, ("description", "summary", "content"))
        source_post_id = _child_text(node, ("guid", "id")) or hashlib.sha256(
            f"{link}\n{_iso(published)}".encode("utf-8")
        ).hexdigest()
        person_id = str(source.get("person_id") or "").strip()
        platform = str(source.get("platform") or "RSS").strip().upper()
        stable_id = f"{person_id}:{platform}:{source_post_id}"
        posts.append(
            {
                "schema": "public_figure_post.v1",
                "post_id": stable_id,
                "source_post_id": source_post_id,
                "person_id": person_id,
                "display_name": str(source.get("display_name") or ""),
                "account_type": str(source.get("account_type") or "OFFICIAL_INSTITUTION"),
                "verification": verification,
                "platform": platform,
                "published_at_utc": _iso(published),
                "collected_at_utc": _iso(collected_at),
                "title": title,
                "excerpt": _excerpt(description),
                "url": link,
                "mapped_symbols": [str(value).upper() for value in source.get("mapped_symbols") or []],
                "mapped_assets": [str(value).upper() for value in source.get("mapped_assets") or []],
                "claim": title,
                "new_information": None,
                "interpretation": None,
                "interpretation_status": "UNINTERPRETED",
            }
        )
    return posts


def _fetch(url: str, *, timeout: float = 15.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/xml,text/xml"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("FEED_SIZE_CAP")
    return raw


def _retry_after(exc: urllib.error.HTTPError, now: datetime) -> str | None:
    raw = str((exc.headers or {}).get("Retry-After") or "").strip()
    if not raw:
        return None
    try:
        retry = now.astimezone(timezone.utc) + timedelta(seconds=max(0, int(raw)))
    except ValueError:
        try:
            retry = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if retry is None:
            return None
        if retry.tzinfo is None:
            retry = retry.replace(tzinfo=timezone.utc)
    return _iso(retry)


def _source_interval_seconds(source: Mapping[str, Any]) -> float:
    account_type = str(source.get("account_type") or "").upper()
    platform = str(source.get("platform") or "RSS").upper()
    if account_type == "OFFICIAL_INSTITUTION" and platform in {"RSS", "ATOM"}:
        return 300.0
    return 600.0


def run_collection_cycle(
    data_dir: Path,
    *,
    registry_path: Path | None = None,
    now: datetime | None = None,
    fetch: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    registry_file = registry_path or PROJECT_ROOT / "config" / "public_figure_sources.json"
    document = json.loads(registry_file.read_text(encoding="utf-8"))
    if document.get("schema") != "public_figure_sources.v1":
        raise ValueError("public figure registry schema mismatch")
    store = BriefingObservationStore(data_dir / "public_figure_posts.sqlite3")
    existing_health = {
        str(row.get("source") or ""): row for row in store.source_health()
    }
    fetcher = fetch or _fetch
    inserted = 0
    source_receipts: dict[str, dict[str, Any]] = {}
    for source in document.get("sources") or []:
        source_id = str(source.get("person_id") or "UNKNOWN").upper()
        prior_health = existing_health.get(source_id) or {}
        retry_at = _published(prior_health.get("next_retry_at"))
        if retry_at is not None and retry_at > moment:
            source_receipts[source_id] = {
                "status": prior_health.get("status") or "RATE_LIMITED",
                "row_count": 0,
                "error_code": prior_health.get("error_code"),
                "next_retry_at": _iso(retry_at),
                "skipped": True,
            }
            continue
        last_attempt = _published(prior_health.get("last_attempt_at"))
        if (
            last_attempt is not None
            and (moment - last_attempt).total_seconds()
            < _source_interval_seconds(source)
        ):
            source_receipts[source_id] = {
                "status": prior_health.get("status") or "OK",
                "row_count": int(prior_health.get("row_count") or 0),
                "error_code": prior_health.get("error_code"),
                "next_retry_at": prior_health.get("next_retry_at"),
                "skipped": True,
                "skip_reason": "CADENCE_NOT_DUE",
            }
            continue
        rows: list[dict[str, Any]] = []
        status, error_code, next_retry_at = "OK", None, None
        try:
            rows = parse_public_feed(source, fetcher(str(source.get("url") or "")), collected_at=moment)
            for row in rows:
                inserted += int(store.capture_public_figure(row))
        except urllib.error.HTTPError as exc:
            status = "RATE_LIMITED" if exc.code == 429 else "ERROR"
            error_code = f"HTTP_{exc.code}"
            next_retry_at = _retry_after(exc, moment)
        except Exception as exc:  # noqa: BLE001 — one source cannot suppress other feeds
            status, error_code = "ERROR", type(exc).__name__
        store.record_source_health(
            source=source_id,
            status=status,
            last_attempt_at=_iso(moment),
            last_success_at=_iso(moment) if status == "OK" else None,
            row_count=len(rows),
            error_code=error_code,
            next_retry_at=next_retry_at,
        )
        source_receipts[source_id] = {
            "status": status,
            "row_count": len(rows),
            "error_code": error_code,
            "next_retry_at": next_retry_at,
        }

    x_status = "UNAVAILABLE" if os.environ.get("X_BEARER_TOKEN") else "UNAVAILABLE_REQUIRES_X_API"
    store.record_source_health(
        source="X_OFFICIAL",
        status=x_status,
        last_attempt_at=_iso(moment),
        last_success_at=None,
        row_count=0,
        error_code="ADAPTER_NOT_CONFIGURED" if x_status == "UNAVAILABLE" else "MISSING_CREDENTIAL",
        next_retry_at=None,
    )
    source_receipts["X_OFFICIAL"] = {"status": x_status, "row_count": 0}
    return {"inserted": inserted, "sources": source_receipts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(PROJECT_ROOT / "data" / "auto_trade_runtime"))
    parser.add_argument("--registry", default=str(PROJECT_ROOT / "config" / "public_figure_sources.json"))
    args = parser.parse_args(argv)
    result = run_collection_cycle(Path(args.data_dir), registry_path=Path(args.registry))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if any(row.get("status") == "OK" for row in result["sources"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
