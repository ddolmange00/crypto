---
type: design
status: active
updated: 2026-07-16
component: 10_infra
tags: [crypto, flow_v3, goal, infra, recovery, health]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/infra/
---

# 10_infra - Goal

## 0. 한 줄

**설정·시장데이터 transport·durable state·health·recovery·supervision을 제공해 V3 단일 pipeline이 crash,
stale data, exchange 장애에서도 한 명의 주문 소유자와 일관된 상태로 복구되게 하는 횡단 인프라.**

알파, 시나리오, sizing, 관리 action을 결정하지 않는다.

## 1. data plane과 effect plane

```text
PublicMarketDataPlane
  Binance public mainnet REST/WS -> 01 Observe only
  no credentials, no signer, GET/market stream only

ExecutionEffectPlane
  shadow/paper_replay -> local durable ledger only
  binance_virtual -> exact testnet/demo order allowlist only
  mainnet order client/signer/endpoint -> nonexistent
```

같은 HTTP/WS client에 public market data와 signed order 기능을 넣지 않는다. public mainnet host가 허용되는
패키지는 `infra.market_data`이고, `execute` transport에서 발견되면 서명 전 RuntimeError다.

## 2. RuntimeConfig

### 허용 mode

- `shadow`: 공개 mainnet market data + 로컬 simulated effects
- `paper_replay`: 저장된 public event replay + 로컬 effects
- `binance_virtual`: testnet/demo market/account/order lifecycle

LIVE/REAL/PROD/MAINNET 실행 mode는 schema에 없다.

### env 정책

env는 다음만 가진다.

- strategy roster include/exclude
- numeric threshold/weight/buffer/fraction/cost/calibration
- operational mode, paths, public-data/testnet credentials

pipeline/manager/risk correctness를 끄는 `*_ENABLED`, old path fallback, architecture switch를 신설하지 않는다.
설정은 startup에 typed immutable snapshot으로 한 번 파싱하고 config digest/version을 모든 event에 기록한다.

### core universe

기본 core 6은 `BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT, BNBUSDT, DOGEUSDT` 한 곳이다. 확장은 symbol metadata,
rate budget, capacity/precision, strategy coverage 검증 후 config version으로 수행하며 코드 fork를 만들지 않는다.

## 3. durable state

하나의 versioned transactional store가 다음 aggregate를 소유한다.

- scenario/thesis/entry lifecycle
- position/open order/fill/protection projection
- risk reservations/approval/effect outbox
- kill/risk day state and monotonic kill epoch
- manage decisions/action claims
- learning raw events/trials/parameter versions
- health/recovery progress and ownership lease

JSON/JSONL은 export·백업으로 사용할 수 있으나 서로 연관된 상태의 원자 transaction authority가 아니다.
모든 schema는 migration version, checksum, unique identity, updated revision을 가진다.

## 4. coherent HealthSnapshot

```text
health_revision, as_of, coherent_watermark
source status/connectivity/baseline/sequence/last_event/max_age
clock_skew, mark-index divergence, source disagreement
exchange system/contract status, rate-limit budget, maintenance
store/supervisor/reconcile/protection status
```

field별 max-age를 갖고 coherent watermark 이후의 서로 다른 시점 자료를 한 snapshot으로 섞지 않는다.

### recovery state

```text
BOOTSTRAP -> RECOVERING -> RECONCILING -> READY
                         \-> HALT_NEW
                         \-> PROTECTIVE_ONLY
                         \-> FAILED
READY -> DEGRADED -> HALT_NEW/PROTECTIVE_ONLY -> RECONCILING -> READY
```

| 조건 | open position 없음 | open position 있음 |
|---|---|---|
| market data stale/incoherent | HALT_NEW, resting cancel 검토 | HALT_NEW, 보호 유지, destructive reconcile 금지 |
| exchange/account unknown | HALT_NEW | PROTECTIVE_ONLY, query/rearm/escalate |
| store corruption/unavailable | HALT_NEW | PROTECTIVE_ONLY, reduce-only recovery |
| protection debt | 해당 없음 | PROTECTIVE_ONLY, rearm or bounded exit |
| rate-limit exhaustion | HALT_NEW/backoff | 보호·query budget 우선 예약 |

READY 복귀는 연속 healthy samples, fresh baseline, reconcile parity, protection debt 0을 모두 요구한다.

## 5. crash-only startup

모든 시작은 recovery다.

1. mandatory singleton lease/flock 획득; 실패 시 exit 2
2. config/schema/endpoint boundary 검증
3. durable store open, migration/checksum, backup manifest 확인
4. kill/risk/event/outbox/order/position state replay
5. adapter truth와 open order/position reconcile
6. UNKNOWN order 수렴과 protection quantity rearm
7. market/account stream baseline + coherent health 확인
8. 08 manager 시작, 기존 포지션 ownership lease 획득
9. shadow/testnet execution service 시작
10. READY 이후에만 새 candidate/entry loop 시작

보호 재무장 실패는 warning 후 READY가 아니다. `PROTECTIVE_ONLY`에서 재시도·축소·supervisor escalation한다.

## 6. state owner와 supervision

- process singleton은 끌 수 없는 correctness invariant다.
- 각 position/order/effect aggregate는 owner lease와 fencing token을 가진다.
- worker는 heartbeat뿐 아니라 monotonic progress counter를 기록한다.
- supervisor는 stalled task를 restart하되 non-idempotent effect는 07 ledger에서 reconcile한다.
- 무한 retry 금지: TTL, bounded attempts, exponential backoff+jitter, circuit state를 기록한다.

## 7. public data transport

- REST/WS sequence gap, reconnect, snapshot+delta sync, ping/pong, max connection age를 처리한다.
- reconnect 뒤 baseline snapshot 전 fresh=false.
- contract info/status 변화는 01 health와 06 bracket version을 invalidate한다.
- 429는 Retry-After/weight budget을 존중하고, 418/maintenance는 circuit open.
- 주문·보호·reconcile에 필요한 testnet budget을 public bulk polling보다 우선한다.
- exception/log/URL에서 listen key/token/signature를 schema-aware redaction한다.

## 8. V2 -> V3 cutover

1. old scan freeze와 새 entry 생성 중단
2. legacy queue/outbox 신규 write 차단
3. versioned migration 또는 drain; 각 row checksum/owner 기록
4. open order/position/fill/protection을 adapter truth와 reconcile
5. V3 manager가 기존 position ownership 획득
6. idempotency/client-order compatibility 검증
7. shadow 또는 testnet에서 V3 execution service 활성화
8. old submit owner decommission 확인
9. V3 entry loop 활성화

두 tree가 unversioned state를 동시에 쓰거나 env OFF로 old system에 복귀하지 않는다. 실패 시 entry를 HALT하고
동일 V3 recovery를 반복한다. 코드 복귀는 git revert와 migration forward-fix로 수행한다.

## 9. 불변식

1. mainnet signed order client/endpoint/flag 0.
2. public mainnet data client는 read-only/credential-free.
3. singleton/ownership fencing을 env로 끌 수 없음.
4. corrupt/unknown state에서 risk increase 0.
5. reduce/protect recovery가 entry kill 때문에 갇히지 않음.
6. torn write와 cross-store partial commit 0.
7. READY 전 entry 0.
8. protection debt 상태에서 READY 0.
9. secret/plain credential log 0.
10. strategy별 infra/order path 0.

## 10. 완성 조건

> 2026-08-01 실물 동기화 감사 — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [x] typed config/mode/core6/env-governance tests — `infra/config.py` + `test_config_endpoints.py:9,25,30,59,82`
- [x] market-data/effect-plane import and endpoint boundary tests — `infra/endpoints.py`·`market_data.py:13-48` + `test_config_endpoints.py:110,121`·`safety_invariant_check.py`
- [~] transactional schema/migration/checksum/backup tests — migration 실재+테스트, **checksum·backup manifest 부재**(`rg 'backup|integrity_check'` src 0건)
- [x] crash-point replay and exactly-once outbox tests — `infra/effect_store.py` + `test_effect_store.py:148,173,415`·`test_shadow_x10_crash.py:112,146`
- [x] coherent HealthSnapshot/recovery state machine — `infra/health.py:12-112`·`recovery.py:12-114` + `test_health_recovery.py`(8 tests)
- [x] singleton/owner lease/fencing/supervisor tests — `process_lock.py`·`ownership.py`·`app/supervisor.py` + 각 테스트
- [x] startup order and protection recovery tests — `app/boot.py:1-40`·`runtime.py:70-97` + `test_boot_reconcile_i5.py`·`test_runtime.py:101,195`·`test_protection_claim.py`
- [x] rate governor/reconnect/secret redaction tests — `observe/sources/*`(backoff/reconnect)·`macro_transport.py:67 redact_url`·`notify.py` 토큰 마스킹 + 각 테스트
- [-] V2->V3 cutover migration and double-owner tests — V2 트리 `5dbc104` purge로 migration 대상 소멸(double-owner 축은 `test_process_lock.py`·`test_ownership_store.py`로 이미 커버)
- [x] safety invariant scan — `scripts/diagnostics/safety_invariant_check.py` + `test_config_endpoints.py:25,121`

