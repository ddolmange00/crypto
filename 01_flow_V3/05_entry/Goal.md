---
type: design
status: active
updated: 2026-07-16
component: 05_entry
tags: [crypto, flow_v3, goal, entry, fire, final_form]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/entry/
reference_live: trade/strategy/scenario/{confirm,queue,fire}.py · trade/entry/**
---

# 05_entry — Goal (최종 구현 형태)

> 구 `05_fire` **합침**. 존/사건 판정 + 1·2차 진입 요청 = 한 층.

---

## 0. 한 줄

**시나리오 도면을 읽어서 “지금 이 leg를 쏠 때인가” 판정하고, 되면 수량 없는 불변 EntryIntent를 06으로 넘긴다.**  
좌표·논지·자본 비율을 **다시 발명하지 않는다** (04 SSOT).

---

## 1. 정체 · 두 역할

```text
05_entry
  A. Fire / Watcher   사건·확증·무효·상태전이
  B. Entry intent     leg별 EntryIntent 조립 → 06 → 07
```

별도 주문 경로·폴더 분기 없음.

---

## 2. 최종 구현 형태

### 2.A Fire (사건 엔진)

04 시나리오의 각 `LegSpec` / `AddSpec`에 대해:

| 단계 | 내용 |
|---|---|
| wait | 아직 trigger 전 |
| approach | 존 근접 |
| confirm | LegSpec.confirm 충족? |
| armed | fire 가능 |
| fire | OrderRequest 요청 |
| abort | invalidation / TTL / SetupValidity 실패 |

**입력:** 04 큐 레코드 + 01 최신 가격/봉.  
**금지:** 시나리오에 없는 가격으로 “좋은 자리”를 새로 그림.

### 2.B 진입 정책 (대표님 의도)

0. **정밀 자리 = 마찰 0.** 공격형은 “좋은 자리를 크게”다 → 진입 좌표의 정밀함이 곧 품질. 존 안에서 best 자리를 부드럽게 포착(슬리피지·추격 최소), 나쁘면 안 쏨.
1. **1·2차 존/사건이 기준** (04).
2. 존 안에서 품질·타이밍 보조 가능 — **무효 없을 때**.
3. 최고 자리(밴드 best~확증)에서는 **계획대로 1·2차** — “1차만 하고 2차 포기”는 정책·Validity 실패 시에만.
4. 2차 = scale-in 계획. **물타기 사이즈업 금지**.
5. 2차 직전 **SetupValidityGate** (04 계약) — 셋업 죽으면 leg2 취소 ± leg1 정리 힌트.
6. 불타기(add_ons) 사건도 동일 watcher가 감시 → 사이즈 증가 시 **반드시 06 재통과**.
7. **grade는 사이즈 키가 아니다.** 감사·귀속 metadata가 필요하면 decision journal이 참조하고, 06은 검증된 edge LCB·capacity·hard ceiling으로만 크기를 정한다.

### 2.C 자본 소비

- 04 `AllocationPlan`의 leg 상대비율을 그대로 전달한다.  
- **ladder 공동 예약 요청**: 05는 reservation group과 상대비율만 전달하고 06이 실제 risk cash를 원자적으로 예약한다.  
- 05는 희망 비율을 지키려 하고, 06이 자른 결과를 따른다.

### 2.D EntryIntent (목표 필드)

```text
intent_id, payload_digest, symbol, side, leg_role,
scenario_id, thesis_id, strategy_id, blueprint_id/version, frame_id,
entry_band, trigger_evidence, allocation_frac, reservation_group_id,
invalidation, payoff, expires_at, decision_id
```

`qty/notional/leverage/risk_cash/order_id/broker` 필드는 금지한다.

---

## 3. 입·출력 · 경계

| in | out | 금지 |
|---|---|---|
| 04 ScenarioCandidate | 상태 전이, EntryIntent | 시나리오 필드 재정의 |
| 01 mark/candles | fire 이벤트 로그 | kill 정책 본문 |
| | | 07 직접 호출 (06 경유 필수) |

**비범위:** 04 스키마, 06 한도 정책, 07 프로토콜, 08 21표.

---

## 4. 불변

1. 시나리오 없는 진입 경로 0.  
2. `05 → 06 → 07` only.  
3. 좌표 재발명 금지.  
4. 무효 시 진입 금지.
5. 동일 tick 단일 외부 action, 동일 intent 재시도 멱등.
6. 상태 event append 성공 전 06 publish 금지.
7. late fill은 숨기거나 되돌리지 않고 protective reconcile로 승격.

---

## 5. 완성 조건

> 2026-08-01 실물 동기화 감사 — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [x] LegSpec.trigger/confirm 평가기 — `entry/trigger.py:51-227`(registry+5 evaluator)·`invalidation.py` + `test_watcher.py`·`test_stage2_slice9_contracts.py`  
- [~] leg1/leg2/add 상태기계 — FSM 전량 정의+테스트(`entry/lifecycle.py:96-116`), 잔여: production 생산자가 INTENT_EMITTED까지만(RISK_APPROVED~FILLED 이벤트 생산자 0 — E7 잔여와 동일), ADD leg는 05가 무장하지 않음(설계 의도)  
- [~] ValidityGate 배선 — 05에 named gate 없음, 동등 기능은 08 소유로 이전(`manage/adds.py:887,893` fail-closed + 06 재승인) — 소유권 이동 반영해 문구 재정의 필요  
- [x] ladder 예약 — 금액-free `allocation_frac`·`reservation_group_id`(`entry/models.py:72-73`) → `risk/engine.py:280,306` 원자 예약 + 테스트  
- [x] shadow simulator: S1/S2 시나리오 → 05→06→07 결과 이벤트 한 바퀴 — `test_shadow_e2e_smoke.py:307,399` + `test_entry_execution.py`  

---

## 6. 참고

`confirm.py`, `queue.py`, `fire.py`, `executor` 경로 — 상태·확증 프리미티브 참고. V3는 04 사건 스키마에 맞춰 재조립.

---

## 7. flow_V2 하베스트 반영 (2026-07-16)

### 7.1 style-aware SL 기하 (스윙 절단 방지)
- ⚠️ V2 버그: tight/MR 라우팅이 **engine-only(style-blind)** → 스윙 엔진(WyckoffSpring/HTFSwingFailure, `trade_style="swing"` emit)을 tight-SL+single-leg로 강제(2차 없음) = 대표님이 본 "스윙인데 SL 타이트" 증상. **style로 라우팅**: scalp/day=tight single-leg / swing=wide 구조SL + enter2(2-leg, blended-avg RR).
- 구조 SL만, **ATR = 노이즈 버퍼로만**(swing−0.2×ATR 등), SL 거리 자체를 k×ATR로 잡지 않음(어디든 — SL/TP/사이징).

### 7.2 style-aware ladder 예약 창
- leg2 wait window `{scalp:30, day:120, swing:720}` min. ⚠️ 30min 고정이면 스윙 2차는 거의 미체결(깊은 지지 리테스트=수시간~일). ladder 예약 TTL을 style로 스케일.

### 7.3 확증 = 거짓돌파 필터(WR)이지 +EV 열쇠 아님
- 확증 하네스 실증: breakout own-level 연속진입은 **전 realizable 기하서 −EV**(+EV arm은 phantom-fill/reclaim-survivorship lookahead 아티팩트). retest-reclaim 확증은 **거짓돌파 거부(WR 18%→46-64%)** 로 값어치하나 **+EV 보장 아님**. SetupValidityGate/Fire는 확증을 **품질/WR 필터**로 취급(EV 소스로 전제 금지).
- **살아있는 실 edge = 정직한 눌림-딥(support-touch)**: `support.hi < mark` 리테스트, pure mark-compare(close-lookahead 없음), realizable. 이 검증된 아키타입 좌표 재사용(정밀 자리).

### 7.4 shared logic + ATR-정규화 (심볼별 전략 금지)
- 고정 소수 심볼, **전략 로직은 전 심볼 공유**, 심볼 차이는 ATR-relative/정규화 임계로 흡수. 비정규화 노브(leverage cap·min_notional·tick)만 `config/universe.py` per-symbol. 심볼별 전략=오버핏(미지 변동성서 붕괴).

### 7.5 가져오지 말 것
- stop-entry 돌파 추격(−EV) · 확증 없는 own-level 즉시진입(−EV) · entry-method env 토글(dual-path; 되돌림=git revert) · k×ATR 고정 SL 거리.
