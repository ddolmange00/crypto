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
| Notion image uploader | `scripts/llm/notion_upload_images.py` (local images → File Upload API) |
| Notion publisher (통일) | `scripts/llm/notion_publish.py` (초안 → 블록 → 이미지 업로드 → 페이지 생성, 단일 토큰) |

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

## Notion Publishing (단일 토큰 통일 — 2026-07-13)

노션 업로드는 외부 발행 단계다. 대표님이 명시적으로 "노션에 올려"라고 요청한
경우에만 사용한다.

**발행 전체(초안 → 블록 → 이미지 업로드 → 페이지 생성)를 하나의 Notion
integration 토큰으로 수행한다.** 이유: Notion `file_upload`은 생성한
integration에 스코프되어, 다른 integration(notion-local MCP 커넥터의 봇 등)으로
붙이면 404 가 난다 — 업로드와 페이지/블록 쓰기가 같은 토큰이어야 한다. MCP
커넥터엔 파일업로드 도구도 없다.

절차:

1. 초안 경로 확인 + `python3 scripts/blog_review.py <draft_path>` 검수(Critical 0건).
2. `python3 scripts/llm/notion_publish.py <draft_path> --parent <page_id> --dry-run`
   으로 블록 수·이미지·경고 확인(토큰 불필요, 네트워크 호출 0).
3. 실제 발행: `NOTION_TOKEN=$(cat ~/.crypto_notion_token) \`
   `python3 scripts/llm/notion_publish.py <draft_path> --parent <page_id>`
   (또는 `NOTION_PARENT_PAGE_ID` env). **대표님 승인 게이트** — 명시 요청 시에만.
4. 반환된 page url/id 를 session result 에 기록.

> 토큰 = integration "정민"(`~/.crypto_notion_token`, 리포 밖·600). "블로그 포스팅"
> 페이지에 Connect 되어 하위로 cascade 접근. 이미지만 별도 치환하려면
> `scripts/llm/notion_upload_images.py <plan>.notion_blocks.json` 를 쓴다.

## 현황
| 파일 | 주제 | 상태 |
|---|---|---|
| 2026-05-16_evening.md | 저녁 개발일지 | 초안 |
| 2026-05-16_tradingview.md | TradingView 연동 | 초안 |
| 2026-05-17_combo_matrix.md | 조합 매트릭스 | 초안 |
