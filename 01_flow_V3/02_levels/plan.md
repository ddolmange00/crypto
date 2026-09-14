---
type: implementation_plan
status: active
updated: 2026-07-30
component: 02_levels
tags: [crypto, flow_v3, levels, vpvr, support-resistance]
authority: detailed implementation plan
---

# 02_levels 세부 구현계획

> Goal: `Goal.md`
> Research: `research.md`
> 구현 위치: `00_auto_trade/src/auto_trade/structure/`
> 현재 입력/출력: `auto_trade.market_data.SymbolSnapshot` → 불변 `LevelBook`
> D02-01 approved target: pinned analysis/publication refs → deterministic content + append request + store commit receipt
> D02-02 approved target: minimal typed input slices + verifier-owned static producer/consumer catalog + execution-scope closure
> D02-03 approved target: typed provenance DAG + operation-frozen PIT boundary + PREPARED→VISIBLE→COMMITTED availability proof
> D02-04 approved target: semantic/execution identity split + persistent structure lifecycle + reference-relative relation + immutable birth/current proof
> D02-05 approved target: 5-class producer taxonomy + output-class child-scope closure + family PIT/lifecycle/catalog authority
> D02-06 approved target: scope-local canonical merge + lineage handoff + named major publication + exact uncertainty/feasibility contract

## 1. 완료 정의

02는 다음이 모두 성립할 때만 완료한다.

- current `Level/LevelBook` foundation을 보존하면서 target `StructuralAssemblyInput`, `RelationProjectionInput`, `ProducerResult`, `StructuralLevel`,
  `LevelBookContent`, append request/commit receipt ref, relation/query result 타입이 유효성 검사를 가진다.
- VPVR가 닫힌 candle만 사용하고 range-overlap volume 보존을 증명한다.
- POC/HVN/LVN과 profile-shape 원시 지표를 결정론적으로 산출한다.
- swing/session은 structural candidate, round는 query context set, AVWAP는 dynamic overlay, naked POC는 special fact 계약으로 들어온다.
- merge와 major selection은 중복 제거·폭 상한·tick/ATR 척도를 지킨다.
- 실패 source와 정상 무레벨을 producer/window/query scope의 typed disposition으로 구분한다.
- ACTIVE producer의 selected/classified/registered/executed/result set과 runtime consumer/catalog를 양방향으로 닫는다.
- 04가 ID 기반으로 nearest/between/invalidation candidate를 질의한다.
- pinned D01 publication/CandleCoverage→02 integration, replay, property, lookahead 회귀 테스트가 통과한다.
- store/journal/sequence-epoch별 content·visibility·availability-proof sequence와 operation-start boundary freeze를 증명한다.
- 삭제된 V2 `trade/levels`는 historical reference로만 남고, 현행 V3 consumer의 직접 계산·partition traversal이 generated
  committed query binding으로 이전되어 평행 SSOT가 남지 않는다.

## 2. 생산 파일

```text
00_auto_trade/src/auto_trade/structure/
  __init__.py
  models.py          # 공개 schema와 검증
  config.py          # 불변 LevelConfig, fingerprint
  profile.py         # range-overlap histogram, VA, node/shape facts
  candidates.py      # 공통 LevelCandidate와 producer protocol
  catalog.py         # static producer/consumer specs, assembly manifest, closure verifier
  inputs.py          # StructuralAssemblyInput, ProducerInputSlice, relation/query typed inputs
  publication.py     # canonical content/request/ref schema와 store boundary adapter
  projection.py      # mark-bound relation 및 authority=false UI projection
  swing.py           # confirmed swing adapter
  session.py         # previous day/week/session levels
  avwap.py           # anchored VWAP evidence
  merge.py           # uncertainty-aware cluster/dedup
  book.py            # build_level_book 단일 조립기
  query.py           # nearest/between/invalidation candidates
```

프로덕션 파일은 번호 폴더 아래 만들지 않는다. `00_auto_trade/02_levels/`는 문서 인덱스만 유지한다.

## 3. 구현 슬라이스

### L1. schema와 불변식

1. RED: 잘못된 band, 역할/kind 불일치, NaN strength, 중복 ID, watermark 이후 provenance를 거부하는 테스트.
2. GREEN: frozen dataclass + enum + tuple/mapping 불변 복사.
3. `LVN`은 `NODE` role만 허용한다.
4. `base_strength`는 `[0,1]`, `uncertainty >= 0`, `lo <= mid <= hi`를 강제한다.
5. book은 symbol/frame/config/as_of/watermark를 반드시 가진다.
6. target producer는 value-only payload만 반환하고 runner가 provenance/identity/digest를 재계산한다.
7. arbitrary object/metadata/callable을 recursive canonical allowlist 밖에서 거부한다.

### L1a. producer/consumer catalog closure

1. RED: selected ACTIVE execution scope와 manifest classified/registered/expected/executed/result scope 중 하나가 빠지거나
   추가되면 assembly를 거부하는 fixture.
2. static `LevelProducerSpec`, versioned `LevelAssemblyManifest`, generated callsite+purpose 단위 `LevelConsumerSpec`을 구현한다.
3. coverage-only readiness와 payload-derived structural-window disposition을 분리한다.
4. producer에는 catalog가 materialize한 최소 `ProducerInputSlice`만 넘기고 whole snapshot/raw store/callback 접근을 금지한다.
5. consumer는 raw producer payload/result/candidate를 읽지 않고 committed book/relation/query ref만 사용한다.
6. optional producer도 selected scope에 들어오면 silent skip 없이 typed result/disposition을 남긴다.

### L1b. PIT provenance와 publication identity

1. RED: future availability, backdated cutoff, operation 시작 후 boundary 교체, cross-store/epoch sequence 비교를 거부한다.
2. `SourcePublicationNode | DerivedPublicationNode | ExecutionResultNode | ArtifactNode` provenance DAG와 cycle/orphan/digest 검증을 구현한다.
3. caller semantic envelope과 store visibility/availability envelope을 분리한다.
4. PREPARED content, reader-invisible VISIBLE, post-visibility-observed COMMITTED availability proof를 각각 CAS로 전이한다.
5. generation은 SEALED root equality와 OPEN derived-stage fence를 분리하고 lineage head/idempotency를 같은 transaction에서 검증한다.
6. relation/query는 shared committed publication 또는 consuming decision에 atomic embedded evidence 중 하나로 durable화한다.
7. CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay와 correction prefix 불변 fixture를 추가한다.

### L1c. structure identity·lifecycle·relation·anchor reference

1. RED: same ID/revision의 content/state digest collision, mutable generation에 따른 birth-ID drift, duplicate concurrent birth를 거부한다.
2. `ProducerCandidateSemanticRef`와 execution occurrence ref를 분리하고 same semantic replay는 revision 대신 `OBSERVED_AS`로 기록한다.
3. active/terminal revision, correction, tombstone, merge, split, revival을 immutable transition graph와 monotonic head로 구현한다.
4. lineage-set generation, candidate-consumption uniqueness, predecessor content/state head를 LevelBook append와 같은 transaction에서 CAS한다.
5. mark-independent structural content와 `GeometricRelation`/`RelationReadiness` view를 분리하고 edge equality는 OVERLAPS로 고정한다.
6. semantic rank 동률 single-result query는 ID/order winner 대신 `AMBIGUOUS`를 반환하고 query spec/result ref hash cycle을 금지한다.
7. Scenario birth anchor는 full structure revision(content+state), book/query/relation/band ref를 보존하고 current proof와 분리한다.
8. split/merge/correction successor는 explicit edge/selection rule이 없으면 rebind하지 않으며 query miss를 lineage absence로 승격하지 않는다.
9. 06 handoff는 compound action의 max-over-transition-path risk, successor-protection armed-before-retire, claim-bound one-time proof를 요구한다.

### L2. 명시적 profile config

1. base immutable config에는 producer histogram/peak 파라미터와 exact tick geometry ref를 둔다. canonical merge 폭은
   input 전 catalog가 봉인한 `CanonicalMergeScopeRef+resolution class ceiling`, major 폭/spacing은 named layer policy가 소유한다.
2. 생산 함수 내부 `os.getenv` 호출을 금지하는 architecture test를 추가한다.
3. 앱 시작점이 env 숫자를 한 번 파싱해 config를 만들고 fingerprint를 journal에 남긴다.
4. 무효 env는 자동 무시가 아니라 startup validation 실패다.

### L3. VPVR histogram

1. RED: candle volume 총합과 histogram 총합의 오차 한계.
2. high-low overlap 비율 분배, doji 단일 bin, NaN/음수/역전 candle 거부.
3. tick-aware price range와 bucket 경계 결정.
4. 동일 입력의 결정론과 candle 순서 검증.
5. 입력 품질이 degraded면 결과도 degraded로 전파한다.

### L4. node와 profile shape facts

1. POC와 contiguous value area 산출.
2. 평활본은 peak 탐지에만 쓰고 raw histogram에서 가격/volume을 snap한다.
3. HVN 사이 valley만 LVN으로 생성한다.
4. entropy, skew, peak count, valley depth, resolution stability를 raw meta로 저장한다.
5. `D/P/b/bimodal`은 설명 라벨이며 매매 verdict가 아님을 타입명과 테스트로 고정한다.

### L5. 보조 candidate producers

1. confirmed swing: 좌우 확인 봉이 닫힌 이후 `confirmed_at`부터 노출.
2. session: UTC/KST 혼합 금지, exchange event time 기준으로 전일/전주 경계를 명시.
3. round: symbol tick/price scale 기반 `CONTEXT_COORDINATE_SET`; candidate/merge/major 입력 금지.
4. AVWAP: verifier-closed anchor universe와 PIT stage DAG를 가진 `DYNAMIC_OVERLAY_FACT`; horizontal merge 금지.
5. naked POC: epoch/profile/lifecycle revision을 분리한 `SPECIAL_LEVEL_FACT`; implicit StructuralLevel 승격 금지.
6. projected liquidation/density는 D02-05 승인에 따라 02 target catalog에 등록하지 않는다.
7. fib와 trendline은 이 층 기본 producer에서 제외한다.

### L6. merge와 major selection

1. D02-06 승인 계약은 [`CODEX_DESIGN.md` §58~69](CODEX_DESIGN.md)에 둔다. 구현·cutover 증거는 아직 별도다.
2. exact producer child/result/candidate universe와 read boundary를 `MergeInputManifest`로 먼저 봉인한다.
3. tick-domain full bands와 default-deny capability matrix로 각 frozen `CanonicalMergeScopeRef` 내부 전체 graph의
   inclusion-maximal valid clusters를 계산한다. overlapping maximal clusters는 greedy winner 대신 typed ambiguity다.
4. input 전 고정한 base-catalog `CanonicalMergeScopeRef+merge-resolution class`에서
   `tau_merge=max(tick, fee floor, class width)`를 쓰며 candidate-set max resolution, named major-layer policy,
   mark·side·consumer/latest ATR은 canonical membership에서 금지한다.
5. representative는 family-balanced weighted-median set, band는 member hull, uncertainty는 measurement/dispersion/resolution/tick
   component의 비감소 max다.
6. candidate clustering과 prior-lineage matching을 분리해 many→1/1→many identity contract를 보존한다.
7. base catalog와 named major projection을 분리한다. major는 policy별 capability×horizon stratum, full-band spacing, diversity cap,
   deterministic layer-global selection을 쓰며 equal semantic optimum은 ambiguity다.
8. projection 탈락은 structure tombstone/disappearance가 아니며 current relation/nearest/payoff는 D02-07 이후 consumer view다.

### L7. query API

```python
# current transitional API
build_level_book(snapshot, config) -> LevelBook
nearest_support(book, price, *, kinds=None, min_timeframe=None) -> Level | None
nearest_resistance(book, price, *, kinds=None, min_timeframe=None) -> Level | None
levels_between(book, price_a, price_b, *, include_nodes=False) -> tuple[Level, ...]
invalidation_candidates(book, side, entry_band) -> tuple[Level, ...]

# target surface (D02-01~07 approved; implementation/cutover pending)
assemble_level_book(input, manifest) -> AppendPublicationRequest
project_relation(content, reference_mark_ref) -> LevelRelationView
query_levels(content, query_spec) -> LevelQueryResult
```

- target query는 새 레벨을 계산하지 않고 exact rational geometry와 committed result/hit refs를 반환한다.
- ID는 canonical serialization 정렬만 소유하고 economic tie winner가 아니다.
- 하위 층은 raw Level ID가 아니라 durable query result ref와 actual-used hit/structure revision ref를 journal에 저장한다.

### L6a. 구조 좌표 query 중앙화 + 04 geometry 경계 (04 소비 계약) [3-part 검토 2026-07-30 교정]

> 현재 사실: `levels_between`은 08 manage에서 live 소비하고, `invalidation_candidates`의 production 소비는
> inspected scope에서 찾지 못했다. 04에는 LevelBook 소비가 있으나 typed query migration과 actual-used-anchor
> 검증은 미완이다. 02는 relation-neutral 좌표/query를 제공하고 실제 SL buffer·side·revalidation predicate는 04가 소유한다.

1. 02 RED: typed query가 LVN overlap, band outer edges, pinned relation을 손실 없이 반환하고 side/SL verdict를 만들지 않음.
   LVN 내부 후보 제외·side별 정렬·SL boundary 선택 테스트는 04 geometry primitive가 소유한다.
2. typed query가 LVN overlap·outer edge 등 **좌표 사실**을 반환하고, 회피/선택 정책은 04가 선언한다.
3. 02는 raw/effective endpoints와 exact relation만 반환한다. 별도 `band_outer_edge` one-off helper를 만들지 않고
   edge selector·side·buffer는 04 `StructuralGeometryDecision` derivation이 소유한다.
4. `levels_between` live consumer를 보존하며 04의 직접 partition traversal은 의미별로 typed query로 이전한다.

### L6b. uncertainty band 정밀화 (research §5.4 승격) [3-part]

- 현 VPVR는 `bin_size/2`, swing은 touch-span/2 (`book.py:58-67,107-120`)로 서로 다른 근사를 쓴다. target은 member
  measurement·between-member radius·resolution instability·tick quantization을 integer-tick component로 분리한다. current live
  소비는 weapon blueprint 등에서 `Level.uncertainty`를 읽으므로 cutover 전 consumer audit가 필요하다.
- RED: 동일 config 결정론 · tick geometry revision 간 `uncertainty_ticks×tick_price`/quantization price-width 보수성 ·
  동일 geometry의 multi-res 불안정 노드에서 증가.

### L6c. major selection 구체화 (기존 L6 — 미착수) [3-part]

- D02-06 approved recipe: scope-local bounded tick-domain maximal-cluster hypergraph · base-catalog CanonicalMergeScope+resolution class가 precommit한
  `tau_ticks=ceil(max(tick, fee floor, class width)/tick)` · exact-rational family-balanced weighted-median interval ·
  unit-separated uncertainty · base catalog와 named `MajorProfileLayerPolicyRef` canonical publication 분리.
- major spacing proposal=`max(policy-owned structural spacing floor, ceil(1.0×frozen ATR_price/tick_price))`; exact projection PIT/scale ref 없는
  latest/consumer ATR 사용 금지. feasible set과 exact set-objective를 bounded DP+brute-force parity로 검증한다.
- ⚠️ 현재 book이 전 TF HVN을 **미병합 flat list**로 방출 → 04가 원시 레벨 소비 중. L6 착지 시 좌표 변동(S2 latent) — 04 배선 전 완결 필수.

### L8. 통합과 replay

1. pinned D01 publication/CandleCoverage refs와 exact used-slice/FactReadTrace를 content provenance로 이어 붙인다.
2. core 6 fixture로 empty/degraded/normal profile을 재생한다.
3. cutoff N과 N+1 결과에서 과거 confirmed level version이 소급 변경되지 않는지 검사한다.
4. serialization round-trip과 hash stability를 검사한다.
5. producer/consumer catalog, runtime registration, output kind, generated callsite fixture의 양방향 closure를 검사한다.

### L8a. D02-08 code·store·atomic cutover target [DECIDED — 대표님 승인 2026-07-30]

- [`CODEX_DESIGN.md` §83~94](CODEX_DESIGN.md)는 `contracts/codec/assembly/publication/query` pure layer,
  dedicated `infra/level_publications.py`+`levels.sqlite3`, `app/level_pipeline.py` composition을 제안한다.
- store는 committed head와 pending transition을 분리한 PREPARED→VISIBLE→COMMITTED protocol, composite CAS,
  canonical corruption quarantine, reconciler/outbox를 소유한다.
- current cutover의 03/04/08 query durability는 shared COMMITTED result로 통일한다. cross-SQLite atomicity·shared+embedded 이중 authority는 금지한다.
- current embed route는 0이다. C6+ runtime activation은 D05/D06 owner 승인+구현, `infra/effect_store.py` 07 same-txn
  exact-ref persistence를 hard predecessor로 요구하며 그 전 03/04/08 partial activation은 0이다.
- vNext scenario/thesis/entry identity는 query digest·actual-used refs·geometry derivation·recipe version을 결박한다.
  ENTRY/ADD는 exact refs를 effect transaction에 함께 쓰지 못하면 effect 0이고, failure continuation은 승인된 exact allowlist만 허용한다.
- cutover는 foundation을 production-unreachable 상태로 검증한 뒤 generated inventory가 닫힌 한 composition에서 target-only로 전환한다.
  runtime dual-write/shadow/cohort/env fallback은 만들지 않는다.
- D01-06 retention/backup 계약을 상속하고, 40개 D02-09 hostile acceptance로 codec/store/head/CAS/crash/migration/archive/restore를 증명한다.
- 상태: D02-08 A1~A46 `DECIDED`; 구현·consumer cutover·D02-09 실행 증거는 미완.

### L9. D02-09 acceptance proof·fault-injection target [DECIDED — 대표님 승인 2026-07-30]

- [`CODEX_DESIGN.md` §95~105](CODEX_DESIGN.md)는 D01 proof artifact/verdict contract을 상속하고 runner→independent verifier를 분리한다.
- D02-08 acceptance 1~40을 sealed case-family/nodeid/min-cardinality map, static fixture/manifest, named
  semantic/engine/process fault class, requirement별 logical-root/ref-closure oracle에 일대일 배치한다.
- current target implementation은 0이므로 existing tests를 PASS로 승격하지 않는다. mock exception·object restart·empty census·
  runtime-generated golden·integrity-check-only를 false-green으로 금지한다.
- raw/latest/UI poison, file+symbol allowed/forbidden/total capability ledger+OS descendant deny, exact continuation action matrix,
  cohort/retention/BackupSet skew, fresh-process crash/reconcile proof를 필수로 한다.
- real IOERR VFS 또는 Python 3.9 SQLite result-code capability가 없으면 reason-coded `INCONCLUSIVE`이며
  runtime/dependency/VFS 변경은 별도 대표님 승인 gate다.
- 상태: D02-09 A1~A48 `DECIDED`; 구현·dependency 승인·40/40 executable proof·cutover 미완.

## 4. 기존 파일 수정·삭제·보완 계획

| 기존 파일/영역 | 조치 | 시점과 이유 |
|---|---|---|
| historical `trade/observe/analysis/volume_profile.py` | V2 purge 전 git history의 수식/테스트 참고만 허용; V3 소비 연결 금지 | L3~L4 이식은 현행 `levels/profile.py`에 이미 부분 착지 |
| historical `trade/levels/**` | V2 purge 완료. 필요한 알고리즘만 pre-`5dbc104` history에서 검증 후 이식 | 현재 삭제 대상 파일이 존재한다고 서술 금지 |
| 현행 V3 consumer의 로컬 S/R·직접 partition/fact traversal | generated consumer binding + durable query result/hit/native fact-or-structure revision refs로 치환 후 제거 | 03/04/08 integration |
| 레벨 관련 env | 숫자 config로만 중앙 파싱; 기능/방식 토글 제거 | L2와 최종 00 조립 |

삭제는 참조가 0이고 replay 비교가 통과한 뒤 한 번에 수행한다. env OFF로 legacy/V3를 전환하는 경로는 만들지 않는다.

## 5. 테스트 명령

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/structure
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/market_data tests/auto_trade/structure
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n "os\.getenv|except Exception.*pass" 00_auto_trade/src/auto_trade/structure
```

추가 property matrix:

- 무작위 유효 OHLCV에서 histogram volume 보존.
- 모든 Level의 finite/band/role 불변.
- 입력 prefix replay에서 lookahead 없음.
- candidate 순서를 섞어도 merged book 동일.
- same sealed input+recipe/config는 byte-stable이다. lineage-semantic input/source correction/config/recipe가 바뀌면 새 revision이
  가능하며, 단순 재실행·iteration order 차이는 version을 바꾸지 않는다.

## 6. 진행 체크리스트

- [x] 기존 생산자·소비자·테스트 inventory
- [x] research와 자산 처분 결정
- [x] L1 schema RED
- [x] L1 schema GREEN
- [ ] L2 config — base immutable config/fingerprint 구현, catalog-owned merge scope/class와 durable manifest/journal publication 미완
- [x] L3 profile histogram
- [ ] L4 node/shape (POC/HVN/LVN·entropy/skew/peak/valley facts 완료, multi-resolution pending)
- [x] L4a `NakedPocFact` UTC-daily profile epoch: 완결 24개 H1, stable profile ID/config fingerprint,
  POC bin band, post-close touch lifecycle, UNKNOWN/gap fail-close — 단 "prefix replay N/N+1" 명칭 테스트는
  identity-stability 테스트로 대체 구현됨(`test_naked_poc.py`, 2026-08-01 실물감사 정정)
- [ ] L5 producer adapters
- [ ] L6 merge/major (L6c 구체화 — scope-local merge ceiling과 named-layer band/spacing ceiling 포함)
- [x] L7 current query inventory — `levels_between`은 `manage/barrier_facts.py`에서 live 소비;
  `invalidation_candidates`는 inspected production scope에서 소비를 찾지 못함.
- [ ] L7 target query/consumer handoff — D02-07 §70~82 A1~A42 **대표님 승인 완료**. semantic input/execution envelope,
  exact rational point/band/path interval algebra, assessed-scope-only absence, quarantine dominance, no-ID tie,
  durable tagged result+actual-used native ref와 03→04→05→06→07→08→09 handoff 계약 확정. 구현·cutover 미완
- [ ] L6a 구조 좌표 query 중앙화 + 04 geometry 경계 (direct traversal 분류·typed query migration)
- [ ] L6b uncertainty band 정밀화
- [ ] VPVR `LevelEvidence.touch_count/age_bars` 미충전; swing은 현재 두 필드를 채움 — L5 이후 producer별 계약 확인
- [ ] L8 observe integration/replay (frame/quality wiring 완료, replay/property pending)
- [ ] L8a canonical store/atomic cutover — D02-08 §83~94 A1~A46 **대표님 승인 완료**; code/store/consumer migration 미구현
- [x] L9 acceptance proof/fault injection 설계 — D02-09 §95~105 A1~A48 `DECIDED`; target proof harness·40/40 evidence 구현은 별도 OPEN
- [x] 04 LevelBook 소비 배선 존재 — 단 actual-used-anchor contract와 direct partition traversal 분류·query migration 미완
- [x] live/runtime legacy import·callsite 0 확인 및 제거 (historical docs/git reference는 명시 라벨 아래 보존)
  ✅실물감사 2026-08-01: `grep 'from trade\.|import trade\.|bot_app'` over `00_auto_trade/src` = 0건 (V2 purge `5dbc104`)
