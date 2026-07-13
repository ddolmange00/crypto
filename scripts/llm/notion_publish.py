#!/usr/bin/env python3
"""Publish a reviewed blog draft to Notion through a single integration token.

Unifies the whole publish path onto ONE Notion integration token (HTTP):

    markdown draft
      -> markdown_to_notion_blocks.build_notion_plan   (blocks; local imgs = placeholder)
      -> notion_upload_images.resolve_plan              (upload imgs -> file_upload refs)
      -> create page + append blocks                    (this module)

Why one token (verified 2026-07-13): a Notion ``file_upload`` is scoped to the
integration that created it — a *different* integration (e.g. the notion-local
MCP connector's bot) gets HTTP 404 "could not find file_upload" when it tries to
attach the image. So image upload AND page/block writes must use the same token.
The MCP connector also exposes no file-upload tool. Hence this single-token path.

Token: read from ``NOTION_TOKEN`` env only — never hardcoded (0-C). Live calls
hit api.notion.com; run only with 대표님 approval. ``--dry-run`` needs no token
and makes no network call.

Stdlib only (urllib), matching the sibling scripts.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Allow direct CLI execution (`python3 scripts/llm/notion_publish.py`): put the
# project root on sys.path so the sibling `scripts.llm.*` imports resolve. Under
# pytest (pythonpath=["."]) the root is already present, so this is a no-op.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.llm.markdown_to_notion_blocks import build_notion_plan
from scripts.llm.notion_upload_images import (
    DEFAULT_NOTION_VERSION,
    NotionUploadError,
    NotionUploader,
    Transport,
    _urllib_transport,
    resolve_plan,
)

NOTION_API_BASE = "https://api.notion.com"
# Notion caps children at 100 per create/append request.
CHILDREN_BATCH = 100


class NotionPublishError(RuntimeError):
    """Raised when a Notion page create/append call fails."""


class NotionClient:
    """Thin Notion REST client for page creation and block appends."""

    def __init__(
        self,
        token: str,
        version: str = DEFAULT_NOTION_VERSION,
        transport: Optional[Transport] = None,
        base_url: str = NOTION_API_BASE,
    ) -> None:
        if not token:
            raise NotionPublishError("NOTION_TOKEN is empty")
        self._token = token
        self._version = version
        self._transport = transport or _urllib_transport
        self._base_url = base_url.rstrip("/")

    def _post(self, path: str, body: Dict[str, Any], context: str) -> Dict[str, Any]:
        headers = {
            "Authorization": "Bearer " + self._token,
            "Notion-Version": self._version,
            "Content-Type": "application/json",
        }
        status, raw = self._transport(
            "POST", self._base_url + path, headers, json.dumps(body).encode("utf-8")
        )
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            payload = {}
        if not 200 <= status < 300:
            snippet = raw[:400].decode("utf-8", "replace")
            raise NotionPublishError(
                "%s failed: HTTP %d — %s" % (context, status, snippet)
            )
        if not isinstance(payload, dict):
            raise NotionPublishError("%s: unexpected response shape" % context)
        return payload

    def create_page(
        self,
        parent_page_id: str,
        title: str,
        children: List[Dict[str, Any]],
        icon_emoji: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "parent": {"type": "page_id", "page_id": parent_page_id},
            "properties": {"title": {"title": [{"text": {"content": title}}]}},
            "children": children[:CHILDREN_BATCH],
        }
        if icon_emoji:
            body["icon"] = {"type": "emoji", "emoji": icon_emoji}
        return self._post("/v1/pages", body, "create_page")

    def append_children(self, block_id: str, children: List[Dict[str, Any]]) -> None:
        for start in range(0, len(children), CHILDREN_BATCH):
            batch = children[start : start + CHILDREN_BATCH]
            self._post(
                "/v1/blocks/" + block_id + "/children",
                {"children": batch},
                "append_children[%d:%d]" % (start, start + len(batch)),
            )


def publish_draft(
    draft_path: Path,
    parent_page_id: str,
    uploader: Optional[NotionUploader],
    client: Optional[NotionClient],
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Build the plan, upload local images, and create the Notion page.

    In dry_run mode nothing is uploaded or created; returns the plan summary.
    """
    plan = build_notion_plan(draft_path)
    base_dir = draft_path.parent
    upload_summary = resolve_plan(plan, uploader, base_dir, dry_run=dry_run)
    blocks = plan["blocks"]

    if dry_run:
        return {
            "draft": str(draft_path),
            "title": plan["title"],
            "parent": parent_page_id,
            "block_count": len(blocks),
            "images": upload_summary["placeholders"],
            "warnings": plan.get("warnings", []),
            "dry_run": True,
        }

    if client is None:  # defensive — CLI enforces this
        raise NotionPublishError("publish_draft: client required when not dry_run")

    created = client.create_page(parent_page_id, plan["title"], blocks)
    page_id = created["id"]
    remaining = blocks[CHILDREN_BATCH:]
    if remaining:
        client.append_children(page_id, remaining)
    return {
        "draft": str(draft_path),
        "title": plan["title"],
        "parent": parent_page_id,
        "page_id": page_id,
        "url": created.get("url"),
        "block_count": len(blocks),
        "images_uploaded": upload_summary["resolved"],
        "dry_run": False,
    }


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Publish a blog draft to Notion via a single integration token"
    )
    parser.add_argument("draft_path", help="Path to a reviewed Markdown draft")
    parser.add_argument(
        "--parent",
        help="Parent Notion page id. Falls back to NOTION_PARENT_PAGE_ID env.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build plan + report images/blocks without any network call or token",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(list(argv) if argv is not None else sys.argv[1:])
    draft_path = Path(args.draft_path)
    if not draft_path.exists():
        print("missing draft file: %s" % draft_path, file=sys.stderr)
        return 2

    if args.dry_run:
        summary = publish_draft(draft_path, args.parent or "<parent>", None, None, dry_run=True)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    parent = args.parent or os.getenv("NOTION_PARENT_PAGE_ID", "")
    if not parent:
        print(
            "no parent page — pass --parent <page_id> or set NOTION_PARENT_PAGE_ID",
            file=sys.stderr,
        )
        return 2

    token = os.getenv("NOTION_TOKEN", "")
    if not token:
        print(
            "NOTION_TOKEN is not set — cannot publish. "
            "Set it (대표님 approval required) or use --dry-run.",
            file=sys.stderr,
        )
        return 3

    version = os.getenv("NOTION_VERSION", DEFAULT_NOTION_VERSION)
    uploader = NotionUploader(token=token, version=version)
    client = NotionClient(token=token, version=version)
    try:
        summary = publish_draft(draft_path, parent, uploader, client, dry_run=False)
    except (NotionUploadError, NotionPublishError) as exc:
        print("publish failed: %s" % exc, file=sys.stderr)
        return 4

    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
