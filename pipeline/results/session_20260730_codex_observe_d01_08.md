# Session Result — Observe D01-07 approval + D01-08 end-to-end operation

- Date: 2026-07-30 KST
- Status: **D01-05·06·07·08 DECIDED — 대표님 승인 2026-07-30**
- Runtime/network: **not started**
- Phase change: **none**

## 1. 대표님 지시와 disposition

- `D01-07` 승인 → 상단 상태·A1~A16 결정표·closing 문구·parent map을 `DECIDED`로 동기화했다.
- 다음 cursor `D01-08`로 이동 → current-vs-target 증거를 분리한 end-to-end operational narrative를 작성했다.
- 작성 당시 `D01-05·06`은 `PROPOSED`였으나, 최종 독립검수 뒤 대표님이 D01-05·06·08을 모두 승인했다.

## 2. 역할과 조사 범위

| 역할 | 조사 범위 | disposition |
|---|---|---|
| lead | SSOT bootstrap, D01-07 governance sync, D01-08 통합 작성 | applied |
| researcher | actual composition·scan/watch/entry/effect/manage/learn/lifecycle/test trace | adopted |
| doc-curator/architecture mapper | D00/D01 authority terms, 7 branches, 12 decision points, duplication guard | adopted |
| safety-auditor | boot·capture·effect·protection·learning·shutdown failure branches | adopted |
| QA/safety review | D01-08 초안 REFUTE 및 closure review | all accepted findings closed |
| local deepseek-r1 | 축약 E2E 계약 모델-독립 order-path review | concrete vulnerability evidence 없음, S0 없음 |

사용 skill: `writing-plans`, `requesting-code-review`.

## 3. 검증된 current runtime

- composition root는 source/store/pipeline/worker/controller를 한 `build_runtime()`에서 조립한다:
  `app/bootstrap.py:431-984`.
- scan은 capture→registry/projection→levels→opinion→scenario를 한 symbol task에서 수행한다:
  `app/scan.py:738-855`.
- watch는 scenario leg CAS와 durable EntryIntent outbox를 같은 transaction으로 기록한다:
  `app/watch.py:88-203`, `infra/scenario_store.py:854-929`.
- entry는 intent별 current portfolio/book/depth를 다시 읽어 risk→claim→paper fill→STOP-first protection으로 잇는다:
  `app/entry_execution.py:335-387`, `690-973`, `1110-1232`.
- exit/manage는 latest observation과 open position을 읽고 같은 reducer executor를 공유한다:
  `app/exit_execution.py:236-278`, `674-721`, `app/ticks.py:318-402`.
- learning은 calibration·exit review·graduation proposal을 후행 lane으로 수행한다:
  `app/ticks.py:451-519`, `576-595`.
- 현행 shutdown은 worker stop→store close→lease release이고 executor는 `shutdown(wait=False)`다:
  `app/runtime.py:156-220`, `app/ticks.py:427-429`.
- current smoke는 background runtime과 actual manage/exit/recovery/shutdown 종단을 전부 검증하지 않는다:
  `tests/auto_trade/app/test_shadow_e2e_smoke.py:1-19`, `307-489`.

inspected code/tests에서 target `ObservationFrame`, consumer `AnalysisSnapshot`, generation publication gate,
`RuntimeDecision`, `RunGrant`, `RuntimePulse`, `HealthProof`, `ShutdownProof`, centralized `RecoveryCoordinator`,
`WorkerFailureFact` 구현은 찾지 못했다. 따라서 D01-08은 target contract이며 current implementation claim이 아니다.

## 4. D01-08 작성 범위

- RunGrant→Boot→Capture→Frame→Analysis→Scenario/Thesis→Intent→Risk→Claim→PaperFill/Protection→Manage→Learning
  identity spine
- async cadence와 durable handoff
- boot/composition closure와 partial-start cleanup
- FULL/PARTIAL/UNUSABLE capture, gap/censored/conflict/late generation
- valid no-trade·abstain·reject·defer·deny·error denominator
- exact risk prepare→claim observation→execution observation→fill→protection sequence
- open-position protect/exit/manage와 macro의 실제 OPTIONAL/ENHANCING 영향
- scoped fast-deny/slow-restore
- learning proposal boundary와 four replay grades
- shutdown/quiescence/forced-unclean/recovery-only restart
- D01-09 executable acceptance obligations

## 5. Files changed

- `01_flow_V3/01_observe/CODEX_DESIGN.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_observe_d01_07.md`
- this session result

기존 dirty `00_auto_trade/src/auto_trade/app/bootstrap.py`, `01_flow_V3/CHECKLIST.md`와 다른 untracked design
artifacts는 소유하거나 덮어쓰지 않았다.

## 6. Review disposition

### Accepted and applied

- **S1:** zero fill 뒤 protection이 이어지는 모호성 → no-position terminal과 partial/full protection 분리.
- **S1:** claim 뒤 execution observation 실패 시 CLAIMED/reservation dead-end → pending·bounded retry·UNKNOWN/reconcile.
- **S1:** 모든 worker GIVEN_UP을 fatal restart로 일반화 → dependency-required service closure 상실 때만 fatal.
- **S1:** reconcile이 base kill/account/store/fence authority load보다 앞섬 → base validate→reconcile→re-reduce.
- **S1:** open-exposure shutdown protection handoff·preserve/flatten intent·disposition 부재.
- **S1:** signed/order/account capability 0을 선언만 하고 negative acceptance에서 검증하지 않음.
- **S2:** Frame intrinsic completeness와 ConsumerDataReadiness 용어 혼합.
- **S2:** CaptureGenerationToken·analysis_id·RiskReservation·protection_revision identity 명칭 drift.
- **S2:** semantic replay의 frozen catalog/policy/recipe/code·byte parity·lookahead 0 축약.
- **S2:** clean shutdown/replay matrix, startup interruption fixture, fill-boundary exact read-set 누락.
- **Governance:** 미승인 하위 계약을 E2E로 우회 확정할 위험 → 선행/동시 승인 조건을 명시했고, 대표님의
  D01-05·06·08 동시 승인으로 이번 의존 조건은 충족.
- **S0-uncertain:** learning PIT helper 미배선에 대응하는 deliberate future-fact/holdout/direct activation acceptance
  누락 → D01-09 executable obligation으로 추가. 설계상 closure했으며 실제 proof는 D01-09가 소유한다.

### Rejected

- current implementation을 target처럼 서술했다는 반론: current-vs-target 표와 명시적 gap으로 분리되어 rejected.
- 01이 risk/effect/lifecycle authority를 탈취했다는 반론: 각 하위 owner를 참조만 하므로 rejected.
- boot/restart/shutdown이 부모 D00과 다르다는 반론: 수정 후 D00 순서와 정합해 rejected.
- 외부 주문경로를 허용했다는 S0 가설: signed/order/account endpoint를 금지하고 negative acceptance까지 요구해
  rejected.

### Final closure

- QA: 8개 수정 항목 **all CLOSED**, 신규 S0/S1 없음.
- Safety: 6개 안전 항목 **all CLOSED**, 신규 S0/S1 없음.
- Local deepseek-r1: 구체 취약점 근거 없음, S0 없음.

## 7. Verification

- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider -q
  tests/auto_trade/app/test_loops_architecture.py tests/auto_trade/app/test_supervisor.py
  tests/auto_trade/app/test_runtime.py` → **20 passed**.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths ...` → **PASS**.
- `git diff --check` → **exit 0**.
- runtime·collector·network 시작 없음.

## 8. Next cursor

D01-08은 대표님 승인으로 `DECIDED`다. 다음 cursor는 `D01-09 — acceptance proof·fault injection·결정표`다.
