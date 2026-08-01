# Session Result — Observe D01-07 worker failure·capability dependency

- Date: 2026-07-30 KST
- Status: **DESIGN DECIDED — 대표님 승인 2026-07-30**
- Runtime: **not started**
- Phase change: **none**

## 1. 대표님 지시

설계문서를 계속 작성하고 독립검수를 받는다.

## 2. Authority와 범위

- Authority read order: `PHASE.md` → `01_flow_V3/CHECKLIST.md` → `01_flow_V3/PLAN.md` →
  `01_flow_V3/01_observe/plan.md`/관련 설계 → 최신 session result.
- D01-07은 01 worker/source의 failure·progress fact와 dependency clause를 정의하고, 00이 소유하는 lifecycle,
  capability reducer, durable authority 계약에 통합한다.
- 코드 구현·runtime/collector 시작·Phase/체크리스트 완료 상태 변경은 하지 않았다.

## 3. 사용 역할·검수 채널

| 역할/채널 | 범위 | disposition |
|---|---|---|
| lead | SSOT bootstrap, 현행 코드 대조, D01-07 작성·통합 | applied |
| researcher | worker topology, failure propagation, health/recovery 경계 read-only 조사 | adopted |
| QA architecture reviewer | D00/D01 계약·runtime·테스트 REFUTE 및 2회 closure review | adopted |
| safety-auditor | kill/protection/executor/watchdog REFUTE 및 2회 closure review | adopted |
| local deepseek-r1 indie-review | 축약 설계 패킷 모델-독립 검수 | findings 실코드/계약 재대조 후 분류 |

사용 skill: `writing-plans`, `requesting-code-review`. 독립검수 규율은 `.claude/rules/review_stack.md`를 따랐다.

## 4. 검증된 현행 사실

- `CadencedLoop`는 tick exception/timeout을 흡수한다: `app/loops.py:64-79`.
- supervisor restart/GIVEN_UP은 coroutine exit/cancel/raise에만 도달한다: `app/supervisor.py:150-196`.
- entry/exit/manage/kill은 단일 reducer lock과 `max_workers=1` executor를 공유한다:
  `app/ticks.py:232-246`, `318-402`.
- runtime health는 account/store/owner를 hardcode한다: `app/ticks.py:706-719`.
- worker group은 critical callback에서 kill을 직접 trip하고 supervisor 상태를 health에 합성하지 않는다:
  `app/worker_group.py:279-360`.
- runtime은 background worker task death가 아니라 shutdown event를 기다린다: `app/runtime.py:120-135`.
- ForceOrder/notifier shutdown은 terminal join proof를 반환하지 않는다:
  `observe/sources/binance_ws.py:186-192`, `infra/notify.py:1217-1224`.

## 5. 작성·보완한 계약

- immutable `WorkerManifest`, `WorkerCatalog`와 별도 `ResourcePoolCatalog`
- `WorkerPulse` / `TickOutcome` / useful `WorkerProgressProof` 분리
- 공통 `LayerFailureFact`를 확장하는 typed `WorkerFailureFact`
- subject-scoped `ALL/ANY/K_OF_N` dependency clause와 versioned member set
- internal `RuntimeAuthorityReducer`와 external D00 `Control Supervisor` 권한 분리
- `KillFactProducer → KillAuthorityReducer → DurableKillAuthority → RuntimeAuthorityReducer input` 분리
- claim-time control TTL/sequence/authority-write/constraint revision fail-closed
- P0/P1 reserved execution capacity와 P3 admission 금지
- capture/effect fence 축 분리, orphan process absence+flock 확인 전 restart 금지
- 실제 account/store/fence provenance 없는 capability restore 금지
- readiness DAG startup, exposure-aware shutdown, sidecar `FORCED_UNCLEAN` proof
- crash/order/starvation/alternate/orphan fault acceptance matrix

## 6. Finding disposition

### Accepted and applied

- **S1:** internal/external supervisor authority collision.
- **S1:** WorkerFailureFact가 공통 failure envelope와 단절.
- **S1:** capture-generation fence를 effect ownership fence로 오용.
- **S1:** conditional dependency closure 표현력 부족.
- **S1:** 비선점 P3가 P0/P1 protection을 굶길 수 있음.
- **S1:** claim-time reducer self-failure 집행자 부재.
- **S1:** hardcoded optimistic health가 restore proof로 오인될 수 있음.
- **S1:** orphan executor 뒤 이전 process 부재/flock 확인 없는 재기동 위험.
- **S1:** failure journal append 실패가 reducer에 전달되지 않는 sequence gap.
- **S1:** RuntimeConstraint와 DurableKillAuthority mutation owner 혼동.
- **S2:** identity lineage, K/member-set identity, startup DAG, notifier health, sidecar shutdown, crash-window acceptance.
- **S3:** capability vocabulary 참조를 D00-04에서 D00-03으로 교정.

### Rejected after source/contract check

- indie-review의 “public unauthenticated mainnet GET가 real-money leak” S0: 프로젝트 allowlist상 공개 시장데이터
  read-only이므로 **rejected**.
- indie-review의 “sidecar가 주문을 실행한다” 전제: inspected sidecar는 observation/operator channel이고 주문
  실행 근거가 없어 **rejected**.
- indie-review의 구현되지 않은 proposed type에서 `None` runtime 오류 주장: 설계 패킷에 없는 구현을 가정해
  **rejected**.
- watchdog mutation 권한 확대 S0: 외부 supervisor의 trading mutation을 명시적으로 금지해 **rejected**.

### Uncertain / deferred

- 수치 TTL, cadence, restart count, executor pool 크기는 D00-08B 측정 전 임의 확정하지 않았다.
- D01-07 설계 수치(TTL·cadence·restart count·pool size)는 D00-08B 측정 전 임의 확정하지 않는다.

## 7. 변경 파일

- `01_flow_V3/01_observe/CODEX_DESIGN.md` — D01-07 본문·fault matrix·제안 결정표
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md` — parent map cursor를 D01-07까지 동기화
- 이 session result

`00_auto_trade/src/auto_trade/app/bootstrap.py`, `01_flow_V3/CHECKLIST.md` 등 기존 dirty 변경은 이 세션에서
소유하거나 수정하지 않았다.

## 8. 검증

- Lead: `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider -q
  tests/auto_trade/app/test_loops_architecture.py tests/auto_trade/app/test_supervisor.py
  tests/auto_trade/app/test_runtime.py` → **20 passed**.
- Lead: 관련 app/infra 7개 파일 `python3 -m py_compile` → **exit 0**.
- Lead: `python3 scripts/diagnostics/safety_invariant_check.py --paths ...` →
  **safety invariant check: PASS**.
- Lead/QA: `git diff --check` → **exit 0**.
- Safety reviewer의 더 넓은 targeted runtime/health/recovery test selection → **43 passed**.
- QA final closure: 기존·신규 잔여 항목 **all CLOSED**, 신규 S0/S1 없음.
- Safety final closure: P0/P1 reserved capacity와 kill authority boundary **both CLOSED**, 신규 S0/S1 없음.
- Local deepseek-r1 재검수는 실행 완료했으나 public GET를 S0로 오인하고 sidecar 주문을 가정하는 등 패킷과
  상충한 finding이어서 모두 0-A/0-D 재대조 후 rejected했다. 모델 독립성 채널을 통과했다는 사실을 정확성
  승인으로 과장하지 않는다.

## 9. 다음 cursor

대표님이 2026-07-30 D01-07을 승인해 **DECIDED**로 승격했다. 다음 설계 cursor는
`D01-08 — 완료 시 end-to-end 작동 방식`이다.
