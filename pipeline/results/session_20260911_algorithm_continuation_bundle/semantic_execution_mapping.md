# 의미 개정의 집행 경로 — 읽기 전용 후속 계약 지도

작성일: 2026-09-11. 역할: 현재 세션 상속 모델의 코드 조사. Sol/Terra 호출 결과가 아니다.

**판정:** 생성 이후 닫힌 봉 검증, 영속 cursor, terminal 상태의 claim/accept/fill 재확인, 대기 주문 취소·부분체결 보호·재시작 복구는 이미 구현되어 있다. 실제 잔여는 **진행 중 setup에 제시된 실행 선언 개정을 원래 기록을 덮지 않고 신규 체결 권한에 전달하는 공통 계약**이다. 현 `semantic_digest_from_payload`는 중복 판별이며, `ValidationCursor`는 특정 닫힌 봉 술어의 연속 검증 증거이다. 어느 것도 전 경로 semantic revision 토큰이라고 볼 수 없다.

이 문서는 후속 슬라이스 **하나**를 제안한다. 코드·테스트·계획은 변경하지 않았고, 테스트·네트워크·운영 DB·collector·봇도 실행/접근하지 않았다. 유일한 쓰기는 이 파일이다. lead의 S11/S12 663파일 동결 full_engine 검증은 독립 작업이며, 여기서 통과/종료 여부를 주장하지 않는다.

## 1. 권위와 증거 경계

- 읽은 계획: `PHASE.md` → `01_flow_V3/CHECKLIST.md` → `01_flow_V3/PLAN.md:931` 부근 연구 후속 큐 → `04_scenario/plan.md`, `05_entry/plan.md`, `07_execute/plan.md`. 계획 우선순위 변경은 lead 소유다.
- 원 연구: [algorithm_research.md](../session_20260911_algorithm_research.md), 특히 §4.5(163–167행), §4.10–4.11(197–223행), 232행의 세 종류 revision 구분.
- 구현 증거: [1차 결과](../session_20260911_algorithm_improvements.md), [후속 결과](../session_20260911_algorithm_continuation.md), [Entry 독립 검수](review_euler_entry.md). 기존 보고서의 통과 수는 과거 실행 증거로만 읽었으며 이번 조사에서 재실행하지 않았다.
- `05_entry/plan.md:61`의 “영속 coverage cursor는 잔여”는 현재 코드보다 오래된 문구다. `ValidationCursor`, 저장 CAS, backfill/재시작 테스트와 후속 결과로 반증된다. 동결 지시 때문에 계획을 고치지 않았다.

이하 `P/`는 `00_auto_trade/src/auto_trade/`, `T/`는 `tests/auto_trade/`이다. 줄 번호는 조사 시점 실제 파일 기준이다. 문서/주석의 옛 줄 번호·옛 TODO보다 실행문과 assertion을 우선했다.

## 2. 세 종류 동일성과 현재 실제 값

| 구분 | 현재 생산자와 의미 | 판정 및 제한 |
| --- | --- | --- |
| 입력/후보 ID | `P/scenario/materializer.py:83` `_bind_structural_policy_identity(candidate, policy)`가 blueprint 입력 지문·구조 정책·실제 bound geometry를 결합해 `input_digest`, `scenario_id`, `thesis_id`를 만든다(:95–136). | implemented. `input_digest`는 candidate JSON 전체의 해시가 아니다. `P/infra/scenario_store.py:812`도 이를 명시하고 원본 candidate/intent를 별도 보존한다. |
| geometry 동일성 | `P/infra/scenario_store.py:440` `geometry_digest_from_payload(payload)`는 side/style·leg band/배분·trigger event/confirmation/timeframe·execution preference·invalidation·target·선언 exit 성격을 비교한다. | implemented. 순수 가격만의 지문은 아니며 기존 v4 계약을 바꾸면 안 된다. 시간·참고 문구·ATR 파생값을 전부 넣어 프레임마다 대기창을 초기화하면 회귀다. |
| 실행 선언 동일성 | 같은 파일 `:511` `semantic_digest_from_payload(payload)`는 blueprint ID/version, disqualifier/eligibility label 집합, leg on_fail, 배분 선언을 비교한다. | implemented, dedup-only. 진릿값이나 현재 관측의 VALID 판정이 아니다. 등록되지 않은 label도 선언 정체성에는 포함된다. |
| 닫힌 봉 검증 증거 | `P/entry/invalidation.py:81` `validation_contract(scenario, leg)` 및 `P/entry/models.py:33` `ValidationCursor(contract_digest, timeframe, evaluated_through, available_at)`. | implemented. predicate/불변 입력이 바뀌면 proof를 재사용하지 않는다. 전 전략 전제의 유효성이나 집행 권한 revision은 아니다. |
| 참고 관측 개정 | S11 현재 `P/observe/models.py:269,363`의 typed liquidation fact/codec, `P/infra/observation_snapshots.py:154,222,437,476`의 witness·시점 봉인·조회. | 별도 observation 기록 계약이 실제 코드에 있다. 관측 저장 개정이 곧 setup 의미 변경/주문 취소라는 소비 계약은 아니다. S11 전체 검증 판정은 lead 소유다. |
| 기회 계보 | 현재 중복 판별은 `scenario_store.py:1255` 부근의 symbol×strategy_id×side ACTIVE sibling 조회, intent의 scenario/leg/decision ID, 예약 group, 실행 client ID로 이어진다. | 일부 구현된 계보. 이 setup 분류키를 경제적 opportunity ID 또는 영구 재진입 금지키라고 부를 수 없다. 아래 검색 범위에서 별도 `opportunity_id`/`opportunity_key` 필드 생산자는 찾지 못했다. 종료 뒤 동일 geometry 재생성은 현행 허용 계약이다. |

## 3. 생산자 → 영속 경계 → 소비자

### 3.1 Scan / Scenario / Watch

1. **실제 등록·호출:** `P/app/composition.py:455–464`가 manifest의 trigger/invalidation evaluator mapping을 병합해 `TriggerEvaluatorRegistry`, `InvalidationEvaluatorRegistry`를 만든다. `P/app/bootstrap.py:1668–1670`에서 watch에 해당 레지스트리와 `closed_candle_source`를 주입한다. `P/weapons/L2_naked_poc_magnet_scalp/evaluators.py:71`은 `ClosedBarTerminalEvaluator`로 명시적 candle-local 계약을 등록한다. 일반 callback 모두에 연속 이력 증명을 부여한 것이 아니다.
2. **후보 영속화:** `P/app/scan.py:1343` → `SqliteScenarioStore.write_candidate(candidate, *, status=STATUS_ACTIVE)` (`P/infra/scenario_store.py:1187`). BEGIN IMMEDIATE 안에서 동일 ID semantic 충돌은 거부(:1238), READY intent 보호(:1289 부근), progressed sibling 보호(:1383), pristine geometry+semantic 동시 동일성(:1391)을 판정한다.
3. **현재 보존 정책:** 진행 중 sibling이 있으면 새로운 후보는 `WRITE_SKIPPED_PROGRESS`로 반환한다. 기존 후보·READY payload·부분체결 레그는 유지한다. 다른 semantic 선언을 가진 신규 candidate를 기존 candidate에 몰래 덮어쓰지 않는다. 반대로, 이 return 경로는 새 의미 개정 권한을 저장/전파하지도 않는다. 이 구분이 이번 후속의 시작점이다.
4. **누락 이력 복원:** `P/app/watch.py:72`의 복구 준비는 SQLite 밖에서 부족한 닫힌 봉 구간을 요청한다. :252 이후 blocking 복구 종료 뒤 decision clock을 다시 얻는다. 복구 봉은 invalidation용이고 trigger snapshot으로 섞지 않는다. `P/entry/invalidation.py:81`의 contract에 맞춰 birth 이후부터 watermark/availability 내 연속 구간을 검사한다. 계약 변경 시 birth부터 다시 검증한다.
5. **watch 의미:** `P/entry/watcher.py:140–309`는 snapshot/시간/health/등록 술어를 검증하고 terminal 사실을 triggerable 판정보다 먼저 처리한다. WORKING/PARTIALLY_FILLED에서도 invalidation을 낼 수 있지만 새 intent는 내지 않는다. UNKNOWN history는 DEFER이며 INVALIDATED로 위조하지 않는다. `:389–391`은 검증 contract/evaluated-through/available-at을 trigger evidence facts에 실어 보낸다.
6. **커서와 intent 원자성:** `P/infra/scenario_store.py:637`은 runtime revision뿐 아니라 decoded 이전 cursor도 CAS 비교한다. `apply_leg_validation(... expected_revision, expected_validation)` (:1585)은 NOOP/DEFER에서 runtime/outbox 불변으로 cursor만 갱신한다. `apply_leg_event(... intent=None, allocation=None, validation=None, expected_validation=None)` (:1619)은 runtime+cursor+intent+entry evidence를 같은 transaction에 쓴다. `serialize_validation`/`deserialize_validation` (:608/:620)은 재시작 경로이며 손상/NULL은 과거 proof로 인정하지 않는다.

**중복 구현 금지:** postbirth 검증 루프, 별도 history collector, 새 watcher 상태기계가 필요한 상황이 아니다. 원 연구의 “침범 후 회복을 잊는다”를 현재 전체 경로의 미수정 결함으로 다시 보고하면 틀린다.

### 3.2 Trigger → Intent → Risk → Prepare/Claim

- `P/entry/idempotency.py:90–181` `build_entry_intent(scenario, leg, evidence, *, decision_id, cell_key)`는 scenario/leg 소유권을 확인한다. intent ID는 scenario+leg+decision, payload digest는 입력 지문·blueprint version·trigger evidence·기하·기한 등으로 구성한다. **현재 `scenario_digest`는 `scenario.input_digest`**다. `ThesisPlan.eligibility_conditions`/disqualifier 선언 전체나 현재 semantic revision을 직접 운반하지 않는다.
- `P/entry/models.py:83` `EntryIntent`의 `created_at/expires_at`, scenario/trigger frame, blueprint version은 이미 있다. `TriggerEvidence.facts`의 validation 3항목도 digest/codec에 포함된다. 따라서 “시점·버전·근거 필드가 전혀 없다”는 주장은 반증된다.
- `P/infra/scenario_store.py:682–781`은 evidence facts 및 intent를 deterministic JSON으로 저장/복원한다. `:812–834`는 원본 candidate에서 같은 intent를 재생성해 payload를 대조한다. 이는 원본 재현성 검증이지, 이후 새 semantic 선언이 생겼는지를 판단하는 승인 경계가 아니다.
- `P/app/entry_service.py:240` `EntryPreparationService.prepare(*, intent, feasibility, portfolio, bracket, limits, now, ...)` → `P/risk/engine.py` `evaluate_entry_intent`. `risk/engine.py:206–233`은 intent digest, created/expires, edge·feasibility 정합성을 확인한다. `:408–462`는 intent payload digest에 reservation/approval을 결속한다. 실행 route 선택 후 동일 수량으로 최종 risk gate를 다시 통과시키는 경로도 존재한다.
- `P/execute/models.py:255,711`의 `ApprovedOrder`/`build_approved_order`는 intent payload digest와 scenario/leg/decision을 승인 payload에 묶는다. `P/execute/approval.py:14`의 `ApprovalContext`는 now·portfolio/reservation/bracket/health/kill 버전을 담는다. 별도 실행 의미 개정 입력은 확인되지 않았다.
- `P/infra/effect_store.py:4261` `prepare(order, reservation, ...)`는 binding을 확인하고 승인·예약·outbox를 원자화한다. `:4736` `claim(order, context, lease)`는 effect-outbox lease/fencing, durable reservation, authority, unknown tape, setup terminal을 BEGIN IMMEDIATE 안에서 확인한 뒤 READY→CLAIMED/DENIED CAS와 예약 처분을 한다.
- **실제 동일 DB:** `P/app/bootstrap.py:945–975`는 `build_fee_injected_stores`와 `SqliteScenarioStore(main_db)`를 동일 main_db에 조립한다. 따라서 현 terminal 검사와 후속 의미 권한 비교를 같은 transaction 안에 둘 수 있는 실제 접점이 있다. 외부 DB를 읽고 난 뒤 주문하는 새 경로를 만들 필요가 없다.

### 3.3 Claim → Taker / Passive NEW / PARTIAL / 취소 / 재시작

| 경계 | 현재 실행 함수 | 현재 보장과 semantic 잔여 |
| --- | --- | --- |
| 신규/재시작 분기 | `P/app/entry_execution.py:762` `_process_intent(intent, portfolio, lease, now)` | 먼저 `_intent_refusal`, durable effect가 있으면 새 승인/새 client ID를 만들지 않는다. READY/PREPARED는 옛 approved_at을 재구성하지 않고 defer/reaper; CLAIMED는 durable projection 기반 resume. |
| 원자 terminal | `P/infra/effect_store.py:9277` `_entry_setup_terminal_reason(connection, scenario_id, leg_id)` | 같은 DB의 `scenario_legs.runtime_json`을 해독해 INVALIDATED/EXPIRED/RISK_DENIED/REJECTED/CANCELLED를 본다. 현재 질의는 validation_json/semantic digest를 비교하지 않는다. standalone/legacy에 테이블/row가 없을 때 허용하는 기존 경계도 있다. |
| Passive 수락 | `effect_store.py:2280` `accept_passive_order(*, client_order_id, ..., state, wait_loss_budget_quote=None)` | 동일 ID 수락 payload 충돌을 거부하고 새 acceptance 직전 terminal을 transaction 안에서 재확인(:2371). book frame, acceptance/deadline, queue, 수락 비용예산이 durable하다. |
| 실제 fill 기록 | `effect_store.py:6096,6118` `record_execution`/`record_execution_batch` → `:6195`, `:9332` `_assert_entry_setup_not_terminal` | taker 및 acceptance 전 신규 fill은 terminal TOCTOU를 막는다. 이미 수락된 maker tape fact는 별도 취소 cutoff 계약으로 보존한다. semantic 개정 때문에 과거 경제 사실을 버리는 검사로 확장하면 안 된다. |
| 체결 경제 재검증 | `entry_execution.py:1643` `_fill_time_gate_reason(...)` | 승인 stop·실현 기하·자원·잔여 top-up 배분·entry region을 재검증한다. semantic label 평가 엔진이 아니다. 이 재검증을 새로 만드는 제안은 중복이다. |
| NEW/PARTIAL 반복 | `entry_execution.py:2017` `_drive_passive_entry(...)` | tape delta를 먼저 기록(:2071 부근), 부분체결을 즉시 보호한 뒤 coverage/conflict/권한/무효화를 처리한다. `effect_store.py:5167` `reverify_working_entry(client_order_id, now)`는 authority/kill epoch/reservation 상태·만료, `_intent_refusal`(:2303)은 durable invalidation/expiry와 intrabar quote 경계다. |
| 취소 경합 | `entry_execution.py:2340` `_cancel_working_passive` → `effect_store.py:3976` `cancel_passive_order(... expected_version, requested_at)` | 최초 취소 시각을 latch하고 tape coverage가 cutoff에 도달해야 확정한다. zero-fill은 전체, partial은 잔여 예약을 정산한다. 신규 의미 사유도 이 기존 경로를 사용해야 한다. |
| Taker 잔여 | `entry_execution.py:2691` `_attempt_taker_fallback(...)` | TTL·working authority·invalidation·잔량·새 depth·경제/배분·수락 비용예산을 다시 확인한다. 같은 logical plan/client ID/예약이며 새 병렬 주문 경로가 아니다. |
| 재시작 | `entry_execution.py:1993` `_resume_passive_claim` 및 `effect_store.py:2447` `read_passive_order` | acceptance가 없으면 현재 book으로 옛 queue를 만들지 않고 `passive_accept_lost`로 수렴한다. acceptance가 있으면 durable queue/projection/cutoff/수수료를 복원한다. |

`_intent_refusal`의 intrabar boundary 거절은 `entry_boundary_breached_unconfirmed`/RISK_DENIED이며 닫힌 봉 INVALIDATED를 위조하지 않는다. 후속 semantic 변경도 이 구분을 유지해야 한다.

### 3.4 Position / Manage 유효성 갱신

- `P/app/manage_execution.py:1894,4280`은 position.scenario_id로 보존된 candidate의 `ThesisPlan.disqualifiers`를 읽는다. `:1977`부터 최신 snapshot의 valid positioning 필드 및 H1/H4 구조를 `run_manage_tick`에 전달한다.
- `P/manage/service.py:1028` → `P/manage/disqualifiers.py:491` `evaluate_disqualifier_situations(frame, declared_labels, ...)`가 선언별 등록 술어를 평가한다. `:547–579`는 실제 FIRED, NOT_FIRED, UNEVALUABLE을 분리한다. 미등록/미평가 label을 모두 True 또는 False로 뭉개지 않는다. 결과는 기존 P1 사실과 관리 결정/저널 경로를 탄다.
- `P/app/manage_execution.py:3564` `_assemble_frame`은 candidate의 구조 경계·exit policy를 복원하고 현재 닫힌 봉 boundary/decisiveness/held를 판단한다. 여기서 Entry의 L2 pre-touch 등 전체 entry registry를 그대로 적용하지 않는 것은 코드에 명시된 관리 의미 분리다. 출생 이후 한 번이라도 entry 전제를 잃었다는 이유로 이미 열린 포지션을 무조건 청산하도록 바꾸면 다른 정책이다.
- 따라서 **Manage가 의미를 전혀 갱신하지 않는다는 주장은 반증**된다. 반면 최신 후보가 `WRITE_SKIPPED_PROGRESS`로 빠지면 Manage는 여전히 보존된 원래 선언을 읽는다. 현 `manage.evaluations`/journal의 semantic replay 지문은 관리 판정 재현 계약이며, entry 승인 개정 토큰의 별칭이 아니다.
- `_UNEVALUABLE`의 구조 anchor/FVG 등 잔여와 전체 eligibility label의 지속 평가까지 이번 제안에 합치지 않는다. 기존 predicate·수치·FULL_EXIT 기준을 교체하는 작업은 아니다.

## 4. 실제 확인한 테스트와 증명의 한계

아래는 **파일·assertion 정독 결과**다. 이번에는 실행하지 않았다.

| 기존 테스트 | 확인한 계약 |
| --- | --- |
| `T/infra/test_scenario_store.py:1350,1396` | 같은 geometry의 선언 변경은 pristine을 교체한다. 참고 문구·frame·clock·중복/순서만 바뀐 label은 원래 wait window를 보존한다. |
| 같은 파일 `:1434,1448,1469` | progressed/PARTIAL/READY는 재시작 후 원본을 보존하고 신규 후보는 SKIPPED_PROGRESS. 동일 ID 의미 충돌은 DB 불변으로 거부한다. **새 revision 전달을 증명하는 테스트는 아니다.** |
| 같은 파일 `:2060,2128,2162,2186,2218` | cursor codec·decoded CAS·시점 단조성·contract reset·intent/evidence와 원자 commit/rollback. |
| `T/app/test_watch.py:657,700,791` | chunk backfill 재시작, validation digest 변경 시 birth 재검사, 복구 terminal 후 READY 원본 보존. |
| `T/app/test_entry_execution.py:1787,1806,1838` | stale app read 후 claim terminal CAS, claim 후 fill transaction terminal CAS, CLAIMED 재시작 후 invalidation 차단. fill 0·예약 RELEASED·중복 없음 assertion이 있다. |
| `T/app/test_passive_entry_lifecycle.py:620,661,699,781,882` | mark 회복 뒤 durable invalidation 취소, 취소 전에 관측된 fill 기록/보호, partial 재시작 중복 방지, claim→accept 및 fallback 직전 terminal CAS. |
| `T/manage/test_disqualifiers.py:321,373,384,460,521`; `T/app/test_manage_execution.py:1453,1499,4480` | 결측/미등록/미평가와 false 구분, label 등록 범위, P1 평가 및 실제 pipeline/HTF 배선. |

후속 보고서의 이전 Entry 독립 검수 E1–E4는 위 방어를 이미 검증했다. 그 결과를 신규 semantic 전파 검증으로 확대하지 않는다. S12 최신 `test_entry_execution.py:3587`의 collector→maker 통합 테스트도 이 과제의 semantic revision 증거로 계산하지 않는다.

## 5. 남은 공통 계약 공백

**확인된 코드 경계:** 같은 setup에 새 의미 선언 B가 도착해도 진행 중 A가 있으면 B는 저장되지 않고, A의 intent payload·approval·runtime은 그대로다. A가 구조상 terminal이 아니고 TTL/authority/경제조건이 유효하다면 현재 게이트는 “B가 도착했다”는 이유를 판단 재료로 받지 않는다.

이것은 현재 보존 계약에 대한 정적 사실이다. 운영에서 부당한 체결이 발생했다는 재현 증거 또는 S0 판정은 아니다. 기존 계약은 진행 보존을 명시적으로 택했다. 새 의미를 언제 기존 권한에 적용할지는 후속 설계에서 명시해야 한다.

또한 validation 3항목은 trigger evidence 안에 저장되지만, 검색한 production 코드에서 그 키를 다시 읽는 소비자는 발견되지 않았다. **증거 운반은 implemented, 집행 authority 비교는 not found in inspected scope**다. cursor 해시가 같다는 이유만으로 현재 필수 전제가 모두 VALID라고 결론 내릴 수 없다.

## 6. 제안하는 최소 후속 슬라이스 하나

### 기존 setup의 실행 선언 개정을 미체결 권한에 결속

**목표:** 동일 geometry의 명시적 실행 선언 개정에 대해 원본 candidate/intent/체결은 유지하면서, 아직 승인되지 않았거나 아직 경제 사실이 되지 않은 ENTRY 노출이 옛 선언으로 추가 생성되는 경계를 닫는다. 기존 단일 체인과 cursor를 확장한다. 새 predicate, 새 FVG module, 환경 토글, 주문 경로를 만들지 않는다.

**슬라이스에서 채택할 의미:** 같은 geometry의 선언 개정은 기존 episode의 신규 ENTRY 권한을 stale로 만든다. 이미 체결된 부분은 그대로 보호·관리한다. 관측 frame/설명/커서 전진은 권한 개정이 아니다. 이 규칙은 현행 동작의 설명이 아니라 lead가 검증 뒤 채택할 **명시적 후속 제안**이다.

공통 인터페이스 제안(신규, 아직 미구현):

```python
@dataclass(frozen=True)
class EntryPremiseBindingV1:
    scenario_id: str              # 보존된 원 episode 소유자
    leg_id: str
    semantic_digest: str          # 기존 semantic_digest_from_payload 계약 재사용
    semantic_revision: int        # lifecycle/observation revision과 별개
    evidence_available_at: datetime
    decision_as_of: datetime
    valid_until: datetime         # 기존 intent TTL 상한을 늘리지 않음

# 기존 ScenarioStore에 둔다. 새 외부 저장소/API 서버가 아니다.
read_entry_premise(scenario_id, leg_id, *, as_of) -> EntryPremiseBindingV1 | None

# 기존 EffectStore의 prepare/claim/accept/fill transaction 내부 공통 판정.
entry_premise_denial(connection, *, binding, now) -> str | None
```

`ValidationCursor`는 기존 별도 typed proof로 동반 보존한다. 위 binding 안에 cursor를 복제하거나 그 증가를 semantic revision 증가로 취급하지 않는다. 이 슬라이스는 술어 coverage의 확장 없이 **선언 동일성/철회 전달**만 닫는다. 전 필수 지속 전제의 VALID/UNKNOWN/FVG 평가 완성을 선언하지 않는다.

구현 불변식과 연결 위치:

1. **실제 생산자부터:** `ScenarioStore.write_candidate`의 progressed/READY 보호 branch에서 같은 geometry의 새 semantic digest가 확인되면, 원 candidate/leg/intent를 유지한 채 원 episode에 대한 개정 사실과 현재 지식 시각을 같은 main_db에 보존한다. 동일 입력 반복은 같은 개정으로 수렴한다. geometry가 다른 일반 재스캔이나 참고 관측만으로 철회하지 않는다. 저장만 하는 helper로 끝내지 않고 이 return 경로가 실제 producer여야 한다.
2. **계보 한정:** 기존 보호된 scenario_id를 episode root로 사용한다. symbol×strategy×side는 경쟁 후보 탐색키로만 사용한다. 이후 새 episode까지 영구 stale 처리하는 전역 counter/일괄 cooldown은 금지한다. 보존된 후보 A와 이를 대체하려 한 선언 B의 출처 ID·digest를 구분한다. 원본을 B로 덮어써 A의 historical intent를 재해석하지 않는다. A→B→A 재제시도 옛 A binding의 권한을 되살리는 ABA가 되어서는 안 된다. 개정은 단조로 기록하고 신규 권한은 정상 재평가로만 발행한다.
3. **Intent→approval:** watch의 `apply_leg_event`와 intent 생성/codec에서 binding을 원자적으로 붙인다. 기존 intent payload digest가 binding을 포함하도록 버전 호환을 설계하고, reservation/ApprovedOrder는 그 동일 digest에 결속한다. 승인 사실에 비교 가능한 immutable binding을 보존한다. 매 시도마다 현재 버전으로 intent를 조용히 재작성하지 않는다.
4. **원자 판정:** 현재 동일 main_db의 prepare/claim/accept/taker-fill 경계에서 공통 판정을 호출한다. 선언 불일치는 `intent_semantic_stale` 같은 전용 사유로 신규 노출을 거부하고 기존 예약 처분 경로로 수렴한다. app에서 비교한 뒤 store에서 무검사로 commit하는 형태는 불충분하다. 검증 시각보다 미래에 알려진 revision을 과거 판단에 끌어오지 않으며, 오래된 decision clock은 재평가해야 한다.
5. **NEW/PARTIAL:** `reverify_working_entry`/`_drive_passive_entry`가 개정 사유를 읽고 `_cancel_working_passive`의 실제 requested_at/cutoff/CAS를 사용한다. semantic 개정 시각을 과거 cancel 시각으로 소급하지 않는다. acceptance 이후 취소 cutoff 전 실제 maker fill은 누적/수수료에 반영하고 먼저 보호한다. 잔여 taker fallback만 막는다. semantic 변경을 이유로 fill ledger를 삭제·미기록하거나 예약을 너무 일찍 RELEASED로 만들어 역사 fill을 거절하면 실패다.
6. **재시작/legacy:** 명시적으로 기록된 개정과 approval binding을 복원한다. token 없는 historical payload의 해시를 현재 버전으로 재계산해 정상인 척하지 않는다. 신규 risk-increase는 재평가로 보내되 이미 accepted maker의 cutoff 대사/부분체결 보호와 risk-reducing 경로는 유지한다. unsealed 지식 시각은 과거로 백필하지 않는다. 관측 저장의 visible_at과 실행 의미의 available_at은 서로 다른 기록이다.
7. **Manage 경계:** 원래 position의 disqualifier/구조/exit 정책은 보존한다. 개정 때문에 자동 FULL_EXIT하거나 전체 ENTRY registry를 Manage에 이식하지 않는다. 관리의 원본 scenario/entry evidence에 개정 사유를 연결해 추적 가능하게 하고, 별도 ADD 승인 경로에 미검증 권한 확대가 생기지 않았는지 기존 회귀로 확인한다. 이 슬라이스의 신규 권한 규칙은 ENTRY 및 그 residual에 한정한다.

주요 변경 예상 파일(새 병렬 모듈 없이 기존 파일 확장):

- `P/infra/scenario_store.py`: 개정 생산/조회·intent codec·entry evidence/CAS.
- `P/entry/models.py`, `P/entry/idempotency.py`, `P/entry/watcher.py`, `P/app/watch.py`: typed binding 생성/운반. `entry/invalidation.py`의 검증 알고리즘은 재작성하지 않는다.
- `P/app/entry_service.py`, `P/execute/models.py`, `P/infra/effect_store.py`: 승인 binding과 동일 transaction 판정, legacy payload 읽기.
- `P/app/entry_execution.py`: 전용 stale 사유를 기존 cancel/residual/resume 경로에 연결.
- `P/app/bootstrap.py`: 필요한 지식 clock을 기존 exchange clock과 일치시켜 주입. 운영 프로세스 조작은 별도다.

`risk/engine.py`는 기존 intent payload 검증이 새 codec과 일치하는지 검수한다. 경제·사이징 수치 변경은 필요 없다. `manage_execution.py`/`manage/journal.py`는 원본 계보와 보호 보존의 통합 검증 대상이며, 청산 predicate 교체 대상은 아니다.

### 최소 반례 조건과 완료 검증

주입은 모두 TEMP SQLite와 fake clock/book/tape로 한다. blueprint label·숫자 특정 사례만 처리하지 않도록 동일 geometry의 조건 집합/blueprint version/on_fail 선언 변화를 같은 테스트 벡터로 사용한다.

| 창 | 반례와 요구 assertion |
| --- | --- |
| INTENT→prepare, prepare→claim | A의 intent 생성 뒤 B 선언을 영속화. A 원본 불변, binding 불일치 거절, 신규 주문/잔여 예약 누수 0. stale app read를 의도적으로 공급해 store 판정에 도달시킨다. |
| claim→accept / claim→taker fill | 현재 terminal CAS 테스트의 경합 지점에 **terminal event 대신 의미 개정**을 넣는다. passive acceptance 또는 신규 taker fill이 생기지 않아야 한다. 기존 terminal 테스트로 대체하지 않는다. |
| NEW/PARTIAL→cancel | 개정과 함께 cutoff 전 tape delta가 늦게 도착. 체결·수수료·보호는 한 번만 반영, 잔여만 취소·정산, fallback 추가 체결 0. cutoff 후 사건을 fill로 오인하지 않는다. |
| restart | prepare/claim/accept/partial/cancel-latch 각 창에서 재생성. same client ID·same binding·same cutoff, 원본 candidate/intent JSON 불변, 중복·과거 queue 위조 0. |
| false stale 방지 | 관측 witness/frame/문구/label 순서·중복만 변경하거나 동일 contract의 cursor가 전진한 경우, semantic revision/created_at/not_before/TTL이 새로 시작되지 않는다. |
| temporal/legacy | 미래 available-at 개정·손상 token·token 없는 기존 기록을 구분한다. 불확실함을 새로운 risk permission으로 쓰지 않으며 historical maker 대사와 보호는 막지 않는다. |

후속 구현 뒤 실행할 명령 예시이며 **이번 조사에서는 미실행**이다. 루트 `C:\Users\ddolm\orca\crypto`에서 매번 새 TEMP 디렉터리를 사용한다. 구현 전/후 반례는 기존 파일에 추가하고 red/green 출력과 소스 해시를 lead의 기존 bundle에 보존한다.

```powershell
$semanticProofDir = Join-Path $env:TEMP ('crypto-semantic-' + [guid]::NewGuid().ToString('N'))
python -B -m pytest -q -p no:cacheprovider --basetemp "$semanticProofDir" tests/auto_trade/infra/test_scenario_store.py tests/auto_trade/entry/test_watcher.py tests/auto_trade/app/test_watch.py tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/app/test_passive_conflict_resolution.py

$semanticConsumerDir = Join-Path $env:TEMP ('crypto-semantic-consumers-' + [guid]::NewGuid().ToString('N'))
python -B -m pytest -q -p no:cacheprovider --basetemp "$semanticConsumerDir" tests/auto_trade/risk tests/auto_trade/execute tests/auto_trade/manage/test_disqualifiers.py tests/auto_trade/app/test_manage_execution.py tests/auto_trade/app/test_bootstrap_runtime.py
```

이 슬라이스의 완료 기준은 개정의 **생산→영속→승인/수락/신규 fill 비교→대기 잔량 취소→부분체결 보호→재시작** 통합 경로다. dataclass/helper/로그만 추가하거나 해시가 달라지는 unit test만 통과하는 것은 완료가 아니다. 원 연구 전체 및 intent 이후 모든 지속 전제 완성·경제 효과 입증으로 확대 보고하지 않는다.

## 7. 검색 범위와 조사 처분

전수 이름 검색 범위: `00_auto_trade/src/auto_trade/**/*.py`, `tests/auto_trade/**/*.py`. 사용 별칭: `semantic`, `semantic_digest`, `semantic_revision`, `input_digest`, `scenario_digest`, `geometry_revision`, `observation_revision`, `opportunity_id`, `opportunity_key`, `lineage`, `validation_json`, `ValidationCursor`, `validation_contract_digest`, `validation_evaluated_through`, `validation_available_at`, `eligibility_conditions`, `disqualifiers`, `terminal`, `claim`, `prepare`, `reverify_working_entry`, `resume_entry_or_abandon`.

검색 후 실제 정독한 연결 범위: scenario materializer/models, entry models/idempotency/invalidation/watcher, app composition/bootstrap/scan/watch/entry_service/entry_execution/manage_execution, infra scenario_store/effect_store, risk engine, execute models/approval, manage disqualifiers/service 및 위 테스트. `learn`의 semantic replay·decision-context digest 검색 결과도 용도가 달라 entry token으로 세지 않았다. S11 witness/store는 관측 개정과 구분하기 위해 해당 모델·조회/봉인 접점만 확인했다.

PowerShell에서 Bash brace 경로 및 추정한 `weapons/registry.py` 조회가 실패한 것은 경로 탐색 실패로 처리했고 부재 증거에 사용하지 않았다. 이후 전체 Python 트리 검색에서 실제 `app/composition.py` 등록 위치를 찾아 읽었다. `manage/thesis.py`라는 추정 파일명도 근거로 사용하지 않고 실제 `manage/disqualifiers.py`와 `service.py`의 생산자를 추적했다.

처분: **후속 구현 후보 1건 제안, 실행/승격 미판정.** lead는 현재 full_engine 검증 완료와 중앙 계획 의존성 확인 뒤 착수 여부를 결정한다. 기존 영속 cursor/terminal CAS/부분체결 보호 작업을 재개방하지 않는다. 실제 운영 발생률, 실제 의미 개정 빈도, 새 계약의 지연 비용·수익 영향은 미확인이다.
