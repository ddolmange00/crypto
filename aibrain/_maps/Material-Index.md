---
type: map
title: Material Index
updated: 2026-06-14
---

# 📦 Material Index — 원천 자료를 모듈/시스템별 한눈에

> 대표님 지시(2026-06-14): 던진/자가생성 자료를 *어떤 모듈·시스템에 적용*할지 분류해 따로 놀지 않게.
> MATERIAL(원천 자료) = IDEA(IMP 원자노트)와 별개 계층. 흐름: _inbox → classify(타깃 모듈) → knowledge/materials/MAT-### → 파생 IMP/AB.
> 자료 추가 = `knowledge/_material_template.md` 복사 → frontmatter(target_modules/systems) 채움 → 여기 자동 인덱스.

## 타깃 모듈별 자료 (그룹)
```dataview
TABLE rows.file.link AS 자료, rows.classification AS 분류, rows.status AS 상태
FROM "knowledge/materials"
WHERE material
FLATTEN target_modules AS 모듈
GROUP BY 모듈
SORT 모듈 ASC
```

## 타깃 시스템별 자료
```dataview
TABLE rows.file.link AS 자료, rows.classification AS 분류
FROM "knowledge/materials"
WHERE material
FLATTEN target_systems AS 시스템
GROUP BY 시스템
```

## 전체 자료 (flat)
```dataview
TABLE source_type AS 출처, origin AS 생성, target_modules AS 모듈, classification AS 분류, status AS 상태
FROM "knowledge/materials"
WHERE material
SORT updated DESC
```

## 미분류 감시 (inbox 자료)
```dataview
LIST
FROM "_inbox"
WHERE file.name != "README"
```
> 여기 오래 남은 자료 = 분류 누락. 타깃 모듈 붙여 materials/ 로 옮길 것.
