# Session 2026-09-16 — R0 Research Orchestrator 구축 (control plane)

> 대표님 지시: R1/R2/R3/R6 개별 순회 없이 단일 control plane에서 LAB 연구
> 상태·의존성·승인·handoff 관리. R0는 순수 orchestration (alpha 생성·튜닝·
> 백테스트 결과 선택 금지). 기존 R1/R2/R3/R6 작업물 파괴·재작성 금지,
> 현재 상태를 registry에 bootstrap.
> 7단계 중 브리핑·승인→실행→해당 테스트→(외부 검수·커밋은 대표님 OK 대기).

## 1. 목표·완료조건

- `research/lab/_coord/`에 machine-readable registry/queue/DAG/STATUS/
  approvals/handoffs/event log + R0 CLI(`status/next/dispatch/approve/
  reject/block/resume/handoff/history`).
- 의존성 코드 강제(D1/D2/D3, 미충족 hard-fail), git isolation 강제,
  안전 fence를 unit/integration test로 증명.
- 제출: status 실제 출력·DAG·registry·safety tests·
  crash/restart recovery·concurrent update test·운영 README·
  production/C-E1/HOLDOUT 변경 0 증명·전체 regression.

## 2. 변경 파일 (신규만, 기존 LAB 무수정 — 전부 untracked 신규)

- `research/lab/_coord/r0/` — `schema/store/safety/deps/backends/core`
  + `r0cli.py` (stdlib only, 외부 의존 0).
- `research/lab/_coord/tests/` — 66 tests + `coord_fixture.py`.
- `research/lab/_coord/` 데이터: `registry/tasks/dependencies/approvals.json`,
  `status/*.json`, `handoffs/`, `completions/`, `events.jsonl`,
  `README/DAG/STATUS_EXAMPLE.md`.
- 본 세션 기록 1건.

## 3. 실행한 테스트와 결과

- R0: `pytest research/lab/_coord/tests --basetemp=C:/pt/r0s*` —
  **66 passed** (5회 연속 전체 green; 1회 transient Windows 파일경합은
  `save_json` 재시도 추가로 해소 후 5회 연속 green).
- `safety_invariant_check.py --skip-env-keys --paths research/lab/_coord/...`
  — **PASS** (최초 1 warning+1 error는 테스트 입력 문자열이 스캐너에
  걸린 것으로, deny-list 회귀 테스트 정석(런타임 조립)으로 수정 후 PASS).
- LAB regression (현 브랜치 `data/kraken-ingest-20260916` @`4ec3e04a`):
  - `strategy_campaign_bt/tests` — **53 passed, 1 failed**
    (`test_c1_golden_parity_holds`; 아래 §5).
  - `r4_portfolio/tests` + `_coord/tests` — **74 passed**.
  - `test_kraken_integrity.py` 단독 — **16 passed** (D1 resample-v2 증거).
  - `r3_execution`: 현 브랜치에 트리 없음(브랜치가 `fc7c398f` 이전에서
    분기). 최종 증거 `fc7c398f` 24 passed 유지, 트리 복원 시도 안 함
    (타 레인 영역).

## 4. Bootstrap 증거 (실측만)

- R2: `2144d129` 14 gates + `4ec3e04a` resample-v2 16 gates(R0 직접 실측),
  archive untouched, full lab 45 passed(세션 기록) → D1 SATISFIED.
- R1: Phase-1 NO DISCOVERY / PROVISIONAL FREEZE (`FREEZE.md` digest
  `ba2483d3…`, suite 31 passed) + prereg v1 SUBMITTED(A-001 PENDING) →
  WAITING_APPROVAL.
- R3: `fc7c398f` 24 passed → DONE, D2 SATISFIED.
- R6: read-only sweep 45+33 passed, FAIL 9 + LATENT 3 기록, tracked 수정 0
  → DONE. R6 레인의 `4ec3e04a` fix(R6 L2 대응)도 artifact로 기록.
- D3 BLOCKED: freeze verdicts 전수 재평가(Z1 WEAK/Z2 DEAD/Z3 DEAD/Z4 WEAK/
  Z5 WEAK) → 적격 0. `dispatch T-R4-001` hard-fail(exit 3) 실측.
- Backends: `codex/claude/grok/opencode` CLI 존재 확인, 그러나
  세션 생성·감시 API 없음 → manual만 ACTIVE, auto는 hard-fail + 사유
  (가장하지 않음).

## 5. 남은 위험·미해결 (고치지 않음 — 범위 밖 / 규칙상 중단)

1. **`test_c1_golden_parity_hold
...[truncated 2087 chars]