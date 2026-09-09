---
type: design
status: active
updated: 2026-09-09
component: 07_execute
tags: [crypto, flow_v3, goal, execute, shadow, exactly_once]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/execute/
---

# 07_execute - Goal

## 0. 한 줄

**06이 발급한 짧은 수명의 1회용 RiskApproval을 정확한 주문 payload에 원자적으로 소비하고, 공개 mainnet
시장데이터 기반 shadow 체결 또는 testnet 주문 수명주기를 동일한 이벤트 계약으로 수렴시키는 유일한 효과층.**

수익을 만드는 전략·시나리오·수량을 결정하지 않는다. mainnet 주문 클라이언트와 endpoint는 존재하지 않는다.

## 1. 고정 경로

```text
EntryIntent + RiskApproval + RiskReservation
                 |
                 v
          ApprovedOrderBuilder
  (venue filter rounding can only reduce exposure)
                 |
                 v
       ApprovalConsumer.consume_once
  kill_epoch / TTL / payload / versions / reservation CAS
                 |
                 v
          ExecutionGateway.submit
          /                    \
 ShadowBroker(public data)   BinanceVirtual(testnet only)
          \                    /
           OrderEvent -> Ledger -> PositionProjection
```

`RiskDecision.allowed=True` boolean이나 raw `OrderRequest`는 발주 권한이 아니다. 07 adapter가 받는 유일한
risk-increasing 입력은 immutable `ApprovedOrder`다.

## 2. 모드와 경계

| 모드 | 시장데이터 | 주문 효과 | 목적 |
|---|---|---|---|
| `shadow` | Binance public mainnet market streams 허용 | 로컬 원장만 변경, 네트워크 주문 0 | 현실 시장에서 fill/cost/capacity 측정 |
| `paper_replay` | 저장된 공개시장 이벤트 | 로컬 원장만 변경 | 결정적 회귀·재현 |
| `binance_virtual` | testnet/demo | testnet allowlist endpoint만 | 실제 API 수명주기 검증 |
| mainnet/live/real/prod | 해당 없음 | **구현 금지** | 전환 대상이 아님 |

공개 mainnet 데이터 URL은 01 Observe adapter 소유다. 07에는 mainnet credential, signer, order URL,
fallback flag가 없어야 한다.

## 3. 핵심 계약

### 3.1 ApprovedOrder

다음을 모두 고정한다.

- approval/reservation/intent/decision/scenario/leg/client_order id
- symbol, side, order type, time-in-force, reduce-only, post-only
- venue tick/step/min-notional 규칙을 적용한 price/quantity
- stop/targets와 position effect
- payload digest, edge digest, feasibility digest
- portfolio/reservation/bracket/health version, kill epoch
- issued/expires time, policy version

rounding 결과가 기존 승인 risk/notional보다 커지면 재승인한다. min-notional 충족을 위해 수량을 올리지 않는다.

### 3.2 1회용 승인 소비

동일 원자 트랜잭션 안에서 다음을 검증하고 `READY -> SUBMITTING`으로 CAS한다.

1. approval 미사용, 미만료
2. exact payload digest 일치
3. reservation이 RESERVED이고 version/금액 일치
4. 최신 portfolio/bracket/health version 일치
5. 최신 kill epoch 일치, entry kill 미발화
6. client_order_id ledger 충돌 없음

CAS 뒤 외부 adapter를 호출한다. 외부 호출 중 응답이 유실되면 approval을 되돌리거나 새 key로 재발주하지
않고 `UNKNOWN_RECONCILE`로 잠근다. risk-reducing emergency exit도 별도 정책 승인 객체를 사용하되 kill이
보호 청산을 막지 않는 명시적 action matrix를 따른다.

### 3.3 효과 원장과 멱등성

- key: `client_order_id`, value: immutable payload digest + monotonic event stream.
- 같은 key/same payload 재호출: 기존 결과·현재 상태 반환, position mutation 0.
- 같은 key/different payload: hard reject.
- 재시작 뒤에도 동일하다.
- event id와 cumulative executed quantity로 fill delta만 적용한다.
- 상태 역행 금지: terminal -> non-terminal, filled_qty 감소, cancel 뒤 신규 fill 무시는 금지한다. 단 거래소가
  늦게 보낸 실제 fill은 cumulative truth로 흡수한다.

### 3.4 주문 상태

```text
PREPARED -> SUBMITTING -> ACKNOWLEDGED -> PARTIALLY_FILLED -> FILLED
                        \-> WORKING ----------------------/
                        \-> UNKNOWN_RECONCILE
ACKNOWLEDGED/WORKING/PARTIAL -> CANCEL_PENDING -> CANCELED
PREPARED/SUBMITTING -> REJECTED  # 명시적이고 확정된 거부만
```

timeout, 5xx, query 실패, non-final NEW는 `REJECTED`가 아니다. UNKNOWN은 원 주문 key를 봉쇄하고 user stream,
order query, trade/fill query를 이용해 terminal proof가 생길 때까지 수렴시킨다.

### 3.5 부분체결과 보호 정합

- executed quantity는 cumulative 기준으로 단조 증가한다.
- position mutation, reservation consumption, fee, realized PnL은 event id/delta별 exactly-once다.
- risk-increasing fill delta가 생길 때마다 보호수량을 최신 exchange/shadow position과 맞춘다.
- `protected_qty < open_qty` 동안 같은 symbol의 신규 risk increase와 add를 차단한다.
- late fill, cancel/fill race, reconnect replay도 같은 규칙을 적용한다.

### 3.6 집행 경로 선택 = 총비용 비교 (S12, 2026-09-09)

maker/taker 는 **선언이 아니라 계산**으로 갈린다. 04 는 leg 단위로 성격만 선언하고
(`LegSpec.execution_preference`), 05 의 순수 resolver 가 그 tick 의 좌표로 판정한다.

**1단계 — 하드 거절(비용으로 뒤집히지 않는다).** `AGGRESSIVE_REQUIRED` 선언 · 호가 퇴화 ·
잔여 intent TTL ≤ passive 대기 예산 · 스프레드 하한 미달 · post-only join 이 반대편 교차.
어느 하나라도 참이면 즉시 taker다. **무조건 maker-first 는 이 순서로 구조상 불가능하다.**

**2단계 — 총비용 비교**(`execution_costs.compare_entry_execution_cost`, 벤치마크 = 결정
시점 mid):

```text
E[cost_taker] = (반대편 터치 − mid) + 진입다리 수수료·지연 + book-walk 임팩트
E[cost_maker] = p·[(limit − mid) + maker 수수료 + 역선택]
              + (1 − p)·[E[cost_taker] + 대기손실]
passive  ⟺  p·(절감 − 역선택) > (1 − p)·대기손실
```

`RoundTripCostRates` 가 **진입 다리 요율만** 경로 인지형이다(청산 다리는 언제나 taker —
보호 STOP/TP 는 시장가). 그래서 04 목표 하한과 06 승인이 읽는 값 계약이 갈라지지 않는다.

**경험적 비용 추정과 미측정.** maker 항은 원장
(`learn.effective_n.passive_fill_statistics` ← `SqliteEffectStore.passive_entry_execution_samples`)
에서만 읽는다. p는 수량 체결률, AS는 체결량 가중, wait는 잔량 가중이다. 양의 노출에서 필요한
비용 하나라도 누락되면 `None`이다. 기존 최소 7건은 운영상 하한이며 독립성·오류확률·추정 정밀도를
보증하지 않는다. 비교 불가 시 taker 유지가 maker의 통계적 열위를 뜻하지 않는다.

표본은 tape coverage·종결 지식시각·종결 COMMIT 가시성을 함께 확인한다. fallback 체결도
observed/available/visible 시각을 모두 확인한다. UTC 변환 후 정확한 시각으로 비교하고,
가시성은 쓰기 잠금을 얻은 뒤 시계를 읽어 봉인한다. legacy 미측정 시각은 소급하지 않는다.

**06 승인은 여전히 taker 요율로 가격을 매긴다**(의도된 보수): PASSIVE_THEN_TAKER 승인은
"만료 시 잔여를 taker 로 채울 권한"을 포함하므로, 승인 시점에 maker 요율로 손익분기를 낮추면
폴백으로 끝난 거래가 갚지 못할 목표를 통과시킨다.

**대기 후 재검증.** resting 중 re-join은 없고 폴백은 1회다. 최초 비교의 무차별 한계
(`p(절감 − 역선택)/(1 − p)`)를 결정 시점 mid로 quote 가격 거리로 환산해 acceptance에 영속한다.
재시작·호가 이동·새 통계가 이 예산을 넓히지 않는다. 실제 불리 가격 거리가 한계를 넘으면 기존
정산 경로로 잔여를 놓고 `passive_wait_loss_exceeded_budget`을 원장에 남긴다. 기존 체결분의 보호는
유지한다. legacy/미측정/p=1의 `None`은 이 예산 검사만 생략하며 다른 허가·위험 검사를 면제하지 않는다.

**S12 잔여:** 초기 maker 표본 생성 경로가 없어 taker만 반복되는 순환을 해소해야 한다.
현재 worst markout은 전량 체결 후 수집이 종료돼 poll 배치에 종속된다. 체결 종료와 측정 완료를
분리한 표본 생산 계약·maker 재생/A/B가 끝나기 전 S12 전체 완료로 판단하지 않는다. wait도 최초
taker 기준값이 없는 legacy에서는 스프레드를 포함한 상한 대용치이며 정확한 대기 손실은 아니다.

**census.** 경로를 정한 항별 근거는 `execution_order_facts.execution_cost_basis` 에 관측
전용으로 남는다(어떤 digest 에도 들어가지 않는다 — 같은 승인을 재생해도 그때의 북은 다르다).
taker 로 간 비교도 함께 남아 "언제 maker 가 졌나"를 셀 수 있다.

**선언 표(2026-09-09).** mark-inside-band 트리거 9종(BM2·BM3·L1·L2·L4 leg1·RF1·RF3·RF4·RF6)
= `ADAPTIVE`. closed-reclaim/돌파 10종 + 모든 ADD rung = `AGGRESSIVE_REQUIRED`(확정 순간
시장이 이미 밴드 밖이라 대기가 곧 기회 소실). 분기 축은 트리거 semantics 이고 strategy_id 도
전역 플래그도 아니다.

## 4. Shadow 체결 현실성

고정 5 bps 즉시 전량체결을 금지한다. 모델 입력과 결과를 기록한다.

- aggressive: arrival book을 depth-walk해 partial fill, spread, impact, fee, latency/gap-through 적용
- passive: price-time priority의 보수적 back-of-queue 가정, queue ahead, trade-through volume,
  cancellation credit haircut, timeout/cancel race 적용
- adverse selection: fill 후 여러 horizon의 markout을 기록하고 cost distribution에 귀속
- deterministic replay: 동일 market-event stream + seed + model version은 동일 결과
- 누락 L2/trade sequence, crossed/stale book이면 낙관적 fill 대신 `DEFER/UNKNOWN_DATA`

fill model은 수익을 좋게 만드는 조절기가 아니다. 09가 shadow와 testnet의 fill-rate, shortfall, markout을
비교해 calibration version을 갱신한다.

## 5. 권한 경계

| 층 | 권한 |
|---|---|
| 04 | edge/capacity 추정과 후보 선택 |
| 05 | 발화와 quantity-free EntryIntent |
| 06 | 최종 quantity/leverage/risk reservation과 approval |
| 07 | 승인 payload의 기계적 실행·효과원장·체결 수렴 |
| 08 | 관리 action 제안, 06 재승인 전 주문 효과 없음 |
| 10 | durable transaction/state adapter와 supervisor |

07은 strategy_id별 broker 분기, 시나리오 좌표 수정, 자체 sizing, grade leverage, raw env mode fallback을
가질 수 없다.

## 6. 불변식

1. mainnet order endpoint/signer/client 0.
2. 승인 없는 risk increase submit 0.
3. 한 approval과 client_order_id당 position effect 최대 1회.
4. kill/portfolio/reservation version 확인과 승인 소비는 adapter 호출 전 단일 CAS.
5. UNKNOWN을 reject로 오인한 새 주문 0.
6. partial/late fill delta 유실·중복 0.
7. open quantity보다 작은 보호수량 상태에서 신규 risk increase 0.
8. secret/signature/raw credential 로그 0.
9. adapter별 상태 차이는 공통 OrderEvent schema로 정규화.
10. execution 설정 env는 모델 수치와 전략 포함 여부만 조정하며, 옛 매매경로 복귀 토글은 없다.

## 7. 완성 조건

> 2026-08-01 실물 동기화 감사 — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [x] immutable ApprovedOrder와 digest/rounding 테스트 — `execute/models.py:50-146` + `test_models_approval.py`·`test_venue_quantity_filter.py`
- [x] durable one-use approval/reservation/effect CAS와 concurrent 소비 테스트 — `effect_store.py:1755,2220` + `test_effect_store.py:1031-1427`
- [x] same-key same/different payload 및 restart exactly-once 테스트 — `test_effect_store.py:656,687,1409`·`test_lifecycle.py:65,117`·`test_shadow_x10_crash.py`
- [x] UNKNOWN/reconcile/cancel-fill/late-fill 상태기계 테스트 — `execute/lifecycle.py` + `test_lifecycle.py`(6 테스트)
- [x] partial fill delta와 protection rearm invariant 테스트 — `execute/protection.py:25-196` + `test_protection.py:87,116,501`
- [x] deterministic shadow depth-walk/queue/adverse-selection 모델 — `shadow.py`·`queue_model.py` + `test_shadow_fill.py`·`test_passive_fill.py`(45+ 테스트)
- [-] testnet adapter allowlist와 mainnet URL pre-sign raise — 구조확정 4로 항목 무효(X8 폐기). 현행 불변식 = **주문 endpoint 자체 부재**(`infra/endpoints.py` 공개 GET/WS 2개만) + `safety_invariant_check.py`
- [x] 05->06->07 통합, 08 관리주문도 동일 경로 — `app/{entry,manage,exit}_execution.py` 단일 경유 + arch test 3종
- [~] crash-point/replay/property 테스트와 safety scan — crash 10종·replay·safety scan 실재; property-based(hypothesis)만 부재

## 8. 비목표

- 실거래 전환 또는 수익 보장
- strategy/Scenario별 executor
- LLM의 직접 주문 호출
- testnet 상태를 mainnet 주문 fallback으로 복구
- shadow 결과만으로 mainnet 승격

