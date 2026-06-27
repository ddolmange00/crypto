# Phase DETAIL — 디테일 항목 인덱스 (CRYPTO_PROJECT)

> phase 3분류 중 *디테일*(활성/대기 작업의 상세). 보드=[PROGRESS](PROGRESS.md) · 완료=[DONE](DONE.md).
> 중복 SSOT 금지 — 본 파일은 권위 디테일 소스를 *가리키는 인덱스*. 신규 상세는 해당 SSOT 에 기록 후 여기 1줄.

## 활성 트랙 디테일 SSOT
| 영역 | 디테일 SSOT |
|---|---|
| 매매 재설계(섹터·결함·설계) | [SYSTEM_REBUILD_EXECUTION_PLAN.md](../SYSTEM_REBUILD_EXECUTION_PLAN.md) §8 진행로그·§9 차용맵·§1.5 Thesis·§5 D1~D6 |
| 전략(무엇을 매매) | [TRADING_SYSTEM_REDESIGN_BLUEPRINT.md](../TRADING_SYSTEM_REDESIGN_BLUEPRINT.md) §0 |
| 구조(모듈화) | [PIPELINE_RESTRUCTURE_PLAN.md](../PIPELINE_RESTRUCTURE_PLAN.md) |
| 활성 backlog(AB) | `project_brain/state/backlog/` (SSOT) |
| backlog 히스토리 | [REGISTRY.md](../REGISTRY.md) (동결 archive) |
| active phase 권위 | [PHASE_STATUS.md](../PHASE_STATUS.md) (§Backlog By Phase·§Current Work Queue·§Deferred) |

## 잔존 작업 큐 (재설계, 우선순)
1. **Phase 1.5 S3** — ThesisBuilder veto 실배선(scenario_queue dispatch, S1-fix revert 패턴 = 설계 §4-3). 🚦 대표님 D-conf/D5/D-side/D-ev 확인.
2. cov-* test 경화 — build_entry_decision carry(ADA 키스톤·learning_loop) 미테스트 + 1-1b short-side + is_zone sl_basis branch + stop_floor executor 통합.
3. 잔존 S2(deep-review): placeholder-55/quality-gate(1-8 연계) · dedup 방향(Phase1-4=D6 resolver) · crash-mid-submit(fire-after-save 본질).
4. 잔존 S3(deep-review): 나머지 doc/coverage.
5. Phase 0 방식고정(레거시 15토글+legacy 경로 삭제) — R0 후.

## 열린 결정 (대표님)
- 키스톤 D-conf/D5/D-side/D-ev (S3 전), 커밋·재시작 타이밍, 외부시스템 코드 물리이전 여부. 상세 [SYSTEM_REBUILD_EXECUTION_PLAN.md §5/§10](../SYSTEM_REBUILD_EXECUTION_PLAN.md).
