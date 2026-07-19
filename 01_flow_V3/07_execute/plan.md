---
type: implementation-plan
status: active
updated: 2026-07-16
component: 07_execute
code_target: 00_auto_trade/src/auto_trade/execute/
---

# 07_execute 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/execute/
  __init__.py
  models.py          ApprovedOrder, OrderEvent, FillDelta, execution states
  digest.py          canonical payload and event identities
  approval.py        pre-submit validation and one-use consume protocol
  ledger.py          durable CAS effect/order ledger
  projector.py       idempotent fill/position/reservation projection
  reconcile.py       UNKNOWN/open/cancel/fill convergence
  protection.py      open_qty == protected_qty invariant
  filters.py         venue tick/step/min-notional reduction-only normalization
  shadow.py          deterministic public-data simulator
  queue_model.py     conservative passive queue estimator
  impact.py          depth-walk/latency/adverse-selection cost model
  ports.py           adapter/store/clock/market-event protocols
  (binance_virtual.py = 구조확정 4로 삭제 처분 — 외부 주문 어댑터 0, 유일 executor=shadow)
  service.py         sole submit/cancel/reconcile application service
```

## 2. TDD 구현 순서

### X1 models/digest

- full state enum including UNKNOWN/CANCELED/EXPIRED.
- immutable ApprovedOrder algebra and canonical digest.
- approval/risk/intent/reservation identity consistency.
- rounded quantity/notional/risk cannot exceed approval.
- malformed/nonfinite/side-inconsistent inputs reject.

### X2 in-memory one-use core

- approval READY->SUBMITTING CAS.
- exact payload, TTL, kill epoch, portfolio/bracket/reservation version recheck.
- concurrent 2 consumers: one success, one deterministic existing outcome.
- same key/different payload conflict.

### X3 durable effect ledger

- SQLite transaction schema with unique approval/client ids and state_version.
- process restart same-key replay.
- crash injection at before-CAS/after-CAS/after-adapter/after-event points.
- reservation consumed/released/unknown state atomically linked.

### X4 order lifecycle/reconcile

- explicit reject vs transport ambiguity mapping.
- user stream + order query + trade query convergence.
- bounded polling/backoff/jitter without blind resubmit.
- cancel/replace/fill race and terminal proof.
- unresolved UNKNOWN age/risk supervisor signal.

### X5 partial fill/projector/protection

- cumulative delta and duplicate/out-of-order event tests.
- position, fee, realized PnL, reservation consumption exactly once.
- partial/late fill마다 protective qty rearm.
- protection debt가 있으면 same-symbol risk increase deny.

### X6 shadow aggressive fill

- L2 depth walk, partial remainder, spread/fee/latency/impact.
- stale/crossed/gapped sequence fail-closed.
- fixed seed/event stream deterministic.
- implementation shortfall and arrival book evidence.

### X7 shadow passive fill

- back-of-queue initial position.
- actual trade-through volume and conservative cancellation credit.
- partial fill, timeout, cancel/fill race.
- post-fill markout/adverse selection evidence.
- front/back interval telemetry, conservative result used for scoring.

### X8 (폐기 — 구조확정 4, 2026-07-17)

- ~~Binance virtual(testnet) adapter~~ → **삭제 처분**. venue = paper 섀도우 @ mainnet 데이터 단일, 외부 주문 어댑터 0(테스트넷 호가창 얇아 검증 무효 — 대표님 기판정 재확정). testnet API 키 .env 삭제 완료.
- 대체: X6/X7/X4b shadow가 mainnet 공개 데이터로 주문 lifecycle(ack·partial·cancel·UNKNOWN)까지 시뮬 — X10 crash/fault injection이 reconcile 검증 커버.
- 유지 불변식: mainnet 실발주 차단 = 주문/서명 코드 부재 + arch test(S2-9 import 금지).

### X9 integration

- 05 EntryIntent -> 06 RiskApproval -> 07 ApprovedOrder.
- 08 new/add/protection/reduce action matrix all route through 06/07.
- 10 durable store, supervisor, startup reconciliation.
- broker Protocol 밖 mode branching 제거.

### X10 stress/property

- concurrent submit/cancel/reconcile interleavings.
- partial fill sequences and duplicate event fuzzing.
- restart parity across every nonterminal state.
- endpoint/safety/secret logging scan.

## 3. 기존 파일 수정·삭제 계획

1. `trade/execute/base.py`: V3 consumer를 새 typed event/model로 이동 후 legacy model 제거.
2. `trade/execute/paper_broker.py`: accounting 로직만 projector로 추출하고 immediate-fill broker 삭제.
3. `trade/execute/binance_virtual.py`: **전체 삭제 처분**(구조확정 4 — V3 이식 0); sizing,
   position mutation, native protection side effect를 common services로 이동.
4. `trade/execute/risk_submit.py`: boolean check-then-submit 삭제, V3 ExecutionService만 사용.
5. `trade/entry/executor.py`: raw `broker.submit_order`와 execution-side sizing 삭제.
6. `trade/execute/pending_maker_*`, `maker_order_registry.py`, `leg2_placement.py`: effect ledger와
   reconcile service로 흡수 후 삭제.
7. `trade/execute/cost_model.py`, `slippage_model.py`: state/size conditioned shadow cost model로 교체.
8. `config/settings.py`: broker correctness/mode rollback env를 제거하고 shadow calibration 숫자를 typed config로
   통합. `.env` 값 자체는 대표님 승인 없이 변경하지 않는다.
9. legacy tests는 cutover 전 defect characterization으로 유지하고 V3 tests가 대체 계약을 고정한 뒤 삭제한다.

삭제 조건: 모든 production caller graph가 새 service에만 도달하고, durable state migration/replay parity,
open order/position reconcile, safety scan, 대표님 cutover 승인이 확인된 뒤다. env OFF rollback은 만들지 않는다.

## 4. 상태

- [x] legacy 실행 경로 1차 감사
- [x] 공식 timeout/query/user-event 조사
- [x] shadow fill/queue/adverse-selection 조사
- [x] X1 models/digest
- [x] X2 in-memory one-use core
- [~] X3 durable effect ledger (reservation+approval+outbox 원자 prepare, approval/client-id CAS,
  restart/concurrency, owner fencing 완료; submit 결과 event/UNKNOWN/terminal reconcile 잔여)
- [~] X4 lifecycle/reconcile (UNKNOWN 분리, legal transition, cancel/reject 뒤 late-fill 수렴,
  durable projection 구현; 실제 adapter query loop 잔여)
- [~] X5 partial/protection (누적 fill·보호 debt 단조 reducer와 SQLite restart 복원 구현;
  position aggregate/native protection rearm adapter 잔여)
- [x] X4b 보호 stop/TP 트리거 시뮬 (07-17 슬라이스12 33f23f3 — working_type 계약·TP=trigger clamp·
  보호 credit 주문별 원장화·protection_lost. §X4b 헤더·세션결과 참조)
- [x] X5b/X5c/X5b-b 보호주문 경로 substrate+관리 prepare 레인 (07-17 슬라이스4·5 — §X5b 헤더 참조)
- [x] X6 aggressive shadow (public-book depth walk, size-dependent partial fill, taker fee,
  latency adverse move pure simulator; network effect 0)
- [x] X7 passive shadow (07-18 슬라이스26 — queue_model.py: back-of-queue·strict 초과·worst-adverse markout·as_of terminal·gap fail-closed·front/back telemetry. X9 배선 차단항 3건=markout↔X6 부호 단일화·book watermark 가드·maker fee flow-through. 결과=session_20260718_stage2_slice26)
- [-] X8 testnet adapter (폐기 — 구조확정 4)
- [x] X9 integration (2026-07-18 슬라이스37 — app composition과 durable shadow effect path)
- [x] X10 stress/property (2026-07-18 슬라이스40 — crash/fault-injection integration suite)
- [ ] legacy migration/delete

## 5. 검증 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/execute
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/entry tests/auto_trade/risk tests/auto_trade/execute
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/risk
rg -n 'fapi\.binance\.com|api\.binance\.com|MAINNET|LIVE|REAL|PROD' \
  00_auto_trade/src/auto_trade/execute
```

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소.**
> ✅ 확인된 강점: mainnet 실주문 누수 **미발견** — `EffectEndpoint.__post_init__`(`infra/endpoints.py:32-33`)이 demo-fapi 아니면 서명 전 RuntimeError, RuntimeMode에 live 없음(`config.py:26-29`). 공개 GET만 mainnet(정책 허용).

- [ ] **S2 보호주문 구성 불가 (첫 체결이 런타임 벽돌)** (`execute/models.py:233,274,307`) — `PROTECT`/`REDUCE`를 ValueError 거부 + `reduce_only=False` 하드코딩 → `reduce_only=True` 구성불가, `ProtectionEvent` 생산자 0. 청산버퍼 보증이 **미배치 stop 전제** + `protection_debt=cumulative_filled`로 첫 체결 후 모든 진입 영구거부(`risk/engine.py:83`). → 보호/축소 주문 경로 + `ProtectionEvent` 생산자 구현. (safety S2-1) ★최우선
- [ ] **S1 단일경로 미강제** (`execute/models.py:222-241`, `infra/effect_store.py:122-129`) — `build_approved_order`가 intent↔approval identity만 검사, kill/heat/liquidation 재평가 없음. `prepare`가 kill 재검사 없음 → 위조 `RiskApproval`로 risk 게이트 우회 가능. → prepare/build_approved_order를 risk 발급토큰 없이 호출불가 + store가 approval digest/policy 재검증 + claim 없는 outbox drain 금지. (그록 S1 + safety)
- [ ] **S2 venue 수량 필터 부재 (raw qty 제출)** (`execute/models.py:250-251` 설계됨·미배선, `app/entry_service.py:104`) — step/tick/minQty/minNotional 전무, `payload_digest`가 미양자화 qty 검증(제출자가 양자화 불가). → venue filter model + 양자화 후 digest 재계산. (safety S2-2)
- [ ] **S2 예외 메시지 substring 제어흐름** (`app/entry_service.py:108-110`) — "risk cap exceeded" 문자열 매칭으로 분기, 메시지 rename시 조용히 깨짐. → typed exception. (safety S2-4)
- [ ] **S2 latent — portfolio-version 변경시 raise (liveness trap)** (`risk/engine.py:212-214`→`entry_service.py:109`→`loops.py:71-74`) — 같은 intent 새 version → 같은 client_order_id → ApprovalConflict 영구 재raise, leg 영구 멈춤. → version-독립 재시도 경로. (safety S2-7)

**codex 4번째 채널 추가 (2026-07-16, lead 재대조 — 상세 = `pipeline/results/session_20260716_codex_4th_channel_review.md`):**
- [ ] **S0 kill claim TOCTOU** (`infra/effect_store.py:324-390`, `execute/approval.py:105-120`) — claim이 최신 kill/portfolio를 원자 재확인 안 하고 이전 `ApprovalContext`만 검사. **R2 kill 생산자 추가해도 이 race 잔존.** → claim 트랜잭션이 durable 최신 kill/portfolio/bracket/health 직접 읽고 CAS. (codex S0, PLAUSIBLE) ★배선 전 필수
- [ ] **S1 outbox/reservation dead-end** (`infra/effect_store.py:60-115,356-390`) — reservation `expires_at` DB 미저장 + 상태 갱신 producer 부재. crash 후 outbox `CLAIMED` 고정, RESERVED가 group/portfolio/cluster/margin cap 영구 소비. → 완전 상태전이 + crash recovery. (codex S1)
- [ ] **S1 float dust 보호부채 영구 양수** (`execute/lifecycle.py:213-215`, `risk/engine.py:83-84`) — fill 0.30000…4 − protected 0.3 = 5.5e-17, exact `>0` 비교 → 완전 보호돼도 진입 영구차단. → venue step 정규화 후 비교(safety S2-1 정밀 확장). (codex S1)
- [ ] **S1 동시 watcher 다른 order identity** (`entry/watcher.py:203-219`, `entry/idempotency.py:57-77`) — 같은 `ARMED` runtime을 frame A/B 동시평가 → 같은 intent_id·다른 payload_digest → 다른 reservation/client-order (dup guard 완전일치만 거부). → `(scenario_id,leg_id)` revision CAS 단일 트랜잭션. (codex S1, safety S1-2 동시성 확장)
- [ ] **S1 intent 후 invalidation 소실 / cancel·partial 경합** (`entry/watcher.py:144-165`, `entry/lifecycle.py:109-157`) — 준비된 주문이 무효화 후 진행 가능 / `CANCEL_PENDING+PARTIAL_FILL` 후 정상 cancel ACK가 illegal transition 예외. → 상태전이 완결. (codex S1)
- [ ] **S1 critical tick 예외 supervisor 미전달** (`app/loops.py:64-85`, `app/supervisor.py:150-196`) — loop가 예외 문자열 삼킴, supervisor는 worker 종료만 감지 → restart budget/GIVEN_UP 영구 미작동. → critical 예외 전파. (codex S1)

## 3-part 설계 반영 (2026-07-17 — 기존구현 검토+보완+설계, lead 실코드 재검증)

> 핵심 판정: `ApprovedOrder` dataclass·lifecycle reducer(단조·late-fill 수렴)=**유지**. 재설계 대상 = **보호경로 전체**(관리승인 모델+보호빌더+STOP OrderKind+ProtectionEvent 생산자). `SqliteApprovalLedger`(approval.py:123)=effect_store와 2중 durable ledger → **흡수·폐기**(이원화 §7-8③). ★신규 latent(S2): claim `_denial_reason:108`을 보호주문이 재사용하면 **kill 시점 보호탈출 차단 = 구조확정 2 위반** → X5c.

### X5b 보호주문 경로 (R3 근본 — 구조확정 2 보호경로) — ✅ substrate 구현·검수 2026-07-17 (Stage2 슬라이스4, 증거 = `pipeline/results/session_20260717_stage2_slice4_protection_path.md`)

> codex 구현 + 3렌즈 1R + grok 2R — S0=0·debt exact 0(same-float `.hex()` 대조)·진입 digest byte-보존. **배선 잔여(별도 슬라이스 — 필수)**: ①**X5b-b 관리 prepare 레인**(prepare 미-action-aware → 보호가 진입 cap에 DENIED 가능 + reservation_id 충돌로 SL+TP 브래킷/재arm 불가 — 3채널 공통, 배선 시 S1) ②데드맨 + terminal 잔여 fill 보호(PARTIAL→CANCELED 갭) ③protection_lost producer(취소된 stop이 보호로 위장) ④adapter 계약(reduce_only 존중·Binance closePosition=qty 미지정·planned-projection 전달) ⑤**⚠️TIGHTEN 경로는 현 빌더 재사용 금지** — 방향 가드 피벗이 avg_fill이라 이익측 트레일/본절 stop 과차단(초기 arm 전용). PROTECT-초기 vs TIGHTEN 분리 또는 mark+no-retreat 피벗(grok 2R).

- [ ] `OrderKind` 확장: STOP_MARKET / TAKE_PROFIT_MARKET (reduce_only, closePosition=true).
- [ ] `ManagementApproval` 모델 신설(08 발원: position_id·side·reduce_qty·new_stop) — `RiskApproval`은 진입 전용(approved_entry_price·intent 매칭)이라 분리. 06은 증가만 게이트.
- [ ] `build_protective_order`/`build_reduce_order`(reduce_only=True) 신설 — 진입빌더(models.py:233 거부)와 분리.
- [ ] **ProtectionEvent 생산자**: 진입 FILLED/PARTIAL 이벤트 → 07이 `closePosition=true` STOP_MARKET 배치 → ack 시 `ProtectionEvent(protected_quantity = projection.cumulative_filled_quantity)` emit — **같은 float 복사 → debt exact 0 → float dust 원천소멸**(별도 정규화 최소화).
- [ ] 데드맨 타이머: protection_debt>0가 T 초과 지속 → PROTECTIVE_ONLY/flatten 에스컬레이션(신규진입 차단만으론 이미 열린 미보호 포지션 못 지킴). supervisor(I7) 배선.
- [ ] 테스트: 첫 체결→보호배치→debt==0→후속 진입 허용(현 영구deny 반증) / partial 재arm / T초과 에스컬레이션.

### X5c 보호 outbox 별도 레인 (구조확정 2 "kill 불차단")

- [ ] claim action-aware: `action∈{PROTECT,REDUCE}`는 kill/portfolio/bracket/health/version denial **전부 스킵**(`_denial_reason` 진입전용화). 
- [ ] 테스트: kill trip 중 PROTECT claim → 통과 / 진입 claim → DENIED / 리스크감소 06 미경유.

### X2b venue filter 양자화 (S2 — build 이전)

- [ ] filters(step/tick/minQty/minNotional): 순서 = approval.quantity → quantize → notional/risk 재검(models.py:245-251) → digest. `entry_service.py:104` raw 제출 제거.
- [ ] `protection_debt` 비교도 step 기준 tol(보완 — X5b same-float로 대부분 소멸).

### X4b 보호stop/TP 체결 시뮬 (★부트스트랩 순환 차단)

> **X5b-b 검수 이관 필수 계약(2026-07-17 슬라이스5, 양 렌즈 S2 latent)**: ①`prepare_management`가 만드는 보호주문 자체 projection은 **protection_debt 합산에서 제외**(action 구분 없이 전체 합산하면 STOP fill 기록 시 debt 날조→진입 차단) ②adapter는 reduce_only 존중·Binance closePosition=quantity 미지정 ③protection_lost producer(취소 stop이 보호로 위장하는 monotonic 마스킹 해소) ④브래킷 레그별 distinct management_approval_id(08 producer 계약) ⑤I3b reaper는 NULL reservation approval NULL-guard.

- [ ] shadow가 진입만 체움 → **stop/TP 트리거 해소 없이는 청산 net-R 부재 → 셀별 n_eff 졸업 불가 = 구조확정 3 부트스트랩 순환.** public trade/book으로 stop/TP 트리거 결정론 시뮬 신설.
- [ ] X7(passive/maker fill)은 아키타입 LIMIT 진입(impulse shallow limit·breakout retest)의 부트스트랩 전제 — 명시 승격.
- [ ] 테스트: 진입→stop→net-R 음수 / TP→양수, seed 결정론.

### 동시성 (codex S1 잔여 착지)

- [ ] `(scenario_id, leg_id)` UNIQUE + revision CAS(effect_store) — 동시 frame이 다른 payload_digest 생성 못 하게. ApprovedOrder가 3키 보유(models.py:119-121) 확인.

### §3 처분 추가
- `execute/approval.py` `SqliteApprovalLedger` → effect_store로 흡수 후 폐기(2중 durable ledger 이원화 제거). `_denial_reason`은 I3c durable 대체+X5c action-aware로 재설계.

### 미확인
- entry_service.py:109 substring 분기가 실제 도달하는지(prepare cap 메시지 대조 미완 — I3d typed로 교체 시 무관).
- ~~demo-fapi closePosition 스펙~~ → 무관(구조확정 4 — 보호주문은 shadow가 mainnet 데이터로 트리거 시뮬, X4b). Binance mainnet closePosition 의미론은 공개 문서로 확인(cutover 먼 미래 대비 참고만).

## X-ACC 섀도우 계좌 원장 판정 (2026-07-17 lead — reducer 선행 계약, codex 0-A STOP 해소)

> 근거: PortfolioRiskSnapshot reducer(00 Task 4.9)가 요구하는 equity/available_balance/daily_pnl의 권위 원천이 V3에 부재(codex 확인 — 전 생산 코드에 생산자 0, 테스트 fixture뿐). 구조확정 4의 페이퍼 섀도우 계좌 = 이 원장. PLAN §3 Phase 2 "position/accounting projection 잔여"의 착지.

1. **equity 권위 = 신설 durable shadow account ledger**(effect store와 같은 DB — claim/projection과 원자 정합). 초기 시드 = config 다이얼(env 튜닝 수치). 갱신 = 체결 이벤트(fill) 기반 realized PnL·수수료 회계. V2 `trade/execute/paper_broker.py` 회계(롱/숏·수수료) = 참조 소스(이식하되 V3 계약 재작성).
2. **daily_pnl = realized + unrealized + fees + funding, UTC 일자 리셋**(가장 넓은 정의 = 보수/fail-closed 방향 — kill daily_loss 의미론과 동일 경계). funding은 페이퍼 시뮬 배선 전까지 0 허용(누락이 아니라 미발생 — 명시).
3. **positions/mark/stop 원천**: positions = execution projections fold(entry fill − reduce/protect fill, action 구분 — X4b 계약과 동일 필터), mark = 01 observe 스냅샷 주입, stop = 보호주문 projection.
4. **equity peak = 원장 durable 보존** + implausibility 가드(V2 live_dd P3-⑤ 교훈: 시드 리셋 대비 sanity 상한, 허위 dd-kill 방지).
5. 부수 봉합: effect_outbox에 action 컬럼(claimed_at 패턴 migration) — debt reader·freq 카운트·positions fold가 전부 이 구분을 요구(3소비자 합류 — 이제 신설 정당). reservation 저장 스키마의 모델 필드 보존은 I3b 소관 유지(이번엔 reducer가 필요한 최소만).

### X-ACC 검수 보완 판정 (2026-07-17 lead — 2렌즈 S0=0·회계 손계산 일치·crash 원자성 pass. 보완 6건)
1. **[S1] stop 관통 시 reducer 붕괴 금지**: mark가 활성 stop을 관통한 포지션은 fold에서 stop=None 강등(보호 상실 사실 표현 — debt로 잡힘, fail-closed) — 스냅샷 생산은 계속(관리·kill이 눈을 잃으면 안 됨).
2. **[S1·양 렌즈 합치] protection_debt = 현재 open 수량 기준 재정의**: 청산/축소된 포지션이 phantom debt로 신규 진입 영구 브릭하는 경로 제거 — reducer와 effect_store 헬퍼 동일 식 유지(이원화 금지).
3. **[S2] `_shadow_peak_sanity_max` 실배선**(현재 저장만 — 죽은 설정) + peak 가드 트레이드오프(재시작 대DD 소거 가능)는 V2 P3-⑤ 판정 계승 수용: kill 영속이 backstop, 사유 기록 유지.
4. **[S2] utc_day 미초기화 후 일자 경과 시 daily baseline 영구 거부 경로 보완**(첫 관측에서 초기화).
5. **[S0-uncertain lock] 원장·shadow_account_fills = live-only**: replay/학습 재사용 금지(재사용 시 observed_at≤watermark 필터 선행 필수) — 코드 주석+이 문서 lock.
6. **[S2] `PortfolioSnapshotPort.current` = checkpoint-on-read**(durable mutation+단조 watermark) docstring 명시 — 단일 소비자·단조 호출 전제.
defer: PROTECT-after-partial 수량 계약(08 TIGHTEN/배선 슬라이스 — plan_protection 잔여수량 기준 확장) · scenario_id 에피소드 유일성 · 비원자 version read(배선 시 churn 관측).

### X4b 트리거 가격 기준 판정 (2026-07-17 lead — codex STOP 해소)
- **주문별 immutable `working_type ∈ {CONTRACT_PRICE, MARK_PRICE}` 계약 신설**(Binance USDT-M workingType 충실 — 구조확정 4 "실환경과 똑같이"). 기본 = `CONTRACT_PRICE`(Binance 기본값 동일·현 배선 데이터=trade/candle).
- `MARK_PRICE` 주문은 mark 스트림 시뮬 배선 전까지 **시뮬 거부(fail-closed)** — 조용히 contract로 대체 금지(silent substitution = 검증 오염). mark 배선 시 별도 슬라이스에서 지원.
- same-bar 모호성 = stop-first(보수) 확정. gap-through = through price 체결(보수) 확정.
- **(검수 확정 2026-07-17) TP 체결가 = trigger clamp**: 양 렌즈 수렴 — TP 갭/아웃라이어 프린트의 through 체결은 유리 편향(net-R 상향 → 졸업 게이트 낙관 오염). stop=through(불리=보수) 유지, **TP=trigger 고정**(windfall 선취 금지 — 실측에서 나타나면 보너스이지 시뮬이 미리 계상 금지). §X4b "gap-through=보수" 문구는 stop 한정으로 정정.
- **X9 배선 필수 계약(latent lock)**: ①ProtectivePositionSnapshot = durable positions fold와 동일 트랜잭션 유도(수량 이중 진실원 — 동시 reduce 시 청산 소실 방지) ②MARK_PRICE 실트리거는 mark 스트림 배선 슬라이스에서(첫 틱 REJECTED terminal 잔존 — 현 생산자 0이라 무해) ③부분보호(08 TIGHTEN) 도입 시 protected=max(active) 집계 재설계(sum 아님 — 과소집계 phantom debt 방지).
