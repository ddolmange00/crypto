---
type: map
title: Active Board
updated: 2026-06-06
---

# 🎯 Active Board (자동 — 손 갱신 0)

> `.aibrain/state/backlog/`의 활성 item을 Dataview가 실시간 생성. stale 불가능.
> (Dataview 플러그인 필요. 없으면 빈 표로 보임.)

## 진행 중 / 대기 (우선순위순)

```dataview
TABLE status AS 상태, priority AS 우선, impact_scope AS 임팩트, (date(today) - file.mtime).day + "d" AS "유휴"
FROM "state/backlog"
WHERE status = "in-progress" OR status = "backlog"
SORT priority ASC, file.mtime ASC
```

## 승인 대기

```dataview
TABLE priority AS 우선, title AS 제목
FROM "state/backlog"
WHERE status = "awaiting-approval"
```

## 의존성 막힌 항목

```dataview
TABLE depends_on AS "선행 필요"
FROM "state/backlog"
WHERE status = "backlog" AND depends_on
```

---
관련 맵: [[Idea-Index]] · [[Forgotten]] · [[Home]]
