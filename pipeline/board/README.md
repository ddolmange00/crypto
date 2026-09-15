# pipeline/board/ — 이력·레퍼런스

> 2026-07-19 재편: 활성 계획은 루트 `PHASE.md`와 `01_flow_V3/`로 이관했다. 이 폴더는 파일 분류,
> frozen backlog history, env/tooling reference만 보존한다.

## 현 운영 SSOT (여기 아님 — 가리킬 뿐)

| 무엇 | SSOT |
|---|---|
| **제품 전체 계획·현재 Phase** | `PHASE.md` |
| **V3 중앙 큐·계층별 상세** | `01_flow_V3/PLAN.md` · `01_flow_V3/<NN_*>/{Goal,plan,research}.md` |
| **V2 역사 문서** | `docs/research/2026-08-08-flow-v2-archive/flow_V2/` (라이브 V2 코드는 `5dbc104`로 purge — 설계 문서만 보존, 현재 계획 권위 아님) |
| **작업방식·거버넌스(문서배치·완료게이트)** | `docs/governance/` |
| **세션 증거** | `pipeline/results/session_*` |

## 이 폴더에 남는 것 (인덱스·이력·레퍼런스)

| 파일 | 역할 |
|---|---|
| `PROJECT_FILE_INDEX.md` | 레포 파일·폴더 역할 분류(읽기측) |
| `ENV_FLAGS_HISTORY.md` | env 플래그 도입근거·이력 SSOT (CLAUDE.md §4 참조) |
| `FLOW_RESTRUCTURE_MAP.md` | flow 10컴포넌트 재편 마스터맵 (10 structure.md 참조) |
| `TOOLING_LEDGER.md` | 설치 도구·MCP·스킬 원장 |
| `REGISTRY.md` (동결) | 과거 IMP backlog 이력 아카이브 (append-only, active 순서 아님) |
| `reports/` | 진단 리포트 |

## 규칙

- 새 문서 배치·가지치기 규칙 = `docs/governance/DOC_PLACEMENT.md`.
- 진행 갱신은 저장된 세션결과 + 테스트 + 실파일 근거로만 한다. 서브에이전트는 `PHASE.md`를 직접 갱신하지 않는다.
