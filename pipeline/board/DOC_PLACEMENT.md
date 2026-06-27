# DOC_PLACEMENT — 새 문서는 어디로 가는가 (증식 방지 규칙)

> 작성: 2026-06-27 (REPO_CONSOLIDATION_PLAN Phase 2). 목적: "문서가 정리 안 되고 계속 생긴다"의 근본 = 관심사별 SSOT 부재 → 이 표로 못박는다.
> **철칙: 새 doc 이 아래 SSOT 중 하나에 귀속되지 않으면 만들지 않는다.** (별도 폴더·중복 시스템 신설 금지.)

## 관심사별 단일 SSOT

| 무엇을 쓰나 | 어디에 (SSOT) | 형식 |
|---|---|---|
| 활성 Phase·다음작업·컴포넌트 상태 | `pipeline/board/PHASE_STATUS.md` | 1개 보드(누적 갱신) |
| 엔진별 계획·설계·자료조사 | `flow/<layer>/<pkg>/` (plan·research·설계 co-located) | 엔진당 1곳, **날짜 누적** |
| **지시 1건 활성 작업기록(설계계획→구현)** | `pipeline/tasks/YYYY-MM-DD_<slug>.md` | **임시 scratch — 완료시 distill 후 삭제** |
| 세션 결과·증거 | `pipeline/results/session_<날짜>_<주제>.md` | 세션당 1개 |
| 외부자료 마이닝 기록 | `pipeline/material_intake/` + `~/aibrain/library/ABSORPTION_LEDGER.md` | intake 레코드 + 흡수 매핑 |
| 영속 사실(교훈·선호·결정) | memory 파일(자동 recall) | 사실당 1개 원자 파일 |
| 교차프로젝트 지식·스킬·도구 | `~/aibrain/library/`(domains/shared/_registry) | 라이브러리 + 흡수원장 |
| backlog 이력 | `pipeline/board/REGISTRY.md`(동결) | append-only 아카이브 |
| 범용 행동도리·가드 | `AGENTS.md` + `project_brain/engine/POLICY.md`·`APPROVAL.md` | 도리 SSOT |
| 정적 레퍼런스(불변자료) | `docs/`(REFERENCES_100·architecture 등) | 읽기전용 참고 |

## 신규 doc 결정 트리

1. **대표님 지시 1건 작업 시작?** → `pipeline/tasks/<날짜>_<slug>.md` 생성(설계계획→구현 기록). **완료시 distill(설계→flow·증거→results·Phase→board) 후 삭제.**
2. 엔진 방향·설계·자료조사? → `flow/<layer>/<pkg>/`(plan·research). **새 파일 X, 누적.**
3. Phase 큰틀/상태? → `board/PHASE_STATUS.md`.
4. 세션 결과? → `pipeline/results/session_*` 1개.
5. 외부자료? → material_intake + 흡수원장. 영속 교훈/결정? → memory.
6. 위 어디에도 안 맞음 → **만들지 마라**(임시면 `/tmp`).

## Frontmatter 표준 (Obsidian/Dataview 색인 — 신규 .md 권장)

신규 문서 상단에 YAML frontmatter. 이게 Obsidian Dataview 쿼리 키 = 탐색 자동화.
```yaml
---
type: design | task | result | board | reference | research   # 문서 종류
status: active | done | dormant | superseded                  # 생애상태
component: observe/analysis | decide/signal | ... (해당 시)     # flow 엔진 매핑
updated: YYYY-MM-DD
tags: [crypto, ...]
---
```
- 탐색 허브 = 루트 `Home.md`(MOC). Dataview 설치 시 활성 tasks·flow 설계·최근 results 자동표.
- frontmatter 없어도 폴더/mtime 기반 Dataview는 동작(있으면 더 풍부한 쿼리).

## 가지치기 정책 (증식 억제)

- **`pipeline/results/`**: 세션결과는 누적된다. **분기마다** 6개월 초과분을 `pipeline/results/_archive/<YYYY-Q#>/` 로 이동(삭제 아님). ⚠️ 이동 전 `rg -l "results/session_<파일>" --glob '!_archive/**'` 로 참조 확인(참조 있으면 보존). git 추적이라 가역.
- **`flow/`**: 패키지당 1파일 유지. 새 슬라이스는 그 파일에 날짜 섹션 추가(새 파일 금지).
- **`docs/` 겹침**: 활성 설계는 `pipeline/board`가 canonical. `docs/{architecture,strategy,reviews,research}` 는 **정적/역사 참고**로만(활성 작업 두지 말 것). `docs/REFERENCES_100.md` = 불변 레퍼런스(유지).

## 은퇴된 시스템 (다시 만들지 말 것)

- `project_brain/state·knowledge`(자율 OODA 뇌 인스턴스·306 ideas) = 2026-06-27 은퇴(`~/CRYPTO_project_brain_archive_20260627.tar.gz`). backlog/journal/idea 시스템 **재신설 금지** — 위 SSOT로 대체됨. `project_brain/engine`(도리)만 유지.
- brain-tooling 스크립트(aibrain_dashboard·daily_briefing·aibrain_validate_state·aibrain_manifest·activation_readiness·install_dashboard_hook) = 삭제(git 복구가능). 재생성 금지.
