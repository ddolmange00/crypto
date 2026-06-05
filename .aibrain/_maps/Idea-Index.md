---
type: map
title: Idea Index
updated: 2026-06-06
---

# 💡 Idea Index (280개 자동 분류 — 손 인덱스 폐기)

> 기존 인덱스 3개(PHASE_FILE_INDEX·PROJECT_FILE_INDEX·README 표)를 대체.
> frontmatter에서 쿼리가 분류를 실시간 생성한다.

## Phase별 아이디어

```dataview
TABLE status AS 상태, impact AS 임팩트, title AS 제목
FROM "knowledge/ideas"
WHERE imp
SORT phase ASC, impact ASC
GROUP BY phase
```

## 임팩트별 (critical 먼저)

```dataview
TABLE status, phase
FROM "knowledge/ideas"
WHERE impact = "critical" OR impact = "high"
SORT impact ASC
```

## 상태 집계

```dataview
TABLE length(rows) AS 개수
FROM "knowledge/ideas"
WHERE imp
GROUP BY status
```

---
관련 맵: [[Active-Board]] · [[Forgotten]] · [[Home]]
