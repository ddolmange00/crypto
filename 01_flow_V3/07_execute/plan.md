---
type: implementation-plan
status: active
updated: 2026-07-16
component: 07_execute
code_target: 00_auto_trade/src/auto_trade/execution/
---

# 07_execute 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/execution/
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
- [x] X3 durable effect ledger — 잔여로 적힌 submit event/UNKNOWN/terminal reconcile 착지 완료
  (`effect_store.py:3631 terminalize_unknown_orders`·`:818-864` settled sweep + 테스트, 실물감사 2026-08-01)
- [~] X4 lifecycle/reconcile — 상태기계·수렴 완료(테스트 6종); "실제 adapter query loop"는 구조확정 4(외부 adapter 0)로
  무의미해진 문구(`effect_store.py:3514` 주석 자인) — 문구 재정의 필요
- [x] X5 partial/protection — 잔여로 적힌 position aggregate·native rearm 착지 완료
  (`risk/portfolio_reducer.py:389,421`·`app/manage_execution.py:4514-4526` + 테스트, 실물감사 2026-08-01)
- [x] X4b 보호 stop/TP 트리거 시뮬 (07-17 슬라이스12 33f23f3 — working_type 계약·TP=trigger clamp·
  보호 credit 주문별 원장화·protection_lost. §X4b 헤더·세션결과 참조)
- [x] X5b/X5c/X5b-b 보호주문 경로 substrate+관리 prepare 레인 (07-17 슬라이스4·5 — §X5b 헤더 참조)
- [x] X6 aggressive shadow (public-book depth walk, size-dependent partial fill, taker fee,
  latency adverse move pure simulator; network effect 0)
- [x] X7 passive shadow (07-18 슬라이스26 — queue_model.py: back-of-queue·strict 초과·worst-adverse markout·as_of terminal·gap fail-closed·front/back telemetry. X9 배선 차단항 3건=markout↔X6 부호 단일화·book watermark 가드·maker fee flow-through. 결과=session_20260718_stage2_slice26)
- [-] X8 testnet adapter (폐기 — 구조확정 4)
- [x] X9 integration (2026-07-18 슬라이스37 — app composition과 durable shadow effect path)
- [x] X10 stress/property (2026-07-18 슬라이스40 — crash/fault-injection integration suite; property-based
  hypothesis 무작위 행렬은 미포함 — 문구 부연이 crash/fault로 한정하므로 유지, 2026-08-01 실물감사)
- [x] legacy migration/delete — V2 `5dbc104` purge, `trade/execute/**` .py 0건 (실물감사 2026-08-01)

## 5. 검증 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/execution
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/entry tests/auto_trade/risk tests/auto_trade/execution
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/execution 00_auto_trade/src/auto_trade/risk
rg -n 'fapi\.binance\.com|api\.binance\.com|MAINNET|LIVE|REAL|PROD' \
  00_auto_trade/src/auto_trade/execution
```

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소.**
> ✅ 확인된 강점: mainnet 실주문 누수 **미발견** — `EffectEndpoint.__post_init__`(`infra/endpoints.py:32-33`)이 demo-fapi 아니면 서명 전 RuntimeError, RuntimeMode에 live 없음(`config.py:26-29`). 공개 GET만 mainnet(정책 허용).

- [x] **S2 보호주문 구성 불가** — ✅해소(실물감사 2026-08-01): `models.py:250` reduce_only 필드화·`protection.py:40` 보호빌더·`:80` ProtectionEvent 생산자 + `test_protection.py:87` 첫체결→보호→진입허용 (safety S2-1)
- [x] **S1 단일경로 미강제** — ✅해소(실물감사 2026-08-01): claim이 durable 최신 kill/portfolio/bracket/health를 트랜잭션 내 재확인(`effect_store.py:2220 _durable_denial_reason`·`:5584-5629`) + `test_effect_store.py:1169-1427` (그록 S1 + safety)
- [x] **S2 venue 수량 필터 부재** — ✅해소(위치 이동, 실물감사 2026-08-01): 양자화가 06 사이징 소유(`risk/sizing.py:385-401`·`models.py:581-618 quantize_quantity` Decimal floor) + `test_venue_quantity_filter.py`·`test_venue_bracket.py` (safety S2-2)
- [x] **S2 예외 메시지 substring 제어흐름** — ✅해소(실물감사 2026-08-01): typed `except ReservationCapExceeded`(`entry_service.py:278`), `in str(exc)` 0건 (safety S2-4)
- [~] **S2 latent — portfolio-version 변경시 raise (liveness trap)** — 구조 잔존(version이 digest 포함+client_order_id는 version 비의존 = same-key/different-payload reject), 완화=intent TTL 만료 후 새 intent_id 재무장. **영구 정지 여부는 정적 판독 확정 불가 — 실측 probe 필요**(2026-08-01 실물감사 uncertain) (safety S2-7)

**codex 4번째 채널 추가 (2026-07-16, lead 재대조 — 상세 = `pipeline/results/session_20260716_codex_4th_channel_review.md`):**
- [x] **S0 kill claim TOCTOU** — ✅해소(실물감사 2026-08-01): claim 트랜잭션이 durable 최신 상태 재확인(`effect_store.py:2220,5584`) + `test_effect_store.py:1169 kill_trips_between_prepare_and_claim`·`test_entry_execution.py:906,1190` (codex S0)
- [x] **S1 outbox/reservation dead-end** — ✅해소(실물감사 2026-08-01): expires_at DB 영속(`effect_store.py:658-664`)·상태전이 producer(`:1391-1542`)·reaper(`:173,414`) + 테스트 (codex S1)
- [x] **S1 float dust 보호부채 영구 양수** — ✅해소(실물감사 2026-08-01): `math.isclose(abs_tol=1e-12)`(`effect_store.py:650`) + same-float 복사(`protection.py:80`) + `test_protection.py:166,501` (codex S1)
- [x] **S1 동시 watcher 다른 order identity** — ✅해소(실물감사 2026-08-01): revision CAS(`watcher.py:252-256` decision_id에 arming revision, `lifecycle.py:152-153` +1 전진) + `test_scenario_store.py:306,332` (codex S1)
- [x] **S1 intent 후 invalidation 소실 / cancel·partial 경합** — ✅해소(실물감사 2026-08-01): 전 비terminal 상태 invalidation 합법(`test_lifecycle.py:83,98`) + cancel/partial 경합 테스트(`execute/test_lifecycle.py:130`·`test_passive_fill.py:196-220`) (codex S1)
- [~] **S1 critical tick 예외 supervisor 미전달** — **잔존**(실물감사 2026-08-01 재확인): worker 사망 경로는 escalate 되나 `app/loops.py:71-78` tick 예외 삼킴 그대로, `_consecutive_failures` 소비자 0 → 00_app Task 4.8과 동일 건 (codex S1)

## 3-part 설계 반영 (2026-07-17 — 기존구현 검토+보완+설계, lead 실코드 재검증)

> 핵심 판정: `ApprovedOrder` dataclass·lifecycle reducer(단조·late-fill 수렴)=**유지**. 재설계 대상 = **보호경로 전체**(관리승인 모델+보호빌더+STOP OrderKind+ProtectionEvent 생산자). `SqliteApprovalLedger`(approval.py:123)=effect_store와 2중 durable ledger → **흡수·폐기**(이원화 §7-8③). ★신규 latent(S2): claim `_denial_reason:108`을 보호주문이 재사용하면 **kill 시점 보호탈출 차단 = 구조확정 2 위반** → X5c.

### X5b 보호주문 경로 (R3 근본 — 구조확정 2 보호경로) — ✅ substrate 구현·검수 2026-07-17 (Stage2 슬라이스4, 증거 = `pipeline/results/session_20260717_stage2_slice4_protection_path.md`)

> codex 구현 + 3렌즈 1R + grok 2R — S0=0·debt exact 0(same-float `.hex()` 대조)·진입 digest byte-보존. **배선 잔여(별도 슬라이스 — 필수)**: ①**X5b-b 관리 prepare 레인**(prepare 미-action-aware → 보호가 진입 cap에 DENIED 가능 + reservation_id 충돌로 SL+TP 브래킷/재arm 불가 — 3채널 공통, 배선 시 S1) ②데드맨 + terminal 잔여 fill 보호(PARTIAL→CANCELED 갭) ③protection_lost producer(취소된 stop이 보호로 위장) ④adapter 계약(reduce_only 존중·Binance closePosition=qty 미지정·planned-projection 전달) ⑤**⚠️TIGHTEN 경로는 현 빌더 재사용 금지** — 방향 가드 피벗이 avg_fill이라 이익측 트레일/본절 stop 과차단(초기 arm 전용). PROTECT-초기 vs TIGHTEN 분리 또는 mark+no-retreat 피벗(grok 2R).

- [x] `OrderKind` 확장: STOP_MARKET / TAKE_PROFIT_MARKET — `execute/models.py:30-31,139-140` + `test_protection.py:188,474` (실물감사 2026-08-01)
- [x] `ManagementApproval` 모델 신설 — `execute/models.py:164-209` + `test_protection.py:208,264` (실물감사 2026-08-01)
- [x] `build_protective_order`/`build_reduce_order` 신설 — `execute/protection.py:19,40` + `test_protection.py`(6 테스트) (실물감사 2026-08-01)
- [x] **ProtectionEvent 생산자** — `protection.py:53-90`(ack)·`:93-162`(lost)·`:172-196`(consumed) + `lifecycle.py:187-209` + `test_protection.py:87,116,501` (실물감사 2026-08-01)
- [x] 데드맨 타이머 — **정정(2026-08-01 lead 재검증, 감사 PARTIAL 반증)**: 시간 축은 recovery.py가 아니라 kill tick에 실재 — debt 지속 3 kill-tick 디바운스 후 durable kill trip(`app/ticks.py:109-128 _RECOVERY_ESCALATION_DEBOUNCE_TICKS` + `apply_recovery_kill`, 2026-07-21 kill-flap 수정에서 도입)
- [x] 테스트: 데드맨 포함 전부 실재 — `test_protection.py:87,116` + `test_kill_recovery_flap.py:77`(transient 무-trip)·`:94`(sustained debt → 디바운스 후 trip)

### X5c 보호 outbox 별도 레인 (구조확정 2 "kill 불차단")

- [x] claim action-aware: `action∈{PROTECT,REDUCE}` denial 전면 스킵 — `effect_store.py:5592,2029,2221` + `test_protection_claim.py`·`test_manage_reduce_claim.py` (실물감사 2026-08-01)
- [x] 테스트: kill 중 PROTECT 통과/진입 DENIED/리스크감소 06 미경유 — `test_manage_kill_exit.py`·`test_entry_execution.py:906,1190` (실물감사 2026-08-01)

### X2b venue filter 양자화 (S2 — build 이전)

- [x] filters 양자화 후 digest — 06 사이징 소유로 착지(`risk/sizing.py:394-401` → digest) (실물감사 2026-08-01)
- [x] `protection_debt` 비교 tol — 절대 tol 등가 채택(`effect_store.py:650 abs_tol=1e-12`, same-float 경로로 대부분 소멸 — 문서 자체 예고와 일치) (실물감사 2026-08-01)

### X4b 보호stop/TP 체결 시뮬 (★부트스트랩 순환 차단)

> **X5b-b 검수 이관 필수 계약(2026-07-17 슬라이스5, 양 렌즈 S2 latent)**: ①`prepare_management`가 만드는 보호주문 자체 projection은 **protection_debt 합산에서 제외**(action 구분 없이 전체 합산하면 STOP fill 기록 시 debt 날조→진입 차단) ②adapter는 reduce_only 존중·Binance closePosition=quantity 미지정 ③protection_lost producer(취소 stop이 보호로 위장하는 monotonic 마스킹 해소) ④브래킷 레그별 distinct management_approval_id(08 producer 계약) ⑤I3b reaper는 NULL reservation approval NULL-guard.

- [x] stop/TP 트리거 결정론 시뮬 신설 — `execute/shadow.py:425-520` + `test_protective_trigger.py`(16 테스트) (실물감사 2026-08-01)
- [x] X7 passive/maker fill 명시 승격 — `execute/queue_model.py` + `test_passive_fill.py` (실물감사 2026-08-01)
- [x] **X7 maker 프로덕션 배선 캠페인 (2026-08-05)**: A·B=`6fd5a1c0`, C1=`a368226b`, D=`9790e84f`, E-0~6=`bc841b3f`·`7ddfcbca`·`5a47566a`·`33b98f68`·`8a7666d3`, E-7 REFUTE 봉합=`bf19b080`. 04 선언→05 pure resolver→06 승인→07 claim/accept→active-only aggTrades collector→delta maker fill·generation STOP·partial reservation→terminal/taker fallback의 단일 logical plan 완결. **coverage conflict explicit resolution 후속도 08-05 완결**: read-only status/dry-run + immutable RECOVER/ABANDON request + raw aggregate reducer 재검증 + `recovering` 차단/STOP/terminal crash 수렴 + durable unknown-fill ack + pending cancel/supersede. 후속 수명주기 감사에서 취소 시각과 10초 tape poll 사이 양방향 경합을 발견해 `cancel_requested_at` 단일 cutoff로 봉합했다: cutoff 전 체결은 exact latch+coverage+tape bound를 증명할 때만 kill-epoch 후에도 역사 사실로 정산하고, cutoff 후 aggregate는 cursor 완결에만 쓰며 fill에는 포함하지 않는다. 자동 추정 복구 없음. PASSIVE_PREFERRED 무기 승격만 별도 후속. [E 증거](../../pipeline/results/session_20260805_maker_campaign_slice_e.md) · [conflict resolution 증거](../../pipeline/results/session_20260805_passive_conflict_resolution.md) · [수명주기/잔존 정리 증거](../../pipeline/results/session_20260805_scenario_lifecycle_truth_and_residue_cleanup.md) · [설계](MAKER_WIRING_DESIGN.md).
- [x] 테스트: 진입→stop→net-R 음수 / TP→양수, seed 결정론 — `test_shadow_e2e_smoke.py:399`·`test_protective_trigger.py:278,523` (실물감사 2026-08-01)

### 동시성 (codex S1 잔여 착지)

- [x] `(scenario_id, leg_id)` UNIQUE + revision CAS — `effect_store.py:1450` 인덱스·`:844-854` UNIQUE + `watcher.py:252` CAS + 테스트 (실물감사 2026-08-01)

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


## V2 rebuild S12 인수 계약 (2026-09-09)

- [x] 총비용 비교: 수량 체결률·체결량 가중 AS·잔량 가중 wait를 같은 경험식으로 조립. 비용 누락은 미측정. 7건은 신뢰도 보증이 아니다.
- [x] PIT: 종결 tape coverage와 실제 지식/COMMIT 가시성, fallback 세 시계를 모두 확인. legacy 미측정 시각 소급 금지.
- [x] 폴백: 결정 당시 한계를 영속하고 현재 가격으로 한계를 넓히지 않음. 거절 이유는 원장에 보존.
- [~] 초기 maker 표본 생성·poll 경계에 독립적인 markout 구현·배선. maker 재생/A·B는 잔여이며 전체 S12 완료 전에 처리.
- 근거/검수/실행 결과: [S12 세션](../../pipeline/results/session_20260909_s12_total_cost_execution.md).

09-09 후속 착수 시 **진입 방식 선택과 비용 표본 생산을 분리하는 공통 계약**을 선택했다. 당시
`app/passive_tape.py:128`은 working 주문만 조회하고 `:365`는 전량 체결 시 폴링을 종료했다.
`execute/queue_model.py`는 같은 배치의 후속 프린트까지 markout에 반영하므로 측정 완료 시각을
체결 종결과 분리해야 한다. 결정 당시 book·수량·TTL → 고정 측정 지평의 tape/coverage →
출처·실측/모델링 구분·지식/가시성 시각이 있는 표본 → 비용 통계/리플레이가 일반 경로다.
기존 `learn/counterfactual.py:1`의 학습 전용 평면은 그 소비자 경계를 유지한다. 현재 archive
등록(`replay/dataset.py:163`)에는 aggTrades가 없으므로 필요한 tape의 생산·보존·재생 계약도
함께 확인한다. 검증 기준은 동일 tape의 한 번/여러 번 poll 결과 일치, 체결 후 즉시 보호 유지,
중복·재시작·누락 coverage·미래 tape 변조, maker 표본 0에서의 표본 생산, 같은 창 maker/taker A/B다.

### S12 공통 측정 구현 순서 (09-09 후속)

1. [x] X7 누적 상태의 전량 체결 종결을 후속 poll에서도 보존. 롱/숏 × 4분할 반례 수정 전 8 failed → 큐 모델 전체 23 passed. collector 연결 검증은 아래에서 이어간다.
2. [x] 실제 공개 depth와 X7/X6를 재사용하는 `paper_queue_model_v1` 표본 계약. 같은 후보/승인 수량의 maker·taker 선택 양쪽에서 최초 book·taker 기준값·수수료·측정 지평·소스/정책 정체성을 고정한다. 주문·포지션·학습 수익 원장은 측정으로 만들지 않는다. strict depth/dust·정규화 비용·codec 검증 반영.
3. [x] 선택과 독립적인 측정 생산·영속·collector 연결. fixed deadline까지 tape markout, 첫 실제 postdeadline book 영속. coverage와 receipt/evaluation을 분리해 deadline10/coverage20/book30도 coverage20으로 완료한다. raw evidence·중복·재시작·gap·COMMIT 가시성·inclusive full-page tail 검증. 기본 17초/요청8초에서 주문 우선·양쪽 전진 및 비중첩 cadence 검증 157 passed.
4. [x] 소비: 같은 심볼/방향/트리거/지평/모델·요율 계약의 **알려진 성숙 후보 전체**로 비교한다. 미측정 후보를 빼고 완료 표본만 고르면 선택편향이 생기므로 `sample_cohort`가 결측 ID도 전달한다. 하나라도 필요한 비용이 없으면 비교 미측정·명시적 사유, 진입은 taker 경로. AS·wait 분모는 최초 mid, 최초 taker 대비 추가 비용만 집계. 승인 예정 q로 비교 후 최종 risk 재검·q 동일성, LONG/SHORT q1/q2 실 소비 경로 검증 139 passed. 저장소·pure 98 passed, 후속 cohort/store/entry 173 passed. 새 전체 회귀는 세션 결과에서 별도로 기록한다.
5. [~] 재생: 실제 aggTrades/captured book 입력 계약 연결과 동일 외생 시계·공유자본의 캡처/MODEL 제한 pair 실행 완료. 초기36틱 제한 pair 두 비교에서만 위험 평가/체결0이었다. 이후3,037틱 MODEL tail은 양쪽 위험평가·진입·종결 각1건이며 maker0이다. historical maker 노출·경제 비교는 잔여다. 봉에서 tape를 발명하거나 모델 표본을 실체결·성과 증거로 승격하지 않는다.

### 다음 재생 계약 (09-10 조사)

기존 `replay/{dataset,loader,transport,universe,driver,experiment}.py`를 확장한다. `aggTrades`의
원시 ID·event/receipt·source를 보존하고, captured depth는 실제 수신 시각·심볼·출처·내용 digest에
결속한다. tape만 있는 입력은 실제 depth가 있다고 표시하지 않는다. 기존 모델북 재생과 캡처 재생의
데이터/체결 등급·run identity·비용 조건을 구분한다. 같은 가상시계·공유 account/reservation/kill을
쓰는 현재 driver에 passive tape 및 만료 좌표를 연결하고 기존 A/B 하니스에서 검증한다.
공식 API의 `nq`(RPI 제외 수량)와 기존 `q` 단일 계약의 차이는 다음 구현에서 먼저 검증한다.
현재 `paper_queue_model_v1`을 숨은 유동성까지 재현하는 실체결 증거로 사용하지 않는다.
연구/근거는 [research.md](research.md)의 09-10 후속 절을 따른다.

Locke의 read-only 계약 지도(09-10)는 다음 패치의 출발점으로 채택했다. 새 구현 완료 증거는 아니다.
`ArchiveSeries` daily 등록 → `_SERIES_VOCABULARY`/`_parse_csv`/`_sorted_rows` → 기존
`LoadedDataset.provider(SeriesKey)` → `HistoricalTransport.fetch`를 확장한다. aggTrades는 큰 비봉
자료이므로 기존 전량 materialize 경로의 사용량을 검증하고 partition 단위 경계를 유지해야 한다.
captured depth는 archive 시리즈를 가장하지 않는 manifest 첨부 계약으로 symbol/source/receipt/digest를
결속하며, transport 재조회 때 원래 receipt를 현재 시각으로 갱신하지 않는다. nq는 raw q와 별도로
미제공/0/양수를 보존하고 parser/typed model/X7 소비까지 함께 설계한다. 회귀는 실제 headerless 첫 행,
checksum 재검증, inclusive 1000행 tail, 미래 receipt 차단/재조회 시각 불변, nq 3상태/ID 연속성,
tape-only·실제 depth·모델북 등급 구분을 검증한다. 정확한 과거 조회 재현에는 cutoff 외 당시 revision
집합 증거가 필요하다는 read-only seal 제한도 재생의 증거 등급에 포함한다.

### 09-11 후속 실행 계약

- [x] 공개 tape의 `quantity` 원문과 선택적 `normal_quantity`(RPI 제외)를 분리한다. 0은 실제 0,
  미제공은 미확인으로 보존한다. 새 큐 계산은 제공된 normal 수량을 사용하고, 미제공 q는 기존
  모델 가정임을 명시한다. MODEL 버전을 분리하고 과거 표본·복구 proof의 재현성과 digest를 보존한다.
- [x] aggTrades archive 등록·파티션 로더·PIT transport와 캡처 호가 manifest를 연결한다.
  캡처 receipt는 재조회로 새로 찍지 않으며, archive event-time 가정과 실제 수신 증거를 구분한다.
- [~] 기존 공유 계좌 replay driver의 passive tape·만료 시계에 연결하고 기존 experiment에서
  maker/taker 비교를 실행한다. 입력 coverage와 체결 모델 등급을 보고하며 데이터 결측은 숨기지 않는다.
- 검증: parser/nq 3상태·long/short 큐·원장 codec/recovery·동일 tape poll 분할·과거 버전·checksum·
  미래 receipt 차단·재생 드라이버 통합 테스트. 모두 TEMP 저장소에 격리하며 운영 재시작은 하지 않는다.
- 당시 통합 결과: **엔진7669 passed/1 skipped + 소비자177 passed**, 659파일 검증 중 변경0.
  nq 극소 잔량 보존·REST 관측 재사용의 검수 반례도 보완했다.
  [후속 결과](../../pipeline/results/session_20260911_algorithm_continuation.md).

### 09-11 S12 A/B 실행 범위 확정

- 공통 동결 소스의 별도 사본 두 개를 기존 `replay.experiment` source 축으로 비교한다. A는
  `entry/execution_policy.resolve_entry_execution`의 최종 passive 선택만 taker로 돌리되
  comparison·passive_candidate를 유지한다. B는 현행 비용 기반 선택이다. 공통 측정·최종 Risk
  재검·reservation·부분체결 보호·Manage 경로와 기본 설정은 동일하다. 새로운 운영 토글은 없다.
- 원 캡처 입력으로 19:47:00~19:49:55 UTC의 제한된 pair를 먼저 실행한다. 두 receipt를 지나지만
  체결·비용 표본·maker 노출을 보장하는 창은 아니다. 실행 의미는 후보→승인→측정→성숙 cohort→
  선택→체결/보호 원장으로 확인한다. 양쪽 0체결을 정책 동등성으로 해석하지 않는다.
- 모델 호가 비교는 별도 입력 identity에서 캡처 첨부를 명시적으로 제외하고 원본을 보존한다.
  같은 실제 tape·봉·funding과 같은 모델북 가정을 두 arm에 적용한다. nq 미제공·event-time
  가정·MODELED 체결을 명시한다. tape 하루만으로 완전한 KST 평가일·성과 우위를 주장하지 않는다.
- 저장된 성공 표본만 이식하거나 같은 표본을 여러 ID로 복제하지 않는다. 비용 표본 하한 7건과
  수익 비교 하한 7일은 다른 계약이다. 동일 외생 grid·window·초기 공유자본을 검증하며,
  정책 결과에 따른 동적 deadline 차이를 모든 내부 tick의 동일성으로 표현하지 않는다.
- [조사 지도·실행 기준](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab_mapping.md).
  source diff/hash·실제 명령·원 출력은 같은 증거 묶음의 `s12_ab/`에 보존한다.

36틱 pair의 진입 정체는 네 원장에서 동일한 RF3 short의 `waiting_for_approach` 36회로 확인했다.
mark가 band 하단보다 낮아 trigger가 성립하지 않았으며, 위험 평가/측정 생성 이전의 정상 대기였다.
원 캡처의 최초 receipt 전 404와 MODEL의 정상 depth를 이 원인과 혼동하지 않는다.
[실행·원장 대조](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/results.md).

후속은 **같은 시작 19:47:00부터 이미 확보한 09-09 tape의 끝 23:59:55까지** MODEL pair로 고정했다.
warmup55906·5초 grid·max3036·arm당900초 한도로 사전 고정한다. 자연 발생 후보의 접근→위험→측정→
집행 선택 경로를 확인하며 사후 승리 구간 탐색·임계 조정·cohort 주입을 하지 않는다. 동결 A/B329파일과
입력 identity는 그대로다. 이후 S11 소스 변경은 이 동결 실험의 입력이 아니며 현재 작업 트리와의 차이는
명시적으로 기록한다. 시간 초과는 중단 결과로 보존하고 자동 확대하지 않는다. 이 창도 완전한 KST 평가일이
없으므로 성과 승격 판단과 분리한다.

실행 결과: 최초 하니스는14.593초에 중단됐고, arm A는8.797초에 종료 코드1073807364로 조기 종료됐다(900초 timeout 아님).
해당 프로세스의 종료를 확인한 뒤 원 출력·실패 기록을 보존하고 **같은 조건으로1회 재시도**했다.
`tail_retry1`은 양쪽 exit0(A538.61초/B608.39초), 공통3,036외생틱+각1동적만료틱이다.
양쪽 위험평가·진입·종결 포지션은 각각1건, 체결은 진입1+청산5건(부분 포함)이며 maker0이다.
비용 측정은 각각 root1개가 완료됐고29revision을29표본으로 세지 않는다. MODEL 현금 대사는 확인됐지만
`INCONCLUSIVE_NO_PASSIVE_SELECTION` 및 `no_paired_days`로 정책 효과는 미측정이다.
[원 출력·원장 집계](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/tail_retry1_metrics.json).

### 09-11 S12 chronological 기능 검증 완료

- [x] 실제 collector와 공통 측정 저장소로 비중첩7개 taker 창의 원 지평 이후 표본을 생산한다.
  저장소 재개방 후8번째 진입이 비용 비교·최종 Risk를 거쳐 maker를 선택하고, 부분/전체 체결·
  동일 tick STOP 보호·이전 STOP 취소·예약 해제·중복0까지 기존 실행 경로로 검증했다.
- 관련427 passed에 신규 node1개가 포함된다. 당시 **엔진7740 passed/1 skipped·소비자347 passed**,
  663파일 각 실행 전후·실행 간 동일 검증이 이 테스트를 포함한다. 중첩 검사 수를 합산하지 않는다.
- 이는 창마다 fresh portfolio를 쓰는 synthetic MODEL 기능 증거다. 자연 historical 노출·공유자본
  수익 비교가 아니며 기존 tail의 maker0·INCONCLUSIVE 판정은 유지한다. S12 큐는 열린 상태다.
  [기능·원장 증거](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_exposure/results.md) ·
  [최신 통합](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/results.md).

### 09-11 후속 — 실행 선언 철회와 accepted maker 대사 완료

- [x] 최초 철회를 기존 intent CAS→prepare/claim/passive accept/taker-fill에 연결한다. 각 집행 write
  transaction의 공통 guard가 신규 노출을 거절하며 `available_at=None`은 observed_at을 사용한다.
- [x] CLAIMED+durable acceptance는 신규 권한 거절 전에 복구한다. PREPARED는 deterministic NEW,
  NEW/PARTIAL/FILLED는 기존 drive로 보내 실제 체결·수수료 대사와 STOP 보호를 먼저 수행한다.
  현재 취소 cutoff를 고정하고 해당 시각까지 tape coverage를 확인한 뒤 잔여 정산·fallback 금지를 적용한다.
- [x] 철회 metadata/schema 손상은 typed `EntryDeclarationInvalid`로 구분한다. accepted maker 대사·
  보호 뒤 명시적 취소 사유로 처리하며 I/O·lock·호출 시각 오류를 삼키지 않는다. generic abandon도
  durable acceptance를 가진 의무를 해제하지 않는다. ADD·kill·fence·보호/축소 정책은 유지한다.
- R2에서 accept→NEW 크래시와 손상 NEW/PARTIAL의 **두 S1 종결**. QA64·독립14시나리오
  (첫13통과+prepare fixture 교정1재검증)·별도23검사는 전체 회귀와 합산하지 않는다.
  **최종 엔진7830 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**.
  [구현·검증](../../pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/results.md) ·
  [R2 검수 종결](../../pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/safety_review_r2_report.md).
  S12 historical maker0·경제 비교 미측정은 유지하며 운영 재시작은 하지 않았다.

### 09-11 S12 경제 비교 준비 — 측정 등록의 원자성 보완 (검증 완료)

현재 반례는 effect prepare 후 별도 측정 DB의 open 실패가 대상 자체를 cohort에서 지우는 S1이다.
성공7건+누락1건이 성공7건으로 소비된다. [실행 반례·호출 지도](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/economic_contract_refute_20260911.md).

- 승인된 공통 candidate의 기존 `PassiveMeasurementSpec` 원문(book/q/context/최초기한)을
  `EffectStore.prepare`의 승인·예약 transaction에 함께 등록한다. maker/taker 선택은 등록 조건이 아니다.
- 기존 post-COMMIT write fence로 등록 가시성을 증명한다. 별도 measurement DB에 open이 실패하거나
  그 직전 종료돼도 성숙 대상은 남는다. 최초 spec으로만 전달하며 새 호가·재시작 시각으로 재작성하지 않는다.
- 소비자는 등록 목록과 measurement revision의 PIT cohort를 대조한다. root 누락·불일치·가시성 미확인은
  통계 미측정으로 남긴다. 이전 버전 대상은 기존 cost-context token으로 대조하며 불명 시각은 발명하지 않는다.
- 이미 accepted된 maker 체결·부분체결 STOP·잔여 정산은 기존 경로를 유지한다. 부속 저장 실패는
  새 승인 원장의 실패와 구분한다. 자동 부속 DB 재처리는 이번 수정 범위가 아니다.
- 검증: 기존 실제 7성공+birth 실패 반례, prepare rollback/crash, 재개방·중복/상충 spec,
  원 기한·post-COMMIT 가시성·legacy 누락·hard-ineligible, maker/taker 공통 등록 및 기존 보호 회귀.
  TEMP 경로에서 관련 pytest→독립 safety/quant REFUTE→보완→전체 엔진/소비자를 실제 실행한다.
  운영 DB·봇·collector는 시작하지 않으며 historical 수익 우위를 이 기능검증으로 주장하지 않는다.


실행 결과: **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 신규 QA29개, 독립 quant 원 반례/12개/3개 그룹, safety4시나리오/82회귀는 겹치는 별도 증거다. context binding·확인된 future 제외·UTC/KST codec 대사를 보완했다. [소스·실행·검수](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_results.md). S12 historical 경제 비교는 완료되지 않았다.


### 09-11 S12 고정 core5 역사 비교 — 실행 중

경제 창은 archive 공급 metadata로 KST09-03~09를 사전 고정했다. raw 봉/mark/metrics는07-24~09-09, 1m mark seed07-23, tape09-02~09-09다. 9월 funding archive 결측은 보존하고 실제 history500행/심볼의 원금리·mark·밀리초·수신시각과 기존 coverage proof를 사용한다. book/체결은MODELED, archive eventtime와 SNAPSHOT_AT_DOWNLOAD 가정은 명시한다. cold enrollment 이전 손익도 전 기간 분모에 포함한다.

actual common axis에서 `--step 1m --warmup-ticks 58499 --max-ticks 120972`를 검증했다. 자원확인36좌표 pair는267.718초·예정36/실제37틱/arm, 공유seed10000, 오류0·완전일0이며 2시험을 원장에 보존했다. 전체7일 pair는 동일 source/config/universe로 실행 중이다. **엔진7926 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 완료 후 실제 날짜 목록·maker route/부분체결/잔여·cohort/PIT·전체 현금 경로를 대사한다. [증거](../../pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md).


<a id="dx04-execute"></a>
## 2026-09-11 DX04 캠페인 체결·귀속의 원자성

**전제:** 중앙 DX04·DX05/04·06 소유 계약. 체결은 기존 paper Execute 하나가 소유한다.
**Files:** `00_auto_trade/src/auto_trade/execution/models.py:170/255`, `infra/effect_store.py`,
`app/entry_execution.py`, `app/manage_execution.py`. DX04의 store/model 작성자는 lead 하나다.
**Consumes:** campaign/layer 관계가 결속된 기존 ApprovedOrder + authoritative fill.
**Produces:** 기존 position/cash/funding/fee 원장과 같은 transaction에서 생성되는 fill→layer 관계 및 증분 잔량.

09-13 정상 캠페인 dispatch provenance 확장(구현·통합 검증 진행): 기존 `prepare`/`prepare_management`에
선택적 typed `campaign_dispatch_ref`를 전달하고 동일 `execution_order_facts`에 immutable metadata로 보존한다.
참조는 현재 campaign/revision/decision PK와 ADD 재개 때의 original revision/decision을 식별한다.
기존 ApprovedOrder의 normal source_decision_id/intent ID·digest, reservation·order payload는 원형을 보존한다.
현재 선택·quantity cap·원 source/TTL 및 exact target를 실제 prepare transaction에서 검증하고,
claim/resume/아직 실행되지 않은 paper fill에서도 저장된 참조를 재검증한다. 과거 row에 현재 근거를 backfill하지 않는다.
정상 REDUCE의 target/근거 변경과 ADD 재개 권한을 같은 provenance 계약에서 판별하되,
P0/P1·보호 복구·이미 accepted maker의 실제 늦은 체결은 이 일반 목표 유효성 때문에 차단하지 않는다.
이는 별도 실행기/예약기/주문 경로가 아니며, verifier·writer·Learn reader까지 영향을 검색한 뒤 최소 확장한다.
원격 실주문·서명 능력은 추가하지 않는다. 재개/만료/target drift/중복/후봉인·현금·보호 반례의 실행 증거로만 완료한다.
앱→prepare 배선 후 실제 앱 **54 passed/119.32s**이며 successor/expiry를 commit·prepare·fill 직전에 끼운
반례와 새 journal 이후 미실행 taker fill 거부·취소, 실제 typed trace를 포함한다
([실행](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/verification/campaign_dispatch_app_after.txt)).
이는 U1 origin 복원, 모든 legacy 소비자·최종 소스 동결 전체 검증 완료를 뜻하지 않는다.

- [ ] 1. 최초 승인 직후·prepare 직후·claim 직후·accept 직후·partial fill 직후·취소 확정 직전의 crash fixture를 확장한다.
- [ ] 2. 신규 layer attribution이 실패하면 같은 물리 fill 원자 기록이 성공한 것처럼 표시하지 않는다.
  durable fill ID/digest로 복구·재처리하고 수량·위험·수수료를 한 번만 가산한다.
- [ ] 3. partial reduce는 부모 보호수량과 살아 있는 레이어 잔량을 같은 실제 fill로 줄인다.
  취소 응답과 fill 경합에서 아직 체결 가능한 주문의 reservation을 조기 해제하지 않는다.
  선택 레이어의 최초 가격으로 realized pnl을 재계산하지 않는다. 부모 blended fill의 실제 cash와
  잔여 초기위험/fee/funding 비례 배분을 레이어로 귀속하며 1@100+1@200→1@180의 실제 이익30을 검증한다.
- [ ] 4. hedge도 기존 증가 승인→prepare/claim/보호배치 경로를 통과한다. 계정모드 전환 API나
  Binance signed 주문 코드를 만들지 않는다. 한쪽만 체결된 hedge의 전체 gross·보호·복구를 검증한다.

필수 불변식: `sum(layer attributed fill qty)=physical fill qty`,
`sum(layer remaining qty)=position remaining qty`, `protection qty=position remaining qty`;
금액 rounding 오차는 통화/venue 정밀도에서 한 번 처리하고 잔차를 기록한다.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/execution tests/auto_trade/storage/test_effect_store.py tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/app/test_manage_cash_path.py
```
Expected: 기존 maker MODEL·실체결·현금 대사와 원 episode 철회 계약 보존. 테스트 수행 중 기존 S12 고정 arm이나
운영 DB를 수정하지 않는다.
