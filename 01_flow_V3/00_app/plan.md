---
type: implementation_plan
status: active
updated: 2026-07-16
component: 00_app
tags: [crypto, flow_v3, app, orchestration, tdd, migration]
authority: detailed implementation plan
goal: Goal.md
research: research.md
---

# 00_app - 세부 구현 계획

> **구현 순서 결정:** 00 문서/계약은 지금 확정한다. 00 생산 코드는 01~10 public API가 모두 존재한 뒤
> 마지막에 조립한다. 이 문서의 contract test는 하위층이 맞춰야 할 consumer contract이며,
> 미구현 층을 대신하는 production stub을 허용하지 않는다.

## 0. 완료 정의

00이 완료됐다고 판정하려면 다음이 동시에 참이어야 한다.

- `PYTHONPATH=00_auto_trade/src python -m auto_trade.app`이 **paper 섀도우(@ mainnet 데이터)로만** 부팅된다(구조확정 4 — binance_virtual 삭제).
- boot가 singleton -> store integrity -> broker reconcile -> health -> workers 순서를 지킨다.
- scan/watch/position/reconcile/admin loop가 public port만 호출하고 비즈니스 로직이 0이다.
- loop overrun, stale input, queue pressure, worker death가 명시적 health state로 나타난다.
- 모든 risk-increasing intent가 05 -> 06 -> 07을 통과한다.
- WS/admin/export에서 broker submit으로 가는 호출 경로가 없다.
- 같은 tick/decision/restart에서 주문 상태 변경이 exactly once다.
- 외부 watchdog이 supervisor 포함 process liveness를 독립적으로 판단할 수 있다.
- 기존 `bot.py`와 V3가 같은 ledger/order authority를 동시에 소유하지 않는다.

## 1. 먼저 고칠 문서와 디렉터리 계약

### Task 1.1 - Python package 경로 정상화

**수정 파일**

- Modify: `01_flow_V3/PLAN.md`
- Modify: `01_flow_V3/README.md`
- Modify: `01_flow_V3/00_app/Goal.md`
- Modify later: 모든 `01_flow_V3/<layer>/Goal.md`의 `code_target`
- Modify: `00_auto_trade/README.md`
- Create: `00_auto_trade/src/auto_trade/__init__.py`
- Create later: `00_auto_trade/src/auto_trade/{app,observe,levels,strategy,scenario,entry,risk,execute,manage,learn,infra}/`

**변경 내용**

- 번호 디렉터리는 문서/인덱스다.
- 생산 import package는 `auto_trade`다.
- 실행 명령은 `PYTHONPATH=00_auto_trade/src python -m auto_trade.app`다.
- 존재하지 않는 roster/builder 현재형 주장을 `planned`로 수정한다.
- `tests/test_auto_trade_scenario_families.py`의 sys.path flat-import 패턴은 04 구현 때 정상 package import로 교체한다.

**검증**

```bash
PYTHONPATH=00_auto_trade/src python3 -c 'import auto_trade'
rg -n 'from 00_auto_trade|import 00_auto_trade' 00_auto_trade tests
```

### Task 1.2 - 00 Goal 모순 개정

**수정 파일:** `01_flow_V3/00_app/Goal.md`

- `threads / asyncio` 선택지를 `asyncio Python 3.9 compatible supervisor`로 확정한다.
- `Stage-2 전 장기 수집 금지`를 삭제하고 `paper shadow는 명시 기동 시 장기 실행 가능`으로 바꾼다.
- singleton은 `10 primitive / 00 exactly-one call site`로 소유권을 분리한다.
- 1h heartbeat를 최종 backstop이라 부르지 않고 외부 watchdog을 필수화한다.
- `WS enqueue-only`, `DEGRADED`, bounded queue, failure matrix, write authority를 불변에 추가한다.

## 2. public port 계약

### Task 2.1 - 앱 전용 타입

**Create:** `00_auto_trade/src/auto_trade/app/types.py`

```python
class RuntimePhase(Enum):
    CREATED = "created"
    STARTING = "starting"
    RECONCILING = "reconciling"
    RUNNING = "running"
    DEGRADED = "degraded"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"

@dataclass(frozen=True)
class TickContext:
    tick_id: str
    started_monotonic: float
    deadline_monotonic: float

@dataclass(frozen=True)
class LoopHealth:
    name: str
    last_started_monotonic: Optional[float]
    last_completed_monotonic: Optional[float]
    consecutive_failures: int
    restart_count: int
    lag_seconds: float
    state: str

@dataclass(frozen=True)
class AppHealth:
    phase: RuntimePhase
    mode: str
    kill_state: str
    data_state: str
    loops: Mapping[str, LoopHealth]
```

타입은 상태만 운반한다. strategy/risk/broker 필드를 복제하지 않는다.

### Task 2.2 - dependency ports

**Create:** `00_auto_trade/src/auto_trade/app/ports.py`

Protocol 이름과 책임:

- `BootPort.load_settings() -> RuntimeSettings`
- `SingletonPort.acquire() -> LockLease`
- `ReconcilePort.bootstrap() -> ReconcileReport`
- `ScanPipelinePort.run_scan(tick: TickContext) -> ScanReport`
- `ScenarioWatchPort.run_watch(tick: TickContext) -> WatchReport`
- `PositionManagePort.run_manage(tick: TickContext) -> ManageReport`
- `RuntimeReconcilePort.run_reconcile(tick: TickContext) -> ReconcileReport`
- `AdminExportPort.run_export(tick: TickContext) -> ExportReport`
- `HealthSink.write(health: AppHealth) -> None`
- `AlertPort.send(event: RuntimeAlert) -> None`

00은 이 Protocol만 안다. 구 `trade`/`bot_app` import를 금지하는 architecture test를 둔다.

## 3. TDD - contract tests 먼저

### Task 3.1 - test scaffolding

**Create**

- `tests/auto_trade/conftest.py`
- `tests/auto_trade/app/test_boot.py`
- `tests/auto_trade/app/test_runtime.py`
- `tests/auto_trade/app/test_supervisor.py`
- `tests/auto_trade/app/test_backpressure.py`
- `tests/auto_trade/app/test_architecture.py`
- `tests/auto_trade/app/fakes.py`

`fakes.py`는 테스트 전용 spy/fault injector다. production package에는 fallback/stub을 넣지 않는다.

### Task 3.2 - RED: boot order와 모드

테스트:

- `test_boot_order_is_lock_store_reconcile_health_workers`
- `test_boot_rejects_unknown_mode_before_workers_start`
- `test_boot_failure_releases_lock_lease`
- `test_second_process_contract_exits_two`
- `test_no_worker_starts_before_reconcile_completes`

실행:

```bash
PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/app/test_boot.py
```

예상 RED: `auto_trade.app.runtime` 미존재.

### Task 3.3 - RED: loop failure/backpressure

- `test_scan_exception_does_not_clear_active_scenarios`
- `test_scan_overrun_coalesces_instead_of_overlapping`
- `test_stale_required_fields_prevent_watch_fire`
- `test_queue_full_is_visible_and_never_silent_drop`
- `test_scan_lag_degrades_new_entries_but_manage_and_reconcile_continue`
- `test_cancelled_worker_cleans_up_and_propagates_cancellation`

### Task 3.4 - RED: idempotency와 경계

- `test_duplicate_watch_tick_uses_same_decision_identity`
- `test_restart_mid_submit_waits_for_reconcile`
- `test_ws_event_cannot_call_submit`
- `test_admin_export_cannot_mutate_trading_store`
- `test_app_package_imports_no_trade_or_bot_app_modules`

## 4. production implementation slices

### Task 4.1 - RuntimeController

**Create:** `00_auto_trade/src/auto_trade/app/runtime.py`

```python
class RuntimeController:
    async def start(self) -> None: ...
    async def run_forever(self) -> None: ...
    async def run_once_scan(self) -> ScanReport: ...
    async def stop(self, reason: str) -> None: ...
    def health(self) -> AppHealth: ...
```

구현 규칙:

- constructor injection only
- state transition lock 1개
- start/stop idempotent
- stop event는 모든 loop가 공유
- worker 시작 전 reconcile 완료
- boot 실패 시 역순 cleanup

### Task 4.2 - CadencedLoop

**Create:** `00_auto_trade/src/auto_trade/app/loops.py`

```python
@dataclass(frozen=True)
class LoopPolicy:
    name: str
    interval_seconds: float
    timeout_seconds: float
    max_jitter_seconds: float
    critical: bool

class CadencedLoop:
    async def run(self, stop: asyncio.Event) -> None: ...
```

- fixed-delay가 아니라 monotonic deadline 기준
- previous tick 실행 중이면 겹치지 않고 coalesce
- timeout/error/cancel을 구분
- sleep interval 숫자는 10 typed settings에서 주입

### Task 4.3 - TaskSupervisor

**Create:** `00_auto_trade/src/auto_trade/app/supervisor.py`

현재 구현 증거: worker 비중첩 실행, rolling restart budget, exponential backoff, critical failure callback,
정상 stop과 worker 자체 `CancelledError` 구분, 정수 restart budget 검증을 테스트로 고정했다. 외부 failure
domain watchdog과 boot/reconcile composition은 아직 잔여다.

```python
@dataclass(frozen=True)
class RestartPolicy:
    max_restarts: int
    window_seconds: float
    initial_backoff_seconds: float
    max_backoff_seconds: float

class TaskSupervisor:
    async def run(self, stop: asyncio.Event) -> None: ...
    def register(self, spec: WorkerSpec) -> None: ...
```

- same-name 중복 등록 거부
- rolling restart budget
- critical worker budget 소진 -> RuntimePhase.FAILED + new-risk block
- noncritical admin 실패는 trading loops를 죽이지 않음
- supervisor heartbeat는 독립 HealthSink로 기록

### Task 4.4 - Health and liveness

**Create:** `00_auto_trade/src/auto_trade/app/health.py`

- atomic heartbeat file payload: schema version, pid, process start id, monotonic/UTC timestamp, phase,
  last manage/reconcile completion
- secret/config 값 기록 금지
- liveness 판정 함수는 wall-clock rollback에 의존하지 않고 process-start + monotonic age 사용
- external checker 구현은 `auto_trade.storage.watchdog`가 소유하고 00은 heartbeat만 발행

### Task 4.5 - Entrypoint

**Create**

- `00_auto_trade/src/auto_trade/app/__init__.py`
- `00_auto_trade/src/auto_trade/app/__main__.py`
- `00_auto_trade/src/auto_trade/app/composition.py`

`composition.py`만 concrete 01~10 adapter를 import한다. `runtime.py`와 loops는 ports만 import한다.
하위층 API가 하나라도 없으면 import error를 숨기지 않고 assembly incomplete로 실패한다.

CLI 명령:

- `run`: 명시 장기 paper-섀도우 runtime (mainnet 데이터)
- `scan-once`: 단발 scan contract check
- `health`: persisted health read-only 출력

행동 방식은 CLI command로 명시하며 env feature toggle로 만들지 않는다.

## 5. loop별 조립 계획

### Task 5.1 - scan

호출 순서:

```text
observe.capture -> levels.build -> strategy.evaluate -> arbiter.select -> scenario.build_and_enqueue
```

- coherent watermark 하나를 tick 전체에 운반
- 심볼 병렬성은 bounded semaphore
- 한 심볼 실패가 다른 심볼을 지우지 않음
- active scenario를 scan 결과 빈 배열로 삭제하지 않음

### Task 5.2 - scenario watch

```text
scenario.read_active -> observe.latest_required_fields -> entry.evaluate -> risk.evaluate -> execute.submit
```

실제 호출은 `ScenarioWatchPort` 내부에서 수행하며 00은 port 1회 호출만 한다. 00이 06/07을 직접 조립하지
않는 이유는 05의 decision/idempotency 경계를 보존하기 위해서다.

### Task 5.3 - position manage

```text
execute.positions -> manage.decide_one_action -> risk.evaluate_mutation -> execute.submit
```

- 한 position revision당 same-tick action 1개
- reduce-only/protective exit carve-out도 06 policy API를 통과
- reverse는 exit 완료 뒤 새 반대 candidate를 03->04->05로 되돌림

### Task 5.4 - reconcile

- UNKNOWN order를 REJECTED로 바꾸지 않음
- broker snapshot freshness/sequence 검증
- position qty 증가 확인 시 protection re-arm 완료 전 신규 risk 증가 block
- local/broker state sync는 10 atomic transaction API만 사용

### Task 5.5 - admin/export

- read model만 읽음
- dashboard JSON만 tmp -> fsync -> replace
- gross-R fallback은 `net_r` 키에 쓰지 않음
- Telegram command는 typed command queue를 통해 scan trigger/stop만 요청하고 trading state를 직접 변경하지 않음

## 6. 설정 계획

00이 소비할 숫자 설정:

- scan/watch/manage/reconcile/export interval
- 각 loop timeout/jitter
- queue capacity
- restart budget/window/backoff
- health heartbeat interval/stale threshold
- graceful shutdown timeout

모두 `auto_trade.storage.settings.RuntimeSettings`에서 parse/validate한다. 다음 env는 V3로 이식하지 않는다.

- `*_ENABLED`
- 구/신 entry mode 선택
- supervisor disable
- singleton disable
- risk/order path 우회

테스트에서 값 교체는 dataclass constructor를 사용하고 process env를 변조하지 않는다.

## 7. 기존 파일 수정/삭제/보완 계획

### 즉시 문서 정정

| 파일 | 작업 | 이유 |
|---|---|---|
| `00_auto_trade/README.md` | MODIFY | 존재하지 않는 코드 현재형 주장 제거, src layout 명시 |
| `00_auto_trade/00_app/README.md` | MODIFY | waiting 문구를 Goal/research/plan/Phase 5-B 상태로 교체 |
| `01_flow_V3/PLAN.md` | MODIFY | Phase 0에 00 runtime contract 추가, 금지된 live 전환 문구 제거 |
| `01_flow_V3/00_app/Goal.md` | MODIFY | shadow 장기 운영, asyncio, failure/backpressure/watchdog 계약 반영 |

### 구현 중 하베스트 후 cutover까지 유지

| 파일 | 작업 | cutover 조건 |
|---|---|---|
| `trade/infra/state/singleton_guard.py` | KEEP then RETIRE | V3 singleton subprocess tests + entrypoint 전환 |
| `bot_app/loops.py` | KEEP then RETIRE | V3 전체 loop/supervisor soak + no consumer 확인 |
| `bot_app/state.py` | KEEP then RETIRE | V3 stores/reconcile migration 완료 |
| `bot_app/background_admin.py` | KEEP then RETIRE | V3 display exporter parity 확인 |
| `bot.py` | KEEP then REPLACE ENTRYPOINT | 열린 주문/포지션 drain/reconcile 및 단일 process 증명 |

### 즉시 삭제하지 않을 것

- dirty worktree의 기존 user 변경
- `trade/`와 `bot_app/` 생산 코드
- 기존 state/log/trade journal
- 현재 테스트 중 V3가 아직 대체하지 않은 회귀 테스트

### 최종 삭제 기준

삭제는 `rg` 호출부 0만으로 부족하다. 다음을 모두 만족해야 한다.

1. V3 replacement test 존재
2. open state migration/reconcile 증거 존재
3. bot entrypoint가 V3만 import
4. 구 submit seam 호출부 0
5. shadow runtime smoke 후 대표님 cutover 명시 지시

## 8. cutover runbook 계획

**Create later:** `01_flow_V3/00_app/CUTOVER.md`

1. old scan stop
2. 신규 scenario enqueue 동결
3. open scenarios/orders/positions inventory export
4. UNKNOWN/pending orders terminal reconcile
5. old process stop + singleton holder 0 확인
6. state schema version migrate 또는 queue drain
7. V3 boot in no-risk-increase state
8. protection/reconcile/health 확인
9. paper shadow single order path smoke
10. old entrypoint decommission

되돌림은 process stop + git revert다. env로 old/new runtime을 선택하는 스위치는 만들지 않는다.

## 9. 검증 명령

### 매 슬라이스

```bash
PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade/app
python3 -m compileall -q 00_auto_trade/src/auto_trade
```

### architecture/safety

```bash
rg -n 'broker\.submit|trade\.|bot_app\.' 00_auto_trade/src/auto_trade/app
rg -n 'fapi\.binance\.com|api\.binance\.com|LIVE|REAL|PROD|MAINNET' 00_auto_trade/src/auto_trade
rg -n '[A-Z0-9_]+_ENABLED' 00_auto_trade/src/auto_trade
```

허용되는 문자열은 prohibition/host rejection test뿐이며 safety lint가 문맥을 판정한다.

### 최종 00 검증

```bash
PYTHONPATH=00_auto_trade/src pytest -q tests/auto_trade
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.app scan-once
PYTHONPATH=00_auto_trade/src python3 -m auto_trade.app health
python3 scripts/diagnostics/safety_invariant_check.py
```

## 10. 단계 체크리스트

- [x] 전체 PLAN/00~10 Goal 교차 읽기
- [x] 현재 00/live runtime 재고 조사
- [x] Python 3.9/runtime/package 제약 조사
- [x] 외부 공식자료 조사
- [x] 적대 검수 finding 흡수
- [x] package 경로/Goal/README 정정
- [x] 01~10 핵심 public contract API 구현 (각 층 plan의 advanced/durable adapter는 계속 추적)
- [x] 00 contract tests RED
- [x] RuntimeController/CadencedLoop GREEN
- [x] TaskSupervisor GREEN (2026-07-16, async non-overlap, rolling restart budget,
  critical GIVEN_UP callback, stop suppression)
- [~] integration/restart/backpressure tests — 01→04·claim/fill/management 통합은 착지 완료
  (`test_shadow_e2e_smoke.py:307,399`·`test_shadow_x10_crash.py`·`test_manage_pending_restart.py`), **실제 잔여 = bounded backpressure뿐** (2026-08-01 실물감사)
- [ ] external watchdog ops wiring — `crypto_ctl.py:374` 간접 추론만, `infra/watchdog`·heartbeat artifact 부재
- [x] paper shadow smoke — `tests/auto_trade/app/test_shadow_e2e_smoke.py:307,399` + 라이브 가동 중 (실물감사 2026-08-01)
- [-] cutover runbook dry-run — 실 cutover 2026-07-20 05:04 완료(PHASE.md)로 dry-run 대상 소멸, runbook 문서만 미작성

## 11. 다음 실행점

00 문서 계약을 상위 PLAN에 반영한 뒤 **01_observe research -> plan -> TDD 구현**으로 이동한다.
01부터는 `ObservationFrame`, freshness, `TradeabilityState`를 먼저 만들고, detector 실행 소유권을
03으로 고정한다. 00 생산 조립은 10까지 완료된 뒤 이 문서 Task 3부터 실행한다.

## 3-part 설계 반영 (2026-07-17 — 조립·discovery·PortfolioSnapshot, lead 재검증)

> 핵심 판정: supervisor=견고(KEEP), runtime/loops/ports/types=KEEP+EXTEND, **entry_service=RELOCATE**(app/ 유일 도메인 직수입 — 05→06→07 join이 thin-shell에 새어듦, S2 latent → entry/ 또는 application_services로 이동, app=ports-only). composition/__main__/health = 미구현 CREATE.
> **★경계 확정 (00↔infra I5b)**: 00 `composition.py` = weapons discovery→3레지스트리 조립→**boot 불변식 7**(construction-time, 위반=`WeaponAssemblyError` 기동실패) / infra startup step-2 = `config.strategy_ids ⊆ manifest id`(runtime-time, 위반=`RecoveryState.FAILED`+entry 미기동). 조립 id-set은 reconcile 전에 BootPort 주입.
> **★PortfolioRiskSnapshot 생산자(전 repo 생산 0 — 재확인)**: 00이 필드 손조립 금지(version-coherence 3축 짝짓기 = I3c 동종 TOCTOU 도메인 판정) → **risk/07 read-model reducer 신설**이 fold(projection+mark+stop+reservations+AuthorityVersionStore), 00은 `PortfolioSnapshotPort.current(watermark)` 프로토콜 소비만. tick당 단일 coherent watermark pin.

- [x] **Task 4.6 weapons discovery** — composition.py: `weapons/*/manifest.py` 스캔→`WEAPON` 수집→3레지스트리 조립→불변식 7(⑤declared_trigger_keys⊆evaluators 포함)→위반=기동실패. ⑦weapon간 import 금지=arch test. id-set을 BootPort 주입→infra step-2 소비. ✅실물감사 2026-08-01: `app/composition.py:67-197`·`strategy/manifest.py:199-225` + `test_composition.py:184,204,236,292-335`
- [ ] **Task 4.7 RecoveryDecision 배선** (그록 S1 봉합) — `ReconcileReport` bool 평탄화 제거→`RecoveryDecision(state+actions)` 운반. RecoveryState→RuntimePhase 매핑(FAILED→FAILED·HALT_NEW/PROTECTIVE_ONLY→DEGRADED). workers에 allow_new+allow_reduce_only 액션셋 전달. AuthorityVersionStore→recovery 입력(I3c 착지 후).
- [~] **Task 4.8 loop 실패 escalation** (codex R8 봉합) — **핵심 착지 2026-08-01**: CadencedLoop critical flag+연속실패 예산(5)→`LoopEscalation` raise→supervisor 재시작 예산→GIVEN_UP→kill trip(`loops.py`+`worker_group.py` critical 표 주입) + AppHealth에 per-loop health 노출(`types.py AppHealth.loops`·`runtime.health()`) + 회귀 테스트 2종(`test_loops_architecture.py`). **잔여 = 단일 phase reducer**(AppHealth에 kill_state/data_state 미편입) · noncritical GIVEN_UP→DEGRADED 통지.
- [x] **Task 4.9 PortfolioSnapshotPort** — ports.py 프로토콜 선언(00), concrete reducer=risk/07 신설(00 조립 금지). watch/manage tick 1회 호출→prepare/manage thread. ✅실물감사 2026-08-01: `app/ports.py:77-84`·`risk/portfolio_reducer.py:208`·`app/ticks.py:602-614` + `test_portfolio_reducer.py`
- [ ] **Task 4.10 shutdown+이전** — runtime.stop/WorkerGroup.stop에 deadline(hang worker 무한블록 차단). EntryPreparationService 이전(app=ports-only). substring→I3d typed isinstance.
- [ ] 확장: `TickContext`에 as_of/version = coherence 토큰(cross-tick torn-read 차단) · proof manifest를 health heartbeat 페이로드 겸용(외부 watchdog 단일 artifact).
- [ ] ports.py 확장: ScenarioWatchPort/PositionManagePort/HealthSink/AlertPort 등(plan Task 2.2 약속분, 현 4개뿐) + AppHealth에 kill_state/data_state/loops(현재 누락).

### 미확인
WeaponManifest·composition·startup coordinator·AuthorityVersionStore 전부 코드 미존재(설계 확정만) — 00 구현은 03 S9·10 I3c/I5b 착지 후. CadencedLoop의 supervisor 등록 방식 = composition 부재로 조건부 flag.


<a id="dx00"></a>
## 2026-09-11 DX00 다음 GOAL 인수

**목적:** 중앙 `PLAN.md#desk-exposure-goal`의 DX00~09와 기존 잔여 큐를 zero-context에서 실행한다.
09-11 대표님 명시 GOAL로 착수했다. baseline806파일·원문해시·실행 경로·S12 RUNNING을 인수했다.
공급 권한과 실제 수신/운영 반영은 진행 중이다. [실행 근거](../../pipeline/results/session_20260911_desk_exposure_execution.md).

- [ ] 1. PHASE→CHECKLIST→중앙 DX→각 오너 plan→
  `pipeline/results/session_20260911_desk_scenario_exposure.md`와 이전 algorithm_continuation 인계를 읽는다.
  source.docx SHA256 `92b533eae43b04127080abaaeb4813f3b19a3d57e95207d16c714b0cbb24f33d` 및
  원문 P001~P385·참조 이미지·requirements coverage를 bundle에서 확인한다.
- [ ] 2. git dirty·실제 source/테스트 hash·설정 구조를 확인한다. 기존 엔진8011/1skip·소비자347은
  이전 동결 소스의 증거이며 현재 새 작업의 회귀 결과가 아니다. 사용자가 바꾼 내용을 되돌리지 않는다.
- [ ] 3. 11 replay의 DX08 절에 따라 기존 S12 고정 A/B 실제 상태를 판정한다. 원 PID를 생성시각/command line 없이
  신뢰하지 않는다. 실행중·미확인·완료·실패를 나누고 중복 기동하지 않는다. running이면 독립 DX01/07 준비를 계속한다.
- [ ] 4. provider별 공식 문서·보유권한·실응답·payload·보존 시작·coverage inventory를 DX01에 채운다.
  현재 무료/유료 선호와 credential 보유는 미확인이다. 답이 없으면 기존 보유 우선, 새 구매/발급은 하지 않는다.
  단순 '키 있나요'로 모든 작업을 멈추지 말고 parser/저장/무료 원천/fixture/UI/엔진 구현을 병행한다.
- [ ] 5. 현재 제공되는 shell/인라인 함수, engine 조립, 장기 process의 resource budget을 확인하고
  task_packet으로 영향 파일을 고정한다. live 자원 probe는 `safe-probe`, UI는 `impeccable`을 적용한다.

```powershell
.venv/Scripts/python.exe -B scripts/research/session_bootstrap.py --latest 3
.venv/Scripts/python.exe -B scripts/research/task_packet.py --goal 'DX data scenario exposure campaign integration' --paths 00_auto_trade/src/auto_trade/market_data/models.py 00_auto_trade/src/auto_trade/setup/models.py 00_auto_trade/src/auto_trade/risk/models.py 00_auto_trade/src/auto_trade/position/models.py 00_auto_trade/src/auto_trade/app/bootstrap.py scripts/ops/crypto_desk.py scripts/ops/desk/shell.html
```
Expected: 현재 phase/인수경로와 실제 영향·검수 역할 출력. 이 명령은 구현/운영 상태 검증을 대신하지 않는다.

<a id="dx07"></a>
## 2026-09-11 DX07 Desk의 같은 시점 데이터 조립

**Files:** `scripts/ops/crypto_desk.py:1608`, `scripts/ops/desk_data.py`,
`scripts/ops/desk/shell.html`, `dashboard/crypto_reader.py`, `dashboard/desk_interpretation.py`,
`00_auto_trade/src/auto_trade/app/bootstrap.py`, `app/scan.py`, `app/watch.py`, `app/manage_execution.py`.
UI 세부 구현과 테스트는 `DESIGN_DESK_V2.md#desk-image-20260911`의 DX07을 소유 계약으로 삼는다.

- [ ] source→snapshot→MarketEvidenceState→ScenarioHypothesis→TradeCampaignView/ExposureTarget→Desk read model을
  명시 dependency injection으로 연결한다. 읽기 요청 때문에 새 store/collector를 중복 기동하지 않는다.
- [ ] source의 빠른 tick, 중간 positioning, 느린 onchain/cohort를 각 원래 cadence로 수집·캐시한다.
  화면 3초 poll을 onchain freshness라고 표시하지 않는다. 엔진 결정시점과 현재 조회값의 차이도 함께 보여준다.
- [ ] `/api/observe`·`/api/trade` 확장 필드의 source digest/as_of를 보존하고 원천 조회는 서버에서 수행한다.
  새 endpoint는 조회용 serializer만; UI 클릭으로 vendor 가입/계정조회/주문이 발생하지 않는다.
- [ ] 기존 GET/POST·권한·origin·poll 취소·단일인스턴스·graceful shutdown/lease를 유지한다.
  리포트의 예시 비율·threshold를 UI에서 계산해 engine에 전달하지 않는다.

<a id="dx09"></a>
## 2026-09-11 DX09 통합·회귀·최종 인계

- [ ] 1. DX01~06과 S06/S10/S11/S12/S13~S18의 **중앙 체크박스 및 실제 잔여 계약**을 대조한다.
  같은 S13/S15 작업을 DX 작업과 중복 구현하지 않는다. 미완료/외부의존/평가불가를 항목별로 남긴다.
- [ ] 2. fixture에서 Observe→의견→Scenario→Entry→Risk→Execute→Manage→Learn을 실제 조립해
  partial/add/reduce/re-add/hedge/kill/expiry/restart·cash 대사를 검증한다. dead helper만으로 완료하지 않는다.
- [ ] 3. 관련 테스트→엔진 전체→Desk/복기 소비자→실브라우저의 순으로 검사한다.
  source/test hashes를 각 실행 전후와 실행 간 비교하고 변경됐다면 결과를 동일 버전으로 합산하지 않는다.
- [ ] 4. review-priority는 데이터 인과성·포지션/현금 2렌즈와 기존 deep/indie-review를 적용한다.
  unavailable 채널·실행 실패·모델 계열·findings의 accepted/rejected/uncertain 근거를 기록한다.
- [ ] 5. 기존 §15.5 위임과 최신 대표님 지시 범위에서 필요한 paper/Desk 반영을 수행한다.
  포지션·pending·kill·source identity·복구·정기 발화가 실제 반영됐는지 확인한다. 스키마 migration은
  백업·fixture 이행 결과·single instance/복구 증거를 먼저 마련한다. 이번 계획 세션에는 실행하지 않는다.
  - 09-13 S16 정기 pickup은 기존 registry/실제24h start·done·receipt로 확인했다. 새 scheduler가
    필요한 상태는 아니다. 일부 thread/job 중복은 기존 slot 소유 규약의 skip이며 신규 생산 성공과
    구분한다. Direction 예약 실패92건과 LLM 마지막 full-cycle 오류의 회복 검증은 남아 있다.
    [읽기 전용 감사](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/s16_control/results.md).
  - OI 발표와 최신 가격의 서로 다른 5m 창을 비교하는 코드 반례를 수정했다. 기존600s 신선도 범위의
    과거 확정봉을 충분히 읽고 13개 OI 시각에 정확히 대응시킨다. 늦은 발표 뒤 반대 가격·중간봉 누락
    반례 포함 방향 축53 passed, 공용 freshness 상한 재사용 후 표적3 passed. 원 운영 ValueError와의
    직접 일치·자연 예약 재실행 회복은 미확인이다. [출력](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/verification/s16_oi_alignment.txt).
- [ ] 6. 원문 requirement coverage·실제원천 표본·모델/현금/시점·5화면 증거와 다음 조건을 같은 세션 결과에 남긴다.
  Phase는 검증된 milestone만, CHECKLIST는 지시별 한 줄만 동기화한다.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade
.venv/Scripts/python.exe -m pytest -q tests/test_crypto_desk.py tests/test_crypto_dashboard_app.py tests/test_desk_direction_axes.py tests/test_desk_historical_series.py tests/test_desk_interpretation.py tests/test_desk_time_axis.py tests/test_desk_route_contract.py tests/test_daily_self_review.py tests/test_hyperliquid_dashboard.py
node tests/desk_chart_harness.mjs
node tests/desk_navigation_harness.cjs
.venv/Scripts/python.exe -B scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade scripts/ops/crypto_desk.py dashboard/crypto_reader.py
```
위 명령의 pass 수는 실행 후만 기입한다. 느린 회귀를 중단했다면 통과가 아니다.
브라우저 실제 width/state 검증은 Desk §23에 따른다. 기존 `scripts/ops/desk`의 dormant 테스트와 실제 UI 결과를 구분한다.

**종료 판정:** 모든 구현/검증 결과가 있는 항목은 complete, 구독/새 키/접근권한 미충족은 blocked_external,
OOS 표본 부족·효과 불확실은 INCONCLUSIVE, 사용자가 하지 말라고 한 범위는 명시 보류다.
전체 GOAL을 자료명세/예쁜 화면/표적 테스트 성공으로 축소하지 않으며, 자원·사용시간만으로 완료 선언하지 않는다.
