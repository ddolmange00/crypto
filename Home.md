---
type: board
title: CRYPTO_PROJECT — Home
status: active
updated: 2026-06-27
tags: [crypto, moc, home]
---

# 🏠 CRYPTO_PROJECT — Home (탐색 허브 / MOC)

> 프로젝트 전체를 한 곳에서. 링크는 **항상** 작동, 아래 표는 **Dataview 설치 시** 자동 갱신.
> 계층: **board**(큰틀) → **flow**(엔진별) → **tasks**(지금 작업) → **results**(완료증거) + **~/aibrain**(지식).

---

## 🎯 지금 (Phase / 큰틀)
- [[PROGRESS]] — 진행 보드 (컴포넌트 현상태·다음) · [[SYSTEM_FLOW_MAP]] — 설계·로드맵
- [[STAGE1_REMAINING_PLAN]] — 남은 작업
- [[DOC_PLACEMENT]] — 새 문서·파일 어디로 (배치 규칙)
- [[PROJECT_FILE_INDEX]] — 파일/폴더 분류

## 📋 활성 작업 (tasks) — 지시 1건 in-flight
폴더: `pipeline/tasks/` ([[pipeline/tasks/README|규칙]])
```dataview
LIST FROM "pipeline/tasks" WHERE file.name != "README"
```

## 🔧 엔진별 (flow) — 계획·설계·자료
폴더: `flow/<layer>/<pkg>/` · 컴포넌트 ↔ flow 매핑은 [[SYSTEM_FLOW_MAP]] 10컴포넌트 표.
```dataview
TABLE file.folder AS 엔진경로 FROM "flow" WHERE contains(file.name,"REDESIGN") OR contains(file.name,"DESIGN") OR contains(file.name,"OVERHAUL") OR contains(file.name,"SPEC") SORT file.folder
```

## 📊 최근 세션결과 (results)
```dataview
TABLE file.mtime AS 수정 FROM "pipeline/results" WHERE file.name != "SESSION_RESULT_TEMPLATE" AND file.name != "ROLE_OUTPUT_CONTRACT" SORT file.mtime DESC LIMIT 12
```

## 📚 지식·아이디어 (외부 vault)
- `~/aibrain/` — 도메인 큐레이션 + **흡수원장**(출처→자산→모듈). crypto 도메인: ideas·architecture·research intake.
- 프로젝트에 필요한 자산은 여기서 꺼내 flow에 분배.

## 🗺️ 핵심 도리·안전
- [[AGENTS]] — 작업방식 SSOT (슬라이스 절차·검수·운영 SSOT)
- [[CLAUDE]] — 안전 정책(§2 실거래차단·킬스위치) + 도리 digest
- 독립검수: `/deep-review`(다관점) + `/indie-review`(로컬 deepseek-r1)

---

## ℹ️ 이 Home 을 제대로 쓰려면 (대표님 1회)
1. Obsidian → 설정 → **커뮤니티 플러그인** → "제한 모드 끄기"
2. **Dataview** 활성화 (이미 `.obsidian/plugins/dataview/`에 받아둠 — 목록에서 켜기만)
3. 설정 → 모양/시작 → 이 `Home.md` 를 시작 노트로 (또는 즐겨찾기 고정)
→ 이후 위 표가 자동 채워지고, task/설계/결과가 생기면 **자동 반영**(폴더 안 뒤져도 됨).
