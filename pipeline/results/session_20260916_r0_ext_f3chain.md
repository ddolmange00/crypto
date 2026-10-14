# Session 2026-09-16 — R0 EXT 정책 + F3 체인 (대표님 지시)

> 지시 1: EXT를 정식 worker로 등록하지 말고 external/manual fix lane으로
> 유지. 영구 registry는 연구 worker만. EXT는 defect ticket의
> implementation owner일 뿐 의사결정 권한 없음. completion은 항상
> UNVERIFIED, 대응 R6 재감사 PASS 후에만 검증 증거로 승격.
> 지시 2: T-R6-003 결과 반영 — F1 PASS, F2 PASS, F3 BLOCKER. T-FIX-001을
> 닫지 말고 F3-only remediation을 EXT lane에 READY로, F1/F2 재수정 금지,
> A-001 계속 ON_HOLD. F3 remediation 후 R6 re-audit을 dependency로
> 생성하고, 그 PASS 전 golden v2/regression/Phase2 진행 금지.

## 1. 코드 변경 (R0, 기존 LAB 무수정)

- `schema.py`: `EXT_OWNER` 상수를 schema로 승격(deps/core 공유).
- `core.py::registry()`: 비-worker id(EXT 포함)가 registry에 있으면
  `FenceViolation` — 영구 등록 불가 코드 강제.
- `core.py::verify_completion()`: EXT가 UNVERIFIED가 아닌 결과를 내면
  거부. task `acceptance` 계약 추가 — 증거에 서약 키=기대값이 없거나
  다르면 승격 거부(F1/F2 재수정 금지의 기계적 부분).
- `core.py::dispatch()`: EXT는 manual backend만 허용, 그 외는
  `BackendUnavailable` + `DISPATCH_REFUSED` 기록.
- `deps.py`: 미등록 owner + EXT가 아닌 경우 dispatch 거부(방어 이중화).
- `core.py::create_task()`: `acceptance` 파라미터.
- `r0cli.py::create-task`: `--acceptance-json`.
- 해석 기록: 지시문의 "R0/R1/R2/R3/R6만"은 "EXT를 등록하지 말라"는
  취지로 읽고 R4(gated portfolio worker, D3·원래 스펙에 존재)는 유지.
  R4 삭제가 의도였다면 지시해 달라.

## 2. 데이터 적용 (전부 R0 API 경유, 이벤트 기록)

- `C-T-R6-003.json` PASS (F1 PASS, F2 PASS, F3 BLOCKER — 대표님 보고를
  `reported_by: representative`로 명시, F3 사유 창작 없음, 상세 R6 기록
  연결 대기) + erratum 7/7 R0 재실측(`C:/pt/r0e2`) → `verify`로
  T-R6-003 DONE. T-FIX-001은 손대지 않음(BLOCKED/A-003 유지).
- A-004(신규, gate): F3 remediation evidence filed → R6 re-audit 활성화.
- T-FIX-002(신규, EXT, QUEUED → **READY**): F3-only, acceptance
  `{scope: F3-only, f1_f2_untouched: true}`, DO-NOT-TOUCH 명시.
- T-R6-004(신규, R6, BLOCKED behind A-004): F3 remediation 재감사.
- R6/R1/R0 STATUS next_action 갱신. A-001 ON_HOLD 유지.

## 3. 테스트와 결과

- R0 suite — **80 passed** (신규 5: EXT manual-only/UNVERIFIED-only,
  registry guard×2, acceptance×2, unknown owner).
- `safety_invariant_check.py --skip-env-keys --paths research/lab/_coord/...`
  — **PASS**.
- `next.ready` = **[T-FIX-002]** 유일. blocked: T-FIX-001(A-003),
  T-R1-P2-001(A-001 ON_HOLD), T-R4-001(D3), T-R6-002(A-002),
  T-R6-004(A-004). pending A-002/A-003/A-004, on_hold A-001.
- tracked 변경 0 유지 (`git diff`空, HOLDOUT 미소비, `.env` 무접촉).

## 4. 남은 것

- T-FIX-002 manual dispatch packet 발행(지시 시) → EXT lane 작업 →
  C-T-FIX-002 UNVERIFIED 제출(acceptance 서약 포함) → A-004 승인 →
  T-R6-004 → PASS 시 golden v2 → regression → A-003 → A-001 해제 검토.
- F3 BLOCKER 상세 사유의 R6 기록 연결 (현재 artifact에 명시적 pending).
- 외부 검수(opus code-reviewer)·커밋·`tests/auto_trade` 회귀는 대기.
