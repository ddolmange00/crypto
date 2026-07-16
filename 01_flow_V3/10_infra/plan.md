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
  testnet.py         testnet account/user-data transport ports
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
- testnet exact allowlist; mainnet/unknown pre-sign RuntimeError.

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
3. `trade/infra/ws/user_data_stream.py`: testnet account adapter 안으로 격리.
4. `trade/infra/state/singleton_guard.py`: env disable 제거, runtime epoch/fencing 추가.
5. scenario/position/maker/risk/kill JSON stores: migration adapter 작성 후 transactional store로 통합.
6. `trade/infra/common/atomic_io.py`: export/backup 전용으로 유지.
7. legacy startup/reconcile loops: 새 startup coordinator로 caller 이동 후 삭제.
8. restart scripts: V3 recovery 상태/exit code/health proof를 소비하도록 수정.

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
