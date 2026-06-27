from pathlib import Path

from scripts.llm.markdown_to_notion_blocks import build_notion_plan, markdown_to_blocks


def test_markdown_to_blocks_maps_common_blog_elements():
    markdown = """---
title: "Test Post"
date: 2026-05-25
tags: [CRYPTOBOT, test]
draft: true
---

## Heading

안녕하세요.

> **핵심 결론**

- bullet
1. numbered
- [x] checked
- [ ] unchecked

| A | B |
|---|---|
| 1 | 2 |

```mermaid
graph TD
  A --> B
```

![Alt](assets/chart.png)
"""

    meta, blocks = markdown_to_blocks(markdown)

    assert meta["title"] == "Test Post"
    assert meta["date"] == "2026-05-25"
    assert meta["tags"] == ["CRYPTOBOT", "test"]
    assert meta["draft"] is True
    types = [block["type"] for block in blocks]
    assert "heading_2" in types
    assert "paragraph" in types
    assert "quote" in types
    assert "bulleted_list_item" in types
    assert "numbered_list_item" in types
    assert types.count("to_do") == 2
    assert "table" in types
    assert "code" in types
    assert "image" in types


def test_build_notion_plan_returns_upload_ready_shape(tmp_path: Path):
    draft = tmp_path / "draft.md"
    draft.write_text(
        """---
title: "Upload Ready"
date: 2026-05-25
---

## Section

> Hook
""",
        encoding="utf-8",
    )

    plan = build_notion_plan(draft)

    assert plan["source"] == str(draft)
    assert plan["title"] == "Upload Ready"
    assert plan["frontmatter"]["date"] == "2026-05-25"
    assert plan["block_count"] == len(plan["blocks"])
    assert plan["warnings"] == []
