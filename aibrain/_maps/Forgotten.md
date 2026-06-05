---
type: map
title: Forgotten — 묻힘 방지
updated: 2026-06-06
---

# ⏳ Forgotten (묻힌 기록·아이디어 자동 수면 위로)

> 주인님의 "묻히는 기록·아이디어 없게"를 구조로 보장하는 핵심 맵.
> 오래 안 건드린 backlog/아이디어를 Dataview가 매번 끌어올린다.

## 30일+ 방치된 backlog

```dataview
TABLE priority AS 우선, (date(today) - file.mtime).day + "d" AS "방치"
FROM "state/backlog"
WHERE status = "backlog" AND (date(today) - file.mtime) > dur("30 days")
SORT file.mtime ASC
```

## 60일+ 방치된 아이디어 (knowledge)

```dataview
TABLE phase AS Phase, impact AS 임팩트, (date(today) - file.mtime).day + "d" AS "방치"
FROM "knowledge/ideas"
WHERE status = "backlog" AND (date(today) - file.mtime) > dur("60 days")
SORT impact ASC, file.mtime ASC
```

## Phase 미배정 아이디어 (분류 누락)

```dataview
LIST
FROM "knowledge/ideas"
WHERE phase = "unassigned" OR !phase
```

---
주기 점검: 메타사이클/주간 리뷰 때 이 맵을 먼저 본다. 여기 뜬 건 "되살릴지/기각할지" 결정.
관련 맵: [[Active-Board]] · [[Idea-Index]] · [[Home]]
