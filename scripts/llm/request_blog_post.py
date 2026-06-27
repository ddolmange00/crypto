#!/usr/bin/env python3
"""scripts/request_blog_post.py — CRYPTO_PROJECT 블로그팀 호출 헬퍼

대표 발화 "블로그 글 써봐" 시 총괄이 호출.

사용:
  python3 scripts/request_blog_post.py --topic "Phase 2-D small-alt gate 구축기" --series CRYPTO --episode 4
  python3 scripts/request_blog_post.py --topic "..." --type tech|story|tutorial

참조: pipeline/prompts/blog_writer.md
"""
import argparse
import sys
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent.parent.parent
BLOG_DIR = ROOT / "pipeline" / "blog"


def render(args) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    safe_topic = args.topic.replace(" ", "_").replace("/", "_")[:50]
    draft_path = BLOG_DIR / "drafts" / f"{today}_{safe_topic}.md"

    series_block = ""
    if args.series:
        series_block = f"\n- 시리즈: {args.series}-{args.episode or 'N'}\n- 이전 편 / 다음 편 series_map.md 참조 의무"

    return f"""당신은 CRYPTO_PROJECT의 **Blog Writer**입니다.
`pipeline/prompts/blog_writer.md`를 먼저 읽고, CRYPTOBOT 개발일지/기술 블로그 초안을 작성합니다.

[작업 대상]
- 주제: {args.topic}
- 글 유형: {args.type}
- 초안 저장 경로: {draft_path}
- 발행 예정일: {today}{series_block}

[필수 참조]
- `AGENTS.md` — 대표님 호칭, 사실 검증, 안전 원칙
- `pipeline/prompts/blog_writer.md` — 블로그 작성 규칙
- `pipeline/blog/README.md` — 저장 경로와 운영 기준
- `pipeline/blog/series_map.md` (있을 경우) — 시리즈 트리 + 다음 편 예고
- `pipeline/blog/audience_insights.md` (있을 경우) — 독자 데이터

[4단계 SOP — 본 호출은 Step 1+2 (초안 + 미디어 기획)]

## Step 1 — 초안 생성

`{draft_path}` 에 다음 구조로 작성:

```markdown
---
title: "{{제목 후보 1}} (대안: {{후보 2}} / {{후보 3}})"
date: {today}
series: {args.series or 'standalone'}
episode: {args.episode or '-'}
tags: [{{15~20개 SEO 태그}}]
description: "{{150자 SEO description}}"
draft: true
---

> 📝 **네이버 블로그 포스팅 (복붙용)** — {today} 작업 기준
> 코드블록 없이 텍스트 중심 — 네이버 블로그 그대로 붙여넣기 가능

## 📌 제목

{{제목 1개 확정}}

## 📄 본문

안녕하세요, 똘맹이입니다.

결론부터 말씀드리면:

> **{{핵심 결론 1문장}}**

## 핵심 메시지 (불릿 3~5개)
- {{...}}

## 본문 구조

### H2 - {{...}}
{{body}}

### H2 - {{...}}
{{body}}

## 결론 + CTA
{{...}}
{{다음 편 예고 / 댓글 유도 / 구독 권유}}

## ⚠️ 투자 유의사항
{{이 글은 개발 기록이며 투자 권유가 아니라는 문장}}

## 🏷️ 태그
{{#태그 15~20개}}

## 시리즈 연결
- 이전 편: {{...}}
- 다음 편: {{...}}
```

## Step 2 — 미디어 기획

같은 파일 끝에 별도 섹션 추가:

```markdown
---

## [미디어 기획] — render_diagrams.py 처리 대상

### Mermaid 다이어그램 N개

#### Diagram 1: {{용도}}
\\`\\`\\`mermaid
graph TB
  ...
\\`\\`\\`

### 추가 미디어 (별도 도구 필요)
- [ ] 일러스트 1개 — DALL-E prompt: "..."
- [ ] 무료 사진 1개 — Unsplash query: "..."
- [ ] 차트 1개 — matplotlib 스크립트 별도 작성

### 미디어 빈도 검증
- 예상 글 길이: {{N}}자
- 필요 미디어 수: {{N//500}}개 이상
- 현재 기획: {{N}}개 ✓/✗
```

[파워블로거 6원칙 — 의무]
1. 시리즈 연결성 — 이전/다음 편 명시
2. Hook 강화 — 첫 3문장 패턴 적용
3. SEO 최적화 — 제목 키워드 / 태그 15~20 / description 150자
4. CTA — 결론에 댓글/구독/다음편
5. 발행 주기 — 주 1편 페이스 유지
6. 분석 기반 개선 — audience_insights.md 참조

[자가 검수 체크리스트 — Step 1+2 완료 시점]
[ ] 제목 3개 후보 (SEO 최적화)
[ ] Hook 강력 (첫 3문장)
[ ] 본문 구조 (H2/H3 명확)
[ ] CTA 결론
[ ] 시리즈 연결 (이전/다음)
[ ] 미디어 기획 (글 500자당 1개 이상)
[ ] 투자 유의사항 포함
[ ] 태그 15~20개
[ ] description 150자

[보고 양식]
- 초안 경로
- 제목 추천 (3개 중 1순위)
- 미디어 기획 요약 (Mermaid N개 + 추가 미디어 N개)
- 예상 글 길이
- 시리즈 연결 (있을 경우)
- 다음 단계 (Step 3 글 작성 / Step 4 검수)

토큰 효율: 초안과 미디어 기획까지 작성. 작성 후 `scripts/blog_review.py`로 검수한다.
"""


def main() -> int:
    p = argparse.ArgumentParser(description="블로그팀 sub-agent prompt 생성")
    p.add_argument("--topic", required=True, help="글 주제")
    p.add_argument("--type", default="tech", choices=["tech", "story", "tutorial", "review", "trend"],
                   help="글 유형")
    p.add_argument("--series", help="시리즈 코드 (예: A, B)")
    p.add_argument("--episode", help="시리즈 내 편수")
    args = p.parse_args()
    BLOG_DIR.mkdir(parents=True, exist_ok=True)
    (BLOG_DIR / "drafts").mkdir(parents=True, exist_ok=True)
    (BLOG_DIR / "drafts" / "assets").mkdir(parents=True, exist_ok=True)
    (BLOG_DIR / "published").mkdir(parents=True, exist_ok=True)
    print(render(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
