# X7 maker(passive) 경로 프로덕션 배선 — 설계조사서 (codex, 2026-08-05)

> 발주 = lead(cef3f21a 세션), 조사 = codex(read-only). 실코드 file:line 실측 기반.
> **판정: queue_model 연결 패치가 아니라 tape 입력→durable passive projection→incremental
> fill→부분체결 보호/예약→cancel/fallback 까지 한 producer→consumer 슬라이스(전용 캠페인).**
> 깨지는 기존 계약 15개 전수 포함 — 좁게 자르면 또 하나의 미배선 기판이 된다(§3-O).
> 착수 시 본 문서가 구현 계획 SSOT. RED→GREEN 테스트 계획 포함.

# ① Resting 실존 지도

| 영역 | 현행 판정 | 근거 |
|---|---|---|
| 보호 STOP/TP | **production-wired** | 체결 후 STOP→TP 순서로 `NEW` arm하고 protection debt를 마지막에 해소: [entry_execution.py:1002](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/entry_execution.py:1002), [entry_execution.py:1161](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/entry_execution.py:1161) |
| maker LIMIT 표현 | **모델 존재** | `LIMIT`, `limit_price`, `post_only`, GTX 지원: [models.py:27](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/models.py:27), [models.py:340](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/models.py:340), [models.py:555](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/models.py:555) |
| durable working 상태 | **기반 존재** | `NEW/PARTIALLY_FILLED/CANCELED/EXPIRED`와 단조 전이: [lifecycle.py:19](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/lifecycle.py:19), [lifecycle.py:45](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/lifecycle.py:45) |
| X7 큐 모델 | **implemented-and-tested, caller 0** | full-tape·contiguous 검증: [queue_model.py:146](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/queue_model.py:146), 순수 consumer: [queue_model.py:282](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/queue_model.py:282), 이월 실측: [session_20260804_system_tour_review.md:39](/Users/ljm/CRYPTO_PROJECT/pipeline/results/session_20260804_system_tour_review.md:39) |
| ENTRY | **항상 taker** | 생산자가 `OrderKind.MARKET` 하드코딩: [entry_service.py:265](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/entry_service.py:265), X6 단발 호출: [entry_execution.py:589](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/entry_execution.py:589) |
| LEG2 | **일반 MARKET 진입** | 05 watcher에서 LEG2는 일반 진입으로 처리되고 ADD만 제외: [watch.py:167](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/watch.py:167) |
| ADD | **fresh MARKET 재승인** | 실제 resting leg가 아님. 현 계획도 fresh 06 approval이라고 명시: [adds.py:64](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/manage/adds.py:64) |
| `CANCEL_RESTING` | **물리 주문 취소 아님** | planned ADD rung을 scenario CAS로 `INVALIDATED` 처리: [manage_execution.py:3436](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/manage_execution.py:3436), [intent.py:893](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/manage/intent.py:893) |
| entry `WORKING` FSM | **타입·테스트만 존재** | 상태는 있으나 production post-submit producer가 없음: [entry/lifecycle.py:23](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/entry/lifecycle.py:23), [entry/lifecycle.py:96](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/entry/lifecycle.py:96) |
| `pending_maker_*`, registry, V2 leg2 placement | **V3 production 0** | 현행 문서는 흡수·삭제 대상 목록일 뿐: [07_execute/plan.md:106](/Users/ljm/CRYPTO_PROJECT/01_flow_V3/07_execute/plan.md:106) |
| CLAUDE F9-b | **V2 유산 문구** | 현행 V3 실물 증거가 아님: [CLAUDE.md:258](/Users/ljm/CRYPTO_PROJECT/CLAUDE.md:258) |

### 상태 축 재사용 판정

새 `EffectState.RESTING`은 만들지 않는 것이 맞습니다.

- `EffectState.CLAIMED`는 승인 효과가 claim됐다는 권한 축입니다: [effect_store.py:70](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/infra/effect_store.py:70).
- 실제 주문 상태는 `ExecutionProjection.NEW/PARTIALLY_FILLED`가 이미 소유합니다.
- 다만 queue cursor·acceptance book·누적 trade-through는 어느 축에도 없으므로 **별도 durable `passive_order_projection`이 필요**합니다.

즉:

```text
EffectState.CLAIMED
  + ExecutionStatus.NEW / PARTIALLY_FILLED
  + PassiveOrderProjection(queue·cursor·deadline)
```

이 3축이 맞습니다.

# ② 입력 설계 판정

## 판정: **REST `/fapi/v1/aggTrades`를 최소 슬라이스의 authoritative tape로 채택**

WS-only는 기각합니다. reconnect 중 누락을 복원할 방법이 없어 X7의 contiguous 불변식을 증명하지 못하기 때문입니다. WS는 이후 latency 최적화용 캐시로 추가할 수 있지만, 이번 최소 슬라이스의 진실 원본으로 두면 안 됩니다.

Binance 공식 현행 계약은 다음과 같습니다.

- `/fapi/v1/aggTrades`, 무인증 공개 GET
- IP weight 20
- `fromId` inclusive
- `startTime/endTime` inclusive
- 최대 1,000건, 기본 500건
- `startTime~endTime < 1시간`
- 최근 24시간 이내 이력
- 동일 가격·동일 taker side의 100ms 체결을 수량 합산
- `a` aggregate ID, `f/l` underlying 첫·마지막 trade ID, `m` buyer-maker 방향 제공  
  [Binance USDⓈ-M Compressed/Aggregate Trades 공식 문서](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Compressed-Aggregate-Trades-List)

### 현행 transport 정합

- host SSOT는 [endpoints.py:13](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/infra/endpoints.py:13).
- 실제 REST path allowlist는 `endpoints.py`가 아니라 [market_data.py:13](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/infra/market_data.py:13)입니다.
- `/fapi/v1/aggTrades`는 아직 허용되지 않습니다.
- WS `aggTrade`는 이미 stream allowlist에 있습니다: [market_data.py:50](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/infra/market_data.py:50).
- `BinancePublicRestSource`에는 aggTrades producer가 없습니다: [binance_rest.py:511](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/observe/sources/binance_rest.py:511).

### 수집 방식

scan/watch/entry에 동기 GET을 넣지 않습니다.

- scan: 30초/timeout 20초
- watch: 5초/4초, 현재 GET 없는 durable/snapshot lane
- entry: 5초/4초, effect mutation reducer 직렬화  
  [types.py:10](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/types.py:10), [worker_group.py:169](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/worker_group.py:169), [ticks.py:374](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/ticks.py:374)

권고는 별도 **active-maker-only tape collector**입니다.

- 초기 engineering default: **10초**
- 모든 코어 심볼이 아니라 `NEW/PARTIALLY_FILLED maker`가 있는 심볼만 poll
- 6심볼×분당 6회×weight 20 = 720 weight/min/page
- 키: `execution.passive_poll_interval_seconds`
- 기본값은 collector가 소유하고 `NUMERIC_TUNING_KEYS/BOUNDS`에는 키·범위만 등록
- backlog가 남으면 lifecycle `as_of`를 전진시키지 않고 다음 poll에서 계속 pagination

### Pagination·연속성

1. Accept 시 `startTime=accepted_at_ms`로 첫 batch를 읽습니다.
2. 첫 batch의 `a/f/l/m/T`를 전부 보존합니다.
3. 다음 요청은 `fromId=last_a+1`.
4. page 내부와 page 경계에서 `a == previous_a+1`을 검증합니다.
5. overlap은 동일 payload만 멱등 제거하고, 같은 ID·다른 payload는 conflict입니다.
6. gap·page 실패·24시간 초과 복구는 정상 빈 데이터가 아니라 `UNKNOWN_DATA`.
7. 불완전 tape에서는 fill·expire·cancel을 추정하지 않고 신규 same-symbol risk increase를 차단합니다.

`a`의 무결한 +1 연속성이 공식 문구로 보장되는지는 **미확인**입니다. 따라서 live probe로 검증되기 전에는 gap을 정상화하면 안 됩니다.

## aggTrades와 `PublicTrade`의 충돌

현재 `PublicTrade`에는 price/quantity/time/sequence만 있고 aggressor 방향과 aggregate 범위가 없습니다: [shadow.py:41](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/shadow.py:41).

그대로 변환하면 다음 오류가 납니다.

1. **잘못된 queue 차감**

   - LONG bid는 seller-taker 체결만 queue를 먹습니다: `m=True`.
   - SHORT ask는 buyer-taker만 queue를 먹습니다: `m=False`.
   - 현 X7은 price touch만 보고 모든 수량을 합산합니다: [queue_model.py:225](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/queue_model.py:225).

2. **100ms 내부 순서 소실**

   cancel이 `f..l` 사이에 발생했는지 알 수 없어 현재 단일 sequence cancel race와 의미가 다릅니다.

3. **부분 호출 누적 소실**

   X7은 호출마다 `cumulative_through=0`에서 전체 tape를 다시 계산합니다: [queue_model.py:189](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/execute/queue_model.py:189).

따라서 `aggTrade → PublicTrade 1개` 포장은 기각합니다. 신규 `PublicAggregateTrade(a,f,l,p,q,T,m)` 계약으로 정직하게 받고, X7을 durable incremental reducer로 확장해야 합니다.

# ③ Maker 수명주기 설계

```text
READY intent
  → 06 승인·reservation
  → 07 claim
  → PASSIVE_ACCEPTED + ExecutionStatus.NEW
  → RESTING ───────────────┐
      ├─ PARTIAL* → 즉시 보호 재무장
      ├─ FULL → 보호 → CONSUMED
      ├─ EXPIRE/CANCEL → residual 해제
      └─ FALLBACK_PENDING → fresh gate 재검증 → residual X6
```

## Accept 위치

**05 watch가 아니라 entry tick의 06 승인·reservation·07 claim 성공 직후**입니다.

- 05는 quantity-free intent 생산자이며 post-intent 상태를 감시하지 않습니다: [watcher.py:154](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/entry/watcher.py:154).
- claim은 durable kill/version을 transaction 안에서 재확인합니다: [entry_execution.py:571](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/entry_execution.py:571).

Acceptance book·limit·queue position과 `ExecutionStatus.NEW`를 같은 effect-store transaction에 기록해야 합니다.

## Durable passive row

최소 필드:

- `client_order_id` PK
- `accepted_at`, `deadline`
- `limit_price`
- acceptance `book_frame_id/book_digest`
- `queue_ahead`, `effective_queue`
- `last_aggregate_id`, `last_underlying_trade_id`
- `cumulative_trade_through`
- `cumulative_filled_quantity`
- `worst_markout_bps`
- `coverage_as_of`, `coverage_complete`
- `cancel_reason/cancel_boundary`
- `fallback_state`
- CAS `version`

## 부분체결과 reservation

현행 partial은 X6 단발 전제라 곧바로 reservation을 `CONSUMED`합니다: [effect_store.py:4640](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/infra/effect_store.py:4640).

Maker에서는 다음이어야 합니다.

- `NEW`: `RESERVED`
- `PARTIALLY_FILLED + residual working`: `PARTIALLY_CONSUMED`
- `FILLED`: `CONSUMED`
- zero-fill cancel/expire: `RELEASED`
- partial 후 cancel/expire: filled portion은 position으로 계상, residual reservation만 release

현재 reservation schema는 residual risk/notional을 저장하지 않으므로 정확한 partial cap을 위해 remaining risk·notional·margin 필드가 필요합니다.

또한 현 reservation expiry는 최대 **5초**입니다: [risk/engine.py:292](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/risk/engine.py:292). Maker deadline보다 먼저 cap이 해제되므로, 승인된 passive max-wait까지 reservation expiry를 묶어야 합니다.

## 보호주문 시점

**첫 fill delta부터 즉시 보호**하고 이후 모든 delta마다 누적 수량으로 재무장합니다.

현 `_place_protection()`은 `protect:<entry_coid>` 고정 ID를 사용합니다: [entry_execution.py:1033](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/entry_execution.py:1033). 두 번째 partial에서 quantity가 달라지면 same-key/different-payload conflict가 납니다.

필요한 순서:

1. `protect:<entry>:fill_generation_N` 새 누적수량 STOP을 먼저 `NEW`.
2. protection credit 반영.
3. 이전 STOP cancel/supersede.
4. 새 STOP이 live임을 증명하기 전 기존 STOP을 취소하지 않음.
5. TP도 동일 generation 정책 또는 최종 fill 뒤만 arm하는 정책을 명시.

## Kill·invalidation

- kill before accept: 기존 claim gate가 차단.
- kill after `NEW`: residual maker를 cancel하고 fallback 금지.
- kill after partial: residual cancel → 기존 filled position 보호 유지 → 기존 kill flatten의 08→07 risk-reduce lane.
- invalidation after intent: 현 watcher는 `INTENT_EMITTED` 이후를 보지 않으므로 신규 durable cancel producer가 필요합니다.
- partial 후 invalidation: residual cancel → 보호 유지 → 08 invalidation exit.
- cancel/fill race: aggregate 내부 순서가 불명확하면 optimistic zero-fill로 결정하지 않고 adverse interval/UNKNOWN으로 남깁니다.

## Taker fallback

별도 MARKET 주문을 새 client ID와 새 reservation으로 맹목 제출하면 안 됩니다. `effect_approvals.reservation_id`는 unique라 동일 cap 재사용도 불가능합니다: [effect_store.py:842](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/infra/effect_store.py:842).

권고는 `PASSIVE_THEN_TAKER`를 **최초 승인 payload에 포함한 하나의 logical execution plan**으로 만드는 것입니다.

Fallback 전 재검증:

- kill clear
- invalidation 미발화
- intent/reservation 미만료
- entry band 내부
- fill risk drift
- fee floor/net edge
- residual quantity
- fallback 1회 제한

Maker substate만 `FALLBACK_PENDING`으로 닫고 동일 logical projection에 residual X6 delta를 기록합니다. parent projection을 먼저 terminal `CANCELED`로 만들면 terminal→fill 전이 및 멱등 계약과 충돌합니다.

# ④ 정책 축 판정

## 소유권

```text
04: 실행 의미 선언
 → 05: 발화 시 execution constraints로 해석
 → 06: 선택된 비용·capacity·reservation 승인
 → 07: 승인 payload를 기계적으로 실행
```

- 04 Goal에는 이미 `order_hint`와 “05가 해석”이 명시돼 있습니다: [04_scenario/Goal.md:158](/Users/ljm/CRYPTO_PROJECT/01_flow_V3/04_scenario/Goal.md:158).
- 실제 `LegSpec`에는 아직 해당 필드가 없습니다: [scenario/models.py:71](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/scenario/models.py:71).
- `EntryIntent`에도 실행 선호가 없습니다: [entry/models.py:51](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/entry/models.py:51).

따라서 정확한 배치는:

- 04 `EntryExecutionPreference`: `PASSIVE_PREFERRED | AGGRESSIVE_REQUIRED | ADAPTIVE`
- 04 `urgency_class`, `max_passive_wait`, `fallback_allowed`
- 05의 pure resolver가 entry tick에서 freshest book을 받아 resolved plan 생성
- 06은 그 resolved plan의 maker/taker 비용·capacity를 승인
- 07에는 strategy ID별 분기나 fade 전용 executor를 두지 않음

## 선택 기준

**Passive 후보**

- `touch_zone`, `rejection_wick`, retest/fade
- 논지가 “가격이 이 밴드로 와야 유효”인 경우
- post-only limit가 entry band 안에 존재
- spread 절감이 유의미
- 남은 TTL이 passive max-wait보다 김
- queue/depth coverage가 완전

**Taker 필수**

- `close_beyond`, 강한 breakout/impulse
- trigger 성립 후 지연이 곧 기회 소실인 경우
- spread가 좁아 maker 절감보다 miss 비용이 큼
- limit가 post-only를 지키면 entry band 밖으로 밀리는 경우
- fallback 직전 urgency가 구조적으로 상승한 경우

Grok의 “fade=`limit_resting`”은 **조언으로는 타당하지만 구현 사실은 아닙니다**: [session_20260804_system_tour_review.md:135](/Users/ljm/CRYPTO_PROJECT/pipeline/results/session_20260804_system_tour_review.md:135). `strategy_id contains fade` 같은 분기는 금지하고 trigger semantics로 일반화해야 합니다.

## Numeric tuning

후보 키:

- `execution.passive_poll_interval_seconds`
- `execution.passive_max_wait_seconds`
- `execution.passive_min_spread_bps`
- `execution.passive_join_offset_ticks`
- `execution.passive_cancellation_credit_ratio`

규약은 `entry.quarter_cooloff_seconds`와 같습니다.

- 키·bounds: `infra/config.py`
- 기본값: 실제 consumer
- composition root에서 한 번 resolve
- env toggle 신설 금지
- `MAKER_ENABLED=0` 같은 이중 경로 금지

Maker fee는 이미 resolve되지만 pipeline에는 taker fee만 주입됩니다: [fees.py:65](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/fees.py:65), [bootstrap.py:766](/Users/ljm/CRYPTO_PROJECT/00_auto_trade/src/auto_trade/app/bootstrap.py:766).

# ⑤ 최소 완결 슬라이스 구현 계획

## A. 입력 producer

- `infra/market_data.py`
  - `/fapi/v1/aggTrades` allowlist 추가
  - credential/signature 차단 회귀 유지
- `observe/sources/binance_rest.py`
  - `AGG_TRADES_PATH`
  - `parse_aggregate_trades()`
  - `agg_trades_range(symbol, from_id/start, as_of)`
- 신규 typed `PublicAggregateTrade`
  - `aggregate_id`, `first_trade_id`, `last_trade_id`, `buyer_is_maker`
- active-maker-only tape collector
  - worker lifecycle start/stop 결합
  - durable cursor/page overlap/gap 검증

## B. 정책·digest 관통

- `scenario/models.py`
  - `EntryExecutionPreference`
  - `LegSpec.execution_preference`
- `entry/models.py`, `entry/idempotency.py`
  - execution preference/urgency/fallback를 intent payload digest에 포함
- `entry/execution_policy.py`
  - spread·trigger·TTL·post-only pure resolver
- `execute/models.py`
  - resolved `EntryExecutionPlan`을 approval/order payload digest에 포함

## C. Durable maker lifecycle

- `infra/effect_store.py`
  - `passive_order_projections` table
  - `accept_passive_order()`
  - `advance_passive_order()`
  - `cancel_working_entry()`
  - cursor·execution event·reservation 전이를 같은 transaction/CAS로 처리
- 기존 `EffectState` enum 추가 없음
- `ExecutionStatus.NEW/PARTIALLY_FILLED` 재사용

## D. Entry consumer

- `app/entry_execution.py`
  - `_prepare_and_claim()` 전 resolved plan 입력
  - claim 후 `_accept_passive_entry()`
  - `_drive_passive_entry()`
  - `NEW/PARTIAL`은 intent consume 금지
  - cumulative X7 결과를 **delta fill·delta fee**로 변환
  - repeated partial event ID에 `source_sequence/fill_generation` 포함
  - fallback 전 기존 X6 fill-time gate 전부 재사용

## E. Protection/reservation

- protection ID generation화
- new cumulative STOP 먼저 arm→old cancel
- maker partial은 reservation `PARTIALLY_CONSUMED`
- terminal residual release
- same-symbol protection debt 차단 유지

## RED→GREEN 테스트

**입력**

- aggTrades path는 허용, private/signing 파라미터는 거부
- malformed `a/f/l/T/p/q/m` 거부
- page overlap 동일 payload 멱등
- page gap, page-2 실패는 partial success 금지
- restart cursor `N → N+1`
- 24시간 초과 복구는 UNKNOWN

**정책**

- fade/retest + 충분한 TTL → passive
- breakout/urgent → taker
- crossed post-only → passive 금지
- short TTL → taker 또는 deny
- strategy ID가 달라도 동일 trigger semantics면 동일 결과

**수명주기**

- tick 1: claim→NEW, fill 0
- tick 2: contiguous aggregate→partial
- tick 3: 추가 partial
- tick 4: full
- accept/partial 각 crash point 재시작 byte-parity
- 동일 batch replay fill·fee 중복 0
- aggregate aggressor side 반대면 queue 차감 0

**보호·reservation**

- 첫 partial 즉시 protection debt 0
- 두 번째 partial 새 STOP 먼저 arm
- partial 동안 residual reservation 유지
- partial→cancel은 residual만 release
- released reservation에 late fill은 fail-closed

**kill·invalidation·fallback**

- kill before next print: zero fill, fallback 0
- kill after partial: residual cancel, position protected
- working intent invalidation은 exactly-once cancel
- cancel/fill race
- maker zero→taker residual full
- maker partial→taker residual, weighted average 정확
- maker/taker delta fee 합 정확
- kill/invalidation/band drift가 fallback 차단

## 기존 계약 중 깨지는 것 전수

1. entry 주문 `MARKET` 하드코딩
2. 5초 reservation expiry
3. partial 즉시 reservation `CONSUMED`
4. PARTIAL/FILLED 즉시 intent consume
5. 고정 protection client ID
6. 반복 `PARTIALLY_FILLED` event ID 충돌
7. fill source sequence `1` 고정
8. post-intent invalidation/expiry producer 0
9. `resume_entry_or_abandon()`의 `NEW/PARTIAL` 미지원
10. maker fee가 entry pipeline에 미주입
11. `PublicTrade`의 aggressor/aggregate 범위 부재
12. X7 호출 간 누적 cursor/state 부재
13. fallback route가 approval payload digest에 없음
14. 기존 `BAND_DRIFTED`는 resting accept가 아닌 retry hold
15. `CANCEL_RESTING`은 물리 maker cancel이 아님

**최종 권고:** 이 작업은 `queue_model.py` 연결 패치가 아니라 **REST aggregate tape → durable passive projection → incremental fill → partial protection/reservation → cancel/fallback**까지 한 producer→consumer 슬라이스로 묶어야 합니다. 그보다 좁게 자르면 production maker 경로가 아니라 또 하나의 미배선 substrate가 됩니다.

파일 수정·테스트 실행·봇/runtime 시작은 하지 않았습니다. 기존 untracked `docs/hardware/`도 건드리지 않았습니다.


