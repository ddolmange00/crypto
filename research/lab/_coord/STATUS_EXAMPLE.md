# R0 status 실제 출력 예시 (2026-09-16, 브랜치 data/kraken-ingest-20260916)

`python research/lab/_coord/r0cli.py status` 실측 출력 그대로:

```text
R0 LAB STATUS
============================================================
[    RUNNING     ] R0 Research Orchestrator (control plane)
  task=T-R0-001 commit=- tests=-
  next: External lane switched worktree to data/kraken-ingest-20260916 @4ec3e04a mid-session. R0 adapted bookkeeping; R3 tree absent on this branch.
[WAITING_APPROVAL] R1 Alpha Research
  task=T-R1-002 commit=- tests=31 passed
  blocked_by=approval:A-001
  needs_approval=A-001
  next: Await representative decision on A-001. No runs under prereg v1 until APPROVED.
[      DONE      ] R2 Data Engineering
  task=- commit=4ec3e04a tests=16 passed
  next: resample-v2 (input-order + empty buckets, transform v2) measured 16/16 by R0. Idle otherwise.
[      DONE      ] R3 Execution Research
  task=- commit=fc7c398f tests=24 passed
  next: Tree absent on current checkout (branch data/kraken-ingest-20260916 predates R3 commit). Last evidence: fc7c398f, 24 passed. No action until checkout containing R3.
[    BLOCKED     ] R4 Portfolio Research (gated)
  task=T-R4-001 commit=- tests=-
  blocked_by=dependency:D3
  next: Wait for D3 (qualifying ALIVE alpha). Dispatch attempts hard-fail until then.
[      DONE      ] R6 Adversarial Validation
  task=- commit=- tests=78 passed
  next: Idle. T-R6-002 (execution-attribution audit, D2 enabled) blocked: R3 tree absent on current checkout.
------------------------------------------------------------
DEPENDENCIES
  D1 [SATISFIED] R2 integrity PASS -> R1 Phase-2 preregistration (task T-R1-002 approval + task T-R1-P2-001 execution)
  D2 [SATISFIED] R3 execution DONE -> R6 execution audit (task T-R6-002)
  D3 [BLOCKED] R1 validated alpha meeting r4_alpha_criteria -> R4 portfolio task creation (task T-R4-001)
  R4 gate: CLOSED — zero qualifying alphas (qualifying=[])
------------------------------------------------------------
DECISIONS NEEDED NOW
  APPROVE/REJECT A-001: Phase-2 preregistration v1 effectiveness (from R1)
  D3: An R4 portfolio task may be created ONLY when at least one R1 validated alpha satisfies ALL predefined r4_alpha_criteria.
```

`r0cli.py next` (dispatch 가능/불가 + 대기 승인):

```json
{
  "ready": ["T-R6-002"],
  "blocked": [
    {"task": "T-R1-P2-001",
     "reason": "task T-R1-P2-001 blocked: approval A-001 is PENDING (need APPROVED)"},
    {"task": "T-R4-001",
     "reason": "task T-R4-001 blocked: dependencies not SATISFIED: ['D3']"}
  ],
  "pending_approvals": ["A-001"]
}
```

의존성 미충족 dispatch는 hard-fail (exit 3, 큐 불변):

```text
$ r0cli.py dispatch T-R4-001
DEPENDENCY HARD-FAIL: task T-R4-001 blocked: dependencies not SATISFIED: ['D3']
RC=3
```

알려진 뉘앙스: `next`의 ready는 의존성 평면 기준이다. 체크아웃 현실
(예: 현 브랜치에 R3 트리 없음)은 worker STATUS의 next_action에 별도
기록된다. checkout-awareness는 향후 과제(세션 기록 참조).
