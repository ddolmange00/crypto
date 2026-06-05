---
type: inbox-rule
updated: 2026-06-06
---

# 📥 _inbox — 미분류 임시함 (triage 규칙)

> 묻힘 방지의 1차 관문. 새 아이디어·메모는 일단 여기 던진다.
> **규칙: 태그 + phase + impact가 붙기 전엔 inbox를 못 떠난다.**

## 흐름
```
새 생각 → _inbox/날짜_슬러그.md (대충 적어도 됨)
   ↓ triage (태그·phase·impact 부여)
knowledge/ideas/IMP-###.md  (정식 원자노트)
   ↓ 착수 결정
state/backlog/AB-####.md     (활성 작업)
```

## triage 미완료 감시 (Dataview)
```dataview
LIST
FROM "_inbox"
WHERE file.name != "README"
```
여기 오래 남은 게 있으면 = 분류 누락. 비우는 게 목표.
