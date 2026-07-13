#!/usr/bin/env python3
"""Resolve local-image placeholders in a Notion block plan by uploading the
files through Notion's official File Upload API.

Pipeline seam (this closes the last manual blog-publish step — local images):

    markdown_to_notion_blocks.py
        -> <draft>.notion_blocks.json      (local images = file_upload_placeholder)
    notion_upload_images.py
        -> <draft>.uploaded.json           (placeholders -> file_upload references)

Each ``image`` block whose inner ``type`` is ``file_upload_placeholder`` is
resolved by the verified 3-step Notion File Upload API:

    1. POST /v1/file_uploads         {mode, filename, content_type} -> {id, upload_url, status:"pending"}
    2. POST <upload_url>             multipart/form-data field "file" -> {status:"uploaded"}
    3. block.image := {type:"file_upload", file_upload:{id}, caption:<kept>}

Token: read from the ``NOTION_TOKEN`` env var only — never hardcoded (0-C).
The upload path makes live calls to api.notion.com; run only with 대표님
approval. Use ``--dry-run`` to list pending uploads with no network call and
no token required.

Stdlib only (urllib) — matches markdown_to_notion_blocks.py and avoids the
local requests/urllib3 LibreSSL warning.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

NOTION_API_BASE = "https://api.notion.com"
DEFAULT_NOTION_VERSION = "2022-06-28"
DEFAULT_CONTENT_TYPE = "application/octet-stream"

# transport(method, url, headers, body) -> (status_code, response_bytes)
Transport = Callable[[str, str, Dict[str, str], Optional[bytes]], Tuple[int, bytes]]


class NotionUploadError(RuntimeError):
    """Raised when the Notion File Upload API returns an unexpected result."""


def _urllib_transport(
    method: str, url: str, headers: Dict[str, str], body: Optional[bytes]
) -> Tuple[int, bytes]:
    request = urllib.request.Request(url=url, data=body, method=method)
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request) as response:  # noqa: S310 (fixed host)
            return response.getcode(), response.read()
    except urllib.error.HTTPError as exc:  # non-2xx
        return exc.code, exc.read()


def _encode_multipart(
    field_name: str, filename: str, content_type: str, data: bytes
) -> Tuple[str, bytes]:
    """Build a minimal multipart/form-data body with a single file field."""
    boundary = "----CryptoNotionUpload" + uuid.uuid4().hex
    crlf = b"\r\n"
    parts: List[bytes] = [
        ("--" + boundary).encode("utf-8"),
        (
            'Content-Disposition: form-data; name="%s"; filename="%s"'
            % (field_name, filename)
        ).encode("utf-8"),
        ("Content-Type: %s" % content_type).encode("utf-8"),
        b"",
        data,
        ("--" + boundary + "--").encode("utf-8"),
        b"",
    ]
    body = crlf.join(parts)
    return "multipart/form-data; boundary=" + boundary, body


class NotionUploader:
    """Uploads local files via Notion's File Upload API and returns their ids."""

    def __init__(
        self,
        token: str,
        version: str = DEFAULT_NOTION_VERSION,
        transport: Optional[Transport] = None,
        base_url: str = NOTION_API_BASE,
    ) -> None:
        if not token:
            raise NotionUploadError("NOTION_TOKEN is empty")
        self._token = token
        self._version = version
        self._transport = transport or _urllib_transport
        self._base_url = base_url.rstrip("/")

    def _auth_headers(self) -> Dict[str, str]:
        return {
            "Authorization": "Bearer " + self._token,
            "Notion-Version": self._version,
        }

    def _decode(self, status: int, raw: bytes, context: str) -> Dict[str, Any]:
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            payload = {}
        if not 200 <= status < 300:
            snippet = raw[:400].decode("utf-8", "replace")
            raise NotionUploadError(
                "%s failed: HTTP %d — %s" % (context, status, snippet)
            )
        if not isinstance(payload, dict):
            raise NotionUploadError("%s: unexpected response shape" % context)
        return payload

    def create_file_upload(self, filename: str, content_type: str) -> Dict[str, Any]:
        headers = self._auth_headers()
        headers["Content-Type"] = "application/json"
        body = json.dumps(
            {
                "mode": "single_part",
                "filename": filename,
                "content_type": content_type,
            }
        ).encode("utf-8")
        status, raw = self._transport(
            "POST", self._base_url + "/v1/file_uploads", headers, body
        )
        payload = self._decode(status, raw, "create_file_upload")
        if not payload.get("id") or not payload.get("upload_url"):
            raise NotionUploadError(
                "create_file_upload: missing id/upload_url in response"
            )
        return payload

    def send_file(
        self, upload_url: str, filename: str, content_type: str, data: bytes
    ) -> Dict[str, Any]:
        headers = self._auth_headers()
        multipart_type, body = _encode_multipart("file", filename, content_type, data)
        headers["Content-Type"] = multipart_type
        status, raw = self._transport("POST", upload_url, headers, body)
        payload = self._decode(status, raw, "send_file")
        if payload.get("status") != "uploaded":
            raise NotionUploadError(
                "send_file: status=%r (expected 'uploaded')" % payload.get("status")
            )
        return payload

    def upload_path(self, path: Path) -> str:
        """Upload one local file and return its Notion file_upload id."""
        if not path.is_file():
            raise NotionUploadError("image file not found: %s" % path)
        content_type = guess_content_type(path)
        data = path.read_bytes()
        created = self.create_file_upload(path.name, content_type)
        self.send_file(created["upload_url"], path.name, content_type, data)
        return str(created["id"])


def guess_content_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or DEFAULT_CONTENT_TYPE


def iter_placeholder_blocks(blocks: List[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    """Yield each image block whose inner type is file_upload_placeholder.

    Recurses into nested ``children`` so the walk stays correct if the block
    plan gains nested media in the future.
    """
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "image":
            media = block.get("image")
            if isinstance(media, dict) and media.get("type") == "file_upload_placeholder":
                yield block
        for value in block.values():
            if isinstance(value, dict):
                children = value.get("children")
                if isinstance(children, list):
                    yield from iter_placeholder_blocks(children)


def placeholder_path(block: Dict[str, Any], base_dir: Path) -> Path:
    raw = block["image"]["file_upload_placeholder"].get("path", "")
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    resolved = base_dir / candidate
    if resolved.is_file():
        return resolved
    # Fall back to cwd-relative if not found beside the draft.
    return candidate


def resolve_plan(
    plan: Dict[str, Any],
    uploader: Optional[NotionUploader],
    base_dir: Path,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Replace file_upload_placeholder image blocks with file_upload references.

    In dry_run mode nothing is uploaded and blocks are left unchanged; the
    returned summary reports which local images are pending and whether each
    file exists on disk.
    """
    blocks = plan.get("blocks", [])
    actions: List[Dict[str, Any]] = []
    for block in iter_placeholder_blocks(blocks):
        path = placeholder_path(block, base_dir)
        caption = block["image"].get("caption", [])
        if dry_run:
            actions.append(
                {
                    "path": str(path),
                    "exists": path.is_file(),
                    "content_type": guess_content_type(path),
                    "resolved": False,
                }
            )
            continue
        if uploader is None:  # defensive — CLI enforces this earlier
            raise NotionUploadError("resolve_plan: uploader required when not dry_run")
        file_upload_id = uploader.upload_path(path)
        block["image"] = {
            "type": "file_upload",
            "file_upload": {"id": file_upload_id},
            "caption": caption,
        }
        actions.append(
            {"path": str(path), "file_upload_id": file_upload_id, "resolved": True}
        )
    plan["image_upload_actions"] = actions
    return {
        "source": plan.get("source"),
        "title": plan.get("title"),
        "placeholders": len(actions),
        "resolved": sum(1 for a in actions if a.get("resolved")),
        "dry_run": dry_run,
        "actions": actions,
    }


def _load_plan(plan_path: Path) -> Dict[str, Any]:
    data = json.loads(plan_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "blocks" not in data:
        raise NotionUploadError(
            "%s is not a block plan (missing 'blocks')" % plan_path
        )
    return data


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Upload local blog images to Notion and resolve placeholders"
    )
    parser.add_argument("plan_path", help="Block plan JSON from markdown_to_notion_blocks.py")
    parser.add_argument(
        "--out",
        help="Output JSON path. Defaults to <plan>.uploaded.json (ignored on --dry-run)",
    )
    parser.add_argument(
        "--base-dir",
        help="Directory to resolve relative image paths against. "
        "Defaults to the draft's directory (plan 'source'), else the plan's directory.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List pending image uploads without any network call or token",
    )
    return parser.parse_args(argv)


def _resolve_base_dir(plan: Dict[str, Any], plan_path: Path, override: Optional[str]) -> Path:
    if override:
        return Path(override)
    source = plan.get("source")
    if source:
        return Path(source).parent
    return plan_path.parent


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(list(argv) if argv is not None else sys.argv[1:])
    plan_path = Path(args.plan_path)
    if not plan_path.exists():
        print("missing plan file: %s" % plan_path, file=sys.stderr)
        return 2

    plan = _load_plan(plan_path)
    base_dir = _resolve_base_dir(plan, plan_path, args.base_dir)

    if args.dry_run:
        summary = resolve_plan(plan, None, base_dir, dry_run=True)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        missing = [a for a in summary["actions"] if not a["exists"]]
        return 1 if missing else 0

    token = os.getenv("NOTION_TOKEN", "")
    if not token:
        print(
            "NOTION_TOKEN is not set — cannot upload. "
            "Set it (대표님 approval required) or use --dry-run.",
            file=sys.stderr,
        )
        return 3

    version = os.getenv("NOTION_VERSION", DEFAULT_NOTION_VERSION)
    uploader = NotionUploader(token=token, version=version)
    try:
        summary = resolve_plan(plan, uploader, base_dir, dry_run=False)
    except NotionUploadError as exc:
        print("upload failed: %s" % exc, file=sys.stderr)
        return 4

    out_path = Path(args.out) if args.out else plan_path.with_suffix(".uploaded.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "plan": str(plan_path),
                "out": str(out_path),
                "placeholders": summary["placeholders"],
                "resolved": summary["resolved"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
