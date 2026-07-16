---
type: implementation-plan
status: active
updated: 2026-07-16
component: 08_manage
code_target: 00_auto_trade/src/auto_trade/manage/
---

# 08_manage 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/manage/
  __init__.py
  models.py          21 situations, lifecycle, action, proposal, decision
  classifier.py      hard/soft concurrent fact extraction
  priority.py        one-action lattice and suppression journal
  lifecycle.py       pure replayable state reducer
  conviction.py      freshness-aware orthogonal soft evidence
  stops.py           no-retreat/CAS, BE, volatility trail candidates
  payoff.py          partial/runner/time-stop candidates
  adds.py            planned ladder/pyramid eligibility, quantity-free intent
  secondary.py       support/reversal resolver, EXIT_ONLY reverse
  llm.py             proposal validation and deterministic clamps
  intent.py          ManageDecision -> 06-compatible intent
  journal.py         append-only decision/effect attribution
  service.py         one tick orchestration, no broker imports
  ports.py           position/scenario/frame/journal protocols
```

## 2. TDD 순서

### M1 models/21 enum

- exactly 21 unique Situation values.
- action and priority enums, immutable Position/ManageFrame/Decision.
- finite/timezone/identity/version validation.

### M2 priority resolver

- exhaustive pairwise priority matrix.
- invalidation cannot be offset by conviction/LLM.
- same priority risk-reduction tie-break.
- deterministic suppressed-candidate evidence.

### M3 idempotency/lifecycle

- same position/frame/version same decision id.
- same-tick concurrent calls one effect claim.
- hysteresis for soft state; hard events immediate.
- EXIT_PENDING/UNKNOWN blocks second mutation.

### M4 stop/payoff

- long/short no-retreat and position-version CAS.
- bar-0/low-MFE tighten policy, BE, partial, runner trail.
- transaction-cost and action-friction floor.
- missing stop/protection debt path.

### M5 add

- unplanned/martingale/consumed leg reject.
- ladder event and pyramid winner proof.
- quantity-free ManageIntent, fresh 06 aggregate approval required.
- partial/unknown/protection debt blocks add.

### M6 secondary/reverse

- one resolver for same/opposite/correlated signal.
- reversal emits EXIT_ONLY.
- only terminal exit event enables fresh 03-07 opposite pipeline.
- cancel/fill race never produces unintended hedge.

### M7 LLM proposal

- strict schema/identity/frame/version/TTL/confidence.
- no P0/P1 relaxation, no stop retreat, no direct size.
- malformed/timeout parity with deterministic result.
- prompt/raw/parsed/clamp/final replay journal.

### M8 06/07 integration

- add/reduce/exit/protection intent action matrix.
- risk-reducing carve-out but identity/qty checks remain.
- 07 UNKNOWN/protection debt feedback into lifecycle.
- no raw broker/executor import architecture test.

### M9 attribution/replay

- chosen and suppressed candidates, R coordinates, costs, markouts.
- deterministic full journal replay.
- counterfactual runner/exit-regret records without parallel execution path.

### M10 property/stress

- all situation combinations and long/short symmetry.
- stale/missing/NaN frame matrix.
- concurrent position version updates.
- restart from every pending state.

## 3. 기존 파일 수정·삭제

1. `trade/manage/lifecycle_state.py`: pure classification을 V3 lifecycle로 이식 후 env fallback 제거.
2. `trade/manage/manage_conviction.py`: hard invalidation 제거, freshness/group calibration 추가.
3. `trade/manage/position_monitor.py`, `manage_playbook.py`: one-tick service로 교체.
4. `trade/manage/secondary_signal.py`, `reverse_exit.py`: REVERSE direct-open 제거, EXIT_ONLY로 교체.
5. chandelier/BE/partial/time-stop 모듈: candidate calculators로 축소하고 Position 직접 mutation 제거.
6. `trade/learn/ai_native/action_executor.py`: broker/risk_submit 호출 삭제; typed proposal adapter만 유지.
7. `trade/execute/event_reduce_executor.py`: 06/07 risk-reducing intent 경로로 흡수 후 삭제.
8. `config/settings.py`: 관리 방식 ON/OFF와 중복 env 제거, 숫자 calibration schema 한 곳으로 통합.

삭제 조건: caller graph가 V3 service 하나로 수렴하고 open position/state migration, replay parity, 06/07 통합,
safety scan, 대표님 cutover 승인을 확인한 뒤다.

## 4. 상태

- [x] legacy 관리/LLM 주문 경로 1차 감사
- [x] stop/regime/LLM position-management 조사
- [x] 21 situation과 priority 계약
- [x] M1 models/21 enum
- [x] M2 priority resolver
- [ ] M3 idempotency/lifecycle
- [~] M4 stop/payoff (long/short no-retreat pure clamp 완료; version CAS/payoff 잔여)
- [ ] M5 add
- [ ] M6 secondary/reverse
- [~] M7 LLM proposal (typed identity/version/TTL/confidence schema, hard-priority precedence,
  no-retreat/distance/action/fraction clamps 구현; prompt adapter·journal·06 intent routing 잔여)
- [ ] M8 06/07 integration
- [ ] M9 attribution/replay
- [ ] M10 property/stress
- [ ] legacy migration/delete

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/manage
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/manage tests/auto_trade/risk tests/auto_trade/execute
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n 'submit_order|Broker|REVERSE|risk_submit' 00_auto_trade/src/auto_trade/manage
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/manage 00_auto_trade/src/auto_trade/execute
```
