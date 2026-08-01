---
type: design
status: active
updated: 2026-07-30
component: 03_strategy
tags: [crypto, flow_v3, codex_design, strategy, opinion_authority]
authority: owner-review proposals; implementation authority remains Goal.md and plan.md after same-change approval fold
---

# Codex System Design — 03_strategy

> 상위 공통 계약: [`../CODEX_SYSTEM_DESIGN.md`](../CODEX_SYSTEM_DESIGN.md) D00-12  
> 선행 입력 계약: [`../01_observe/CODEX_DESIGN.md`](../01_observe/CODEX_DESIGN.md) D01-01~09 ·
> [`../02_levels/CODEX_DESIGN.md`](../02_levels/CODEX_DESIGN.md) D02-01~09  
> 현행 layer 문서: [`Goal.md`](Goal.md) · [`plan.md`](plan.md) · [`research.md`](research.md)

## 1. 토론 진행 상태

| ID | 안건 | 상태 |
|---|---|---|
| D03-01 | 03의 정의·현행 자산·Strategy Evidence Interpretation Authority | IN DESIGN |
| D03-02 | pinned 입력·시간·PIT·provenance boundary | NOT STARTED |
| D03-03 | detector contract·fact access·causal semantics | NOT STARTED |
| D03-04 | StrategySpec·roster·inclusion·version identity | NOT STARTED |
| D03-05 | assessment/opinion schema·abstain/failure·invalidation intent | NOT STARTED |
| D03-06 | weapon colocation·layer manifest·03→04/05 handoff | NOT STARTED |
| D03-07 | evidence combination·conflict·regime·multi-strategy boundary | NOT STARTED |
| D03-08 | code·store·atomic cutover와 완료 시 end-to-end 작동 방식 | NOT STARTED |
| D03-09 | acceptance proof·fault injection·결정표 | NOT STARTED |

# D03-01 — 정의·현행 자산·권한 경계

## 2. 먼저 답할 질문

1. 전략은 detector 모음인가, 거래를 선택하는 엔진인가, 아니면 pinned facts에 대한 방향 가설 권위인가?
2. `CANDIDATE`, `ABSTAIN`, detector failure, unsupported side를 어떤 서로 다른 truth로 보존하는가?
3. physical `weapons/<id>/` colocation과 03·04·05 semantic ownership을 어떻게 분리하는가?
4. 33 legacy strategy/57 engine과 current 19 strategy/30 detector/19 blueprint 중 어느 집합이 production authority인가?
5. 03이 04에 전달한 evidence 밖의 raw snapshot/book을 04가 다시 읽어도 되는가?
6. `grade|confluence_score|capital_prior_hints|situation_hint` 중 실제 authority가 있는 것은 무엇인가?
7. strategy inclusion 변화가 04/05/06/07 execution graph를 바꾸지 않음을 어떻게 강제하는가?

## 3. 검증된 current tree

### 3.1 runtime census

2026-07-30 `assemble_weapons()` import-run 결과는 다음과 같다.

```text
current production manifests = 19
ACTIVE StrategySpec          = 19
DISABLED                     = 0
detector objects             = 30
ScenarioBlueprint            = 19
```

이는 current runtime assembly의 exact fact다. `migration_manifest.py`의 33 strategy/57 engine은 legacy disposition universe이며
production roster cardinality가 아니다. target completeness는 하드코딩한 19나 33이나 discovery 자기 자신이 아니라,
00/owner approval authority가 발행한 독립 `ApprovedStrategyRosterRef(ids,state,revision,digest)`와 physical discovery census의
양방향 exact equality로 판정한다. expected와 observed는 서로 다른 root/input이어야 한다.

### 3.2 실제 경로

```text
01 SymbolSnapshot + current 02 LevelBook
  → app.scan creates DetectionContext(spec, evaluated_at)
  → StrategyEvaluator runs declared detectors
  → combine_detections emits LONG and SHORT StrategyOpinion
  → ABSTAIN: disposition journal only
  → CANDIDATE: 04 BlueprintRegistry.require_exact(strategy_id, blueprint_id)
  → 04 blueprint materialization
  → ScenarioCandidate store
  → 05 watcher → 06 risk → 07 shadow effect
```

- frozen `SignalDetection`, `MicroAnchor`, `StrategyOpinion`: `strategy/models.py`.
- typed roster/freshness requirements: `strategy/spec.py`, `strategy/requirements.py`.
- exact strategy/blueprint/detector ownership: `strategy/registry.py`, `strategy/manifest.py`.
- active-only detector evaluation and config-error abstention: `strategy/evaluator.py`.
- same-group max and explicit abstention: `strategy/confluence.py`.
- composition and per-weapon isolation/complete cell record: `app/composition.py`, `app/scan.py`.
- exact 04 registry pair and materialization: `scenario/registry.py`, `scenario/materializer.py`.

### 3.3 보존할 자산

| asset | current fact | disposition |
|---|---|---|
| immutable detection/opinion core | typed side/group/time/frame/anchors/disqualifier | KEEP + deep canonicalization/PIT refs |
| StrategySpec | detector set, blueprint ID, required evidence, side/regime/field/candle requirements | KEEP + version/ref identity |
| exact registries | duplicate strategy/blueprint/detector owner fail-closed | KEEP + sealed inventory root |
| explicit abstention | missing/stale/conflict/config failure를 candidate로 만들지 않음 | KEEP + result taxonomy 교정 |
| same-group max | detector 수 중복가산 방지 | KEEP; economic grade authority로 승격 금지 |
| per-weapon isolation | one weapon failure가 다른 weapon candidate를 만들거나 지우지 않음 | KEEP + typed failure publication |
| physical weapon colocation | strategy/blueprint/watcher rule 구현이 전략별 한 폴더에 모임 | KEEP organization, SPLIT semantic manifests |
| current scan path | 03 opinion→04 exact blueprint가 operational | KEEP seam, REPLACE raw input/transient output |

## 4. current gaps — 설계가 먼저 닫아야 할 것

### 4.1 S1 — executable capability ownership proof gap

`strategy.manifest.WeaponManifest`는 03 spec/detector뿐 아니라 04 blueprint object와 05 trigger/invalidation callable map을
들고 있다. composition은 이 callable을 05 registry에 직접 주입한다. current shipped callable에서 broker/order/signing side effect나
실제 forbidden reachable edge는 찾지 못했다. 따라서 현행 판정은 active S0 누수가 아니라 **S1 capability-ownership proof gap**이다.
다만 callable smuggling이나 D03에서 forbidden effect까지의 reachability가 입증되면 즉시 S0로 승격한다.

**D03 target:** physical weapon folder는 유지하되 `StrategyManifest`, `ScenarioManifest`, `EntryRuleManifest`를 semantic owner별로
분리한다. D03 discovery가 import하는 `StrategyManifest`는 immutable descriptors+detector implementation ref만 소유하고 04 blueprint
object, 05 callable, 06/07 handle을 소유하지 않는다. top-level assembly는 exact ID graph만 조립한다.

### 4.2 S0 — evaluator cutoff 뒤의 detection 허용 가능

current `SignalDetection`은 aware time과 `expires_at >= observed_at`만 검사한다. evaluator는
`observed_at <= evaluated_at`, micro-anchor `confirmed_at <= evaluated_at`, fact availability/cutoff를 중앙 검증하지 않는다.
실코드 재현에서 future timestamp detection이 candidate가 될 수 있음이 확인됐다.

**D03 target:** detector 반환 직후 declaration+PIT validator가 exact detector ID/owner/group, frame/symbol과 knowledge clock인
source `event_time`, `observed_at`, `received_at|available_at`, anchor `confirmed_at`, D01/D02 ref cutoff를 immutable
`knowledge_cutoff|semantic_evaluation_at`과 대조한다. 이 clock들은 cutoff 이하여야 한다. 반대로 validity horizon인 `expires_at`은
knowledge clock 비교 대상이 아니다. detector declaration은 versioned `validity_policy_ref + declared_ttl|max_ttl`을 소유하고,
`expires_at`은 `min(source_ref expiries, anchor expiries, semantic_evaluation_at + declared_ttl)`과 exact-equal이어야 한다. 최소한
`semantic_evaluation_at <= expires_at <= declared horizon`을 만족해야 하며 source/anchor가 validity를 늘릴 수 없다. future/unknown provenance나
expiry unknown/mismatch는 candidate나 ABSTAIN으로 세탁하지 않고
typed evaluation failure로 fail-closed한다. valid detection과 future detection이 섞여도 cell 전체는 FAILED이며 scenario는 0이다.

### 4.3 S1 — raw/transient handoff

current 03과 04는 같은 in-memory `SymbolSnapshot+LevelBook`을 받으며 full Opinion durable publication/codec/store가 없다.
disposition journal은 summary라 semantic replay가 불가능하다. materializer의 anchor check도 kind presence까지만 보고 blueprint가
실제로 사용한 ref와 결박하지 않는다.

**D03 target:** D01/D02 committed pinned refs와 bounded payload view만 입력으로 받고 immutable
`StrategyAssessmentPublication`을 발행한다. 04는 D03 publication evidence와 materialization 전에 선언한 D04-owned approved pinned
D01/D02 query만 resolve하며 raw latest/book fallback은 0이다.

### 4.4 S1 — document/schema drift

- Goal/plan의 33 runtime roster는 historical migration universe와 혼재한다.
- Goal의 `grade`, `confluence_score`, `capital_prior_hints`는 current model에 없고 tests가 금지한다.
- `situation_hint=spec.family`는 현재 단순 문자열 복사이며 blueprint 선택 권위가 아니다.
- `RuntimeConfig.strategy_ids`는 subset 검증만 하고 inclusion을 바꾸지 않아 이름과 작동이 충돌한다.

D03-01은 current schema를 기준으로 **grade/confluence/capital prior를 target authority에서 제외**한다. 다만 current `group_scores`는
단순 설명 필드가 아니다. `scenario/geometry_primitives/ladder.py`가 평균 score를 confidence proxy로 만들고 LEG1/ADD
`allocation_frac`을 실제 변경한다. target에서는 이 D03→D04 직접 sizing 권한을 제거하고 `group_scores`를 설명/09 attribution 재료로만
축소하되, D04/D06 owner fold와 `group_scores` mutation이 allocation/risk를 바꾸지 않는 회귀증거 전에는 cutover하지 않는다.
family/style은 보고 metadata이고 04 route authority는 exact
`blueprint_id` 하나다. ambiguous `strategy_ids`는 제거하고 independent approved roster ref exact assertion으로 교체한다.
대표님이 D03-01을 승인하면 같은 변경에서 Goal/plan의 grade·33-runtime-roster·old blueprint-path 문구를 supersede해 implementation
authority drift를 남기지 않는다. 승인 전에는 이 제안이 현행 Goal 권위를 대체하지 않는다.

## 5. D03 정의

03은 **Strategy Evidence Interpretation Authority**다.

> D01의 pinned market facts와 D02의 committed structural query facts를 strategy-owned causal predicates로 해석하여,
> 각 eligible strategy×symbol×side가 `CANDIDATE`인지 `ABSTAIN`인지와 그 근거·무효화 의미를 immutable publication으로 발행한다.

03은 다음을 소유한다.

1. strategy/detector/spec identity와 active inclusion.
2. 사실이 전략의 방향 가설을 지지·반박하는 predicate.
3. required evidence, side/regime applicability, evidence-group attribution.
4. strategy-derived micro-anchor의 causal evidence와 **가격이 아닌** typed invalidation meaning.
5. assessed cell의 CANDIDATE/ABSTAIN/NOT_APPLICABLE과 evaluation failure fact.

03은 다음을 소유하지 않는다.

- canonical market/structure fact와 latest 조회(D01/D02).
- scenario entry/SL/TP/ladder/expiry geometry(D04).
- trigger/invalidation 실행 callable과 watch lifecycle(D05).
- net edge, capacity, portfolio selection, qty/leverage/risk approval(D06).
- order/effect/broker/signing/position mutation(D07).
- existing-position manage action(D08).
- calibration/promotion/config 자동 채택(D09/00).

## 6. semantic topology와 단일 권한 경로

```text
D01 AnalysisSnapshotPublicationRef
  + D02 committed LevelQueryResultRef / HitRef / PublicationRef
  + approved StrategyRosterRef / StrategyPolicyRef
  + immutable EvaluationBoundary
        ↓
StrategyEvaluationInput
        ↓
03 detector predicates (pure, bounded facts only)
        ↓
StrategyAssessmentPublication
  ├─ CANDIDATE → exact D04 blueprint admission
  ├─ ABSTAIN   → no scenario
  ├─ NOT_APPLICABLE → denominator exclusion, roster closure only
  └─ FAILED    → LayerFailureFact + no scenario
        ↓
D04 geometry → D05 watcher → D06 approval → D07 effect
```

위 ref 이름은 D03-01의 **개념 alias**다. D03-02는 D01의 실제 `AnalysisSnapshot` content/ref·`StrategyAnalysisInput`과
D02의 실제 `CommittedPublicationRef`·`LevelQueryResultRef`·`LevelQueryHitRef` 중 승인된 exact upstream type을 직접 결박한다.
D03 편의를 위한 중복 wrapper/type을 새 authority로 만들지 않는다.

`StrategyOpinion`은 CANDIDATE/ABSTAIN semantic payload로 유지할 수 있으나, total execution result는 별도
`StrategyAssessmentPublication` envelope가 소유한다. exception/no-opinion을 ABSTAIN으로 위장하지 않는다.

## 7. evaluation universe와 result taxonomy

```text
EvaluationCellKey
  roster_ref
  analysis_snapshot_ref / input_root / knowledge_cutoff / semantic_evaluation_at
  strategy_id
  symbol
  side
```

- roster-closure universe = active roster × captured symbols × system side enum 전체이며 row 누락을 허용하지 않는다.
- closure key의 snapshot/input semantic scope는 같은 market frame의 재시도에서는 동일하고 다음 committed frame에서는 달라진다.
  run/attempt ID는 key가 아니므로 재시도 exact-one을 깨지 않는다.
- eligible opportunity universe = closure universe 중 spec이 **declared supported side**로 지정한 subset이다.
- unsupported side는 `NOT_APPLICABLE` closure row이며 opportunity/abstain denominator에 넣지 않는다.
- closure cell은 정확히 하나의 `CANDIDATE|ABSTAIN|FAILED|NOT_APPLICABLE` terminal result를 가진다. eligible cell에는
  NOT_APPLICABLE이, unsupported cell에는 나머지 세 verdict가 올 수 없다.
- `CANDIDATE`는 주문 승인도 scenario materialization 성공도 아니다.
- `ABSTAIN`은 input authority와 consumer readiness가 정상인 상태에서 전략 논지가 성립하지 않거나, measured market absence·valid
  negative evidence·detector non-fire·required evidence-group 불충족처럼 정상 판정된 semantic result다.
- `FAILED`는 input blindness, required source/ref의 unavailable·stale·gap, future/unknown provenance, detector exception,
  evaluation schema/config/canonicalization failure처럼 **평가 자체가 성립하지 않은** 상태다.
- missing/duplicate/extra cell, ACTIVE strategy 무평가, FAILED를 ABSTAIN으로 변환하면 artifact closure `INVALID`다.

현재 core evaluator와 scan summary counter는 active strategy×LONG/SHORT에서 unsupported side를 ABSTAIN에 섞는다. 반면 durable
disposition journal은 `unsupported_side`를 REJECT로 이미 분리한다. target은 이 두 surface의 의미 drift를 제거하고 roster closure,
eligible opportunity denominator, downstream scan disposition을 다음 전환표로 고정한다.

| source condition | current Opinion | current durable ScanDisposition | target AssessmentResult | opportunity denominator |
|---|---|---|---|---|
| supported + thesis holds | CANDIDATE | CANDIDATE는 materialized 뒤 의미 | CANDIDATE는 materialization 전 03 의미 | 포함 |
| supported + 정상 평가, thesis 불성립/declared disqualifier | ABSTAIN | ABSTAIN/DEFER/REJECT로 reason 재분류 | ABSTAIN | 포함 |
| unsupported side | ABSTAIN(`unsupported_side`) | REJECT | NOT_APPLICABLE | 제외 |
| measured market absence/valid negative evidence/detector non-fire | ABSTAIN | ABSTAIN/REJECT | ABSTAIN | 포함 |
| input blindness/required source·ref unavailable/stale/gap | ABSTAIN | DEFER | FAILED(`INPUT_BLIND|UNAVAILABLE|STALE|GAP`) | 포함, failure 분리 |
| evidence가 cutoff에는 유효했으나 semantic_evaluation_at에 만료 | candidate 계산에서 제외/ABSTAIN | ABSTAIN/DEFER | FAILED(`EVIDENCE_EXPIRED`; evaluation input invalid) | 포함, failure 분리 |
| detector config/evaluation schema·canonicalization/provenance fault | ABSTAIN 또는 no opinion | ERROR | FAILED(typed reason) | 포함, failure 분리 |
| arbitrary detector exception/no opinion | no opinion | ERROR | FAILED(typed reason) | 포함, failure 분리 |

target D03 CANDIDATE와 current post-materialization `ScanDisposition.CANDIDATE`는 같은 enum/이름으로 재사용하지 않는다. downstream
journal은 `ASSESSMENT_CANDIDATE→MATERIALIZED|DEFERRED|REJECTED`를 별도 축으로 보존한다.

## 8. target input·output identity 최소 계약

### 8.1 StrategyEvaluationInput

```text
StrategyEvaluationInput
  evaluation_run_id
  symbol / side
  analysis_snapshot_ref            # D01 committed ref + cutoff/root
  structural_query_bundle_ref      # D02 committed query/result/hit refs
  strategy_spec_ref
  roster_ref / policy_ref
  evaluation_boundary              # event/available/cutoff clocks
  bounded_fact_view                # refs가 승인한 immutable payload only
```

raw collector/client, `registry.latest()`, unpinned `LevelBook`, mutable global, env, wall-clock read는 detector input이 아니다.

### 8.2 semantic content·attempt·commit 분리

```text
AssessmentSemanticContent
  schema_version / codec_version
  EvaluationCellKey
  input_ref_set + input_root
  strategy_spec/roster/policy/code/config digests
  detector_declaration_refs
  knowledge_cutoff / semantic_evaluation_at
  result_kind: CANDIDATE|ABSTAIN|NOT_APPLICABLE|FAILED
  opinion_payload_content_ref?      # content-addressed semantic ref only
  detection_content_refs / evidence_content_refs
  structural_anchor_content_refs / micro_anchor_content_refs
  typed invalidation_intent_content_refs
  failure_fact_content_ref?

AssessmentSemanticId
  canonical_digest(AssessmentSemanticContent)

EvaluationAttemptEnvelope
  evaluation_run_id / attempt_id
  attempt_started_at / attempt_completed_at
  stage / attempt_failure_fact_ref?

CommittedAssessmentRef / PublicationReceipt
  assessment_semantic_id
  store_ref / commit_seq / committed_at / publication_available_at / publication_digest
```

semantic identity는 `AssessmentSemanticContent`의 recursive canonical bytes만 사용한다. `semantic_evaluation_at`은 committed input
boundary와 함께 content/key에 고정되며 동일 frame retry에서 바뀌지 않는다. semantic ID 자신의 값, run/attempt ID,
attempt/commit/delivery 시각, store/publication ref·digest는 semantic hash 입력에 넣지 않아 self-hash cycle과 재시도별 identity drift를
막는다. construction 시 codec allowlist type만 deep-normalize/freeze하고,
원본 nested source를 이후 변경해도 publication bytes/root는 불변이어야 하며 publication 내부 nested mutation 시도는 즉시 거부한다.
`encode→decode→encode` bytes와 다른 process/hashseed/TZ/locale의 golden bytes도 같아야 한다. repr/object address, process hash order,
locale/timezone, runtime regeneration은 identity 입력으로 허용하지 않는다. 04/09가 actual-used refs와 semantic replay를 닫을 수 있도록 full evidence를
durable하게 보존한다.

semantic compute closure와 committed-publication closure는 별개다. detector/provenance/schema evaluation failure는 durable `FAILED`
semantic result가 될 수 있다. 반면 encode/store/commit/delivery 실패를 새 `FAILED` assessment로 변환하지 않는다. committed cardinality는
실패 지점에 따라 0·1·unknown이며 아래 상태기계와 authoritative read-after-error로만 판정한다. 별도 상위 failure channel도 성공을
자동 가정하지 않는다. pre/post-commit 재시도와 exactly-once 의미는 D03-08에서 확정한다. reason/stage 경계는 다음과 같다.

semantic content 내부 ref는 canonical payload digest에 결박된 **content-addressed semantic ref**만 허용한다. store location, commit sequence,
publication/delivery ref는 receipt에만 존재한다. `publication_digest`는 receipt가 가리키는 committed envelope bytes의 digest이며 semantic
content digest와 별개다.

| stage | semantic result 가능 | committed assessment | failure evidence |
|---|---|---|---|
| input/declaration/PIT/evaluation schema/canonicalization | typed `FAILED` | 정상 store가 commit하면 1 | assessment failure fact |
| encode/persist/pre-commit publish | 기존 compute result는 보존 가능하나 새 `FAILED`로 변환 금지 | 0, closure `INVALID` | assessment store와 독립된 owner failure channel |
| post-commit delivery/receipt | committed semantic result 변경 금지 | 기존 commit 1 | receipt/delivery failure fact + idempotent retry |

input evidence의 `available_at`은 semantic input ref/root와 knowledge cutoff에 결박한다. assessment가 외부 consumer에게 보이기 시작한
시각은 `publication_available_at`이며 receipt에만 둔다. attempt completion time과 두 의미를 섞지 않는다.

commit/delivery 상태기계는 다음 다섯 상태를 구분한다.

1. `CODEC_FAILED`: commit attempt 0, committed 0.
2. `STORE_REJECTED_BEFORE_COMMIT`: committed 0.
3. `COMMIT_OUTCOME_UNKNOWN`: committed 0/1 unknown. `AssessmentSemanticId` idempotency key로 authoritative read-after-error 하기 전
   blind retry·D04 admission 0.
4. `COMMITTED_DELIVERY_PENDING|PUBLISH_FAILED`: committed 1, D04 admission은 receipt/outbox delivery 전 0. durable outbox에서 idempotent 재전달.
5. `DELIVERED`: committed 1, exact receipt 1.

failure-fact channel 성공도 자동 가정하지 않는다. assessment store와 failure channel 각각의 durable success/unknown을 closure에 기록하고,
둘 다 불명확하면 runtime evidence는 `INCONCLUSIVE`다. pre-commit, commit-ack loss, post-commit delivery fault를 D03-08/09에서 별도 주입한다.

## 9. physical colocation과 semantic manifest 분리

```text
weapons/<strategy_id>/
  manifest.py               # import-free aggregate data descriptor; scalar/enum/ID/version/digest only
  strategy_manifest.py      # D03: StrategySpec + detector descriptors/implementations
  detectors.py              # D03 pure predicates
  scenario_manifest.py      # D04-owned blueprint descriptor/factory ref
  blueprint.py              # D04 geometry implementation
  entry_rule_manifest.py    # D05-owned typed rule IDs/version/implementation refs
  evaluators.py             # D05 trigger/invalidation implementation
```

파일명은 D03-06에서 current import/cycle 비용과 함께 확정할 수 있다. D03-01에서 고정하는 것은 **한 폴더=한 owner가 아니며,
D03 manifest가 downstream callable capability를 운반하지 않는다**는 semantic invariant다.

- aggregate `manifest.py`는 implementation module/factory/callable/re-export/import-time registration을 import하지 않는 canonical
  data-only descriptor다. 표준-library value type import까지 문자 그대로 0이라는 뜻은 아니다.
- D03/D04/D05는 별도 discovery root·loader·DI container를 가진다. D03 loader는 strategy manifest+detector만, D04 loader는 scenario만,
  D05 loader는 entry rule/evaluator만 import한다. 각 loader는 forbidden import closure와 module-init side effect 0을 증명한다.
- 각 layer-owned loader는 자기 sealed ID를 자기 implementation으로 resolve해 자기 container/registry를 먼저 만든다. 그 뒤 top-level
  assembly는 owner registry가 노출한 opaque sealed `{id,version,code_digest}` view만 비교하고 executable ref/object를 layer 사이에
  옮기지 않는다. D03 container에서 D04/05/06/07 registry/adapter object reachability는 0이다.
- detector registration은 sealed class ID+code digest+immutable config로 제한한다. 실행 가능한 proof는 모든 `__globals__`나 module
  namespace/transitive graph를 무차별 순회하지 않는다. sealed source root의 finite static import/call graph, code object bytecode가 실제
  참조하는 global/nonlocal name, constructor에 실제 주입된 object, `__closure__`, `__defaults__`, bound `__self__`,
  `functools.partial`, callable-object fields를 bounded recursive allowlist로 검사한다. recursive nested code object도 같은 finite rule을 쓴다. alias/re-export/
  reflection/dynamic import는 isolated child import에서 audit hook+deny adapter를 import **전에** 설치하고, process pre/post state와 attempted
  capability ledger를 비교한다. sealed allowlist 밖 capability가 reachable/attempted이면 boot fail이다. exact reachability와 allowlist는
  D03-06, mutation/fault proof는 D03-09의 mandatory predecessor다.
- assembly는 layer manifest별 exact census와 ID/code digest를 만들고,
  `strategy_id → detector set → opinion → blueprint ID → declared entry rule IDs` edge equality만 검증한다.

## 10. capability와 inclusion 불변식

### 10.1 D03 allowed capability

- immutable D01/D02 payload read.
- pure numeric/typed predicate calculation.
- canonical evidence/assessment construction.
- D03-owned append-only typed publication port와 failure-fact emission. publication port surface는
  `publish(StrategyAssessmentPublication) -> PublicationRef` 하나이며 approved concrete adapter type/code digest allowlist를 갖고
  order/effect/broker interface를 구현하지 않는다.

### 10.2 forbidden capability

- network/DNS/socket/http, credential/API key, env/global config read, filesystem arbitrary read/write.
- current time/implicit latest, subprocess/thread/process launch, dynamic plugin/import outside sealed registry.
- blueprint materialize, trigger/invalidation callable, risk/portfolio/position/order/effect/broker/signing call or handle.
- entry/stop/target/qty/leverage/order type/final capital budget.

architecture proof는 `auto_trade.strategy` 문자열 scan만으로 끝내지 않는다. `weapons/*/strategy_manifest.py|detectors.py`와
D03 symbol-rooted transitive graph·runtime DI object graph를 포함한다. alias/re-export/dynamic import, closure/default/bound-self/partial/
callable object, aggregate import-time side effect, publication-port adapter 밀수 mutation을 각각 boot 전에 잡아야 한다.

D04가 받는 payload는 full assessment/opinion/detection object나 resolver가 아니라 value-type `ScenarioEvidenceView`다.

```text
ScenarioEvidenceView
  assessment_semantic_id / assessment_input_root
  strategy_id / symbol / frame_id / side / style_metadata
  blueprint_id
  score_stripped_detection_projections[]
    detector_id / evidence_group / observed_at / expires_at / typed fact projection
  structural_anchor_projections[] / micro_anchor_projections[]
  typed invalidation_intent_projection
```

projection codec는 D04가 선언한 exact fact/anchor/time field만 복사하고 source `SignalDetection` content ref나 full-ref resolver를 D04에
노출하지 않는다. 따라서 ref를 따라 `strength|reliability`로 우회할 수 없다. `group_scores|strength|reliability|grade|confidence|
capital_prior` 필드와 alias는 schema/type 수준에서 허용하지 않는다. D04 allocation은 D04-owned immutable ladder/allocation policy+geometry만
소유하고, D06은 그 allocation을 hard-cap/승인만 한다. D04/D06 Goal·plan owner fold, transitive forbidden-field dataflow scan, broad
mutation/property proof 전 cutover는 0이다.

### 10.3 inclusion single authority

- inclusion authority는 00/owner approval authority가 별도 발행한 sealed
  `ApprovedStrategyRosterRef(ids,state,revision,digest)`의 `StrategyState` 하나다. physical discovery census와는 독립 input/root다.
- on/off는 opinion evaluation universe만 바꾼다. D04/05/06/07 code registry/effect graph digest는 전후 byte-identical해야 한다.
- OFF가 다른 strategy, fallback builder, generic signal, alternate order path를 켜지 않는다.
- disabled entry도 재활성화 가능한 상태라면 structural admission을 통과해야 한다. 제거/미완성은 DISABLED로 세탁하지 않고
  `RETIRED|INCOMPLETE` disposition을 별도 migration/inventory에 둔다.
- current ambiguous `strategy_ids` subset config는 제거하고, approved roster root를 가리키는
  `expected_strategy_roster_ref` exact-equality boot assertion으로 교체한다. missing/extra/state/version/digest mismatch는 모두 startup fail이다.

approved runtime roster와 별도로 legacy migration closure manifest를 유지한다. current 19 runtime IDs는 legacy 33의 strict subset이며,
나머지 14는 `ACTIVE rewrite_required` 12, `rejected_catchall` 1, `DISABLED_MAINTENANCE rewrite_required` 1이다. target roster seal 전에
legacy 33 strategy와 57 engine 각각이 runtime manifest로 연결되거나 `RETIRED|REJECTED|INCOMPLETE` terminal disposition을 가져야 한다.
approved roster root, legacy migration closure, physical discovery, assembled runtime graph의 4-way reconciliation이 닫히지 않으면 startup은
실패한다. 이는 33을 runtime cardinality로 되살리는 것이 아니라, 이관 대상의 조용한 유실을 막는 별도 closure다.

집합 계약은 다음과 같다.

```text
legacy_33 = runtime_linked_legacy ⊎ RETIRED ⊎ REJECTED ⊎ INCOMPLETE
approved_runtime_ids = physical_discovery_ids = assembled_runtime_ids
approved_active_ids = evaluation_universe_strategy_ids
runtime_linked_legacy ⊆ approved_runtime_ids
legacy_57_engines = runtime_linked_engines ⊎ RETIRED ⊎ REJECTED ⊎ INCOMPLETE
assembled_detector_owner_ids ∪ assembled_blueprint_owner_ids ∪ assembled_rule_owner_ids ⊆ approved_runtime_ids
```

`INCOMPLETE`는 회계상 terminal row일 뿐 Phase completion/promotion을 허용하는 완료 disposition이 아니다. 하나라도 남으면 migration
closure의 accounting은 닫힐 수 있어도 **Phase completeness와 target roster cutover는 차단**된다.

root 비교는 의미가 같은 축끼리만 한다. approved↔discovery↔assembled strategy는 ID/state/spec version/code digest를 exact 비교하고,
approved active↔evaluation universe는 strategy ID/state를 비교한다. legacy row는 각 strategy/engine이 runtime target ID+target version으로
정확히 link됐는지 또는 mutually-exclusive terminal disposition 하나인지 비교한다. detector/blueprint/rule은 각 owner ID가 approved
admitted set에 속하는지와 owner registry의 version/code digest가 assembled sealed view와 같은지를 비교한다.

## 11. cross-layer obligations

| owner | D03이 요구하는 계약 | D03-01 disposition |
|---|---|---|
| D01 | exact pinned fact refs, source/event/available clocks, blindness vs measured absence | inherited; detail D03-02 |
| D02 | committed query/result/hit refs, no raw/latest fallback, actual-used structural refs | inherited; detail D03-02/06 |
| D04 | exact blueprint admission; D03 asserted refs의 integrity 보존 + materialization 전 선언한 D04-owned approved pinned D01/D02 query 허용; actual-used union closure | OPEN owner fold D04 |
| D05 | independent sealed rule-policy root와 birth declaration exact equality; complete rule universe+epoch/state/fact refs 봉인; fresh PIT 재검증 | OPEN owner fold D05 |
| D06 | grade/group score 직접 sizing 0; approved scenario/economic edge에서만 risk 판단 | OPEN owner fold D06 |
| D07 | D03 reachable order/effect/signing edge 0 | inherited S0 |
| D09/00 | learning은 proposal only; approved roster/policy ref를 00이 주입 | inherited; detail D03-04/09 |

scenario birth는 현재 active rule만이 아니라 그 scenario에 **잠재 적용 가능한 complete trigger/invalidation/overlay rule universe**,
각 rule ID/version, active/inactive state, policy epoch/root, source fact refs를 봉인한다. D05는 fresh PIT facts로 동일 universe를 평가한다.
materialization 뒤 rule-set/overlay-policy epoch가 바뀌면 기존 scenario는 `STALE_POLICY→DEFER|EXPIRE`이며 새 rule을 조용히 무시하거나
D03을 재실행해 arm하지 않는다. unavailable/unknown rule/fact도 arm 금지다.

completeness oracle은 scenario/blueprint 자기신고가 아니다. independent sealed D05 rule-policy registry/root가
`(strategy_id, blueprint_id, leg_role) → expected rule IDs/version/state/policy root`를 소유하고 scenario birth declaration과 exact equality를
검증한다. missing/extra/version/state/root mismatch는 materialization/arm을 fail한다.

D03은 자기가 assertion한 evidence ref의 identity·provenance integrity만 소유한다. Scenario의 thesis closure는 언제나 full
`AssessmentSemanticId + assessment input root`를 보존한다. D04는 geometry authority로서 materialization 전에
자기 query plan에 선언하고 pin한 D01/D02 query를 추가로 실행할 수 있다. 최종 actual-used set은 `D03 evidence refs 중 실제 사용분 ∪
D04-owned pinned query refs`인 **geometry actual-used closure**이며, full thesis closure를 대체하거나 축소하지 않는다. raw snapshot/book,
implicit latest, 미선언 resolver query는 어느 쪽에도 포함될 수 없다.

## 12. current code disposition

| current surface | status | target action |
|---|---|---|
| `strategy/models.py` | operational but provenance/deep immutability incomplete | MODIFY |
| `strategy/spec.py`, `registry.py`, `requirements.py` | operational typed foundation | KEEP + version/roster ref |
| `strategy/evaluator.py` | operational; emitted declaration/PIT central guard missing | MODIFY |
| `strategy/confluence.py` | operational; same-group max and ID useful | KEEP mechanics + canonical codec/input refs |
| `strategy/manifest.py` | cross-layer callable ownership proof gap S1 | SPLIT semantic manifests |
| `app/composition.py` | operational assembly; layer capability mixed | MODIFY after manifest split |
| `app/scan.py` | operational single path; raw/transient handoff | MIGRATE to D01/D02 refs + publication |
| `scenario/materializer.py` | exact registry pair; evidence presence-only | D04 owner MODIFY |
| `infra/config.py strategy_ids` | misleading non-authoritative surface | REMOVE; REPLACE with approved roster ref assertion |
| 19 weapon folders | operational current roster | KEEP organization; generated layer census |
| 33/57 migration manifest | historical disposition evidence | KEEP as migration archive, not runtime roster SSOT |

## 13. D03-01 executable acceptance obligations

1. current baseline census fixture는 19/30/19를 사실로 기록하되 target expected set은 independent approved roster ref에서 생성한다.
2. legacy 33/57과 runtime roster를 같은 cardinality universe로 합치지 않되, 위 disjoint-union 집합식과
   `approved=discovery=assembled` equality를 증명한다. INCOMPLETE가 있으면 Phase/cutover completion은 fail이다.
3. stable snapshot/input semantic scope를 포함한 every active closure EvaluationCellKey가 candidate/abstain/failed/not-applicable 정확히
   하나를 가지며, 동일 frame 재시도는 같은 key, 다음 committed frame은 다른 key이고 eligibility와 verdict가 정합한다.
4. unsupported side는 NOT_APPLICABLE이며 opportunity denominator에서 제외된다.
5. detector return의 detector ID/owner/evidence group/frame/symbol이 declaration과 exact-equal이다.
6. detection/fact/anchor의 event/observed/received|available/confirmed knowledge clock이 cutoff 뒤면 FAILED+scenario 0이고,
   `expires_at`은 declared validity policy와 source/anchor expiry minimum에 exact 결박한다. expired/huge/unknown/mismatch와 mixed
   valid+future detection도 FAILED+scenario 0이다.
7. construction 뒤 source nested mutation에도 original assessment bytes/root는 불변이고 publication 내부 nested mutation은 즉시 거부된다.
8. different detector order, mapping order, process, hash seed, timezone, locale에서 canonical assessment bytes가 같다.
9. D03 strategy manifest가 blueprint/trigger/invalidation/risk/order callable을 담으면 boot fail이다.
10. D03 symbol-rooted graph에서 network/env/file/subprocess/broker/risk/order/effect capability injection이 각각 fail한다.
11. strategy state toggle 전후 downstream 04/05/06/07 code/registry/effect graph digest가 같다.
12. expected roster config missing/extra/subset mismatch는 startup fail이며 inclusion fallback 0이다.
13. CANDIDATE assessment 없이 D04 materialization 0, ABSTAIN/FAILED/NOT_APPLICABLE에서 scenario 0이다.
14. D04가 raw/latest/global fallback을 읽는 mutation은 fail한다. 단, D04는 materialization 전에 선언·pin한 D04-owned approved D01/D02
    query를 독립적으로 사용할 수 있다.
15. scenario는 full AssessmentSemanticId+input root thesis closure를 보존한다. 별도 geometry actual-used refs는 D03 evidence 중 실제 사용한
    refs와 D04-owned pinned query refs의 union이며 전부 provenance/digest closure를 가진다.
16. strategy-derived micro-anchor와 D02 structural ref의 owner/type/provenance가 섞이거나 재-mint되지 않는다.
17. grade/confluence/capital prior/qty/leverage/entry/SL/TP/order field 재삽입은 schema/architecture fail이다.
18. detector exception/evaluation schema·canonicalization·provenance failure를 ABSTAIN으로 기록하면 fail한다. persistence/delivery
    failure를 새 durable FAILED assessment로 가장하면 fail하며 committed cardinality와 admission은 acceptance 27 상태기계를 따른다.
19. full assessment round-trip과 restart replay가 detection/fact/anchor/invalidation content bytes·semantic refs를 보존하며
    store/commit/location ref가 semantic content에 들어가면 fail한다.
20. risk-increasing effect까지 도달 가능한 capability/reachability graph는 `03→04→05→06→07` 하나뿐임을 증명한다. 이는 각 assessment가
    모든 layer를 exact-one 호출한다는 뜻이 아니며 ABSTAIN/DEFER/REJECT의 downstream invocation 0을 보존한다.
21. aggregate manifest import, callable closure/default/bound-self/partial/object/global, publication adapter로 forbidden capability를 밀수하면 boot 전 fail이다.
22. production discovery/import를 사용하지 않고 별도 committed static artifact에서 approved roster fixture/root를 만들며, approved-only와
    observed-only missing/extra/state/version/digest mutation을 각각 fail한다.
23. scenario birth complete rule universe/policy epoch 누락과 post-birth epoch 변경 후 arm을 각각 fail한다.
24. semantic content가 같은 재시도는 같은 AssessmentSemanticId를 만들며 run/attempt/commit/ref 변경은 semantic ID를 바꾸지 않는다.
25. `group_scores` mutation은 assessment/09 attribution bytes를 바꾸되 D04 allocation·D06 risk bytes는 바꾸지 않아야 한다.
    allocation authority는 D04/D06 approved contract에만 있다.
26. D03 asserted refs 외 D04-owned pinned query가 허용되되, 미선언 query와 raw/latest fallback은 fail한다.
27. codec/pre-commit reject/commit-ack loss/post-commit delivery failure에서 committed cardinality 0/0/unknown/1과 D04 admission 0,
    authoritative read-after-error, outbox idempotent redelivery를 각각 증명한다.
28. declared TTL의 min/max/exact boundary, source/anchor shorter expiry, huge expiry mutation을 검증하고 validity 연장을 fail한다.
29. `ScenarioEvidenceView`는 assessment/input identity, cell identity, blueprint, score-stripped typed detection fact/time projection,
    anchor/invalidation projection의 exact schema를 충족한다. full opinion/detection ref resolver나 group_scores/strength/reliability/grade/
    confidence/capital-prior 또는 alias가 D04/D06 dataflow로 도달하면 schema/architecture/property proof가 fail한다.
30. independent D05 expected rule-policy root와 birth declaration의 missing/extra/version/state/root mismatch를 각각 fail한다.

## 14. D03-01 결정 제안표

| ID | 제안 | 상태 |
|---|---|---|
| D03-01A1 | 03을 Strategy Evidence Interpretation Authority로 정의 | PROPOSED |
| D03-01A2 | 03 semantic owner는 folder 전체가 아니라 spec/detector/assessment role | PROPOSED |
| D03-01A3 | current baseline은 19 ACTIVE/30 detector/19 blueprint, legacy 33/57은 별도 migration closure universe | PROPOSED |
| D03-01A4 | approved roster·legacy migration closure·physical discovery·assembled graph를 독립 4-way exact reconcile; prose 숫자/discovery 자기참조 금지 | PROPOSED |
| D03-01A5 | D01/D02 pinned committed refs만 input authority; raw/latest/global fallback 0 | PROPOSED |
| D03-01A6 | 03은 방향 가설·required evidence·abstain·typed invalidation meaning 소유 | PROPOSED |
| D03-01A7 | 03은 scenario geometry·watch callable·edge/size/risk/order/effect authority 0 | PROPOSED |
| D03-01A8 | total result는 StrategyAssessmentPublication, Opinion은 candidate/abstain semantic payload | PROPOSED |
| D03-01A9 | stable snapshot/input scope별 eligible cell terminal은 CANDIDATE|ABSTAIN|FAILED exact-one | PROPOSED |
| D03-01A10 | unsupported side는 NOT_APPLICABLE roster closure이며 opportunity denominator 제외 | PROPOSED |
| D03-01A11 | failure/no-opinion을 ABSTAIN으로 세탁 금지 | PROPOSED |
| D03-01A12 | candidate는 주문·materialization·economic edge·risk 승인 아님 | PROPOSED |
| D03-01A13 | emitted detector ID/owner/group/frame/symbol을 declaration과 evaluator boundary에서 exact 검증 | PROPOSED |
| D03-01A14 | semantic_evaluation_at을 content/key에 고정하고 knowledge cutoff+declared/source/anchor expiry 결박; future/expired/huge/unknown/mixed FAILED | PROPOSED |
| D03-01A15 | recursive immutable/canonical evidence와 cross-process/TZ/locale/hashseed byte parity | PROPOSED |
| D03-01A16 | semantic content ID와 attempt envelope·commit receipt 분리; semantic ID에 self/run/commit/ref hash 금지 | PROPOSED |
| D03-01A17 | full evidence durable 보존; pre-commit=0, ack-loss=unknown, post-commit delivery failure=committed 1+pending/outbox | PROPOSED |
| D03-01A18 | scenario full thesis closure 보존; score-free ScenarioEvidenceView와 D03 evidence+사전선언 D04 query actual-used union 분리 | PROPOSED |
| D03-01A19 | strategy micro-anchor와 D02 structural ref authority/type/provenance 분리 | PROPOSED |
| D03-01A20 | physical weapon colocation 유지 가능하나 Strategy/Scenario/Entry semantic manifests 분리 | PROPOSED |
| D03-01A21 | D03 manifest의 blueprint/trigger/invalidation/downstream executable callable 소유 0 | PROPOSED |
| D03-01A22 | layer loader가 owner container에서 ID→implementation resolve; assembly는 sealed view만 비교하고 executable object 운반 금지 | PROPOSED |
| D03-01A23 | D03 import+runtime DI object graph의 network/env/file/subprocess/risk/order/effect capability와 callable/adapter 밀수 0 | PROPOSED |
| D03-01A24 | inclusion authority는 sealed StrategyRosterRef StrategyState 하나 | PROPOSED |
| D03-01A25 | strategy on/off는 opinion universe만 변경, 04/05/06/07 graph digest 불변 | PROPOSED |
| D03-01A26 | OFF가 fallback strategy/builder/order path를 켜는 방식 금지 | PROPOSED |
| D03-01A27 | RuntimeConfig.strategy_ids는 제거하고 independent approved roster ref exact assertion으로 교체 | PROPOSED |
| D03-01A28 | grade/confluence_score/capital_prior_hints를 target authority에서 제외 | PROPOSED |
| D03-01A29 | current group_scores→D04 ladder allocation edge를 제거하고 D04/D06 owner fold 후 설명/09 attribution 전용으로 축소 | PROPOSED |
| D03-01A30 | family/style은 metadata, 04 route authority는 exact blueprint_id 하나 | PROPOSED |
| D03-01A31 | independent D05 rule-policy root와 birth universe exact equality 후 state+epoch/root 봉인, D05 fresh PIT 재검증 | PROPOSED |
| D03-01A32 | policy epoch 변경은 STALE_POLICY→DEFER|EXPIRE; post-birth strategy 재실행·새 overlay 우회 arm 금지 | PROPOSED |
| D03-01A33 | D04/D05/D06 owner fold 전 callable/evidence-view/group-score sizing cutover 활성화 0 | PROPOSED |
| D03-01A34 | current operational scan path는 보존 seam이지만 transient raw handoff는 target publication으로 교체 | PROPOSED |
| D03-01A35 | D03-01 acceptance 1~30은 D03-09 executable proof obligation으로 승격 | PROPOSED |
| D03-01A36 | D03-01 승인은 정의·권한 경계만 확정하며 구현·store·cutover·Phase 완료를 의미하지 않음 | PROPOSED |

D03-01은 현재 code deletion이나 runtime 변경을 승인하지 않는다. 대표님 승인 뒤 A1~A36을 Goal/plan에 fold하고,
다음 cursor `D03-02 — pinned 입력·시간·PIT·provenance boundary`로 이동한다.
