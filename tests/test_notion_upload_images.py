"""Offline tests for the Notion image-upload adapter.

No live Notion call and no token: the File Upload API is exercised through a
fake transport that records requests and returns canned responses.
"""

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from scripts.llm.markdown_to_notion_blocks import markdown_to_blocks
from scripts.llm.notion_upload_images import (
    NotionUploadError,
    NotionUploader,
    _encode_multipart,
    iter_placeholder_blocks,
    resolve_plan,
)


class FakeTransport:
    """Records calls and returns canned File Upload API responses."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, object]] = []

    def __call__(
        self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes]
    ) -> Tuple[int, bytes]:
        self.calls.append(
            {"method": method, "url": url, "headers": dict(headers), "body": body}
        )
        if url.endswith("/v1/file_uploads"):
            return 200, json.dumps(
                {
                    "id": "UP-123",
                    "upload_url": "https://api.notion.com/v1/file_uploads/UP-123/send",
                    "status": "pending",
                }
            ).encode("utf-8")
        if url.endswith("/send"):
            return 200, json.dumps({"id": "UP-123", "status": "uploaded"}).encode("utf-8")
        raise AssertionError("unexpected url: %s" % url)


def _plan_with_local_image(tmp_path: Path) -> Dict[str, object]:
    (tmp_path / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\nFAKEPNGBYTES")
    markdown = """---
title: "Img Post"
date: 2026-07-13
---

## Section

> Hook

![My chart](chart.png)

![External](https://example.com/e.png)
"""
    meta, blocks = markdown_to_blocks(markdown)
    return {"source": str(tmp_path / "draft.md"), "title": "Img Post", "blocks": blocks}


def test_iter_finds_only_local_placeholder(tmp_path: Path):
    plan = _plan_with_local_image(tmp_path)
    placeholders = list(iter_placeholder_blocks(plan["blocks"]))
    # local image -> placeholder; external image -> left as external, not matched
    assert len(placeholders) == 1
    assert placeholders[0]["image"]["type"] == "file_upload_placeholder"


def test_resolve_uploads_and_rewrites_block(tmp_path: Path):
    plan = _plan_with_local_image(tmp_path)
    transport = FakeTransport()
    uploader = NotionUploader(token="secret", transport=transport, version="2022-06-28")

    summary = resolve_plan(plan, uploader, base_dir=tmp_path, dry_run=False)

    assert summary["placeholders"] == 1
    assert summary["resolved"] == 1

    # exactly the 3-step contract: create then send
    assert len(transport.calls) == 2
    assert transport.calls[0]["url"].endswith("/v1/file_uploads")
    assert transport.calls[0]["method"] == "POST"
    assert transport.calls[1]["url"].endswith("/v1/file_uploads/UP-123/send")

    # auth + version headers present on both calls
    for call in transport.calls:
        assert call["headers"]["Authorization"] == "Bearer secret"
        assert call["headers"]["Notion-Version"] == "2022-06-28"

    # the local image block is now a file_upload reference, caption preserved
    img = next(b for b in plan["blocks"] if b["type"] == "image")
    assert img["image"]["type"] == "file_upload"
    assert img["image"]["file_upload"]["id"] == "UP-123"
    assert img["image"]["caption"][0]["text"]["content"] == "My chart"

    # external image untouched
    ext = [
        b
        for b in plan["blocks"]
        if b["type"] == "image" and b["image"].get("type") == "external"
    ]
    assert len(ext) == 1


def test_multipart_carries_file_bytes_and_filename():
    ctype, body = _encode_multipart("file", "chart.png", "image/png", b"RAWBYTES")
    assert ctype.startswith("multipart/form-data; boundary=")
    assert b'name="file"; filename="chart.png"' in body
    assert b"Content-Type: image/png" in body
    assert b"RAWBYTES" in body
    # well-formed terminating boundary
    boundary = ctype.split("boundary=", 1)[1]
    assert body.rstrip(b"\r\n").endswith(("--" + boundary + "--").encode("utf-8"))


def test_dry_run_does_not_call_transport_or_need_token(tmp_path: Path):
    plan = _plan_with_local_image(tmp_path)
    summary = resolve_plan(plan, None, base_dir=tmp_path, dry_run=True)
    assert summary["dry_run"] is True
    assert summary["placeholders"] == 1
    assert summary["actions"][0]["exists"] is True
    assert summary["actions"][0]["resolved"] is False
    # blocks unchanged in dry-run
    img = next(b for b in plan["blocks"] if b["type"] == "image")
    assert img["image"]["type"] == "file_upload_placeholder"


def test_missing_local_file_raises(tmp_path: Path):
    plan = {
        "source": str(tmp_path / "draft.md"),
        "title": "x",
        "blocks": [
            {
                "object": "block",
                "type": "image",
                "image": {
                    "type": "file_upload_placeholder",
                    "file_upload_placeholder": {"path": "does_not_exist.png"},
                    "caption": [],
                },
            }
        ],
    }
    transport = FakeTransport()
    uploader = NotionUploader(token="secret", transport=transport)
    with pytest.raises(NotionUploadError):
        resolve_plan(plan, uploader, base_dir=tmp_path, dry_run=False)
    assert transport.calls == []  # never reached the API


def test_http_error_surfaces(tmp_path: Path):
    (tmp_path / "chart.png").write_bytes(b"bytes")

    def failing_transport(method, url, headers, body):
        return 401, b'{"message":"unauthorized"}'

    plan = {
        "source": str(tmp_path / "draft.md"),
        "title": "x",
        "blocks": [
            {
                "object": "block",
                "type": "image",
                "image": {
                    "type": "file_upload_placeholder",
                    "file_upload_placeholder": {"path": "chart.png"},
                    "caption": [],
                },
            }
        ],
    }
    uploader = NotionUploader(token="bad", transport=failing_transport)
    with pytest.raises(NotionUploadError) as exc:
        resolve_plan(plan, uploader, base_dir=tmp_path, dry_run=False)
    assert "401" in str(exc.value)


def test_empty_token_rejected():
    with pytest.raises(NotionUploadError):
        NotionUploader(token="")
