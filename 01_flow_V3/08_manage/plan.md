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

## 3-part 설계 반영 (2026-07-17 — 기존구현 검토+payoff 보완, lead 실코드 재검증)

> 핵심 판정: 정적 lattice 골격(P0~P5·21상황·no-retreat clamp·P0/P1 hard)=**유지·정합**. 하드 AND 재발 **없음**(anti-idea 안전). 결함은 반대편 — **payoff를 움직일 실체가 0**: conviction 층·payoff 계산기·06/07 라우팅·서비스 등 plan §1의 10파일 통째 미구현, `ManageDecision`은 **소비자 0인 섬**(lead grep 확인). HOLD_RUNNER가 no-op HOLD로 붕괴 = "winner 크게"의 미구현 지점.

### MF1 — 기존구현 봉합 (findings 실증)
- [ ] S2-3: `ClampedManagementProposal.__post_init__` 신설 — TIGHTEN_STOP+stop_price=None 거부(`llm.py:83-91`·`_fallback:106-118`이 action 무관 None 고정).
- [ ] **S3-1(payoff 급소)**: LLM escalate(위험↓) 무조건 통과(`llm.py:161-168`) → P4 HOLD runner를 LLM 단일 환각 호출로 FULL_EXIT 가능. → escalation 게이트(evidence 코러보레이션 or 동일 priority 밴드 제한). "winner 크게"에 정면 역행하는 지점.
- [ ] SSOT 통일: `_ACTION_RISK_ORDER`(priority.py:64-74) ≡ `_RISK_REDUCTION_ORDER`(llm.py:93-103) **byte-동일 중복**(lead 확인) → 단일 모듈.
- [ ] CANCEL_RESTING orphan: enum·순서표엔 있으나 `_POLICY` 생산 상황 0(lead 확인) → scale-in 무효화 상황 배선.
- [ ] Goal §3 "OR" 액션(EXIT_OR_REDUCE 등) 붕괴: enum 신설 아님 — conviction이 degree를 채우는 방식으로 흡수(과설계 회피, lead 채택).
- [ ] SCENARIO_EXPIRED→무조건 FULL_EXIT(priority.py:32): winner 만료 포지션 통째 컷 → conviction-degree로 EXIT_OR_REDUCE 복원.

### MF2 — conviction 층 신설 (단일 soft-band)
- [ ] `conviction.py`: 6 직교 그룹(momentum/structure/volume-flow/deriv/liquidity/event) 정규화[0,1]+freshness+missingness+half-life. hard fact 불포함(Goal §5).
- [ ] `conviction_delta∈[-1,+1]` → P3~P5의 trail 거리·partial 비율·time budget **연속 조절**(하드 게이트 아님). 한 번 계산→전 소비자 주입.

### MF3 — payoff 계산기 (winner 크게 / loser 빨리)
- [ ] `payoff.py` HOLD_RUNNER 실구현: **02 VPVR major + swing HL/LH 구조 트레일**(k×ATR 고립 금지 — anti-idea), bar-0 BE 억제(V2 MFE 버림 병력), conviction-scaled 거리, no-retreat 방향으로만.
- [ ] `stops.py` CAS: `expected_position_version` 파라미터(stale manager 덮어쓰기 거부 — Goal §4.2).
- [ ] 능동 조기컷: scenario.disqualifiers **사전정의**+after-cost일 때만, 미실현손실 단독 컷 금지(Goal §6). **arming = 셀별 09 IC 성숙**(env 토글 아님 — 원장 상태가 결정, 구조확정 3 정합). 구조 SL은 항상 ON.
- [ ] Runner survival curve + Exit regret decomposition(correct_invalidation|premature_stop|execution_cost|missed_runner) → 09 counterfactual 훅(병렬 실행경로 없이).

### MF4 — 2차진입 조건부 분할 (마틴게일 아님 — feedback 코드화)
- [ ] `adds.py`: LADDER(계획된 미소비 leg)/PYRAMID(winner proof) 트리거 — **price move 단독 발화 금지**.
- [ ] **셋업 재판정 게이트**: add 시점 thesis 생존 재판정(invalidation·disqualifier·debt=0·UNKNOWN=0). 무효→보류(fail-CLOSED, leg1 유지). `initial_r_cash` 분모 고정(attribution 무결).

### MF5 — 06/07 라우팅 신설 (구조확정 2 착지 — 현재 섬)
- [ ] `ManageDecision`에 required_downstream_route·proposed_geometry·idempotency_key·policy/model_version 추가(Goal §8 필수 필드 누락 봉합).
- [ ] `intent.py` 2레인: risk-INCREASE(ADD)→수량-free ManageIntent→**06 evaluate_management_intent**(R4'')→07 / risk-REDUCE→**07 ManagementApproval 보호레인**(X5b/X5c, kill 불차단).
- [ ] `service.py` one-tick 오케스트레이션 + broker/executor import 0 arch test.
- [ ] ⚠️의존: 06 R4''·07 X5b/X5c 선행 — 08 단독으로 못 닫음.

### 미확인
conviction factor 목록·정규화식·half-life 수치 = Stage 2 실측(계약 shape만 확정). 조기컷 임계·트레일 계수 = prior+shrinkage 대상.
