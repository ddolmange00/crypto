# Session 2026-09-16 — R0 A-001 HOLD + 재감사 체인 (대표님 지시)

> 지시: A-001 승인하지 말고 HOLD/BLOCK. 사유 — R6 blocking infra audit
> 이후 F1/F2/F3 FIX 완료, 그러나 `test_c1_golden_parity_holds`가
> chronology 변경으로 실패 중, FIX에 대한 R6 독립 재감사 미완료.
> 재감사 PASS → 승인된 chronology spec → golden fixture v2/provenance →
> full regression green 순서 전 R1 Phase-2 execution은 BLOCKED 유지.
> FIX 결과는 evidence 등록하되 자체 승격 금지, R6 re-audit task READY로,
> R3 트리 부재 중 R6 execution audit는 BLOCKED/MISSING_ARTIFACT.

## 1. R0 실측 (지시의 사실 전제 확인)

- `test_infra_erratum.py` — **7 passed** (R0 직접 실측, `C:/pt/r0e1`).
- FIX 7 파일 전부 untracked·미커밋 (병렬 레인 작업물, R0 무접촉).
- FIX 7 파일 safety scan — **PASS** (`--skip-env-keys`; 기록의 타임아웃은
  env-key lint 포함 실행 때문으로 판단).
- c1 parity 실패는 chronology 파급(기록 §5의 4 problems와 일치) — HOLD
  사유와 실측 일치.
- `verify completions/C-T-FIX-001.json` → FENCE VIOLATION(exit 4)으로
  승격 거부 실측 (UNVERIFIED).

## 2. 적용 (전부 R0 API 경유, 이벤트 로그 기록)

- A-001: PENDING → **ON_HOLD** (대표님 사유 전문을 note에 보존).
- A-002(신규, artifact): R3 artifact branch/worktree resolution, PENDING.
- T-R6-002: D2 SATISFIED 유지 + A-002 게이트 + **BLOCKED/
  MISSING_ARTIFACT** (artifact 있는 checkout resolve 전 실행 금지).
- A-003(신규, acceptance): FIX evidence acceptance — 재감사 PASS →
  chronology spec → golden v2+provenance → regression green 후 승인.
- T-FIX-001(신규, owner EXT=외부 병렬 레인, 기록 전용): BLOCKED +
  A-003 게이트. 증거 `completions/C-T-FIX-001.json` **UNVERIFIED**
  (PASS로 읽히지 않음, `verify`가 거부).
- T-R6-003(신규, R6, QUEUED, 의존성 없음): **READY** — 다음 actionable.
- R1/R6/R0 STATUS next_action을 새 상태로 갱신.

## 3. 테스트와 결과

- R0 suite — **75 passed** (신규 `test_ops.py` 9건: hold 권한/전이,
  ON_HOLD 차단+해제, UNVERIFIED 거부, create/gate 검증, EXT 거부).
- `safety_invariant_check.py --skip-env-keys --paths research/lab/_coord/...`
  — **PASS**.
- `status`/`next` 출력으로 최종 상태 확인(아래 §5).

## 4. 코드 변경 (신규 R0 기능, 기존 LAB 무수정)

- `schema.py`: `APPROVAL_STATES += ON_HOLD`,
  `COMPLETION_RESULTS += UNVERIFIED`.
- `core.py`: `hold()` (대표님 전용, 사유 필수), `_decide`를
  PENDING/ON_HOLD에서 허용, `create_approval`/`create_task`/`gate_task`
  (검증+이벤트), `verify`의 UNVERIFIED 승격 거부, status에 ON_HOLD 섹션.
- `deps.py`: 미등록 owner task의 dispatch 거부.
- `r0cli.py`: `hold`/`create-approval`/`create-task`/`gate-task`.

## 5. 최종 상태 (실측 출력 요약)

- `next.ready` = **[T-R6-003]** 유일. blocked: T-R1-P2-001(A-001 ON_HOLD),
  T-R4-001(D3), T-R6-002(A-002 PENDING), T-FIX-001(EXT owner).
- pending: A-002, A-003. on_hold: A-001.
- production/C-E1/HOLDOUT tracked 변경 0 유지 (`git diff`空,
  manifest/lock 부재, `.env` 무접촉).

## 6. 남은 것 (대표님 결정 대기)

- T-R6-003 manual dispatch (R0가 packet 발행 가능, 실행 승인은 별도).
- A-002: R3 artifact 있는 branch/worktree 확인 후 승인.
- 재감사 PASS 후 chronology spec → golden v2 → regression → A-003 → A-001
  해제 검토 (각 단계 완료 시 R0에 task/artifact로 등록).
- 외부 검수(§11 infra=opus code-reviewer), 커밋, `tests/auto_trade` 회귀는
  기존 지시대로 대기.
