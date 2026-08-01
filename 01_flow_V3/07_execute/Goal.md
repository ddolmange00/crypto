---
type: design
status: active
updated: 2026-07-16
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

