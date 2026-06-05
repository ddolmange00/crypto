---
type: knowledge-readme
updated: 2026-06-06
---

# knowledge/ — 원자화된 지식

> 거대 파일(REGISTRY 409KB)에 묻힌 280개 아이디어를 1노트=1아이디어로 분해하는 곳.

## 현황 (2026-06-06)
- 예시 3개 생성: [[IMP-356-360]] · [[IMP-205]] · [[IMP-075]] (형식 시연)
- 템플릿: `ideas/_TEMPLATE.md`
- **전체 280개 마이그레이션 = AB-0008 (추적 중)**

## 마이그레이션 방식 (AB-0008)
REGISTRY 280 IMP를 frontmatter 원자노트로 분해. 일괄은 서브에이전트 병렬(general-purpose ×N)로
REGISTRY 섹션을 나눠 변환. 변환 규칙:
- 1 IMP = 1 파일 `ideas/IMP-###.md`, frontmatter(status/phase/impact/tags) 필수
- 본문은 REGISTRY 원문 요약 + source 포인터 (거대 텍스트 복제 X)
- 완료(✅)도 status:done으로 보존 (히스토리 = 그래프에 남김, 묻지 않음)

## 원칙
- frontmatter 없는 노트 금지 (Dataview 연료).
- phase 미배정은 `unassigned` 명시 → [[Forgotten]]이 감시.
