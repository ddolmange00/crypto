#!/usr/bin/env python3
"""Convert a reviewed blog Markdown draft into a Notion block plan.

This script does not publish to Notion. It creates a JSON structure that a
Notion publishing step can inspect, verify, and upload with connector tooling.
It intentionally uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


RICH_TEXT_LIMIT = 1900
SUPPORTED_LANGUAGES = {
    "bash",
    "css",
    "dot",
    "html",
    "javascript",
    "json",
    "markdown",
    "mermaid",
    "plain text",
    "python",
    "sql",
    "text",
    "typescript",
    "yaml",
}


def _rich_text(text: str) -> List[Dict[str, Any]]:
    return [{"type": "text", "text": {"content": text[:RICH_TEXT_LIMIT]}}]


def _split_text(text: str, limit: int = RICH_TEXT_LIMIT) -> List[str]:
    text = text.strip()
    if not text:
        return []
    chunks: List[str] = []
    while len(text) > limit:
        cut = text.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        chunks.append(text)
    return chunks


def _block(block_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"object": "block", "type": block_type, block_type: payload}


def paragraph(text: str) -> List[Dict[str, Any]]:
    return [
        _block("paragraph", {"rich_text": _rich_text(chunk)})
        for chunk in _split_text(text)
    ]


def heading(level: int, text: str) -> Dict[str, Any]:
    block_type = {1: "heading_1", 2: "heading_2", 3: "heading_3"}.get(
        min(level, 3), "heading_3"
    )
    return _block(block_type, {"rich_text": _rich_text(text.strip())})


def bulleted(text: str) -> Dict[str, Any]:
    return _block("bulleted_list_item", {"rich_text": _rich_text(text.strip())})


def numbered(text: str) -> Dict[str, Any]:
    return _block("numbered_list_item", {"rich_text": _rich_text(text.strip())})


def todo(text: str, checked: bool) -> Dict[str, Any]:
    return _block(
        "to_do",
        {"rich_text": _rich_text(text.strip()), "checked": checked},
    )


def quote(text: str) -> Dict[str, Any]:
    return _block("quote", {"rich_text": _rich_text(text.strip())})


def divider() -> Dict[str, Any]:
    return _block("divider", {})


def code_block(code: str, language: str) -> Dict[str, Any]:
    language = (language or "plain text").strip().lower()
    if language not in SUPPORTED_LANGUAGES:
        language = "plain text"
    return _block(
        "code",
        {"rich_text": _rich_text(code.rstrip("\n")), "language": language},
    )


def image_block(alt: str, path_or_url: str) -> Dict[str, Any]:
    payload: Dict[str, Any]
    if re.match(r"^https?://", path_or_url):
        payload = {
            "type": "external",
            "external": {"url": path_or_url},
            "caption": _rich_text(alt) if alt else [],
        }
    else:
        payload = {
            "type": "file_upload_placeholder",
            "file_upload_placeholder": {"path": path_or_url},
            "caption": _rich_text(alt) if alt else [],
        }
    return _block("image", payload)


def table_to_blocks(lines: List[str]) -> List[Dict[str, Any]]:
    rows = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            return paragraph("\n".join(lines))
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        rows.append(cells)
    if len(rows) < 2:
        return paragraph("\n".join(lines))
    separator = rows[1]
    if not all(re.match(r"^:?-{3,}:?$", cell.replace(" ", "")) for cell in separator):
        return paragraph("\n".join(lines))
    width = len(rows[0])
    children = []
    for row in rows[:1] + rows[2:]:
        padded = row + [""] * max(0, width - len(row))
        children.append(
            _block(
                "table_row",
                {
                    "cells": [
                        _rich_text(cell)
                        for cell in padded[:width]
                    ]
                },
            )
        )
    return [
        _block(
            "table",
            {
                "table_width": width,
                "has_column_header": True,
                "has_row_header": False,
                "children": children,
            },
        )
    ]


def parse_frontmatter(markdown: str) -> Tuple[Dict[str, Any], str]:
    if not markdown.startswith("---\n"):
        return {}, markdown
    end = markdown.find("\n---", 4)
    if end == -1:
        return {}, markdown
    raw = markdown[4:end].strip()
    body = markdown[end + 4 :].lstrip("\n")
    meta: Dict[str, Any] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip().strip('"')
        if value.startswith("[") and value.endswith("]"):
            parts = [part.strip().strip('"').strip("'") for part in value[1:-1].split(",")]
            meta[key] = [part for part in parts if part]
        elif value.lower() in {"true", "false"}:
            meta[key] = value.lower() == "true"
        else:
            meta[key] = value
    return meta, body


def markdown_to_blocks(markdown: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    meta, body = parse_frontmatter(markdown)
    blocks: List[Dict[str, Any]] = []
    lines = body.splitlines()
    paragraph_lines: List[str] = []
    table_lines: List[str] = []
    in_code = False
    code_lang = "plain text"
    code_lines: List[str] = []

    def flush_paragraph() -> None:
        nonlocal paragraph_lines
        if paragraph_lines:
            blocks.extend(paragraph(" ".join(line.strip() for line in paragraph_lines)))
            paragraph_lines = []

    def flush_table() -> None:
        nonlocal table_lines
        if table_lines:
            blocks.extend(table_to_blocks(table_lines))
            table_lines = []

    for line in lines:
        stripped = line.strip()

        if in_code:
            if stripped.startswith("```"):
                blocks.append(code_block("\n".join(code_lines), code_lang))
                in_code = False
                code_lang = "plain text"
                code_lines = []
            else:
                code_lines.append(line)
            continue

        if stripped.startswith("```"):
            flush_table()
            flush_paragraph()
            in_code = True
            code_lang = stripped[3:].strip() or "plain text"
            continue

        if not stripped:
            flush_table()
            flush_paragraph()
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            flush_paragraph()
            table_lines.append(line)
            continue

        flush_table()

        image_match = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
        if image_match:
            flush_paragraph()
            blocks.append(image_block(image_match.group(1), image_match.group(2)))
            continue

        if re.match(r"^-{3,}$", stripped):
            flush_paragraph()
            blocks.append(divider())
            continue

        heading_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if heading_match:
            flush_paragraph()
            blocks.append(heading(len(heading_match.group(1)), heading_match.group(2)))
            continue

        todo_match = re.match(r"^- \[([ xX])\]\s+(.+)$", stripped)
        if todo_match:
            flush_paragraph()
            blocks.append(todo(todo_match.group(2), todo_match.group(1).lower() == "x"))
            continue

        bullet_match = re.match(r"^[-*]\s+(.+)$", stripped)
        if bullet_match:
            flush_paragraph()
            blocks.append(bulleted(bullet_match.group(1)))
            continue

        number_match = re.match(r"^\d+\.\s+(.+)$", stripped)
        if number_match:
            flush_paragraph()
            blocks.append(numbered(number_match.group(1)))
            continue

        if stripped.startswith(">"):
            flush_paragraph()
            blocks.append(quote(stripped.lstrip(">").strip()))
            continue

        paragraph_lines.append(line)

    if in_code:
        blocks.append(code_block("\n".join(code_lines), code_lang))
    flush_table()
    flush_paragraph()
    return meta, blocks


def build_notion_plan(source_path: Path) -> Dict[str, Any]:
    markdown = source_path.read_text(encoding="utf-8")
    meta, blocks = markdown_to_blocks(markdown)
    title = str(meta.get("title") or source_path.stem)
    return {
        "source": str(source_path),
        "title": title,
        "frontmatter": meta,
        "block_count": len(blocks),
        "blocks": blocks,
        "warnings": build_warnings(meta, blocks),
    }


def build_warnings(meta: Dict[str, Any], blocks: List[Dict[str, Any]]) -> List[str]:
    warnings: List[str] = []
    if not meta.get("title"):
        warnings.append("frontmatter title missing")
    if not meta.get("date"):
        warnings.append("frontmatter date missing")
    if not any(block["type"] == "heading_2" for block in blocks):
        warnings.append("no heading_2 blocks found")
    if not any(block["type"] == "quote" for block in blocks):
        warnings.append("no quote/hook block found")
    return warnings


def write_json(data: Dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert a Markdown blog draft to a Notion block JSON plan"
    )
    parser.add_argument("markdown_path", help="Path to a Markdown draft")
    parser.add_argument(
        "--out",
        help="Output JSON path. Defaults to <markdown>.notion_blocks.json",
    )
    return parser.parse_args(list(argv))


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    source_path = Path(args.markdown_path)
    if not source_path.exists():
        print(f"missing markdown file: {source_path}", file=sys.stderr)
        return 2
    out_path = Path(args.out) if args.out else source_path.with_suffix(".notion_blocks.json")
    plan = build_notion_plan(source_path)
    write_json(plan, out_path)
    print(
        json.dumps(
            {
                "source": str(source_path),
                "out": str(out_path),
                "title": plan["title"],
                "block_count": plan["block_count"],
                "warnings": plan["warnings"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
