# PaperBroker resting-LIMIT 시뮬 설계 (섀도우 호환 ladder/maker)

> 작성 2026-06-29. 목적 = **testnet 없이 paper 섀도우모드에서 resting LIMIT 주문(ladder leg2 post-only ·
> IMP-223B maker 초기진입)을 메인넷-가격 기반으로 시뮬레이션**. 대표님 방향([[feedback_shadow_mode_mainnet_orderbook_not_testnet]]):
> testnet 호가창이 얇아 데이터 부정확 → 안 씀, paper(메인넷 REST 가격)=섀도우 기본. resting order가 필요한
> 기능은 binance_virtual 전환이 아니라 paper 시뮬로 검증한다.

## 1. 문제 (갭)

- `paper_broker.py:181` LIMIT = **IOC**: cross 안 하면 `REJECTED` 즉시 반환(`_fill_locked:190`). resting(걸어두고 대기) 미지원.
- leg2(분할 2차)·maker_entry는 **resting maker LIMIT**(현재가보다 깊은 지정가에 걸어두고 가격 도달 시 체결) → paper 즉시 거부.
- 그래서 leg2 활성조건이 `mode=="binance_virtual"`(`executor.py:751`)로 묶여 paper 배제.
- **핵심 차단 1점:** `pending_maker_submit.py:112`는 broker.submit_order 결과 status `"new"`(`OrderStatus.NEW`)만 resting WORKING 으로 전이하는데, **paper.submit_order 는 NEW 를 절대 반환 안 함**(FILLED/REJECTED 만). 이것만 풀면 나머지 인프라 전부 재사용.

## 2. 재사용 자산 (DONE — 신설 불필요)

| 자산 | 위치 | 비고 |
|---|---|---|
| maker_order_registry | `maker_order_registry.py`(파일기반 싱글톤) | broker 무관 — paper 그대로 |
| submit_post_only_limit_and_reserve | `pending_maker_submit.py:44` | submit_fn 주입 → broker.submit_order 경유 |
| lifecycle fill/cancel pass | `pending_maker_lifecycle.py:62,232` | 주입 콜러블(query/pos/ledger)만 — 부작용 격리 |
| per-tick mark 루프 | `bot_app/loops.py:1003` monitor loop | 메인넷 REST mark fetch → SL/TP 집행. **resting cross 와 동형** |
| protective SL/TP 트리거 | `position_monitor.py:334` `check_positions(mark)` | mark 조건 충족 시 행동 = resting cross 와 같은 패턴 |
| leg2 발주 추상화 | `executor.py:1272` `submit_order_with_risk_gate(broker,...)` | binance_virtual 직접호출 없음 — paper 호환 |

## 3. 설계 (최소 변경 5단계)

> 상위 의도(0-ARCH): leg2 전용 분기로 좁히지 않는다. **일반 resting-LIMIT 능력**(post_only LIMIT 의 rest→cross/cancel
> 생애주기)을 PaperBroker 에 추가 — ladder leg2 와 maker_entry 가 같은 계약 공유.

**S4a. PaperBroker resting store + `OrderStatus.NEW` 반환.**
- `_resting_orders: Dict[client_order_id, RestingOrder]` 추가(`_position_guard` 보호, `_positions` 와 동일 락).
- `_fill_locked` LIMIT 분기: `request.post_only` 가 True 이고 resting-sim ON 이면 **무조건 store 적재 + `OrderStatus.NEW` 반환**.
  post_only 아닌 LIMIT·resting-sim OFF 는 기존 IOC REJECTED 유지(행동보존).
- ⚠️ **검수보완(③)**: submit 시점 cross 판정 안 함 — leg2 submit 이 broker 에 넘기는 `market_price` 는 risk-context
  가격(`leg2.entry_price`)이라 현재 mark 와 달라 cross 를 판정하면 항상 price==market → 오거부(leg2 영구 REJECTED).
  실제 cross 체결은 monitor tick(`simulate_resting_fills`)이 *현재 mark* 로 판정. leg2(enter2)는 구조상 현재가보다
  깊은 지정가(zone_scenario enter1>enter2 불변식)라 즉시 cross 안 함(즉시 체결가능이어도 다음 tick simulate 체결,
  paper 슬리피지 0 → maker/taker 무차별).
- **영속 = in-memory(no disk).** 재시작 시 resting/filled 유실: 미체결 resting 유실=안전(leg2 사라져 leg1 단일 잔존,
  registry WORKING 은 lifecycle 이 query=CANCELED → cleanup). ⚠️ 체결-but-미finalize 재시작 시 회계 불일치(포지션엔
  leg2 있는데 ledger 미귀속) = S2, 디스크 영속은 Stage-2 backlog.

**S4b. per-tick cross-check (monitor loop).**
- `loops.py:1177`(mark_prices 구축 직후, `check_positions` 전)에서 `broker.simulate_resting_fills(mark_prices)` 호출.
- 각 resting order: long buy → `mark ≤ limit` 이면 체결(가격 닿음), short sell → `mark ≥ limit`. cross 시 `_open_or_add_*` 로 포지션 병합(leg2 = 평단 조정) + registry status 갱신 가능하도록 fill 이벤트.
- **lookahead 가드:** 판정은 *현재 tick mark*(현재가)로만. 미래 캔들/종가 사용 금지(monitor mark 가 이미 현재가 — 정합).

**S4c. lifecycle loop paper 어댑터.**
- `loops.py:928` mode==paper 일 때 `broker._client` 대신 **resting store 기반 콜러블** 구성:
  - `query_order(rec)` → `OrderQueryResult`(`order_query.py` 계약: ok/status/executed_qty) — resting store 에서 해당 coid 의 현 상태(WORKING/FILLED/CANCELED) 조회.
  - `cancel_order(rec)` → resting store 에서 제거 + True.
  - `get_local_position`/`ledger` = broker.positions·trade_logger(paper 그대로 동작).
- 기존 `run_pending_maker_fill_pass`/`cancel_pass` **무수정** 재사용.

**S4d. leg2 gate 완화.**
- `executor.py:751` `mode=="binance_virtual"` → `mode=="binance_virtual" or (mode=="paper" and <paper_resting_sim_enabled()>)`.
- capability 추상이 더 깨끗(Stage-2 backlog): `broker.supports_resting_limit()` → mode 하드코딩 제거.

**S4e. SL-hit cancel 훅 paper 적용.**
- `loops.py:1067` `cancel_symbol_working_orders` 호출 gate(현 binance_virtual 전용)를 paper resting 에도 적용 → SL 집행 즉시 해당 symbol resting leg2 취소(고아 신규진입 차단). cancel 콜러블 = S4c paper cancel.

## 4. 계약·불변식

- `OrderStatus.NEW`(`base.py:30`) = resting 신호. `OrderRequest.post_only`(`base.py:101`) = maker 의도.
- resting cross 체결가 = limit price(슬리피지 0, 기존 LIMIT fill 패턴).
- Σrisk·notional·risk-gate: leg2 submit 은 `submit_order_with_risk_gate` 경유 유지(paper 도 risk gate 보존).
- 중복가드: registry `has_blocking_entry`/`check_and_reserve` broker 무관 — paper 적용.

## 5. 안전 (검수 = order-path 2-lens REFUTE)

- **mainnet 누수: 없음** — paper 내부 시뮬, 발주 REST 경로 무관(2-lens REFUTE S0=0).
- **고아 leg2(검수 S1 → 3중 보완):** ladder leg2 = add-only. (a) `simulate_resting_fills` 가 **parent 포지션 존재
  + 동일방향 검사**(없으면 체결거부+resting 취소) — SL뿐 아니라 TP전량/수동/AI 청산 후 고아까지 커버. (b) simulate 를
  `check_and_act` **이후** 실행(same-tick SL 우선 → parent flat 반영 후 simulate 가 거부). (c) S4e SL-hit 즉시취소(보조).
- **kill-at-fill(검수 S1 보완):** `simulate_resting_fills` 시작 전 `should_block_entry()` 게이트 — submit 후 kill 트립
  시 resting 체결 보류(체결만 보류, resting 유지=해제 후 재평가).
- **lookahead: 0** — cross 판정이 현재 tick mark(현재가)만, 미래 캔들/종가 X.
- **precision:** paper 는 `_get_symbol_filter_values` 미보유 → lot/minNotional 정규화 skip(무해).
- **partial fill:** paper resting = 전량 체결 모델(부분체결 미시뮬) — 단순·보수.
- **Σrisk 재검(검수 S2 defer):** simulate 체결이 risk gate 미경유(submit 시점 gate 통과). 거래소 resting 동일 성질,
  paper 무자금이라 실害 0 → Stage-2 관측.

## 6. 슬라이스 순서

S4a(resting store+NEW, broker 단위) → S4b(cross-check, monitor) → S4c(lifecycle 어댑터) → S4d(gate 완화) →
S4e(SL-hit 훅). 각 order-path 변경은 2-lens REFUTE. 활성 = `CRYPTO_LADDER_EXECUTE_ENABLED=1` +
`CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED=1` + `CRYPTO_PAPER_RESTING_SIM_ENABLED=1`(신규) + 봇 재시작.

## 7. Stage 분류 주의

PHASE_STATUS 상 maker/ladder 정밀화는 Stage-2 분류이나, 대표님 명시 지시(2026-06-29 S4 진행 + 섀도우 검증
방향)로 우선순위 override. 섀도우(paper)에서 실손실 0 으로 ladder 생애주기 검증 = 대표님 비전 직접 부합.
