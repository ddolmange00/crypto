# improvements/ — 개선 아이디어 관리 폴더

## 구조

```
improvements/
  PHASE_STATUS.md      ← 현재 실행 Phase + 다음 작업 (운영 보드, 우선 확인)
  PHASE_FILE_INDEX.md  ← 잔존 Phase 문서 처리 상태/참고 우선순위
  PROJECT_FILE_INDEX.md ← 프로젝트 파일/폴더 역할 + 정리 후보 분류
  REGISTRY.md          ← 전체 아이디어 목록 + backlog Phase 배정 + 상태
  README.md            ← 이 파일
  ../material_intake/   ← 사용자가 준 자료에서 아이디어 추출/분류 기록
  ../orchestrator.md     ← 작업 성격별 에이전트/역할 라우팅 가이드
  ../prompts/researcher.md ← 구현 전 코드베이스/자료 조사 전담 프롬프트
  ../prompts/material_idea_analyst.md ← 자료 분석/아이디어 도출용 재사용 프롬프트
  ../prompts/blog_writer.md ← 블로그 글 생성용 프롬프트
  ../prompts/blog_reviewer.md ← 블로그 초안 검수용 프롬프트
  ../prompts/media_planner.md ← 블로그 미디어/다이어그램 기획 프롬프트
  ../prompts/notion_publisher.md ← 노션 업로드/발행 프롬프트
  ../blog/               ← 개발일지/블로그 초안과 발행본
  ideas/
    IMP-XXX_제목.md    ← 개별 아이디어 상세 스펙
```

## 운영 기준

- 현재 실행 Phase는 `PHASE_STATUS.md`만 기준으로 한다.
- `REGISTRY.md`의 Phase 번호는 backlog 분류이며, active 실행 순서를 자동으로 대체하지 않는다.
- `HANDOFF_CODEX.md`, `CLAUDE.md`, 과거 round/session 문서의 Phase 번호는 처리된 이력 또는 참고 자료다.
- Phase 문서 간 충돌이 있으면 `PHASE_STATUS.md` → `PHASE_FILE_INDEX.md` → `REGISTRY.md` 순서로 판단한다.
- 파일/폴더 용도나 삭제·보존 판단은 `PROJECT_FILE_INDEX.md`를 먼저 확인한다.
- 사용자가 자료를 주면 `pipeline/material_intake/`에 먼저 source-based idea record를 남긴 뒤, 구체화된 아이디어만 `REGISTRY.md` 또는 `ideas/IMP-XXX_*.md`로 승격한다.

## 사용 규칙

1. **새 아이디어** → 먼저 `PHASE_STATUS.md`의 현재 Phase에 흡수 가능한지 판단
2. **현재 Phase 밖 아이디어** → `REGISTRY.md` 미분류 대기 또는 적절한 backlog Phase에 추가
3. **자료 기반 아이디어** → `pipeline/material_intake/YYYYMMDD_HHMM_<slug>.md`에 근거와 routing 기록
4. **구체화 필요** → `ideas/IMP-XXX_제목.md` 개별 파일 작성
5. **Phase 완료 후** → `PHASE_STATUS.md`를 먼저 갱신하고 필요 시 `REGISTRY.md` 상태를 ✅ 완료 또는 ❌ 기각으로 업데이트
6. **기각 이유** → 개별 파일에 "기각 이유" 섹션 추가 후 보존

## 현재 실행 순서 v2

| 순서 | Phase | 상태 |
|---|---|---|
| 1 | Phase 0 - Runtime safety and testnet baseline | DONE |
| 2 | Phase 1 - Entry signal, tier, risk, and logging foundation | DONE |
| 3 | Phase 2 - Policy evidence and tier quality | DONE |
| 4 | Phase 3 - LLM dynamic position manager operationalization | ACTIVE |
| 5 | Phase 4 - Backtest/shadow fidelity and validation pipeline | PARTIAL |
| 6 | Phase 5 - Execution hardening and exchange-native protection | PARTIAL |
| 7 | Phase 6 - Data-driven self-evolution and policy tuning | BLOCKED |
| 8 | Phase 7 - Cleanup, API adoption, and deferred infrastructure | DEFERRED |

현재 바로 이어서 할 작업은 `PHASE_STATUS.md`의 `Current Work Queue`에 있는
`Phase 3 paper-shadow dry-run evidence collection`다.

## Legacy backlog Phase

아래 표는 `REGISTRY.md`의 과거 backlog Phase 분류다. 현재 실행 순서가 아니다.

| Registry Phase | 처리 상태 |
|---|---|
| 1~5 | 대부분 처리됨/기록 보존 |
| 6~7 | 부분 처리됨, 운영 검증 대기 항목 포함 |
| 8 | hook backlog reference. 현재 v2 Phase 3/4/5/7로 항목별 매핑 |
| 9 | 현재 v2 Phase 6. 데이터 누적 후 진행 |
