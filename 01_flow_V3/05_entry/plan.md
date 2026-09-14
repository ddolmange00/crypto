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

#### 2026-09-11 연구 보강 구현 계약 (S03/S08)

- [x] 전달된 확정봉 구간에서 생성 이후 침범→회복을 마지막 봉만 보고 잊지 않도록 출생 시각과 결속했다. 생성 전 사건·미래 봉은 배제한다. L2 candle-only 선언도 실제 registry에 배선했다. 누락·퇴출 이력은 후속 `ValidationCursor`·`scenario_legs.validation_json`·기존 `klines_range` 보충과 leg CAS로 구현·검증했다(아래 수명 이력 복원 및 [후속 증거](../../pipeline/results/session_20260911_algorithm_continuation.md)). pending/partial 집행 권한은 아래 최초 철회 계약으로 연결했고 지속 FVG 재검증은 잔여다.
- [x] FVG 출생 신선함 근거와 현재 mark 검사를 구분하고 동일 geometry 안의 typed 실행 조건 변경이 pristine 보존에 묻히지 않게 했다. 참고 설명·관측 갱신은 새 주문 기회로 만들지 않는다. 지속 FVG lifecycle 재검증은 별도 잔여다.
- [x] 실제 실행 선언 변경의 최초 철회를 intent CAS·claim·체결 권한에 결속했다. 기존 취소·부분체결·재시작 보호를 재사용하며 accepted maker의 기발생 사실은 대사·보호한다. 전 전략 지속 전제/FVG 재평가까지 완료한 것은 아니다.
- 검증: 관련 L1/L2/entry 표적167, 저장소100, 전체 엔진7435 passed/1 skipped. [실행·독립 검수](../../pipeline/results/session_20260911_algorithm_improvements.md).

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
- [~] E5 reservation handoff — 금액-free group 전달 실재(`models.py:72-73`→`risk/engine.py:280,306`); 잔여: release 커맨드 1회 계약(`release_reservation` 심볼 0건)
- [~] E6 store/replay/concurrency — 실체는 app 레인이 소유(`app/watch.py:172-182` CAS·`entry_execution.py:411-490` outbox/lease); entry/ 내 ports/service/reducer는 §2 트리와 불일치(소유권 이동 반영 필요)
- [~] E7 06/07/08 통합 — 05→06→07 파이프 실가동+arch test(`test_architecture.py:7`); 잔여: 06/07 결과→EntryEvent 되먹임 adapter(RISK_APPROVED~FILLED 생산자 0)
- [x] legacy state migration/drain/delete — ✅실물감사 2026-08-01: V2 purge `5dbc104`, legacy import 0건

## 7. 검증 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/entry
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/setup tests/auto_trade/entry tests/auto_trade/risk tests/auto_trade/execution
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "os\.getenv|submit_order|broker|quantity|notional|leverage|risk_cash" \
  00_auto_trade/src/auto_trade/entry
```

마지막 `rg`는 모델 필드·import 위반 여부를 사람이 판정한다. 문자열 0건만으로 완료 주장하지 않는다.

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소.**

- [x] **S2 트리거/무효화 레지스트리 갭 → 5/8 blueprint 영구 DEFER** — ✅해소(실물감사 2026-08-01): boot 불변식 ⑤·⑧로 원천봉쇄(`strategy/manifest.py:199-233,250-317`), 19/19 무기 evaluators 보유, 미배선=boot 실패 테스트(`test_composition.py:207`). 死 blueprint 0. (quant S2-3 + grok #5)
- [x] **S2 touch_reclaim not_before 가드 부재** — ✅완결(2026-08-01): 무가드 `touch_reclaim_evaluator` **삭제**(via-negativa — production 소비자 0 실확인, watcher 테스트는 테스트-소유 스텁으로 대체해 기대값 무손상). 라이브 재배선+회귀 잠금은 기왕 완료분. (quant S2-6)
- [ ] **S2 latent — invalidation이 leg timeframe 키잉** (`entry/watcher.py:91`) — scenario-level 무효화가 `leg.trigger.timeframe` 사용. 현재 scalp3m 양 leg 3m이라 무해, leg별 다른 TF 순간 깨짐. → 시나리오 레벨 TF로 사전분리(§3-J). (quant S2-13)
- [x] **S2 latent — mark_inside_band 라벨/동작 불일치** — ✅ 라벨 정정(2026-08-06): L4 생산 key를
  `mark_inside_rejection_body_window`로 교체하고, 기존 durable scenario key는 동일 evaluator alias로 유지했다.
  저장→새 store handle→production weapon registry→watch 회귀로 migration 없이 재시작 호환을 잠갔다.

## 3-part 설계 반영 (2026-07-17 — Wave 4, lead 재검증)

> 핵심 판정: models·lifecycle·trigger 뼈대·watcher 오케스트레이션·idempotency = organ 잔류(+FIX). trigger evaluator 3종 + invalidation evaluator = weapon 이동. **★S9 갭 봉합(lead 채택): `_INVALIDATION_EVALUATORS`(watcher.py:107-113)는 trigger와 대칭인 두 번째 하드코딩 레지스트리 — boot 불변식 ⑧(declared_invalidation_rules ⊆ invalidation_registry) 추가**(안 하면 R1 절반만 봉합 = §6 반쪽 리팩터). 死 5 blueprint 재실증(naked_poc·trendline·fvg=양쪽 死, breakout·sweep=trigger만 死 비대칭).

### E3b 레지스트리 완전성 = boot fail-closed (R1 원천봉쇄) ★최우선
- [x] trigger evaluator 3종 → weapon 소유 이동(`weapons/<id>/evaluators.py`로 개칭 착지), `build_default_trigger_evaluator_registry` 삭제 확인(src 0건). ✅실물감사 2026-08-01
- [x] **invalidation 레지스트리 대칭 이동** + `watch_leg`에 invalidation_registry 필수 주입(`watcher.py:92` 기본값 없음). ✅실물감사 2026-08-01
- [x] boot 불변식 ⑤ + **⑧**: 死 blueprint = 기동 실패로 승격(`manifest.py:225,297` → WeaponViolation + `test_composition.py:207`). ✅실물감사 2026-08-01
- [x] `_defer` 2종에서 미등록-rule 경로 제거 — ✅봉합(2026-08-01, 처방 등가형): `watcher.py` except을 ValueError(데이터 부족)로 협소화하고 **KeyError(레지스트리 갭)는 loud 전파**(boot 불변식 ⑤⑧의 런타임 백스톱). 별도 typed 예외 신설 대신 예외 클래스 분리로 동일 목적 달성 — "갭이 시장 조용으로 위장" 경로 소멸 + 구계약 테스트를 신계약으로 갱신(`test_watcher.py::test_unknown_invalidation_observation_rule_raises_loudly`).
- [x] 레지스트리 완전성 테스트: 전 활성 blueprint의 (event,confirmation)·observation_rule 필수 resolve(`validate_arsenal` + 부팅 강제). ✅실물감사 2026-08-01

### E3c evaluator 데이터 정직화
- [x] touch_reclaim 무가드 제거·not_before 계약과 mark_inside_band 라벨 정정 완료.
- [ ] **유일 잔여:** invalidation TF를 시나리오-레벨로 사전분리(현재 leg trigger TF 키잉 latent).

### E4b watcher precedence 재배치 (R8: intent 후 invalidation 소실)
- [x] watcher closed-bar producer 재배치(2026-08-06) — invalidation을 trigger 상태게이트보다 먼저 평가하고
  INTENT_EMITTED~CANCEL_PENDING에서 INVALIDATED를 생산한다. trigger `max_wait_seconds`는
  WAITING/APPROACHING/ARMED에만 적용하며 post-intent expiry는 intent TTL/passive deadline 소유다.
  real SqliteScenarioStore app/watch tick과 전 상태 pure matrix로 잠금했다.
- [x] post-intent zero-exposure 실행 경로(2026-08-06 강화) — durable closed-bar terminal이 later mark reclaim보다
  우선하며 claim·최초 passive accept·taker fill 트랜잭션이 owning leg를 원자 재검한다. 이미 accept된 maker tape
  fill만 경제사실로 보존·즉시 보호하고 taker fallback은 예외가 아니다. crash-restart·stale-read·각 commit seam
  회귀 잠금 완료.
- [ ] **잔여 경계:** 06/07 결과→EntryEvent adapter(RISK_APPROVED~CANCELLED/FILLED)의 production producer는
  아직 0건이라 APPROVED~CANCEL_PENDING watcher 계약은 미래 수신 계약이다. E7에서 되먹임 adapter를 배선하기
  전에는 “전 post-intent FSM 운영 완결”로 주장하지 않는다. leg2 전략 재판정도 별도 잔여다.

### E2b FSM cancel/partial 경합
- [x] reducer 계약: `(CANCEL_PENDING, PARTIAL_FILL) → CANCEL_PENDING` sticky로 후속 CANCELLED를 합법화했다.
  수량은 projection 소관이다. 단 production EntryEvent adapter 부재는 위 E7 잔여가 계속 소유한다.

### E5b dedup 키 = intent_id 단독 (safety S1-2 + codex 동시성 근본)
- [ ] client_order_id(entry_service.py:56)에서 payload_digest 제거 → **intent_id-only** 파생. 리스크 dedup(engine.py:86-87)에서 digest 동치 제거.
- [ ] payload_digest = **drift/conflict 탐지 전용 강등**(같은 intent_id·다른 digest = conflict — approval.py:71 기존 검사가 같은 row에서 비로소 정상 발화). 이중예약/이중주문 재현 테스트. conflict 처리 정책(reject vs 재조정) = E6 확정.

### E5c CellKey PIT resolve (부트스트랩 — 05 신책무)
- [x] intent 발화 시점 `CellKey`(strategy×regime×side×style)를 snapshot.captured_at 기준 PIT resolve → `CalibrationStore.lookup`(09 L4b) → EdgeEstimate(미졸업=bootstrap base_R). liquidity·event는 Stage 4 검증/보고 축이며 졸업 PK가 아니다. 05는 resolve만(크기=06), EntryIntent는 CellKey를 전체 intent payload digest에 묶어 보존한다. (Stage2 slice13, 2026-07-17)

### E4c 구간 진입 관측 (record-only)
- [ ] TriggerAssessment에 band_quality(밴드 내 상대위치·마찰) record-only — 06 참조용, EV 소스 전제 금지. 05는 발화 판정만.

### E8 라이브 결정 프레임 — 트리거를 "지금 시장이 있는 곳"에서 판정 (2026-09-05, 대표님 "실시간으로 진입")
- [x] 실측 근본원인: `mark_inside_band_evaluator` 가 45s 스캔 스냅샷의 mark 로 확정 → 5s 뒤 entry 틱의 live mid 는
  밴드 밖 → `band_drifted` ×3 → `band_drift_expired` 은퇴(2026-09-05 인텐트 2건 전부). 트리거 판정과 집행 재확인이
  **서로 다른 시계의 가격**을 봤다.
- [x] `app/ticks.watch_tick` → `_live_frames`: 심볼별 코히런트 스냅샷을 스트림 호가 mid 로 재앵커한 파생 프레임
  (`observe/live_frame.overlay_live_quote` — 캔들 불변, watermark 전진, `~live:<ms>`)으로 `run_scenario_watch_tick`
  실행. clause-(a) lookahead 가드(`coherent_watermark <= now`) 동일 적용 · **기저 스캔 프레임이 mark 신선도 한도
  (`mark_freshness_policy`) 안일 때만 오버레이**(quant REFUTE S1-1: watch 의 유일한 신선도 게이트가 mark 필드 재판정이라
  stale 스냅샷 위의 신선한 호가는 수 분 전 봉·레짐 위에서 레그를 무장시킬 수 있었다 — manage 레인과 같은 순서로 봉합) ·
  파생 mark 의 `received_monotonic` 은 주입 페어 시계 타임라인(F7 규율, `LiveQuoteMid.received_monotonic`). 소스에 seam
  없음/스트림 빈 캐시/비수치 한도 = byte-identical(무오버레이 시 원본 매핑 객체 그대로). 60s 마다 INFO census
  `watch live frames: k/n symbol-ticks … quote-vs-mark median X bps`(basis 실측). 잠금 =
  `tests/auto_trade/app/test_ticks_clock_seam.py`(live 5건) · `tests/auto_trade/market_data/test_live_frame.py`. 증거 =
  [세션 결과](../../pipeline/results/session_20260905_2000_live_decision_frame.md).
- [ ] 후속: `entry/trigger.py` 의 band 트리거가 quote mid 대신 **테이커가 실제로 넘는 터치**(LONG=ask) 를 봐야 하는지는
  집행 재확인(`entry_execution._prepare_and_claim` crossing_price) 과의 이중 판정 정합을 표본으로 판정.

## E-TC 트리거 계약 확장 (2026-07-17 lead 설계 — R1b-2 blocker 봉합, Stage2 슬라이스9) — ✅ 구현·검수 완료 07-17 (e10dc6a: B/S/L3/L1 승격 7/8 ACTIVE. 판정 1~9 전부 코드화. 검수 S0=0·기존 3종 회귀 없음. 증거 = session_20260717_1531)

> 근거 = R1b-2 0-A STOP(`pipeline/results/session_20260717_1426_stage2_slice8_r1b2_0a_blocked.md`): 죽은 5종의 근본 = 트리거/워처 계약이 전략 의미론을 표현 불가. 원칙 = **트리거 타이밍 의미론은 전략(weapon)이 소유**(구조확정 1) — 공용 빌더 하드코딩 금지.

1. **TriggerSpec 확장**: `not_before: datetime | None` 신설(post-scenario 사건 경계 — 시나리오 생성 사건 이후 봉/시각만 유효. L3 next-index retest = source close + 1 bar로 표현, B/S post-scenario 경계). watcher는 `now < not_before`면 평가 skip(expiry와 대칭).
2. **timeframe/patience 전략 소유**: `single_leg` 공용 빌더의 `TriggerSpec(…, 900, "1h")` 하드코딩 제거 → blueprint가 명시 전달(파라미터). B/S = M15 detector와 정합하는 값(각 blueprint 설계 기준 — 추측 금지, 하베스트 설계 대조).
3. **confirmation 모드 2종 공존 판정**: ⓐclosed-bar 확인형(돌파 재검증·retest 종가 확인) ⓑ**mark-window 접근형은 기존 패턴**(`entry/trigger.py` `touch_reclaim_evaluator`가 이미 mark 사용 — 검수 통과 이력). lookahead 불변식(R6) = 미래 데이터 금지이지 현재 mark 사실 금지가 아님. L1/L2의 current-mark 진입창 = ⓑ로 정당(브리프의 closed-bar-only는 과잉 일반화 — 정정).
4. **L2 fact lifecycle**: watcher 입력에 canonical NakedPocFact 부재 — 01 observe 생산자 축(S10 H4 동류). **L2만 이 축 해소 전 DISABLED 유지 허용**(억지 금지), 나머지 4종은 1~3으로 승격 가능.
5. 승격 순서: B·S·L3(계약 확장+evaluator) → L1(mark-window evaluator) → L2(fact 배선 후).

### E-TC 추가 판정 (2026-07-17 lead — codex 2차 STOP 해소: 타이밍 산술)
6. **B/S 대기 계약**: trigger patience = **3600s(4×M15)** · B/S detector detection TTL = **3600s**(→ scenario expiry도 3600s로 열림). 근거 = retest 의미론(leg2 재시험은 수 봉 내 완결이 설계 전제 — 하베스트 2-leg 돌파 설계·TA 표준 관행상 되돌림 창 2~6봉, 4봉 상한 채택). 두 값 모두 **튜닝 다이얼 후보로 명시**(직관 magic number 아님 — 설계 prior, Stage 2 페이퍼 실측 대상).
7. **L3 목표 봉 경계 = 포함**: evaluator 조건 `close_time >= not_before`(정확히 not_before에 닫힌 목표 봉 = 유효). watcher skip = `captured_at < not_before`(미도달만 skip). L3 detector detection TTL = **1800s**(목표 봉 close +900s 이후 1 patience 봉 — inclusive expiry보다 목표 종가가 항상 앞서도록).
8. watcher: `not_before` skip 분기 추가(필드는 기구현 — models.py:51 확인됨). expiry 의미론(inclusive)은 불변 — TTL 사이징으로 해소.
9. **(3차 판정) B/S patience/TTL = 4500s** — 설계 의도 = "후속 M15 종가 4개 보장"인데 3600s는 inclusive expiry에서 4번째 종가(+3600)가 만료와 겹쳐 3개만 유효(off-by-one). 4500s로 4개 종가 보장(옵션2 — expiry 의미론 불변). 다이얼 성격 동일.
10. **구현·독립검수 완료 (2026-07-17, Stage2 슬라이스9)**: 공용 빌더의 timing 하드코딩을 제거하고 B/S=`M15·4500s·source watermark not_before`, L3=`M15·900s·next-close not_before·detection TTL 1800s`, L1=`mark-window` evaluator로 조립했다. watcher는 expiry 우선순위를 보존한 채 `captured_at < not_before`만 skip하고 L3 evaluator만 `close_time >= not_before`를 사용한다(기존 B/S/BM1/L4의 strict source-bar exclusion 불변). 독립 REFUTE에서 발견한 **detector TTL split-authority**는 B/S 최솟값 4500s·L3 최솟값 1800s의 fail-closed parameter 계약으로 근본 봉합했다. B/S/L3/L1은 `ACTIVE`, L2만 canonical NakedPocFact watcher input 전까지 `DISABLED`다. 검증 범위는 양방향 B/S 네 번째 후속 M15 종가(+3600) 도달·정확한 +4500 expiry, L3 pre-boundary skip·exact-not_before 포함·정확한 +1800 expiry, L1 양방향 mark-window→intent 정적 production assembly다. **실제 `ScanPipeline` consumer 배선은 이 슬라이스의 완료 주장에 포함하지 않으며 `PLAN.md` Phase 3 잔여 항목으로 유지한다.**

## E-ACC 수용(acceptance) 진입 경로 — 리테스트 이중요구 봉합 (2026-09-04)

> 실측 근거: 2026-09-03 20:00~01:00 KST 램프(BTC +4.1%). 시나리오 5건(BTC·DOGE·SOL·XRP·ETH,
> 전부 `B_breakout_day` LONG, 방향 5/5 정답)이 **전부 `breakout_retest` 대기로 사망**했다.
> 생성 시 mark 는 밴드 위 +0.27%~+3.24%, 이후 최저가가 밴드에 닿은 사례 0/5.
> 잔존 증거(runtime.sqlite3 `scenarios`/`scenario_legs`, read-only): B 시나리오 4건 중
> 레그 3건 `expired`·1건 `waiting`, 발화 0.

- **근본원인(코드 사실):** `entry/trigger.py:163-165` 의 되돌파 술어는 LONG 확정에
  `candle.low <= band.high` 를 요구한다. `weapons/B_breakout_day/detectors.py:90-96` 의
  `_setup` 은 **이미** 확정봉 리테스트(`retest.low <= level.hi*(1+tol)` ∧
  `retest.close > level.hi`)를 요구하므로, 05 의 요구는 **같은 리테스트의 이중 요구**다.
  수직 상승에서는 두 번째가 `max_wait_seconds=4500` 안에 성립하지 않는다.
- **조치:** `B_breakout_day` blueprint 가 프레임마다 경로를 고른다.
  - `breakout_acceptance` / `mark_inside_accepted_break_zone` — 마지막 **확정봉** 종가가
    돌파 레벨 너머이고 진입→무효화 거리가 `1.50 x ATR(M15,14)` 이내일 때. 밴드 =
    `[level.hi, close + 0.25 x ATR]`(숏 대칭), 무효화·목표 기하는 불변.
  - `breakout_retest` — 그 외 전부(종전과 byte-identical).
- **추격 방지(구조적·binary):** 수용 종가가 레벨에서 `1.50 x ATR` 넘게 달아났으면 경로
  미성립 — 점수 임계가 아니라 "스톱이 구조가 아니라 변동성이 된" 기하 결격. 상수 출처 =
  `weapons/A6_breakdown_short_swing` 의 `a6_atr_sl_mult=1.50`(레거시 `tier_thresholds.yaml`
  `btc.{scalp,swing}.neutral.atr_sl_mult`). 시간축 추격 방지 = 수용 레그의 대기창 900s(1봉).
- **레그가 아니라 밴드로 OR 를 표현한 이유(검토 후 기각 기록):** `risk/engine.py:169-183` 은
  같은 심볼에 포지션이 있으면 LEG1 을, 부모(동측 포지션·동일 group 예약)가 없으면 LEG2 를
  거부한다 → **대안 관계의 두 레그는 둘 다 primary 가 될 수 없다.** `leg.on_fail` 은 저장만
  되고 형제 취소를 집행하지 않는다(`infra/scenario_store.py:460`). 수용 밴드의 근단을 돌파
  레벨에 두면 "되돌아오면 리테스트 진입, 그대로 버티면 수용 진입"이 **한 레그**로 표현되고
  이중 진입이 구조적으로 불가능하다.
- **밴드를 옮긴 이유:** 밴드를 레벨에 둔 채 술어만 완화하면 05 는 발화하지만 07 이
  영구 보류한다 — `entry/execution_policy.entry_region_verdict` 의 beyond-band 영역은
  `[band.low, max(band.high, stop + max_fill_risk_drift x risk_per_unit)]` 인데, 이 무기의
  얇은 SWING 밴드에서는 천장이 `band.high` 로 무너진다(라이브 BTC 밴드
  [79522.3, 79539.9] vs 스톱 79513.5 = 리스크 단위 0.022%). 수용 종가에 앵커하면 리스크
  단위도 ~0.3%(≈1 ATR)로 구조적 크기를 되찾는다.
- **데이터 계약:** M15 요구 봉수 23 → `max(23, wilder_lookback(14)+1) = 141`
  (A6/L1/L3/L4/BM1 과 동일 규약). 창이 모자라면 `warmed_wilder_atr` 이 None 이 되어 수용
  경로가 **조용히** 영구 미성립이 되므로 다이얼이 아니라 요구 봉수가 계약을 진다.
- **룩어헤드 0:** 수용 좌표는 `close_time <= coherent_watermark` 봉에서만 나온다. 모델
  경계(`observe/models.validate_closed_candles`)가 이미 미마감 봉을 실은 스냅샷 생성을
  거부하고, blueprint 가 `entry/trigger.py` 와 같은 규약으로 한 번 더 집행한다.
- **잔여/미검증:** `1.50`(reach)·`0.25`(band buffer)·`900s`(patience) 는 **표본 축적 전
  선언 prior** 다 — 실효 발화율·체결 슬리피지는 라이브 표본으로 재산출 대상. 리테스트 경로
  자체의 0.02% 스톱(노이즈 이하) 문제는 **이 슬라이스가 고치지 않았다**(사이징·기하 소관).
- **검증:** `tests/auto_trade/strategies/weapons/test_b_breakout_acceptance.py`(7건) +
  `tests/auto_trade/{weapons,entry,strategy,scenario}` 전량 green.

## 2026-09-11 연구 후속 — 수명 이력 복원

- [x] 기존 scenario_legs에 검증 계약 digest·timeframe·연속 검증 끝·가용시각을 저장한다.
  NOOP 진도와 terminal/INTENT 결과를 기존 leg CAS에 원자적으로 결합한다.
- [x] 출생 이후 누락·eviction·빈 창을 기존 klines_range 공급원으로 복구한다. 현재 프레임
  callback의 의미는 보존하고, 수신 전 시각으로 사건을 소급하지 않는다.
- [x] 누락 앞/중간/끝·분할 중 재시작·CAS 충돌·수신 지연·생성 경계와 기존 READY/partial 보존 검증.
  당시 후속이던 pending/partial 권한 전달은 아래 최초 철회 계약으로 구현했다.
- 검증: 독립 Entry 계약 검수 및 엔진7669 passed/1 skipped, 659파일 전후 동일.
  [후속 통합 증거](../../pipeline/results/session_20260911_algorithm_continuation.md).

- S11/S12 당시 통합 **엔진7740 passed/1 skipped·소비자347 passed, 663파일 동일**은 이전 증거로 보존한다.

### 09-11 후속 — 발행·집행 권한 철회 완료

- [x] 원 episode 최초 철회를 leg/cursor/outbox/evidence 변경 전 동일 transaction의 intent CAS에서
  검사한다. watch는 철회된 pre-intent를 `RISK_DENIED`로 종결하며 구조적 `INVALIDATED`를 만들지
  않는다. unsealed/clock-stale은 재평가 대상으로 두고 신규 권한을 허용하지 않는다.
- [x] 기존 identity로 prepare/claim/accept/taker-fill에 연결했다. accepted maker는 복구·부분대사·
  보호를 먼저 처리하고 취소 cutoff까지 coverage를 확인한 뒤 잔여를 정산한다. ADD는 유지한다.
- **엔진7830 passed/1 skipped·소비자347 passed**, 663파일 각 실행 전후·실행 간 동일이며 R2 두 S1을
  종결했다. [구현·검증](../../pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/results.md).
  초기 새 토큰·카운터 제안은 최초 철회 계약으로 대체됐다. 지속 FVG와 전 술어 재평가는 잔여다.


<a id="dx04-entry"></a>
## 2026-09-11 DX04 진입·레이어 관계 전달

중앙 `PLAN.md#desk-exposure-goal`·04 `plan.md#dx04`의 TradeCampaignSpec/InventoryLayerRef를 소비한다.
새 실행 레인을 만들지 않고 `EntryIntent`와 기존 durable outbox에 campaign/layer/parent 관계를 전달한다.

**Files:** `00_auto_trade/src/auto_trade/entry/models.py:84`, `entry/watcher.py`, `entry/lifecycle.py`,
`entry/invalidation.py`, `app/entry_service.py`, `infra/scenario_store.py`의 intent serializer.
**Consumes:** 기존 TriggerEvidence + DX03 가설/원 episode + DX04 레이어 관계·진입 도면.
**Produces:** 같은 intent ID/digest 버전 규약으로 예약되는 EntryIntent. 해당 레이어의 새로운 근거,
원래/현재 도면, 생성·유효·철회 시각을 승인→prepare→claim 소비자에 보존한다.

05는 수량·명목·레버리지 승인 권한을 갖지 않는다. 실행 순서는 05 EntryIntent → 06 사이징/승인 →
00 app의 주문 조립 → 07 prepare/claim이다. `test_models_idempotency.py:94`의 금지 필드 assertion을 유지한다.
DX04의 관계 schema는 DX05 입력이지만 실제 승인/체결 통합은 DX05와 함께 검증한다. 이 의존성을
05가 미래 승인 수량을 먼저 읽는 순환으로 구현하지 않는다.

- [ ] 1. 0-fill 재시도·양수 partial fill·consumed rung·expired/withdrawn declaration의 기존 반례를 그대로 실행한다.
- [ ] 2. serializer의 새 관계 필드를 digest에 포함하고 구 행에는 legacy provenance를 남긴다.
  새 layer_id는 retry 횟수가 아니라 원 planned-leg의 의미 정체성에 결속한다.
- [ ] 3. 재진입은 소비된 rung 복구가 아니라 현재 thesis 아래 새 근거/새 leg 선언으로 생성한다.
  불리한 가격만으로 추가 진입하지 않으며 새로운 evidence digest를 기존 워처에서 검증한다.
- [ ] 4. target 변경·취소 대기·부분체결 중 새 레이어 신청이 기존 예약까지 포함한 DX05 상한을 통과하는지 검증한다.

신규 assertion을 기존 `tests/auto_trade/entry/test_watcher.py`와
`tests/auto_trade/app/test_passive_entry_lifecycle.py`에 추가한다: 동일 원 episode의 철회는 새 layer 메타데이터를
붙여도 회피할 수 없음; 체결 0 재시도와 체결 양수 레이어 완료를 분리; 재시작 왕복 후 identity 동일.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/entry tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/storage/test_scenario_store.py
```
Expected: 기존 의미 계약·새 관계 왕복·예약 일치 모두 통과. 코드/문서 숫자만 추가하고 실제 outbox/consumer가
읽지 않는 상태를 DX04 완료라고 하지 않는다.
