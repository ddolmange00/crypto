---
type: implementation-plan
status: active
updated: 2026-07-16
component: 05_entry
code_target: 00_auto_trade/src/auto_trade/entry/
---

# 05_entry 세부 구현계획

## 1. 완료 정의

`ScenarioCandidate + 최신 SymbolSnapshot + LegRuntime`을 순수 평가해 정확히 하나의 상태 이벤트와 필요 시
불변 `EntryIntent`를 만들고, 이를 06 port로만 전달한다. 05는 수량·레버리지·브로커 주문을 모른다.

## 2. 구현 트리

```text
00_auto_trade/src/auto_trade/entry/
  __init__.py
  models.py             EntryIntent, TriggerEvidence, decision/result enums
  lifecycle.py          LegState, LegRuntime, EntryEvent, legal transitions
  trigger.py            TriggerEvaluator protocol + typed evaluator registry
  validity.py           invalidation/expiry/data health precedence
  reducer.py            pure reduce(runtime, event/context)
  watcher.py            scenario/snapshot evaluation, at most one command
  idempotency.py        deterministic intent id + payload digest
  ports.py              RiskIntentSink/EventStore protocols only
  service.py            append-before-publish single-writer orchestration
```

`00_auto_trade/05_entry/`는 문서 인덱스만 유지한다.

## 3. TDD 슬라이스

### E1 계약과 금지필드

RED:
- EntryIntent에 qty/notional/leverage/risk_cash가 없는지 검사.
- scenario·leg·frame·allocation·price geometry가 불일치하면 생성 실패.
- deterministic id와 payload collision 테스트.

GREEN:
- immutable models, enum, canonical digest.

### E2 상태전이 reducer

RED:
- legal transition matrix 전수.
- terminal 상태 재무장 거부.
- 동일 event id 반복은 no-op.
- revision 역행 거부.

GREEN:
- pure transition table, append-only EntryEvent.

### E3 trigger/validity 우선순위

RED:
- invalidation+trigger 동시 = INVALIDATED.
- expiry+approach = EXPIRED.
- missing/stale field = DEFER.
- unsupported market overlay = HALT_NEW/CANCEL_RESTING intent.

GREEN:
- hard priority lattice와 typed evaluation result.

### E4 watcher

RED:
- 04 좌표 밖 mark에서 intent 0.
- confirmation 없는 touch에서 intent 0.
- valid confirmation에서 intent 1.
- 같은 tick 재평가에서 intent 중복 0.

GREEN:
- blueprint event/confirmation registry를 호출하되 좌표는 읽기만 함.

### E5 reservation handoff

RED:
- 첫 leg가 모든 예정 risk-increasing leg의 fraction을 동일 group으로 전달.
- leg2/add는 기존 approval 재사용 불가.
- invalidation/cancel/expiry에서 release command 1회.

GREEN:
- 금액 없는 ReservationIntent와 06 port.

### E6 persistence/replay/concurrency

RED:
- append 실패 시 publish 0.
- CAS 충돌 시 재평가하며 intent 중복 0.
- `SUBMISSION_PENDING` durable commit 뒤 lock 밖에서 07 호출.
- crash 후 replay projection 동일.
- late fill은 terminal 사실을 보존하고 protective reconcile event 발행.

GREEN:
- 10 adapter 위의 store protocol과 single-writer service.

### E7 06/07/08 통합

- 06 RiskApproval/RiskDenial event adapter.
- 07 order lifecycle event adapter.
- FILLED/PARTIAL은 08 position ownership handoff.
- 05에서 07 직접 호출 0 architecture test.

## 4. 파일 처분 계획

| 기존 파일/기능 | 조치 | 시점 |
|---|---|---|
| `trade/strategy/scenario/confirm.py` | 순수 확인식만 `entry/trigger.py`로 추출 | E3 |
| `trade/strategy/scenario/queue.py` | lock/atomic/replay 아이디어만 추출, dynamic dict 상태기계 폐기 | E6/cutover |
| `trade/strategy/scenario/fire.py` | scenario signal 재조립 제거, EntryIntent로 대체 | E4/cutover |
| `trade/strategy/scenario/pipeline.py` | executor/broker/risk 역의존 전체 제거 | E7/cutover |
| `trade/entry/executor.py` | watcher/grade/leverage/ladder/risk/submit 분해 후 삭제 | 05~07 통합 뒤 |
| `trade/entry/gate_policy.py` | 사용 중인 안전정책은 06, 진입 사건은 05로 분류 후 원본 삭제 | E7 |
| `trade/entry/grade.py` | grade audit label은 03/09로, size/fire 권한 제거 | E7 |
| `tests/test_scenario_queue.py` 계열 | typed replay/concurrency test로 치환 | E2~E6 |
| `tests/test_scenario_pipeline.py` | 05→06 port 통합 test로 치환 | E7 |

삭제는 호출부 0, state migration, open scenario drain 증거 뒤 한 번에 수행한다. 기존 dirty 파일을 임의로
되돌리지 않는다.

## 5. Goal 수정 사항

1. `CapitalPlan`을 `AllocationPlan`으로 교체.
2. grade passthrough를 sizing key로 설명한 문구 삭제.
3. OrderRequest 대신 `EntryIntent` 정의.
4. qty/notional/leverage hint 삭제.
5. 05→06→07 결과 이벤트 왕복 계약 추가.
6. paper 전용 표현을 public-mainnet-data shadow + no-order simulator로 명확화.

## 6. 구현 순서와 현재 상태

- [x] legacy producer/consumer 감사
- [x] 외부 이벤트 FSM/idempotency 자료조사
- [x] 권한·스키마·우선순위 설계
- [x] E1 models/idempotency
- [x] E2 lifecycle reducer
- [x] E3 validity/trigger (pullback touch/reclaim evaluator + fail-closed registry)
- [x] E3a Blueprint evaluator completeness (L4 exact leg1/leg2 trigger keys, registered invalidation rule,
  `not_before` source-bar boundary, same-source leg2 금지와 next-closed-M3 arm 종단 fixture)
- [x] E4 watcher (single-tick one-action, hard invalidation/expiry precedence)
- [ ] E5 reservation handoff
- [ ] E6 store/replay/concurrency
- [ ] E7 06/07/08 통합
- [ ] legacy state migration/drain/delete

## 7. 검증 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/entry
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/scenario tests/auto_trade/entry tests/auto_trade/risk tests/auto_trade/execute
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "os\.getenv|submit_order|broker|quantity|notional|leverage|risk_cash" \
  00_auto_trade/src/auto_trade/entry
```

마지막 `rg`는 모델 필드·import 위반 여부를 사람이 판정한다. 문자열 0건만으로 완료 주장하지 않는다.

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소.**

- [ ] **S2 트리거/무효화 레지스트리 갭 → 5/8 blueprint 영구 DEFER (V2 매매0 병 재발)** (`entry/trigger.py:179-196` 4키 vs 8필요, `entry/watcher.py:162-165,181-184`) — breakout·sweep_reversal·fvg·naked_poc·trendline 사망(**파일럿 2/3 포함**). watcher가 `KeyError`/`ValueError`를 조용한 `_defer`로 삼켜 "시장 조용"과 구별 불가 = 매매0 병 재발. → 미등록 evaluator 등록 + **레지스트리 완전성 테스트**(전 blueprint의 (event,confirmation)·observation_rule이 반드시 resolve) + 조용한 `_defer`를 **기동 시점 fail-fast**로 승격. (quant S2-3 + grok #5) ★최우선
- [ ] **S2 touch_reclaim not_before 가드 부재** (`entry/trigger.py:66-103` vs sibling `:123-145`) — `candles[-1]` 무조건 → 시나리오 생성 전 종가로 즉시 확정 = 새 정보 0. sibling엔 `not_before` 있음(비대칭). → `not_before` 가드 추가. (quant S2-6)
- [ ] **S2 latent — invalidation이 leg timeframe 키잉** (`entry/watcher.py:91`) — scenario-level 무효화가 `leg.trigger.timeframe` 사용. 현재 scalp3m 양 leg 3m이라 무해, leg별 다른 TF 순간 깨짐. → 시나리오 레벨 TF로 사전분리(§3-J). (quant S2-13)
- [ ] **S2 latent — mark_inside_band 라벨/동작 불일치** (`entry/trigger.py:106-120,185`) — confirmation 문자열은 `closed_rejection_body`인데 closed-bar 검사 없음. → 라벨대로 closed-bar 계약 구현 or 라벨 정정. (safety+quant S2-14)
