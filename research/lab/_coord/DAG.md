# R0 Dependency DAG

```
                    ┌─────────────────────┐
                    │ R2 integrity gates  │
                    │ 14 (2144d129)       │
                    │ 16 resample-v2      │
                    │ (4ec3e04a, 실측)    │
                    └─────────┬───────────┘
                              │ D1 SATISFIED
                              ▼
              ┌───────────────────────────────┐
              │ R1 Phase-2 prereg v1          │
              │ SUBMITTED, A-001 PENDING      │
              │ (승인 전까지 NOT effective)   │
              └───────────────┬───────────────┘
                              │ 승인 후
                              ▼
                    Phase-2 research-era runs
                       (T-R1-P2-001 QUEUED)

┌──────────────────┐      ┌──────────────────────┐
│ R1 Phase-1 zoo   │      │ R3 execution DONE    │
│ FROZEN:          │      │ fc7c398f, 24 passed  │
│ NO DISCOVERY     │      └──────────┬───────────┘
│ (Z1/Z4/Z5 WEAK,  │                 │ D2 SATISFIED
│  Z2/Z3 DEAD)     │                 ▼
└────────┬─────────┘      ┌──────────────────────┐
         │                │ R6 execution audit   │
         │ D3 BLOCKED     │ (T-R6-002 QUEUED)    │
         │ 적격 alpha 0   │ ※현 checkout에 R3    │
         ▼                │  트리 없음 → 대기    │
┌──────────────────┐      └──────────────────────┘
│ R4 portfolio     │
│ (T-R4-001 QUEUED │
│  dispatch=hard   │
│  fail exit 3)    │
└──────────────────┘
```

## 규칙 (dependencies.json, r0/deps.py가 강제)

- **D1** — R2 integrity PASS → R1 Phase-2 prereg enabled. SATISFIED.
  증거: `2144d129` 14 gates + `4ec3e04a` resample-v2 16 gates(R0 실측
  `C:/pt/r0ki`), full lab 45 passed, archive untouched, session 기록.
- **D2** — R3 execution DONE → R6 execution audit enabled. SATISFIED.
  증거: `fc7c398f`, `r3_execution/tests` 24 passed, session 기록.
- **D3** — R1 validated alpha가 아래 전부 만족 → R4 task 생성 가능. BLOCKED.
  `r4_alpha_criteria`: verdict ALIVE + TEST EV>0 + |rho|<0.4 +
  2x-cost EV>0 + trades≥20 + 단일 regime ≤80% |EV|.
  현재 평가(CLOSED): Z1 WEAK / Z2 DEAD / Z3 DEAD / Z4 WEAK / Z5 WEAK —
  적격 0 (`FREEZE.md` + `ledger_zoo.json`).

## 전이

- `dispatch`는 depends_on 전 규칙 SATISFIED + (필요시) approval APPROVED
  일 때만 ACTIVE로 전이, 아니면 hard-fail(큐 불변). ON_HOLD는
  APPROVED가 아니므로 차단 유지.
- `verify`는 completion artifact(PASS + test_suite + 통과 수≥1) 검증 후
  task DONE + worker DONE. FAIL이면 FAILED, UNVERIFIED면 승격 거부.
- R4 게이트 재평가는 `evaluate_r4_gate`로만 — 새 validated alpha가
  나오면 R1이 verdict dict를 handoff하고 R0가 판정한다.

## 재감사 체인 (2026-09-16 대표님 지시, A-001 ON_HOLD 사유)

F1/F2/F3 FIX(증거 `completions/C-T-FIX-001.json`, UNVERIFIED — 자체
승격 불가) 이후 순서. T-R6-003 재감사 결과: **F1 PASS, F2 PASS,
F3 BLOCKER** (`completions/C-T-R6-003.json`, DONE — 감사가 끝난 것이지
전부 green이 아니다). T-FIX-001은 닫지 않는다.

```
T-R6-003 DONE (F1/F2 PASS, F3 BLOCKER)
  -> T-FIX-002 F3-only remediation, EXT lane: evidence C-T-FIX-002 FILED
     (UNVERIFIED, R0-measured 5/7/58+1, F1/F2 behaviorally preserved 7/7;
      verify refuses promotion, exit 4 실측) — task now gated behind
      A-003 (re-dispatch 불가).
  -> A-004 APPROVED (evidence-filed 조건 충족, 대표님 지시로 승인)
  -> T-R6-004 R6 re-audit **DONE — F3 PASS / BLOCKER RESOLVED**
     (`completions/C-T-R6-004.json`; R0 재실측 12/12 + 58+1, tracked 0,
     golden/HOLDOUT 무접촉, 우회 경로 static 확인). C-T-FIX-002는 이로써
     검증 증거로 승격됨 (EVIDENCE_VERIFIED; T-FIX-002 자체는 A-003까지
     BLOCKED 유지).
  -> **다음 actionable: A-005 F1 chronology spec 승인(대표님)** →
     T-GOLDEN-V2 (EXT, BLOCKED behind A-005; 신규 파일만, old golden
     보존은 fence + acceptance 이중 강제)
  -> PASS => 승인된 chronology specification 확인
  -> C-T-FIX-002 UNVERIFIED 제출
  -> A-004 승인 (F3 remediation evidence filed)
  -> T-R6-004 R6 re-audit (BLOCKED behind A-004)
  -> PASS => 승인된 chronology specification 확인
  -> golden fixture v2 + provenance 갱신
  -> full LAB regression green
  -> A-003 (FIX evidence acceptance) 승인 가능
  -> A-001 ON_HOLD 해제 검토
```

- T-R6-002는 D2 SATISFIED와 별개로 artifact 부재:
  `BLOCKED/MISSING_ARTIFACT`, A-002(R3 artifact branch/worktree
  resolution) 승인 전까지 실행 금지.
- T-FIX-001(owner EXT, 기록 전용)은 A-003 PENDING으로 계속 BLOCKED.
- EXT 정책: 영구 registry 등록 금지(코드 강제 — `registry()`가
  비-worker id를 거부), manual-only dispatch, UNVERIFIED-only 제출,
  검증 증거 승격은 대응 R6 재감사 PASS 경로로만.
