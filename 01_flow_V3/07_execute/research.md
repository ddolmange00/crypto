---
type: research
status: active
updated: 2026-07-16
component: 07_execute
---

# 07_execute 자료조사

## 1. 핵심 판단

실행층의 정확성은 HTTP 호출 성공률이 아니라 **하나의 거래 의도가 불확실한 네트워크·재시작·부분체결
환경에서도 경제적 효과를 정확히 한 번만 발생시키는가**로 평가해야 한다. 분산시스템 관점에서 외부 거래소
효과 자체를 원자 커밋할 수 없으므로, 현실적인 계약은 durable intent/effect ledger + deterministic key +
at-least-once observation + idempotent delta projection이다.

공격적 운용은 이 계약을 약화할 이유가 아니다. 중복 체결과 유령 reject는 edge를 직접 파괴한다.

## 2. 기존 구현 검증

### 재사용할 자산

- `trade/execute/base.py`의 immutable OrderRequest/OrderResult, Position 모델과 Broker Protocol 방향.
- `trade/execute/binance_virtual.py`의 testnet URL allowlist, client order id, order query, user-state reconcile.
- paper broker의 fee/slippage/position accounting과 atomic position persistence 일부.
- pending maker registry, order query normalization, native protection의 도메인 지식.

### 확인된 결함

1. `trade/execute/risk_submit.py:94-101`은 risk boolean 검사와 broker call이 분리되어 그 사이 kill/portfolio
   변경을 막지 못한다.
2. `trade/execute/base.py:29-34`의 OrderStatus에는 UNKNOWN/CANCELED/EXPIRED가 없어 transport uncertainty를
   표현할 수 없다.
3. `trade/execute/paper_broker.py:247-268`은 client_order_id를 order_id로 사용하지만 completed/inflight
   payload ledger를 조회하지 않고 체결한다. 동일 key 재호출이 position을 두 번 변경한다.
4. `trade/execute/binance_virtual.py:1695-1748`은 lost-response reconcile을 MARKET에만 제한하고 query 실패나
   NEW를 REJECTED로 반환한다. `tests/test_coid_idempotency_reconcile.py:201-225`도 이 위험한 동작을 고정한다.
5. 같은 파일의 fill 적용은 현재 executedQty를 반영하지만, 이후 reconcile에서 더 큰 exchange qty를 adopt할
   때 보호주문 수량을 항상 재무장하는 공통 invariant가 없다.
6. legacy 실행 책임이 executor, risk_submit, paper/binance broker, pending maker, leg2 placement에 분산되어
   raw request를 받는 평행 효과 경로가 많다.
7. env OFF로 lost-response reconcile과 persistence를 끄는 회귀 경로가 남아 있다. V3에서는 correctness
   invariant를 끄는 env를 만들지 않는다.

## 3. 공식 거래소 근거

Binance 공식 문서는 matching engine 응답 timeout과 5xx가 주문 실패를 뜻하지 않으며 execution status가
unknown일 수 있다고 명시한다. user data stream에 상태가 없으면 client order id로 query해야 한다. USD-M
Query Order는 `origClientOrderId`를 지원하고, user stream의 TRADE_LITE/ORDER_TRADE_UPDATE는 last fill과
cumulative order 상태를 결합할 근거를 제공한다.

- [Binance API timeout and 5xx semantics](https://github.com/binance/binance-spot-api-docs/blob/master/web-socket-api.md)
- [Binance USD-M Query Order](https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/websocket-api/Query-Order)
- [Binance USD-M Query Current Open Order](https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/Query-Current-Open-Order)
- [Binance USD-M Trade Lite event](https://developers.binance.com/docs/derivatives/usds-margined-futures/user-data-streams/Event-Trade-Lite)

실무 사례에서도 timeout 뒤 user stream ACK가 도착했는데 예약된 retry가 같은 client id를 재전송해 duplicate
reject를 만든 문제가 확인됐다. 해결 방향은 timeout을 ambiguous로 유지하고 retry를 reconciliation과
조정하는 것이다.

- [NautilusTrader Binance timeout duplicate issue](https://github.com/nautechsystems/nautilus_trader/issues/4215)

## 4. Shadow 체결 연구

### passive fill

limit fill은 단순히 candle low/high가 price를 통과했는지로 결정할 수 없다. queue ahead, 같은 가격의 실제
aggressive volume, cancellation 위치, latency를 추적해야 한다. 보수적 기본은 back-of-queue이고, 취소량
전체를 내 앞 queue 감소로 인정하면 안 된다.

### adverse selection

passive 주문은 체결 직후 불리한 방향으로 가격이 움직이는 picked-off 조건과 연관된다. fill probability와
가격 경로를 독립으로 시뮬레이션하면 단기 전략 수익을 과대평가한다. 따라서 fill마다 100ms/1s/5s/30s
markout과 spread capture를 함께 기록해야 한다.

### aggressive fill

market 주문은 arrival mid 또는 last price 전량체결이 아니라 반대편 depth를 순서대로 소진한다. qty가
보이는 depth를 넘으면 partial/impact 또는 reject/defer가 되어야 하며 latency 동안 발생한 book move를
gap-through로 비용에 포함한다.

근거:

- [Market Simulation under Adverse Selection](https://arxiv.org/abs/2409.12721)
- [Deep Learning Approach to Estimating Fill Probabilities](https://business.columbia.edu/sites/default/files-efs/citation_file_upload/deep-lob-2021.pdf)
- [Bridging the Reality Gap in Limit Order Book Simulation](https://arxiv.org/abs/2603.24137)

## 5. 상태·원장 설계

### 효과 원장 row

```text
client_order_id PK
approval_id UNIQUE
payload_digest
state, state_version
cumulative_filled_qty, avg_fill_price, cumulative_fee
venue_order_id, last_venue_sequence
created_at, updated_at, terminal_at
reconcile_attempts, last_error_class
```

### 이벤트 키

venue trade id가 있으면 `(venue, symbol, order_id, trade_id)`, 없으면
`(client_order_id, cumulative_filled_qty, event_time, payload_digest)`를 보수적 fallback으로 사용한다.
projection은 새 cumulative qty와 저장값의 양의 차이만 적용한다.

### crash points

1. SUBMITTING 커밋 전 crash: adapter 미호출, 안전하게 재평가 가능.
2. SUBMITTING 커밋 후 호출 전 crash: UNKNOWN으로 취급하고 query 후 수렴.
3. venue effect 후 응답 전 crash: 동일 key query, 새 주문 금지.
4. ACK 저장 후 fill projection 전 crash: event replay가 delta 1회 적용.
5. position 적용 후 ledger event commit 전 crash: 하나의 DB transaction 또는 outbox/projector idempotency 필요.

## 6. 창의적 보완 아이디어

### 채택

1. **Execution proof bundle**: 각 주문에 approval digest, arrival book id, latency sample, model/adapter version,
   fill event ids를 묶어 09가 성과를 execution quality와 분리한다.
2. **Optimism budget**: shadow passive fill은 front/back queue 두 경계를 함께 계산하고 운영 평가는 보수적
   경계, 연구는 interval로 보고한다.
3. **Protection debt**: open qty와 protected qty 차이를 1급 위험량으로 추적해 0이 아니면 entry/add를 막고
   supervisor 우선순위를 올린다.
4. **Ambiguity budget**: UNKNOWN order 수, age, reserved risk를 집계해 한도를 넘으면 신규진입 중지한다.
5. **Counterfactual router journal**: 실제 선택 주문 외 market/limit 대안의 예상 shortfall을 기록하되
   실행 분기를 만들지 않고 09 calibration 데이터로만 사용한다.
6. **Venue filter proof**: tick/step rounding 전후 geometry와 위험 감소 여부를 evidence에 저장한다.

### 기각

- timeout을 reject로 바꾸고 새 UUID로 재주문.
- candle touch면 passive order 전량체결.
- 공개 mainnet data 사용을 mainnet order client 허용으로 확대.
- strategy별 broker/executor.
- minNotional을 맞추기 위한 quantity 반올림 증가.
- correctness invariant를 env OFF로 비활성화.

## 7. 기존 파일 처분

| 기존 자산 | 판정 | 처리 |
|---|---|---|
| base Broker/Order models | EXTRACT/REWRITE | 공통 typed events와 ApprovedOrder로 축소 |
| paper position accounting | EXTRACT | idempotent projector 뒤로 이동 |
| paper immediate fill | REWRITE | shadow depth/queue model로 교체 |
| Binance virtual allowlist/client | EXTRACT | testnet adapter 내부에 격리 |
| lost response flag path | DELETE-AT-CUTOVER | 항상 UNKNOWN/reconcile하는 상태기계로 교체 |
| pending maker registry/query | MERGE | 단일 effect ledger/order lifecycle로 통합 |
| leg2 placement direct submit | DELETE-AT-CUTOVER | 05->06->07 동일 경로 |
| executor raw broker call | DELETE-AT-CUTOVER | ApprovalConsumer 단일 진입점 |
| execution correctness env flags | DELETE/CONSOLIDATE | 모델 수치 config만 유지 |

## 8. AcceptanceSpec

1. concurrent consumer N개가 같은 approval을 받아도 adapter 호출 1회.
2. approval 뒤 kill epoch/version 변화면 adapter 호출 0.
3. same client id/same payload는 result replay, different payload는 reject.
4. 위 동작이 process restart 뒤에도 동일.
5. timeout/5xx/query fail/NEW는 UNKNOWN이며 새 key 제출 금지.
6. cumulative partial 0.005 -> late 0.010은 delta 0.005만 추가.
7. 보호수량이 open qty와 일치하기 전 entry/add 0.
8. shadow replay가 deterministic이고 stale/gapped book에서 낙관 fill 0.
9. aggressive qty가 depth capacity를 넘으면 전량 last-price fill 0.
10. mainnet order host 문자열·signer·fallback 0, testnet allowlist 위반 pre-sign raise.

---

## 2026-09-08 — S12 사전 지도: 총비용 기반 maker/taker 배선 (opus researcher, 읽기 전용 · HEAD `8a510ab6`)

# S12 총비용 기반 maker/taker 배선 — 사전 지도 (read-only, 편집 0)

조사 기준: `feature/v2-rebuild` 작업트리 실파일. Bash 비활성이라 `git`/`pytest` 실행 없음 → HEAD·회귀 상태는 **미확인**. S07 편집 중 파일(`entry_execution.py`·`bootstrap.py`·`effect_store.py`·`arbiter.py`·`market_view.py`·`opportunity_gate.py`·`replay/{driver,report}.py`·`joint_allocation.py`·`desk_data.py`)은 읽되 유동 상태로 취급했다.

**한 줄 결론:** maker 레인은 *배선 미비*가 아니라 **이미 프로덕션 완결**(tape collector→durable projection→부분체결 보호→fallback)이고, S12 가 없는 것은 **"어느 경로가 더 싼가"를 재는 계산과 그 경로를 선언하는 무기 쪽 축** 둘이다. 현행 resolver 는 비용을 **한 번도 계산하지 않는** 5분기 표이고, 19무기 전부가 기본값 `AGGRESSIVE_REQUIRED` 라 passive 는 라이브에서 **도달 불가**다(`weapons/**` 에서 `execution_preference` 문자열 0건 — grep scope: `00_auto_trade/src/auto_trade/weapons`).

---

## 1. 현행 maker/taker 결정 사슬 (지점·입력·판정)

| # | 지점 | file:line | 입력 증거 | 판정 |
|---|---|---|---|---|
| 1 | 04 선언(무기 상수) | `P/scenario/models.py:71-88,102-104` | `EntryExecutionPreference{AGGRESSIVE_REQUIRED, PASSIVE_PREFERRED, ADAPTIVE}`, `LegSpec` 기본값 | **전 무기 기본값** = AGGRESSIVE_REQUIRED |
| 2 | intent 로 전파·digest 결속 | `P/entry/models.py:90-91`, `P/entry/idempotency.py:77,132,173` | leg 선언 | 선언 변경 = 다른 거래(digest v4 `P/infra/scenario_store.py:431`) |
| 3 | 05 pure resolver | `P/entry/execution_policy.py:91-166` | 선언·side·entry_band·bid/ask·now·intent TTL·`min_spread_bps`·`max_wait_seconds`·`region` | 아래 5분기 |
| 3-a | 무조건 taker | `:128-129` | 선언만 | `aggressive_required` |
| 3-b | 호가 퇴화 | `:130-136` | bid/ask 유한·교차 | `quote_unusable` |
| 3-c | 잔여 TTL ≤ 대기예산 | `:137-141` | `intent.expires_at − now` | `ttl_shorter_than_passive_wait` |
| 3-d | 스프레드 하한 | `:142-145` | (ask−bid)/mid bps vs `min_spread_bps` **기본 0.0 = 무발동** `:39` | `spread_below_passive_floor` |
| 3-e | post-only 교차 | `:146-155` | 같은편 최우선호가를 **트리거 선언 영역**으로 클램프(S03) | `post_only_would_cross` |
| 4 | 호출부(entry tick) | `P/app/entry_execution.py:1045-1059` | 영역 판정(`:1018-1027`)·freshest quote | plan 생성 |
| 5 | 06 승인 | `P/risk/engine.py:316-343` | passive limit 가 유효영역 밖이면 거부 `passive_limit_outside_entry_region` | 경로별 **비용 차등 없음** |
| 6 | 06 reservation TTL | `P/risk/engine.py:385-410` | PASSIVE = `min(intent TTL, now+max_wait+grace)` / TAKER = 5초 | 대기 예산 결속 |
| 7 | 07 집행 | `P/app/entry_execution.py:1697-2036`(accept/drive) `:2273-2422`(fallback) | tape(`P/app/passive_tape.py:81`)·X7(`P/execute/queue_model.py`) | 기계적 집행 |

**결정에 비용이 들어가는 지점은 0이다.** 판정 입력 어디에도 (taker 수수료−maker 수수료)·기대 체결확률·대기 손실이 없다. 사이징 좌표는 경로와 무관하게 **adverse top-of-book(=테이커가 지불할 값)** 이고(`P/app/entry_execution.py:1106`, `_adverse_top_of_book` `:195`), 06 의 왕복 비용 요율은 **taker×2 고정**이다(`P/risk/models.py:164` `round_trip_fee_fraction=0.0010`, 주입 `P/app/bootstrap.py:1031` `fee_stores.taker_fee_rate * 2.0`). maker 요율은 **회계에서만** 쓰인다(`P/app/entry_execution.py:2067` `delta*row.limit_price*self._maker_fee_rate`; 해석 `P/app/fees.py:71-73`, 기본 0.0002 `:58`). 즉 **maker 로 아껴도 06 은 그 절감을 모른다**(S12 핵심 공백 1).

---

## 2. 소멸속도 축 — 19무기 (패밀리 · 트리거 · 집행 힌트)

패밀리 SSOT = `T/strategy/test_weapon_manifest.py:556-612`(`spec.family` 스냅샷). 트리거 커널 = `P/entry/trigger.py:104-120`(mark-inside-band, `confirmed_beyond_band=False`) vs `:123-191`(closed-reclaim, 확정 시 `confirmed_beyond_band=True` `:182`).

| 무기 | 패밀리 | 진입 트리거 evaluator (file:line) | 영역 성격 |
|---|---|---|---|
| B_breakout_day | ① | closed `evaluators.py:26` + mark `:30` | 혼합 |
| A5_htf_day_pullback | ① | closed `:21` | beyond-band |
| A6_breakdown_short_swing | ① | closed `:23,:27` | beyond-band |
| A_pullback_swing | ① | closed `:9` | beyond-band |
| L3_trendline_bounce_day | ① | closed(at_or_after) `:15` | beyond-band |
| BM1_momentum_burst_scalp | ① | closed `:11` | beyond-band |
| BM2_vol_contraction_scalp | ① | **mark** `:11` | 밴드 |
| BM3_day5m_transition_day | ① | **mark** `:11` | 밴드 |
| C2_bear_continuation_swing | ① | closed `:12,:16` | beyond-band |
| L1_fvg_reclaim_day | ② | **mark** `:12` | 밴드 |
| S_sweep_reversal_swing | ② | closed `:11` | beyond-band |
| L2_naked_poc_magnet_scalp | ② | **mark** `:63` (TTL 900s `blueprint.py:93`) | 밴드 |
| L4_scalp3m_mr_scalp | ② | **mark** `:19,:20` + closed `:24` | 혼합 |
| RF1_band_fade_scalp | ② | **mark** `:11` | 밴드 |
| C1_topping_reversal_swing | ② | closed `:15,:19` | beyond-band |
| RF3_crowd_fade_scalp | ④ | **mark** `:11` | 밴드 |
| RF4_funding_fade_scalp | ④ | **mark** `:11` | 밴드 |
| RF6_lsr_flat_funding_scalp | ④ | **mark** `:11` | 밴드 |
| R_gex_reversal_scalp | ④ | closed `:16` | beyond-band |

- **집행 성격 축은 패밀리가 아니라 트리거 커널에 정합한다.** 패밀리 ②(회복)에도 closed-reclaim(S·C1)이 있고, ①(추세)에도 mark-inside-band(BM2·BM3)가 있다 → 설계 §7 의 "돌파 vs reclaim" 을 **family 로 분기하면 오분류**가 난다. 이미 존재하는 정직한 축 = `TriggerEvidence.confirmed_beyond_band`(`P/entry/trigger.py:24-29`), resolver 가 이미 `region` 으로 소비 중(`P/entry/execution_policy.py:146-155`).
- **패밀리별 집행 힌트 필드는 없다.** 있는 것은 leg 단위 `LegSpec.execution_preference` 하나(`P/scenario/models.py:102`)이고 선언한 무기 0. `StrategySpec` 에 집행 관련 필드 없음(inspected: `P/strategy/spec.py:300-350` `family`/`variant`).
- TTL: intent 신선도 상한 15분(`P/entry/idempotency.py:22,110`) ∧ `scenario.expires_at`(`:115`), leg 별 `TriggerSpec.max_wait_seconds`(`P/scenario/models.py:55`). 무기별 실수치는 L2=900s 외 **미확인**(각 blueprint 상수 미독).

---

## 3. 총비용 비교용 데이터 — DONE / PARTIAL / MISSING

| 필요 값 | 상태 | 근거 file:line |
|---|---|---|
| 로컬 호가(bookTicker/depth) | **DONE** | REST allowlist `P/infra/market_data.py:15,27`, WS `:65-66`; 소비 `P/app/entry_execution.py:1065,1178` |
| taker 임팩트(book walk) | **DONE** | `P/scenario/feasibility_builder.py:184-187`(touch→VWAP), tail×3 `:44`; 지연 λ `P/app/fees.py:63`(1bp) |
| 수수료 요율 2종 | **DONE(값) / MISSING(결정 반영)** | `P/app/fees.py:57-58`, 다이얼 `P/infra/config.py:53-54,482-483`; 06 은 taker×2 만 `P/risk/models.py:164`·`P/app/bootstrap.py:1031` |
| **기대 maker 체결확률** | **MISSING** | `fill_probability` 는 상수 0.5 `P/scenario/feasibility_builder.py:46,198`; `cancel_risk` 상수 0.5 `:48`. 큐 모델은 **사후 재생**이지 사전 확률 아님 `P/execute/queue_model.py:96-118`(back-of-queue, 취소 크레딧 기본 0 `:19`) |
| **기대 역선택(adverse selection)** | **PARTIAL** | 사전 = 상수 0.05R `P/scenario/feasibility_builder.py:47`; 사후 = `worst_markout_bps` 계산·저장 `P/execute/queue_model.py`·`P/infra/effect_store.py:1424,3056` — **분석 소비자 0**(repo 전수 grep: 코드 소비 `effect_store`/`queue_model`/`shadow` 뿐, `learn/**`·`replay/report.py` 0건) |
| **대기 비용(기회 소멸)** | **MISSING** | resolver 는 TTL 이분법만 `P/entry/execution_policy.py:139-141`. 소멸률·미체결 손실 모델 부재(inspected: `entry/**`, `scenario/**`, `risk/**`) |
| OBI | **DONE(생산) / MISSING(집행 소비)** | 생산 `P/observe/capture.py:354-400,507`, 기록 `P/app/scan.py:466-478,1895`; 집행 경로 참조 0 |
| 실현 슬리피지·역할 원장 | **DONE** | `shadow_account_fills`: `liquidity_role`·`slippage_bps`·`fill_risk_drift`·`benchmark_price` `P/infra/effect_store.py:9490-9519,1700-1714` |
| 사후 markout(포지션) | **PARTIAL** | `learn/exit_review.py:16,331-348`(청산 후 regret markout) — **진입 체결 품질용 아님** |
| **리플레이 maker 재생** | **MISSING** | 아카이브 시리즈에 aggTrades 없음 `P/replay/dataset.py:154-169`; 호가는 상수 모델북 `P/replay/book_model.py:63-70`(spread 1bp·10레벨·5만/레벨); replay 트리 전체에 passive/aggTrade 코드 0건 |

**결과:** 총비용식의 taker 쪽 항은 실데이터로 서 있고, **maker 쪽 항(체결확률·역선택·대기비용)은 전부 상수이거나 부재**다. S12 를 "두 경로의 기대비용 비교"로 구현하면 비교의 절반이 발명값이 된다 → 이 지도의 최대 위험.

---

## 4. 설계가 지목한 계약 공백 — 현행 실측 대조

| 계약 | 현행 | 남은 공백 |
|---|---|---|
| maker 전환 전 **가격 허용영역** | S03 에서 봉합: 호출자가 `region` 주입 `P/app/entry_execution.py:1018-1027,1058`, resolver 클램프 `P/entry/execution_policy.py:146-155`, 06 재검 `P/risk/engine.py:316-343` | 영역 **안 아무 자리**면 통과 — "얼마나 양보하면 대기가 이득인가"라는 **가격 tolerance 의 경제 정의** 없음 |
| 대기 후 **재승인** | reservation TTL = 대기예산+grace `P/risk/engine.py:397-402`; fallback 전 재검 `P/app/entry_execution.py:2289-2299` + 체결시 5종(경제기하 재해·배분 적합성 포함) `:1479-1520` | ①resting 중 **재호가(re-join) 경로 없음**(inspected `:1808-2036`) — 호가가 멀어져도 limit 고정, 취소 아니면 대기 ②fallback 은 **1회·잔여 taker** 고정 `:2281-2287` |
| **부분체결** | 즉시 interim STOP 세대 `:2424-2480`, 잔여 정산 `:2266-2271`, 세대 은퇴 `:2481` | 없음(계약 충족). 단 S07 이 같은 파일 편집 중 |
| **fallback 비용 회계** | maker fee `:2067` / taker fee `:2309` / blended 평균 `:2330-2341` | 회계는 정확, **사전 판정에 미반영**(§1) |
| 무조건 maker-first 금지 | 구조로 강제(첫 분기 taker `P/entry/execution_policy.py:128`) | 유지 필요 — 새 정책이 이 분기를 대체하면 금지 위반 |

---

## 5. 현행 거동을 잠근 테스트

| 파일 | 잠그는 것 |
|---|---|
| `T/entry/test_execution_policy.py:44-118` | 5분기 전수(무조건 taker `:44`, 밴드 클램프 `:61,:68`, 짧은 TTL `:75`, 스프레드 하한 `:83`, 교차 `:89`, 퇴화 `:97`, PASSIVE≡ADAPTIVE 동일표 `:103`) |
| `T/app/test_passive_entry_lifecycle.py:91-880` | 23건 — 부분체결·세대 STOP `:278`, kill 후 잔여취소 `:517`, 만료→taker fallback `:370`, 얇은 북 부분 fallback `:390`, 가중평균+양 수수료 `:423`, 재시작 parity `:698` |
| `T/execute/test_passive_fill.py` · `T/infra/test_passive_order_projection.py` · `T/app/test_passive_tape.py` | X7 큐/커서/durable 전이 |
| `T/execute/test_shadow_fill.py` · `test_protective_trigger.py` · `test_protection.py` | taker 체결·보호 발화 |
| `T/replay/test_driver.py`(체결가 assert 14건) · `test_report.py` · `test_batch.py` | 리플레이 체결가 — **maker 경로 assert 0** |
| `T/entry/test_models_idempotency.py:216-256` · `T/infra/test_scenario_store.py:1806` | 선언 변경 = 다른 digest/거래 |

---

## 6. 권고 write set · 경계 · A+ 기준

**write set(S07 비중첩 우선):**

| 파일 | 변경 성격 | 충돌 |
|---|---|---|
| `P/entry/execution_policy.py` | 5분기 → **총비용 비교 판정**(순수 유지, 비용 항을 인자로 받음) | 없음 |
| `P/execution_costs.py` | 다리별 요율에 **maker/taker 축** 추가(`fee_leg_fraction` 단일 → 진입 다리 요율 분리, `:53-64`) | 04·06 공용 SSOT — 계약 변경이라 04 소비자(`scenario/geometry*`) 동시 확인 |
| `P/risk/models.py` `:164,266-288` | `cost_rates` 를 경로 인지형으로 | 없음 |
| `P/app/fees.py` `:146-155` | maker 요율을 06 파이프라인까지 주입 | 없음 |
| `weapons/<id>/blueprint.py` (선별) | `LegSpec(execution_preference=…)` **무기 선언**으로 켬 | 없음 |
| `P/app/entry_execution.py` `:1045-1059` | resolver 인자 확장(비용 입력 전달) | **S07 편집 중 → 직렬화 필수** |
| `P/app/bootstrap.py` `:1227-1250` | maker 요율·다이얼 주입 | **S02·S03·S04·S07 공유 → 직렬 통합**(설계 §11:236) |
| `P/infra/config.py` | 기존 4 키 재사용 우선, 신규 키는 필요 시에만 `:72-77,491-499` | 없음 |
| (판정 필요) `P/replay/**` maker seam | A/B 채점을 리플레이로 하려면 tape/큐 재생 신설 | **S07 이 driver/report 편집 중** → 대안 = paper 실측 |

**경계(불가침):** `P/execute/shadow.py` 네트워크·주문 capability 0 유지 · 보호주문은 어떤 경로에서도 지연 금지(`P/app/entry_execution.py:1868-1873,2424`) · kill/no-retreat/승인 수량 불증가 · `MAKER_ENABLED` 류 **env 토글·전역 플래그 신설 금지**(`P/infra/config.py:70-71`) · 무조건 maker-first 금지 · 전략 ID 분기 금지(트리거 semantics 로만).

**A+ 기준(검증 가능):**
1. **같은 창 A/B** — 동일 데이터·자본으로 A(현행)=B(총비용) 를 `P/replay/experiment.py` 로 돌려 `paired_block` 판정을 제출한다. 표본 부족이면 **INCONCLUSIVE 가 정상 산출**이고 성과 주장 금지(`session_20260908_s05_lifecycle_experiment_harness.md:121-122`). maker 체결을 리플레이가 재생 못 하면(§3 MISSING) **그 사실을 판정에 명시**하고 대안 경로를 먼저 판정한다.
2. **패밀리/트리거별 선언** — 경로 차이는 `weapons/<id>/blueprint.py` 의 `execution_preference` 선언 + `confirmed_beyond_band` 로만 갈리고, 전역 플래그·strategy_id 분기 0 (테스트: 서로 다른 ID·같은 트리거 입력 → 같은 결과, 기존 `T/entry/test_execution_policy.py:103` 확장).
3. **비용 대칭 반례** — (a) maker 절감 < 대기 손실 → taker 선택 (b) 스프레드 넓고 TTL 충분 → passive (c) 수수료 delta 0 인 요율에서 passive 가 선택되지 않음 — 3건 모두 단위 테스트.
4. **부분체결·TTL 반례 보존** — `T/app/test_passive_entry_lifecycle.py` 23건 전부 GREEN(특히 `:278` 세대 STOP, `:423` 가중평균+양 수수료, `:517` kill 후 잔여), 보호 무장 지연 0.
5. **정직성 잠금** — 새 정책이 쓰는 상수(체결확률·역선택·대기비용)는 **발명값이면 그 자리에서 상수임을 선언**하고 근거·실측 계획을 코드 주석·세션결과에 남긴다(§3 의 MISSING 3종이 조용히 "모델"로 승격되면 S12 는 없는 알파를 만든다).

**미확인(추정 금지 항목):** HEAD·회귀 결과 · 무기별 `max_wait_seconds` 실수치(L2 900s 외) · `worst_markout_bps` 실데이터 분포 · aggTrades `a` 연속성 라이브 증명(`01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md:98`).

END_OF_S12_PREMAP

## 2026-09-10 — 공통 MODEL 측정 반영과 재생 입력 조사

위 PREMAP은 착수 전 코드 지도다. 현재 `execute/passive_measurement.py`·
`infra/passive_measurement_store.py`·`app/passive_tape.py`·`app/entry_execution.py`에 독립
비용 측정 생산→raw revision→지식 시점 cohort→총비용 선택이 배선됐다. 전량 체결 뒤 고정
deadline까지 markout을 수집하고, 첫 실제 완료 book 수신이 늦어도 tape coverage를 그 시각으로
부풀리지 않는다. 승인 수량으로 경로를 비교하고 전체 risk를 재평가한다. 비용 bps 분모는 최초
mid이며, MODEL 결과를 수익/edge 학습에 쓰지 않는다. 검증은 같은 날짜 S12 세션 §13에 기록한다.

**검수 반영:** 완료된 측정만 뽑으면 7전량체결+7평가불가가 p=1로 바뀐다(실제 red 재현).
동일 조건의 알려진 성숙 후보 전체를 조회하고, 미측정 후보를 함께 전달하는 계약으로 교체했다.
수량·수신·COMMIT 가시성·평가 지평·단위 혼합도 교정했다. 미측정 값을 0으로 채우거나 임의
기간을 지워 유리한 cohort를 선택하지 않는다. 현행 all-history 정책에서 영구 결측이 비교를
미측정으로 남기는 한계는 별도 통계 정책 설계의 입력이다.

**재생 조사 범위:** `replay/{dataset,loader,transport,universe,driver,experiment}.py`,
`observe/{models,sources/binance_rest}.py`, `app/passive_tape.py`, 기존 소유 plan·세션 결과.
`dataset.py:163` archive 목록에는 aggTrades가 등록되지 않았고 `loader.py:44`는 bookTicker를
의도적으로 미적재한다. `transport.py:453`의 depth는 모델 주입 시에만 서빙된다.
`driver.py:968` 레인 매핑에는 passive tape가 없고 `_deadline_coordinates`는 시나리오·인텐트·
쿨오프 만료만 소유한다. 반면 universe의 단일 시계·공유 runtime과 기존 experiment A/B는
재사용 가능하다. 새 독립 주문 엔진이나 봉으로 만든 가짜 tape를 추가할 이유는 없다.

**공식 출처 확인(09-10, agent-reach Jina + web):**

- [Binance 공개 아카이브](https://github.com/binance/binance-public-data#futures)는 USD-M
  aggTrades의 7열(ID, 가격, 수량, first/last ID, 밀리초 시각, maker 방향)과 checksum을 설명한다.
  아카이브 발행/수정 시각은 당시 네트워크 수신 시각의 증거가 아니다. 로컬 파일을 재생할 때
  event-time 가정과 실제 capture receipt를 구분해야 한다.
- [현행 시장 데이터 API](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)
  aggTrades는 fromId/startTime/endTime inclusive, 최대1000행, 조회 범위48시간을 명시한다.
  기존24시간 복구 상한은 로컬의 더 좁은 모델 계약이며 자동 완화하지 않았다.
- 같은 공식 문서는 aggTrades의 전체 q에 RPI 체결이 포함되며 `nq`를 RPI 제외 수량으로
  설명하고, 일반 depth에는 RPI 주문이 보이지 않는다고 명시한다. 현재 `PublicAggregateTrade`
  및 parser는 q 단일 계약이다. **후속 검증 필요:** nq와 archive 열의 실제 가용성, 0 nq 및
  미제공 처리, raw 보존/모델 버전/소비자 호환. 문서 예시 자체는 nq>q로 모순돼 있으므로 예시
  수치를 정상 fixture로 복사하지 않는다. 이 차이를 무시한 실제체결·수익 우위 주장은 불가하다.

공개 일별 객체 `BNBUSDT-aggTrades-2020-02-10.zip`을 OS TEMP에 한정해 확인했다(420,221 bytes,
SHA256 `565ff2968098d49202737de493cebd86327c64de6b71e8f307ab725a0fec64a7`, 공식 CHECKSUM 일치).
헤더 없는 7열 29,604행, aggregate ID 1~29,604 연속, 시각 역행·비양수 가격/수량 0,
maker 방향 true/false를 실제 파싱으로 검증했다. 이 2020년 객체는 현재 nq 가용성을 증명하지 않는다.
새 runtime 수집이나 실제 재생은 실행하지 않았다. 다음 구현은 기존 로더·transport의 입력 계약 → captured book과
시계/coverage 결속 → 현재 driver의 passive 레인/만료 → 기존 paired A/B 순서다. 수신 latency가
없는 archive를 실제 지식시점 데이터로 포장하거나 모델북으로 actual-depth 등급을 채우지 않는다.

## 2026-09-11 — 실제 재생 배선과 입력 한계 확인

공식 [USD-M 시장 데이터 문서](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)의
`nq` 정의와 [공개 데이터 저장소](https://github.com/binance/binance-public-data)의 futures 7열을 다시 확인했다.
q 원문과 RPI 제외 nq를 분리하고, 0인 nq도 aggregate ID 연속성에는 남긴다. nq가 없는 자료는
기존 total-q 모델 가정이다. 새로운 모델 버전과 역사 v1 계산을 구분하며 미측정을 실제 0으로 바꾸지 않는다.

원장을 mode=ro로 열어 현재 committed 측정 기록 10건·revision143건을 별도 SQLite snapshot으로
보존했다. `session_20260911_algorithm_continuation_bundle/passive_measurements_snapshot.json`에
export 시각·SHA256·조회 범위를 기록했다. 당시 revision 집합을 과거에 봉인한 자료는 아니며,
저장 book은 raw HTTP 응답 전체가 아닌 실제 호가 레벨 projection이다. 원래 receipt·source_frame_id를
보존하되, 저장하지 않은 거래소 event timestamp는 추정하지 않는다.

실제 zip→loader→transport→REST parser→collector→entry pipeline 통합 중 `aggTrades []`가
공통 `_decode`에서 MISSING으로 거절되는 반례를 발견했다. 기존 collector 테스트의 fake source는
빈 tuple을 직접 반환해 이 경로를 통과하지 않았다. 정상 200 빈 배열에 한정해 tail로 처리하고,
빈 본문·잘못된 JSON/형태·HTTP 실패는 계속 거절한다. 부분체결의 즉시 보호까지 통합 검증한다.

입력의 추가 한계: 기존 ETH 08-29~09-04 manifest에도 2026-09 월별 fundingRate가 MISSING이다.
실제 보존 호가의 09-09 창을 재생하려면 아직 미발행인 월 아카이브 대신, 기존 공개 funding history의
출처·coverage·시점 가정이 명시된 별도 입력 계약이 필요하다. 필수 데이터 가드를 풀거나 REST 자료를
공표된 월 아카이브로 위장하지 않는다.
## 2026-09-11 후속 반증·실제 입력 검증

공식 ETH 09-09 aggTrades 1,089,588행의 7열에는 nq가 없었다. production loader/parser와
원 checksum을 대조했다. 120초 실제 결정 구간 1,100행 및 원 호가 2개를 1회/24회로 분할한
MODEL 측정 상태는 같았다. maker 0/0.714 ETH이며 잔량 taker 기준값이 남았다. 무체결을
maker 성과로 해석하지 않는다. 해당 capture는 HTTP 원문이 아닌 원장 decoded levels이고
event clock은 없어 top-of-book EXACT가 아니다. 상세 원자료·해시는
[continuation bundle](../../pipeline/results/session_20260911_algorithm_continuation_bundle/README.md).

Heisenberg REFUTE에서 큐의 nq 소비와 별개로 측정 보존 상한이 q를 사용한 미세 경계 결함을
발견했다(H1·S2). `passive_measurement.advance_passive_measurement`의 v1 변환 이후 상한도
`queue_quantity`로 맞췄다. 롱/숏·재시작/분할 4개 반례 red→green, 관련137개 통과. 새 nq
등급이 과거 q-only 원장 산식을 바꾸지 않도록 기존 버전·optional codec 규율을 유지했다.

9월 monthly funding ZIP의 미발행은 MISSING으로 보존한다. 실제 기존 public funding-history
응답의 파일 hash·body hash·원 receipt·typed facts를 묶은 별도 첨부만 해당 구간을 보완한다.
archive와 겹친 정산시각 집합·rate/mark 충돌은 거부하며, 검증된 first/last 범위 밖을 coverage로
주장하지 않는다. 역사 공개 지연은 event-time 가정이며 원 receipt를 과거로 고치지 않는다.

## 2026-09-11 S12 등록 분모의 원자성 — 실제 반례와 보완

기존 known-root cohort는 미측정을 보존했지만, effect prepare 후 별도 DB의 root open이 실패하면
대상 자체를 볼 수 없었다. 실제 TEMP pipeline에서 성공7개+실패한 birth1개가 성공7개 통계로 소비됐다.
승인 원장의 common candidate 등록을 같은 transaction에 묶고 원래 spec·시각을 보존하는 보완을 채택했다.
생산자 `app/entry_service.py:263,440`→`infra/effect_store.py:_ensure_passive_measurement_enrollment`→
`app/entry_execution.py:2651`의 원 spec 전달→`passive_measurement_expectations` 및
`infra/passive_measurement_store.py:531 sample_cohort` 대조가 기존 비용 reader로 연결된다.

독립 검수에서 추가 발견한 context A 승인/spec B 누락, 미래 birth의 과거 검열, 동등한 KST/UTC 원본의
거짓 충돌은 각각 binding 검증·확인된 future 제외·기존 strict codec 공유로 보완했다. legacy는 기존
ENTRY/context token/물리 시각/승인 symbol·side·q를 대조하고 불명 원본은 발명하지 않는다.
자동 부속 DB 재처리 및 all-history 결측 정책 변경은 이 보완 범위가 아니다.

QA 신규29개, 독립 quant 원 반례/추가12개/원장 mutation3개 그룹, safety4개 실제 장애 경로 및82개
회귀로 확인했다(서로 겹치는 기능검증이며 합산 금지). 실제 maker0.4→0.7 체결·STOP0.7·수수료·
kill/expiry·잔여 정산·중복0을 확인했다. 전체 엔진 회귀는 별도 진행 중이다.
[상세 결과·소스·원 출력](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md).

입력 조사에서는 core5의 연속40일 준비+완전 KST7일 실호가/실tape 충분성을 입증하지 못했다.
기존 ETH 하루1,089,588행·호가 receipt2개와 과거 MODEL tail의 maker0·INCONCLUSIVE는 유지한다.
자료 부족을 성공 표본 이식이나 반복 ID 생성으로 메우지 않는다.


최종 통합 증거 추가: **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 소비자 socket 최초 실패·단독 재검사·전체 재검사를 모두 보존한다. [최종 결과](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md).


### 2026-09-11 core5 고정 입력과 증거 수준

익명 공식CHECKSUM270회에서09-09 공통공급/09-10 미공급을 확인해 결과와 무관하게 창을 선택했다. 신규2293개 다운로드는공표SHA, 기존882개 고유입력은보존manifest/SHA를 대조했다. 최종3175PRESENT archive(343259927bytes), 9월funding5MISSING+별도원history2500행, 봉1127520행·tape22852554행을 canonical parser로 검증했다. 연속L2는 없으며 개별120초 보존root10개/호가13개를 일주일호가로 승격하지 않는다. [실증·한계](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md). 공식 파일/체크섬 규약: [Binance public data](https://github.com/binance/binance-public-data).
