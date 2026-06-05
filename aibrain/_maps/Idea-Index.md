---
type: map
title: Idea Index
updated: 2026-06-06
---

# 💡 Idea Index (306개 자동 분류 — 손 인덱스 폐기)

> 기존 인덱스 3개(PHASE_FILE_INDEX·PROJECT_FILE_INDEX·README 표)를 대체.
> frontmatter에서 쿼리가 분류를 실시간 생성한다.

## Phase별 개수 + 노트 (그룹)

```dataview
TABLE length(rows) AS 개수, rows.file.link AS 노트
FROM "knowledge/ideas"
WHERE imp
GROUP BY phase
SORT phase ASC
```

## 전체 아이디어 (flat — phase·상태·임팩트·제목)

```dataview
TABLE phase AS Phase, status AS 상태, impact AS 임팩트, title AS 제목
FROM "knowledge/ideas"
WHERE imp
SORT phase ASC, impact ASC
```

## 임팩트 critical / high 만

```dataview
TABLE phase AS Phase, status AS 상태, title AS 제목
FROM "knowledge/ideas"
WHERE imp AND (impact = "critical" OR impact = "high")
SORT impact ASC, phase ASC
```

## 상태별 집계

```dataview
TABLE length(rows) AS 개수
FROM "knowledge/ideas"
WHERE imp
GROUP BY status
SORT length(rows) DESC
```

---
관련 맵: [[Active-Board]] · [[Forgotten]] · [[Home]]
