---
type: design
status: active
updated: 2026-07-30
component: 02_levels
tags: [crypto, flow_v3, goal, levels, vpvr, final_form]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/levels/
historical_reference: pre-purge trade/levels/** · VPVR source (git history before 5dbc104 only)
---

# 02_levels — Goal (최종 구현 형태)

> **상위 계약:** [PLAN.md §설계 철학](../PLAN.md). 02는 **major horizontal structural S/R 좌표와
> LevelBook-derived target/invalidation candidate의 좌표 SSOT**다. 실제 entry·SL·TP·revalidation predicate 선택은
> 04가 소유한다. 전략·패턴·이벤트 micro anchor는 소유 layer의 typed evidence이며 major Level로 재발행하지 않는다.
> D02-01의 승인된 target schema는 [`CODEX_DESIGN.md`](CODEX_DESIGN.md)에 있다. 단 A18/A21의 05→06 proof
> handoff는 D05/D06 cross-layer fold 전까지 OPEN이다. D02-04의 identity·revision·relation·anchor-reference 설계도
> 2026-07-30 대표님 승인 target이다. D02-05의 5-class producer taxonomy, output-class child-scope result closure,
> family별 PIT/lifecycle·catalog 계약도 같은 날 승인됐다. 구현·cutover 증거는 아직 OPEN이다.

---

## 0. 한 줄

**큰 지지·큰 저항 좌표의 단일 진실 공급원(SSOT).**
기본 축 = **VPVR 매물대**. 전 전략·시나리오가 같은 뼈대를 본다.
major horizontal structure를 사용하는 SL·TP·1·2차 앵커는 이 book의 좌표를 참조한다. 모든 geometry가 반드시
LevelBook에서 유래하는 것은 아니다.

---

## 1. 왜 이 층이 있는가

| 문제 | 해법 |
|---|---|
| 엔진마다 제각각 S/R | 공통 LevelBook |
| 잔가지 수십 개 → 노이즈 | **major only** 정책 |
| 시나리오 1·2차·SL 앵커 부재 | 구조 좌표 제공 |

시나리오(04)의 major S/R 기반 LegSpec anchor·stop은 **여기서 실현 가능한 레벨**에 붙는다. pattern retest·event
micro geometry는 04/producer 소유 evidence로 남는다.

---

## 2. 최종 구현 형태

### 2.1 Level 모델

```text
StructuralLevel:  # D02-01 approved target; current Level.role은 transitional
  structure_id, structure_revision, structure_content_digest, lineage_state_digest, symbol,
  kind: VPVR_HVN | VPVR_POC | VPVR_LVN | SWING_CLUSTER | SESSION | …
  lo, hi,           # 존 (점 아닌 밴드)
  mid,              # 대표가
  typed_evidence,   # family별 단위·provenance 보존; cross-family raw scalar 합산 금지
  tf_context,       # 어느 프로파일/TF에서 왔는지
  as_of, source
```

```text
LevelRelationView(reference):
  structure_id, structure_revision, relation: below|overlaps|above
  readiness: ready|unjudged|unusable

LevelBookContent(symbol):
  structural_levels: StructuralLevel[]
  profile_layers, special_facts
  meta: profile_shape, quality
```

### 2.2 산정 철학

1. **VPVR 구조** — HVN은 barrier candidate, POC는 magnet, LVN은 transit corridor다. 방향성 SUPPORT/RESISTANCE는
   pinned reference relation view에서만 계산한다.
2. swing cluster와 session high/low는 structural candidate, round는 context-only, AVWAP은 dynamic overlay,
   naked POC는 special fact다. 서로 다른 output class를 structural candidate로 세탁하지 않는다.
3. 잡레벨 남발 금지 — “차트에 그릴 major N개” 감각 (N은 계획에서 확정).  
4. TF: 스타일(scalp/day/swing)이 소비할 **프로파일 계층** 제공. 전략이 사설로 재계산해 SSOT를 깨지 않음.

### 2.3 API (목표)

| 함수 감각 | 용도 |
|---|---|
| `assemble_level_book(structural_input, manifest) -> AppendPublicationRequest` | mark-independent deterministic content 조립·append 요청 |
| `project_relation(content, reference_mark_ref) -> LevelRelationView` | pinned 기준가격 관계 view |
| `query_levels(content, query_spec) -> LevelQueryResult` | 구조 후보·absence/readiness fact |
| current `build_level_book(snapshot, config) -> LevelBook` | target cutover 전 transitional pure seam |

D02-02 승인 계약상 producer는 whole snapshot이나 `StructuralLevel`을 직접 발행하지 않는다. verifier가 catalog에서
materialize한 최소 `ProducerInputSlice`만 받고 value-only `ProducerPayload`를 반환하며, runner가 identity·digest·
`FactReadTrace`를 stamp한다. selected ACTIVE execution scope는 manifest classified/registered/expected/executed/result
scope와 exact-equal해야 한다. consumer는 generated callsite+purpose+query binding으로 권한을 받고 verified
book/relation/query만 소비한다. raw candidate/result와 family 합집합 권한은 target에서 금지한다.

D02-04 승인 계약상 candidate semantic identity와 producer execution occurrence를 분리한다. persistent structure는
content digest와 lifecycle-state digest를 함께 가진 monotonic revision이며, source correction·tombstone·merge·split은
immutable prior ref를 덮어쓰지 않는 explicit transition이다. SUPPORT/RESISTANCE는 structural content가 아니라 pinned
reference에 대한 full-band relation view다. Scenario는 birth 시점의 full structure revision/content/state/query/band ref를
불변으로 보존하고 current revalidation proof를 별도로 기록한다.

D02-05 승인 계약상 profile/candidate/special/dynamic/context output class를 분리하고, verifier가 execution scope와
output-class child scope의 expected/materialized/result exact equality를 강제한다. AVWAP selector는 verifier-recomputed eligible
universe와 PIT stage DAG를, naked POC는 epoch/profile/lifecycle revision 분리를 지킨다. round는 D02-07 context-only이며
projected liquidation은 02 catalog에 등록하지 않는다.

D02-06 승인 계약상 canonical merge는 precommitted `CanonicalMergeScopeRef+resolution class`의 exact tick domain에서만 수행하고,
default-deny capability matrix·scope-local maximal-cluster ambiguity·family-balanced representative·비축소 uncertainty를 사용한다.
base structure catalog와 `MajorProfileLayerPolicyRef`별 canonical major publication을 분리하며, projection은 exact root closure/PIT,
policy-owned spacing, total feasibility/ambiguity/resource disposition을 보존한다. major 탈락은 structure tombstone이 아니다.

D02-07 승인 계약상 query는 committed catalog/major·PIT-authorized rational reference·generated consumer binding을 semantic input으로
봉인하고 execution envelope와 분리한다. nonempty-domain `ASSESSED_EMPTY/ASSESSED_SCOPE_NO_MATCH`만 구조 부재이며 quarantine·degraded·
resource·tie는 clear runway가 아니다. 모든 consumer는 durable tagged result/hit refs와 actual-used native refs를 보존하고,
03/04/05/06/07/08/09 경계를 넘어갈 때 birth/current·claim/effect/attribution closure를 유지한다.

D02-08 승인 계약상 dedicated `levels.sqlite3`는 immutable content identity·append-only location·delivery/stage-slot/head/
lineage/binding/outbox를 소유하고, `CATALOG_TRANSITION|DERIVED_ARTIFACT`와 PREPARED→VISIBLE→COMMITTED를 통해
query/relation/major의 base-lineage mutation을 차단한다. current 03/04/08은 shared COMMITTED route만 쓰며 D05/D06 승인+구현·
07 exact-ref persistence 전 runtime partial activation은 0이다. D02-09 acceptance/proof 설계 A1~A48은 대표님이
2026-07-30 승인했지만 구현·cutover·40/40 실행 증거는 아직 OPEN이다.

### 2.4 라벨

별도 `labels` 폴더 신설 **안 함** (미확정 시).  
구조 태그는 Level.kind / meta에 흡수. 전략 셋업 이름은 03.

---

## 3. 입·출력 · 경계

| in | out | 금지 |
|---|---|---|
| 현재: 01 SymbolSnapshot / target: pinned analysis·publication refs | 현재: LevelBook / target: immutable publication | long/short 결정 |
| | | 시나리오 생성 |
| | | 주문 |

**비범위:** 관측 수집(01), 진입 타이밍(03), 도면(04), “이 레벨에서 사라” 결정.

---

## 4. 불변

1. 소비처가 로컬에서 major S/R을 **재발명해 SSOT를 깨면 안 됨** (전략 own micro-level은 힌트, major 대체 아님).  
2. lookahead 금지 (미래 프로파일).  
3. `VALID_EMPTY`만 “구조 없음”으로 소비한다. unjudged/degraded/unusable을 빈 book으로 세탁하지 않는다.
4. root cutoff와 derived consumer stage를 분리하고, operation 시작 전에 store/journal/epoch별 PIT read boundary를 봉인한다.
5. LevelBook publication은 PREPARED→VISIBLE(store-internal)→COMMITTED availability proof 이후에만 소비한다.
6. provenance는 typed DAG + `FactAccessManifest` exact closure이며 latest/backdated boundary를 과거 권위로 쓰지 않는다.
7. mutable store generation/stage/retry order와 current mark는 structure ID/content에 들어가지 않으며 CAS fence/relation view에만 쓰인다.
8. terminal/correction revision, composite tombstone, concurrent birth는 lineage-set/candidate-consumption/predecessor CAS로 원자화한다.
9. semantic query 동률은 ID 정렬로 winner를 만들지 않고 typed `AMBIGUOUS`로 반환한다.
10. 06의 risk-increase revalidation은 action 이름이 아니라 max-over-transition-path economic delta와 claim-bound one-time proof를 사용한다.

---

## 5. 완성 조건

> 2026-08-01 실물 동기화 감사: 본 절 미체크는 드리프트가 아니라 **정직한 상태**다 — 체크박스가 codex D02-01~09 *target* 기준으로 재작성됐고(2026-07-30) 그 target 구현은 0이다. 현행 transitional 자산(profile/swing/naked_poc + `build_level_book`)은 별도로 라이브. 증거: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [ ] `StructuralAssemblyInput`·`RelationProjectionInput`·`StructuralLevel`·`LevelBookContent`·relation/query result 스키마
- [ ] deterministic content + semantic envelope + PREPARED/VISIBLE/COMMITTED store publication identity
- [ ] post-visibility availability proof, generation/stage/lineage CAS, correction/prefix replay
- [ ] typed provenance DAG, store-domain PIT boundary, CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay
- [ ] producer/window/query scope의 typed disposition과 catalog closure
- [ ] candidate semantic/execution ref 분리와 structure birth/revision/terminal/correction lineage state machine
- [ ] full-band relation/readiness semantic identity와 deterministic query ambiguity contract
- [ ] immutable birth anchor + exact current successor/revalidation proof + claim-bound risk handoff
- [ ] static producer/consumer catalog와 manifest/runtime/callsite/fixture 양방향 exact closure
- [ ] VPVR·swing·naked POC 보존 + producer result/manifest 계약
- [ ] merge·ProfileLayer major projection + 회귀/property/PIT 테스트
- [ ] 03·04·08 pinned publication/query cutover와 actual-used-anchor evidence
- [ ] UI가 authority=false projection으로 같은 publication identity 표시
- [ ] D02-09 acceptance evidence와 Phase authority 동기화

---

## 6. 참고

현재 V3 `00_auto_trade/src/auto_trade/levels/*`와 소비부가 operational reference다. 삭제된 V2
`trade/levels/*`·VPVR·zone_scenario 구현은 필요할 때 `5dbc104^` 이전 git history에서 **좌표 품질 참고**로만 읽는다.
최종 SSOT는 본 층 API다.

---

## 7. flow_V2 하베스트 반영 (2026-07-16)

> Level을 "어디"에서 "어디 + 얼마나 버틸까"로 확장 — 단, 판정은 03(02는 증거만).

### 7.1 per-Level 돌파/유지 증거 (스칼라 strength 넘어)
- `Level.evidence`에 판별자를 타입으로 부착: `touch_count`/`age_bars`/`volume_share` · 접근 성격 · HVN/LVN kind.
  family별 단위와 provenance를 보존하고 직접 합산하지 않는다. → 03이 book만으로 돌파/유지 판단. **증거 필드일 뿐 verdict 아님**이며,
  검증 전 연구 수치는 생산 코드 기본값으로 쓰지 않는다.
- **터치횟수 = 역U자 피로도**(peak ~3, **선형 아님** — 6번째 터치는 3번째보다 약함). `_norm_retest` 재사용.

### 7.2 VPVR 형상이 돌파/유지 지도
- **LVN = 관통 통로**(가격 가속), HVN=barrier candidate, POC=magnet. support/resistance 라벨은 structural content에 금지한다.
- **profile_shape** = D자(POC 중심, 균형=range/유지) vs bimodal·p/b(불균형=trend/돌파). `LevelBook.meta.profile_shape` 근거화. bimodal은 단일-POC 지지 로직서 **제외**(가짜 자석 방지).
- **approach-conditioned view** — 같은 레벨도 접근 성격에 따라 해석이 달라질 수 있다. 02는 base strength를 변경하지 않고 원시 접근 증거만 보존하며, 03이 전략별로 해석한다.

### 7.3 청산 자료의 최종 처분
- projected liquidation/density는 D02-05 승인에 따라 02 target catalog·`Level.meta`에 등록하지 않는다. own-position liquidation
  projection은 06/08 risk/manage가 소유하며, public force-order event는 market-wide density의 권위가 아니다. round는 D02-07
  context-only로만 남는다.

### 7.4 가져오지 말 것
- zone_score 44필드/grade_zones 재도입(offline-validator 전용) · DeepSupp/ML 클러스터링(반증) · trendline(빗각)을 수평 SR/Level로 편입(latent coupling §3-J, 동적 오버레이 feature로만) · tp_policy(grade×style TP·Donchian 트레일=백테 전용, observe/levels 소관 아님).
