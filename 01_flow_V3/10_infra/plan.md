---
type: implementation-plan
status: active
updated: 2026-07-26
component: 10_infra
code_target: 00_auto_trade/src/auto_trade/storage/
---

# 10_infra 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/storage/
  __init__.py
  config.py          typed runtime/strategy/numeric/path config
  endpoints.py       data/effect capability and exact allowlists
  health.py          coherent source/aggregate HealthSnapshot
  recovery.py        boot/degraded/protective state machine
  store.py           SQLite WAL transaction/migration/checksum
  outbox.py          07 effect outbox and reconcile claims
  ownership.py       singleton lease, runtime epoch, fencing tokens
  supervisor.py      heartbeat/progress/TTL/restart/escalation
  market_data.py     public credential-free Binance data ports
  (testnet.py = 구조확정 4로 폐기 — 외부 계정/주문 transport 0, market data는 mainnet 공개만)
  rate.py            priority token budget/backoff/circuit
  redact.py          schema-aware secret-safe logging
  startup.py         ordered crash-only recovery coordinator
  cutover.py         V2 freeze/migrate/reconcile/owner transfer
  backup.py          immutable evidence/state backup manifests
  notify.py          dry-run/test adapter and sanitized messages
```

## 2. TDD 순서

### I1 config/endpoints

- allowed modes and exact core6.
- strategy roster/numeric fields accepted; architecture toggles rejected.
- shadow data client has no sign/submit capability.
- 외부 effect endpoint 자체 삭제(구조확정 4 — demo-fapi 포함). mainnet 공개 GET/WS allowlist만 유지, 주문/서명 endpoint 코드 0 arch test.

### I2 health/recovery

- source max-age/sequence/baseline/clock skew/disagreement.
- coherent watermark and health revision.
- open/no-position degraded action matrix.
- READY requires fresh baseline/reconcile/protection debt 0.

### I3 transactional store

- schema migration/version/checksum.
- approval+reservation+outbox atomic commit.
- fill+position+protection projection atomic commit.
- injected crash at every statement and restart parity.

### I3b durable reservation lifecycle + outbox 상태머신 완결 (R8) [3-part 검토 2026-07-17]

- `risk_reservations`에 `expires_at` 컬럼 신설(현재 `RiskReservation.expires_at`(risk/models.py:143)이 DB 스키마(effect_store.py:60-77)에 미persist — lead 확인) + prepare 시 저장.
- **만료 reaper**: `expires_at<now & state=RESERVED & 미claim` → RELEASED(cap 회수). 없으면 prepare 후 crash = cap 영구 점유 → 신규 진입 0(V2 매매0 재발 경로).
- projection terminal(FILLED/CANCELED/REJECTED/EXPIRED) 도달 시 bound reservation → CONSUMED(체결)/RELEASED(0-fill) 전이 producer 신설(현재 `_active_reservation_filter`가 제외하는 상태로 아무도 안 씀).
- outbox 전이 완결: `CLAIMED→(submit)→UNKNOWN_RECONCILE→(client_order_id 멱등 재조회)→TERMINAL` · `DENIED→TERMINAL`. crash-after-CLAIM은 startup reconcile 수렴(client_order_id UNIQUE :90 기반). ※submit 경계는 07 adapter(Wave 2)와 동시 확정.
- 테스트: prepare후 crash→reaper cap회수 / CLAIMED crash→재조회 수렴 / terminal→reservation 전이 parity.

### I3c AuthorityVersionStore + claim 원자 재read (R2+R7 승격 — S0·정책3) [3-part 검토 2026-07-17] ✅ 구현·검수 완료 2026-07-17 (R7 CLOSED, R2 store부분 — producer 배선 잔여)

> **R7 브리프의 §3-K 클래스 승격**: kill뿐 아니라 portfolio/bracket/health version도 durable producer 전무(`approval.py:36-39` context에만 존재 — lead 확인) = 동종 TOCTOU. kill만 고치면 3축 잔존 → **4축 단일 store로 클래스 봉합.**

- 신규 `infra/kill.py` = `AuthorityVersionStore`: 단일행 durable(kill_entries·monotonic kill_epoch·portfolio/bracket/health version). `trip(reason)`/`clear`/`read` + 부팅 load + **읽기 실패=fail-closed(kill_entries=True)**. effect_store와 **같은 DB(또는 ATTACH)** — claim 트랜잭션 원자 참여.
- `effect_store.claim`: `BEGIN IMMEDIATE` 내 4축 durable read → order와 CAS(reservation 패턴 :361 확장). `_denial_reason(order, context)`를 durable 판정으로 대체(context는 now만).
- `recovery.decide_recovery`에 kill_entries 입력 추가 → HALT_NEW 배선.
- 테스트(RED→GREEN): prepare후 kill trip→claim DENIED / epoch advance→stale DENIED / boot 영속복원 / store unreadable→fail-closed / halt_new blocks entry.
- 검수: order-path 최중 — safety+quant REFUTE + 모델-독립 채널. V2 `trade/risk/kill_switch.py`(572줄)=trip 조건 참조 소스(env 토글 방식은 미이식).

### I3c-b kill 생산자 배선 (R2 완결부 ① — .trip 호출부 + recovery 브리지) [설계 2026-07-17 Stage2 슬라이스3] ✅ 구현·검수 완료 2026-07-17 (codex 구현 + 3렌즈 1R + grok 2R — S0=0·S1 3/3 봉합. 증거 = `pipeline/results/session_20260717_stage2_slice3_kill_producer.md`)

> **검수 반영 확정 사항**: ①`apply_recovery_kill`은 `health_ready` 필수 kwarg(READY or HALT_NEW∧health_ready에서 해제 — decide_recovery의 kill 피드백 교착 봉합) ②**Stage 3 app 계약 = `run_kill_producers` 단일 진입점만 호출**(브리지 단독 호출 금지 — metric 마스킹 창 방지) + 단일 producer 소유(tick 1개) ③freq 카운트 조립은 `claims_in_window` 헬퍼 의무(window 이원화 방지) ④파싱불가 claimed_at = 보수 계상(fail-closed).

> I3c가 store substrate만 남긴 잔여. **V2 실증 교훈 3건 이식**: ⓐ사유-한정 원자 clear(`reset_kill_if_reason` — auto-disarm이 수동 kill 소거 금지, ks-freq-disarm-races S1) ⓑauto trip 병합 의미론(`_apply_freq_kill` — 기존 active kill 덮어쓰기/강등/세탁 금지) ⓒALL_BLOCK 모드 미이식(구조확정 2: kill=진입 차단만, 보호경로 불차단 — 모드 축 자체가 소멸).

- **store 원시연산 2개 추가** (`infra/kill.py`, BEGIN IMMEDIATE 원자): `trip_if_clear(reason)` = active kill 없을 때만 trip(auto 생산자용 — 병합 의미론), `clear_if_reason(prefix)` = kill_reason이 prefix 일치할 때만 clear(자기-사유 한정 해제).
- **KillPolicy** (pure 판정, 같은 모듈): 입력 = `KillFacts`(daily_pnl·equity·drawdown_fraction·claims_in_window·now) + `RiskLimits`(max_daily_loss/drawdown_fraction — 06 engine deny와 **동일 SSOT**, 임계 이원화 금지) + freq 다이얼(window/count, V2 기본 10min/5 — env 노출은 app 조립 시 config 경유). 조건→사유 prefix 소유:
  | prefix | trip 조건 | 해제 |
  |---|---|---|
  | `manual:` | 운영자 | 운영자 clear만 |
  | `daily_loss:<UTC일자>` | daily_pnl ≤ −(equity×max_daily_loss_fraction) | UTC 일자 변경 시 자동(prop-firm daily lockout 관행 — 익일 재개) |
  | ~~`drawdown:`~~ | ~~drawdown_fraction ≥ max_drawdown_fraction~~ | **은퇴(2026-08-04 대표님)** — 전기간 고점 낙폭은 해제 불가능한 영구 잠금이라 트립 제거. 잔존 구 래치는 release arm 이 무조건 배수 |
  | `entry_rate:` | 윈도우 내 claimed 진입 effect ≥ count | 윈도우 비면 자동(V2 freq disarm) |
  | `recovery:` | decide_recovery = FAILED or ESCALATE 포함 | health READY 복귀 시 자동 |
- **KillProducer**: `evaluate_and_apply(facts, limits, now)` — 조건 true→`trip_if_clear`, 자기-prefix 자동해제 조건 충족→`clear_if_reason`. 운영자 경로 = 무조건 `trip("manual:…")`/`clear()`. 재trip는 epoch 전진(in-flight 승인 무효)=의도.
- **freq 카운트 SSOT** = effect store 자체(별도 deque 영속 미이식): `effect_outbox.claimed_at` 컬럼(claim 시 context.now 기록). ※X5c 보호 레인 PROTECT/REDUCE는 카운트 제외.
  **KILL-1(2026-07-27) 축 분리**: 구 `count_claims_since`(ENTRY+ADD 합산)가 **정상 피라미딩이 신규
  진입을 자기차단**하게 만들어(라이브 `entry_rate:6/10m` 실측 — ADD 10건/시간) `count_entry_claims_since`/
  `count_add_claims_since` 2축으로 분리하고 사유도 `entry_rate:`/`add_rate:`로 구분. add 임계는
  `symbol_count × (pyramid_max_adds + 1)`에서 유도(bootstrap이 라이브 입력으로 계산) — 단 secondary
  계열이 포지션당 캡이 없어 **물리적 불가 증명이 아니라 설계-의도 rate bound**(구현자 명시).
  두 사유 모두 진입만 차단·탈출 불차단(`_FORBIDDEN_EXIT_KILL_PREFIXES` SSOT 공유).
- **recovery 브리지**: `apply_recovery_kill(decision, store)` — FAILED/ESCALATE→`trip_if_clear("recovery:…")`, READY→`clear_if_reason("recovery:")`. (app 배선은 Stage 3.)
- **06 소비자 계약 integration test**(06 plan §검수반영 S1 소비자 계약 이행): store.trip → snapshot kill 필드=store.read() 기원 → `evaluate_entry_intent` deny `kill_entries` + approval.kill_epoch=store epoch → claim CAS DENIED.
- 테스트(RED→GREEN): trip_if_clear가 기존 kill 보존 / clear_if_reason 타-사유 불소거 / daily_loss 익일 자동해제·당일 유지 / drawdown 자동해제 없음 / entry_rate 윈도우 드레인 해제 / recovery FAILED→trip·READY→해제 / 06 integration.
- **잔여(정직)**: KillFacts 실조립(equity·daily_pnl·drawdown = PortfolioRiskSnapshot reducer 소관 — 다음 슬라이스) + app tick 배선(Stage 3). 이 슬라이스 = 생산 경로 substrate 완결.

### I3d typed reservation-cap 예외 (S2 — substring 제어흐름 제거)

- `ApprovalConflict` 하위 `ReservationCapExceeded`(portfolio/group/cluster/margin) typed 예외 신설, `effect_store.prepare` cap 초과 시 raise.
- `app/entry_service.py:108-110` substring 매칭("risk cap exceeded"/"margin cap exceeded") → isinstance 분기 교체.
- 테스트: cap 초과→RISK_DENIED / payload conflict→re-raise (메시지 문자열 변경에 불변).

### I4 ownership/singleton

- mandatory flock, stable inode, nofollow/permissions.
- runtime epoch and fencing stale write rejection.
- two process/owner contention.
- non-POSIX/lock unsupported fail-closed.

### I5 startup/reconcile

- exact 10-step order.
- open/unknown orders same-key reconcile.
- position/accounting parity and protection rearm.
- failure never reaches READY or starts entry loop.

### I5b weapon-completeness boot gate (구조확정 1) [3-part 검토 2026-07-17]

- startup coordinator step 2에 무기 완전성 assert: `config.strategy_ids ⊆ 조립된 WeaponManifest id 집합`. 미해결 1개라도 → `RecoveryState.FAILED`, entry loop 미기동. (discovery·조립 자체는 00 app 소유 — infra는 config roster(digest에 이미 포함 config.py:102)+startup gate. 경계는 Wave 4 00 설계와 교차확정.)
- recovery proof manifest: startup 10단계 각 단계 input/output digest+pass/fail을 durable artifact로 — READY 근거 재현·감사(연구 §7 채택2 착지).
- 테스트: 미해결 무기 id → FAILED & entry 0 / 전부 해결 → READY 진행.

### I6 market data

- snapshot+delta sequence gap/reconnect baseline.
- ping/pong/connection lifetime and stale clock.
- contract status/bracket invalidation.
- public market host only, credential fields rejected.

### I7 rate/redaction/supervisor

- 429 Retry-After, 418/maintenance circuit.
- protection/query priority budget.
- exception URL secret sentinel redaction.
- heartbeat alive/progress stalled recovery.

### I8 config version activation

- 09 numeric proposal allowlist/bounds/evidence/spec digest.
- atomic effective version and event audit.
- hard cap/architecture/endpoint mutation reject.
- strategy ON/OFF changes opinion roster only.

### I9 cutover migration

- old scan/write freeze proof.
- queue/outbox drain or version migration checksum.
- open position/order owner transfer and fencing.
- no double submit, quarantine malformed rows.
- V3 READY before entry activation.

### I10 stress/safety

- kill/store/data/exchange fault matrix.
- restart storm and backoff.
- disk full/corruption/clock skew.
- endpoint/secret/import architecture scans.

### I10a Phase 2 evidence durability + recovery matrix (2026-07-26)

- [ ] append-only evidence stores가 decision/effect store와 별도 WAL plane이어도 동일 frame/position/effect id로
  완전 조인되게 하고, divergent duplicate는 conflict event로 남긴다.
- [ ] `CaptureCompletenessManifest`에 worker/tick별 expected/written/conflict/error와 gap interval을 기록한다.
  fail-soft write 실패를 logger-only로 삼키지 않으며 거래 mutation을 역으로 차단하는 평행 제어경로도 만들지 않는다.
- [ ] compact decision-time derived evidence는 실험 전체 기간 보존하고, rolling runtime flow DB·3일 dashboard
  snapshot은 계산/표시용 projection으로 구분한다. backup manifest에 schema/config/code digest와 기준시각을 포함한다.
- [x] manage lifecycle/pending 상태를 position/effect projection에서 복원해 `prior/exit_pending/within_grace`와
  pending effect/action/since, position/protection version을 journal에 공급한다.
- [x] 합법 action×pending-state schema를 선언하고 새 process/store handle로 PREPARED/CLAIMED/NEW/PARTIAL/
  UNKNOWN/CANCELED/REJECTED/EXPIRED/TERMINAL restart를 생성 검증한다.
- [~] concurrent action CAS와 manage statement-boundary crash의 exactly-once/no-orphan/protection parity는
  완료. **잔여:** disk-full/journal failure, out-of-order context publication, evidence-plane 각 durable boundary
  전수 fault injection. 따라서 I10a 전체 완료가 아니다.

### I11 Desk briefing observation plane (2026-08-21)

- [x] 실행 원장과 분리된 `macro_releases.sqlite3`·`public_figure_posts.sqlite3`를 WAL/busy-timeout,
  immutable evidence, PIT cutoff 계약으로 추가했다. account/order/signing/broker table·import는 없다.
- [x] BLS actual/ICS와 verified RSS를 원천별 실패·429·cadence로 격리했다. 기관 RSS 5분, public figure
  10분, BLS schedule 1일, 발표창 actual 30/60/120초이며 한 원천의 Retry-After가 다른 원천을 늦추지 않는다.
- [x] source health는 last-attempt와 last-success age를 분리하고, 실패 poll이 오래된 성공값을 fresh로
  위장하지 않는다. URL의 credential-like query key는 저장 전에 제거한다.
- [x] Desk :9103 reader/API/UI에 macro·people·source-health와 HIP-3 equity 분리, XSS-safe 링크,
  schedule mismatch, 실제/설문/모델/이전/수정/반응·결측을 배선했다.
- [x] 201 targeted tests, `py_compile`, secret/order static scan, temp DB 격리 Chrome smoke, 독립 QA S0=0.
- [ ] source-health 과거 receipt 복원용 append-only history는 Task 18 replay 전에 구현한다. 현재 mutable
  latest row는 미래 receipt를 과거 cutoff에 노출하지 않지만 당시 과거 상태를 복원하지는 않는다.
- [ ] 실제 model-nowcast/components/BTC·ETH·NQ·DXY reaction producer와 Task 18~20 decision bundle은
  현행 Phase 순서에서 별도 슬라이스다. UI는 이 값이 없을 때 명시적 결측으로 표시하며 추정값을 만들지 않는다.
- [ ] 실제 source collector 단발 smoke는 runtime/collector 기동 명시승인 뒤 temp persistence로 수행한다.

증거: `pipeline/results/session_20260821_crypto_desk_data_update.md`.

## 3. 기존 파일 수정·삭제

> **역사 이관 기준(비활성):** 아래 `trade/`·구 config 경로는 V3 설계 당시 migration source다. V2 코드는
> `5dbc104`로 purge됐으며 현재 수정·삭제 대상이 아니다. 현행 대상은 `00_auto_trade/src/auto_trade/storage/`
> 및 app/effect/learning의 명시된 경계다.

1. `config/settings.py`: V3 typed config로 교체하고 grade sizing/feature rollback env 제거.
2. `trade/infra/ws/binance_ws_client.py`: public read-only market client로 분리; account/order method 0.
3. `trade/infra/ws/user_data_stream.py`: **삭제 처분**(구조확정 4 — 계정 스트림 불필요, 포지션 상태는 shadow projection 소유).
4. `trade/infra/state/singleton_guard.py`: env disable 제거, runtime epoch/fencing 추가.
5. scenario/position/maker/risk/kill JSON stores: migration adapter 작성 후 transactional store로 통합.
6. `trade/infra/common/atomic_io.py`: export/backup 전용으로 유지.
7. legacy startup/reconcile loops: 새 startup coordinator로 caller 이동 후 삭제.
8. restart scripts: V3 recovery 상태/exit code/health proof를 소비하도록 수정.
9. `infra/kill.py` 신설 — AuthorityVersionStore(4축 durable, I3c).
10. `infra/effect_store.py` — claim durable 4축 재read + reservation 전이 producer + expires_at persist (I3b·I3c).
11. `infra/startup.py` 신설 — 10단계 coordinator + weapon boot gate + proof manifest (I5·I5b).
12. `app/entry_service.py` — typed 예외 분기(I3d).

역사 migration/cutover 조건은 종료됐다. backup/restore·reconcile·ownership·safety의 실질 잔여는 §4와
I10a에서 추적한다. `.env` 값 변경과 runtime 시작은 별도 명시승인 없이는 수행하지 않는다.

## 4. 상태

- [x] legacy infra/state/Goal 1차 감사
- [x] Binance public data/rate/crash-only 조사
- [x] data/effect plane, health, recovery, cutover 계약
- [x] I1 config/endpoints (`RuntimeConfig`, capability-separated endpoint types, 14 tests)
- [x] I2 health/recovery (`HealthSnapshot`, deterministic recovery policy, 14 tests)
- [~] I3 transactional store (원자 prepare/crash rollback·원자 재검·projection restart 복원 구현;
  position/accounting은 착지 완료(`test_shadow_account_ledger.py`·`portfolio_reducer.py:208`)·migration도 실재 —
  **실제 잔여 = checksum/backup manifest뿐**, 2026-08-01 실물감사)
- [~] I4 ownership/singleton (owner lease·fencing·flock·TaskSupervisor 구현; boot adapter도 착지 완료
  `app/boot.py:80-105` AppLease — **실제 잔여 = external watchdog뿐**, 2026-08-01 실물감사)
- [~] I5 startup/reconcile — 기능 착지(`app/boot.py:1-40` 5단계 + `test_boot_reconcile_i5.py`), 잔여: 계획된
  `infra/startup.py` 10단계 coordinator·proof manifest 미구현(`boot.py:18-19` 자인)
- [x] I6 market data — 잔여로 적혔던 transport/rate/reconnect/coherent snapshot 전부 배선 완료
  (`bootstrap.py:489` transport·`app/snapshot_registry.py` SINGLE MARK SOURCE + `test_snapshot_registry.py`, 실물감사 2026-08-01)
- [~] I7 rate/redaction/supervisor (`TaskSupervisor` bounded restart/backoff/critical escalation 및
  child self-cancel 구분, public request/event secret alias 거부 구현; shared rate budget·통합 sink redactor·외부 watchdog 잔여
  — `infra/health.py:90-96`이 중앙 rate meter 부재 자인)
- [~] I8 config activation (numeric tuning exact registered-key + key별 positive bounds 구현 + config digest
  `boot.py:75-77`·graduation proposal 원장 실재; atomic activation journal 잔여)
- [-] I9 cutover migration — V2 `5dbc104` purge로 migration 대상 소멸, 실 cutover 07-20 완료 (2026-08-01 실물감사 폐기)
- [~] I10 stress/safety — kill/store/data fault matrix(`test_shadow_x10_crash.py` 10종)·safety scan·restart storm 실재;
  잔여: disk full/corruption/clock skew 주입
- [ ] I10a evidence durability/recovery matrix (Phase 2 P2-D0/M10 선행)
- [~] I11 Desk briefing observation plane — 원장/collector/reader/API/5-lens UI와 격리 검증 완료;
  실제 source smoke 승인, health history, model/reaction producer는 위 명시 잔여
- [-] legacy migration/delete — V2 `5dbc104` purge로 종료; Phase 5는 stale 문서 참조 정리만 소유

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/storage
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade
rg -n 'fapi\.binance\.com|api\.binance\.com|MAINNET|LIVE|REAL|PROD' \
  00_auto_trade/src/auto_trade/execution 00_auto_trade/src/auto_trade/storage
```

### I3b-a 부분 판정 (2026-07-18 lead — codex STOP 해소: adapter-독립 부분만 슬라이스 14, 수렴은 X9 이관)
1. **지금(I3b-a)**: ①`risk_reservations.expires_at` persistence(claimed_at 패턴 migration — **기존 NULL 행 = 만료 없음 취급**, reaper 대상 제외) ②만료 reaper: `RESERVED ∧ expires_at<now ∧ 미claim` → RELEASED(cap 회수 — prepare-crash 매매0 봉합 핵심). 경계 = exclusive(expires_at 정각은 유효) ③**DENIED effect의 reservation = 같은 트랜잭션 내 원자 RELEASED**(거부된 진입이 cap을 잡을 이유 없음) ④projection FILLED terminal → reservation CONSUMED(late-fill 단조 수렴이 lifecycle에 기구현이라 filled 방향 안전) ⑤관리 NULL-reservation 행 = reaper/전이 무접촉.
2. **X9 이관(명시)**: zero-fill terminal의 RELEASED 확정(late-fill 허용과 충돌 — settlement horizon 결정 필요. 그 전까지 zero-fill terminal = RELEASE_PENDING 유지 = active 집합에 남아 cap 보수 점유) · CLAIMED→UNKNOWN_RECONCILE 원자 경계 · shadow requery port 대수·client_order_id 재조회 권위.


<a id="dx09-infra"></a>
## 2026-09-11 DX01/DX04/DX09 원천·관계·복구 인프라

중앙 DX 실행과 01의 SourceAvailability, 04의 TradeCampaignSpec/InventoryLayerRef를 구현할 때 적용한다.
**Files:** `00_auto_trade/src/auto_trade/storage/market_data.py`, `infra/observation_snapshots.py`,
`infra/flow_observations.py`, `infra/scenario_store.py`, `infra/effect_store.py`,
`infra/hyperliquid_observations.py`, `app/bootstrap.py`, `scripts/ops/crypto_desk.py`, `scripts/ops/desk_jobs.py`.

- [ ] 공급자 keyless market data와 별도 credential이 필요한 analytics data transport를 타입·host/path·header로 분리한다.
  기존 Binance PublicMarketDataRequestBuilder/UrllibPublicRestTransport의 credential/signature 금지 guard를
  완화하지 않는다. 키 필요한 Binance top-*는 무조건 public transport에 주입하는 대신 데이터 전용 경계가
  현행 정책에 허용되는지 확인하고, 미충족이면 해당 metric을 auth_required로 남긴다.
- [ ] 새로운 analytics transport는 HTTP GET·고정 vendor host·metric path allowlist·redirect 거부·timeout·
  secret redaction·429 retry-after 상한을 가진다. request header는 허용 vendor key만, 임의 cookie/authorization
  주입은 거부한다. 거래/계정 endpoint 경로는 네트워크 전에 차단한다.
  기존 Hyperliquid의 공개 정보 POST 예외는 그대로 두고 일반 mutation POST 허용으로 확대하지 않는다.
- [ ] raw/revision/capture 완료 시점→정규화→가시성, fill/cash→layer attribution transaction,
  append-only relation의 migration·idempotency·cross-position isolation을 임시 DB에서 검증한다.
- [ ] source collector singleflight/cadence·캐시·partial publication·지연·quota/실패 receipt를 보존한다.
  키 보유/불보유·해당 plan 권한·실제 endpoint 성공을 서로 다른 상태로 기록한다.
- [ ] DX09에서 S16 정기 발화·S17 control/keepalive·재시작 후 source/position/reservation 복구를 검증한다.
  외부 control 저장소를 현재 plan 작성 권한만으로 편집하지 않는다. 실제 다음 GOAL의 상시 위임·workspace 권한을 따른다.

기존 transport 거부 반례와 신규 analytics transport 테스트(계획 경로 `tests/auto_trade/storage/test_analytics_transport.py`)
에는 임의 host/order/account path·redirect·secret URL/log·API 키 부족·권한403·429·timeout·NaN 응답을 포함한다.
```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/storage/test_market_data.py tests/auto_trade/market_data/test_urllib_transport.py tests/auto_trade/storage/test_effect_store.py tests/auto_trade/storage/test_scenario_store.py tests/auto_trade/storage/test_manage_pending_restart.py tests/auto_trade/app/test_boot_reconcile_i5.py tests/auto_trade/app/test_loops_architecture.py tests/test_desk_jobs.py
```
Expected: 기존 무인증 market 경계와 모든 귀속/재시작 assertion 보존. vendor transport mock 성공은 현재 계정 권한의 증거가 아니다.
