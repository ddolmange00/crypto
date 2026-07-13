"""Offline tests for the single-token Notion publish path.

No live Notion call and no token: page create/append and image upload are
exercised through a fake transport.
"""

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from scripts.llm.notion_publish import (
    CHILDREN_BATCH,
    NotionClient,
    NotionPublishError,
    publish_draft,
)
from scripts.llm.notion_upload_images import NotionUploader


class FakeTransport:
    def __init__(self) -> None:
        self.calls: List[Dict[str, object]] = []

    def __call__(
        self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes]
    ) -> Tuple[int, bytes]:
        self.calls.append({"method": method, "url": url, "body": body})
        if url.endswith("/v1/file_uploads"):
            return 200, json.dumps(
                {"id": "UP-1", "upload_url": "https://api.notion.com/v1/file_uploads/UP-1/send"}
            ).encode()
        if url.endswith("/send"):
            return 200, json.dumps({"id": "UP-1", "status": "uploaded"}).encode()
        if url.endswith("/v1/pages"):
            return 200, json.dumps(
                {"id": "PAGE-1", "url": "https://notion.so/PAGE-1"}
            ).encode()
        if url.endswith("/children"):
            return 200, json.dumps({"object": "list"}).encode()
        raise AssertionError("unexpected url: %s" % url)


def _draft(tmp_path: Path, body: str) -> Path:
    draft = tmp_path / "draft.md"
    draft.write_text(body, encoding="utf-8")
    return draft


def test_dry_run_no_network_no_token(tmp_path: Path):
    draft = _draft(
        tmp_path,
        """---
title: "Dry"
date: 2026-07-13
---

## S

> hook

para
""",
    )
    summary = publish_draft(draft, "PARENT", None, None, dry_run=True)
    assert summary["dry_run"] is True
    assert summary["title"] == "Dry"
    assert summary["block_count"] >= 3
    assert summary["images"] == 0


def test_full_publish_creates_page_and_uploads_image(tmp_path: Path):
    (tmp_path / "c.png").write_bytes(b"PNGBYTES")
    draft = _draft(
        tmp_path,
        """---
title: "Full"
date: 2026-07-13
---

## Section

> hook

![cap](c.png)
""",
    )
    transport = FakeTransport()
    uploader = NotionUploader(token="t", transport=transport)
    client = NotionClient(token="t", transport=transport)

    summary = publish_draft(draft, "PARENT", uploader, client, dry_run=False)

    assert summary["page_id"] == "PAGE-1"
    assert summary["url"] == "https://notion.so/PAGE-1"
    assert summary["images_uploaded"] == 1

    urls = [c["url"] for c in transport.calls]
    # image upload (2) then page create (1); no append needed (<100 blocks)
    assert any(u.endswith("/v1/file_uploads") for u in urls)
    assert any(u.endswith("/send") for u in urls)
    assert urls.count("https://api.notion.com/v1/pages") == 1
    assert not any(u.endswith("/children") for u in urls)

    # page body carries parent + title + the resolved file_upload image
    create_call = next(c for c in transport.calls if c["url"].endswith("/v1/pages"))
    payload = json.loads(create_call["body"])
    assert payload["parent"]["page_id"] == "PARENT"
    assert payload["properties"]["title"]["title"][0]["text"]["content"] == "Full"
    dumped = json.dumps(payload)
    assert "file_upload" in dumped and "UP-1" in dumped


def test_blocks_over_100_are_batched(tmp_path: Path):
    # 250 paragraphs -> 250 blocks -> 1 create(100) + 2 appends(100,50)
    body = "---\ntitle: \"Big\"\ndate: 2026-07-13\n---\n\n" + "\n\n".join(
        "para %d" % i for i in range(250)
    )
    draft = _draft(tmp_path, body)
    transport = FakeTransport()
    client = NotionClient(token="t", transport=transport)

    summary = publish_draft(draft, "PARENT", None, client, dry_run=False)

    assert summary["block_count"] == 250
    create_calls = [c for c in transport.calls if c["url"].endswith("/v1/pages")]
    append_calls = [c for c in transport.calls if c["url"].endswith("/children")]
    assert len(create_calls) == 1
    assert len(append_calls) == 2  # 100 + 50
    # create carries exactly the first batch
    created = json.loads(create_calls[0]["body"])
    assert len(created["children"]) == CHILDREN_BATCH
    # appended batches sum to the remainder
    sizes = [len(json.loads(c["body"])["children"]) for c in append_calls]
    assert sizes == [100, 50]


def test_page_http_error_surfaces(tmp_path: Path):
    draft = _draft(tmp_path, "---\ntitle: \"x\"\ndate: 2026-07-13\n---\n\n## s\n\n> h\n\np\n")

    def failing(method, url, headers, body):
        if url.endswith("/v1/pages"):
            return 400, b'{"message":"bad parent"}'
        return 200, b"{}"

    client = NotionClient(token="t", transport=failing)
    with pytest.raises(NotionPublishError) as exc:
        publish_draft(draft, "PARENT", None, client, dry_run=False)
    assert "400" in str(exc.value)


def test_empty_token_rejected():
    with pytest.raises(NotionPublishError):
        NotionClient(token="")
