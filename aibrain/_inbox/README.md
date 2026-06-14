---
type: inbox-rule
updated: 2026-06-06
---

# 📥 _inbox — 미분류 임시함 (triage 규칙)

> 묻힘 방지의 1차 관문. 새 아이디어·메모·**자료**는 일단 여기 던진다.
> **규칙: 분류(아이디어=태그·phase·impact / 자료=타깃 모듈·시스템)가 붙기 전엔 inbox를 못 떠난다.**

## 흐름 — 2갈래 (아이디어 vs 자료, 2026-06-14 업그레이드)
```
새 생각/메모 → _inbox/날짜_슬러그.md
   ↓ triage (태그·phase·impact)
knowledge/ideas/IMP-###.md      (정식 원자노트)        [💡 Idea-Index]
   ↓ 착수 결정
state/backlog/AB-####.md         (활성 작업)

원천 자료(대표님 투척 / 자가생성: 기사·github·논문·데이터·스샷)
   → _inbox/날짜_슬러그.md (원문은 research/ 등) 
   ↓ classify (⭐ 어떤 *모듈·시스템*에 적용? — _material_template 통제어휘)
knowledge/materials/MAT-###.md  (타깃 매핑 + 차용가능/금지)  [📦 Material-Index]
   ↓ 실행가능하면 파생
knowledge/ideas/IMP-### → state/backlog/AB-####
```
> 핵심: **자료가 "어떤 모듈에 쓰일지" 분류돼야 따로 놀지 않는다**(github §주제교차 = MAT-0001 모델).

## triage 미완료 감시 (Dataview)
```dataview
LIST
FROM "_inbox"
WHERE file.name != "README"
```
여기 오래 남은 게 있으면 = 분류 누락. 비우는 게 목표.
