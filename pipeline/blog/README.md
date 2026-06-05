# pipeline/blog/ - CRYPTO_PROJECT Blog Team

CRYPTOBOT 개발일지, 기술 설명, 자료 기반 회고, 진행 브리핑을 블로그 초안으로
저장하는 폴더다.

## Active Blog Workflow

| 역할 | 기준 파일 |
|---|---|
| Blog Writer | `pipeline/prompts/blog_writer.md` |
| Blog Reviewer | `pipeline/prompts/blog_reviewer.md` |
| Media Planner | `pipeline/prompts/media_planner.md` |
| Notion Publisher | `pipeline/prompts/notion_publisher.md` |
| Prompt generator | `scripts/request_blog_post.py` |
| Draft checker | `scripts/blog_review.py` |
| Diagram renderer | `scripts/render_diagrams.py` |
| Image cleanup | `scripts/blog_image_cleanup.py` |
| Stock photo helper | `scripts/fetch_unsplash.py` |
| Notion block helper | `scripts/markdown_to_notion_blocks.py` |

## 파일 명명 규칙

Historical root drafts:

`YYYY-MM-DD_{주제}.md`

New drafts:

`drafts/YYYY-MM-DD_{주제}.md`

Published copy:

`published/YYYY-MM-DD_{주제}.md`

Example:

`drafts/2026-05-25_phase_2d_small_alt_gate.md`

## Quick Start

```bash
python3 scripts/request_blog_post.py --topic "Phase 2-D small-alt gate 구축기" --type tech
python3 scripts/blog_review.py pipeline/blog/drafts/2026-05-25_phase_2d_small_alt_gate.md
```

`request_blog_post.py`는 Blog Writer에게 전달할 프롬프트를 출력하고 필요한
`drafts/`, `drafts/assets/`, `published/` 폴더를 생성한다.

## Notion Publishing

노션 업로드는 외부 발행 단계다. 대표님이 명시적으로 "노션에 올려"라고 요청한
경우에만 `pipeline/prompts/notion_publisher.md`를 사용한다.

업로드 전에는:

1. 초안 경로 확인
2. `python3 scripts/blog_review.py <draft_path>` 검수
3. `python3 scripts/markdown_to_notion_blocks.py <draft_path>` 로 block plan 생성
4. 대상 Notion page/database 확인
5. 업로드 후 Notion 링크/id와 block plan 경로를 session result에 기록

## 현황
| 파일 | 주제 | 상태 |
|---|---|---|
| 2026-05-16_evening.md | 저녁 개발일지 | 초안 |
| 2026-05-16_tradingview.md | TradingView 연동 | 초안 |
| 2026-05-17_combo_matrix.md | 조합 매트릭스 | 초안 |
