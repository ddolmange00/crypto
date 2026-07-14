# pipeline/board/ — 운영 보드 (인덱스·이력·레퍼런스)

> 2026-07-06 재편: phase/plan 설계 문서 산재 정리 + PHASE_STATUS 은퇴. 이 폴더 = **인덱스·backlog 이력·
> env/도구 레퍼런스**만. 활성 설계·진행상태·작업방식은 아래 SSOT로 이관.

## 현 운영 SSOT (여기 아님 — 가리킬 뿐)

| 무엇 | SSOT |
|---|---|
| **설계·목표 아키텍처·로드맵(P0~P6)·운영도리·안전불변식** | `flow_V2/SYSTEM_FLOW_MAP.md` (Part A~E, 단일 설계 권위) |
| **진행상태(컴포넌트 현상태·다음)·완료 로그** | `pipeline/board/phase/{PROGRESS,DONE,DETAIL}.md` |
| **엔진별 계획·설계·자료조사** | `flow/<NN_component>/{structure,plan,research}.md` |
| **작업방식·거버넌스(문서배치·완료게이트)** | `docs/governance/` |
| **세션 증거** | `pipeline/results/session_*` |

## 이 폴더에 남는 것 (인덱스·이력·레퍼런스)

| 파일 | 역할 |
|---|---|
| `phase/PROGRESS.md` · `DONE.md` · `DETAIL.md` | 진행 보드 / 완료 로그 / 디테일 포인터 (활성 진행 SSOT) |
| `PROJECT_FILE_INDEX.md` | 레포 파일·폴더 역할 분류(읽기측) |
| `ENV_FLAGS_HISTORY.md` | env 플래그 도입근거·이력 SSOT (CLAUDE.md §4 참조) |
| `FLOW_RESTRUCTURE_MAP.md` | flow 10컴포넌트 재편 마스터맵 (10 structure.md 참조) |
| `TOOLING_LEDGER.md` | 설치 도구·MCP·스킬 원장 |
| `REGISTRY.md` (동결) | 과거 IMP backlog 이력 아카이브 (append-only, active 순서 아님) |
| `PHASE_FILE_INDEX.md` | (레거시) 옛 Phase 라벨 처리상태 — 10컴포넌트 단일화로 대부분 obsolete |
| `PHASE_STATUS.md` | **은퇴 tombstone** (2026-07-06 → SYSTEM_FLOW_MAP + phase/PROGRESS 로 redirect) |
| `superseded/` · `reports/` | 은퇴 설계·완료 캠페인 아카이브 / 진단 리포트 |

## 규칙

- 새 문서 배치·가지치기 규칙 = `docs/governance/DOC_PLACEMENT.md`(쓰기측 SSOT). 완료 게이트 = `docs/governance/PHASE_GATE_CHECKLISTS.md`.
- 진행 갱신은 저장된 세션결과 + 테스트 + 실파일 근거로만(의도만으로 완료 표기 금지). 서브에이전트는 phase 보드 직접 갱신 금지(lead 전용).
- 새 아이디어 = SYSTEM_FLOW_MAP 로드맵에 흡수 가능한지 먼저 판단 → 아니면 REGISTRY(미분류) 또는 `ideas/IMP-XXX_*.md`.
