---
type: implementation-plan
status: active
updated: 2026-07-16
component: 10_infra
code_target: 00_auto_trade/src/auto_trade/infra/
---

# 10_infra 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/infra/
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

## 3. 기존 파일 수정·삭제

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

삭제 조건: migration dry-run checksum, backup/restore drill, open-state reconcile, double-owner test, full safety scan,
대표님 cutover 승인 후다. `.env` 값 변경과 runtime 시작은 별도 명시승인 없이는 수행하지 않는다.

## 4. 상태

- [x] legacy infra/state/Goal 1차 감사
- [x] Binance public data/rate/crash-only 조사
- [x] data/effect plane, health, recovery, cutover 계약
- [x] I1 config/endpoints (`RuntimeConfig`, capability-separated endpoint types, 14 tests)
- [x] I2 health/recovery (`HealthSnapshot`, deterministic recovery policy, 14 tests)
- [~] I3 transactional store (reservation+approval+effect outbox 원자 prepare/crash rollback,
  shared reservation-group/portfolio/cluster/margin cap 원자 재검, execution/protection event projection
  restart 복원 구현;
  position/accounting, migration/checksum/backup 잔여)
- [~] I4 ownership/singleton (SQLite owner lease와 monotonic fencing, mandatory stable-inode
  `O_NOFOLLOW` process flock, 00 async TaskSupervisor 구현; external watchdog/boot adapter 잔여)
- [ ] I5 startup/reconcile
- [~] I6 market data (credential-free public REST/WS allowlist request boundary 구현;
  transport/rate/reconnect/coherent snapshot 배선 잔여)
- [~] I7 rate/redaction/supervisor (`TaskSupervisor` bounded restart/backoff/critical escalation 및
  child self-cancel 구분, public request/event secret alias 거부 구현; shared rate budget·통합 sink redactor·외부 watchdog 잔여)
- [~] I8 config activation (numeric tuning exact registered-key + key별 positive bounds 구현;
  promotion evidence/spec digest/atomic activation journal 잔여)
- [ ] I9 cutover migration
- [ ] I10 stress/safety
- [ ] legacy migration/delete

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/infra
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade
rg -n 'fapi\.binance\.com|api\.binance\.com|MAINNET|LIVE|REAL|PROD' \
  00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```
