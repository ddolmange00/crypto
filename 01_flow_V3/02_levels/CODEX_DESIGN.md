---
type: design
status: active
updated: 2026-07-30
component: 02_levels
tags: [crypto, flow_v3, codex_design, levels, structural_price_authority]
authority: approved design decisions plus owner-approval proposals; implementation authority is Goal.md and plan.md after same-change fold
---

# Codex System Design — 02_levels

> 상위 공통 계약: [`../CODEX_SYSTEM_DESIGN.md`](../CODEX_SYSTEM_DESIGN.md) D00-12  
> 선행 입력 계약: [`../01_observe/CODEX_DESIGN.md`](../01_observe/CODEX_DESIGN.md) D01-01~09  
> 현행 layer 문서: [`Goal.md`](Goal.md) · [`plan.md`](plan.md) · [`research.md`](research.md)

## 1. 토론 진행 상태

| ID | 안건 | 상태 |
|---|---|---|
| D02-01 | 02의 정의·현행 자산·Structural Price Authority | DECIDED — 대표님 승인 2026-07-30; A18/A21 제외 |
| D02-02 | 입력 authority·Fact/Producer/Consumer catalog | DECIDED — 대표님 승인 2026-07-30; A26/A34 제외 |
| D02-03 | 시간·PIT·provenance·publication identity | DECIDED — 대표님 승인 2026-07-30 |
| D02-04 | Level identity·구조 role·reference-relative view | DECIDED — 대표님 승인 2026-07-30 |
| D02-05 | VPVR·swing·session·AVWAP 등 producer 계약 | DECIDED — 대표님 승인 2026-07-30 |
| D02-06 | candidate merge·major selection·uncertainty | DECIDED — 대표님 승인 2026-07-30 |
| D02-07 | query·consumer·geometry boundary | DECIDED — 대표님 승인 2026-07-30 |
| D02-08 | code·store·atomic cutover와 완료 시 end-to-end 작동 방식 | DECIDED — 대표님 승인 2026-07-30 |
| D02-09 | acceptance proof·fault injection·결정표 | DECIDED — 대표님 승인 2026-07-30 |

## 2. D02-01의 질문

02를 단순히 “지지·저항을 계산하는 폴더”라고 정의하면 부족하다. 같은 가격대가 현재 mark 아래에서는 support,
위에서는 resistance가 되고, 동일 구조를 03·04·08이 서로 다른 시점과 목적으로 읽는다. D02-01은 다음을 먼저
고정한다.

1. 변하지 않는 **구조 좌표 사실**과 기준가격에 따라 변하는 **관계 view** 중 무엇이 권위인가.
2. 02가 생산할 evidence와 03의 방향 해석, 04의 entry/SL/TP geometry 결정 경계는 어디인가.
3. 이미 구현된 VPVR·swing·naked POC·query를 무엇을 보존하고 무엇을 재설계하는가.
4. 동일 입력 재생과 consumer별 PIT pin을 증명하려면 어떤 identity가 필요한가.
5. 정상적으로 구조가 없는 상태와 데이터가 부족하거나 실패한 상태를 어떻게 구분하는가.

## 3. 상위 권위가 이미 고정한 02의 경계

D00-12A는 02의 입력을 pinned 01 snapshot + `LevelConfig`, 출력을 immutable `LevelBook`으로 두고, 허용 mutation을
결정론적 level evidence/projection으로 제한한다 (`../CODEX_SYSTEM_DESIGN.md:2164`). 같은 계약은 collector 호출,
방향 verdict, 진입·SL·TP·scenario 결정을 금지하며 cutoff-bounded provenance, same-input byte stability,
volume/property conservation, prefix invariance, stable Level identity를 acceptance로 요구한다.

D01 target은 consumer가 latest view를 임의 재조회하지 않고 consumer별 `AnalysisSnapshot`과 publication ref를 pin한
뒤 파생 계산하도록 요구한다 (`../01_observe/CODEX_DESIGN.md:1254-1322`). 따라서 D02는 D01의 관측 권위를
재계산하거나 watermark를 새로 발명하지 않는다.

```text
01 Point-in-Time Market Fact Authority
  → pinned LevelsAnalysisInput
  → 02 Structural Price Coordinate Authority
  → immutable LevelBookPublication
  → 03 interpretation / 04 geometry / 08 current-position evidence
```

## 4. 현재 구현 — 존재하는 자산

현재 02는 greenfield가 아니다.

| 자산 | 현재 사실 | D02 disposition |
|---|---|---|
| immutable schema | `LevelProvenance`, `LevelEvidence`, frozen `Level`, frozen `LevelBook`; geometry·finite score·role partition·duplicate ID·watermark 검사 (`models.py:55-210`) | **KEEP + identity/publication 확장** |
| config | validated immutable `LevelConfig`와 canonical JSON fingerprint (`config.py:12-101`) | **KEEP** |
| VPVR | closed candle range-overlap histogram, volume conservation, POC/HVN/LVN·shape facts (`profile.py:30-357`) | **KEEP + typed profile publication** |
| swing | confirmed pivot, distinct-bar touch, bounded cluster, confirmed-at no-lookahead (`swing.py:148-315`) | **KEEP** |
| naked POC | UTC daily complete-session identity, touch/UNKNOWN/EXPIRED lifecycle (`naked_poc.py:38-235`) | **KEEP + common producer contract** |
| book builder | snapshot health 확인 후 timeframe별 VPVR+swing+naked POC를 조립 (`book.py:152-296`) | **KEEP seam, REPLACE input/output contract** |
| pure query | nearest support/resistance, between, invalidation candidates (`query.py:169-234`) | **KEEP mechanics, formalize view/query contract** |
| scan wiring | scan이 snapshot으로 book을 만들고 같은 객체를 03/04에 전달 (`app/scan.py:777-835`) | **KEEP current path, migrate to pinned publication** |
| scenario identity gate | opinion/book/snapshot symbol·frame 일치와 VALID quality 검사 (`scenario/materializer.py:294-338`) | **KEEP + analysis/publication identity 확장** |
| manage wiring | current snapshot에서 같은 builder/config로 book 재생성 (`app/manage_execution.py:3939-3947`) | **REPLACE latest/rebuild ambiguity with consumer pin** |

현행 levels 테스트 전체는 2026-07-30 D02-01 세션에서 exit 0이었다. 이는 위 자산의 현재 회귀 상태를
증명하지만 D00-12 target completion을 증명하지는 않는다.

## 5. 현재 구현 — 확인된 미완성·드리프트

### 5.1 D01 publication identity를 아직 받지 않는다

`build_level_book(snapshot, config)`는 `SymbolSnapshot`을 직접 받고 (`book.py:152`), `LevelBook`은
`frame_id/watermark/config_fingerprint`까지만 가진다 (`models.py:134-155`). `analysis_id`, selected publication refs,
requirement/procedure/recipe/code digest, content digest, dependency closure, `available_at`은 없다.

현행 scan에서는 같은 객체를 downstream에 전달하므로 단일 tick 내 identity는 부분적으로 보존된다. 그러나 08
manage는 latest registry를 읽고 별도로 book을 재생성한다. 같은 코드/config라는 사실만으로 “이 consumer가 pin한
동일 publication에서 나온 book”을 증명할 수는 없다.

### 5.2 구조 identity와 positional role이 한 객체에 결합돼 있다

현행 `Level.id`는 `symbol|timeframe|kind|price` hash다 (`book.py:36-39`). 같은 node는 mark가 통과해도 ID는 같지만,
builder가 매 frame mark 아래를 SUPPORT, 위를 RESISTANCE로 다시 배치한다 (`book.py:223-245`). 이 positional role은
long/short verdict가 아니며 유용하다. 문제는 **구조 자체의 정체성**과 **현재 기준가격에서의 관계**가 한 `role`
필드에 합쳐져 있다는 점이다.

그 결과 다음 질문을 분리해 답하기 어렵다.

- 같은 구조가 reclaim 전후 동일한 구조인가.
- role flip은 구조 revision인가, query view 변화인가.
- 과거 opinion의 anchor ID를 현재 book에서 어떤 version으로 복원하는가.
- support/resistance partition이 바뀌어도 과거 decision replay가 같은가.

### 5.3 profile evidence 일부가 LevelBook에서 소실된다

`VolumeProfile`은 profile shape·entropy·skew·peak/valley 정보를 계산하지만, current builder는 POC/HVN/LVN과 일부
metadata만 Level로 옮긴다 (`profile.py:30-59`, `book.py:235-268`). 따라서 03이 profile 의미를 사용하려면 02의
typed fact가 아니라 별도 재계산이나 metadata 해석으로 흐를 위험이 있다.

### 5.4 candidate merge·major selection이 없다

current book은 timeframe별 HVN·swing을 flat list로 append하고 가격순 정렬한다 (`book.py:170-272`). 공통
`LevelCandidate`, cross-source/timeframe merge, bounded major selection module은 inspected current scope에서 찾지 못했다.
`LevelKind`에는 SESSION/ROUND/AVWAP/PROJECTED_LIQUIDATION이 선언돼 있지만 runtime producer는 VPVR_HVN·SWING과
VPVR_POC/LVN으로 제한된다 (`models.py:38-46`, `tests/auto_trade/levels/test_architecture.py:121-171`).

### 5.5 consumer migration은 “미배선”이 아니라 “부분 배선”이다

03/04/08에는 production LevelBook 소비가 존재하고, `levels_between`도 manage에서 사용된다
(`manage/barrier_facts.py:497-505`). 반면 여러 blueprint가 `supports/resistances`를 직접 순회해 geometry 후보를
선택한다. 이 자체가 모두 잘못은 아니다. 04가 entry/target geometry를 결정하는 것은 정상 권한이다. 다만
공통 coordinate relation·kind/timeframe/uncertainty filtering까지 소비부마다 재구현하면 02 query SSOT가 깨진다.

따라서 기존 `plan.md`의 “`levels_between` 소비 0”, “04 실제 소비 배선 pending” 문구는 현재 사실과 맞지 않는다.
정확한 gap은 **typed query/authority migration, actual-used-anchor 검증, latest/rebuild 제거**다.

### 5.6 정상 무구조와 실패가 완전히 typed되지 않았다

현재 `VALID/DEGRADED/UNUSABLE`, string `errors`, `structure_abstained_timeframes`는 중요한 기반이다
(`models.py:134-210`). 그러나 다음 상태를 machine-decidable typed disposition으로 완전히 분리하지 않는다.

- `VALID_EMPTY`: 충분히 관측했지만 구조가 없음.
- `ABSTAINED_UNJUDGED`: window/resolution이 구조 질문에 답할 수 없음.
- `DEPENDENCY_DEGRADED`: 일부 required/optional producer 실패.
- `UNUSABLE`: PIT/integrity/core input 위반.

빈 tuple 하나가 위 네 상태를 대신하면 “전방 clear”와 “판단하지 못함”이 다시 섞인다.

### 5.7 candle window continuity와 role projection 시각이 증거에 없다

current closed-candle 검증은 미래 봉·순서를 막지만 각 timeframe의 cadence gap, 마지막 봉 freshness, aligned window
coverage를 LevelBook publication으로 보존하지 않는다 (`observe/models.py:224-232`, `levels/profile.py:316-356`).
따라서 snapshot의 field health가 정상이어도 02가 실제 사용한 특정 candle window가 stale/gapped일 수 있다.

또한 current builder는 mark value로 support/resistance를 나누지만 (`book.py:223-245`), VPVR provenance에는 그
reference mark의 value/source/event time이 없다 (`book.py:51-56`). `watermark`보다 늦지만 capture 시점에는 합법적으로
알려진 mark를 사용한 경우 실제 lookahead는 아니더라도 “watermark만으로 재생 가능한 결과”처럼 세탁된다.

### 5.8 birth anchor의 current structural validity 재검증 경로가 없다

Scenario는 birth frame의 geometry를 보존하지만 current watcher 입력에는 LevelBook이 없고, 신규 위험을 arm하기 전
referenced structure version이 current VALID book에 남아 있는지 확인하지 않는다 (`entry/watcher.py:86-128`,
`176-245`). rolling profile에서 구조가 소멸·revision 변경·relation flip된 상태를 구분할 identity가 없기 때문에
과거 좌표가 그대로 EntryIntent로 이어질 수 있다.

## 6. D02-01 결정 — 02의 정의

> **02_levels는 pinned point-in-time observation에서 재현 가능한 구조 가격 좌표·증거·관계 질의를 생산하는
> `Structural Price Coordinate Authority`다.**

02는 “이 가격에서 사라/팔아라”를 말하지 않는다. 다음을 권위 있게 말한다.

- 어떤 구조가 어느 price band에 존재하는가.
- 어떤 관측 publication·recipe·config로 그 구조를 만들었는가.
- 구조의 uncertainty와 raw evidence는 무엇인가.
- 특정 pinned reference price에서 구조가 below/overlap/above 중 어디에 있는가.
- query 조건을 충족하는 구조 후보 집합은 무엇인가.
- 구조가 없었는지, 질문 자체가 판정 불가능했는지, producer가 실패했는지.

## 7. 권위·금지 책임

| 02가 소유 | 02가 소유하지 않음 |
|---|---|
| profile/candidate/level coordinate 계산 | raw market fetch·source retry·latest registry read |
| structural identity·revision·content digest | long/short 방향 verdict |
| provenance·quality·coverage·absence disposition | 전략별 breakout/reclaim/fade 해석 |
| deterministic merge·dedup·major selection | Scenario/Leg/EntryIntent 생성 |
| reference-relative coordinate relation | 실제 entry·SL·TP·invalidation 선택과 buffer policy |
| pure query와 query evidence | sizing·leverage·risk approval |
| derived publication append/projection 요청 | claim·fill·protection·broker/order/account mutation |
| replay recipe와 canonical serialization | runtime capability·kill·worker lifecycle 결정 |

02 내부에 collector/client/transport, scenario/risk/execute/manage service, env mode toggle을 import하지 않는다.
03·04·08이 만든 micro pattern/pivot evidence는 각 layer 소유로 허용하지만 major `Level`로 재발행하거나
`LevelBookPublication`을 대체할 수 없다.

## 8. target I/O contract

```text
StructuralAssemblyInput
  analysis_id / symbol
  frame_id / capture_generation / knowledge_cutoff
  selected ObservationPublication refs + dependency closure digest
  pinned SymbolSnapshot ref
  verifier-owned producer requirement manifest
  selected D01 CandleCoverage refs + deterministic used-slice manifests
  level_config_id / recipe_id / code_digest

LevelBookContent
  level_book_id / content_digest
  analysis_id / frame_id / generation / symbol
  knowledge_cutoff
  config / recipe / code / dependency digests
  structural_levels / profile_layers / special facts
  coverage + typed dispositions + failure refs

AppendPublicationRequest  # 02 output
  content: LevelBookContent
  expected_level_book_id / expected_content_digest
  computation_started_at / computation_completed_at

PublicationCommitReceipt  # 10_infra/store transaction output
  publication_id / store_revision
  level_book_id / content_digest
  durable_append_committed_at / available_at

RelationProjectionInput
  level_book publication/content ref
  reference-mark publication ref

LevelRelationView
  book/content + reference-mark identity
  structure relations + query readiness
```

`LevelBookContent`는 결정적인 canonical payload이고 02는 content 자체와 expected ID/digest를 담은
`AppendPublicationRequest`까지만 생성한다.
`10_infra`의 store transaction이 append와 동시에 store-stamped immutable `PublicationCommitReceipt`를 원자적으로
생성·저장하며, transaction 안에서 canonical serialization과 digest를 재계산해 expected 값과 같을 때만 content와
receipt를 함께 append한다. `publication_id/store_revision/durable_append_committed_at/available_at`은 store가 소유한다. 02가 commit 시각을
예측하거나 receipt를 사후 수정할 수 없다. `level_book_id/content_digest`에는 structural payload, pinned dependency refs, config/recipe/code digest만
포함하고 실행시각과 store revision은 포함하지 않는다. append-only publication의 identity는
commit receipt의 `publication_id + level_book_id + content_digest`이며 latest projection은 편의 view일 뿐 과거 decision의 권위가
아니다. 동일 `StructuralAssemblyInput + config + recipe + code`는 canonical **content** byte와 digest가 같아야 한다.

02는 D01이 소유한 cadence/gap/freshness truth를 재판정하거나 대체 `WindowManifest`를 만들지 않는다. 선택한 D01
`CandleCoverage` refs/digests 위에 producer recipe가 실제 사용할 범위를 표현하는 deterministic used-slice manifest만
추가한다. verifier가 recipe에서 expected slice set을 재계산하고 실제 candle-read trace를 기록해
`expected == submitted == consumed`를 양방향으로 증명한다. `VALID_*` publication은 D01 coverage가 usable하고 이
equality가 성립한 뒤에만 허용한다.

`knowledge_cutoff`는 event-time 경계가 아니라 **evidence availability cutoff**다. 각 source의 `event_time`과 원
publication frame/generation은 별도 보존한다. derived `available_at`은
`max(exact transitive input available_at, computation_completed_at, durable_append_committed_at)`보다 빠를 수 없다.
계산 시작시각은 readiness 근거가 아니며 완료와 durable append 사이 fault는 commit receipt 부재로 남고 publication
성공으로 간주하지 않는다.

현재 `build_level_book(SymbolSnapshot, LevelConfig) -> LevelBook`은 이 target으로 가는 transitional pure seam으로
분류한다. target implementation 전까지 operational이라는 사실은 유지하되 최종 계약이라고 과장하지 않는다.

## 9. 구조 identity와 positional relation

### 9.1 비교안

| 안 | 설명 | 판정 |
|---|---|---|
| A. current positional role 고정 | Level에 SUPPORT/RESISTANCE/NODE를 저장하고 mark마다 재분류 | current-compatible이나 identity와 view가 결합 |
| B. structural role 영구 고정 | 최초 role을 구조 identity에 고정 | reclaim 뒤 관계를 거짓으로 만들 수 있어 reject |
| C. structural identity + pinned relation view | Level은 구조 lineage/version, query가 reference 기준 BELOW/OVERLAPS/ABOVE와 support/resistance-compatible view 생성 | **권고** |

### 9.2 권고 계약

```text
StructuralLevel
  structure_id          # lineage identity
  structure_revision    # content/provenance 변경
  band / kind / uncertainty / evidence / provenance

LevelRelationView
  structure_id / structure_revision
  reference_price / reference_observation_ref
  analysis_id / frame_id / generation / symbol
  reference publication_id / content_digest / quality
  reference event_time / available_at / relation
  relation = BELOW | OVERLAPS | ABOVE
```

`support`는 `BELOW`, `resistance`는 `ABOVE`의 호환 view일 수 있지만 구조 identity의 일부가 아니다. current
`book.supports/resistances`는 target cutover 동안 **동일 structural collection에서 파생되는 read-only compatibility
view**로만 허용한다. 별도 저장·별도 계산 SSOT는 만들지 않는다.

role flip은 새 구조 탄생이 아니다. band/evidence/provenance가 바뀌면 revision이 바뀌고, relation만 바뀌면 pinned
view가 바뀐다. 과거 decision은 당시 `level_book_id + content_digest + structure_id + revision + relation-view ref`를
보존한다. relation reference는 같은 symbol·analysis·generation의 selected dependency closure member여야 하고
finite·VALID이며 event/available time이 cutoff를 넘지 않아야 한다.

LevelBook root `analysis_id/frame_id`는 pinned analysis input과 정확히 일치한다. 개별 provenance는 root frame으로
덮어쓰지 않고 원 source publication의 frame/generation을 보존하되, **AnalysisSnapshot dependency closure member이고
digest가 일치함**을 verifier가 확인한다. producer config/recipe fingerprint는 book manifest와 일치해야 한다.

각 producer family는 verifier-owned lineage-key recipe와 canonical structural content recipe를 가진다. verifier가
submitted `structure_id/revision`을 재계산하며 content 변경은 monotonic revision 증가, ID 재사용 금지, 소멸은
tombstone으로 닫는다. 매 계산마다 새 ID를 mint하거나 다른 lineage에 기존 ID/revision을 재사용하는 것은 invalid다.

## 10. producer와 consumer 경계

### 10.1 producer disposition

| producer family | current | D02-01 disposition |
|---|---|---|
| VPVR POC/HVN/LVN | operational | keep; volume/profile facts authority |
| confirmed swing | operational | keep; confirmed-at PIT invariant |
| UTC daily naked POC | operational special fact | keep; common publication identity에 편입 |
| session/round/AVWAP/projected liquidation | enum/docs only in inspected scope | future D02-05; 구현됐다고 주장 금지 |
| trendline/FVG/pattern micro anchor | downstream evidence | 02 major horizontal level로 흡수 금지 |

새 producer는 producer manifest, input requirement, PIT rule, output kind, merge eligibility, failure disposition,
consumer closure test 없이 runtime catalog에 들어갈 수 없다.

02의 base structural catalog는 producer-independent이고 consumer ID·side·strategy가 바뀌어도 불변이다. 02가
소유하는 major는 전역 단일 목록이 아니라 **명명된 `ProfileLayer`별 canonical projection**이다. consumer-specific
style/payoff relevance 순위와 최종 geometry 선택은 typed query/04가 소유하며 base catalog를 다시 쓰지 않는다.

### 10.2 consumer disposition

| consumer | 허용 | 금지 |
|---|---|---|
| 03_strategy | 구조 evidence 해석, anchor hint 산출 | major coordinate 재계산·Level publish |
| 04_scenario | entry/SL/TP/invalidation geometry 최종 선택 | raw candle로 major S/R 재발명 |
| 05_entry | 04가 Scenario에 고정한 anchor revalidation predicate를 fresh pinned relation/revision facts로 평가 | LevelBook 재계산·target 재선택·relation flip 일률 veto |
| 06_risk | claim-bound proof의 identity/currentness를 재검증 | 구조 의미 재해석·level strength로 risk 우회 승인 |
| 07_execute | claim-bound geometry ref 보존 | LevelBook 해석·재산출 |
| 08_manage | pinned current-position AnalysisSnapshot의 book/query 소비 | latest snapshot 자체 조회·과거 book 대체 |
| 09_learn | immutable publication과 decision refs로 attribution | latest book을 과거 truth로 사용 |
| UI/report | projection 표시 | authority mutation·trade command 생성 |

## 11. quality·absence 기본 의미

| disposition | 의미 | downstream 기본 |
|---|---|---|
| `VALID_NONEMPTY` | assessed scope의 required coverage 충족, 구조 존재 | typed query 허용 |
| `VALID_EMPTY` | assessed scope의 required coverage 충족, 구조 없음 | “없음”을 사실로 소비; 가짜 level 금지 |
| `ABSTAINED_UNJUDGED` | 명시된 producer/window scope가 질문을 판정 못함 | clear runway로 해석 금지 |
| `DEGRADED` | 명시된 scope의 optional/일부 producer failure 또는 불완전 coverage | raw 상태 직접 해석 금지 |
| `UNUSABLE` | core input·PIT·integrity 위반 | 모든 structural decision fail-closed |

string error만 남기지 않고 scope key를 가진 `ProducerResultDisposition`과 `WindowDisposition`, source/result/coverage/
retry class를 publication에 포함한다. book aggregate는 `requirement_manifest_digest`와 aggregate readiness를 가지며,
각 typed query는 exact dependency set과 assessed scope를 결박한 `READY_NONEMPTY | ASSESSED_EMPTY | UNJUDGED |
DEGRADED | UNUSABLE` 결과를 낸다. consumer가 raw global `DEGRADED`를 임의 해석할 수 없고 optional producer 실패가
무조건 전체 book 실패로 전파되지 않는다. 02는 failure fact를 발행하지만 runtime capability를 직접 바꾸지 않는다.

다음 05→06 proof 흐름은 **D02가 요구하는 cross-layer handoff proposal**이며 D00의 현재 05/06 I/O를 이 문서만으로
변경하지 않는다. D05/D06 설계에서 상위 I/O에 fold되기 전까지 OPEN이다.

04는 선택한 구조와 함께 **scenario-specific anchor revalidation predicate**를 Scenario에 고정한다. breakout/reclaim은
relation flip 자체가 정상 조건일 수 있으므로 이를 전역 veto로 만들지 않는다. 05는 fresh pinned analysis에서 나온
relation/revision facts로 이 선언된 predicate만 평가한다. 06의 `RiskAnalysisInput`은 claim 직전 validation proof를
받아 구조 의미를 재해석하지 않고 exact identity/currentness만 재검증한다. proof에는 book ID/content digest,
structure ID/revision, relation-view ref, analysis/cutoff, predicate/result digest를 포함하고 06 claim transaction이 exact
equality와 currentness를 재검증한다. initial·ADD·reverse 등 모든 risk-increase family에 동일하다. 어느 gate도 latest
read/rebuild를 하지 않는다. 02는 fact/query만 제공하고 predicate/거부 정책·상태 전이는 04/05/06이 각자 소유한다.

canonical `LevelBookContent` identity는 downstream `consumer_id`와 무관하다. 동일 analysis/config/producer manifest는
03·04·08이 pin할 수 있는 동일 book publication을 만든다. consumer 차이는 book을 재발행하는 대신 typed query와
requirement view에만 존재한다. 의도적으로 다른 producer scope가 필요하면 별도 `book_scope_id +
producer_manifest_digest`로 식별하며 하나의 공통 SSOT라고 부르지 않는다.

## 12. D02-01 acceptance obligations

D02-09가 executable proof로 닫아야 할 최소 의무를 지금 등록한다.

1. levels package와 descendants의 collector/transport/latest registry/scenario/risk/execute/manage/order/account
   import·dynamic import·callable/capability handle·DNS/socket/connect/exec/account/order mutation 0. 입력/config/
   producer manifest의 capability handle 0, 출력은 typed append-only publication request만 허용하며 OS-level effect
   ledger의 allowed/forbidden/total accounting을 강제한다.
2. same pinned input/config/recipe/code에서 canonical LevelBook **content** bytes·content digest 동일; envelope의
   publication/store/time identity는 content identity와 분리.
3. 모든 selected dependency와 transitive provenance의 `available_at <= knowledge_cutoff`.
4. selected D01 CandleCoverage refs 위 expected used-slice set, materialized/accessible used-slice manifests의 양방향
   equality와 bar identity closure; stale/gapped/누락/extra-accessible window가 VALID로 승격되는 case 0.
5. `available_at >= max(exact transitive input available_at, computation_completed_at,
   durable_append_committed_at)`이며 completion→append fault injection은 publication 성공으로 세탁되지 않음.
6. closed candle·confirmed swing 외 미래 publication 0; prefix N book을 N+1 계산이 소급 변경하지 않음.
7. histogram input volume과 allocated volume 보존, finite geometry, LVN node-only, duplicate structural identity 0.
8. root analysis/frame은 pinned input과 같고 모든 provenance는 dependency closure member+digest match이며 원 source
   frame/generation은 보존; config/recipe는 book manifest와 일치.
9. mark가 band를 통과할 때 structure identity/revision은 불변이고 relation view만 변경.
10. verifier-owned lineage recipe가 structure ID를 재계산하고 content 변경은 monotonic revision, ID reuse 0,
    tombstone closure; price-only ID collision/drift 0.
11. producer/window/query scope별 valid-empty, abstained, degraded, unusable을 fixture가 독립 판정하고 exact query
    dependency가 `READY|ABSTAIN|UNUSABLE` 의미를 결정.
12. producer catalog kind와 runtime output kind, consumer declared kind의 양방향 closure.
13. 03/04/08 consumer가 pinned `level_book_id`를 사용하고 latest/rebuild로 대체하지 않음.
14. 04가 실제 사용한 entry/stop/target Level ref가 declared anchor contract와 일치.
15. 04의 scenario-specific anchor revalidation predicate, 05 trigger 평가, 06 claim identity/currentness proof가
    book/content/structure/relation/analysis/cutoff에 exact-bind되고 모든 risk-increase family에서 TOCTOU를 거부;
    relation flip 단독 universal veto 0.
16. consumer의 major-level 재도출과 02의 long/short·SL/TP·risk/effect authority 0.
17. serialization round-trip·projection rebuild·CODEC/STATE/SEMANTIC replay grade를 구분.

## 13. D02-01 결정표

| ID | 결정 | 상태 |
|---|---|---|
| D02-01A1 | 02를 `Structural Price Coordinate Authority`로 정의 | DECIDED |
| D02-01A2 | D01 pinned AnalysisSnapshot/publication refs와 immutable config/recipe만 입력 authority로 사용 | DECIDED |
| D02-01A3 | current SymbolSnapshot builder는 transitional pure seam이며 target completion으로 과장 금지 | DECIDED |
| D02-01A4 | 출력은 deterministic `LevelBookContent` + append request + store-stamped commit receipt | DECIDED |
| D02-01A5 | structural identity/revision과 reference-relative relation view를 분리 | DECIDED |
| D02-01A6 | support/resistance는 BELOW/ABOVE 호환 view이며 long/short verdict가 아님 | DECIDED |
| D02-01A7 | 02는 coordinate/evidence/merge/query를 소유하고 실제 entry·SL·TP·scenario 선택은 04가 소유 | DECIDED |
| D02-01A8 | VPVR·swing·naked POC current assets를 보존하고 common publication/PIT 계약으로 확장 | DECIDED |
| D02-01A9 | enum만 존재하는 session/round/AVWAP/projected-liquidation을 구현 완료로 간주하지 않음 | DECIDED |
| D02-01A10 | valid-empty·abstained·degraded·unusable typed disposition을 분리 | DECIDED |
| D02-01A11 | consumer micro evidence는 허용하되 major LevelBook 재발행·대체 금지 | DECIDED |
| D02-01A12 | latest registry read·consumer별 unpinned rebuild를 target authority에서 제거 | DECIDED |
| D02-01A13 | 동일 입력 byte stability·PIT·prefix·conservation·identity·catalog closure를 acceptance로 고정 | DECIDED |
| D02-01A14 | 설계 승인과 current implementation/Phase 완료를 분리 | DECIDED |
| D02-01A15 | D01 CandleCoverage refs + deterministic used-slice manifest로 stale/gapped VALID 승격 금지 | DECIDED |
| D02-01A16 | input cutoff와 derived computed/available time, reference-mark relation provenance를 분리 | DECIDED |
| D02-01A17 | logical structure ID/content revision을 분리하고 root analysis/frame + source dependency/config/recipe binding 강제 | DECIDED |
| D02-01A18 | 04가 anchor revalidation predicate를 소유하고 05는 평가, 06은 claim identity/currentness만 재검증 | OPEN — D05/D06 CROSS-LAYER FOLD REQUIRED |
| D02-01A19 | deterministic content/request와 store-stamped immutable commit receipt identity를 분리 | DECIDED |
| D02-01A20 | knowledge cutoff는 availability boundary이며 provenance는 root frame 덮어쓰기 대신 dependency-closure membership을 강제 | DECIDED |
| D02-01A21 | 05 trigger proof와 06 claim proof의 pinned input·판정·실패 소유권을 분리하고 exact-bind | OPEN — D05/D06 CROSS-LAYER FOLD REQUIRED |
| D02-01A22 | disposition은 producer/window/query scope를 가지며 consumer requirement manifest로 aggregate | DECIDED |
| D02-01A23 | base structural catalog와 named ProfileLayer major projection은 02, consumer-specific relevance·최종 선택은 typed query/04가 소유 | DECIDED |
| D02-01A24 | 승인 시 Goal/plan의 target schema·I/O·SL boundary·quality/replay/completion을 같은 결정으로 fold | DECIDED |
| D02-01A25 | callable/dynamic/stdlib egress까지 포함한 capability-zero와 effect-ledger accounting을 acceptance로 고정 | DECIDED |
| D02-01A26 | expected/materialized/accessible window set equality와 computation-complete→durable-append availability를 강제 | DECIDED — D02-02 review precision amendment |
| D02-01A27 | canonical book identity는 consumer-independent이며 consumer 차이는 typed query/requirement view로만 표현 | DECIDED |

D02-01 승인은 02의 정의와 권한 경계를 확정할 뿐이다. A18/A21은 요구사항으로 등록되지만 D05/D06과 D00 I/O에
동일 계약으로 fold되기 전까지 승인·확정되지 않는다. D02-02~09, current implementation migration, consumer cutover,
acceptance evidence, Phase 완료를 의미하지 않는다.

## 14. D02-02 질문 — 누가 무엇을 입력하고, 만들고, 읽는가

D02-01이 02의 정체성과 경계를 고정했다면 D02-02는 그 경계를 실행 가능한 catalog로 바꾼다.

1. 02가 D01에서 받을 수 있는 최소 typed fact와 받으면 안 되는 capability는 무엇인가.
2. producer가 “등록됨”, “실행됨”, “정상적으로 비어 있음”, “실패함”을 어떻게 구분하는가.
3. VPVR·swing·naked POC와 future producer가 어떤 공통 결과 계약을 따르는가.
4. assembler와 producer, relation projector, query의 권한을 어떻게 분리하는가.
5. consumer별 필요가 common LevelBook 생산을 바꾸지 않으면서도 각 query의 readiness를 어떻게 결정하는가.
6. catalog와 runtime의 누락·과잉·미실행을 어떤 양방향 closure로 잡는가.

## 15. D02-02 current-tree 사실

### 15.1 현재 입력과 조립

현재 `build_level_book(snapshot, config)`는 전체 `SymbolSnapshot`과 `LevelConfig`를 받는다 (`book.py:152`). snapshot은
fields·candles·health·market conditions·trend/bar-flow facts를 모두 가진 큰 객체다 (`observe/models.py:436-460`). 그러나
현재 02가 직접 사용하는 것은 mark, data health, timeframe별 candles, frame/capture/watermark/symbol뿐이다
(`book.py:152-175`, `273-295`). 이는 operational seam이지만 최소권한 input contract는 아니다.

current snapshot은 candle에 `validate_closed_candles`만 적용해 watermark와 open-time 단조성은 검사하지만
cadence gap·duration·alignment 검사는 별도 함수이며 자동 호출하지 않는다 (`observe/models.py:224-256`, `496-498`).
따라서 current `SymbolSnapshot` candle 존재만으로 cadence-complete coverage를 주장할 수 없다.

current VPVR node 변환은 positional role뿐 아니라 band lower bound에도 mark를 사용한다
(`book.py:42-65`, 특히 `:63`). 즉 mark만 바뀌어도 current structural geometry가 바뀔 수 있다. target mark-independent
content로 이동할 때 이 clamp를 producer-owned positive-domain/tick invariant로 대체하고 mark 변화 불변 fixture로
cutover를 증명해야 한다.

현재 assembler가 loop 안에서 VPVR와 swing을 호출하고 (`book.py:175-268`), loop 뒤 H1 candle로 naked POC를 만든다
(`book.py:273-280`). producer registry나 manifest는 없으며 assembler가 각 producer와 output kind를 하드코딩한다.

### 15.2 현재 producer·fact 상태

| family | 현재 입력 | 현재 산출 | 판정 |
|---|---|---|---|
| `vpvr_profile` | timeframe candle tuple, watermark, `LevelConfig` | `VolumeProfile`, POC/HVN/LVN·shape·histogram (`profile.py:14-59`, `299-357`) | **COMPUTATION OPERATIONAL; typed profile publication PARTIAL** |
| `confirmed_swing` | timeframe candle tuple, watermark, config | `SwingLevelFacts` (`swing.py:250-315`) → SWING Level (`book.py:216-234`) | **OPERATIONAL** |
| `utc_daily_naked_poc` | H1 candles, symbol/frame/watermark/config | `NakedPocFact` lifecycle (`naked_poc.py:135-235`) | **OPERATIONAL SPECIAL FACT** |
| `session` | 없음 | enum/docs only in inspected levels scope | **NOT IMPLEMENTED IN INSPECTED SCOPE** |
| `round` | 없음 | enum/docs only in inspected levels scope | **NOT IMPLEMENTED IN INSPECTED SCOPE** |
| `avwap` | 없음 | enum/docs only in inspected levels scope | **NOT IMPLEMENTED IN INSPECTED SCOPE** |
| `projected_liquidation` | 02 producer 없음 | levels enum only; risk layer의 liquidation 계산과 혼동 금지 | **NOT IMPLEMENTED AS 02 PRODUCER** |
| `liquidation_density` evidence | producer 입력 없음 | `LevelEvidence` schema field만 존재 (`models.py:75-97`) | **SCHEMA-ONLY; producer not found in inspected levels scope** |

`LevelKind` enum은 생산 증거가 아니다. current source lock은 `book.py`가 이름 짓는 kind와 선언 집합의 equality를
검사하지만, 별도 모듈이 완성된 `Level`을 반환하는 경우를 놓친다고 테스트 자체가 명시한다
(`tests/auto_trade/levels/test_architecture.py:158-163`). runtime 검사는 emitted kind가 선언 surface의 **부분집합**인지
확인하는 수준이므로 required producer가 누락·disabled·미실행이어도 빈 산출로 통과할 수 있다.

### 15.3 현재 consumer 상태

| consumer surface | 현재 소비 | 판정 |
|---|---|---|
| 03 detector/weapon | `DetectionContext`가 snapshot+LevelBook frame/symbol을 묶고, detector가 quality와 direct partitions를 읽음 (`strategy/detector.py:20-41`, `strategy/primitives.py:57-70`) | **OPERATIONAL, DIRECT READ 다수** |
| 04 materializer/blueprint | identity·quality·kind presence 검사 후 blueprint에 whole book 전달 (`scenario/materializer.py:294-372`) | **OPERATIONAL, actual-used-anchor closure 미완** |
| 08 manage | nearest/between query와 evidence/payoff/barrier 소비; app이 latest snapshot으로 book 재조립 (`manage/evidence.py:342-430`, `manage/barrier_facts.py:247-267`, `461-541`, `app/manage_execution.py:1145`, `3939-3947`) | **OPERATIONAL, target pin 미완** |
| scan/UI projection | supports/resistances/nodes를 제한 개수 summary로 직렬화 (`app/scan.py:231-266`) | **OPERATIONAL LOSSY PROJECTION; non-authority not machine-enforced** |
| 05/06 direct LevelBook | inspected production call-site scope에서 직접 소비를 찾지 못함; resolved geometry는 간접 소비 | **DIRECT NOT FOUND; INDIRECT OPERATIONAL, identity handoff missing** |
| 07 execute | claim/geometry를 effect로 전달하며 LevelBook을 해석하지 않음 | **INDIRECT AUDIT REF TARGET** |
| 09 learn | direct query는 없고 scan/risk/manage의 lossy refs로 attribution | **INDIRECT/LOSSY, immutable structure attribution missing** |

현재 architecture test는 nearest query 호출부와 13개 weapon TP kind admission을 정적 목록으로 잠근다
(`tests/auto_trade/levels/test_architecture.py:38-97`, `141-155`, `218-230`). 이는 중요한 drift guard지만 consumer가
실제로 어느 publication/query result를 사용했는지와 output ref를 보존했는지는 증명하지 않는다.

strategy boot closure는 current producer catalog가 아니라 모든 `LevelKind` enum을 available set으로 사용한다
(`strategy/manifest.py:22-24`, `235-239`). 따라서 아직 생산되지 않는 SESSION/ROUND/AVWAP도 선언 만족 근거가 될 수
있는 enum-fiction gap이 있다.

05와 06은 direct LevelBook consumer는 아니지만 04가 풀어놓은 numeric geometry의 **간접 consumer**다.
`watch_leg`는 Scenario/Leg/current snapshot을 받고 (`entry/watcher.py:86-97`), risk engine은 intent의 entry band,
invalidation boundary, target을 읽는다 (`risk/engine.py:188-223`, `242-264`). 이 경로에서는 현재 LevelBook publication과
structure revision identity가 보존되지 않는다. 09도 direct query는 없지만 scan/risk/manage의 lossy refs를 통한 간접
attribution consumer다. “직접 import 없음”을 “영향 없음”으로 해석하지 않는다.

## 16. target input authority

### 16.1 structural assembly와 relation projection 입력 분리

```text
StructuralAssemblyInput
  analysis_ref
    analysis_id / frame_id / capture_generation / symbol / knowledge_cutoff
  snapshot_ref
    observation publication_id / content_digest / dependency_closure_digest
  candle_coverage_refs[]
    timeframe / D01 CandleCoverage publication ref + digest
  assembly_manifest
    book_scope_id / catalog_digest / required_producer_ids / optional_producer_ids
  config_bundle
    level_config_id + digest / assembly_recipe_id + digest / code_digest

RelationProjectionInput
  analysis_ref / level_book publication_id + content_digest
  reference_mark_ref
    field publication ref + materialized canonical fact + expected content_digest
  relation_recipe_id / code_digest
```

입력 객체에는 collector/client/store/query service, callback/callable, file descriptor, socket/session, mutable registry,
env reader를 넣지 않는다. 모든 ref는 selected D01 dependency closure의 member이고 symbol·analysis·generation이 root와
맞아야 한다. 02는 ref를 이용해 latest를 재조회하지 않고 orchestrator가 materialize한 immutable content만 받는다.
verifier는 각 ref의 materialized canonical bytes를 다시 serialize/hash해 expected digest와 비교하고, fact 내부
symbol/event_time/available_at/quality가 ref index와 exact match할 때만 사용한다. ref 문자열과 별도 value/time 필드를
느슨하게 조합하는 입력은 허용하지 않는다.

입력·출력 value는 `None|bool|int|finite float|str|enum|timezone-aware datetime|immutable tuple|정렬된 string-key
mapping|승인된 frozen fact dataclass`의 recursive allowlist만 허용하고 deep canonicalization한다. `Observed[object]`나
`Level.metadata: Mapping[str, object]`를 그대로 신뢰하지 않는다. callable, module/class, file/socket/client/session,
iterator/generator, mutable container, custom serialization hook은 어느 깊이에서도 거부한다.

두 입력은 orchestrator가 한 분석 묶음으로 전달할 수 있지만 canonical serialization과 digest가 분리된다.
`reference_mark_ref`는 relation projection용이다. structural producer는 mark를 입력으로 받아 structure 자체를
바꾸지 않는다. mark 부재·invalid는 structural catalog 계산 자체를 지우는 것이 아니라 relation query를
`UNUSABLE`로 만든다. current builder가 mark 부재 시 empty unusable book을 반환하는 동작 (`book.py:152-168`)은 target에서
structural content와 relation readiness를 분리하도록 교정한다.

### 16.2 최소권한 `ProducerInputSlice`

assembler는 producer에 whole snapshot을 넘기지 않고 catalog 선언에서 정확히 materialize한 slice만 넘긴다.

```text
ProducerInputSlice
  producer_id / producer_version
  analysis_ref / symbol / knowledge_cutoff
  selected_fact_refs[]
  candle_slices[]
    timeframe / immutable bars / D01 coverage ref / used-slice manifest
  producer_config_ref / recipe_ref / code_digest
```

producer가 선언하지 않은 field/timeframe을 읽는 것은 wiring defect다. verifier-required/materialized/accessible input
set은 exact equality여야 하고 extra access도 missing input과 같이 거부한다. D01이 소유한 cadence·gap·freshness 판정을 02가 재작성하지
않고, 02는 선택한 slice가 producer recipe의 길이·시간범위를 충족하는지만 판정한다.

실행 가능한 권한 불변식은 CPU field access를 추측하는 `actually-read`가 아니라 staged `FactAccessManifest`다.

```text
FactAccessManifest
  declared_allowed_refs        # static maximum, catalog-owned
  dependency_readiness_refs    # verifier-recomputed coverage/metadata set
  dependency_readiness         # READY | ABSTAIN | UNUSABLE + typed reason
  verifier_required_refs       # spec+scope+recipe+dependency branch에서 재계산
  execution_expected_refs      # runner precommit; verifier_required와 exact equality
  materialized_refs / accessible_refs
```

runner는 1단계에서 candle payload 없이 coverage/metadata만으로 **dependency readiness**만 고정한다. refs는 catalog
readiness recipe에서 verifier가 재계산한 set과 같아야 한다. dependency READY일 때만 2단계 exact slice를 materialize하며
`verifier_required == execution_expected == materialized == accessible`을 강제한다. dependency ABSTAIN/UNUSABLE 경로에는
candle payload를 전달하지 않고 fake read도 요구하지 않는다. reference mark는 relation projector의 access manifest에,
candles/coverage는 각 producer manifest에 들어간다. D01 frame fingerprint 밖에 있는 derived block을 향후 입력으로
허용할 때는 frame ID로 대체하지 않고 개별 publication ref/content digest를 요구한다.

candle payload가 materialize된 뒤 runner/verifier가 canonical candles + config/recipe로 별도
`StructuralWindowDisposition(STRUCTURE_READY|STRUCTURE_ABSTAINED|STRUCTURE_UNUSABLE, reason)`을 산출한다. sub-fee-range처럼
가격 extrema가 필요한 abstain은 이 2단계에서만 판정한다. 이 fact는 같은 scope의 VPVR/swing이 공유하며 scope lineage에
결박된다. dependency abstain과 structural abstain의 reason code를 합치지 않는다. structural abstain이면 runner가 해당
selected producer scope마다 typed `ABSTAINED_UNJUDGED` result를 만들고 producer algorithm payload는 호출하지 않는다.

## 17. catalog와 fact taxonomy

### 17.1 `LevelProducerSpec`

```text
LevelProducerSpec
  producer_id / producer_version / status=ACTIVE|PLANNED|RETIRED
  allowed_output_families = non-empty canonical tuple of
    PROFILE_LAYER | LEVEL_CANDIDATE | SPECIAL_FACT
  required_input_fact_types / required_timeframes / used-slice recipe
  producer_config_schema_id / recipe_id / code_digest
  allowed_output_types / allowed_level_kinds / positional_role=FORBIDDEN
  max_cardinality_by_scope / merge_eligibility / profile_layer_ids
  absence_semantics
  failure_scope
```

runtime catalog는 정적·불변이며 import-time discovery, entry-point plugin, env 토글, callback registration으로 producer를
늘리거나 줄이지 않는다. `PLANNED` enum/문서는 active producer set에 들어가지 않는다. `RETIRED` producer의 과거
publication은 replay 가능하지만 새 assembly에는 실행되지 않는다.

required/optional 분류의 권위는 verifier가 읽는 versioned `LevelAssemblyManifest`다. producer·consumer·runtime caller는
이를 낮추거나 override할 수 없다. catalog에는 있는데 manifest 분류가 없거나, manifest에는 있는데 catalog에 없는
producer는 unknown-default-deny로 assembly를 거부한다. 분류 변경은 새 manifest version/book scope이며 과거 scope를
사후 변경하지 않는다.

### 17.2 `LevelAssemblyManifest`

```text
LevelAssemblyManifest
  book_scope_id
  producer_catalog_digest
  required_producer_ids
  optional_producer_ids
  profile_layer_recipes
  merge_recipe_id / major_projection_recipe_id
  level_config_bundle_digest / code_digest
```

`required_producer_ids`와 `optional_producer_ids`는 각각 unique·canonical-order이고 intersection은 empty다. 두 집합의
union은 해당 `book_scope_id`가 선택한 ACTIVE producer set과 정확히 같아야 한다.

required/optional은 consumer가 tick마다 고르는 값이 아니라 canonical `book_scope_id`의 versioned assembly 계약이다.
동일 analysis와 manifest는 모든 consumer가 공유하는 같은 LevelBook content를 만든다. consumer가 원하는 query 때문에
producer를 빼거나 추가하면 별도 book scope이며 기존 SSOT와 같은 book이라고 부를 수 없다.

### 17.3 producer output

```text
ProducerPayload  # producer가 반환; self-identity/digest 없음
  scope_payloads[]

ProducerExecutionScope
  producer_id / producer_version
  scope_key = timeframe + window/used-slice identity
  # naked POC는 H1 + UTC session-policy scope

ProducerResult  # catalog runner/verifier가 stamp
  producer_id / producer_version / execution_id
  input_access_manifest_digest / config_digest / recipe_digest / code_digest
  scope_results[]
    execution_scope: ProducerExecutionScope
    disposition
      PRODUCED_NONEMPTY | ASSESSED_EMPTY | ABSTAINED_UNJUDGED |
      DEPENDENCY_DEGRADED | FAILED_UNUSABLE
    profile_layer_facts[] / level_candidates[] / special_facts[] / failure_facts[]
  aggregate_digest
```

- `ProfileLayerFact`: histogram/value-area/shape/resolution 같은 window 구조 fact.
- `LevelCandidate`: producer가 본 coordinate/evidence/provenance. 아직 global structural identity나 positional role이 아님.
- `SpecialLevelFact`: naked POC lifecycle처럼 merge하지 않아도 되는 named structural fact.
- `StructuralLevel`: assembler만 candidate merge/identity recipe를 거쳐 발행.
- `LevelRelationView`: structural content와 pinned reference mark를 pure projection해 발행.
- `LevelQueryResult`: book/query/reference/dependency/result disposition을 결박한 consumer-facing fact.

producer는 `StructuralLevel`, `LevelBookContent`, commit receipt를 직접 발행할 수 없다. assembler만 catalog-closed
`ProducerResult`를 모아 structural content를 만들고, store만 commit receipt를 만든다.
producer는 identity/digest를 self-report하지 않고 value-only `ProducerPayload`만 반환한다. catalog runner/verifier가
실제 실행 context에서 producer/version/execution/input/config/recipe/code digest를 stamp하고 payload를 검증해
`ProducerResult`를 만든다.

각 candidate는 runner가 부여한 producer/result/input trace identity, declared kind/cardinality scope, merge eligibility를 담은
envelope 안에서만 제출된다. assembler는 raw `Level` 객체나 partition append를 받지 않으며 unknown/over-cardinality/
out-of-scope candidate를 fail-closed한다.
candidate에는 SUPPORT/RESISTANCE 같은 positional role이 없다. kind·coordinate·evidence·provenance만 가지며 relation은
mark-bound projector가 별도 산출한다.
producer-level 단일 상태로 timeframe/session별 결과를 덮지 않는다. manifest가 요구한 execution scope set과
`ProducerResult.scope_results.execution_scope` set도 exact equality여야 한다.

expected/registered/executed/result equality의 비교 키는 producer ID가 아니라 `ProducerExecutionScope`다. current
scope seed는 VPVR=manifest가 admit한 모든 candle timeframe/window, swing=그중 H1 이상, naked POC=H1 UTC-session
policy다. target recipe 변경 전 임의로 scope를 축소하지 않는다.

## 18. D02-02 producer catalog

| producer_id | status | output family | required input | allowed output | requiredness proposal |
|---|---|---|---|---|---|
| `vpvr.range_overlap.v1` | ACTIVE | profile + candidate | declared candle layers + D01 coverage | profile facts, VPVR_POC/HVN/LVN candidates | REQUIRED for base scope |
| `swing.confirmed_cluster.v1` | ACTIVE | candidate | declared structural candle layers + coverage | SWING candidates or scoped abstention | REQUIRED execution; empty allowed |
| `naked_poc.utc_daily.v1` | ACTIVE | special fact | H1 coverage with complete UTC sessions | `NakedPocFact` lifecycle | OPTIONAL enhancing fact; failure scoped |
| `session.reference.v1` | PLANNED | candidate/special | D02-05 contract required | SESSION | non-executable until D02-05 |
| `round.scale.v1` | PLANNED | candidate | D02-05 contract required | ROUND | non-executable until D02-05 |
| `avwap.anchor.v1` | PLANNED | candidate | D02-05 contract required | AVWAP | non-executable until D02-05 |
| `projected_liquidation.v1` | PLANNED | output family requires D02-05 decision | D02-05 contract required | PROJECTED_LIQUIDATION | non-executable until D02-05 |

“required execution; empty allowed”는 producer가 매 assembly에서 실행 결과를 내야 하지만 시장에 구조가 없으면
`ASSESSED_EMPTY/ABSTAINED_UNJUDGED`가 정상이라는 뜻이다. optional producer도 catalog에 선택됐다면 실행 또는 typed
failure result가 반드시 있어야 하며 조용히 사라질 수 없다.

profile·swing이 같은 timeframe의 구조 가능 여부를 각자 다르게 판정하지 않는다. dependency readiness 뒤 materialize된
canonical candle payload로 공통 `StructuralWindowDisposition`을 runner/verifier가 만들고 각 producer는 그 판정을
소비한다. current code의 profile abstain을 loop SSOT로 삼아 swing을
뒤에 배치한 방어 (`book.py:195-216`)를 typed contract로 승격한다.

## 19. D02-02 consumer catalog

### 19.1 `LevelConsumerSpec`

```text
LevelConsumerSpec
  consumer_family_id / callsite_id / callsite_version / layer / purpose
  accepted_book_scope_ids
  required_profile_layers / required_producer_results / accepted_level_kinds
  query_type / reference_fact_types / exact fields read
  readiness_policy_id
  output_reference_obligations
  direct_partition_access=FORBIDDEN_AFTER_CUTOVER
```

consumer spec은 book assembly를 바꾸지 않는다. 필요한 producer/kind/profile layer가 publication에 있었는지와 query가
판정 가능한지를 평가할 뿐이다. requirement를 충족하지 못하면 query result가 scoped
`UNJUDGED|DEGRADED|UNUSABLE`을 반환하며 consumer가 빈 tuple을 clear runway로 해석할 수 없다.
각 consumer는 모든 book/query disposition에 대한 `CONSUME|ABSTAIN|REJECT`를 total하게 선언한다. 누락 상태의 default는
거부다. source/AST에서 발견된 query, direct partition/special-fact field read, compatibility traversal은 spec과 exact
equality여야 하며 nearest 함수 호출 수만 세는 검사로 대체할 수 없다.
catalog row는 아래 family summary보다 더 세밀한 **callsite+purpose+query_type 단위**다. generated/registered wrapper가
callsite identity를 stamp하며 caller가 임의 문자열로 다른 callsite 권한을 선택할 수 없다. 서로 다른 detector/
blueprint의 허용 query를 `strategy.detect`나 `scenario.geometry` 하나의 합집합 권한으로 만들지 않는다.
어떤 consumer도 `ProducerPayload`, `ProducerResult`, raw `LevelCandidate`를 직접 받지 않는다. consumer surface는
assembler가 검증·병합한 StructuralLevel/ProfileLayer/SpecialLevelFact와 typed query/projection result뿐이다.

각 invocation은 runner-stamped trace를 남긴다.

```text
ConsumerQueryExecutionTrace
  callsite_id / version / purpose / invocation_id
  branch_precondition_digest
  precommitted_query_specs[]
  executed_query_result_refs[]
  typed_skipped[] = query_spec + SKIPPED|ABSTAINED + reason
  output_decision_ref? / trace_digest
```

`precommitted specs == executed specs ∪ typed-skipped specs`, 두 집합은 disjoint·unique다. conditional/no-output branch도
trace를 저장해 negative evidence를 보존한다. positive Scenario/Intent/manage decision은 trace digest를 반드시
참조하며 caller가 실행 뒤 expected set을 맞춰 쓰지 못한다.

### 19.2 target catalog family summary

| consumer_id | layer | 허용 query/fact | output ref 의무 | current migration |
|---|---|---|---|---|
| `strategy.detect` | 03 | structural relation/evidence/profile fact query | detection/opinion에 used query refs | whole book/direct partitions 제거 필요 |
| `scenario.geometry` | 04 | StructuralLevel/ProfileLayer projection 기반 anchor selection + actual-used-anchor resolve | Scenario에 exact book/query/structure refs | materializer presence-only gate 보완 필요 |
| `entry.anchor_validate` | 05 | D05 승인 후 scenario predicate용 fresh relation fact | EntryIntent proof ref | A18/A21 OPEN |
| `risk.claim_validate` | 06 | D06 승인 후 identity/currentness proof | claim proof ref | A18/A21 OPEN |
| `execute.audit` | 07 | 해석 없이 claim-bound geometry refs 보존 | effect journal ref | direct query 금지 |
| `manage.structure` | 08 | position-current pinned book/query | decision에 book/query refs | latest+rebuild 제거 필요 |
| `learn.attribution` | 09 | birth/current immutable refs와 outcome join | attribution dependency refs | latest substitution 금지 |
| `ui.level_projection` | UI | bounded display projection | authority=false/source refs/truncated+omitted manifest | 현재 summary를 non-authoritative로 명시 |

boot-time kind availability는 global ACTIVE catalog union이 아니다. 각 consumer가 `accepted_book_scope_id`별 manifest가
선택한 ACTIVE producer specs의 allowed output kinds로 anchor contract를 만족하는지 검사하고, accepted scope 중 하나도
만족하지 않으면 boot를 거부한다. runtime에서는 pinned publication의 해당 `ProducerResult` disposition과 query
readiness까지 만족해야 실제 available이다.

같은 layer 안에서도 목적이 다른 query는 별도 `query_type/readiness_policy_id`를 가진다. 예를 들어 08의 M3 bar가
장벽을 심판하는 query와 H1+ 구조 위치 anchor query는 같은 “nearest” 이름으로 readiness를 공유하지 않는다. 현재
정적 필터 표가 구분하는 filtered/unfiltered 차이 (`test_architecture.py:38-54`)를 typed consumer spec으로 승격한다.

### 19.3 quality totality matrix

각 callsite spec은 다음 key 전부를 versioned matrix row로 가진다.

```text
consumer callsite + query_type
  × book disposition
    VALID_NONEMPTY | VALID_EMPTY | ABSTAINED_UNJUDGED | DEGRADED | UNUSABLE
  × query disposition
    READY_NONEMPTY | ASSESSED_EMPTY | UNJUDGED | DEGRADED | UNUSABLE
  × every required ProducerResult scope disposition
  → CONSUME | CONSUME_EMPTY | ABSTAIN | REJECT
```

structural-decision 기본표는 다음과 같다. required producer failure가 있으면 book/query 표보다 더 엄격한 결과를
적용하고, 열거되지 않은 상태·조합은 `REJECT`다.
matrix lookup은 global aggregate label을 그대로 쓰지 않고 query의 `assessed_dependency_set`에 먼저 project한다.
query가 의존하지 않는 optional scope failure는 그 query를 degrade하지 않는다.

| book/query 상태 | decision consumer | UI display projection |
|---|---|---|
| `VALID_NONEMPTY + READY_NONEMPTY`, required scopes satisfied | `CONSUME` | `CONSUME` |
| `VALID_EMPTY + ASSESSED_EMPTY`, required scopes assessed | `CONSUME_EMPTY` | `CONSUME` |
| `ABSTAINED_UNJUDGED` 또는 query `UNJUDGED` | `ABSTAIN` | `CONSUME` + unjudged badge |
| book aggregate `DEGRADED`, query `READY_NONEMPTY`, query-required scopes satisfied | `CONSUME` | `CONSUME` + degraded badge |
| book aggregate `DEGRADED`, query `ASSESSED_EMPTY`, query-required scopes assessed | `CONSUME_EMPTY` | `CONSUME` + degraded badge |
| degraded/unjudged scope가 query assessed dependency set과 교차 | `ABSTAIN` | `CONSUME` + degraded badge |
| `UNUSABLE` 또는 required producer `FAILED_UNUSABLE` | `REJECT` | `CONSUME` + unusable badge |
| unknown/unlisted combination | `REJECT` | `REJECT` |

### 19.4 UI projection contract

```text
LevelProjectionManifest
  authority=false
  source publication_id / content_digest / query_result_ref
  projection_recipe_id / recipe_digest
  included_field_paths / stable sort + tie-break / per-partition limits
  omitted_count_by_partition / omitted_reason
  truncated
```

projection bytes와 manifest는 round-trip 가능해야 하지만 omitted fact를 authoritative structure로 복원할 수 있다는
뜻은 아니다. UI projection은 display-only type이며 decision/learning input schema에 들어갈 수 없다.

## 20. D02-02 closure와 acceptance registration

D02-09 실행 proof에 다음을 등록한다.

1. `catalog ACTIVE execution scopes selected by book scope == manifest classified scopes == registered scopes == expected
   execution scopes == ProducerResult scope keys`; missing·extra·duplicate·unknown 0.
2. required/optional arrays unique+canonical, disjoint, union=selected ACTIVE set. 모든 selected optional producer도 result를
   남기고 required execution scope set == scope result set; silent skip 0.
3. producer/relation projector별 staged access manifest에서 verifier-recomputed readiness/required refs와
   `execution_expected == materialized == accessible`; dependency-abstain branch payload 접근 0. payload materialization 뒤
   structural-window disposition과 dependency readiness reason 분리. canonical bytes verifier rehash와 ref metadata
   equality; undeclared capability access 0.
4. emitted output type/kind는 spec allowlist의 subset이고, catalog가 선언한 active output surface는 fixture matrix로
   양방향 도달 가능함을 증명; enum-only kind를 runtime-active로 세는 case 0.
5. required producer의 `FAILED_UNUSABLE`·missing result는 book unusable. `ASSESSED_EMPTY`는 valid empty,
   `ABSTAINED_UNJUDGED`는 clear로 해석하지 않음. optional failure는 declared dependency query에만 전파.
6. producer는 candidate/fact/result 외 출력 authority 0; assembler 외 StructuralLevel/LevelBook publish 0; store 외 receipt 0.
7. runner/verifier가 producer result와 모든 child fact의 producer/input/config/recipe/code/dependency digests를 실제
   execution context에서 stamp/recompute; producer self-attestation 0.
8. same analysis+assembly manifest에서 consumer ID·side·strategy 변경이 content digest를 바꾸는 case 0.
9. runtime consumer IDs와 `LevelConsumerSpec` IDs exact equality; source/AST의 query/direct traversal/special-fact field
   reads도 spec과 exact equality; unknown consumer/query/field read fail-closed.
10. query result가 book/content/reference/query/requirement digest와 assessed dependency set을 보존.
11. direct partition traversal은 declared migration ledger와 exact equality이고 cutover 후 0; 새 무선언 caller 0.
12. 04 Scenario의 모든 **LevelBook-derived** entry/stop/target 구조 refs가 used query result와 exact equality;
    owner-evidence-derived micro geometry는 typed source ref를 보존하고 fabricated LevelBook ref 0; presence-only 만족 0.
13. 08은 orchestrator가 pin한 current-position publication을 사용하고 registry latest/read/rebuild 0.
14. UI projection은 authority=false, truncation+omitted-field manifest, source publication/content digest를 보존하고
    decision/learning authority 재사용과 trade command 0.
15. 05/06/07/09 target consumer는 각 layer 승인 전 operational로 표기되는 case 0.
16. strategy boot available kind는 accepted book scope별 selected ACTIVE producer surface에서만 계산하고 enum-only/global
    unselected kind 만족 0; runtime은 pinned result disposition까지 확인.
17. 03 opinion→04 Scenario→05 Intent→06 claim→08/09 journal의 birth/current structure refs가 각 layer 승인된
    handoff만큼 보존되며, 아직 미승인 구간은 typed OPEN으로 남음.
18. runner-precommitted query specs = executed result refs + typed-skipped specs; no-output/abstain trace도 durable하며 positive
    decision은 trace digest를 참조. unrelated optional failure는 nondependent query 소비를 막지 않고 dependent query만 abstain.
19. identical structural input/config에서 valid reference mark만 변경해도 StructuralLevel geometry/content digest는 동일하고
    relation view digest/relations만 변경; current mark-derived lower clamp 잔존 0.

## 21. D02-02 결정표

| ID | 결정 | 상태 |
|---|---|---|
| D02-02A1 | structural assembly와 relation projection 입력을 분리하고 pinned D01 refs/content + immutable manifest로 제한 | DECIDED |
| D02-02A2 | whole `SymbolSnapshot` 전달은 transitional seam; target producer에는 최소 `ProducerInputSlice`만 전달 | DECIDED |
| D02-02A3 | reference mark는 relation projection 전용이며 structural producer identity를 바꾸지 않음 | DECIDED |
| D02-02A4 | mark invalid와 structural content failure를 분리해 relation query만 unusable 처리 | DECIDED |
| D02-02A5 | static `LevelProducerSpec`과 versioned `LevelAssemblyManifest`를 producer 실행 SSOT로 사용 | DECIDED |
| D02-02A6 | ACTIVE/PLANNED/RETIRED를 분리하고 enum/docs-only producer를 active로 세지 않음 | DECIDED |
| D02-02A7 | selected ACTIVE = classified = registered = expected = executed = result/disposition execution-scope set exact equality | DECIDED |
| D02-02A8 | producer output은 ProfileLayerFact/LevelCandidate/SpecialLevelFact/typed failure로 제한 | DECIDED |
| D02-02A9 | StructuralLevel/LevelBook은 assembler만, commit receipt는 store만 발행 | DECIDED |
| D02-02A10 | VPVR·swing은 base scope required execution, empty/abstain은 typed result로 허용 | DECIDED |
| D02-02A11 | naked POC는 optional enhancing special fact이며 선택 시 silent skip 금지 | DECIDED |
| D02-02A12 | session/round/AVWAP/projected-liquidation은 D02-05 전까지 PLANNED·non-executable | DECIDED |
| D02-02A13 | common payload-derived StructuralWindowDisposition이 동일 timeframe의 producer structural abstain을 통일 | DECIDED |
| D02-02A14 | consumer-independent canonical book과 consumer-specific typed query/requirement view를 유지 | DECIDED |
| D02-02A15 | 모든 runtime consumer는 versioned `LevelConsumerSpec`과 query readiness policy를 선언 | DECIDED |
| D02-02A16 | 03/04/08 direct partition/latest-rebuild는 migration ledger로 닫고 target cutover 후 금지 | DECIDED |
| D02-02A17 | 04는 presence가 아니라 actual-used-anchor와 query ref equality를 증명 | DECIDED |
| D02-02A18 | 05/06/07/09 target refs는 각 layer 승인 전 operational로 주장하지 않음 | DECIDED |
| D02-02A19 | UI projection은 truncated non-authoritative view이며 source identity를 보존 | DECIDED |
| D02-02A20 | catalog·runtime·fixtures·consumer callsites의 양방향 closure를 D02-09 acceptance로 고정 | DECIDED |
| D02-02A21 | required/optional은 verifier-owned manifest가 결정하고 unknown/unclassified producer는 default-deny | DECIDED |
| D02-02A22 | fact value는 recursive canonical allowlist로 제한하고 arbitrary object/metadata capability를 거부 | DECIDED |
| D02-02A23 | staged `FactAccessManifest`로 execution-expected/materialized/accessible input equality를 강제 | DECIDED |
| D02-02A24 | candidate는 producer-bound envelope로만 제출하고 raw Level/partition append를 금지 | DECIDED |
| D02-02A25 | strategy boot kind availability는 accepted book scope의 selected ACTIVE producer surface에서 계산 | DECIDED |
| D02-02A26 | 03→04→05→06→08/09 identity inheritance는 cross-layer fold 전까지 target obligation이며 operational 과장 금지 | OPEN — D03/D04/D05/D06/D08/D09 FOLD REQUIRED |
| D02-02A27 | consumer quality disposition은 total table이며 undeclared 상태/query/field read는 default reject | DECIDED |
| D02-02A28 | producer는 value-only payload만 반환하고 runner/verifier가 identity·digest를 stamp/recompute | DECIDED |
| D02-02A29 | structural candidate의 positional role을 금지하고 mark-bound relation projector만 BELOW/OVERLAPS/ABOVE를 산출 | DECIDED |
| D02-02A30 | producer execution closure는 producer ID가 아니라 timeframe/window/session `ProducerExecutionScope`로 판정 | DECIDED |
| D02-02A31 | 동일 structural input에서 reference mark 변경은 content/geometry 불변, relation view만 변경 | DECIDED |
| D02-02A32 | consumer authority는 generated callsite+purpose+query binding으로 분리하고 family 합집합 권한 금지 | DECIDED |
| D02-02A33 | UI projection은 deterministic truncation/omission manifest를 가진 display-only type | DECIDED |
| D02-02A34 | schema-only `liquidation_density`와 future projected-liquidation producer의 migrate/remove/use는 D02-05가 결정 | OPEN — D02-05 REQUIRED |
| D02-02A35 | consumer는 raw producer payload/result/candidate에 접근하지 않고 verified structural/query surface만 소비 | DECIDED |
| D02-02A36 | coverage-only dependency readiness와 payload-derived structural-window disposition을 분리 | DECIDED |
| D02-02A37 | runner-precommitted query execution trace를 no-output/abstain 포함 모든 consumer invocation에 보존 | DECIDED |
| D02-02A38 | aggregate degraded는 query dependency set에 project하고 unrelated optional failure의 전역 차단 금지 | DECIDED |

D02-02 승인은 catalog와 input/producer/consumer 경계를 확정할 뿐이다. producer adapter 구현, D01 publication cutover,
consumer query migration, future producer 채택, D02-03~09, Phase 완료를 의미하지 않는다.

## 22. D02-03 질문 — 언제 알았고, 무엇에서 왔으며, 어느 publication인가

D02-03은 D02-01의 PIT 원칙과 D02-02의 catalog를 실행 가능한 시간·계보·identity 계약으로 닫는다.

1. source event, 수신, 사용 가능, 분석 cutoff, 계산, append, consumer 사용 시각을 어떻게 분리하는가.
2. root AnalysisSnapshot 뒤에 계산된 derived LevelBook을 같은 root closure 안에서 언제 합법적으로 소비하는가.
3. provenance가 단순 문자열 묶음이 아니라 exact dependency DAG였음을 어떻게 증명하는가.
4. content identity, logical coordinate, publication delivery, store ordering, relation/query identity를 어떻게 분리하는가.
5. correction·retry·동시 assembler·crash가 과거 publication이나 latest projection을 오염시키지 않음을 어떻게 증명하는가.
6. CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay가 각각 무엇을 보장하고 무엇을 보장하지 않는가.

## 23. D02-03 current-tree 사실

### 23.1 작동 중인 시간·PIT 기반

| surface | current fact | 판정 |
|---|---|---|
| snapshot cutoff | `coherent_watermark`는 capture와 required field event time의 최솟값이고 candle은 timeframe별 수신 경계와 watermark까지 닫힌 봉만 남긴다 (`observe/builder.py:22-42`, `118-137`) | **OPERATIONAL** |
| book envelope | normal/empty book 모두 `as_of=snapshot.captured_at`, `watermark=snapshot.coherent_watermark`; schema는 aware clock과 `as_of >= watermark`를 강제 (`levels/book.py:135-149`, `283-295`; `levels/models.py:134-169`) | **OPERATIONAL TWO-CLOCK, PARTIAL TARGET** |
| VPVR PIT | closed-candle validator가 future close와 비단조 open을 거부하고 profile에 supplied watermark를 보존 (`observe/models.py:224-232`; `levels/profile.py:316-356`) | **OPERATIONAL, coverage는 PARTIAL** |
| swing PIT | pivot touch close와 우측 확인봉 close를 분리하고 newest confirmation을 book provenance에 보존 (`levels/swing.py:148-196`, `293-313`; `levels/book.py:77-105`) | **OPERATIONAL** |
| naked POC lifecycle | session open/close, formed, untouched-through, first-touch, source watermark를 분리하고 완결 UTC 24시간 epoch와 touch 범위를 검증 (`levels/naked_poc.py:37-116`, `151-233`) | **OPERATIONAL** |
| provenance guard | 일반 level은 aware `observed_at <= confirmed_at <= book.watermark`를 검사 (`levels/models.py:55-72`, `187-192`) | **PARTIAL** — 일반 provenance의 frame equality는 schema가 강제하지 않음 |
| config identity | 모든 config 필드의 canonical JSON SHA-256 fingerprint를 profile/book/naked POC envelope에 전달 (`levels/config.py:11-46`, `98-101`; `levels/book.py:135-143`, `283-288`; `levels/profile.py:341-356`; `levels/naked_poc.py:209-219`) | **OPERATIONAL ENVELOPE, PARTIAL PER-LEVEL** |

current input `SymbolSnapshot.fields`는 field-level `event_time/received_time/received_monotonic`을 가진다
(`observe/models.py:436-443`; `observe/quality.py:29-55`). 그러나 levels output/provenance가 이 source clock들을 generic하게
보존하지 않으며, `available_at`, computation/publication/commit clock, correction availability, dependency availability closure는
inspected output/persistence scope에서 찾지 못했다. 이 부재 판정 범위는 `00_auto_trade/src/auto_trade/levels/**`, 직접 입력
schema, scan/manage wiring, 관련 levels/app/infra 테스트다.

### 23.2 current identity·persistence의 정확한 한계

- 일반 `Level.id`는 `symbol|timeframe|kind|price:.12g`의 잘린 hash다 (`levels/book.py:36-39`). frame, band,
  evidence, provenance, config, recipe, revision을 포함하지 않으므로 **현행 locator이지 replay-grade structural identity가 아니다.**
- current `frame_id`는 symbol, captured/watermark, field value/source/event/receive/sequence/quality, closed OHLCV windows,
  condition revision의 canonical hash다 (`observe/builder.py:138-187`). derived trend/bar-flow와 per-bar flow는 preimage 밖이다
  (`observe/builder.py:175-182`). 따라서 **operational current-frame locator이나 complete dependency/content identity는 아니다.**
- naked POC `profile_id`는 symbol, UTC-daily session bounds, config fingerprint, allocation method의 hash다
  (`levels/naked_poc.py:183-187`). touch/timezone 안정성은 테스트됐지만 (`tests/auto_trade/levels/test_naked_poc.py:35-54`,
  `86-107`), source candle digest, POC band, frame/watermark, lifecycle revision이 없어 **epoch locator이며 correction-safe replay
  identity가 아니다.**
- `LevelBook`은 identity/time envelope로는 frame/config/as-of/watermark만 가진다 (`levels/models.py:134-210`). book/content/publication digest,
  schema/codec, dependency closure, generation, revision은 inspected current schema에 없다.
- scan은 한 in-memory book을 03/04에 전달하지만 (`app/scan.py:777-835`), durable observation row에는 제한된
  support/resistance/node 요약만 쓴다 (`app/scan.py:231-266`, `1210-1247`). 이 JSON은 full provenance, 모든 clock,
  band/evidence/config/naked POC를 복원하지 못하는 **lossy projection**이다.
- observation store는 `UNIQUE(symbol, observed_at)` + `INSERT OR IGNORE`이고 3일 retention이다
  (`infra/observation_snapshots.py:59-75`, `153-169`, `193-251`, `332-359`). 같은 좌표의 다른 content를 conflict로
  격리하는 LevelBook authority가 아니다.
- manage는 registry latest snapshot을 읽고 book을 다시 만든다 (`app/manage_execution.py:1145-1169`,
  `1331-1363`, `3939-3947`). 이는 current operational transitional seam이며 original book publication 소비 증거가 아니다.
- full LevelBook canonical codec/store/commit receipt/revision/conflict replay는 inspected
  `auto_trade/{levels,app,infra}` scope에서 찾지 못했다. target durable semantics를 operational이라고 주장하지 않는다.

### 23.3 current test 증명 범위

| proved current behavior | test evidence |
|---|---|
| VPVR future candle reject, deterministic profile/config/volume allocation | `tests/auto_trade/levels/test_profile.py:37-74`, `98-110` |
| swing confirmation no-lookahead, provenance order, unclosed reject, determinism | `test_swing_levels.py:190-220`, `404-420`, `475-483`, `518-522` |
| future provenance와 duplicate Level ID reject | `test_models.py:106-139` |
| naked POC epoch/touch/PIT/timezone/watermark lifecycle | `test_naked_poc.py:35-107`, `116-166` |
| registry latest replacement/future-stale guard와 manage HOLD | `tests/auto_trade/app/test_snapshot_registry.py:48-143`, `166-187`; `test_manage_execution.py:543-617` |
| observation summary row round-trip/noop와 scan write | `tests/auto_trade/infra/test_observation_snapshots.py:62-113`, `151-166`; `tests/auto_trade/app/test_scan_observation_snapshot.py:59-104` |

아직 증명되지 않은 target은 full LevelBook codec round-trip/content digest/revision/conflict replay, 일반 provenance frame
equality, corrected source가 같은 naked POC ID에 다른 content를 만드는 conflict, scan-built와 manage-consumed exact book
publication equality다.

## 24. 시간 ontology — 하나의 `as_of`로 합치지 않는다

### 24.1 고정 clock 집합

```text
Root source clock
  event_at                 # 시장/발행 주체에서 사실이 발생한 시각
  received_at              # transport가 받은 wall clock
  received_monotonic       # 동일 process 내 순서 보조; 재생 권위 아님
  available_at             # parse·normalize·integrity 검증 뒤 처음 합법적으로 사용 가능

Root capture/analysis clock
  capture_started_at
  frame_knowledge_cutoff
  frame_sealed_at
  root_analysis_decision_at
  root_knowledge_cutoff

Derived assembly stage clock
  stage_started_at
  computation_started_at
  computation_completed_at
  content_append_sequence  # PREPARED content의 durable order; 아직 consumer-visible 아님
  content_commit_observed_at # PREPARED commit 성공 뒤 처음 관측한 보수적 wall clock
  visibility_sequence      # VISIBLE 전환을 원자화; reader/outbox 비가시
  visibility_observed_at   # VISIBLE commit 성공 뒤 처음 관측한 보수적 wall clock
  availability_proof_sequence # COMMITTED 전환+availability proof의 durable 권위
  commit_ack_at            # availability-proof commit 성공 반환 뒤 operational observation; semantic identity 아님

Relation/query clock
  projection_started_at / projection_completed_at
  query_invoked_at / query_assessed_at
  consumer_stage_started_at / consumer_decision_at / consumer_knowledge_cutoff
```

`event_at`, `watermark`, `available_at`, `computed_at`, `append_sequence`, `consumer_decision_at`은 서로 대체하지 않는다.
특히 event time이 오래됐다는 이유로 늦게 도착한 fact를 과거 cutoff에 소급하지 않고, wall clock만으로 durable commit을
증명하지 않는다.

### 24.2 root cutoff와 derived-stage eligibility

아래 wall inequality는 동일 calibrated clock domain일 때만 허용한다.

```text
every root dependency.available_at <= root_knowledge_cutoff
frame_knowledge_cutoff <= root_knowledge_cutoff <= root_analysis_decision_at
root_analysis_decision_at <= stage_started_at <= computation_started_at
computation_started_at <= computation_completed_at <= content_commit_observed_at

derived_ready_at = max(
  max(transitive root dependency.available_at),
  computation_completed_at,
  content_commit_observed_at,
)
```

cross-process/source clock은 raw timestamp 대소로 causal order를 증명하지 않는다. 모든 clock-bearing envelope는
`clock_domain_id + calibration_ref + uncertainty_us`를 가지며 policy bound 밖이면 `CLOCK_UNCERTAIN`으로 abstain/unusable이다.
derived causal order는 root seal sequence → stage token → computation completion record → PREPARED content sequence → VISIBLE
sequence → availability-proof sequence로 증명한다.

PREPARED content 뒤 visibility transaction은 VISIBLE state + `visibility_sequence`만 원자화하고 reader/outbox에는 노출하지 않는다. 성공 반환 뒤
store가 `visibility_observed_at`을 찍고, availability-proof transaction이
`VISIBLE→COMMITTED + publication_available_at=visibility_observed_at + availability_proof_sequence`를 원자 기록한다.
consumer/replay eligibility는 다음을 **전부** 요구한다.

```text
publication_available_at <= consumer_knowledge_cutoff
availability_proof_sequence <= read_boundary.max_availability_proof_sequence
read_boundary.acquired_at <= consumer_knowledge_cutoff
read_boundary.acquired_at <= consumer_stage_started_at
committed_ref store/journal/sequence_epoch == read_boundary domain
```

따라서 나중에 취득한 boundary에 과거 cutoff를 붙일 수 없다. VISIBLE 뒤 proof 전 crash는 recovery 뒤 찍은 더 늦은
`visibility_observed_at`으로 finalize되어 과거로 소급되지 않는다. backend가 증명 가능한 commit timestamp/token을 제공할
때만 이를 추가 proof로 기록한다. `commit_ack_at`은 응답 관측값이지 semantic digest의 일부가 아니다.

root AnalysisSnapshot 생성 뒤 LevelBook 계산·commit이 끝나므로 derived publication을 root cutoff 이전에 사용 가능했다고
세탁할 수 없다. 동시에 계산 시간이 걸렸다는 이유로 새 시장 사실을 closure에 섞지도 않는다. 00은 다음
`DerivedAnalysisStageManifest`를 봉인한다.

```text
DerivedAnalysisStageManifest
  stage_id / stage_kind / consumer_id / analysis_id
  root_analysis_ref / root_knowledge_cutoff / root_dependency_closure_digest
  allowed_derived_type_ids / stage_started_at / consumer_knowledge_cutoff
  publication_read_boundary / manifest_digest
```

00은 boundary digest/token을 `stage_started_at` 전에 manifest에 봉인하고 그 뒤 교체하지 않는다. assembly boundary는
assembly stage start 전, relation boundary는 `projection_started_at` 전, query boundary는 `query_invoked_at` 전에 각각
freeze한다. operation 도중 더 최신 boundary를 얻어 중간 결과에 끼우는 것은 TOCTOU/lookahead다.

downstream consumer용 AnalysisSnapshot/typed input은 later `consumer_knowledge_cutoff`를 가질 수 있지만, 외부 source
closure는 root closure와 exact-equal이고 새 source ref는 0이어야 한다. derived publication은
`publication.available_at <= consumer_knowledge_cutoff`이고 exact root analysis/closure에 결박되며
`available_at <= consumer_stage_started_at`인 경우에만 선택한다. 이미 봉인된 root AnalysisSnapshot에 사후 삽입하거나
계산 중 도착한 latest market fact를 편입하면 invalid다.

## 25. immutable PIT read boundary

D02의 모든 assembly·lineage lookup·relation·query·replay는 D01의 결정된 read boundary를 계승한다
(`../01_observe/CODEX_DESIGN.md:2242-2262`).

```text
PublicationReadBoundary
  store_id / journal_id / sequence_epoch / acquired_at
  max_available_at
  max_content_append_sequence
  max_visibility_sequence
  max_availability_proof_sequence | immutable_journal_snapshot_token
  allowed_schema_versions / allowed_codec_versions
  correction_policy_version
  source_scope / subject_scope
  boundary_digest
```

각 sequence는 같은 `store_id/journal_id/sequence_epoch`의 동명 boundary와만 비교한다. cross-store/epoch integer를 직접
비교하지 않고 상위 sealed boundary manifest가 store별 token을 결박한다. `acquired_at`은 calibrated clock proof를 가지며
consumer cutoff 이후 취득한 boundary를 backdate하지 못한다.

한 operation은 하나의 read transaction 또는 immutable segment snapshot만 사용한다. dependency page 1과 page 2,
prior-lineage lookup과 current content build, relation mark와 book read가 서로 다른 head를 보지 않는다. `latest` projection은
UI/current convenience일 뿐 assembly, historical reconstruction, semantic replay, risk/learn attribution의 authority가 아니다.

## 26. provenance는 typed dependency DAG다

### 26.1 schema

```text
LevelProvenanceGraph
  root_analysis_ref / root_frame_ref / capture_generation
  read_boundary_digest / catalog_digest / assembly_manifest_digest
  nodes[] / edges[] / roots[] / graph_digest

ProvenanceNode = SourcePublicationNode | DerivedPublicationNode | ExecutionResultNode | ArtifactNode

SourcePublicationNode
  typed_ref = domain_tag + publication_type + schema_version + publication_id
  payload_digest / publication_digest
  logical_coordinate / subject / source_authority / source_revision
  source_frame_id / source_generation
  event_at / received_at / available_at / clock-domain proof

DerivedPublicationNode
  typed_ref / payload_digest / publication_digest
  dependency_graph_ref / computation_completed_at / available_at
  no fabricated source event/received clock

ExecutionResultNode
  typed_ref = EXECUTION_RESULT + producer_id/version + execution_scope + result_id
  producer execution scope / derived-stage token
  FactAccessManifest digest / StructuralWindowDisposition ref
  ProducerResult disposition / result digest / completed_at / schema_version
  no fabricated market event/received clock

ArtifactNode
  typed_ref = CONFIG | RECIPE | CODE | CATALOG | MANIFEST + artifact_id/version
  artifact_digest / schema_version
  build/source identity if applicable
  no fabricated market event/receive/available clock

ProvenanceEdge
  parent_typed_ref -> child_typed_ref
  role = INPUT | COVERAGE | USED_SLICE | CONFIG | RECIPE | CODE | PRIOR_LINEAGE | CORRECTION
```

graph는 canonical typed-ref 순으로 정렬하며 cycle, orphan, duplicate edge, undeclared node를 거부한다. 모든 producer
`FactAccessManifest`의 verifier-required/execution-expected/materialized/accessible ref는 root AnalysisSnapshot dependency
closure member이고 digest가 일치해야 하며 set은 exact-equal이어야 한다. payload-derived
`StructuralWindowDisposition`과 stamped producer result/fact envelope도 graph에 결박한다. root frame ID로 source frame을
덮어쓰지 않고 original source frame/generation/time을 보존한다.

producer가 provenance/ID/digest를 self-report하지 않는다. CPU-level “실제로 역참조한 field”를 추측하지도 않는다.
runner가 D02-02 `FactAccessManifest`의 verifier-required/execution-expected/materialized/accessible exact-equal set에서 graph를
조립하고 verifier가 catalog/manifest/read boundary로 재계산한다. arbitrary metadata, callable, object identity, map
iteration order는 provenance preimage에 들어갈 수 없다.

### 26.2 correction과 prior lineage

late arrival/correction은 과거 node/content를 수정하지 않는다. cutoff와 read boundary 안에서 알려진 acyclic correction
chain만 resolver가 선택하고, correction은 새 dependency ref와 실제 correction `available_at`을 가진 새 book publication을
만든다. branch/conflict는 임의 latest 선택 대신 typed conflict로 격리한다
(`../01_observe/CODEX_DESIGN.md:1789-1816`).

monotonic structure revision/tombstone을 만들려면 current-frame만으로는 부족하다. target
`StructuralAssemblyInput`에 store/00이 동일 read boundary에서 pin한
`prior_lineage_publication_ref + prior_lineage_head_digest + expected_lineage_revision`을 추가한다. prior state가 필요 없는
initial scope는 명시적 `GENESIS`다. 02가 implicit latest를 읽거나 arrival order로 predecessor를 고르지 않는다.

## 27. identity 계층과 canonical encoding

### 27.1 서로 다른 identity

| layer | identity | 의미 |
|---|---|---|
| root input | observation publication refs + Frame/Analysis digest | 어떤 PIT evidence를 선택했는가 |
| logical coordinate | `analysis_id + stage_id + symbol + book_scope_id + assembly/config/recipe/code + lineage_basis_digest` | 어느 계산 slot인가 |
| structural lineage | `structure_id + structure_revision + predecessor ref` | 구조의 계보; D02-04가 recipe 상세 확정 |
| content | `level_book_id + content_digest` | canonical LevelBook payload 자체 |
| publication | `publication_id + publication_digest` | content를 특정 schema/time/provenance envelope로 발행한 사건 |
| store ordering | `store_id + journal_id + sequence_epoch + content_append_sequence + visibility_sequence + availability_proof_sequence + store_revision` | durable content/visibility/availability order; semantic identity 아님 |
| relation view | `relation_view_id + relation_view_digest` | exact book publication + exact mark ref + relation recipe |
| query result | `query_result_id + query_result_digest` | exact relation/book + query/requirement + stage/read boundary |
| UI projection | `projection_id + projection_digest`, `authority=false` | deterministic display subset; source authority 아님 |

`lineage_basis_digest`는 `prior_lineage_head_digest + read_boundary_digest`이며 GENESIS도 explicit sentinel로 digest한다.
CAS loser는 같은 stage/logical coordinate로 재계산하지 않고 terminal conflict다. 새 boundary/head로 재시도하려면 00이 새
stage ID/logical coordinate를 발급한다.

`content_digest`는 canonical LevelBook payload digest이고 `level_book_id`는 schema-major domain과 content digest에서 유도한다.
caller가 계산하는 `semantic_envelope_digest` preimage에는 domain tag, publication type, schema/codec version, logical
coordinate, content digest, analysis/provenance graph ref, computation envelope를 포함한다. store가 finalize 때 계산하는
`visibility_envelope_digest`는 semantic envelope digest + store/journal/epoch + visibility sequence를 결박한다. final
`publication_digest/publication_id`는 availability-proof transaction이 visibility envelope digest +
`content_append_sequence + publication_available_at + availability_proof_sequence`에서 계산한다. 동일 byte가 다른 type/schema/subject로 치환되지
않도록 typed ref metadata 전체를 대조한다.

동일 publication ID + 동일 bytes는 exact idempotent replay다. 동일 content가 다른 합법 delivery envelope로 발행되면
content duplicate로 연결할 수 있지만 별도 publication이다. 동일 logical coordinate에서 다른 content가 나오면 조용히
overwrite/ignore하지 않고 deterministic defect 또는 source conflict로 격리한다. store revision이나 wall clock을 content ID에
넣어 동일 입력 재생을 매번 다른 content로 만들지 않는다.

### 27.2 canonical encoding

1. domain-separated canonical binary/JSON codec와 schema version을 명시하고 map key·set·level·edge 정렬을 고정한다.
2. 모든 time은 UTC signed integer epoch microseconds로 encoding하고 timezone string·locale에 의존하지 않는다.
3. float는 finite-only canonical representation을 사용하며 `-0.0`, NaN, infinity를 거부한다. price/quantity precision은
   symbol contract가 정한 decimal/tick coordinate로 정규화한다.
4. optional absent와 explicit null, enum string과 free text, bytes와 text를 구분한다.
5. decode 뒤 재-encode bytes와 digest가 원본과 exact-equal하지 않으면 publication을 거부한다.

## 28. append transaction·idempotency·visibility

### 28.1 request와 commit protocol

```text
AppendPublicationRequest
  commit_key = hash(domain + logical_coordinate + content_digest + semantic_envelope_digest)
  content_bytes / expected_content_digest
  semantic_envelope / expected_semantic_envelope_digest
  expected_root_generation / expected_root_generation_state=SEALED
  expected_derived_stage_token / expected_stage_state=OPEN
  expected_publication_slot
  prior_lineage_ref / expected_lineage_head
  read_boundary_digest

CommittedPublicationRef
  publication_id / publication_digest
  semantic_envelope_digest
  visibility_envelope_digest
  level_book_id / content_digest
  store_id / journal_id / sequence_epoch / store_revision
  content_append_sequence / visibility_sequence / availability_proof_sequence
  publication_available_at / visibility_observed_at
  root_generation / derived_stage / lineage CAS result
  optional backend_commit_proof

ReceiptObservation  # COMMITTED availability-proof 성공을 호출자가 관측할 때마다 생성되는 response
  committed_publication_ref
  commit_ack_at / recovered
```

root capture generation은 이미 SEALED여야 하며 immutable equality만 검사한다. 별도 derived-stage token이 계산·append
slot의 OPEN fence다. PREPARED transaction은 canonical re-encode/digest, sealed root generation, derived stage OPEN/cutoff/
slot, idempotency key, prior lineage head를 **같은 transaction 안에서** 검증/CAS하고 content + semantic envelope +
provenance edges + content append sequence를 원자 append한다. `if stage.is_current(): append()` 같은 check-then-write는
금지한다 (`../01_observe/CODEX_DESIGN.md:1598-1612`).

PREPARED commit 성공 뒤 visibility transaction이 PREPARED→VISIBLE CAS, visibility envelope digest,
visibility sequence를 원자 기록한다. VISIBLE은 store-internal이며 reader/outbox에서 제외된다. visibility commit 성공을 관측한 뒤
store가 `visibility_observed_at`을 찍고 availability-proof transaction이 VISIBLE→COMMITTED,
`publication_available_at=visibility_observed_at`, final publication digest/ID, availability proof sequence, projection outbox를
원자 기록한다. proof 전 crash는 reconciler가
더 늦은 recovery observation으로 멱등 finalize한다. backend-proven commit time/token이 없으면
`durable_append_committed_at` 필드를 쓰지 않는다. 따라서 D02-01 §8의 동명 필드는 **D02-03 승인 시 이 semantics로
정밀 교체**한다.

### 28.2 retry·crash·concurrency

- same `commit_key + semantic_envelope_digest + content_digest` retry는 PREPARED/VISIBLE/COMMITTED 상태를 복구해 기존 exact
  committed ref를 반환하고 cardinality는 1이다.
- same commit key인데 digest가 다르면 conflict/quarantine이며 `INSERT OR IGNORE`로 숨기지 않는다.
- crash before PREPARED commit은 durable row/visibility 0. PREPARED/VISIBLE 상태의 crash는 PIT-ineligible로 남고
  reconciler가 recovery 시각으로 availability proof를 finalize한다. COMMITTED 뒤 response 전 crash는 retry가 동일 committed
  ref와 새 `ReceiptObservation(recovered=true, commit_ack_at=now)`를 반환하며 존재하지 않았던 원 response를 복구했다고 주장하지 않는다.
- content/request/prepared row는 consumer/query/latest에 보이지 않는다. committed ref 없는 in-memory book의 decision 사용은 0이다.
- concurrent assembler가 같은 predecessor를 갱신하면 한 lineage-head CAS만 성공한다. loser는 해당 stage에서 terminal
  conflict이며 새 boundary 재계산은 새 stage/logical coordinate로만 가능하다. 같은 revision fork를 latest가 임의 선택하지 않는다.
- tombstone은 predecessor를 pin한 append이며, tombstone 뒤 동일 lineage resurrection은 금지한다. 새 evidence로 재등장하면
  D02-04 lineage recipe가 정한 새 lineage/explicit revival edge가 필요하다.

## 29. relation·query availability와 durable evidence

relation input mark는 finite/VALID/PIT만으로 충분하지 않다. versioned `RelationFreshnessPolicy`가 source, max age,
event/available alignment, allowable frame/generation relation을 선언한다. projection 시점과 consumer decision 시점에 각각
age를 계산하며 stale/unaligned mark는 구조 content를 지우지 않고 relation/query를 `UNJUDGED` 또는 `UNUSABLE`로 만든다.

```text
LevelRelationView
  source book committed publication ref
  reference mark typed publication ref + event_at + available_at
  relation_recipe_id / freshness_policy_id
  projection_started_at / projection_completed_at / available_at
  read_boundary / stage_id
  relations / typed readiness / relation_semantic_digest
  relation_execution_envelope_digest

LevelQueryResult
  source book/ref or relation_view ref
  query_spec_digest / consumer_requirement_digest
  query_invoked_at / query_assessed_at / consumer_stage_id
  available_at / clock-domain proof
  source typed-ref closure
  exact considered/returned structure refs
  typed disposition / canonical semantic result bytes / query_semantic_digest
  query_execution_envelope_digest
  durability = committed publication ref | decision-embedded trace ref
```

semantic digest는 original committed source refs, canonical relation/query recipe·requirements·semantic result만 결박한다.
projection/invocation clock, stage/read boundary, delivery publication ID는 execution/delivery envelope digest가 결박한다.
`SEMANTIC_REPLAY`는 original committed refs를 재사용해 semantic bytes/digest parity를 검사하며 새 publication delivery를
만드는 작업이 아니다. 새 stage/delivery의 envelope digest가 달라지는 것은 정상이고 semantic digest와 혼동하지 않는다.

relation/query `available_at`은 exact dependencies와 computation completion보다 빠를 수 없고 committed book과 pinned mark를
모두 consumer cutoff 전에 알고 있어야 한다. mark 변화는 structural content/revision을 바꾸지 않고 relation view만 바꾼다.
consumer는 query invocation마다 D02-02의 runner-precommitted trace를 남기며 result가 없어도 invocation identity가 남는다.

relation/query artifact는 두 경로 중 정확히 하나로 durable해진다. 재사용 가능한 shared view는 §28 protocol로 별도
committed publication을 만들고, 단일 decision 전용 pure result는 source committed refs와 canonical result bytes/digest를
consumer decision journal에 같은 transaction으로 embed한다. 계산 중 in-memory result는 판단 후보일 뿐 durable authority가
아니며 effect/learning/UI historical ref는 committed publication 또는 committed decision-embedded ref만 가리킨다. 두 경로를
동시에 써서 평행 identity를 만들거나 durable evidence 없이 result ID만 기록하는 것은 금지한다.

## 30. replay와 prefix semantics

| grade | D02 입력 | 동일성 주장 |
|---|---|---|
| `CODEC_REPLAY` | persisted content/envelope bytes + schema/codec | decode→encode bytes, typed refs, digests exact parity |
| `STATE_REPLAY` | canonical publication journal + outbox + checkpoint boundary | store/journal/epoch별 content·visibility·availability-proof sequence/token tuple까지 latest/UI projection과 lineage index 재구축 |
| `SEMANTIC_REPLAY` | original committed refs + pinned root AnalysisSnapshot + derived stage + prior-lineage ref + catalog/assembly/config/recipe/code + read boundary | same content/relation/query **semantic** bytes·digests, lookahead 0; 새 delivery를 만들지 않으며 execution envelope/ack time parity는 별도 |
| `COUNTERFACTUAL_REPLAY` | immutable baseline + declared intervention manifest | isolated namespace/origin의 결과; production journal/latest/learning truth를 수정하지 않음 |

prefix N publication은 N boundary까지 알려진 source/correction/prior lineage만 사용한다. N+1 late data/correction이 N의
content, relation, query, decision ref를 수정하지 않는다. 새 정보는 실제 `available_at` 이후 새 book publication/revision/
tombstone으로만 나타난다. same event-time backfill을 과거 prefix에 끼워 넣지 않는다.

## 31. D02-03 acceptance obligations

D02-09 실행 증거에 다음 hostile matrix를 등록한다.

1. future `available_at`, future confirmation, unclosed candle, event-only eligible fact는 root assembly에서 모두 거부.
2. root cutoff 뒤 계산된 book을 root AnalysisSnapshot에 사후 삽입하거나 commit 전 소비하는 case 0.
3. derived stage의 root closure에 새 source ref 하나를 주입하면 reject; exact closure와 committed derived ref만 허용.
4. read 중 correction/append를 주입해도 한 operation의 store/journal/epoch별 visibility·availability-proof sequence/token과 결과 digest 불변.
5. fact type/schema/domain/subject를 바꾼 동일 payload bytes는 typed digest/ref 검증에서 reject.
6. canonical map/set/level/provenance ordering shuffle, timezone-equivalent clock, decode→encode가 동일 bytes/digest.
7. same logical coordinate+different content는 conflict; exact retry는 one publication; content duplicate는 linked separate delivery.
8. PREPARED 전 crash는 durable row 0, PREPARED/VISIBLE 뒤 crash는 consumer eligibility 0·recovery-time availability, COMMITTED 뒤 응답
   유실 retry는 exact ref 복구·duplicate 0.
9. derived-stage terminal과 append를 경합시켜 stage-token transaction CAS loser publication 0; sealed root generation은 불변.
10. 동일 predecessor 동시 revision/tombstone 경합에서 head 하나만 성공하고 fork/latest 임의선택 0.
11. late correction은 과거 book bytes를 바꾸지 않고 correction available 이후 새 publication만 생성.
12. stale/unaligned mark는 typed relation abstain/unusable이고 structural content identity는 불변.
13. relation mark만 바꾸면 book/content digest 불변, relation view/query digest만 recipe에 따라 변경.
14. ordinary Level provenance frame mismatch, orphan/undeclared/cyclic provenance graph, digest mismatch를 모두 거부.
15. CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay fixture가 등급별 동일성·비동일성 범위를 정확히 증명.
16. scenario/manage/learn/UI가 committed source refs 또는 atomic decision-embedded query ref를 보존하고
    request/in-memory/latest-rebuild를 historical authority로 사용하지 않음.
17. target store 미구현 상태에서는 transaction/fsync/crash-recovery를 operational 또는 완료라고 표기하지 않음.
18. corrected candle/content를 같은 naked POC epoch/config에 주입해 locator reuse가 conflict/revision 없이 통과하는 case 0.
19. cross-domain uncalibrated wall clocks를 단순 비교해 ready로 승격하는 case 0; causal sequence와 calibration proof를 검사.
20. PREPARED 10:01, VISIBLE 10:02 뒤 10:03에 boundary를 얻고 cutoff를 10:01:30으로 backdate하는 fixture는
    `boundary.acquired_at > cutoff`로 reject; availability proof 전 publication 소비 0.
21. relation/query semantic replay는 original committed refs로 semantic digest parity를 보이고 새 delivery/execution envelope와 분리.
22. consumer stage 10:02:30 시작 뒤 availability proof 10:03, boundary 10:03:05를 얻는 fixture는 cutoff가 더 늦어도
    `boundary.acquired_at > stage_started_at`으로 reject; assembly/relation/query도 각 operation 시작 전 boundary freeze.

## 32. D02-03 결정 제안표

아래는 독립 current-tree·QA·safety 검수를 반영해 대표님이 2026-07-30 승인한 결정이다.

| ID | 제안 | 상태 |
|---|---|---|
| D02-03A1 | event/receive/available, root cutoff, compute, append sequence, relation/query, consumer clock을 분리 | DECIDED |
| D02-03A2 | root evidence cutoff와 later derived-stage consumer eligibility를 분리하고 root closure exact equality 강제 | DECIDED |
| D02-03A3 | root AnalysisSnapshot 사후 수정과 derived 계산 중 새 market ref 편입 금지 | DECIDED |
| D02-03A4 | D01 `PublicationReadBoundary`를 assembly/lineage/relation/query/replay 전 경로에 상속 | DECIDED |
| D02-03A5 | provenance를 typed dependency DAG + FactAccessManifest exact closure로 고정 | DECIDED |
| D02-03A6 | original source frame/generation/time을 보존하고 root frame 덮어쓰기 금지 | DECIDED |
| D02-03A7 | prior lineage publication/head를 pinned input으로 받고 implicit latest 금지 | DECIDED |
| D02-03A8 | correction은 immutable supersession이며 실제 available_at 이전 prefix 소급 금지 | DECIDED |
| D02-03A9 | logical coordinate, structural lineage, content, publication, store order, relation/query/projection identity 분리 | DECIDED |
| D02-03A10 | content digest와 publication digest에 domain/type/schema/codec/subject separation 강제 | DECIDED |
| D02-03A11 | UTC epoch microseconds·finite decimal/tick·canonical ordering·round-trip parity를 codec 불변으로 고정 | DECIDED |
| D02-03A12 | commit key exact retry=기존 ref, same key/different digest=conflict, publication cardinality 1 | DECIDED |
| D02-03A13 | generation/slot/lineage/digest/idempotency 검증을 하나의 durable transaction CAS로 수행 | DECIDED |
| D02-03A14 | 실제 commit 완료시각을 transaction 내부에 예측하지 않고 post-visibility observation+availability-proof sequence를 eligibility 권위로 사용 | DECIDED |
| D02-03A15 | commit 전 content/request/prepared state의 consumer/latest/query visibility 0 | DECIDED |
| D02-03A16 | concurrent lineage fork·tombstone resurrection을 CAS/explicit lineage rule로 거부 | DECIDED |
| D02-03A17 | relation mark freshness/alignment policy와 projection/decision-time 재검증 강제 | DECIDED |
| D02-03A18 | relation/query 결과에 exact source refs, recipe/requirement, stage/read boundary, invocation clock 결박 | DECIDED |
| D02-03A19 | CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay 4등급과 각 동일성 범위를 분리 | DECIDED |
| D02-03A20 | current Level ID는 locator-only, scan JSON은 lossy projection, manage rebuild는 transitional로 정직하게 분류 | DECIDED |
| D02-03A21 | target durable store가 구현·fault-tested되기 전 commit/fsync/recovery operational 주장 금지 | DECIDED |
| D02-03A22 | PREPARED→VISIBLE→COMMITTED를 분리하고 post-visibility 관측시각+availability-proof sequence+as-of boundary를 함께 요구 | DECIDED |
| D02-03A23 | sealed root generation과 OPEN derived-stage fence를 분리 | DECIDED |
| D02-03A24 | relation/query는 shared committed publication 또는 atomic decision-embedded evidence 중 한 경로로 durable화 | DECIDED |
| D02-03A25 | logical coordinate에 prior-lineage/read-boundary basis를 포함하고 CAS loser 재시도는 새 stage로만 허용 | DECIDED |
| D02-03A26 | publication/artifact provenance node를 분리하고 config/recipe/code에 가짜 market clock 금지 | DECIDED |
| D02-03A27 | cross-domain wall clock 비교 대신 clock-domain/calibration proof + causal sequence를 권위로 사용 | DECIDED |
| D02-03A28 | relation/query semantic digest와 execution/delivery envelope digest를 분리하고 semantic replay는 original refs를 재사용 | DECIDED |
| D02-03A29 | assembly/stage/relation/query read boundary를 각 operation 시작 전에 봉인하고 mid-operation boundary 교체 금지 | DECIDED |

D02-03 승인은 시간·PIT·provenance·publication identity 설계만 확정한다. D02-04 구조 lineage recipe, D02-05 producer
세부 시간 규칙, D02-06 merge, D02-07 query geometry, store 구현, consumer cutover, acceptance evidence, Phase 완료를 의미하지 않는다.

## 33. D02-04 질문 — 같은 구조란 무엇이며, 기준가격이 바뀌면 무엇이 변하는가

D02-04는 다음 다섯 축을 분리한다.

1. producer가 이번 실행에서 본 일회성 candidate와 여러 publication을 이어 가는 structural lineage는 어떻게 다른가.
2. 같은 lineage의 geometry/evidence/provenance가 바뀔 때 revision을 언제 올리고 언제 그대로 두는가.
3. support/resistance/node, swing high/low, magnet/corridor/barrier 중 무엇이 구조 자체이고 무엇이 reference-relative view인가.
4. continuation/disappearance/reappearance/merge/split/correction을 어떤 원자 transition으로 기록하는가.
5. 04/05/06/08이 과거 birth anchor를 보존하면서 fresh current structure를 어떻게 재검증하는가.

## 34. D02-04 current-tree 사실

### 34.1 identity와 revision

| surface | current fact | 판정 |
|---|---|---|
| `Level.id` | `symbol|timeframe|kind|price:.12g` SHA-256의 앞 16 hex (`levels/book.py:36-39`) | **OPERATIONAL LOCATOR, NOT LINEAGE/REVISION ID** |
| VPVR/SWING content | band/evidence/provenance는 ID preimage 밖에서 채움 (`levels/book.py:58-74`, `107-125`) | **SAME LOCATOR CAN CARRY CHANGED CONTENT** |
| naked POC | session/config/allocation 기반 20-hex `profile_id`; touch state·band·source digest는 preimage 밖 (`levels/naked_poc.py:183-187`) | **OPERATIONAL EPOCH LOCATOR, PARTIAL LIFECYCLE ID** |
| LevelBook | duplicate Level ID와 naked profile ID는 한 book 안에서 reject (`levels/models.py:171-210`) | **LOCAL COLLISION GUARD ONLY** |
| revision/lineage | 일반 Level/Book의 predecessor, revision, tombstone, supersession, correction chain 없음 | **NOT FOUND IN INSPECTED LEVELS SCOPE** |

current ID는 가격이 같은 구조를 재탐지하는 데 유용하지만, `.12g` alias·64-bit prefix collision, 같은 center의 다른 band/
evidence/provenance를 구분하지 못한다. 현재 테스트는 book 내부 duplicate reject와 deterministic producer value를 증명할 뿐
lineage continuity나 collision-safe revision을 증명하지 않는다 (`tests/auto_trade/levels/test_models.py:106-139`,
`test_profile.py:98-110`, `test_swing_levels.py:518-522`).

### 34.2 current role은 구조 속성이 아니라 build-mark partition이다

- `LevelRole`은 SUPPORT/RESISTANCE/NODE이고 `Level` 안에 저장된다 (`levels/models.py:32-35`, `100-131`).
- SWING/HVN은 build mark보다 center가 낮으면 SUPPORT, 그 외는 RESISTANCE다 (`levels/book.py:223-245`). 동가는
  RESISTANCE다. LVN/POC는 항상 NODE다 (`:246-268`).
- 이 positional 계약은 테스트로 잠겨 있다 (`tests/auto_trade/levels/test_book_query.py:192-204`,
  `test_swing_levels.py:393-401`). 그러나 later query price가 band를 통과해도 frozen partition은 바뀌지 않는다.
- VPVR band 하한도 current mark의 극소 floor를 사용한다 (`levels/book.py:63-65`). 따라서 동일 candle/config인데 mark만
  바뀌어도 target structural geometry가 완전히 mark-independent라는 보장은 없다.
- swing high/low polarity는 current `SwingLevelFacts`/Level에 남지 않고 current mark partition만 남는다
  (`levels/swing.py:280-315`; `levels/book.py:223-234`).

### 34.3 query와 downstream ref는 current locator에 결박돼 있다

- nearest query는 frozen support/resistance partition을 읽고 query price와 **mid**만 비교한다. equal-mid tie-break가 없어
  append/input order에 의존할 수 있다 (`levels/query.py:169-200`). `levels_between`만 `(mid,id)` tie-break를 쓴다
  (`:203-210`).
- 04 opinion anchor는 requested string ID를 requested role partition에서 찾는다
  (`scenario/geometry_primitives/opinion_anchor.py:10-22`). relation flip만으로 동일 locator가 다른 partition으로 가면
  missing처럼 보일 수 있다.
- single-leg scenario digest는 세 Level ID만 넣고 band/evidence/revision은 넣지 않는다
  (`scenario/geometry_primitives/single_leg.py:48-59`). Leg/Invalidation/Target은 raw `anchor_id`와 복사 geometry만 보존한다
  (`scenario/models.py:71-120`).
- 05 watcher/trigger는 copied band와 fresh candle/mark를 사용하지만 pinned book/structure revision/query proof가 없다
  (`entry/watcher.py:86-109`; `entry/trigger.py:90-205`).
- 08은 latest snapshot을 읽어 book을 재조립한다 (`app/manage_execution.py:1145-1157`, `3939-3947`). current manage
  journal에는 exact book/structure/relation/query ref가 없다 (`manage/journal.py:96-143`).

이것들은 current operational seam의 정확한 상태다. D02-04 target이 이미 구현됐다고 주장하거나 현재 실거래 우회가
확정됐다고 과장하지 않는다.

## 35. identity·semantic·relation 축 분리

하나의 `role` enum으로 다음 축을 합치지 않는다.

```text
ProducerCandidate
  이번 producer execution scope에서 관측한 일회성 구조 후보

StructuralKind
  VPVR_HVN | VPVR_POC | VPVR_LVN | SWING_CLUSTER | SESSION | ROUND | AVWAP | ...
  # producer/source taxonomy; D02-05가 family별 mapping 확정

StructuralCapability
  BARRIER_CANDIDATE | MAGNET | TRANSIT_CORRIDOR
  # 구조가 제공할 수 있는 coordinate function; 매매 verdict 아님

OriginFeature
  producer-specific factual origin, e.g. SWING_HIGH | SWING_LOW | PROFILE_PEAK | PROFILE_VALLEY
  # provenance fact; current mark와 무관

GeometricRelation
  BELOW | OVERLAPS | ABOVE
  # exact pinned reference와 band의 관계

RelationReadiness
  READY | UNJUDGED | UNUSABLE
  # READY가 아니면 GeometricRelation은 None

AnchorSemanticRole
  strategy/04가 기대한 interaction, e.g. RETEST_HOLD | BREAKOUT_BOUNDARY | MAGNET_TARGET
  # 02 structural identity가 아니며 current LevelRole 재사용 금지
```

`StructuralLevel`에는 SUPPORT/RESISTANCE가 없다. `NODE`도 positional relation 축에 두지 않고 kind/capability로 표현한다.
03/04의 micro-anchor semantic role은 별도 `AnchorSemanticRole` 타입이며 02의 structure kind/relation을 덮어쓰지 않는다.

## 36. candidate·lineage·revision schema

### 36.1 일회성 candidate와 persistent structure

```text
ProducerCandidateSemanticRef
  candidate_semantic_digest
  producer_id/version / source committed content refs / recipe/schema ref
  canonical band / kind / capabilities / origin features / lineage-semantic evidence/provenance refs

ProducerCandidateExecutionRef
  candidate semantic ref / producer execution identity
  stage/read-boundary/result occurrence / execution envelope digest
  per-publication observation/provenance refs

CanonicalStructureCandidate  # D02-06 merge 결과; 아직 lineage 아님
  canonical_candidate_id / semantic_digest
  member candidate semantic refs / canonical band / uncertainty
  kind/capability/origin composition / merge_recipe_id

StructuralLineageKey
  domain/schema-major / symbol / book_scope_id
  lineage_birth_basis_digest

StructureRevisionRef
  structure_id / structure_revision / structure_content_digest / lineage_state_digest
  predecessor_revision_ref | GENESIS
  lineage_state = ACTIVE | TOMBSTONED | MERGED | SPLIT | CORRECTED

StructuralLevelRevision
  ref / canonical band / representative coordinate
  kind / capabilities / origin features
  lineage-semantic evidence/provenance snapshot ref / uncertainty / quality
  lineage_first_observed_at / revision_observed_at
  confirmation vector/ref / revision_available_at
  transition_ref

StructuralTerminalRevision
  ref / predecessor revision ref / terminal state
  exact assessed-scope or correction source/frontier ref / typed reason
  transition_ref / terminal payload digest
```

producer는 `structure_id/revision`을 만들지 않는다. candidate semantic identity는 committed source bytes와 canonical
semantic bytes를 full SHA-256으로 결박하고, producer 재실행/stage/delivery occurrence는 별도 execution ref에 둔다.
D02-06이 candidate semantic refs를 canonical structure로 merge한 뒤,
lineage reducer가 D02-03에서 pin한 prior lineage publication/head와 비교해 structure identity를 부여한다.

### 36.2 digest와 equality

1. `structure_id`는 full domain-separated lineage birth basis digest다. birth basis는
   `(domain/schema-major, symbol, book_scope_id, invariant source logical coordinate,
   canonical candidate semantic digest, exact origin/member semantic refs)`를 결박한다. store의 mutable lineage-set
   generation/stage/retry order는 CAS fence에만 쓰며 birth identity에 넣지 않는다. **가격 하나만**, current mark,
   SUPPORT/RESISTANCE relation, current publication delivery time은 seed authority가 아니다. 같은 content의 서로 다른
   structure는 intrinsic origin/member refs로 구분하며 explicit merge/alias 없이는 같은 ID로 축약하지 않는다. own-basis가
   exact duplicate면 set-relative ordinal로 양산하지 않고 deduplicate하거나 typed conflict로 격리한다.
2. human-readable short suffix는 display alias일 뿐 authority ref가 아니다.
3. `structure_content_digest`는 band/kind/capability/origin/**lineage-semantic** evidence/provenance snapshot/uncertainty/quality의
   canonical semantic bytes를 모두 결박한다. 새 execution/stage에서 같은 source semantic bytes를 재관측한 occurrence는
   `OBSERVED_AS` execution envelope에만 추가하고 revision을 올리지 않는다. factual source/canonical semantic evidence가
   바뀌면 revision을 올린다. `lineage_state_digest`는 lifecycle state, terminal/correction reason, assessed scope,
   predecessor와 transition ref를 별도로 결박한다.
   relation/reference와 store delivery envelope는 둘 모두에서 제외한다.
4. same structure ID + same revision + same content/state digest는 exact equality/idempotent. same ID/revision + different
   content 또는 lineage-state/terminal-payload digest, 또는 same ID + different birth seed는 `IDENTITY_COLLISION`으로
   quarantine한다. manifest predecessor head와 commit key도 두 digest를 모두 결박한다.
5. 같은 lineage에서 canonical semantic content **또는 lifecycle-state bytes**가 바뀌면 revision은 정확히 `+1`; 둘 다
   같으면 revision을 올리지 않고 새 book이 기존 revision ref를 재사용한다.
6. Python dataclass `==`, object identity, truncated hash, map/list order는 lineage/query equality 권위가 아니다.
7. recipe schema-major가 lineage 의미를 깨면 silent revision이 아니라 new lineage 또는 explicit audited migration이다.
8. terminal revision은 active payload로 위장하지 않는다. `StructuralTerminalRevision`의 state/scope/reason/predecessor가
   digest에 결박되며 query hit로 반환할 수 없다. 같은 predecessor라도 tombstone scope/reason이 다르면 같은 digest가 아니다.

## 37. lineage transition state machine

### 37.1 transition 종류

| prior → current | identity/revision rule | durable edge |
|---|---|---|
| `0 → 1 BIRTH` | new `structure_id`, revision 1 | `BORN_FROM(candidate refs)` |
| `1 → 1 CONTINUE` same bytes | same ID/revision ref reuse | `OBSERVED_AS` book membership only |
| `1 → 1 REVISE` changed bytes | same ID, revision +1 | `REVISED_FROM` |
| `1 → 0 DISAPPEAR` in fully assessed valid scope | parent tombstone revision +1 | `TOMBSTONED_FROM(reason)` |
| `many → 1 MERGE` | **new identity**, revision 1 | `MERGED_FROM(all parents)`; parents terminal |
| `1 → many SPLIT` | **all new child identities**, revision 1 | `SPLIT_FROM(parent)`; parent terminal |
| prior fact → corrected fact | same lineage revision +1 또는 잘못된 birth/lineage를 terminal `CORRECTED`로 만들고 new identity | `CORRECTED_FROM(target revision, correction source, availability frontier)` |
| tombstone → reappearance | same ID resurrection 금지 | new ID + `REVIVED_FROM` if recipe permits, otherwise independent BIRTH |
| ambiguous match/branch/conflict | no guessed successor | `AMBIGUOUS | CONFLICT`, publication/query unusable for affected scope |

merge에서 “가장 가까운 parent”를 survivor로 고르거나 split에서 임의 primary child가 parent ID를 상속하지 않는다. 이는
identity continuity를 가격 근접성으로 세탁한다. D02-06은 deterministic match/membership evidence와 numerical threshold를
정하지만, 위 cardinality semantics를 바꿀 수 없다.

`CORRECTED_FROM`은 ordinary `REVISE`, `DISAPPEAR`, 새 `BIRTH`로 위장할 수 없다. correction은 exact target revision,
source/result ref, correction availability frontier, superseding revision/identity를 보존한다. ordinary same-lineage correction은
immutable prior `ACTIVE` ref/state를 그대로 두고 새 `ACTIVE` revision + `CORRECTED_FROM` supersession edge를 발행한다.
lineage birth basis 자체가 무효화될 때만 별도 `CORRECTED` terminal revision(+1)으로 기존 lineage를 닫고 새 identity를
발행한다. 이전 revision은 어떤 경우에도 삭제·덮어쓰기·backdate하지 않는다.

### 37.2 absence와 future evidence

`VALID_EMPTY`가 prior lineage가 속한 exact producer/window/book scope를 완전히 평가했고 correction/read boundary도
일치할 때만 disappearance/tombstone 후보가 된다. composite structure는 **모든 live member/origin producer**의 동일
frontier assessment가 필요하며 한 producer의 `VALID_EMPTY`만으로 tombstone하지 않는다. 다음은 disappearance 증거가 아니다.

- `ABSTAINED_UNJUDGED`, `DEGRADED`, `UNUSABLE`.
- coverage gap, producer failure, optional producer 미선택.
- relation mark missing/stale/invalid.
- consumer query가 해당 structure를 반환하지 않음.

`lineage_first_observed_at`(모든 revision에서 불변), `revision_observed_at`, origin별 confirmation vector/ref,
`revision_available_at`을 분리한다. late swing confirmation, touch,
correction, merge evidence는 필요한 모든 input이 실제 available해진 이후 새 revision/transition으로만 반영한다. event time으로
revision availability를 backdate하지 않고 prefix N revision/content/tombstone을 N+1 evidence가 수정하지 않는다.

### 37.3 atomic multi-lineage CAS

```text
LineageTransitionManifest
  transition_id / stage/read-boundary/logical-coordinate
  expected/resulting book-scope lineage-set generation/head digest
  predecessor_heads[] = structure_id/revision/head_digest/status
  canonical current candidates[] + candidate-consumption uniqueness keys
  assignments[] / births[] / revisions[] / tombstones[] / merges[] / splits[]
  corrections[] = target revision/source/frontier/superseding ref
  membership_assessments[] = member/origin producer disposition + assessed-scope/frontier digest
  unassessed/conflict dispositions[]
  expected/resulting lineage-set digest / lifecycle-state digest set
```

continuation/revision/tombstone/merge/split 전체를 LevelBook publication의 PREPARED→VISIBLE→COMMITTED append와 같은 store
protocol 안에서 원자 commit한다. 모든 predecessor head/status/revision뿐 아니라 book-scope lineage-set generation/head와
candidate-consumption uniqueness key를 한 transaction에서 CAS하여 predecessor가 없는 concurrent `BIRTH`도 하나만
성공하게 하고 partial transition과 ABA를 거부한다. concurrent proposal의 loser는 기존 stage에 재적용하지 않고 새 read boundary/stage에서
전체 manifest를 다시 계산한다.

## 38. reference-relative relation view

### 38.1 pure relation rule

canonical tick/decimal coordinate에서 exact band와 reference price를 비교한다.

```text
band.hi < reference_price  -> BELOW
band.lo > reference_price  -> ABOVE
otherwise                  -> OVERLAPS  # edge equality 포함
```

strategy buffer/ATR/tolerance를 relation에 넣지 않는다. OVERLAPS를 BELOW와 ABOVE 양쪽에 중복 배치하지 않는다.
reference가 invalid/stale/unaligned이면 readiness는 `UNJUDGED | UNUSABLE`, relation은 `None`이고 structure
revision/tombstone을 바꾸지 않는다. relation semantic digest는 geometric relation 또는 None, readiness, typed semantic
reason/disposition, reference/recipe semantic bytes를 결박한다. execution envelope는 evaluation clock/stage/delivery
occurrence만 결박한다.

```text
StructureRelationRef
  relation_view_id / relation_semantic_digest / execution_envelope_digest
  book committed publication/content ref
  structure revision ref
  reference mark typed publication ref + event/available time
  relation_recipe_id / freshness policy / operation-frozen read boundary
  lower_gap = band.lo - reference_price
  upper_gap = band.hi - reference_price
  distance_to_band = 0 if OVERLAPS else min(abs(lower_gap), abs(upper_gap))
  relation / readiness
```

같은 structure revision에 reference mark만 바뀌면 structure ID/revision/content digest는 불변이고 relation view identity만
바뀐다. reference가 band를 통과한 두 view를 비교한 `RelationChangeFact`는 raw transition pair와 exact refs만 보존한다.
“breakout/reclaim/rejection” 의미 라벨은 candle path와 thesis를 소유한 03/04가 결정한다.

### 38.2 support/resistance compatibility projection

legacy 호환 projection은 다음처럼 **view**에서만 파생한다.

| capability + relation | compatibility |
|---|---|
| `BARRIER_CANDIDATE + BELOW` | `SUPPORT_COMPATIBLE` |
| `BARRIER_CANDIDATE + ABOVE` | `RESISTANCE_COMPATIBLE` |
| `BARRIER_CANDIDATE + OVERLAPS` | `CONTACT`, 양쪽 중복 금지 |
| `MAGNET` 또는 `TRANSIT_CORRIDOR` **단독** | relation은 제공하지만 S/R compatibility 자동 부여 금지 |

이 compatibility는 long/short verdict, stop/target 선택, breakout/reclaim 판정이 아니다. producer가
SUPPORT/RESISTANCE candidate를 발행하거나 relation view를 structural content에 역주입할 수 없다.

## 39. query identity와 deterministic tie handling

```text
StructureQueryHit
  book publication/content ref
  structure revision ref / structure content digest / band digest
  relation view ref / query_spec_ref
  capability/kind/provenance refs

LevelQueryResult
  considered exact revision refs[]
  returned StructureQueryHit[]
  excluded refs + typed reasons
  readiness / ambiguity disposition
  query semantic digest / execution envelope / durability ref

StructureQueryResultRef
  result identity / finalized query semantic digest / durability ref
```

nearest/between/invalidation query는 raw mutable object나 string locator를 반환하지 않는다. winner 선택용
`semantic_rank_key`는 query policy가 선언한 geometry/capability/quality 항목만 포함한다. 이 key가 동률이면 single-return
query는 winner 0 + `AMBIGUOUS`다. `(semantic_rank_key, structure_id, structure_revision)`은 multi-return 결과와 set을
직렬화하는 `canonical_order_key`일 뿐 경제적 winner 근거가 아니다. candidate input 순서를 섞어도 considered/returned/
excluded set과 semantic digest가 같아야 한다.

## 40. birth anchor와 current revalidation 분리

### 40.1 immutable birth reference

```text
StructuralAnchorRef
  birth_analysis_id / cutoff / read-boundary digest
  book publication_id / publication_digest / level_book_id / content_digest
  full structure revision ref = structure_id / revision / structure_content_digest / lineage_state_digest
  band_digest
  relation view ref / query result ref
  copied canonical band
  AnchorSemanticRole
```

04 Scenario semantic identity는 실제 사용한 `StructuralAnchorRef`와 geometry/predicate bytes를 결박한다. raw `Level.id`만
scenario digest에 넣지 않는다. Leg/Invalidation/Target/Thesis가 같은 typed ref를 보존하며 copied band는 ref digest와
exact-match해야 한다. birth ref는 position/decision/learning이 끝날 때까지 불변이고 current ref로 덮어쓰지 않는다.

### 40.2 current continuity proof

```text
StructureContinuityDisposition
  SAME_REVISION | CONTINUED_REVISION | LINEAGE_TOMBSTONED | SPLIT | MERGED | CORRECTED
  SCOPE_NOT_ASSESSED | LINEAGE_LOOKUP_CONFLICT | AMBIGUOUS | CONFLICT | UNUSABLE

AnchorPredicateResult
  PASS | FAIL | INDETERMINATE | INVALID

StructuralAnchorRevalidationProof
  birth anchor ref
  fresh current analysis/book/query/relation refs
  lineage transition path refs
  resolved current structure revision ref | None
  selected successor transition-edge ref | None
  04-owned predicate/version + allowed transition policy + selection-rule digest
  continuity disposition / total typed predicate result / reason / proof digest
  evaluated-at/read-boundary/available-at/expires-at
```

total evaluation은 다음 precedence를 따른다.

| continuity / successor resolution | predicate evaluation | result |
|---|---|---|
| `SAME_REVISION | CONTINUED_REVISION` | decidable true/false | `PASS | FAIL` |
| `SPLIT | MERGED | CORRECTED` + exact allowed edge와 resolved successor 있음 | decidable true/false | `PASS | FAIL` |
| `SPLIT | MERGED | CORRECTED`인데 policy/edge/successor 하나라도 없음 | 평가 금지 | `INVALID` |
| `LINEAGE_TOMBSTONED` + complete assessment proof | predicate의 terminal branch | `FAIL` 또는 predicate가 명시한 `PASS`; 암묵 PASS 금지 |
| `SCOPE_NOT_ASSESSED` | 평가 불가 | `INDETERMINATE` |
| `LINEAGE_LOOKUP_CONFLICT | AMBIGUOUS | CONFLICT | UNUSABLE` | 평가 금지 | `INVALID` |

transition path의 모든 intermediate edge와 head가 claim-frozen boundary에서 유효해야 한다. 최종 same-ID만 보고 중간
split/merge/correction을 건너뛰는 proof는 `INVALID`다.

- 04가 scenario-specific predicate와 허용 successor policy를 birth Scenario에 고정한다.
- 05는 fresh PIT fact로 그 predicate만 평가하고 anchor/target/structure를 재선택하지 않는다.
- relation flip은 breakout/reclaim에서 정상일 수 있으므로 universal veto가 아니다.
- ordinary query의 미반환은 continuity `NOT_FOUND`가 아니라 predicate/query exclusion fact다. continuity absence는 exact
  lineage lookup과 fully assessed scope 증명으로만 `LINEAGE_TOMBSTONED`가 되며, 그 외에는 `SCOPE_NOT_ASSESSED` 또는 conflict다.
- split/merge descendant 자동 rebinding은 금지한다. 04 predicate가 exact transition type과 successor selection rule을 명시하지
  않으면 `AMBIGUOUS` 또는 `INVALID`다.
- 06은 order enum 이름이 아니라 **경제적 노출 delta**를 분류하는 단일 authority를 소유한다. initial/ADD/reverse뿐 아니라
  replace/retry/re-arm/amend, protective stop widening/removal, leverage/margin change, reduceOnly/side flip, partial-fill residual을
  포함해 exposure·loss-at-risk·unprotected exposure 중 하나라도 증가하면 risk-increase다. compound action은 endpoint만
  비교하지 않고 externally visible transition phase 전체의 `max(exposure, loss-at-risk, unprotected exposure)`를 평가한다.
  기존 protection retire/cancel은 successor protection의 exact payload가 armed·acknowledged된 뒤에만 허용하며, 그 순서를
  보장할 수 없는 replace/re-arm은 risk-increase로 분류한다. 분류 불가 action은 fail-closed다.
  각 risk-increase claim은 `claim_tx/effect_id`, position/version, proposed quantity/geometry/payload digest,
  before/after와 max-over-transition-path economic-delta digest, phase ordering/protection handoff refs,
  frozen decision boundary, exact proof/current revision,
  evaluated/available/expiry를 결박한 one-time proof를 exposure-changing claim CAS와 같은 transaction에서 consume한다.
  retry/resume은 original claim/effect와 exact payload digest가 같을 때만 idempotent replay하며 변경 payload는 새 proof가 필요하다.
- 08은 immutable birth ref와 별도 current proof/query ref를 함께 journal하고 latest snapshot/book으로 과거 ref를 대체하지 않는다.
- 09 attribution은 당시 birth/current/decision refs를 사용하고 later revision을 과거 truth로 사용하지 않는다.

이 cross-layer handoff는 D02가 요구하는 target obligation이다. D04/D05/D06/D08/D09의 상위 I/O에 fold되기 전에는 해당
consumer가 operational target을 충족했다고 주장하지 않는다.

## 41. current compatibility migration

1. current `Level.id`는 `LegacyLevelLocator`로 격리하고 target `StructureRevisionRef`로 암묵 승격하지 않는다.
2. current `Level.role` 중 SUPPORT/RESISTANCE와 `book.supports/resistances`는 migration 동안 pinned build-mark relation에서
   파생한 read-only compatibility view다. `book.nodes`의 LVN/POC는 mark-independent legacy kind/capability bucket이다.
   어느 쪽도 target의 별도 저장 SSOT가 아니다.
3. target은 mid 기반 role 대신 full band relation을 사용하므로 edge/overlap fixture를 먼저 추가한 뒤 direct partition
   consumers를 typed query로 이전한다.
4. VPVR band의 mark floor를 symbol tick/price-domain invariant로 교체해 mark-independent structural content를 만든다.
5. `MicroAnchor.role`의 `LevelRole` 재사용을 `AnchorSemanticRole`로 분리한다.
6. scenario digest, EntryIntent/TriggerEvidence, ManageDecisionRecord, learning attribution에 exact typed refs를 추가한 뒤 legacy
   raw string ref와 latest rebuild를 제거한다.
7. cutover 전에는 legacy/current와 target refs가 대응됐음을 migration ledger로 검증하고, env 토글로 두 authority를 병행하지 않는다.

## 42. D02-04 acceptance obligations

D02-09 executable evidence에 다음을 추가한다.

1. `.12g` alias 가격, 64-bit prefix collision fixture가 같은 authority structure로 통과하지 않음.
2. same lineage changed band/lineage-semantic evidence/provenance/capability는 revision +1; 새 execution/stage 재관측만
   달라진 exact same source semantic bytes는 revision ref 재사용 + distinct observation envelope.
3. same ID/revision + different seed/content digest는 typed collision conflict로 reject.
4. 동일 structural input에서 mark만 바꿔도 candidate band, structure ID/revision/content digest 불변; relation view만 변경.
5. band edge equality는 OVERLAPS이고 S/R 양쪽 중복 0.
6. invalid/stale mark는 readiness UNJUDGED/UNUSABLE + relation None이며 structure revision/tombstone mutation 0.
7. fully assessed VALID_EMPTY만 tombstone 가능; abstain/degraded/unusable/gap/failure의 tombstone 0.
8. late touch/swing/correction은 실제 availability 이후 새 revision만 만들고 prefix N bytes/ref 불변.
9. 1→1/1→many/many→1/disappear/revival 전이표, graph acyclicity, head uniqueness, whole-manifest CAS를 fault injection으로 증명.
10. merge/split 중간 crash/경합에서 partial parent terminal/child birth 0; loser는 기존 stage에 재적용하지 않음.
11. ambiguous successor와 nearest-price rebinding은 typed conflict/ambiguity로 끝남.
12. equal-mid/distance 후보 input permutation에서 query considered/returned/excluded set·digest 동일 또는 typed AMBIGUOUS.
13. scenario semantic identity가 birth anchor publication/content/full structure revision(content+state digest)/band/query/
    predicate bytes를 결박.
14. fresh current proof가 birth ref를 덮어쓰지 않고 relation flip·revision·split·merge·tombstone을 total typed disposition으로 판정.
15. 05 anchor reselection 0, 06 모든 risk-increase proof exact recheck, 08 implicit latest/rebuild 0, 09 later revision backfill 0.
16. Python equality/truncated locator만으로 lineage/query/scenario equality를 승인하는 case 0.
17. source kind/capability mapping은 D02-05, canonical merge/match numeric recipe는 D02-06, query geometry policy는 D02-07이
    소유하며 D02-04 identity invariant를 완화하지 않음.
18. 같은 scope의 다중 simultaneous birth가 서로 다른 deterministic birth basis를 얻고 동일 candidate concurrent birth는
    lineage-set generation/candidate-consumption CAS에서 exactly one commit. CAS loser/retry/무관 lineage commit은 동일
    candidate의 structure ID를 바꾸지 않으며 candidate-set permutation/unrelated insertion에도 ID 불변.
19. N+1 correction은 prefix N ref/bytes와 09 historical attribution을 불변으로 두고 explicit correction edge/state/source/
    availability frontier를 남김; ordinary same-lineage correction의 prior ACTIVE ref/state mutation과
    revise/disappear/birth 세탁 0.
20. composite structure는 모든 live member/origin producer의 closure 없이 tombstone 0; one-source disappearance는
    membership revision과 whole-lineage tombstone을 구분.
21. terminal revision state/scope/reason/predecessor가 digest에 결박되고 active query hit로 반환 0.
22. semantic-rank 동률 single-return query는 ID/order로 winner를 고르지 않고 winner 0 + AMBIGUOUS; multi-return canonical
    serialization만 structure ref를 사용.
23. split/merge/correction proof는 exact resolved successor revision/transition edge/selection-rule을 보존하고 intermediate
    transition 누락과 ordinary query miss의 lineage absence 승격 0.
24. replacement/retry/resume/partial-fill residual/stop widening-removal/reduceOnly-side/leverage-margin 변경을 economic delta로
    분류하며 compound action의 max-over-transition-path peak risk를 검사하고 successor protection armed-before-retire를 강제;
    unclassified action fail-closed, changed payload의 old proof replay 0.
25. risk-increase claim proof가 claim/effect/position-version/proposed payload/before-after delta/frozen boundary/expiry를
    결박하고 exposure-changing claim CAS에서 one-time consume됨.
26. same ID/revision/content digest + different lineage-state/terminal-payload digest는 authority ref/manifest/commit에서 conflict.
27. READY/UNJUDGED/UNUSABLE와 typed semantic reason은 relation semantic digest를 바꾸고 clock/stage/delivery occurrence만
    execution envelope를 바꿈.
28. query hit는 query spec만 참조하고 finalized result ref가 result digest를 외부에서 가리켜 containing-result hash cycle 0.

## 43. D02-04 결정 제안표

아래는 current-tree 감사와 pre-draft QA/safety 요구사항을 흡수해 대표님이 승인한 결정이다.

| ID | 제안 | 상태 |
|---|---|---|
| D02-04A1 | ProducerCandidate semantic identity/execution occurrence, CanonicalStructureCandidate, persistent StructuralLineage를 분리 | DECIDED |
| D02-04A2 | structure ID, monotonic revision, structure content digest, publication/ref identity를 분리 | DECIDED |
| D02-04A3 | full domain-separated digest를 authority로 사용하고 short locator/Python equality를 권위에서 제외 | DECIDED |
| D02-04A4 | same ID/revision+different digest/seed를 collision conflict로 격리 | DECIDED |
| D02-04A5 | structural kind/capability/origin, reference relation, AnchorSemanticRole을 별도 축으로 정의 | DECIDED |
| D02-04A6 | StructuralLevel content에서 SUPPORT/RESISTANCE/NODE positional role 제거 | DECIDED |
| D02-04A7 | full band 기준 BELOW/OVERLAPS/ABOVE와 edge-equality OVERLAPS를 relation SSOT로 사용 | DECIDED |
| D02-04A8 | relation mark 변화는 structure identity/revision/content를 바꾸지 않음 | DECIDED |
| D02-04A9 | BARRIER relation에서만 support/resistance compatibility view를 파생하고 magnet/corridor 자동 라벨 금지 | DECIDED |
| D02-04A10 | lineage-first/revision-observed/confirmation-vector/revision-available clock을 분리하고 late evidence의 prefix 소급 금지 | DECIDED |
| D02-04A11 | VALID_EMPTY exact scope만 tombstone 후보, abstain/degraded/unusable/gap/failure는 금지 | DECIDED |
| D02-04A12 | 1→1 continuation만 ID 유지; content change 때만 revision +1 | DECIDED |
| D02-04A13 | merge는 new ID+MERGED_FROM+all-parent terminal, split은 all-new children+SPLIT_FROM+parent terminal | DECIDED |
| D02-04A14 | tombstone 뒤 same-ID resurrection 금지; explicit auditable revival edge 또는 independent birth | DECIDED |
| D02-04A15 | ambiguous successor/branch는 conflict이며 nearest-price guessed rebinding 금지 | DECIDED |
| D02-04A16 | 모든 lineage transition을 one manifest + lineage-set generation/candidate-consumption/predecessor CAS + LevelBook append로 원자화 | DECIDED |
| D02-04A17 | query hit/result가 exact structure revision/relation/considered/returned/excluded refs를 보존 | DECIDED |
| D02-04A18 | semantic rank와 canonical serialization order를 분리하고 semantic 동률은 typed AMBIGUOUS로 처리 | DECIDED |
| D02-04A19 | immutable StructuralAnchorRef가 birth book/full structure revision(content+state)/relation/query/band/analysis identity를 결박 | DECIDED |
| D02-04A20 | Scenario semantic identity에 actual-used anchor revision·geometry·predicate bytes를 포함 | DECIDED |
| D02-04A21 | birth anchor와 current revalidation proof를 분리하고 fresh proof가 historical ref를 덮어쓰지 않음 | DECIDED |
| D02-04A22 | relation flip은 universal veto가 아니며 04-owned versioned predicate가 의미를 결정 | DECIDED |
| D02-04A23 | split/merge descendant 자동 rebinding 금지; explicit 04 successor policy 없으면 ambiguous/invalid | DECIDED |
| D02-04A24 | 05는 predicate 평가만, 06은 max-over-transition-path economic risk의 claim-bound one-time proof, 08/09는 pinned historical/current refs 사용 | DECIDED |
| D02-04A25 | current Level ID/role partitions를 legacy compatibility view로 격리하고 target ref로 암묵 승격 금지 | DECIDED |
| D02-04A26 | VPVR geometry의 mark 의존을 제거하고 same structural input/different mark content invariance 강제 | DECIDED |
| D02-04A27 | D02-05 kind/capability mapping, D02-06 merge/match numbers, D02-07 query policy가 identity invariant를 완화하지 못함 | DECIDED |
| D02-04A28 | source correction을 explicit CORRECTED_FROM transition/state로 기록하고 prior revision 삭제·backdate 금지 | DECIDED |
| D02-04A29 | active structural revision과 typed terminal revision payload/digest를 분리 | DECIDED |
| D02-04A30 | composite tombstone은 all-live-member/origin assessment closure를 요구 | DECIDED |
| D02-04A31 | GeometricRelation 3값과 RelationReadiness를 분리하고 not-ready relation은 None | DECIDED |
| D02-04A32 | continuity query miss와 lineage absence를 분리하고 exact resolved successor/edge/selection rule을 proof에 결박 | DECIDED |
| D02-04A33 | continuity×successor×predicate의 total typed evaluation table과 intermediate path 검증을 적용 | DECIDED |
| D02-04A34 | 같은 semantic source의 새 execution/stage 관측은 revision이 아닌 OBSERVED_AS execution envelope로 기록 | DECIDED |
| D02-04A35 | multi-capability structure는 BARRIER 보유 시 relation compatibility를 허용하고 MAGNET/CORRIDOR 단독은 금지 | DECIDED |
| D02-04A36 | mutable store generation/stage/retry order를 birth ID seed에서 제외하고 invariant source logical coordinate만 결박 | DECIDED |
| D02-04A37 | StructureRevisionRef와 commit authority가 content digest와 lifecycle/terminal state digest를 모두 결박 | DECIDED |
| D02-04A38 | query hit의 query spec과 finalized result ref를 분리해 containing-result self-reference를 금지 | DECIDED |

D02-04 승인은 identity/revision/relation/anchor-reference 설계만 확정한다. producer family mapping, merge/match 수치,
consumer I/O fold, store/code 구현, cutover, D02-05~09 acceptance evidence, Phase 완료를 의미하지 않는다.

## 44. D02-05 질문 — 어떤 producer가 어떤 사실을 언제 발행하는가

D02-05는 숫자 임계나 merge recipe를 고르는 안건이 아니다. D02-02의 catalog/result envelope와 D02-04의
identity/lifecycle 위에 각 family의 **입력 최소권한·output taxonomy·kind/capability/origin·assessment frontier·correction
의미**를 고정한다.

1. 현행 operational producer와 enum/schema-only family를 어떻게 구분하는가.
2. profile arithmetic, persistent structural candidate, temporal special fact, dynamic overlay를 어떤 타입으로 나누는가.
3. `ASSESSED_EMPTY`, `ABSTAINED_UNJUDGED`, dependency failure를 producer/scope별로 어떻게 증명하는가.
4. swing confirmation tail, naked POC touch coverage, AVWAP anchor confirmation에서 future information을 어떻게 차단하는가.
5. position-specific liquidation과 market-wide observed liquidation evidence의 authority를 어디에 두는가.
6. D02-06 merge가 허용되는 family와 절대 merge하면 안 되는 special/dynamic output은 무엇인가.

## 45. D02-05 current-tree 사실

### 45.1 operational·partial·schema-only

- `vpvr.range_overlap`: closed candle window로 histogram·POC/VAH/VAL·HVN/LVN·shape를 계산한다
  (`profile.py:316-357`). book에는 HVN/LVN/POC만 들어가고 VAH/VAL/shape/histogram은 publication에 보존되지 않는다
  (`book.py:235-268`). 따라서 producer는 operational, profile-layer publication은 partial이다.
- `swing.confirmed_cluster`: confirmed high/low pivot을 한 가격축에서 cluster하고 두 개 이상의 서로 다른 touch bar만
  발행한다 (`swing.py:280-315`). book은 H1 이상에서만 실행한다 (`book.py:128-132,216-234`).
- `naked_poc.utc_daily`: 완전한 UTC 24-hour session만 profile epoch로 만들고 touch/coverage로
  `UNTOUCHED|TOUCHED|UNKNOWN|EXPIRED`를 산출한다 (`naked_poc.py:100-132,164-235`). 구조 candidate가 아니라
  `LevelBook.naked_pocs` 별도 fact lane이다 (`models.py:146,200-210`).
- `SESSION|ROUND|AVWAP|PROJECTED_LIQUIDATION` kind와 `liquidation_density`는 levels scope에서 enum/schema-only다
  (`models.py:38-46,75-97`). inspected runtime builder는 VPVR/SWING만 `Level`로 만든다 (`book.py:216-268`).
- `tick_size`는 validation/fingerprint에는 들어가지만 inspected levels algorithm에서 읽지 않는다 (`config.py:44,83-101`).

### 45.2 target이 봉합해야 할 operational seam

- mark가 없으면 candle-only VPVR/SWING/naked POC까지 전부 empty unusable로 사라진다 (`book.py:152-168,273-280`).
- profile `None`, swing `()`, naked POC `()`가 coverage 부족·구조 abstain·valid empty·failure를 합친다
  (`profile.py:323-332`; `swing.py:257-298`; `naked_poc.py:100-116,164-180`).
- `structure_abstained_timeframes`는 candle 부족과 sub-fee structural abstain을 같은 문자열로 합친다
  (`models.py:147-155`; `book.py:175-202`).
- swing cluster output은 모든 member/polarity ref가 아니라 newest touch/confirmation만 남긴다
  (`swing.py:162-175,294-313`; `book.py:100-124`).
- naked POC는 gap 뒤 관측된 touch를 contiguity보다 먼저 `TOUCHED`로 판정할 수 있어 provable first touch와 observed touch를
  구분하지 못한다 (`naked_poc.py:188-208`).
- VPVR failure가 swing 실행까지 막는 implicit coupling이 있다 (`book.py:186-217`). shared structural abstain은 공통 계약이지만
  profile-specific failure는 swing failure가 아니다.
- current Level metadata는 profile output을 전달하지 않고 allocation method 문자열을 hardcode한다
  (`book.py:73`; actual producer field `profile.py:354`). recipe가 바뀌면 metadata가 거짓이 될 seam이다.
- `profile_bins` 주석은 every level precision이라고 쓰지만 swing band는 pivot dispersion이며 bins를 쓰지 않는다
  (`config.py:13-17`; `swing.py:299-307`). config ownership 문구가 VPVR-only reality와 어긋난다.
- 03/04는 non-VALID book을 막고 08 일부 소비자는 DEGRADED를 계속 읽는다. raw query에는 scope readiness가 없다
  (`strategy/primitives.py:57-70`; `scenario/materializer.py:335-338`; `manage/evidence.py:342-365`;
  `query.py:169-234`).

이 분류는 current operational 상태다. 아래 target이 이미 구현·wired됐다는 뜻이 아니다.

## 46. producer family 공통 계약

### 46.1 output taxonomy 확장

```text
ProducerOutputClass
  PROFILE_LAYER
  STRUCTURAL_CANDIDATE
  SPECIAL_LEVEL_FACT
  DYNAMIC_OVERLAY_FACT
  CONTEXT_COORDINATE_SET

ProducerFamilyContract
  producer_id/version/status
  output classes / allowed payload types / max cardinality
  expected output child-scope derivation recipe
  exact input slice schema / coverage recipe / assessment frontier recipe
  allowed kind/origin/capability mapping
  merge eligibility / lifecycle recipe / correction recipe
  requiredness and failure scope / consumer surface class
```

`PROFILE_LAYER`는 histogram/value-area/shape처럼 window 전체를 설명한다. `STRUCTURAL_CANDIDATE`만 D02-06 persistent
lineage merge 입력이 된다. `SPECIAL_LEVEL_FACT`는 naked POC처럼 named temporal lifecycle을 유지하며 structural candidate로
암묵 승격하지 않는다. `DYNAMIC_OVERLAY_FACT`는 AVWAP처럼 cutoff마다 좌표가 변하는 ref이며 horizontal lineage와 merge하지
않는다. `CONTEXT_COORDINATE_SET`은 round grid처럼 결정론적이지만 단독 major 구조가 아닌 confluence input이다.

producer payload는 value-only이며 self ID/digest/relation/positional role/long-short/SL-TP verdict를 만들 수 없다. runner가
semantic ref와 execution occurrence, exact input/access/recipe/code digest, scope disposition을 stamp한다.

### 46.2 scope result와 assessment frontier

```text
ProducerScopeResult
  execution_scope
  expected_output_child_scope_keys
  output_class_results[]
    output_class / child_scope_key
    assessed_domain
      exact source coordinate range
      assessed event/bar/session identities
      assessment_frontier_ref
    unassessed_subdomains[]
      exact coordinate range / reason=CONFIRMATION_PENDING / availability condition
    disposition
      PRODUCED_NONEMPTY | ASSESSED_EMPTY | ABSTAINED_UNJUDGED |
      DEPENDENCY_DEGRADED | FAILED_UNUSABLE
    typed_reason
    payload refs / evidence graph ref / correction frontier
  aggregate_digest
```

- disposition은 execution scope 전체의 단일 상태가 아니라 **output class child scope별 assessment outcome**이다.
  `ASSESSED_EMPTY|PRODUCED_NONEMPTY`만 exact non-empty `assessed_domain`을 요구한다. 평가가 성립하지 않은 failure/abstain은
  attempted/requested domain ref와 `assessed_domain=none`을 함께 보존한다. recipe-declared confirmation tail은 해당 child scope의
  별도 `unassessed_subdomain`이며 tail 존재가 assessed center를 abstain시키지 않는다. query가 tail을 요구하면 그 부분만
  `UNJUDGED`다.
- runner/verifier는 family contract와 exact execution scope에서 `expected_output_child_scope_keys`를 독립 산출하고
  `expected == materialized == result child keys` exact-set equality, uniqueness, allowed class/payload type/cardinality를
  강제한다. typed empty/abstain/failure도 해당 child result를 생략하지 않는다. missing/extra/duplicate/undeclared child나
  wrong payload type은 producer contract violation이며 query-time empty로 세탁하지 않는다.
- incomplete history와 sub-fee unresolvable window는 `ABSTAINED_UNJUDGED`, unexpected cadence gap/misalignment는
  `DEPENDENCY_DEGRADED`이며 assessed empty가 아니다. current target은 unexpected internal hole에서 partial candidate를
  발행하지 않고 whole exact window scope를 degraded로 둔다.
- selected optional producer도 scope result를 반드시 남긴다. optional은 failure가 unrelated query를 global-block하지 않는다는
  뜻이지 silence가 허용된다는 뜻이 아니다.
- profile/swing/naked/session scope는 `producer_id + timeframe + exact window/session epoch + used-slice ref`로 구분하고,
  query requirement는 필요한 `output_class + child_scope_key`까지 지정한다.
  timeframe 문자열 하나로 모든 lineage assessment를 대표하지 않는다.
- mark는 어느 producer input에도 없다. mark 부재는 relation/query readiness만 바꾼다.

### 46.3 condition → disposition total table

| condition | assessed domain | disposition/reason | payload | retry class |
|---|---|---|---|---|
| required history가 아직 window를 채우지 못함 | none | `ABSTAINED_UNJUDGED/INSUFFICIENT_COVERAGE` | none | new coverage boundary |
| declared complete window의 cadence gap/misalignment | none | `DEPENDENCY_DEGRADED/COVERAGE_GAP_OR_MISALIGNMENT` | failure fact only | corrected dependency publication |
| malformed/non-finite/source-contract violation | none | `FAILED_UNUSABLE/INVALID_SOURCE_FACT` | failure fact only | corrected source/new stage |
| valid candles지만 flat price domain | none | `ABSTAINED_UNJUDGED/DEGENERATE_PRICE_DOMAIN` | no candidate; arithmetic facts only if valid | new semantic window |
| positive volume이 전혀 없음 | none | `DEPENDENCY_DEGRADED/NO_POSITIVE_VOLUME` | failure fact only | corrected/new source window |
| valid window range가 structural resolution floor 이하 | none | `ABSTAINED_UNJUDGED/BELOW_STRUCTURAL_RESOLUTION` | profile arithmetic may persist; structural output none | new semantic window |
| exact assessed domain에서 eligible output 0 | exact non-empty domain | `ASSESSED_EMPTY/NO_ELIGIBLE_OUTPUT` | empty typed payload | new semantic evidence |
| eligible output ≥1 | exact non-empty domain | `PRODUCED_NONEMPTY` | declared payload | semantic change/replay |
| algorithm exception/output invariant violation | attempted domain ref | `FAILED_UNUSABLE/PRODUCER_INVARIANT_FAILURE` | failure fact only | fixed code/new stage |

표의 disposition은 각 output-class child scope에 적용한다. VPVR는 profile layer와 structural candidate projection을 별도
child result로 낸다. 따라서 sub-fee valid window는 profile `PRODUCED_NONEMPTY`와 candidate
`ABSTAINED_UNJUDGED/BELOW_STRUCTURAL_RESOLUTION`을 동시에 보존하고, valid profile이지만 candidate 0이면 profile
`PRODUCED_NONEMPTY`와 candidate `ASSESSED_EMPTY`를 동시에 보존한다. swing은 insufficient/gap/sub-fee/eligible-zero 행을
적용하며 normal confirmation tail은
별도 unassessed subdomain이다. naked POC에서 requested epoch가 history horizon 밖이면 insufficient, declared covered epoch의
missing hour는 degraded, fully assessed requested epoch set에 eligible completed epoch가 0이면 assessed empty다. follow-through
gap은 fact를 없애지 않고 `touch_state=UNKNOWN` special payload를 `PRODUCED_NONEMPTY`로 발행한다.

## 47. VPVR profile family

### 47.1 input과 profile layer

```text
VpvrInputSlice
  exact closed candle refs + coverage publication
  timeframe/window bounds / source-volume unit
  profile config+recipe refs / tick-domain ref

VpvrProfileLayerPayload
  histogram/grid/price-domain + conservation residual
  POC / VAH / VAL / value-area membership
  profile shape raw facts / resolution stability
  allocation method / used-slice refs
```

profile layer는 POC/VAH/VAL/shape를 계산해 놓고 버리지 않는다. lower-timeframe 또는 tick-level source가 없을 때 candle range
overlap allocation은 실제 체결분포가 아니라 deterministic approximation임을 recipe와 uncertainty에 명시한다. external
volume-profile 자료도 profile은 **정해진 time range와 price rows**의 volume distribution이며 POC/value-area는 그 scope에
종속됨을 확인한다; 외부 정의가 현행 range-overlap 수식의 execution authority는 아니다.

### 47.2 candidate mapping

| profile output | StructuralKind | OriginFeature | capability | merge |
|---|---|---|---|---|
| local high-volume peak | `VPVR_HVN` | `PROFILE_PEAK` | `BARRIER_CANDIDATE` | D02-06 eligible |
| histogram argmax | `VPVR_POC` | `PROFILE_ARGMAX` | `MAGNET` | D02-06 eligible |
| valley between accepted peaks | `VPVR_LVN` | `PROFILE_VALLEY` | `TRANSIT_CORRIDOR` | D02-06 eligible only with kind-preserving rule |
| `VAH | VAL` | profile fact only in D02-05 | `VALUE_AREA_BOUNDARY` | none yet | not a candidate until D02-06 disposition |

POC를 volume share 1.0이라는 이유로 barrier/support/resistance로 승격하지 않는다. LVN은 corridor이지 NODE positional role이
아니다. VAH/VAL은 보존하되 이번 결정만으로 새 structural candidate를 만들지 않는다.

VPVR `ASSESSED_EMPTY`는 valid profile layer와 candidate recipe가 완전히 평가됐지만 accepted candidate가 0일 때다. candle 부족,
flat/zero-volume invalid domain, coverage gap, sub-fee range는 각각 typed abstain/failure이며 `None`으로 합치지 않는다.

## 48. confirmed swing family

```text
SwingMemberRef
  candle ref / pivot index / origin=SWING_HIGH|SWING_LOW
  touched_at / confirmed_at / available_at / correction state

SwingClusterCandidatePayload
  canonical member refs[] / distinct touch-bar refs[]
  high_count / low_count / mixed-polarity flag
  canonical band/representative coordinate
  touch count / prominence evidence / last-touch ref
  assessed_pivot_center_through / confirmation_context_tail
```

- pivot event bar 뒤 `k` closed bars가 있어야 confirmed다. `assessed_pivot_center_through = last_closed_index - k`이며 최신
  `k` bars는 confirmation context tail이지 assessed-empty 범위가 아니다.
- candidate `available_at`은 모든 member confirmation availability의 max보다 빠를 수 없다. later confirmation을 pivot event
  time으로 backdate하지 않는다.
- high/low를 같은 가격축에서 cluster할 수 있지만 origin composition과 모든 member ref를 보존한다. polarity는
  SUPPORT/RESISTANCE가 아니다.
- immutable candidate content는 touch/member refs와 evidence를 결박한다. 단순 clock advance로 증가하는 `age_bars`는
  persistent content가 아니라 observation-relative age view로 분리한다.
- shared structural-window abstain은 VPVR와 같이 적용하되 VPVR algorithm failure가 swing을 자동 suppress하지 않는다.
- fully assessed center domain에서 confirmed members를 모두 평가했으나 2-touch cluster가 없을 때만 `ASSESSED_EMPTY`다.

mapping: `StructuralKind.SWING_CLUSTER`, origin composition `SWING_HIGH|SWING_LOW`, capability
`BARRIER_CANDIDATE`, D02-06 merge eligible. touch count나 polarity만으로 MAGNET/long/short를 추가하지 않는다.

## 49. completed session reference family

`session.reference.v1`은 target `PLANNED`이며 구현 전 다음 계약을 충족해야 한다.

```text
SessionEpochRef
  venue/instrument / timezone+calendar policy
  exact open/close boundary / complete member refs / correction frontier

SessionReferencePayload
  completed high / completed low
  open / close as context coordinates
  session profile refs if separately produced
```

- completed high/low는 session close와 full coverage availability 전 발행하지 않는다. active-session developing high/low는
  persistent completed-session candidate가 아니며 01 dynamic observation으로 남긴다.
- high/low만 `StructuralKind.SESSION`, origin `SESSION_HIGH|SESSION_LOW`, capability `BARRIER_CANDIDATE`, D02-06 merge eligible다.
- open/close는 `CONTEXT_COORDINATE_SET`의 `MAGNET_CONTEXT`로만 제공하며 단독 major 승격 금지다.
- UTC/KST 문자열을 암묵 사용하지 않고 venue session policy ref를 결박한다. 24/7 crypto default는 explicit `UTC_DAILY`이며
  weekly boundary도 같은 calendar authority에서 파생한다.
- incomplete/gapped epoch는 `ABSTAINED_UNJUDGED`; valid completed epoch에 output이 없다는 상태는 허용하지 않는다.

## 50. round-number context family

`round.scale.v1`은 target `PLANNED`다. 무한 grid나 current mark 주변 N개를 structural content로 발행하지 않는다.

```text
RoundGridInput
  instrument tick/price-scale publication ref
  mark-independent observed-domain bounds ref
  round-scale recipe ref

RoundCoordinateSet
  canonical coordinates within observed domain
  scale class / tick exactness / recipe evidence
  usage=D02_07_QUERY_CONTEXT_ONLY
```

coordinate는 tick domain에 exact snap하고 동일 instrument/domain/recipe에서 결정론적이다. current mark는 query-time finite
projection에만 쓸 수 있고 candidate identity/content를 바꾸지 않는다. kind `ROUND`, origin `DECIMAL_GRID`, context semantic
`ROUND_CONFLUENCE`이며 아직 StructuralCapability를 부여하지 않는다. **단독 persistent major promotion 금지**, D02-06
candidate/merge/confluence member로도 넣지 않고 D02-07 query-time context input으로만 허용한다. 현행 inert
`tick_size`는 구현 시 authoritative instrument tick ref로 교체되거나 실제 geometry에 사용되어야 하며 fingerprint-only dial로
남기지 않는다.

## 51. anchored VWAP dynamic overlay family

AVWAP은 anchor부터 cutoff까지 누적 volume-weighted price가 변하는 **dynamic overlay**다. selected anchor에서 계산을 시작한다는
외부 정의는 typed anchor가 semantic identity의 일부여야 함을 뒷받침하지만, anchor 선택의 매매 의미는 02가 결정하지 않는다.

```text
AnchoredVwapInput
  AnchorSelectionRef
    selector authority/layer + selector policy/version
    candidate-generation spec/version + exact generation input refs
    verifier-recomputed required eligible anchor refs
    candidate anchor refs considered/excluded + typed reasons
    selection read boundary / knowledge cutoff / selected_at / available_at
    selected anchor ref / selection semantic digest
  AnchorEventRef
    anchor type / event ref / anchor_event_at
    anchor_confirmed_at / anchor_available_at / correction ref
  exact closed candle/trade slice refs from anchor through cutoff
  price-source/volume-unit/band recipe refs

AnchoredVwapOverlayFact
  anchor ref / used-slice ref / cutoff
  vwap coordinate / optional dispersion band
  event/confirmed/available clocks / content+execution digests
```

- approved anchor sources는 completed session boundary, confirmed structural event, immutable external-event publication처럼
  catalog에 typed recipe가 있는 것뿐이다. verifier는 candidate-generation spec과 exact boundary input으로 eligible universe를
  독립 재계산하고 `required eligible == considered ∪ excluded` exact-set equality와 unique/no-extra/no-omission을 강제한다.
  exclusion은 typed reason 검증을 통과해야 하고 deterministic policy가 unique winner를 만들지 못하면 `AMBIGUOUS_UNJUDGED`다.
  03/04 등 selector owner는 이 closure와 policy가 고정된 immutable `AnchorSelectionRef`를 먼저 발행하고 AVWAP runner는 selected
  anchor가 그 ref와 exact-match할 때만 실행한다.
  free-form timestamp, consumer가 직접 넘긴 anchor ref, current-price/outcome fit으로 고른 retrospective best-anchor는 금지한다.
- calculation slice는 anchor event부터 시작할 수 있지만 publication availability는 anchor confirmation/availability보다 빠를 수
  없다. swing N을 N+k에서 확정했다면 N부터 계산한 값도 N+k 전에는 소비할 수 없다.
- correction은 prior overlay를 overwrite/backdate하지 않고 explicit supersession이다.
- output은 `DYNAMIC_OVERLAY_FACT`; horizontal structure lineage/merge 입력이 아니고 positional role이나 strategy verdict를 만들지
  않는다. 03/04가 exact anchor/view ref를 사용해 의미를 결정한다.

개별 anchor가 모두 과거에 eligible했다는 사실만으로 selector가 PIT인 것은 아니다. selector read boundary 이후 가격경로를
후보 평가에 사용했거나 verifier-required eligible set과 submitted union이 exact-match하지 않으면 `AnchorSelectionRef` 자체가
invalid다. dependency graph는 `selection stage → AVWAP compute stage → later consumer stage`의 비순환 edge를 요구한다. 같은
frozen 03/04 operation이 자신이 아직 만들지 않은 overlay를 다시 입력으로 소비할 수 없다.

## 52. UTC-session naked POC special fact

naked POC는 `VPVR_POC StructuralLevel`의 alias도, NODE capability candidate도 아니다. `SPECIAL_LEVEL_FACT`로 유지한다.

```text
NakedPocEpochIdentity
  symbol / UTC-session policy / session epoch
  immutable session bounds

NakedPocProfileRevisionRef
  epoch identity / profile revision
  24 member candle refs / profile recipe+content digest / POC band digest
  correction or prior-profile edge

NakedPocLifecycleRevision
  epoch identity / exact profile revision ref / lifecycle revision / state digest
  touch_state = UNTOUCHED | TOUCHED | UNKNOWN
  eligibility_state = ELIGIBLE | EXPIRED
  coverage frontier / observed_touch_at | provable_first_touch_at
  available_at / correction or prior-state edge
```

- epoch identity, profile revision, lifecycle revision을 분리한다. 동일 session epoch의 candle/profile/band correction은 epoch
  identity를 바꾸지 않고 새 `NakedPocProfileRevisionRef(CORRECTED_FROM)`를 만든다. session boundary policy 자체가 바뀌면 새
  policy identity/epoch이며 동일 epoch correction으로 위장하지 않는다. touch/coverage recovery/expiry는 exact profile revision에
  결박된 availability 이후 새 lifecycle revision이다.
- coverage gap 앞뒤에서 later touch가 보이면 `observed_touch_at`은 보존할 수 있지만 gap prefix가 복원되기 전
  `provable_first_touch_at`이나 `TOUCHED(first)`를 주장하지 않고 `UNKNOWN`이다.
- `UNKNOWN→UNTOUCHED|TOUCHED`, `UNTOUCHED→TOUCHED`, `ELIGIBLE→EXPIRED`는 immutable transition이다. age_sessions는
  observation view다. expiry 뒤 실제 touch는 touch_state revision으로 보존하되 eligibility는 EXPIRED에서 resurrection하지 않는다.
- incomplete UTC epoch, profile abstain/failure, follow-through gap, valid no-epoch를 scope result로 구분한다. empty tuple 금지.
- strategy가 UNTOUCHED fact를 `NAKED_POC` MicroAnchor로 해석하는 것은 consumer projection이며 producer role/kind가 아니다.

| touch state | age/lifetime state | required evidence | query disposition |
|---|---|---|---|
| `UNTOUCHED` | `ELIGIBLE` | contiguous coverage through frozen frontier | `READY_ELIGIBLE` |
| `TOUCHED` | `ELIGIBLE` | provable first-touch closed-bar ref | `ASSESSED_INELIGIBLE/TOUCH_CONSUMED` |
| `UNKNOWN` | `ELIGIBLE` | coverage gap; optional observed-touch ref | `UNJUDGED/COVERAGE_UNKNOWN` |
| any touch state | `EXPIRED` | expiry recipe/frontier | `ASSESSED_INELIGIBLE/AGE_EXPIRED` |

`UNTOUCHED` without contiguous coverage, `TOUCHED` without provable first-touch ref, `UNKNOWN` carrying a provable first-touch ref는
invalid cross-product다. consumer는 eligibility axis만 읽어 magnet을 재허용할 수 없고 exact combined query disposition을 쓴다.

## 53. liquidation authority disposition

1. current `risk.projected_liquidation_price`는 position entry/qty/margin/side/MMR을 쓰는 06/08 risk fact다
   (`risk/liquidation.py:12-35`). 02 input 권한에 position/account를 추가하지 않는다.
2. `LevelKind.PROJECTED_LIQUIDATION`은 target 02 catalog에서 **REJECT/REMOVE**한다. 구현 전 transitional enum은 schema-only이며
   operational producer로 세지 않는다.
3. `LevelEvidence.liquidation_density`도 current producer가 없으므로 target structural evidence에서 제거한다.
4. current force-order cascade는 minute side/notional flow fact이지 price-density structure publication이 아니다
   (`observe/cascade.py:50-86`). 이를 `[0,1]` density나 price coordinate로 위조하지 않는다.
5. future market-wide liquidation price-density는 venue/instrument/price-bucket event refs, censored coverage, denominator,
   normalization/model uncertainty를 가진 별도 `DYNAMIC_OVERLAY_FACT` 제안부터 다시 승인받아야 한다. 단독 anchor/major candidate
   금지이며 이번 catalog에는 넣지 않는다.

## 54. producer independence·readiness·temporal handoff

- shared input/structural-window disposition은 여러 producer가 공유할 수 있다. algorithm failure는 producer-local이다.
- required/optional status와 consumer purpose가 scoped readiness를 결정한다. unrelated optional failure는 global invalid가 아니며,
  required dependency failure를 empty/clear runway로 낮추지도 않는다.
- D02-07 query는 `required ProducerExecutionScope` exact set을 선언하고 각 disposition을 total하게 fold한다.
- 같은 decision stage의 소비자는 하나의 exact query result ref를 공유할 수 있다. cross-time 소비자는 result identity를
  재사용하지 않고 아래 handoff를 지킨다. raw `LevelBookQuality`의 서로 다른 ad hoc 해석을 target에서 제거한다.
- mark-only failure는 relation readiness `UNJUDGED|UNUSABLE`; structural/profile/special producer bytes는 보존한다.

| handoff | 반드시 같음 | 반드시 별도 |
|---|---|---|
| 04 Scenario birth | query spec/requirement/scope semantic digest | birth result execution/read-boundary ref |
| 05 fresh revalidation | birth query spec/requirement semantics | fresh analysis/book/query/relation result ref + continuity proof |
| 06 risk claim | 05 proof/current result exact ref와 claim payload binding | claim/effect one-time consume identity |
| 08 journal | scenario birth ref와 current proof를 각각 exact 보존 | birth를 latest/current ref로 대체 금지 |
| 09 attribution | 당시 birth/current/decision refs | later query/revision을 historical truth로 backfill 금지 |

## 55. D02-05 catalog target

| producer | legacy runtime wiring | target catalog status | output | key invariant |
|---|---|---|---|---|
| `vpvr.range_overlap.v1` | OPERATIONAL legacy seam | ACTIVE | profile + candidate | exact window/profile context; mark-free |
| `swing.confirmed_cluster.v1` | OPERATIONAL legacy seam | ACTIVE | candidate | assessed center frontier + all member refs |
| `naked_poc.utc_daily.v1` | OPERATIONAL legacy seam | ACTIVE | special fact | epoch/profile/lifecycle split + gap-honest touch |
| `session.reference.v1` | NOT IMPLEMENTED | PLANNED | candidate + context set | completed epoch only |
| `round.scale.v1` | NOT IMPLEMENTED | PLANNED | context set | mark-independent domain; D02-07 context-only |
| `avwap.anchor.v1` | NOT IMPLEMENTED | PLANNED | dynamic overlay | typed selector+anchor; no hindsight/backdate/merge |
| `projected_liquidation.v1` | schema-only enum | NOT REGISTERED | none | position-specific authority remains 06/08 |

target status vocabulary는 D02-02의 `ACTIVE|PLANNED|RETIRED`만 쓴다. `NOT REGISTERED`는 status가 아니라 catalog 부재
disposition이다. 이 표와 §46은 D02-02 §17.1의 3-class taxonomy와 §17.3의 scope당 단일 disposition/flat payload 배열을
**D02-05 승인 시 명시적으로 supersede**해 5-class taxonomy와 child-scope result로 확장한다. 또한 D02-02 §18의 status는
유지하되 session/round/AVWAP output class와 projected-liquidation registration disposition을 supersede한다. active-set 계산
권위는 승인된 최신 catalog revision 하나뿐이며 두 표를 합치지
않는다. `PLANNED` 세 family는 D02-05 승인만으로 runtime ACTIVE가 되지 않는다. implementation+catalog+tests+consumer contract
evidence를 D02-09에서 통과한 뒤에만 active set에 들어간다. 표의 target `ACTIVE`는 승인된 catalog 의미이며 current V3 runtime
cutover 완료 주장이 아니다; legacy wiring과 D02-09 cutover evidence는 별도 축이다.

## 56. D02-05 acceptance obligations

D02-09 executable evidence에 다음을 추가한다.

1. same candle/config/coverage + changed/missing mark에서 producer/profile/special bytes 동일, relation readiness/view만 변경.
2. producer output class/kind/origin/capability/merge-eligibility mapping의 bidirectional catalog closure와 forbidden mapping reject.
3. output-class child scope별 candle shortage→INSUFFICIENT, gap/misalign→DEPENDENCY_DEGRADED, flat→DEGENERATE, zero volume→DEPENDENCY_DEGRADED,
   sub-fee→BELOW_RESOLUTION, eligible zero→ASSESSED_EMPTY, exception→FAILED_UNUSABLE exact table.
4. selected optional producer silent result 0; expected/executed/result execution-scope exact equality; family-derived expected child
   keys == materialized == result child keys, missing profile/candidate child·duplicate key·undeclared class·wrong payload type reject.
5. VPVR volume conservation, actual allocation recipe ref, exact candle slice/profile digest, POC/VAH/VAL/shape publication 보존;
   valid profile+candidate zero는 profile PRODUCED/candidate ASSESSED_EMPTY, sub-fee는 profile PRODUCED/candidate BELOW_RESOLUTION.
6. HVN/POC/LVN mapping과 POC non-barrier, LVN non-S/R; VAH/VAL candidate 자동 승격 0.
7. swing assessed center frontier가 last-closed-k이고 같은 result가 assessed center `ASSESSED_EMPTY|PRODUCED`와 tail
   `NOT_ASSESSED/CONFIRMATION_PENDING`을 동시에 보존.
8. late confirmed pivot은 confirming-bar availability 이후 발행하며 prefix output/backdate mutation 0.
9. pure-high/pure-low/mixed/same-bar dual-pivot cluster가 canonical member refs와 distinct-bar count/origin composition을 보존.
10. clock advance만으로 persistent swing content revision 증가 0; age view만 변경.
11. VPVR local failure가 shared coverage-valid swing result를 suppress하지 않고 shared structural abstain은 양쪽에 동일 적용.
12. incomplete/gapped UTC session, profile failure/abstain, no eligible epoch, unknown follow-through가 distinct naked POC scope results.
13. gap-before-observed-touch는 UNKNOWN + observed touch only; contiguity 복원 전 provable first touch 0.
14. same epoch candle/band correction에서 epoch identity 불변+profile revision 증가, lifecycle의 exact profile binding,
    touch/recovery와 touch-state/eligibility-state 2축 immutable revision graph, expired eligibility resurrection 0.
15. session completed high/low의 full epoch coverage/close availability, active-session final candidate 0.
16. round context-coordinate-set bytes가 mark·set insertion에 불변, tick exact, observed-domain bounded, D02-06 input/major promotion 0.
17. AVWAP verifier가 exact generation inputs로 eligible universe를 재계산하고 required==considered∪excluded를 강제해 omission/extra/
    duplicate/current-fit singleton 0; deterministic winner 또는 AMBIGUOUS, selection→compute→later-consumer DAG; anchor
    event/confirmed/available clock, used slice, correction과 availability backdate 0.
18. AVWAP/horizontal structure merge 0; naked POC/StructuralLevel implicit merge 0.
19. position/account input이 02 producer slice에 들어가는 case와 `PROJECTED_LIQUIDATION` output을 reject.
20. price-bucket/coverage 없는 force-order flow를 liquidation density/coordinate로 승격하는 case 0.
21. temporal handoff matrix가 04 birth result와 05 fresh result는 다르게, query requirement semantics와 exact current proof는
    요구 위치에서 같게 보존하며 08/09 latest replacement 0.
22. naked legal state cross-product/query table에서 touched/unknown/expired를 eligibility-only로 재허용하는 case 0.
23. unrelated optional degradation vs required failure를 03/04/05/08 purpose query가 동일 exact scope policy로 판정.
24. legacy operational seam, target ACTIVE/PLANNED, NOT REGISTERED family를 status/registration/fixture/catalog에서 오분류 0;
    승인된 최신 catalog revision만 active-set 권위이며 D02-02 stale output mapping과 병합 0.
25. allocation method hardcode와 profile-bins-every-level stale contract 0; actual recipe와 family-owned config만 publication에 결박.

## 57. D02-05 결정 제안표

| ID | 제안 | 상태 |
|---|---|---|
| D02-05A1 | producer output을 profile/candidate/special/dynamic/context 5개 class로 분리 | DECIDED |
| D02-05A2 | family contract가 input·coverage·frontier·mapping·merge·lifecycle·failure scope를 선언 | DECIDED |
| D02-05A3 | 모든 selected execution scope가 family-derived expected child set과 typed child result/disposition/reason/assessed-domain을 exact-match 제출 | DECIDED |
| D02-05A4 | ASSESSED_EMPTY를 exact assessed domain의 eligible output 0으로 제한 | DECIDED |
| D02-05A5 | optional producer silence를 금지하고 failure는 scoped disposition으로 보존 | DECIDED |
| D02-05A6 | structural producer input에서 mark를 금지하고 mark failure는 relation readiness에만 반영 | DECIDED |
| D02-05A7 | VPVR profile layer가 histogram/grid/POC/VAH/VAL/shape/recipe/used-slice를 보존 | DECIDED |
| D02-05A8 | HVN=barrier, POC=magnet, LVN=transit corridor mapping | DECIDED |
| D02-05A9 | POC barrier 자동 승격과 LVN support/resistance 라벨을 금지 | DECIDED |
| D02-05A10 | VAH/VAL은 profile fact로 보존하되 D02-06 전 candidate 자동 승격 금지 | DECIDED |
| D02-05A11 | profile coverage/flat/zero/sub-fee/empty/failure disposition을 분리 | DECIDED |
| D02-05A12 | swing assessed center frontier와 confirmation context tail을 명시 | DECIDED |
| D02-05A13 | swing candidate가 all member refs·high/low composition·distinct touch bars를 보존 | DECIDED |
| D02-05A14 | swing availability는 member confirmation max 이후이며 event-time backdate 금지 | DECIDED |
| D02-05A15 | swing age는 persistent content가 아닌 observation-relative view | DECIDED |
| D02-05A16 | shared structural abstain과 producer-local algorithm failure를 분리 | DECIDED |
| D02-05A17 | completed session high/low만 barrier candidate, open/close는 context coordinate | DECIDED |
| D02-05A18 | incomplete/active session을 final structural candidate로 발행 금지 | DECIDED |
| D02-05A19 | round grid를 mark-independent observed domain·tick exact·context-only로 제한하고 pre-D02-06 capability 부여 금지 | DECIDED |
| D02-05A20 | AVWAP을 typed anchor 기반 dynamic overlay로 분류하고 horizontal merge 금지 | DECIDED |
| D02-05A21 | AVWAP publication은 anchor confirmation availability보다 빠를 수 없음 | DECIDED |
| D02-05A22 | free timestamp·retrospective best anchor·correction overwrite/backdate 금지 | DECIDED |
| D02-05A23 | naked POC를 StructuralLevel/VPVR_POC alias가 아닌 SpecialLevelFact로 유지 | DECIDED |
| D02-05A24 | naked epoch identity/profile content/lifecycle revision을 분리 | DECIDED |
| D02-05A25 | gap 뒤 observed touch를 first touch로 승격하지 않고 UNKNOWN 유지 | DECIDED |
| D02-05A26 | naked touch state와 eligibility state를 분리하고 recovery/touch/expiry/correction을 immutable transition으로 기록 | DECIDED |
| D02-05A27 | EXPIRED 뒤 실제 touch는 보존하되 eligibility resurrection 금지 | DECIDED |
| D02-05A28 | position-specific projected liquidation은 06/08 소유, 02 target kind 제거 | DECIDED |
| D02-05A29 | schema-only liquidation_density를 target structural evidence에서 제거 | DECIDED |
| D02-05A30 | current force-order cascade를 price-density/coordinate로 위조 금지 | DECIDED |
| D02-05A31 | future market liquidation price overlay는 별도 source/model/coverage 승인 전 catalog 미등록 | DECIDED |
| D02-05A32 | query readiness를 producer+timeframe+window/session exact scope로 평가 | DECIDED |
| D02-05A33 | unrelated optional failure의 global block과 required failure의 clear-runway 세탁을 모두 금지 | DECIDED |
| D02-05A34 | 03/04/05/08은 versioned query requirement semantics를 공유하되 exact result ref equality는 같은 frozen decision stage로 제한하고 cross-time은 A41을 따름 | DECIDED |
| D02-05A35 | planned family는 구현·catalog·tests·consumer evidence 전 runtime ACTIVE 금지 | DECIDED |
| D02-05A36 | current inert tick_size를 authoritative instrument tick geometry ref로 교체 | DECIDED |
| D02-05A37 | output-class child scope별 disposition과 expected==materialized==result child-set closure를 적용하고 confirmation tail은 별도 NOT_ASSESSED subdomain으로 보존 | DECIDED |
| D02-05A38 | producer condition별 disposition/reason/payload/retry class를 total table로 고정 | DECIDED |
| D02-05A39 | AVWAP verifier가 eligible universe를 재계산해 submitted set exact closure·deterministic selection·acyclic stage를 강제 | DECIDED |
| D02-05A40 | naked touch×lifetime legal state와 combined query disposition을 total table로 고정 | DECIDED |
| D02-05A41 | cross-time layer는 query requirement semantics를 상속하되 birth/current result ref를 분리 | DECIDED |
| D02-05A42 | round context set을 D02-07 query input으로만 라우팅하고 D02-06 candidate/merge 입력 금지 | DECIDED |
| D02-05A43 | legacy operational wiring과 target ACTIVE/PLANNED status·NOT REGISTERED disposition을 분리하고 최신 catalog revision을 단일 권위로 사용 | DECIDED |
| D02-05A44 | actual allocation recipe와 family-owned config를 보존하고 stale hardcoded metadata/doc 계약 제거 | DECIDED |

D02-05 승인은 producer family 의미와 target catalog만 확정한다. threshold/merge numeric recipe(D02-06), query geometry
(D02-07), code/store/cutover, PLANNED producer 활성화, D02-09 executable evidence, Phase 완료를 의미하지 않는다.

## 58. D02-06 질문 — 같은 가격 구조를 어떻게 합치고 무엇을 major로 보이는가

D02-06은 producer-local peak suppression을 재설명하는 안건이 아니다. D02-05의 `STRUCTURAL_CANDIDATE` exact universe를
mark-independent canonical structures로 바꾸고, base existence와 분리된 named major projection을 만드는 계약이다.

1. band·tick·source resolution이 다른 candidate의 “동일 구조” 거리를 어떻게 계산하는가.
2. A~B, B~C, A!~C chain과 동률 partition에서 arrival order/ID winner를 어떻게 금지하는가.
3. BARRIER_CANDIDATE/MAGNET/TRANSIT_CORRIDOR의 kind·capability를 어떤 default-deny matrix로 합치는가.
4. representative coordinate와 uncertainty가 family flood·상관 duplicate·outlier에 어떻게 견디는가.
5. candidate membership과 prior committed lineage matching을 어떻게 분리하는가.
6. bounded major 탈락을 structure disappearance/tombstone으로 오해하지 않게 하는가.

## 59. D02-06 current-tree 사실

- current VPVR는 한 profile 내부 peak를 greedy suppress→raw snap→greedy remerge하고 HVN 사이 valley를 LVN으로 만든다
  (`profile.py:188-270`). rising chain에서 kept peak가 오른쪽으로 교체되며 first-to-last span을 제한하는 global partition은 없다.
- current swing은 price/bar 정렬 뒤 adjacent cluster의 arithmetic-mean gap과 merged span cap을 함께 쓴다
  (`swing.py:208-247`). producer-local chain/span 회귀는 있으나 shuffled permutation·equal economic partition ambiguity는 없다.
- current book은 timeframe별 swing/HVN/LVN/POC를 flat append하고 positional partition 뒤 price sort만 한다
  (`book.py:170-272`). cross-source/cross-TF common merge, `CanonicalStructureCandidate`, major projection은 inspected
  `levels/*.py + tests/auto_trade/levels/*.py`에서 찾지 못했다.
- `_level_id`는 symbol/timeframe/kind/price 기반이고 exact duplicate ID만 거부한다 (`book.py:36-39`, `models.py:171-186`).
  같은 물리 구조의 다른 TF/source provenance는 별개 Level로 남는다.
- VPVR band/uncertainty는 `bin/2`, swing band는 touch min/max이고 uncertainty는 `span/2`다 (`book.py:58-74,92-124`).
  tick floor, multi-resolution instability, cross-member disagreement aggregation은 없다.
- `tick_size`는 validation/fingerprint만 하고 levels algorithm은 읽지 않는다 (`config.py:44,83-101`). ATR은 swing
  prominence evidence일 뿐 merge scale이 아니며 `max_band_width` 구현 필드도 없다.
- current consumer major semantics는 일치하지 않는다. manage 일부는 VPVR_HVN만, weapon/direct traversal은 SWING까지 읽는다.
  이는 current operational seam이며 target central major projection evidence가 아니다.

## 60. frozen merge input과 단계 분리

```text
MergeInputManifest
  book_scope / analysis logical coordinate / merge stage ID
  operation_started_at / knowledge_cutoff / frozen read-boundary ref
  required ProducerExecutionScope + output-child-scope keys
  exact ProducerResult refs + child dispositions
  verifier-required eligible candidate semantic refs
  correction frontier + chosen source revision refs
  MergeScaleRef / compatibility recipe / merge recipe / code digest
  expected / submitted / materialized / consumed candidate-set digests

CandidateClusterManifest                 # current candidate-set canonicalization only
  frozen merge input ref / component refs
  valid cluster memberships / ambiguity disposition

PriorLineageMatchManifest                # committed prior structures와 별도 단계
  current canonical candidate refs / prior committed structure refs
  exact match evidence / assignment / transition disposition
```

- verifier가 producer child scope와 candidate universe를 독립 재계산하고
  `required == submitted == materialized == consumed` exact-set equality를 강제한다. optional producer도 frozen typed
  disposition 없이 silence할 수 없다.
- 모든 source/result/candidate는 `available_at <= knowledge_cutoff`, `available_at <= operation_started_at`,
  `read_boundary.acquired_at <= knowledge_cutoff`, `read_boundary.acquired_at <= operation_started_at`을 만족한다.
  `knowledge_cutoff`는 evidence-availability cutoff이며 source event time/frame은 별도 보존한다. late producer,
  late confirmation, correction은 진행 중 stage에 삽입하지 않고 새 boundary/stage에서만 재계산한다.
- merge 중 `latest` producer result, lineage head, ATR, mark를 재조회하지 않는다. same semantic duplicate ref는 idempotent
  dedup하고 같은 semantic ref의 다른 content는 `CONFLICTING_DUPLICATE`로 격리한다.
- candidate clustering, prior-lineage matching, major projection은 세 단계다. candidate member 수를 prior parent 수로 사용하지 않는다.

## 61. tick-domain canonical geometry와 compatibility matrix

모든 candidate band는 authoritative `InstrumentTickGeometryRef`로 integer tick 좌표 `(lo_tick, mid_tick, hi_tick)`를 먼저 만든다.
float decimal 반올림, producer별 snap, current mark scale을 merge 안에서 다시 계산하지 않는다.

| left/right capability | BARRIER_CANDIDATE | MAGNET | TRANSIT_CORRIDOR | special/dynamic/context |
|---|---|---|---|---|
| `BARRIER_CANDIDATE` | explicit `BARRIER_COMPOSITE.v1`만 허용 | FORBIDDEN | FORBIDDEN | FORBIDDEN |
| `MAGNET` | FORBIDDEN | exact kind `VPVR_POC↔VPVR_POC`만 | FORBIDDEN | FORBIDDEN |
| `TRANSIT_CORRIDOR` | FORBIDDEN | FORBIDDEN | exact kind `VPVR_LVN↔VPVR_LVN`만 | FORBIDDEN |
| special/dynamic/context | FORBIDDEN | FORBIDDEN | FORBIDDEN | FORBIDDEN |

`BARRIER_COMPOSITE.v1` input kind set은 `VPVR_HVN | SWING_CLUSTER | SESSION`이며 SESSION polarity는
`OriginFeature.SESSION_HIGH|SESSION_LOW`에만 있다. barrier cluster member가 1개면 original kind를 유지하고 2개 이상이면 target
`StructuralKind.COMPOSITE_BARRIER`, capability `BARRIER_CANDIDATE`를 발행한다. POC/LVN composite는 exact original kind를
유지한다. 모든 origin/member semantic ref를 보존하고 SUPPORT/RESISTANCE를 content에 만들지 않는다. capability union, 가격
근접, slowest timeframe 하나만으로 다른 matrix cell을 열 수 없다. VAH/VAL은 D02-06에서도 profile fact다.

## 62. merge scale과 full-band complete-link 계약

```text
MergeScaleRef
  InstrumentTickGeometryRef
    symbol/venue/instrument-filter publication ref
    exact positive tick rational / rounding domain+version / available_at / digest
  StructuralPriceScaleRef
    book scope / CanonicalMergeScopeRef / merge-resolution class
    precommitted structural reference-price rational # declared window/profile domain midpoint; mark 아님
    exact source/window/availability/root-closure refs
  round-trip fee-floor fraction ref
  catalog-declared merge-resolution class + ceiling # candidate set에서 사후 max 계산 금지
  admitted producer coordinate-resolution refs      # 모두 class ceiling 이하
  tau_merge_price = max(tick_price, fee_fraction * structural_reference_price, class_width_price)
  tau_merge_ticks = ceil(tau_merge_price / tick_price)
```

`CanonicalMergeScopeRef`는 symbol/book scope, admitted producer family, 좌표 window domain, merge-resolution class를
catalog에서 고정한 **base-catalog identity scope**다. 모든 candidate는 input universe 봉인 전에 정확히 한 scope에 귀속되며,
서로 다른 scope끼리는 identity merge하지 않는다. cross-scope corroboration은 base identity를 합치지 않는 D02-07 query 또는
§66 projection evidence로만 사용한다. `StructuralPriceScaleRef`는 `CanonicalMergeScopeRef + merge-resolution class`가 유일하게
정하며 candidate나 `ProfileLayerRef`가 선택하지 않는다. 따라서 named major recipe의 추가·삭제가 base merge partition/ID를
바꿀 수 없다. merge-resolution class는 catalog/manifest가 input universe 전에 고정한다. coarse candidate 하나가 candidate-set
`max resolution`을 키워 fine structure를 흡수할 수 없으며 ceiling을 넘는 candidate는 다른 predeclared scope/class의 singleton
또는 typed abstain이다. ATR은 canonical membership과 structure ID에 사용하지 않는다. historical `0.5×ATR`, `0.4%×mark`, `1.0×ATR width`는 원소스도
잠정값이었고 HTF swallowing/mark coupling 위험이 있어 승격하지 않는다. frozen structural ATR은 §66 named projection spacing에만
허용한다.

candidate band `A=[A.lo,A.hi]`에 대해:

```text
band_gap(A,B) = max(0, A.lo-B.hi, B.lo-A.hi)
cluster_span(C) = max(member.hi) - min(member.lo)
pair_compatible(A,B) = matrix_allowed
                    and max(A.hi,B.hi)-min(A.lo,B.lo) <= tau_merge_ticks
valid_cluster(C) = every distinct member pair compatible
                and cluster_span(C) <= tau_merge_ticks
```

`band_gap`은 diagnostics/witness이며 canonical admissibility는 matrix clique + integer-tick `cluster_span<=tau` 한 식이다.
equality는 허용한다. float-price와 tick-count를 같은 `max`에 넣거나 이중 ceil하지 않는다.

individual band width가 `tau_merge_ticks`를 넘으면 merge graph에 넣지 않고 valid source candidate라면
`CANONICAL_SINGLETON_OVERWIDE` base structure로 보존한다. 이는 이웃 cluster eligibility/scale을 바꾸지 않으며 major에는 §66
uncertainty ceiling과 named policy의 independent band-span ceiling을 모두 통과할 때만 eligible하다. uncertainty-expanded
interval overlap은 corroboration/ambiguity evidence일 뿐 merge 충분조건이 아니다. raw band가 실패했는데 uncertainty만 겹치면
`UNCERTAINTY_OVERLAP_KEEP_SEPARATE`다.

## 63. merge-scope-local partition과 ambiguity

1. canonical semantic ref 순서로 candidate set을 normalize하고 compatibility graph를 전체 구성한다.
2. 각 connected component에서 inclusion-maximal `valid_cluster`들을 구한다. recipe는
   semantic recipe digest에 포함된 positive-integer `max_component_candidates + max_maximal_clusters` resource bound를 선언한다.
   0/unbounded 의미는 없고 exact-at-bound는 허용하며 canonical enumeration에서 `bound+1` 존재가 증명되는 즉시 partial
   cluster/hypergraph digest 없이 resource-unusable로 끝낸다.
3. maximal valid clusters가 서로 겹치지 않으면 그 집합+남은 singleton이 canonical partition이다.
4. A~B, B~C, A!~C처럼 maximal clusters가 member를 공유하면 greedy/leftmost/lowest-ID로 고르지 않고 affected component를
   `MERGE_AMBIGUOUS_OVERLAPPING_MAXIMAL_CLUSTERS`로 발행한다. ambiguous component는 composite structure를 만들지 않으며
   member candidate refs, sorted maximal-cluster hypergraph digest, lexicographic 최소
   `(cluster_digest_left,cluster_digest_right,shared_member_semantic_ref)` witness를 보존한다. partition 전체를
   열거하지 않는다. resource bound를 넘으면 `MERGE_RESOURCE_UNUSABLE`이며 partial graph/partition을 발행하지 않는다.
   affected members는 singleton READY structure로
   우회 발행하지 않고 ambiguity quarantine에 남는다. 그 component와 교차하는 D02-07 requirement/query는 `UNJUDGED/
   MERGE_COMPONENT_AMBIGUOUS`이며 clear runway/absence로 낮출 수 없다.
5. producer completion, mapping iteration, serialization order는 digest에 영향을 주지 않는다. semantic ID는 canonical bytes의
   정렬에만 쓰며 economic partition winner가 아니다.

이 계약은 single-link chain을 막는 동시에 “complete-link라는 이름만 붙인 order-dependent agglomeration”도 막는다. current
VPVR/swing 알고리즘은 producer-local candidate formation으로 남고 common partition authority가 아니다.

## 64. representative coordinate·band·uncertainty

```text
CompositeGeometry
  member band hull = [min member.lo, max member.hi]
  family-balanced weighted-median interval in integer ticks
  canonical mid = exact half-tick rational of median interval endpoints
  uncertainty price components converted to integer ticks
    member_measurement_max_ticks = max(ceil_nonnegative(member.measurement_uncertainty_price / tick_price))
    between_member_radius_ticks = ceil((max member.mid_tick - min member.mid_tick)/2)
    resolution_instability_max_ticks = max(ceil_nonnegative(member.resolution_instability_price / tick_price))
    tick_quantization_ticks = max(ceil_nonnegative(member.coordinate_quantization_price / tick_price))
  extra_band_uncertainty_ticks = max(measurement, resolution_instability, tick_quantization)
  total_uncertainty_ticks = max(extra_band_uncertainty, between_member_radius)
  coverage/clock readiness                           # numeric max 밖의 typed disposition
```

- origin family는 producer-family 축이며 SESSION high/low polarity가 아니다. family `f`의 exact rational mass는 1이고 그 family를
  가진 unique candidate 수 `n_f`로 나눠 각 candidate에 `1/n_f`를 기여한다. multi-family candidate weight는 family 기여의 합,
  zero-family/zero/nonfinite weight는 invalid다. 같은-family correlated refs는 mass를 나눌 뿐 늘리지 않는다.
- sample coordinate는 candidate `mid_tick`. weighted-median interval은 exact rational objective
  `argmin_x Σ w_i·|x-mid_tick_i|`의 closed minimizer set이다. interval endpoints를 authority로 보존하고 canonical mid는
  `(low_tick+high_tick)/2` exact half-tick rational이다. codec은 `representative_mid_tick_numerator=low_tick+high_tick`와
  implicit denominator `2`를 schema-major에 고정한다. executable tick으로 위장하거나 parity rounding하지 않는다.
- band는 member band hull이다. coverage/clock은 readiness이지 price uncertainty가 아니다. numeric component는 모두 integer tick이며
  set inclusion에 단조인 `max/range` 식만 쓴다. candidate 수 증가, same-source duplicate, sqrt(n) 가정으로 uncertainty를 줄이지
  않는다. major spacing에서 band는 `extra_band_uncertainty_ticks`만큼 확장하고 between-member dispersion은 이미 hull에 있으므로
  이중 확장하지 않는다.
- 각 uncertainty price source는 finite nonnegative exact rational과 source ref가 필수다. absent/nonfinite/negative는
  `COMPOSITE_GEOMETRY_UNUSABLE`, exact zero는 허용한다. tick geometry revision 간에는 raw tick count를 비교하지 않고
  `uncertainty_price = uncertainty_ticks × tick_price`와 quantization price-width의 보수성만 비교한다.
- raw volume, touch count, prominence처럼 단위가 다른 family evidence를 직접 합산해 coordinate/strength를 만들지 않는다.
  canonical recipe schema에는 이러한 cross-family raw scalar score field 자체를 두지 않고, unknown field decode와 파생 합산을
  architecture/codec verifier가 거부한다.

## 65. canonical candidate에서 lineage transition으로의 handoff

- unlineaged candidate 여러 개가 한 canonical cluster인 것은 prior-lineage `MERGE`가 아니다. prior committed parent cardinality만
  transition type을 결정한다.
- prior 0→current 1은 birth, prior 1→current 1은 exact evidence에 따른 OBSERVED_AS/REVISION/CORRECTED_FROM,
  prior many→current 1은 **new ID + all parents terminal + MERGED_FROM**, prior 1→current many는 **all-new children + parent
  terminal + SPLIT_FROM**다. nearest/oldest/highest-score survivor는 없다.
- correction resolver가 source revision을 먼저 고른 뒤 cluster한다. correction-induced topology change는 correction edge와 resulting
  merge/split edges를 같은 atomic transition manifest에 보존하고 old/new candidate revision을 한 stage에 함께 넣지 않는다.
- candidate clustering 결과와 prior matching/transition을 같은 greedy pass로 계산하지 않는다. lineage-set generation,
  candidate-consumption, predecessor content/state heads와 publication append가 한 CAS transaction이다.

## 66. base structure와 named major projection

`CanonicalStructureCatalog`는 모든 READY canonical structures를 보존한다. 전역 major set은 없고 D02-01에서 결정한 각 named
profile-layer identity를 `MajorProfileLayerPolicyRef`가 하나의 canonical major projection 권위로 결박한다. 이 policy ref는
profile histogram output인 `ProfileLayerFact`와 타입·identity가 다르다. omission은
tombstone, DISAPPEARED, merge/split, candidate deletion이 아니다.

```text
MajorProjectionRecipe
  recipe ID/version/content digest / book scope / MajorProfileLayerPolicyRef
    profile_layer_id / policy schema+version+semantic digest
    one primary horizon bucket / exact admitted CanonicalMergeScopeRefs / allowed capabilities
    projection_structural_spacing_floor_ticks # positive catalog-precommitted layer value; candidate-set aggregate 아님
    layer price-scale+ATR refs
  required+optional capability strata with declared priority
  positive-integer global max_cardinality / positive per-declared-capability-stratum cap / positive per-admitted-origin-family cap
  positive max candidate/strata/family/DP-state bounds # 0/unbounded 없음; recipe digest에 포함
  brute_force_oracle_max_candidates = 12              # 전 subset exhaustive; random sampling/seed 없음
  uncertainty_quality_ceiling_ticks
  major_band_span_ceiling_ticks
  major_spacing_atr_multiplier = 1 rational
  eligibility / rank-vector / diversity / ambiguity recipe

MajorProjectionInputManifest
  projection stage ID / operation_started_at / evidence knowledge_cutoff
  frozen projection read-boundary ref # acquired_at <= knowledge_cutoff and operation_started_at
  exact committed base LevelBook publication + root analysis/dependency-closure digest
  exact MajorProfileLayerPolicyRef + required merge-scope/component disposition/quarantine refs
  typed sub-scope coverage digest: candidate universe -> component disposition -> READY structure or quarantine
  required structure/stratum refs
  exact StructuralVolatilityScaleRef for policy primary horizon
    static catalog producer authority / primary horizon / ATR period+recipe
    closed candle source/window/used-slice refs / ATR_price rational
    available_at / root-closure / content digest
  ATR source/window/used-slice refs are members of base root dependency closure # new external source ref 0
  expected / submitted / materialized / consumed component-disposition/structure/scale-ref set digests
  projection external-source root closure = exact-equal base root closure

CanonicalMajorProjectionContent          # authority=true; UI projection과 다른 타입
  MajorProfileLayerPolicyRef / exact committed base publication ref
  considered / included / excluded refs + typed reasons
  unique selected structure refs + covered capability strata
  per-stratum readiness / infeasible-or-ambiguity-or-resource disposition
  optimal objective / optimal_set_count_capped_at_2 / two canonical set-digest witnesses when ambiguous
  recipe/input/content semantic digest

MajorProjectionExecutionResult           # 실행 occurrence; content identity와 분리
  stage/read-boundary/manifest refs / execution digest

CanonicalMajorProjectionCommitReceipt    # D02-03 CommittedPublicationRef specialization
  exact CommittedPublicationRef / projection publication+content digest
  COMMITTED availability-proof sequence / publication_available_at
```

projection verifier는 `required == submitted == materialized == consumed` component-disposition/structure/stratum/scale-ref exact
closure와 projection external-source root closure의 base root closure exact equality를 강제한다. ATR source/window/used-slice는
base root closure의 member여야 하며 projection이 새 external source ref를 추가하는 경우는 0이다. named layer가 요구하는
merge scope/component와 `MERGE_AMBIGUOUS|MERGE_RESOURCE_UNUSABLE|COMPOSITE_GEOMETRY_UNUSABLE` quarantine이 교차하면 READY structure가
없다는 이유로 omission하지 않고 layer readiness를 `UNJUDGED/UNUSABLE`로 전파한다. read boundary는
`acquired_at <= projection knowledge_cutoff`와 `acquired_at <= operation_started_at`을 모두 만족해야 한다.
모든 ATR input은 closed source window와 `available_at <= projection knowledge_cutoff`, `available_at <= operation_started_at`,
read-boundary sequence inclusion을 만족해야 한다. projection start 뒤 도착한 ATR/correction/latest scale은 current stage에
삽입하지 않고 새 projection stage를 만든다.

major publication은 D02-03 §28의 `AppendPublicationRequest → PREPARED → VISIBLE → COMMITTED availability-proof`와
lineage/stage CAS를 그대로 상속한다. PREPARED/VISIBLE content나 receipt-like response는 authority가 아니며, exact
`CommittedPublicationRef`를 품은 `CanonicalMajorProjectionCommitReceipt`만 consumer/query/outbox에서 권위로 선택할 수 있다.

- 모든 거리 비교는 integer tick-count다.
  `spacing_ticks=max(projection_structural_spacing_floor_ticks,
  ceil((major_spacing_atr_multiplier×ATR_price)/tick_price))`이고 float-price와 tick-count를
  직접 `max`하지 않는다. `1.0×ATR_horizon`은 “그 horizon의 평균 true-range 한 개보다 가까운 구조는 동시에 major로 표시하지
  않는다”는 Stage-1 scale prior이지 성능 수치가 아니다. exact ATR
  source/window/cutoff/availability를 recipe에 결박하고 그 named layer의 primary horizon에서만 쓴다. Stage 2가 실데이터로 이 수치를 조정할
  수 있지만 과거 projection identity를 덮어쓰지 않는다.
- mark/current price, relation, side, entry, position, payoff, consumer/latest ATR은 eligibility/rank/spacing에 금지한다. layer
  eligibility는 structure-level `max(timeframe)`가 아니라 **MajorProfileLayerPolicyRef primary horizon을 실제 지지한 member ref**로 증명한다.
  cross-horizon structure는 각 named layer에서 독립 membership/ref를 가지며 한 layer의 ATR/spacing을 다른 layer에 재사용하지 않는다.
- max cardinality는 exact count가 아니다. 부족한 structure를 fabricate하지 않는다. 동일 structure ref는 layer에서 한 번만 선택된다.
  required capability-stratum coverage, global/per-stratum/per-family cap을 모두 만족하는 set이
  없으면 ambiguity가 아니라 `PROJECTION_INFEASIBLE`이다.
- universal per-item rank tuple은 `(independent_origin_family_count, supporting_horizon_count,
  -total_uncertainty_ticks, -band_span_ticks)`다. family-specific raw metrics와 optional resolution-stability를 cross-family scalar로
  합치지 않는다.
- uncertainty ceiling을 넘는 structure는 `UNCERTAINTY_TOO_WIDE`, layer의 `major_band_span_ceiling_ticks`를 넘는 base band는
  `BAND_TOO_WIDE_FOR_LAYER`로 먼저 제외해 다른 후보를 제거하지 않는다. 나머지 effective band는
  `[lo-extra_band_uncertainty, hi+extra_band_uncertainty]`; 0 미만·integer/domain overflow는 clamp하지 않고
  `PROJECTION_INPUT_UNUSABLE`이다. two structures conflict iff integer `band_gap < spacing_ticks`이다.
  equality는 허용하며 cross-stratum에도 같은 layer-global conflict를 적용한다.
- feasible set `S`의 exact objective는 다음 tuple을 순서대로 lexicographic maximize한다:
  `(optional-capability-stratum coverage bit-vector in declared priority, union origin-family count, union supporting-horizon count, |S|,
  sorted-desc per-item rank-tuple multiset, -sum(total_uncertainty_ticks))`.
  required capability strata는 feasible predicate라 objective에 다시 넣지 않는다. bounded interval-DP는 candidate를
  `(effective_hi_tick,effective_lo_tick,structure_semantic_ref)`로 정렬하고 각 `i`에 대해
  `p(i)=max{j<i | band_gap(j,i)>=spacing_ticks}`를 계산한다. state는
  accumulated-coverage state
  `s=(selected_count,required_mask,optional_mask,per_stratum_counts,per_family_counts,origin_union_mask,union_horizon_mask)`를 쓴다.
  base는 `F[0][zero_state]=empty`, 그 외 state는 infeasible이다. candidate `i`의 incidence를
  `(R_i,O_i,Cs_i,Cf_i,F_i,H_i)`라 할 때
  `take_i(s)=(k+1,R|R_i,O|O_i,Cs+Cs_i,Cf+Cf_i,F|F_i,H|H_i)`다. multi-family structure의 `Cf_i`는 포함된
  **모든** origin-family count를 각각 1 증가시킨다. `take_i`가 global/per-stratum/per-family cap을 모두 만족할 때만
  `F[i][s_out]=best(F[i-1][s_out], {F[p(i)][s] ∪ {i} | take_i(s)=s_out})`를 평가한다. exact objective가 같은 서로 다른
  ref-set은 한쪽을 버리지 않고
  `optimal_set_count_capped_at_2 + two set-digest witnesses`를 보존한다. semantic ref는 입력 정렬과
  set identity에만 쓰며 objective tie-break가 아니다. acceptance fixture 중 `N<=12`인 모든 case는 모든 subset을 exhaustive
  brute-force 비교하고 randomized seed/sample로 대체하지 않는다. production/fixture `N>12`는 exhaustive 주장 없이 exact recurrence
  state-trace digest, permutation/reflection/metamorphic invariant, 별도 reference implementation parity로 검증한다. state/candidate/
  strata/family bound는 exact-at-bound를 허용하고 canonical traversal에서 bound+1 존재가 증명되는 즉시 partial selected-set/objective
  digest 없이 `PROJECTION_RESOURCE_UNUSABLE`이다.
  distinct feasible sets가 exact same objective면 ID/order winner 없이 `PROJECTION_AMBIGUOUS`; included set을 권위로 발행하지 않는다.
- rank displacement/cap exclusion은 base lineage를 ACTIVE로 유지한다. consumer nearest/style/payoff는 D02-07/03/04/08에서 별도다.

## 67. D02-06 total disposition

| stage/condition | disposition | structural effect |
|---|---|---|
| frozen expected candidate set exact | `MERGE_INPUT_READY` | partition 가능 |
| invalid/missing tick·price-scale/ref, reversed/overflow band | `MERGE_SCALE_OR_GEOMETRY_UNUSABLE` | affected scope output 0 |
| missing/extra/late/conflicting candidate | `MERGE_INPUT_UNUSABLE` | current stage output 0 |
| incompatible kind/capability | `FORBIDDEN_PAIR_KEEP_SEPARATE` | 각각 보존 |
| raw band fail + uncertainty overlap | `UNCERTAINTY_OVERLAP_KEEP_SEPARATE` | 각각 보존 |
| valid candidate width>tau | `CANONICAL_SINGLETON_OVERWIDE` | merge graph 제외, base singleton 보존 |
| unique non-overlapping maximal clusters | `CANONICAL_PARTITION_READY` | composite+singleton 후보 |
| overlapping maximal clusters | `MERGE_AMBIGUOUS` | affected composite/singleton READY 0; competing sets 보존, intersect query UNJUDGED |
| component/maximal-cluster resource bound 초과 | `MERGE_RESOURCE_UNUSABLE` | affected component partial output 0 |
| invalid/zero family mass or median/uncertainty unit failure | `COMPOSITE_GEOMETRY_UNUSABLE` | affected cluster output 0 |
| prior-lineage match ambiguous | `LINEAGE_AMBIGUOUS` | transition/commit 0 |
| required stratum 존재 + eligible/feasible coverage 0 | `PROJECTION_INFEASIBLE` | base catalog 불변; authoritative included set 0 |
| required stratum 0 + major eligibility empty | `PROJECTION_ASSESSED_EMPTY` | base catalog 불변 |
| unique bounded optimal major set | `PROJECTION_READY` | membership view만 발행 |
| eligibility nonempty이나 required strata/cap predicate feasible set 0 | `PROJECTION_INFEASIBLE` | base catalog 불변; authoritative included set 0 |
| distinct feasible sets의 exact objective 동률 | `PROJECTION_AMBIGUOUS` | authoritative included set 0 |
| invalid/missing/stale/late ATR·tick·layer ref, invalid recipe/raw cross-family scalar, effective-band under/overflow | `PROJECTION_INPUT_UNUSABLE` | partial included set 0 |
| DP state/resource bound 초과 | `PROJECTION_RESOURCE_UNUSABLE` | partial included set 0 |

global `LevelBookQuality` 하나로 위 상태를 합치지 않는다. merge component·lineage scope·projection stratum마다 typed result를
보존하고 D02-07 query가 필요한 scope를 명시한다. unaffected merge component/layer는 shared candidate·scale·provenance dependency가
없고 exact sub-scope closure가 증명될 때만 계속 발행할 수 있다. required scope가 ambiguous/unusable component와 교차하면 부분
READY를 global clear/empty로 승격하지 않는다.

projection disposition precedence는 `input/recipe/geometry validation → eligibility exclusions → required-stratum feasibility →
optional-only empty → optimization uniqueness/resource` 순서의 total function이다. 앞 단계가 unusable이면 뒤 단계의 empty/ready로
낮추지 않는다.

## 68. D02-06 acceptance obligations

D02-09 executable evidence에 다음을 추가한다.

1. producer completion/map/set/candidate input 전 permutation에서 manifest, partition, composite bytes/digest 동일.
2. late optional result·correction·latest lineage head가 frozen stage에 삽입되는 case 0; 새 boundary에서만 새 publication.
3. expected/submitted/materialized/consumed candidate semantic-ref set exact equality와 duplicate conflict reject.
4. same candidates + changed mark/current price/side/entry/position/consumer ATR에서 merge/catalog/major bytes 동일.
5. exact rational tick geometry와 price→tick rounding domain; gap/span==tau equality; geometry revision 간 raw tick-count 비교 0,
   `uncertainty_ticks×tick_price`와 quantization price-width 보수성·source ref 보존.
6. approved kind×capability exhaustive fixture; SESSION kind+HIGH/LOW origin, multi-member barrier=`COMPOSITE_BARRIER`;
   singleton barrier original kind 보존; POC+HVN, LVN+barrier, special/dynamic/context merge 0.
7. A~B,B~C,A!~C와 symmetric equal-distance component가 모든 permutation에서 같은 scope-local maximal-cluster hypergraph digest와
   lexicographic witness; positive bound exact-hit 허용, bound+1은 partial enumeration/digest 0.
8. uncertainty-expanded overlap만 있는 far raw bands merge 0.
9. zero/singleton/all-overwide/mixed-overwide와 span==tau 경계; overwide singleton 보존·이웃 제거 0; unique maximal cluster의
   span≤tau, all pair compatibility, member hull/refs/origin composition 보존.
10. VPVR rising peak chain이 producer-local로 distinct complete-link components를 삭제하지 않는 target adapter fixture.
11. exact rational family mass, multi-family incidence, zero-family reject, weighted-median minimizer interval과
    `mid_tick_numerator/2` codec round-trip; translation/reflection·family flood/outlier/duplicate/permutation invariance.
12. coverage/clock은 numeric uncertainty 밖의 readiness; 각 price-rational component의 ceil/zero/negative/nonfinite/half-tick fixture,
    extra-vs-dispersion 식, central-member 추가·family renormalization·resolution instability에서 price-width 비감소,
    independence 없는 shrink와 hull double expansion 0.
13. unrelated far/coarse-resolution/incompatible candidate 삽입이 다른 merge scope/resolution class/component membership/digest를
    바꾸지 않으며, named `MajorProfileLayerPolicyRef` recipe의 추가·삭제도 base merge publication bytes를 바꾸지 않음.
14. unlineaged N members→1 cluster가 prior-lineage MERGE로 오분류되지 않음.
15. prior 2→1 new ID/all-parent terminal, prior 1→2 all-new children, ambiguous match nearest-survivor 0.
16. correction-induced topology가 CORRECTED_FROM+merge/split edge를 atomic 보존하고 pre-availability prefix byte-identical.
17. concurrent merge/split/tombstone CAS에서 whole manifest winner 1, partial parent terminal/child birth 0.
18. horizon stratum은 실제 supporting member refs로 증명하며 slowest provenance 하나의 major promotion 세탁 0.
19. fewer-than-cap fabricate 0; multi-family candidate는 모든 family cap을 각 1 소비; same-layer duplicate ref 0;
    required stratum+eligible 0 또는 positive caps/spacing 아래 required coverage set 0은 INFEASIBLE, semantic cap 0은 invalid
    recipe/PROJECTION_INPUT_UNUSABLE, required 0+eligible 0만 ASSESSED_EMPTY; full-band+extra-u spacing에서 gap==spacing 허용,
    u==ceiling 허용, band-span ceiling 초과는 candidate-local exclusion.
20. exact accumulated-state/take/skip recurrence와 set-objective; 모든 N≤12 fixture는 all-subset brute-force parity,
    N>12는 state-trace digest+metamorphic+reference parity; origin/horizon union mask 보존, equal objective distinct set은
    count-capped+witness를 남기고 ID/order winner 0,
    INFEASIBLE/AMBIGUOUS/RESOURCE_UNUSABLE 분리.
21. rank displacement/cap omission 후 base structure ACTIVE, tombstone/lineage revision 0.
22. major projection uses catalog-owned exact frozen ATR horizon ref와 policy-owned structural spacing floor;
    missing/stale/nonfinite/latest/consumer/cross-horizon/candidate-set-derived spacing substitution reject; read-boundary acquired-at/start
    inequality, projection external-source closure==base root closure, ATR refs의 base-closure membership, new external source 0.
23. authority=true `CanonicalMajorProjectionContent/CommitReceipt`와 authority=false UI projection 타입 분리;
    PREPARED/VISIBLE authority 0, D02-03 COMMITTED availability-proof 상속, base catalog와 projection serialization/hash stability,
    projection cannot mutate base bytes.
24. current producer-local tests는 보존하되 common merge·major acceptance로 오인하지 않는 architecture fixture.
25. required merge-component disposition/quarantine→READY structure typed coverage closure; ambiguous/unusable member가 singleton READY/base
    major/query로 누출되지 않고 intersect layer/query가 UNJUDGED/UNUSABLE, clear runway 0.
26. projection ATR의 post-start/post-cutoff/future-window/late-correction 주입 reject와 structure+scale-ref exact closure.
27. 두 named `MajorProfileLayerPolicyRef`가 같은 base catalog를 써도 semantic identity/admitted merge scopes/recipe/membership/readiness/
    publication이 격리되고 producer `ProfileLayerFact`와 혼동·global major set 0; Stage-2 수치 변경은 새 recipe/publication이며 과거
    projection bytes를 덮어쓰지 않음.
28. invalid/missing tick/price/ATR ref, source/effective reversed·underflow·overflow band, zero weight, unit mismatch, cross-family raw
    volume/touch/prominence scalar 합산이 total reject/disposition을 갖고 clear/empty 세탁 0.

## 69. D02-06 결정 제안표

| ID | 제안 | 상태 |
|---|---|---|
| D02-06A1 | merge 전에 exact producer child scope/result/candidate universe와 read boundary를 manifest로 봉인 | DECIDED |
| D02-06A2 | expected=submitted=materialized=consumed candidate-set exact closure | DECIDED |
| D02-06A3 | late producer/correction/latest read는 current stage 삽입 금지, 새 stage에서만 재계산 | DECIDED |
| D02-06A4 | candidate clustering·prior-lineage matching·major projection을 별도 단계로 분리 | DECIDED |
| D02-06A5 | 모든 candidate band를 authoritative integer tick domain으로 canonicalize | DECIDED |
| D02-06A6 | BARRIER_CANDIDATE/MAGNET/TRANSIT_CORRIDOR 승인 enum 기반 default-deny matrix 적용 | DECIDED |
| D02-06A7 | multi-member barrier는 COMPOSITE_BARRIER kind, SESSION kind와 HIGH/LOW origin을 분리 | DECIDED |
| D02-06A8 | POC exact-kind magnet, LVN exact-kind corridor 외 merge 금지 | DECIDED |
| D02-06A9 | special/dynamic/context와 VAH/VAL profile fact는 merge input 금지 | DECIDED |
| D02-06A10 | canonical merge scope+resolution class가 precommit한 scale에서 tau_ticks=ceil(max(tick,fee,class width)/tick), candidate-set max·major-layer policy·mark·ATR 금지 | DECIDED |
| D02-06A11 | integer-tick compatibility clique + cluster span≤tau를 canonical complete-link 식으로 사용 | DECIDED |
| D02-06A12 | overwide canonical singleton 보존, merge graph/이웃 scale 불변, uncertainty overlap만으로 merge 금지 | DECIDED |
| D02-06A13 | 각 canonical merge scope의 bounded maximal-cluster hypergraph를 사용하고 greedy arrival-order/partition enumeration 금지 | DECIDED |
| D02-06A14 | overlapping maximal clusters는 competing sets를 보존한 typed MERGE_AMBIGUOUS이며 member singleton/query 우회 금지 | DECIDED |
| D02-06A15 | semantic ID는 정렬용일 뿐 economic partition winner로 사용 금지 | DECIDED |
| D02-06A16 | exact rational family mass로 origin-family-balanced weighted-median minimizer set 계산 | DECIDED |
| D02-06A17 | median interval과 exact half-tick rational mid 보존, executable tick 위장·hull 밖 representative 금지 | DECIDED |
| D02-06A18 | band hull, extra uncertainty, disagreement radius, coverage readiness를 단위별 분리하고 동일 tick geometry 안에서 max/range 비감소 | DECIDED |
| D02-06A19 | evidence 수·상관 duplicate·sqrt(n)으로 uncertainty 자동 축소 금지 | DECIDED |
| D02-06A20 | cross-family raw volume/touch/prominence 직접 합산 score 금지 | DECIDED |
| D02-06A21 | candidate member cardinality와 prior committed parent cardinality 분리 | DECIDED |
| D02-06A22 | many→1 new ID/all-parent terminal, 1→many all-new child identity 유지 | DECIDED |
| D02-06A23 | correction-induced topology가 correction+merge/split edge를 atomic 보존 | DECIDED |
| D02-06A24 | base catalog와 named MajorProfileLayerPolicyRef별 authority=true canonical major publication, authority=false UI view를 분리 | DECIDED |
| D02-06A25 | major omission/rank displacement를 tombstone·DISAPPEARED로 해석 금지 | DECIDED |
| D02-06A26 | MajorProfileLayerPolicyRef가 identity·admitted merge scopes·primary horizon·capability strata·global/per-stratum/per-family cap을 결박 | DECIDED |
| D02-06A27 | spacing_ticks=max(policy structural floor,ceil(1.0×ATR_price/tick)), catalog ATR authority·projection PIT·exact closure 결박 | DECIDED |
| D02-06A28 | mark·relation·side·entry·position·payoff·consumer/latest ATR의 major authority 금지 | DECIDED |
| D02-06A29 | horizon eligibility는 실제 same-stratum supporting member refs로 증명 | DECIDED |
| D02-06A30 | universal item rank와 exact set-level lexicographic objective를 분리하고 raw family metric 합산 금지 | DECIDED |
| D02-06A31 | layer-global effective-band spacing과 uncertainty/band-span ceiling을 적용하고 wide 후보가 타 후보를 제거하지 못함 | DECIDED |
| D02-06A32 | bounded DP/brute-force parity, feasible 0·equal optimum·resource 초과를 각각 INFEASIBLE/AMBIGUOUS/UNUSABLE로 분리 | DECIDED |
| D02-06A33 | max cardinality는 exact count가 아니며 부족한 major fabricate 금지 | DECIDED |
| D02-06A34 | component·lineage·projection-stratum typed disposition을 global quality로 뭉개지 않음 | DECIDED |
| D02-06A35 | current VPVR/swing clustering은 producer-local regression이지 common merge authority가 아님 | DECIDED |
| D02-06A36 | Stage 2 spacing 수치 조정은 새 recipe/publication이며 과거 projection identity overwrite 금지 | DECIDED |

D02-06 승인은 canonical merge·representative·uncertainty·major projection 설계만 확정한다. D02-07 query geometry,
code/store/cutover, current consumer migration, D02-09 executable evidence, Phase 완료를 의미하지 않는다.

# D02-07 — query geometry·consumer handoff 설계

## 70. 이번 결정 질문

1. 같은 committed catalog를 point·band·directed path 기준으로 질의할 때 관계를 어떤 exact interval 규칙으로 판정하는가?
2. hit 0이 진짜 `ASSESSED_EMPTY`인지, 아직 판단할 수 없는 quarantine·ambiguity·PIT·resource 실패인지 어떻게 구분하는가?
3. nearest·top-K·interval 결과에서 의미 tie와 resource cutoff를 ID/입력순서 winner 없이 어떻게 total disposition으로 만드는가?
4. 02가 반환할 구조 사실과 03 방향·04 entry/SL/TP/invalidation·08 manage 정책의 소유권을 어디서 자르는가?
5. 03→04→05→08→09가 실제 사용한 structure/query revision을 어떻게 잃지 않고 증명하는가?

## 71. current-tree 출발점과 처분

| current surface | 판정 | target disposition |
|---|---|---|
| `nearest_support/resistance` | operational; build-mark role+mid 비교, raw `Level|None` | typed point/band relation query로 대체 |
| `levels_between` | operational in 08; mid inclusive | exact interval/path predicate로 대체 |
| `invalidation_candidates` | implemented+tested; inspected production consumer 0 | side-neutral before/after adapter로만 이관 |
| 03/04 raw partition traversal | operational | generated consumer binding+durable query ref로 cutover |
| 08 latest snapshot rebuild | operational | birth/current pinned publication 두 축으로 교체 |
| UI raw slice | operational display | `authority=false` projection으로 제한 |

current helper의 결정론·filter regression은 보존한다. 그러나 raw in-memory book, build-mark frozen role, midpoint-only relation,
`None`, 입력순서 tie, latest snapshot rebuild는 target query authority가 아니다. D02-02 consumer catalog, D02-03 durable
availability, D02-04 relation/query identity, D02-06 merge/major publication을 확장하며 평행 authority를 만들지 않는다.

## 72. query invocation authority

모든 authority=true 질의는 semantic commitments와 실행 envelope를 분리해 먼저 commit한다.

```text
LevelQuerySemanticInput
  consumer_binding_ref              # generated callsite/version/purpose/query family
  canonical_catalog_publication_ref # exact COMMITTED content, latest 금지
  optional_major_projection_ref     # spec가 요구할 때만 exact COMMITTED ref
  reference_input                    # NoReference | PinnedReference tagged union
  merge_component_disposition_refs / quarantine_closure_ref
  lineage_closure_ref / projection_disposition_ref
  expected_native_ref_universe_digest
  query_recipe_ref / code_ref / resource_policy_ref
  query_root_closure                # catalog root ∪ approved reference-fact root

QueryInvocationExecutionEnvelope
  invocation_id / stage_instance_id / operation_started_at / knowledge_cutoff
  frozen_read_boundary_ref / reference_boundary_inclusion_proof
  semantic_input_digest / attempt / execution_resource_receipt

QueryRunnerResultReceipt
  semantic_input_digest / execution_envelope_ref
  submitted / considered / matched / returned / excluded set digests
  semantic_result_digest
  durability = SHARED_PENDING | SHARED_COMMITTED(result_ref) | ATOMIC_PENDING

QueryConsumerReceipt
  durability = SHARED_COMMITTED(result_ref) | ATOMIC_EMBEDDED(decision_embedded_result_ref)
  consumer_decision_ref / actual_used_level_query_hit_refs
  consumed_native_ref_set_digest
  consumed_structure_revision_refs # structural variant에서만 required
```

- manifest 이후 late structure/correction/ATR/mark 삽입과 `latest` 재조회는 current invocation을 바꾸지 못한다.
- anonymous reference literal 값만으로는 authority가 없다. reference coordinate는 authority type, source/derived publication ref,
  content digest, event/available clocks, producing stage/read boundary와 transitive dependency closure를 가진다.
  D02-03 `RelationFreshnessPolicy`와 typed mark publication 계약을 상속해
  source publication/derived-artifact recipe, event/available clock, root/dependency closure, frozen-boundary inclusion을 모두 증명한다.
  caller가 post-cutoff mark·band·path를 literal로 포장하면 `UNUSABLE`이며 result를 계산하지 않는다.
- `available_at <= knowledge_cutoff <= operation_started_at`이어야 한다. query root는 catalog root와 승인된 committed
  reference-fact root의 DAG union이며 query 실행 중 신규 raw fetch/source는 0이다. 동일 좌표라도 publication/closure가 다르면 다른 input이다.
- precommit은 expected universe만 소유한다. submitted/considered/returned/excluded는 runner receipt, actual-used/consumed는 consumer
  receipt가 소유한다. native namespace `U`(structural refs+quarantine proof nodes 또는 selected non-structural class native refs)에 대해
  `expected= submitted = considered = U`; 각 filter 단계는 `retained ⊎ excluded = prior retained`; `matched ⊎ predicate_excluded =
  final retained`; `returned ⊎ selection_excluded = matched`; `actual_used ⊆ returned`; `consumed_native_refs = native_refs(actual_used)`이다.
  `⊎`는 disjoint union이며 각 식은 count+canonical set-digest equality를 가진다. quarantine proof nodes는 별도 tagged namespace이고
  returned/consumed native fact로 세탁되지 않는다. non-ready result는 partial authority set 0과 full witness closure를 남긴다.
- runner는 semantic result digest까지만 만들 수 있다. shared path만 COMMITTED result ref를 runner 이후 얻고, atomic path의 durable ref는
  consumer decision same-transaction commit에서 처음 생성된다.
- result authority는 **공유 durable COMMITTED result** 또는 **consumer decision과 atomic embed** 중 정확히 하나다.
- PREPARED·VISIBLE·in-memory object는 consumer/effect/learning authority가 아니다.
- 02 query에는 side·long/short·entry·SL·TP·payoff·risk·breakout/reclaim verdict 필드를 두지 않는다.

## 73. exact reference geometry와 interval algebra

authoritative structural band는 integer tick의 **closed interval `[lo, hi]`** 이다. reference input은 다음 tagged union이다.

```text
RationalTick(numerator, positive_denominator)              # reduced exact rational, snap 금지
PointReference(RationalTick)
ClosedBandReference(lo, hi)                                # lo <= hi
IntervalReference(lower, upper, left_closed, right_closed)
DirectedPathReference(start, end)                          # 방향 보존 + normalized closed envelope

ReferenceInput =
  NoReference                                              # geometry/source/clock/root fields 전부 absent
  | PinnedReference(geometry, authority_type, source_or_derived_publication_ref,
                    content_digest, event_at, available_at, producing_stage_ref,
                    read_boundary_ref, transitive_dependency_closure_ref)
```

`IntervalReference`는 lower<upper 또는 lower==upper를 허용한다. lower==upper인데 어느 한쪽이라도 open이면 유효한 empty
domain이다. lower>upper는 `INVALID_SPEC`이다. `DirectedPathReference`는 start/end를 lower/upper로 둔갑시키지 않고 방향과
normalized envelope를 둘 다 보존한다.

integer input은 denominator=1이고 D02-06 half-tick/decimal derived coordinate는 common-denominator exact compare를 사용한다.
executable tick으로 snap/round해서 relation을 바꾸지 않는다.

closed structure `B=[a,b]`, nonempty reference `R=(L,U)`와 endpoint flags에 대해 `b<L` 또는 `b=L && left_open`이면 BELOW,
`a>U` 또는 `a=U && right_open`이면 ABOVE, 그 외 OVERLAPS다. overlap shape precedence는 `EQUAL` → strict
`STRUCTURE_WITHIN_REFERENCE` → strict `STRUCTURE_CONTAINS_REFERENCE` → closed-boundary singleton intersection `EDGE_CONTACT` →
`PARTIAL`이다. contained/representative predicates도 같은 equality/openness를 쓴다. empty reference domain은 relation query에서
`ReferenceDomainDisposition.EMPTY`다. `RELATE_REFERENCE`는 `ASSESSED_EMPTY(reason=EMPTY_REFERENCE_DOMAIN)`이며 relation hit 0,
filter도 같은 status/reason이다. 이 reason은 clear-runway/structure-absence로 consume할 수 없고 consumer action은 `ABSTAIN|REJECT`다.
오직 nonempty domain의 `ASSESSED_EMPTY(reason=ASSESSED_SCOPE_NO_MATCH)`만 assessed 구조 부재다.

각 hit는 raw `lo/hi`, exact representative numerator/2, D02-06 extra-u가 반영된 effective `lo/hi`, signed lower/upper gap과
named exact distance를 함께 보존한다. point p의 signed gaps는 `lo-p, hi-p`, set minimum distance는 overlap이면 0, 아니면
가까운 endpoint exact gap이며 outer distance는 먼 endpoint gap이다. band/interval은 exact set-distance를 쓰고 directed path는
up=`max(0, band.lo-start)`, down=`max(0, start-band.hi)` first-contact key를 기본으로 하되 start-overlap=0이다.
same first-contact는 semantic tie다. stationary path(start=end)는 point query 의미를 사용한다. raw relation과 effective uncertainty relation은 별도 필드이며 total uncertainty로
hull을 두 번 팽창시키지 않는다. 02는 어떤 edge가 stop/target인지 선택하지 않는다.

## 74. 단일 typed query family

weapon/consumer별 함수 대신 한 `LevelQuerySpec` tagged union이 다음 family를 제공한다.

1. `RELATE_REFERENCE` — point/band/path에 대한 모든 structure relation.
2. `FILTER_BY_RELATION` — BELOW/ABOVE/OVERLAPS와 intersection shape filter.
3. `INTERVAL_STRUCTURES` — `BAND_INTERSECTS | BAND_CONTAINED | REPRESENTATIVE_IN`을 명시.
4. `DIRECTED_PATH_STRUCTURES` — start→end 방향 순서와 normalized-envelope 교차를 함께 반환.
5. `BAND_STRICTLY_BEFORE | BAND_STRICTLY_AFTER` — legacy invalidation helper의 side-neutral 기하 primitive.
6. `CONTACTS_REFERENCE` — raw/effective contact를 별도 지정.
7. `CORRIDOR_INTERSECTS` — `TRANSIT_CORRIDOR` capability만 허용.
8. `MAJOR_LAYER_MEMBERS` — exact `MajorProfileLayerPolicyRef` publication membership.
9. `EXACT_STRUCTURE_REFS` — 이미 pinned된 refs의 current proof 조회.

모든 family는 required-field matrix를 가진다. relation/interval/path family는 `PinnedReference`, membership/exact-ref family는
`NoReference`를 요구한다. mixed sentinel/source field state는 codec에서 `INVALID_SPEC`다. 공통 selection clause는 다음과 같다.

```text
selection_mode = ALL | SINGLE_BEST | TOP_K_WITH_TIES
rank_recipe_ref / relation_side_eligibility / distance_basis = RAW | EFFECTIVE
requested_k                 # TOP_K에서만 positive
hard_max_hits / max_matches # requested_k와 별도
```

K=0, TOP_K 외 K, K>hard max는 `INVALID_SPEC`다. `ALL`도 resource bound를 우회하지 않는다.

output class는 `STRUCTURAL_CATALOG | PROFILE_FACT | SPECIAL_FACT | DYNAMIC_OVERLAY | CONTEXT_COORDINATE` 중 정확히 하나이며
default-deny다. class 간 union은 금지한다. LVN corridor, POC magnet, naked POC special fact, AVWAP dynamic overlay, round-number
context를 barrier S/R로 세탁하지 않는다. legacy `invalidation_candidates(side, entry_band)`는 04가 side를 해석해 위
before/after query를 구성하는 compatibility adapter일 뿐 target authority가 아니다.

result hit는 `LevelQueryHit = StructuralQueryHit | ProfileFactHit | SpecialFactHit | DynamicOverlayHit |
ContextCoordinateHit` tagged union이며 각 class의 native publication/fact/version/readiness refs를 가진다. structure lineage 필드를
special/dynamic/context fact에 억지로 채우지 않는다.

## 75. query universe·readiness·quarantine dominance

query universe는 committed publication의 eligible refs와 모든 관련 merge component·quarantine·projection disposition exact closure다.
결과 status는 다음 closed enum이다.

```text
READY_NONEMPTY | ASSESSED_EMPTY | UNJUDGED | AMBIGUOUS | AMBIGUOUS_AT_CUTOFF | INFEASIBLE |
DEGRADED | UNUSABLE | RESOURCE_UNUSABLE | INVALID_SPEC | UNAUTHORIZED
```

오직 nonempty reference domain의 `ASSESSED_EMPTY(reason=ASSESSED_SCOPE_NO_MATCH)`만 구조 부재를 뜻한다. `DEGRADED`는 required coverage/dependency가 일부 결손이지만 승인된 degraded
query policy가 의미 있는 제한 결과를 정의한 경우에만 가능하며, hit 0은 absence/clear runway가 아니다. policy가 없거나 required
predicate를 판정할 수 없으면 `UNJUDGED` 또는 `UNUSABLE`이다. required major projection이 ambiguous/infeasible/unusable이면 base catalog로 fallback하지
않는다. interval/path predicate와 교차할 수 있는 unresolved quarantine envelope는 `UNJUDGED`를 만든다. exact disjoint proof가 있는
quarantine만 typed exclusion으로 제외할 수 있다.

nearest에서 unresolved component의 optimistic candidate set은 `{모든 maximal valid-cluster hull} ∪ {그 ambiguous component의
모든 raw member singleton band}`에 query capability/output-class/raw-effective predicate를 먼저 적용한 집합이며, 또는 그 집합 전체에
대한 증명 가능한 lower bound다. feasible cover/member가 없으면 typed exclusion한다. 이 optimistic minimum distance가 selected best보다 작거나 **같으면** `UNJUDGED`; strict greater일 때만
결과에 영향 없음을 증명한다. best가 없고 eligible unresolved가 하나라도 있으면 `ASSESSED_EMPTY`가 아니다. optional dependency 실패는
predicate와 exact disjoint임이 증명될 때만 결과를 막지 않는다. 판정 순서는 authority/spec → source closure → required dispositions →
**bounded complete universe evaluation(resource failure가 incomplete semantic 판정보다 우선)** → predicate/optimistic quarantine →
semantic rank/tie → result다. prefix에서 tie/unique winner를 봤어도 bound+1이면 `RESOURCE_UNUSABLE`이다.

## 76. hit·ordering·tie·resource 계약

각 tagged `LevelQueryHit`은 native fact/structure version/content refs, capability/output class, raw/effective geometry, exact relation/intersection shape,
`DistanceFacts(signed_lower_gap, signed_upper_gap, set_min_distance, optional_outer_distance, optional_first_contact)`, semantic rank tuple,
admitted/excluded reason refs를 가진다. family required-field matrix가 applicable distance facts를 고정한다. semantic rank는 승인된 geometry·capability·quality만 쓰며
ID는 canonical serialization 정렬 외 economic winner에 사용하지 않는다.

- single winner query의 equal semantic optimum은 `AMBIGUOUS`, winner 0이다.
- top-K cutoff가 tie group을 자르면 group 전체가 precommitted max 안에 들어갈 때만 함께 반환한다. 아니면
  `AMBIGUOUS_AT_CUTOFF`, partial ID subset 0이다.
- `max_considered/max_matches/max_hits/max_bytes/max_work`는 positive 값으로 semantic input에 선결박한다. considered는 admitted
  READY refs+quarantine proof nodes, matched는 predicate 통과 preselection 전체, returned는 selection 이후, bytes는 excluded/witness를
  포함한 canonical full result bytes다. work-unit recipe도 versioned ref로 고정한다.
- exact bound는 유효하다. bound+1은 `RESOURCE_UNUSABLE`, authority partial result 0이다.
- decision-authoritative result는 bounded full-set이며 pagination/truncation 0이다. UI page는 `authority=false`, 원 result digest,
  page recipe, omission manifest를 포함한다.

## 77. durable result와 identity

`LevelQueryResultContent`는 `LevelQuerySemanticInput` digest, query/reference/catalog semantic refs, status,
exact considered/matched/returned/excluded ref sets, quarantine·ambiguity
witnesses, counts/set digests, full hit contents를 가진다. semantic content digest와 execution envelope(attempt, latency, host)는 분리해
hash cycle을 만들지 않는다. invocation/stage/start/read-boundary/full execution-manifest ref는 semantic content에 들어가지 않는다.
같은 semantic input의 새 invocation은 semantic digest가 같고 execution digest만 다르다. authority/result/reference/catalog 의미 입력
변화는 새 identity다.

consumer는 durable `LevelQueryResultRef`와 실제 선택한 tagged `LevelQueryHitRef`를 함께 저장한다. structural geometry decision만
그 variant 내부의 `StructureQueryHitRef`를 요구한다. positive actual-use에서만 hit refs가 nonempty이고 empty/abstain/reject receipt는
`()`. shared publication이면 COMMITTED receipt
후, atomic embed면 consumer decision commit과 같은 transaction에서만 usable하다. 두 경로를 혼합하거나 in-memory result를 나중에
추정 복원하지 않는다.

## 78. 02 사실과 downstream 정책 경계

- **02:** structure/capability, raw+effective geometry, relation, distance, readiness, query proof.
- **03:** 방향·break/reclaim/sweep 해석과 `StrategyOpinion` evidence.
- **04:** entry zone, actual-used anchor, invalidation/SL/TP 후보 선택과 buffer policy.
- **05:** D02-04 `StructuralAnchorRef` birth anchor 보존과 `StructuralAnchorRevalidationProof` current continuity proof. 구조를 재선택하지 않는다.
- **06:** risk claim이 참조한 exact query/hit proof. query를 대신 실행해 geometry를 재해석하지 않는다.
- **07:** 승인된 06 claim-bound geometry/query/hit refs를 paper-shadow effect와 함께 exact 보존한다. LevelBook 해석·재산출은 금지한다.
- **08:** birth/current refs를 병렬 보존한 manage action. latest book rebuild로 birth truth를 덮지 않는다.
- **09:** outcome을 exact decision/query/hit/structure revision에 attribution.

02 query/result schema에는 order·quantity·leverage·broker·account·signature·reduceOnly·order type authority와 관련 mutation/import/call이
0이다. 07은 06-approved claim의 query/hit/current-proof refs를 effect/idempotency payload까지 verbatim 보존하며 동일 effect identity에서
ref 교체를 허용하지 않는다.

## 79. consumer migration ledger

cutover 전 generated inventory는 03 A/B/S detector와 L2 naked-POC direct fact traversal **4개**, 04 opinion/materializer/pattern과
13 weapon TP blueprint admission,
08 nearest 10 callsites+between 1, invalidation production 0, UI authority=false를 exact callsite ID로 봉인한다. 숫자가 변하면 새 inventory
revision으로 재생성한다.

1. 03은 structural partition과 profile/special/dynamic/context direct field read 대신 result/hit refs를 opinion evidence에 저장한다.
2. 04는 D02-04 `StructuralAnchorRef`를 감싼 `StructuralGeometryDecision`에 query ref, candidate hit refs,
   **actual-used hit/structure revision ref**, semantic role, selected RAW/EFFECTIVE channel, edge selector, copied source geometry digest,
   buffer policy/input refs, output boundary/band, derivation digest를 저장한다. verifier는 wrong edge/sign, raw-effective swap,
   copied-band mismatch와 unused-required-kind를 재계산해 reject한다.
3. 05는 D02-04 `StructuralAnchorRevalidationProof`의 birth ref, fresh current analysis/book/query/relation refs,
   complete lineage transition path, resolved successor, predicate/version, total continuity disposition을 그대로 사용한다.
   `SCOPE_NOT_ASSESSED/AMBIGUOUS/CONFLICT/UNUSABLE`은 `INDETERMINATE/INVALID`이며 anchor 재선택·암묵 pass가 아니다.
   06은 birth decision과 current proof를 claim-bound evidence로 소비한다.
4. 08은 position birth refs와 current committed query refs를 함께 journal한다.
5. 09는 동일 closure를 learning attribution key로 쓴다.
6. UI는 authority result에서 파생된 bounded projection만 표시한다.

cutover 완료 조건은 generated direct-traversal AST census 0, legacy helper authority callsite 0, result-ref/actual-used-ref closure 100%,
birth/current hostile replay 통과다. env 방식 토글·dual path는 만들지 않고 잘못된 cutover는 code fix 또는 git revert한다.

05 `entry.anchor_validate`와 06 `risk.claim_validate`는 D02-02 A18/A21의 **outbound proposed obligation**이다. 본 D02-07 승인만으로
D05/D06 계약을 확정하지 않으며 각 소유 layer 승인 전 implementation-ready가 아니다.

## 80. total disposition matrix

| 조건 | authority status | downstream 의미 |
|---|---|---|
| invalid/reversed spec, zero resource bound | `INVALID_SPEC` | decision 불가 |
| consumer binding/recipe 미승인 | `UNAUTHORIZED` | decision 불가 |
| source/root/read-boundary unusable | `UNUSABLE` | empty 아님 |
| required component/quarantine 미판정 | `UNJUDGED` | clear runway 금지 |
| approved degraded policy 아래 일부 coverage/dependency 결손 | `DEGRADED` | 제한 결과만 소비; hit 0은 absence 아님 |
| merge/semantic winner tie | `AMBIGUOUS` | ID winner 금지 |
| required projection no feasible set | `INFEASIBLE` | base fallback 금지 |
| projection/query resource bound 초과 | `RESOURCE_UNUSABLE` | partial authority 0 |
| ready universe, hit > 0 | `READY_NONEMPTY` | exact hits만 소비 |
| nonempty domain ready universe 완전 평가, hit = 0 | `ASSESSED_EMPTY/ASSESSED_SCOPE_NO_MATCH` | 유일한 structure absence |
| empty reference domain | `ASSESSED_EMPTY/EMPTY_REFERENCE_DOMAIN` | hit 0, clear-runway 금지 |
| top-K cutoff tie | `AMBIGUOUS_AT_CUTOFF` witness | subset winner 금지 |
| post-start/post-cutoff late input | current result 불변 | 새 invocation만 허용 |
| result PREPARED/VISIBLE | authority 0 | effect/learning 소비 금지 |

D02-02 consumer binding은 위 모든 status에 `CONSUME | ABSTAIN | REJECT`를 total 선언한다. `DEGRADED`는 entry/risk-increase/
clear-runway에서 `ABSTAIN|REJECT`만 가능하고, `AMBIGUOUS_AT_CUTOFF`, `UNJUDGED`, `UNUSABLE`, `RESOURCE_UNUSABLE`도 암묵 consume가 없다.

## 81. D02-09 acceptance 의무

1. rational point `p=100`과 `[99,99] [99,100] [100,100] [100,105] [101,110]`, half-tick point의 relation/edge-contact totality.
2. left/right open-closed 4조합 × below/above/contact/partial/contains/within/equal, zero-width closed와 empty-open
   `ASSESSED_EMPTY/EMPTY_REFERENCE_DOMAIN/ABSTAIN|REJECT`, reversed invalid spec.
3. directed 100→110과 110→100, start-inside, equal first-contact tie, stationary path의 order/direction identity.
4. wide band가 mid 기준으로 반대편처럼 보여도 full-band relation이 우선.
5. raw/effective relation 분리와 extra-u double expansion 0.
6. LVN corridor/POC magnet/naked POC/AVWAP/round context output-class default-deny.
7. ready nonempty와 fully assessed empty 분리.
8. quarantine envelope intersects/disjoint proof의 UNJUDGED/excluded 분리.
9. 모든 maximal-cluster hull+모든 ambiguous member raw singleton의 optimistic distance `<`, `=`, `>` best에서 앞의 둘 block,
   strict greater만 exclude.
10. no-best+eligible unresolved가 empty로 변환되지 않음.
11. required major ambiguity/infeasible/resource failure의 base fallback 0.
12. optional unrelated disjoint failure가 required result를 오염시키지 않음.
13. nearest unique winner와 equal semantic tie winner 0.
14. ALL/SINGLE/TOP_K selection, K=0/K>hard-max reject, tie-before/at/after cutoff, whole-admit와 cutoff ambiguity.
15. ID/입력 permutation이 economic result/status를 바꾸지 않음.
16. considered/matched/returned/bytes/work exact counters와 bound+1; early tie/unique winner 뒤 미평가 candidate가 있으면 resource 우선.
17. authority result pagination/truncation 0, UI authority=false page omission proof.
18. same semantic input/new invocation은 semantic digest 동일+execution digest 차이, semantic input 변화는 새 identity.
19. result content digest/execution envelope 분리와 hash cycle 0.
20. native namespace에서 `expected=submitted=considered`, 단계별 retained⊎excluded conservation,
   `returned⊆matched`, `actual_used⊆returned`, `consumed=native_refs(actual_used)` count+set-digest parity와 quarantine namespace 격리.
21. post-start/post-cutoff insert/correction가 current result bytes를 바꾸지 않음.
22. PREPARED/VISIBLE/in-memory result effect·learning 소비 0.
23. 03 A/B/S+L2 direct traversal census 0와 opinion/special-fact query/hit refs.
24. 04 actual-used hit/structure ref, raw/effective channel, edge/sign, buffer derivation과 copied geometry exact equality.
25. 05 D02-04 `StructuralAnchorRef/RevalidationProof` 필드·precedence 전부 보존, birth 불변+current continuity fail-close, reselection 0.
26. 06 claim proof가 exact query/hit refs를 보존하고 geometry 재판정 0.
27. 08 birth/current 병렬 journal과 latest rebuild 0.
28. 09 outcome attribution이 exact decision/query/structure revision까지 닫힘.
29. `ASSESSED_EMPTY` 외 모든 zero-hit status에서 clear-runway/risk increase/entry 승인 0.
30. per-callsite old→typed mapping, missing mark catalog 보존+relation만 unusable, horizon policy migration,
   generated structural+special/dynamic/context inventory·legacy helper·direct traversal·result durability의 양방향 architecture census.

## 82. D02-07 결정 제안표

| ID | 제안 | 상태 |
|---|---|---|
| D02-07A1 | 모든 authority query를 immutable invocation manifest로 선봉인 | DECIDED |
| D02-07A2 | operation start/cutoff/read boundary, exact catalog ref, reference source/available/dependency closure 결박 | DECIDED |
| D02-07A3 | generated consumer callsite/version/purpose/query-family binding 의무 | DECIDED |
| D02-07A4 | precommit expected→runner submitted/considered/returned→consumer actual-used/consumed 3단계 exact closure | DECIDED |
| D02-07A5 | query root=catalog root∪approved reference-fact root, 실행 중 신규 raw source 0 | DECIDED |
| D02-07A6 | shared COMMITTED result와 atomic decision embed 중 정확히 한 authority 경로 | DECIDED |
| D02-07A7 | structural band는 authoritative integer-tick closed interval | DECIDED |
| D02-07A8 | exact rational-tick point/band/open-closed interval/directed path typed reference union | DECIDED |
| D02-07A9 | full-band endpoint relation과 intersection shape를 midpoint boolean보다 우선 | DECIDED |
| D02-07A10 | raw geometry/relation과 D02-06 extra-u effective geometry/relation 분리 | DECIDED |
| D02-07A11 | 02 query는 stop/target edge와 side/risk verdict를 선택하지 않음 | DECIDED |
| D02-07A12 | consumer별 함수 대신 one typed query family+ALL/SINGLE/TOP_K selection 사용 | DECIDED |
| D02-07A13 | interval predicate는 intersects/contained/representative-in을 명시 | DECIDED |
| D02-07A14 | legacy invalidation helper는 side-neutral before/after adapter로만 이관 | DECIDED |
| D02-07A15 | output class default-deny, structural/profile/special/dynamic/context union 금지 | DECIDED |
| D02-07A16 | LVN corridor와 POC magnet을 barrier S/R로 세탁하지 않음 | DECIDED |
| D02-07A17 | nonempty-domain ASSESSED_EMPTY/ASSESSED_SCOPE_NO_MATCH만 구조 부재; empty-domain·DEGRADED zero-hit은 아님 | DECIDED |
| D02-07A18 | required major projection failure의 base fallback 금지 | DECIDED |
| D02-07A19 | intersect 가능한 quarantine은 UNJUDGED, exact disjoint만 typed exclusion | DECIDED |
| D02-07A20 | nearest unresolved optimistic distance가 best 이하이면 UNJUDGED | DECIDED |
| D02-07A21 | no-best+eligible unresolved는 assessed empty가 아님 | DECIDED |
| D02-07A22 | authority/spec→source/readiness→bounded complete evaluation/resource→predicate→tie 순서 | DECIDED |
| D02-07A23 | hit가 raw/effective geometry·relation·distance·reason refs를 모두 보존 | DECIDED |
| D02-07A24 | ID는 serialization용이며 economic tie winner 금지 | DECIDED |
| D02-07A25 | single semantic tie는 AMBIGUOUS, winner 0 | DECIDED |
| D02-07A26 | top-K cutoff tie는 whole group 또는 AMBIGUOUS_AT_CUTOFF | DECIDED |
| D02-07A27 | positive resource bounds 선결박, exact bound 허용, bound+1 partial authority 0 | DECIDED |
| D02-07A28 | decision result는 bounded full-set/no pagination, UI page authority=false | DECIDED |
| D02-07A29 | semantic input/result와 invocation execution envelope identity 타입 분리 | DECIDED |
| D02-07A30 | exact considered/returned/excluded/quarantine/ambiguity set과 digests 보존 | DECIDED |
| D02-07A31 | consumer가 durable result ref와 tagged actual-used LevelQueryHit ref를 함께 저장 | DECIDED |
| D02-07A32 | PREPARED/VISIBLE/in-memory result는 effect/learning authority 0 | DECIDED |
| D02-07A33 | 03은 방향 해석만, 04는 entry/SL/TP/invalidation 선택만 소유 | DECIDED |
| D02-07A34 | 05 outbound obligation은 birth anchor 보존·current proof 재선택 금지이며 D05 승인 전 미확정 | DECIDED |
| D02-07A35 | 06/07/08 exact proof 보존은 outbound obligation이며 D06 승인 전 risk 계약 미확정 | DECIDED |
| D02-07A36 | 08은 birth/current refs 병렬 보존, latest book rebuild 금지 | DECIDED |
| D02-07A37 | 09 outcome을 exact decision/query/hit/structure revision에 attribution | DECIDED |
| D02-07A38 | structural+profile/special/dynamic/context exact callsite-set digest를 cutover 전 봉인 | DECIDED |
| D02-07A39 | 04 actual-used geometry와 selected hit geometry exact equality 의무 | DECIDED |
| D02-07A40 | direct partition traversal와 legacy authority helper callsite 0이 cutover 조건 | DECIDED |
| D02-07A41 | env dual path 없이 code fix/git revert만 사용 | DECIDED |
| D02-07A42 | D02-09에 30개 query/consumer hostile acceptance를 executable로 착지 | DECIDED |

D02-07 승인은 query geometry·authority·readiness·consumer handoff 설계만 확정한다. query/store 구현, current consumer
cutover, D02-08 code/store 계획, D02-09 executable evidence, Phase 완료를 의미하지 않는다.

# D02-08 — code·store·atomic cutover와 end-to-end 작동 설계

## 83. 이번 결정 질문

1. D02-01~07의 승인 타입·계산·query·publication 계약을 어떤 실제 파일과 owner에 배치하는가?
2. canonical content, delivery, lineage, stage, query result를 어떤 SQLite schema와 transaction으로 원자 보존하는가?
3. PREPARED/VISIBLE crash, concurrent lineage writer, same-key conflict, corruption에서 committed truth를 어떻게 지키는가?
4. 서로 다른 SQLite 파일에 있는 scenario/effect/decision/learning과 query evidence를 어떤 durability route로 연결하는가?
5. current raw LevelBook/direct traversal/latest rebuild를 env·fallback·cohort dual path 없이 어떤 순서로 제거하는가?
6. boot→scan→03→04→05→06→07→08→09→restart 전체에서 실제 사용 ref가 어떻게 이어지는가?
7. retention·schema migration·backup·restore가 과거 evidence ref를 깨지 않음을 어떻게 증명하는가?

## 84. current-tree 사실과 target 처분

| surface | current fact | D02-08 disposition |
|---|---|---|
| `levels/models.py`, `book.py`, producer modules | immutable validation과 pure transitional book 계산 operational | preserve mechanics, target contracts/assembly로 분리 |
| `levels/query.py` | raw Level/None과 mid/role 기반 helper operational | typed query runner로 replace; legacy authority export 제거 |
| `app/scan.py` | one in-memory book을 03/04에 직접 전달 | committed publication/query refs를 거치는 target-only wiring |
| `app/manage_execution.py` | latest snapshot마다 book 재조립 | pinned committed current publication/query ref reader로 replace |
| `snapshot_registry.py` | thread-safe latest mark snapshot, durable history 0 | mark freshness seam으로 유지; levels authority로 승격 금지 |
| `observation_snapshots.sqlite3` | lossy levels JSON, fail-soft, 3-day projection | authority=false UI projection만 유지 |
| `scenario_store.py` | candidate+legs one transaction, leg CAS; candidate duplicate는 IGNORE | transaction pattern 재사용, divergent candidate payload conflict 추가 |
| `decision_journal.py` | append-only ID, divergent payload conflict, digest/corruption guard | canonical store/replay discipline 참고 |
| canonical D02 store/types | inspected src/tests에서 implementation hit 0 | 새 code/store plan 대상; operational 주장 금지 |

current 03 direct read 4 groups, 04 13 blueprint+materializer/geometry reads, 08 nearest 10+between 1과 latest rebuild는
D02-07 migration inventory의 frozen source set이다. target store가 없으므로 현재 path를 “부분 배선”이라 부르지 않고
**transitional authority**로만 분류한다.

## 85. target module topology와 금지 dependency

```text
auto_trade/levels/
  contracts.py      # approved semantic types, refs, statuses; I/O 0
  codec.py          # canonical bytes + domain-separated digests
  assembly.py       # producer runner/verification/merge/lineage/major, append request
  publication.py    # store port/read boundary/receipt protocols only
  query.py          # D02-07 pure typed query runner; DB/latest/side/order policy 0

auto_trade/infra/
  level_publications.py  # levels.sqlite3 concrete store/reconciler/projection outbox

auto_trade/app/
  level_pipeline.py      # pinned root→assemble→commit→query orchestration only
  level_pipeline_bootstrap.py  # narrow D02-only construction/capability boundary
```

### 85.1 exact file ownership / cutover matrix

| disposition | exact surface | D02-08 ownership / removal condition |
|---|---|---|
| CREATE | `levels/contracts.py`, `levels/codec.py`, `levels/assembly.py`, `levels/publication.py`, `infra/level_publications.py`, `app/level_pipeline.py`, `app/level_pipeline_bootstrap.py` | canonical contract/codec/pure assembly/store/app composition; C1~C5에서 production-unreachable |
| MODIFY | `levels/models.py`, `levels/config.py`, `levels/book.py`, `levels/profile.py`, `levels/swing.py`, `levels/naked_poc.py`, `levels/query.py`, `levels/__init__.py` | approved contract/codec/query adapter로 수렴; activation 시 production legacy authority export 0 |
| MODIFY | `app/bootstrap.py`, `app/scan.py`, `app/manage_execution.py` | exact capability gate, committed reader, raw handoff/latest rebuild 제거 |
| MODIFY | `strategy/detector.py`, `strategy/models.py`, `strategy/primitives.py` | `DetectionContext.level_book` 제거와 typed query/opinion ref handoff |
| MODIFY | `scenario/models.py`, `scenario/materializer.py`, `scenario/geometry_primitives/opinion_anchor.py`, `scenario/geometry_primitives/pattern_retest.py`, `scenario/geometry_primitives/structural_target.py` | structural decision bytes/actual-used refs와 vNext identity를 one transaction에 보존 |
| MODIFY | `infra/scenario_store.py`, `infra/decision_journal.py` | divergent candidate conflict, exact ref/retention owner outbox; shared route만 허용 |
| MODIFY | `manage/service.py`, `manage/evidence.py`, `manage/barrier_facts.py`, `manage/payoff.py`, `manage/journal.py` | birth/current ref 분리, action-class authority, latest rebuild 제거 |
| MODIFY | `weapons/A_pullback_swing/detectors.py`, `weapons/B_breakout_day/detectors.py`, `weapons/S_sweep_reversal_swing/detectors.py`, `weapons/L2_naked_poc_magnet_scalp/detectors.py` | 03 direct traversal 4 groups; generated file+symbol+access-kind digest exact-equal 후 old read 제거 |
| MODIFY | `weapons/{A_pullback_swing,B_breakout_day,S_sweep_reversal_swing,A5_htf_day_pullback,A6_breakdown_short_swing,BM2_vol_contraction_scalp,BM3_day5m_transition_day,L1_fvg_reclaim_day,L3_trendline_bounce_day,RF1_band_fade_scalp,RF3_crowd_fade_scalp,RF4_funding_fade_scalp,RF6_lsr_flat_funding_scalp}/blueprint.py` | 04 blueprint 13 exact paths; common 04 surface와 함께 census |
| MODIFY | `manage/evidence.py` nearest 2, `manage/barrier_facts.py` nearest 6+between 1, `manage/payoff.py` nearest 2, `app/manage_execution.py:_level_book` latest rebuild | 08 exact symbol/access census와 target reader cutover |
| BLOCKED-PENDING-OWNER-APPROVAL | D05 owner surface including `entry/idempotency.py:input_digest`; D06 owner surface; `infra/effect_store.py` 07 durable schema | D05/D06 승인+구현 및 07 exact-ref persistence 전 수정/production activation 금지 |
| DELETE | legacy raw query/build wrapper와 production re-export | C9d까지 전 consumer cutover+generated census 0 후; 그 전 test adapter는 production-unreachable |

04 census는 13 blueprint뿐 아니라 common `scenario/materializer.py`, `opinion_anchor.py`, `pattern_retest.py`와
`DetectionContext.level_book`, `materialize_scenario(level_book)` 시그니처를 포함한다. manifest는 exact canonical
file+symbol+AST-access-kind set과 digest를 저장한다. UI summary allowlist는 별도이며 언제나 `authority=false`다.

- `contracts.py`는 sqlite/app/scenario/manage/risk/execute/network/env를 import하지 않는다.
- `assembly.py`는 `AppendPublicationRequest`까지만 만들며 receipt/store time/sequence를 만들지 않는다.
- `infra/level_publications.py`는 market computation·side·SL/TP·risk/order 판단을 하지 않는다.
- `app/level_pipeline.py`만 D01 pinned input, D02 pure code, store port를 조립한다. private SQL/direct store shortcut은 금지한다.
- `levels/__init__.py`는 target public surface만 export한다. legacy raw helper/build wrapper는 migration 동안 test adapter로만 두고
  production import census 0 뒤 삭제한다.
- 02 source와 concrete store의 broker/order/account/signature/reduceOnly/private endpoint/credential/network import·symbol·call은 0이다.

## 86. dedicated canonical store schema

canonical authority는 `runtime.sqlite3`, `learning.sqlite3`, `observation_snapshots.sqlite3`와 분리된 dedicated
`levels.sqlite3` 한 파일에 둔다. 한 publication의 content·delivery·lineage·stage·outbox CAS는 이 파일의 한 transaction 경계 안에
있어야 한다. connection은 `journal_mode=WAL`, `foreign_keys=ON`, `synchronous=FULL`을 적용하고 readback 불일치는 store
`UNUSABLE`이다. busy/checkpoint/retention 수치는 D00-08B 측정 후 versioned store policy에 넣으며 새 env 방식 토글로 만들지 않는다.

### 86.1 최소 table/constraint

| table | immutable/transition content | 핵심 constraint |
|---|---|---|
| `level_schema_meta` | store/journal/sequence epoch, schema/codec/storage policy refs | singleton epoch identity, unsupported major boot reject |
| `level_content_identities` | content domain/type/schema/codec, level_book_id, content digest, original store IDs | identity row immutable; committed UPDATE/DELETE/re-mint 금지 |
| `level_content_blobs` | locator FK, canonical bytes, storage tier | hot blob만 verified archive+RetentionDecision 후 delete 허용; bytes restamp 금지 |
| `level_content_location_events` | content digest, tier, locator, archive manifest digest, RetentionDecision ref, sequence | append-only UNIQUE event; resolver가 valid events를 reduce, old event 보존 |
| `level_publications` | immutable `delivery_id`, commit key, logical coordinate, content FK, state, semantic/visibility/publication digests, 3 sequences, availability, root/stage refs | `delivery_id=H(domain,commit_key)` PK; `publication_id UNIQUE NULL` until T3; state CHECK/CAS |
| `level_scope_heads` | committed generation/publication/content/lineage-state digests + pending transition/stage/expected head/epoch | scope PK; committed/pending 분리; ABA-safe composite CAS |
| `level_derived_stages` / `level_stage_slots` | root/stage identity, OPEN/CLOSED, immutable reservation token/delivery | one CAS owner; close-before-reserve vs reserve-before-close linearization |
| `level_dependency_edges` | publication→typed dependency ref/digest/order | exact closure UNIQUE, missing/orphan reject |
| `level_lineage_transitions` | predecessor/successor refs, transition kind, whole-manifest digest | immutable, graph/schema checks |
| `level_candidate_consumptions` | `CandidateConsumptionKey(occurrence, stage/logical coordinate, transition purpose)`→delivery | key UNIQUE; semantic ref는 non-unique indexed evidence |
| `level_consumer_bindings` | generated binding id/version, durability mode, owner store, evidence-slot schema digest | `SHARED|ATOMIC_EMBED` closed enum; boot/cutover census exact equality |
| `level_receipt_observations` | committed ref, ack time, recovered flag | acknowledgement only; publication identity 불포함 |
| `level_projection_outbox` / `level_projection_apply_ledger` | committed event, projector id/version, apply status | at-least-once + unique apply transaction |
| `quarantine_cases` / `quarantine_observations` | immutable case(first_seen/key/reason) + append-only observations(time/bytes/digests) | `last_seen` derived; delete/restamp 금지 |
| `level_archive_segments` / `level_retention_refs` | sequence range, checksum/root/manifest/restore proof, active obligation refs | verified archive+zero unresolved ref 전 hot prune 금지 |

generic protocol의 mutation tag는 closed union이다.

```text
PublicationMutationPlan =
  CATALOG_TRANSITION(LineageTransitionManifest, nonempty involved_heads, candidate_consumption_keys)
| DERIVED_ARTIFACT(source_committed_closure, head_changes=(), candidate_consumptions=(), lineage_transitions=())
```

shared relation/query result는 반드시 `DERIVED_ARTIFACT`이며 base scope head/candidate/lineage digest를 byte-level로 변경하지 않는다.
major projection도 base lineage를 변경하지 않고, projection-head namespace가 별도 승인되지 않은 현 설계에서는
`DERIVED_ARTIFACT`다. 이 tag에 lineage/head/candidate mutation을 넣으면 `INVALID_SPEC`로 whole transaction rollback한다.
decision-embedded result는 이 DB에 복제하지 않고 consumer owner store의 dedicated evidence row/field가 소유한다.

`level_publications` CHECK은 state별로 닫힌다: PREPARED는 visibility/final publication/availability field 0,
VISIBLE은 visibility fields만 있고 final publication/availability 0, COMMITTED는 publication ID·availability·3 sequences가 모두
non-null이며 pending owner 0이다. QUARANTINED는 head/query/outbox authority가 될 수 없다. dependency/lineage/pending/
consumption row는 T1부터 존재하는 `delivery_id` FK를 사용한다.

### 86.2 committed head와 pending transition 분리

`PREPARED` transaction이 committed lineage head를 곧바로 이동시키면 reader가 invisible predecessor를 보거나 두 번째 writer가
미완 transition 위에 쌓일 수 있다. 따라서 다음 불변식을 쓴다.

```text
committed_head = reader/assembler가 볼 수 있는 유일한 lineage authority
pending_transition = PREPARED/VISIBLE delivery가 독점한 same-scope claim

PREPARED:  expected committed head/epoch exact + pending empty → pending claim CAS
VISIBLE:  pending identity exact + delivery PREPARED → VISIBLE
COMMITTED: pending identity exact + delivery VISIBLE
           → delivery COMMITTED + committed head advance + pending clear + outbox append
```

pending이 있는 scope는 같은 predecessor의 새 stage를 받지 않는다. disjoint scope는 병렬 commit 가능하다. recovery는 pending을 exact
finalize하거나 quarantine하며 committed head를 과거로 되돌리거나 pending payload를 버린 뒤 같은 stage를 재사용하지 않는다.
multi-lineage merge/split은 모든 involved scope head/pending/candidate key를 정렬된 순서로 한 `BEGIN IMMEDIATE` transaction에서 CAS한다.

stage close와 append의 선형화점은 T1의 `level_stage_slots` CAS commit이다. close가 T1 commit 전 이기면 append는
publication 0으로 종료한다. T1이 먼저 commit하면 close는 reserved slot을 보존하고 T2/T3/recovery는 후속 close와
무관하게 그 immutable reservation token으로 finalize한다. close가 예약된 delivery를 소급 invalidation하지 않는다.

## 87. append·visibility·recovery protocol

1. **Pure compute:** pinned root/read boundary와 committed heads만으로 canonical content/request를 만든다.
2. **T1 PREPARED:** canonical re-encode/digest, schema/root SEALED, stage OPEN/slot, commit key, mutation tag, expected committed heads+epochs,
   pending-empty, candidate-consumption keys를 검증하고 immutable `delivery_id`, content/publication/dependencies/lineage+
   stage-slot reservation+pending claims를 하나의 transaction으로 append한다. COMMIT 전 statement failpoint는 durable row 0이다.
3. **T2 VISIBLE:** durable T1 관측 뒤 exact pending/delivery state를 CAS하고 visibility sequence/digest를 기록한다.
   VISIBLE은 모든 authority reader/outbox에서 제외된다.
4. **T3 COMMITTED:** T2 commit을 관측한 calibrated time을 `publication_available_at`으로 찍고 final publication ID/digest,
   availability-proof sequence, pending clears, projection outbox를 원자 기록한다. head advance/candidate commit은
   `CATALOG_TRANSITION`에서만 manifest exact로 실행하고 `DERIVED_ARTIFACT`에서는 0이다.
5. **Receipt:** caller가 COMMITTED ref를 관측할 때마다 receipt observation을 append한다. ack time은 semantic/publication identity가 아니다.

exact same key+semantic/content digests retry는 cardinality 1을 유지한다. COMMITTED면 같은 ref를 반환하고, PREPARED/VISIBLE이면
reconciler에 atomically join/drive하여 성공 시 같은 committed ref, 즉시 finalize 불가 시 `RECOVERY_REQUIRED(delivery_id)`만
반환한다. 없는 committed ref를 조작하지 않는다. same key+different digest는 `PUBLICATION_CONFLICT`로 quarantine하며
`INSERT OR IGNORE/REPLACE`하지 않는다. same content의 합법적인 다른 delivery는 다른
logical coordinate/commit key/publication이며 duplicate-content edge로만 연결한다.

crash before T1 commit은 durable row 0. T1/T2 뒤 crash는 consumer-ineligible pending이며 reconciler가 stored bytes, sealed root equality,
reserved stage-slot token/delivery equality, pending claim이 소유한 expected committed head,
dependencies, sequence continuity를 재검증한 후 recovery observation time으로 finalize한다. 검증 불가/충돌이면 affected scope
`QUARANTINED|UNUSABLE`; committed head와 unaffected scope는 보존한다. T3 commit 뒤 response loss는 exact retry가 같은 ref와
`recovered=true` receipt를 돌려준다.

## 88. query durability와 cross-store handoff

SQLite 파일 간 두 번의 write를 하나의 atomic transaction이라고 부르지 않는다. 각 generated consumer binding은 D02-07의 두 route 중
정확히 하나를 고정한다.

### 88.1 current cutover 선택

현재 03/04/08 cutover는 모두 **shared COMMITTED query result** route를 사용한다. generated
`consumer_binding_id/version`이 `SHARED`, owner store, evidence-slot schema digest를 고정하고 boot/cutover census가 exact-equal임을 검증한다.

```text
levels.sqlite3 query result COMMITTED
  → consumer reads exact immutable ref
  → consumer owner transaction stores ref + actual-used native refs/derivation
```

따라서 cross-file atomicity가 필요하지 않다. query result가 commit되지 않으면 consumer decision/effect를 만들지 않는다.
shared owner row는 committed query ref를 가지고 embed digest는 0이어야 한다. 현 manifest에서 `ATOMIC_EMBED`는 **DISALLOWED**이다.
future embed는 별도 owner 승인으로 concrete schema/API가 결정되고 owner transaction 안에서 embed ref를 mint하여
bytes/digest와 decision을 both-or-neither로 commit할 때만 허용한다. embed row의 shared ref는 0이어야 하며 cross-store
audit는 같은 semantic invocation의 shared+embedded 중복을 conflict로 판정한다.

### 88.2 owner handoff

- 03 opinion은 source catalog/query/hit refs를 보존한다.
- 04 `StructuralGeometryDecision`은 birth `StructuralAnchorRef`, selected hit/revision, raw/effective channel, edge/buffer derivation을
  `ScenarioCandidate` canonical bytes에 포함한다. `scenario_store.write_candidate`는 same ID/same bytes만 idempotent이며 divergent bytes는
  whole transaction rollback+conflict다.
- vNext `scenario_id/input_digest/thesis_id/entry idempotency`는 D02 query-result digest, actual-used hit/native revision refs,
  geometry derivation digest, schema/recipe version을 함께 결박하여 동시 migration한다. legacy ID는 `LEGACY_UNPROVEN`;
  same-version same-ID divergence만 conflict로 판정한다.
- 05/06 outbound 계약은 각 owner 승인 후에만 구현한다. legacy/unproven anchor는 `LEGACY_UNPROVEN`이며 structure-dependent entry/risk
  increase는 reject한다.
- 07 effect/idempotency transaction은 06-approved claim의 query/hit/current proof refs를 verbatim 저장한다.
- 08 manage decision/effect는 immutable birth refs와 fresh current shared query refs를 별도 필드로 함께 저장한다.
- 09 attribution은 effect/decision의 exact refs를 읽으며 level/query를 latest로 재계산하지 않는다.

## 89. 완료 시 end-to-end 작동 방식

### 89.1 boot/restart

1. singleton/RunGrant 뒤 `levels.sqlite3` schema/codec/storage policy와 PRAGMA readback을 검증한다.
2. integrity+canonical decode/re-encode+sequence/head/ref closure를 검사하고 PREPARED/VISIBLE pending을 reconcile한다.
3. outbox apply ledger를 replay하고 latest/UI projection을 committed journal에서 재구축한다.
4. generated producer/catalog/consumer/callsite inventory digest와 runtime composition exact equality를 검증한다.
5. 위 closure가 READY인 scope만 levels capability를 연다. DB open/process alive만으로 recovered라 하지 않는다.

whole-file forbidden-capability gate는 `levels/*`, `infra/level_publications.py`, `app/level_pipeline.py`,
`app/level_pipeline_bootstrap.py`에 적용한다. narrow bootstrap adapter의 allowed dependency는 typed config/path, D01 publication
reader, `LevelPipeline`/store port, `LevelAuthorityUnavailable`뿐이다. general `app/bootstrap.py`는 기존 Entry/Exit/Manage,
notifier/public collector를 합법적으로 조립하므로 whole-file zero gate를 걸지 않고, D02 생성/배선이 이 isolated adapter를 통하는지와
D02 artifact/ref가 approved 05→06→07 typed handoff 외의 Entry/Execute로 도달하지 않는지를 symbol-scoped transitive graph로 검증한다.
levels authority 불가용은 runtime/effect recovery를 막지 않고
`LevelAuthorityUnavailable`로 격리한다. boot는 먼저 effect-store 사실을 복구한 뒤 아래 exact allowlist worker만
기동하며 raw levels fallback은 0이다.

### 89.2 scan→scenario

1. 01이 coherent snapshot/root refs와 `PublicationReadBoundary(store_id,journal_id,sequence_epoch,max_append_sequence,
   availability_proof_sequence,acquired_at)`를 pin한다. `acquired_at <= operation_started_at`이어야 하며 scalar sequence로
   다른 store/epoch의 순서를 추론하지 않는다. mark registry publish는 기존 mark safety seam으로 독립 유지한다.
2. `LevelPipeline`이 producer input slices→results→catalog/merge/lineage/major append request를 pure 계산한다.
3. store가 base/required projection을 COMMITTED로 만든 뒤에만 03 query를 commit한다.
4. 03은 typed result/hits로 opinion을 만들고, 04는 추가 query result와 actual-used derivation으로 Scenario를 materialize한다.
5. scenario candidate+legs+full structural decision refs를 scenario-store one transaction에 append한다. 어느 단계 실패도 raw in-memory
   book fallback이나 partial scenario를 만들지 않으며 scan denominator에는 typed error/defer가 남는다.

### 89.3 entry/risk/effect

05는 birth anchor와 fresh current proof만 평가하고 재선택하지 않는다. 06은 exact proof/currentness와 economic exposure를 판단한다.
07 paper-shadow effect는 approved claim refs를 verbatim 저장한다. ENTRY/ADD/risk-increase는 exact refs를 effect-store claim/effect
transaction에 함께 쓰지 못하면 effect 0이다. query/store unavailable·legacy-unproven일 때 계속 가능한 것은 effect-store가 이미
확정한 사실에 기반한 ① already-committed resting protection/fill handling ② manual/full flatten ③ quantity-only reduce
④ risk-increasing resting order cancel로 제한한다. 새/교체/재설정 price geometry, old protection retire, compound action은
D06 max-path proof 없이 허용하지 않는다. manage journal 기록 실패는 best-effort `ATTRIBUTION_GAP`으로 남기되
이 allowlist effect를 소급 취소하지 않는다. HOLD는 effect 0이며 별도 decision attribution이다.

### 89.4 manage/learn/UI

00이 manage decision boundary에서 position birth refs와 `available_at/sequence <= boundary`인 current catalog/query refs를 pin한다.
08은 `_level_book(snapshot)` 재조립과 registry latest authority를 사용하지 않는다. structure-dependent action은 fresh current proof가 없으면
HOLD/ABSTAIN하며 birth truth를 current로 덮지 않는다. 09는 saved refs로 outcome을 attribution한다. UI는 committed outbox projection만
읽고 `authority=false`, source ref/digest, truncation/omission manifest를 표시한다.

## 90. no-dual-path cutover DAG

```text
D01 committed root/read-boundary dependency
 → C1 contracts + canonical codec + golden vectors
 → C2 dedicated store schema + PREPARED/VISIBLE/COMMITTED + reconciler
 → C3 producer adapters + assembly/merge/lineage/major
 → C4 typed query runner + shared committed results
 → C5 scenario/manage/owner ref codecs and conflict-safe persistence
 → C6 app LevelPipeline + bootstrap composition
 → C7 03 direct traversal cutover
 → C8 04 materializer/13 blueprints + Scenario structural decision cutover
 → C9a D05 approved+implemented birth/current anchor revalidation
 → C9b D06 approved+implemented claim validation
 → C9c 07 effect exact-ref schema/persistence
 → C9d 08 current committed read + nearest10/between1 cutover
 → C10 09 attribution propagation
 → C11 UI projection from committed authority
 → C12 generated census/replay/fault proof, then legacy authority export/delete
```

C1~C5는 production composition에서 unreachable인 상태로 구현·단위검증할 수 있다. runtime dual-write, shadow comparison, row-presence
fallback, `new if ref else old`, consumer cohort, env ON/OFF는 만들지 않는다. 동등성 비교는 offline fixture/semantic replay에서만 한다.
C6~C11 runtime activation은 D05/D06 승인+구현, 07 exact-ref persistence, C9d까지 모두 준비된 한 composition change에서만
target-only authority로 전환한다. 그 전 C1~C5는 production-unreachable이며 03/04/08 partial runtime activation은 0이다. 실패 시 code fix/git revert며
old+new 병행 운용으로 복구하지 않는다.

cutover manifest는 old callsite set, target generated binding set, producer/catalog registration, runtime composition, owner durability route,
expected tests를 결박한다. activation 전 gate는 old direct partition/special read 0, legacy helper authority call 0, manage latest rebuild 0,
unregistered producer/consumer 0, durable result/actual-used closure 100%, UI authority=true 0이다.

## 91. schema migration·retention·backup

### 91.1 immutable migration

schema/fact/codec/storage version을 분리한다. old canonical bytes와 digest는 절대 in-place rewrite하지 않는다. reader는 explicit old codec→
typed object를 제공하거나 `UNSUPPORTED_VERSION`; 현재 field default를 만들어 verified로 세탁하지 않는다. semantic-major 변화는 source
ref+old/new codec+code digest를 가진 새 migration artifact/publication이며 old row와 cross-plane refs를 보존한다. DDL/meta migration은
`BEGIN IMMEDIATE`, statement crash injection, idempotent rerun, append-only migration receipt로 검증한다. corrupt old row는 migration 후에도
corrupt/quarantined여야 한다.

`SchemaCohortManifestRef`는 `(store_id, from_schema_major/minor, codec versions, fixture path/digest, expected migration route)`를
결박하고 registered migration function set과 exact-equal이어야 한다. cutover 최소 군집은 `levels:EMPTY→V1`과
실제 수정되는 `scenario_store`, `decision_journal`, `effect_store` 각 current schema→target schema fixture다. 정확 version/path/digest는
D02-09 implementation commit의 generated manifest가 고정하며 missing/extra cohort는 admission fail이다.

### 91.2 reference-closure retention

canonical publication/query를 3-day TTL이나 `DELETE WHERE age`로 지우지 않는다. D01-06의 HOT/WARM/ARCHIVED/PRUNABLE과
`RetentionObligation`을 그대로 상속한다. open scenario/order/position/effect, decision/learning, replay/incident, codec migration이 참조한
content는 hot 또는 resolver가 있는 verified archive에 남는다. cross-store outbox gap/unknown owner/orphan ref는 `HOLD_UNKNOWN`이다.
모든 scenario/effect/decision/learning owner transaction은 exact refs를 key로 `RetentionObligationDeclared|Released` outbox를 같은
owner transaction에 append한다. coordinator는 idempotent apply하고 owner별 high-watermark를 저장하며 prune 직전 owner direct recheck를
실행한다. unknown/non-closed cut은 `HOLD_UNKNOWN`이다.

### 91.3 backup/restore/corruption

backup은 SQLite backup API 또는 WAL-coherent snapshot으로 만들고 `BackupSetManifest`에 각 store identity/epoch/high-watermark,
dependency order, schema/codec/code/config, first/last sequences, row count, segment/root checksums, active retention refs를 넣는다.
consumer ref는 이미 COMMITTED인 levels ref만 가리키므로 owner store를 먼저 snapshot하고, 그 owner cut이 참조하는 모든 levels
sequence 이상을 포함한 levels snapshot을 찍거나 coordinated read fence를 사용한다. 빈 경로 restore 뒤 integrity check, canonical codec,
append-chain/head/ref closure, pending reconcile, projection rebuild, known query/decision resolver parity를 통과해야 verified다.
복원은 manifest의 모든 owner ref가 포함된 levels boundary 안에서 exact resolve되는지 검증한 후에만 READY다.

logical content/ref corruption이고 SQLite integrity가 intact인 경우만 affected segment/scope를 read-only quarantine한다. physical
page/B-tree/WAL/header/FK/schema/sequence-root corruption은 whole store epoch `UNUSABLE`이며 live salvage 없이 recovery-only restore한다.
복원된 historical row는 original bytes, publication/content ID, store/journal/sequence epoch과 exact refs를 보존하고 재-mint하지 않는다.
복원 후 새 append만 `RecoveryEpochStarted(prior_backup_manifest_ref, restored_through_sequences)`로 연결된 새
epoch/generation을 사용한다. expected checksum에 맞춰 restamp하거나 손상 row를 삭제하지 않는다.
projection corruption만 canonical journal에서 drop/rebuild할 수 있다.

## 92. total failure disposition

| failure | D02 state | downstream |
|---|---|---|
| unsupported schema/codec/PRAGMA mismatch | `UNSUPPORTED_VERSION/UNUSABLE` | affected capability closed |
| busy/disk full/write budget exceeded | `RESOURCE_UNUSABLE` | entry/ADD/structural action abstain/reject; raw fallback 0 |
| same key/different payload | `PUBLICATION_CONFLICT/QUARANTINED` | committed head 유지, new stage required |
| PREPARED/VISIBLE pending | `RECOVERY_REQUIRED` | consumer invisible; same scope blocked |
| content/digest/ref/sequence/head corruption | `QUARANTINED/UNUSABLE` | latest/prior rebuild fallback 0 |
| outbox/projector lag | projection stale/unusable | canonical reader 영향 0, UI authority 0 |
| current proof unavailable/stale/ambiguous | `UNJUDGED/UNUSABLE` | risk increase 0; §89.3 exact continuation allowlist only |
| legacy scenario/decision without typed refs | `LEGACY_UNPROVEN` | 구조 재선택·risk increase 0 |
| backup/archive/restore probe failure | retention `HOLD_UNKNOWN` | canonical hot delete 0 |
| generated census/composition mismatch | `CUTOVER_NOT_ADMITTED` | target authority activation 0 |
| D02 forbidden capability import/call | accepted S0 | hard block |

## 93. D02-09 executable acceptance 의무

1. canonical map/set/order/time/rational tick encoding permutation parity와 golden bytes.
2. NaN/infinity/-0.0/locale/timezone/unknown enum/optional-null 혼동 reject.
3. decode→encode bytes와 content/semantic/publication typed digest parity.
4. domain/type/schema/subject substitution digest collision 0.
5. same key+same bytes retry: COMMITTED는 same ref, PREPARED/VISIBLE은 eventual same ref 또는 `RECOVERY_REQUIRED(delivery_id)`; cardinality 1.
6. same key+different bytes conflict/quarantine, same content+legal different delivery separate publication.
7. named T1 statement failpoint(content/edge/stage-slot/pending)은 COMMIT 전 durable row 0; PREPARED/VISIBLE/COMMITTED commit·response ack crash 행렬.
8. PREPARED/VISIBLE reader/outbox/query visibility 0.
9. recovery availability는 recovery observation time이며 backdate 0; reconciler 두 번 parity.
10. two writers same head: same payload는 one physical delivery/same eventual ref, different payload는 one winner/one conflict.
11. close-before-T1은 publication 0; T1-before-close는 reserved token으로 finalize; ABA head epoch/stale token reject.
12. disjoint scopes concurrent commit 둘 다 성공.
13. simultaneous birth CandidateConsumptionKey: same semantic/new occurrence는 별개, same occurrence concurrent writer는 exactly one;
    multi-head merge/split/tombstone whole-manifest partial commit 0.
14. pending head와 committed head 분리; invisible predecessor assembly 0.
15. post-cutoff append/correction가 pinned read result bytes를 바꾸지 않음.
16. cross-store numeric sequence 비교와 implicit latest read 0.
17. shared query/relation `DERIVED_ARTIFACT`가 base head/candidate/lineage digest를 byte-identical로 유지;
    mutation row 주입은 INVALID_SPEC rollback, COMMITTED 전 consumer decision/effect 0.
18. 현 generated binding의 `ATOMIC_EMBED` 0; future admission fixture는 concrete owner schema/API·both-or-neither·owner-txn ref mint를 검증.
19. persisted binding registry XOR CHECK, shared/embed slot constraint, double semantic invocation과 unregistered route 0.
20. vNext scenario identity가 query digest/actual-used refs/geometry derivation/schema+recipe version을 결박; same-version divergence+legs rollback.
21. 04 actual-used geometry derivation replay와 copied band exact equality.
22. D02 outbound opaque 05 fixture가 birth/current ref bytes/digest를 semantic 해석 없이 보존; D05 meaning/admission은 별도 승인 의무.
23. D02 outbound opaque 06/07 fixture가 claim→effect ref bytes/digest를 semantic 해석 없이 보존; D06 meaning/admission은 별도 승인 의무.
24. 08 birth/current refs 병렬 저장, latest rebuild 0; ENTRY/ADD exact ref same-txn 및 continuation exact allowlist.
25. 09 attribution이 exact effect/decision/publication/query/hit refs를 resolve.
26. generated old inventory exact equality와 permutation stability.
27. A/B/S/L2 4, blueprint 13+materializer/opinion_anchor/pattern_retest, nearest10/between1의 exact file+symbol+AST-access-kind set;
    `DetectionContext.level_book`/`materialize_scenario(level_book)`/direct helper 재삽입 시 census fail.
28. unregistered producer/consumer, missing actual-used ref, UI authority=true, legacy reexport production import가 각각 fail.
29. bootstrap cold restart 뒤 catalog/runtime/callsite/store schema digest bidirectional closure.
30. offline old fixture→target semantic mapping과 target-only production composition; runtime dual-write/env fallback 0.
31. logical bytes/ref/edge tamper+DB integrity intact는 scope quarantine; physical page/WAL/header/FK/schema/root corruption은 whole epoch UNUSABLE.
32. unaffected scope는 readable, corrupt row delete/restamp/latest recompute 0.
33. `SchemaCohortManifestRef` exact equality: levels EMPTY→V1+modified owner stores의 version/path/digest/route, each DDL failpoint,
    rerun twice, unknown/extra/missing cohort reject, historical IDs/bytes/ref 불변.
34. owner retention outbox/high-watermark/direct recheck+RetentionDecision; immutable identity+append-only location event/archive exact bytes 후 hot blob만 removal.
35. multi-store `BackupSetManifest`, skewed owner/levels cut reject, empty-path restore ref closure, old IDs 보존+새 append epoch.
36. levels/store/app pipeline/D02 bootstrap adapter의 forbidden capability 0; injected order/network/env call fail;
    general bootstrap는 isolated adapter 사용+D02→Entry/Execute approved handoff 외 reachable edge 0.
37. named SQLITE_BUSY/FULL/IOERR/CORRUPT failpoint에서 typed failure, ENTRY/ADD/structure action 0, raw fallback 0.
38. 동일 failure에서 effect recovery 후 already-committed protection/fill, full flatten, quantity-only reduce, risk-increasing order cancel만 계속.
39. observation summary는 committed projection에서만 생성되고 3-day prune가 canonical refs를 건드리지 않음.
40. CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay 등급별 input/result identity와 production namespace 격리.

## 94. D02-08 결정 제안표

| ID | 제안 | 상태 |
|---|---|---|
| D02-08A1 | contracts/codec/assembly/publication/query/infra store/app pipeline owner 파일 분리 | DECIDED |
| D02-08A2 | levels semantic code는 sqlite/app/risk/execute/network/env import 0 | DECIDED |
| D02-08A3 | assembly는 append request만, receipt/store identity는 infra store만 생성 | DECIDED |
| D02-08A4 | dedicated `levels.sqlite3`를 canonical authority로 사용 | DECIDED |
| D02-08A5 | observation snapshots levels_json은 authority=false lossy projection으로만 유지 | DECIDED |
| D02-08A6 | WAL+foreign_keys+synchronous 정책과 readback mismatch fail-close | DECIDED |
| D02-08A7 | content identity/blob/location-event/delivery/stage-slot/head/lineage/binding/quarantine/archive table 분리 | DECIDED |
| D02-08A8 | immutable content identity+append-only location events 영구 보존; hot blob만 verified archive+RetentionDecision 후 delete | DECIDED |
| D02-08A9 | committed head와 pending transition을 별도 필드/authority로 분리 | DECIDED |
| D02-08A10 | PREPARED는 pending만 claim하고 COMMITTED에서만 committed head advance | DECIDED |
| D02-08A11 | composite scope/head/content/lineage/stage/epoch/candidate ABA-safe CAS | DECIDED |
| D02-08A12 | merge/split/tombstone multi-head transition whole-manifest one transaction | DECIDED |
| D02-08A13 | mutation tag closed union; catalog transition만 head/lineage mutation, derived query/relation/major는 mutation 0 | DECIDED |
| D02-08A14 | VISIBLE은 reader/outbox/query authority 0 | DECIDED |
| D02-08A15 | recovery finalize는 recovery observation time 사용, availability backdate 0 | DECIDED |
| D02-08A16 | retry cardinality 1; pending은 eventual ref 또는 RECOVERY_REQUIRED, same key/different bytes conflict | DECIDED |
| D02-08A17 | logical corruption만 scope 격리; physical SQLite corruption은 whole epoch UNUSABLE | DECIDED |
| D02-08A18 | typed PublicationReadBoundary와 acquired-at fence; implicit latest/cross-store scalar sequence 비교 금지 | DECIDED |
| D02-08A19 | current cutover의 03/04/08 query durability는 shared COMMITTED route로 통일 | DECIDED |
| D02-08A20 | 현 embed route 0; future는 owner-approved concrete API/schema의 one physical transaction일 때만 허용 | DECIDED |
| D02-08A21 | shared+embedded double authority와 cross-SQLite atomicity 주장 금지 | DECIDED |
| D02-08A22 | vNext scenario/thesis/entry identity에 query digest·actual-used refs·geometry·recipe version 동시 결박 | DECIDED |
| D02-08A23 | scenario same ID/different payload를 IGNORE하지 않고 conflict+whole rollback | DECIDED |
| D02-08A24 | runtime activation은 D05/D06 승인+구현·07 exact-ref persistence를 hard predecessor로 요구 | DECIDED |
| D02-08A25 | ENTRY/ADD/risk-increase effect는 approved claim exact refs를 same owner transaction에 verbatim 보존 | DECIDED |
| D02-08A26 | 08은 birth/current refs를 병렬 저장하고 action-class authority를 effect truth에 고정 | DECIDED |
| D02-08A27 | 09가 saved exact refs로 attribution하고 level/query 재계산 금지 | DECIDED |
| D02-08A28 | boot는 levels failure를 LevelAuthorityUnavailable로 격리하고 effect recovery+exact continuation allowlist를 먼저 보장 | DECIDED |
| D02-08A29 | scan mark publication과 structural authority failure를 분리하되 raw book fallback 금지 | DECIDED |
| D02-08A30 | store/query failure 시 entry·ADD·structure-dependent action abstain/reject | DECIDED |
| D02-08A31 | failure continuation은 committed protection/fill·full flatten·quantity reduce·risk-increasing order cancel로 exact allowlist | DECIDED |
| D02-08A32 | implementation foundation은 production composition에서 unreachable하게 검증 | DECIDED |
| D02-08A33 | one composition target-only cutover, runtime dual-write/shadow/cohort/env fallback 금지 | DECIDED |
| D02-08A34 | offline fixture/semantic replay만 old-target 비교에 사용 | DECIDED |
| D02-08A35 | generated exact file+symbol+AST-access inventory·runtime composition·persisted durability binding closure | DECIDED |
| D02-08A36 | direct partition/special/helper/latest rebuild production authority 0이 activation gate | DECIDED |
| D02-08A37 | old canonical bytes/digest in-place migration rewrite 금지 | DECIDED |
| D02-08A38 | explicit version codec 또는 UNSUPPORTED_VERSION, silent default migration 금지 | DECIDED |
| D02-08A39 | semantic-major migration은 source-linked 새 artifact/publication | DECIDED |
| D02-08A40 | D01-06 reference-closure retention/HOT-WARM-ARCHIVED-PRUNABLE 상속 | DECIDED |
| D02-08A41 | owner same-txn retention outbox·high-watermark·direct recheck·HOLD_UNKNOWN 전 prune 금지 | DECIDED |
| D02-08A42 | backup은 SQLite backup API/WAL-coherent snapshot+chain/schema/checksum manifest | DECIDED |
| D02-08A43 | cross-store BackupSetManifest+skew reject+historical ref identity-preserving restore proof | DECIDED |
| D02-08A44 | logical/physical corruption 분리; old ref 재-mint 금지, 새 append만 recovery epoch | DECIDED |
| D02-08A45 | levels/store/app pipeline/D02 bootstrap adapter forbidden capability 0+일반 bootstrap symbol-scoped edge gate를 S0로 고정 | DECIDED |
| D02-08A46 | D02-09에 D02-owned executable 40개를 착지; D05/D06 semantics/admission은 별도 owner 의무 | DECIDED |

D02-08은 대표님이 2026-07-30 승인했다. 이 승인은 code ownership·canonical store·transaction/recovery·durability
route·end-to-end composition·cutover·retention 설계만
확정한다. 실제 파일 구현, D05/D06 outbound 계약 승인, consumer cutover, backup/restore 실행 증거, D02-09 fault matrix, Phase 완료를
의미하지 않는다.

# D02-09 — acceptance proof·fault injection·final evidence 설계

## 95. 현재 판정과 핵심 질문

D02 canonical store/query/pipeline/proof harness는 현재 구현되지 않았다. 따라서 §93의 40개는 **acceptance obligation**이지
passing evidence가 아니다. D02-09는 다음을 결정한다.

1. 40개 계약을 어떤 exact test file/case/oracle/fault class가 소유하는가?
2. semantic exception, real SQLite engine error, abrupt process death, physical power loss를 어떻게 구분하는가?
3. harness가 자기 verdict를 조작하거나 case를 빼고도 green이 되지 않음을 누가 재계산하는가?
4. SQLite container byte가 아닌 canonical logical truth/ref closure를 어떤 root로 비교하는가?
5. 03→09 실제 consumer에 raw/latest/UI fallback이 없고 exact ref만 사용됨을 어떻게 증명하는가?
6. D05/D06 미승인 semantics, future atomic embed, real IOERR VFS처럼 현재 실행 불가한 항목을 어떻게 위장 PASS하지 않는가?

## 96. proof architecture — D01 artifact contract 상속

D02는 D01-09 §16.3 F0와 §16.6~16.7의 process-tree OS default-deny egress, append-only attempt ledger,
`ProofRunStarted`, `AcceptanceRequirementManifest`, `AcceptanceCaseCatalog`,
`ProofCaseSpec`, `FaultInjectionAck`, `OracleResult`, `RawEvidenceBundle`, `IndependentVerifierManifest`,
`PASS|FAIL|INVALID|INCONCLUSIVE`를 그대로 상속한다. 평행 proof type/verdict를 신설하지 않는다.

```text
sealed AcceptanceRequirementManifest(D02-ACC-01..D02-ACC-40)
  → verifier-owned AcceptanceCaseCatalog(exact case+parameter universe)
  → runner-owned raw execution only
  → FaultInjectionAck + canonical snapshots + process traces
  → independent verifier recomputes every OracleResult
  → RequirementCoverageIndex exact-bidirectional closure
  → all mandatory PASS + unresolved S0 0 = D02 proof closure
```

- runner는 expected verdict를 결정하지 않고 raw fact만 생성한다.
- verifier는 `auto_trade`, runner, target codec/root/query helper, `tests.auto_trade.level_*`를 import하지 않는다. stdlib와 sealed
  `oracle_spec.json`/static golden만으로 canonical encoding, logical row/set root, ref closure, coverage를 독자 구현한다. target public
  reader는 raw observation 생성에만 호출할 수 있고 oracle 재계산에는 사용할 수 없다. production root helper가 거짓 root를 내도록
  poison한 mutation fixture도 verifier가 잡지 못하면 campaign 전체가 `INVALID`다.
- expected case set과 submitted set은 양방향 exact equality여야 하며 glob 0파일/vacuous pass는 `INVALID`다.
- flaky retry로 PASS를 얻지 않는다. 동일 sealed seed/schedule의 재실행은 reproducibility 증거이며 첫 FAIL을 삭제하지 않는다.

## 97. exact implementation/test/evidence ownership

### 97.1 shared test infrastructure

| file | ownership |
|---|---|
| `tests/auto_trade/level_fixtures.py` | canonical content/request/query/ref, fake calibrated clock, logical-root snapshot fixture |
| `tests/auto_trade/level_faults.py` | test-only `LevelStoreConnection` proxy/fault schedule, subprocess barrier/exit controller; production import 0 |
| `tests/auto_trade/fixtures/levels/acceptance_case_catalog.json` | exact case/parameter/oracle/minimum-cardinality universe; committed static digest |
| `tests/auto_trade/fixtures/levels/cutover_inventory_manifest.json` | exact file+symbol+AST-access-kind+binding/capability expected set |
| `tests/auto_trade/fixtures/levels/capability_manifest.json` | exact file+symbol+capability class별 allowed/forbidden/total conservation contract |
| `tests/auto_trade/fixtures/levels/oracle_spec.json` | verifier-owned canonicalization/root/ref-closure 규격과 import denylist |
| `tests/auto_trade/fixtures/levels/schema_cohort_manifest.json` | levels EMPTY→V1 + scenario/decision/effect current→target exact versions/path/digest/route |
| `tests/auto_trade/fixtures/levels/codec_v1_golden.json` | independently reviewed canonical hex/digest/reject corpus; runtime regeneration 금지 |
| `tests/auto_trade/fixtures/levels/schema_cohorts/*.sqlite3` | committed immutable golden DBs; test-time generation/overwrite 금지 |
| `scripts/diagnostics/run_levels_d02_acceptance.py` | sealed input 검증, pytest/subprocess execution, raw bundle append; verdict 계산 0 |
| `scripts/diagnostics/verify_levels_d02_evidence.py` | runner code import 0; raw bundle→oracle/verdict/coverage/root 독립 재계산 |

test helper/fault schedule는 `00_auto_trade/src` 아래에 두지 않는다. semantic `LevelPublicationStore` port는
`levels/publication.py`가 소유하되 low-level DB seam은 sqlite 비의존 protocol로 `infra/level_publications.py`가 소유한다.

```text
LevelStoreConnectionFactory.open(path, *, timeout_s, open_mode, row_policy) -> LevelStoreConnection
LevelStoreConnection.begin(mode: DEFERRED|IMMEDIATE|EXCLUSIVE) -> None
LevelStoreConnection.execute(operation_id, sql, params=(), observer) -> LevelStoreResult(rows, rowcount, lastrowid)
LevelStoreConnection.commit(step) / rollback(step) / close()
LevelStoreConnection.in_transaction() -> bool
LevelStoreConnection.backup_to(step, destination, *, pages, sleep_s, progress) -> BackupReceipt
LevelStoreConnection.engine_error(exc) -> SqliteEngineErrorEvidence(code?, name?, runtime_capability)
```

`execute`는 statement 직전/직후에 `observer.reach(operation_id, BEFORE|AFTER, statement_ordinal)`을 반드시 emit하며 한 operation ID는
정확히 한 SQL statement만 소유한다. migration은 ordered statement별 `execute`만 허용하고 native `executescript` 및 복수 statement
SQL을 금지한다. begin/commit/rollback/backup도 각 phase event를 emit한다. 각 method는 정확히 한 `LevelStoreOperation` ID를 받고
context manager는 정상 exit=commit을 암묵 수행하지 않는다. result rows는
tuple-only이고 cursor/raw connection escape는 0이다. read-only/open URI/foreign-key/WAL/busy-timeout/row policy는 typed argument와
post-open assertion으로 봉인한다. `SqliteLevelStoreConnectionFactory`가 concrete SQLite를 구현하고 production composition manifest가
그 exact type/code digest만 결박한다.
calibrated clock도 같은 방식의 typed port다. fault plan/env/CLI flag/test helper가 `app/level_pipeline_bootstrap.py`
transitive graph에 들어가면 S0 fail이다.

### 97.2 acceptance-to-test exact map

| acceptance | exact test owner | mandatory proof class |
|---:|---|---|
| 1~4 | `tests/auto_trade/levels/test_publication_codec.py` | Hypothesis permutation/property + static golden/reject corpus + digest domain mutation |
| 5~6, 8~9 | `tests/auto_trade/infra/test_level_publication_store.py` | retry/conflict/state visibility/recovery clock/reconcile-twice |
| 7, 10~13 | `tests/auto_trade/infra/test_level_publication_faults.py` | named statement fault, multiprocessing `spawn`+Barrier writers, stage-slot interleaving, ABA/disjoint/whole-manifest |
| 14~17 | `tests/auto_trade/levels/test_query_publication.py` | pending/committed separation, pinned cutoff, typed read boundary, DERIVED_ARTIFACT no-mutation |
| 18~19 | `tests/auto_trade/levels/test_binding_registry.py` | current embed cardinality 0, SHARED XOR slots, unregistered/double route reject |
| 20~21 | `tests/auto_trade/scenario/test_level_query_cutover.py` | vNext identity+actual-used derivation/copy parity, divergent whole rollback |
| 22 | `tests/auto_trade/entry/test_level_ref_handoff.py` | D02-owned opaque birth/current bytes+digest preservation only |
| 23 | `tests/auto_trade/risk/test_level_ref_handoff.py` | D02-owned opaque claim→effect bytes+digest preservation only |
| 24 | `tests/auto_trade/manage/test_level_ref_handoff.py` | birth/current refs, ENTRY/ADD same-txn exact refs, failure continuation exact allowlist |
| 25 | `tests/auto_trade/learn/test_level_attribution.py` | saved effect/decision/publication/query/hit exact resolver, latest recompute 0 |
| 26~28 | `tests/auto_trade/levels/test_cutover_census.py` | exact manifest permutation, AST alias/re-export/dynamic/reflection mutation fixtures |
| 29~30 | `tests/auto_trade/app/test_level_pipeline_bootstrap.py` | fresh-process cold boot/composition closure, offline mapping, target-only authority |
| 31~32 | `tests/auto_trade/infra/test_level_corruption_policy.py` | logical tamper vs physical page/header/WAL corruption, unaffected-scope/root oracles |
| 33 | `tests/auto_trade/infra/test_level_schema_cohorts.py` | static golden DBs, exact cohort registry, every DDL seam, rerun-two, missing/extra/unknown |
| 34~35 | `tests/auto_trade/infra/test_level_retention_backup.py` | owner HWM/outbox/direct scan, archive bytes, BackupSet skew, empty restore/recovery epoch |
| 36 | `tests/auto_trade/levels/test_capability_firewall.py` | whole-file+symbol graph+runtime tripwire, forbidden import/call/credential/network injections |
| 37 | `tests/auto_trade/infra/test_level_sqlite_fault_policy.py` | typed SQLite code/evidence and failure disposition matrix |
| 38 | `tests/auto_trade/app/test_level_failure_continuation.py` | exact continuation action matrix; raw/latest/UI poison |
| 39 | `tests/auto_trade/app/test_level_projection_isolation.py` | committed projection only, 3-day projection prune before/after canonical root equality |
| 40 | `tests/auto_trade/levels/test_replay.py` | CODEC/STATE/SEMANTIC/COUNTERFACTUAL identities + production namespace pre/post root |

existing tests를 수정해 target proof로 위장하지 않고 상기 owner file가 exact requirement ID를 소유한다. 필요한 현행
consumer fixture만 import/reuse하며 D02 nodeid/ProofCaseSpec 없이 existing green test를 coverage로 계산하지 않는다.

### 97.3 sealed case-family/oracle map

공통 oracle ID는 `O0=catalog/trace cardinality`, `O1=logical row/set root`, `O2=internal state/count/set`,
`O3=public authority/ref`, `O4=integrity+semantic closure`, `O5=calibrated time`, `O6=fresh reopen/reconcile`,
`O7=process/fault linearization`, `O8=capability-effect ledger`, `O9=namespace/file inventory`, `O10=BackupSet/retention`,
`O11=opaque access trace`, `O12=composition fingerprint`이다. 모든 case는 O0를 가지며 아래 oracle 집합은 **추가 mandatory**다.
`nodeid`는 exact owner file의 `::<test_name>` suffix이고 catalog는 positive/negative parameter row를 명시된 최소수 이상으로
고정한다. 구현 때 row를 늘릴 수는 있지만 줄이거나 alias case로 합치면 catalog version 승인 전 `INVALID`다.

| req | positive case | negative case | exact nodeid suffix | fault/fresh | mandatory oracle | min rows |
|---:|---|---|---|---|---|---:|
| 01 | ACC01-P-GOLDEN | ACC01-N-PERMUTE | `::test_acc01_canonical_golden` | fresh TZ/locale/hashseed | O1,O6 | 8 |
| 02 | ACC02-P-BOUNDARY | ACC02-N-NONCANON | `::test_acc02_reject_noncanonical` | fresh TZ/locale | O1,O6 | 12 |
| 03 | ACC03-P-ROUNDTRIP | ACC03-N-DIGEST-MUT | `::test_acc03_roundtrip_digest_domains` | fresh hashseed | O1,O6 | 6 |
| 04 | ACC04-P-DOMAIN | ACC04-N-SUBSTITUTE | `::test_acc04_domain_separation` | fresh hashseed | O1,O6 | 8 |
| 05 | ACC05-P-SAME-RETRY | ACC05-N-PENDING-RETRY | `::test_acc05_retry_identity` | T1/T3 reply seams,Y | O1,O2,O3,O6,O7 | 6 |
| 06 | ACC06-P-LEGAL-DELIVERY | ACC06-N-CONFLICT | `::test_acc06_conflict_quarantine` | T1 payload seam,Y | O1,O2,O4,O6 | 4 |
| 07 | ACC07-P-COMMITTED | ACC07-N-EACH-STATEMENT | `::test_acc07_statement_crash_matrix` | every T1 label,Y | O1,O2,O3,O6,O7 | label set×2 |
| 08 | ACC08-P-COMMITTED-VISIBLE | ACC08-N-PREPARED-VISIBLE | `::test_acc08_visibility_states` | pre/post commit,Y | O2,O3,O6,O7 | 6 |
| 09 | ACC09-P-RECOVERY-NOW | ACC09-N-BACKDATE | `::test_acc09_recovery_clock` | recovery labels,Y | O1,O2,O5,O6 | 4 |
| 10 | ACC10-P-SAME-PAYLOAD | ACC10-N-DIFFERENT | `::test_acc10_same_head_writers` | writer barrier,Y | O1,O2,O6,O7 | 4 |
| 11 | ACC11-P-RESERVED-TOKEN | ACC11-N-ABA-STALE | `::test_acc11_close_reserve_aba` | close/reserve labels,Y | O1,O2,O6,O7 | 4 |
| 12 | ACC12-P-DISJOINT | ACC12-N-SAME-SCOPE | `::test_acc12_scope_contention` | writer barrier,Y | O1,O2,O6,O7 | 4 |
| 13 | ACC13-P-NEW-OCCURRENCE | ACC13-N-PARTIAL-MANIFEST | `::test_acc13_birth_merge_split_atomicity` | T3 labels,Y | O1,O2,O4,O6,O7 | 8 |
| 14 | ACC14-P-COMMITTED-HEAD | ACC14-N-PENDING-PREDECESSOR | `::test_acc14_pending_committed_split` | — | O1,O2,O3 | 4 |
| 15 | ACC15-P-PINNED | ACC15-N-POST-CUTOFF | `::test_acc15_pinned_cutoff` | — | O1,O3 | 4 |
| 16 | ACC16-P-STORE-SCOPE | ACC16-N-CROSSSTORE-LATEST | `::test_acc16_sequence_scope_no_latest` | — | O1,O3,O8 | 6 |
| 17 | ACC17-P-DERIVED | ACC17-N-MUTATE-PRECOMMIT | `::test_acc17_derived_no_mutation` | before commit,Y | O1,O2,O3,O6 | 4 |
| 18 | ACC18A-P-ZERO + ACC18B-P-ATOMIC | ACC18A-N-UNAPPROVED + ACC18B-N-REF-ONLY + ACC18B-N-DECISION-ONLY | `::test_acc18_binding_atomic_embed` | owner txn semantic+death,Y | O1,O2,O3,O6,O7,O12 | 6 |
| 19 | ACC19-P-XOR | ACC19-N-DOUBLE-UNREGISTERED | `::test_acc19_registry_xor` | — | O2,O12 | 4 |
| 20 | ACC20-P-VNEXT | ACC20-N-DIVERGENT + ACC20-N-PARTIAL-LEGS | `::test_acc20_vnext_identity_rollback` | owner txn semantic+death,Y | O1,O2,O3,O6,O7,O12 | 6 |
| 21 | ACC21-P-GEOMETRY | ACC21-N-COPY-DIVERGE | `::test_acc21_actual_used_geometry` | — | O1,O3 | 4 |
| 22 | ACC22-P-OPAQUE05 | ACC22-N-SEMANTIC-ACCESS | `::test_acc22_entry_opaque_handoff` | fresh poison,Y | O3,O8,O11 | 6 |
| 23 | ACC23-P-OPAQUE0607 | ACC23-N-SEMANTIC-ACCESS | `::test_acc23_risk_opaque_handoff` | fresh poison,Y | O3,O8,O11 | 6 |
| 24 | ACC24-P-SAME-TXN-REF | ACC24-N-STALE-STRUCTURE + ACC24-N-PARTIAL-OWNER | `::test_acc24_manage_exact_ref_txn` | owner txn semantic+death,Y | O1,O2,O3,O6,O7 | 10 |
| 25 | ACC25-P-EXACT-RESOLVE | ACC25-N-LATEST-REBUILD | `::test_acc25_learning_exact_attribution` | fresh reopen,Y | O1,O3,O6 | 6 |
| 26 | ACC26-P-INVENTORY | ACC26-N-MISSING-EXTRA | `::test_acc26_inventory_exact_set` | — | O8,O12 | 4 |
| 27 | ACC27-P-CENSUS | ACC27-N-ALIAS-REFLECT | `::test_acc27_callsite_census` | mutation fixture | O8,O12 | 8 |
| 28 | ACC28-P-REGISTERED | ACC28-N-ROUTE-AUTHORITY | `::test_acc28_route_rejections` | mutation fixture | O8,O12 | 8 |
| 29 | ACC29-P-COLD-BOOT | ACC29-N-DIGEST-MISMATCH | `::test_acc29_cold_composition_closure` | fresh process,Y | O6,O8,O12 | 4 |
| 30 | ACC30-P-OFFLINE-SEMANTIC-MAP + ACC30-P-CANDIDATE-ONLY | ACC30-N-DUAL-FALLBACK | `::test_acc30_target_only_candidate` | hermetic fresh,Y | O1,O3,O8,O9,O12 | 6 |
| 31 | ACC31-P-LOGICAL-QUARANTINE | ACC31-N-PHYSICAL-EPOCH | `::test_acc31_corruption_disposition` | row/page/header/WAL/FK/schema/root,Y | O1,O2,O4,O6 | 12 |
| 32 | ACC32-P-UNAFFECTED | ACC32-N-DELETE-RESTAMP | `::test_acc32_scope_isolation` | corruption,Y | O1,O2,O3,O6 | 6 |
| 33 | ACC33-P-COHORT-RERUN | ACC33-N-EACH-DDL | `::test_acc33_schema_cohort_matrix` | each DDL before/after,Y | O1,O4,O6,O9 | cohort-step×2 |
| 34 | ACC34-P-ARCHIVE | ACC34-N-HOLD-UNKNOWN | `::test_acc34_retention_crash_matrix` | each retention seam,Y | O1,O2,O6,O7,O10 | 12 |
| 35 | ACC35-P-EMPTY-RESTORE | ACC35-N-SKEWED-BACKUP | `::test_acc35_backup_restore_matrix` | each backup seam,Y | O1,O4,O6,O7,O9,O10 | 12 |
| 36 | ACC36-P-DECLARED-CAPS | ACC36-N-EACH-CAPABILITY | `::test_acc36_capability_conservation` | OS deny child tree,Y | O7,O8,O12 | capability class×2 |
| 37 | ACC37-P-TYPED-ENGINE | ACC37-N-EACH-ENGINE | `::test_acc37_sqlite_fault_disposition` | BUSY/FULL/IOERR/CORRUPT,Y | O1,O2,O4,O6,O7 | 8 |
| 38 | ACC38-P-ALLOWED-CONTINUE | ACC38-N-FORBIDDEN-ACTION | `::test_acc38_failure_continuation` | each engine class,Y | O2,O3,O6,O8 | 12 |
| 39 | ACC39-P-PROJECTION | ACC39-N-PRUNE-CANONICAL | `::test_acc39_projection_isolation` | fake time | O1,O2,O3,O9 | 4 |
| 40 | ACC40-P-EACH-GRADE | ACC40-N-NAMESPACE-WRITE | `::test_acc40_replay_grade_isolation` | fresh per grade,Y | O1,O3,O6,O8,O9 | grade×2 |

ACC18은 하나의 requirement 안에 `ACC18A(current zero/reject)`와 `ACC18B(future concrete owner both-or-neither)` 두 mandatory
subcase를 가진다. ACC18B owner schema/API가 승인·구현되기 전 verdict는
`INCONCLUSIVE(reason_code=BLOCKED_OWNER_ATOMIC_EMBED_SCHEMA)`이고 40/40 closure도 0이다. current 절반만 PASS로 합산하지 않는다.
owner schema 승인 시 catalog는 `ACC18B-P-ATOMIC`, `ACC18B-N-REF-ONLY`, `ACC18B-N-DECISION-ONLY`와
두 `ATOMIC_EMBED_*` label의 semantic exception+abrupt death/fresh reopen 행을 삭제 없이 materialize해야 한다.

## 98. named failure and crash taxonomy

### 98.1 semantic transaction labels

```text
T1_AFTER_CONTENT_IDENTITY / T1_AFTER_BLOB / T1_AFTER_DEPENDENCY_EDGES
T1_AFTER_STAGE_SLOT_RESERVE / T1_AFTER_PENDING_CLAIMS / T1_BEFORE_COMMIT / T1_AFTER_COMMIT_BEFORE_REPLY
T2_AFTER_STATE_UPDATE / T2_AFTER_VISIBILITY_SEQUENCE / T2_BEFORE_COMMIT / T2_AFTER_COMMIT_BEFORE_OBSERVE
T3_AFTER_FINAL_ID / T3_AFTER_AVAILABILITY_SEQUENCE / T3_AFTER_HEAD_ADVANCE
T3_AFTER_PENDING_CLEAR / T3_AFTER_CANDIDATE_COMMIT / T3_AFTER_OUTBOX
T3_BEFORE_COMMIT / T3_AFTER_COMMIT_BEFORE_ACK
ATOMIC_EMBED_AFTER_REF_BEFORE_DECISION / ATOMIC_EMBED_AFTER_DECISION_BEFORE_COMMIT
SCENARIO_VNEXT_AFTER_IDENTITY_BEFORE_LEGS / SCENARIO_VNEXT_AFTER_LEGS_BEFORE_COMMIT
OWNER_EFFECT_AFTER_EXACT_REFS / OWNER_EFFECT_AFTER_CLAIM_BEFORE_EFFECT / OWNER_EFFECT_BEFORE_COMMIT
STAGE_CLOSE_BEFORE_RESERVE / STAGE_CLOSE_AFTER_RESERVE
RECOVERY_AFTER_VERIFY / RECOVERY_AFTER_T2 / RECOVERY_AFTER_T3_BEFORE_RECEIPT
MIGRATION_BEFORE_<cohort>_<step_id> / MIGRATION_AFTER_<cohort>_<step_id>
MIGRATION_AFTER_RECEIPT_BEFORE_COMMIT
ARCHIVE_AFTER_COPY / ARCHIVE_AFTER_VERIFY
RETENTION_BEFORE_DECISION_COMMIT / RETENTION_AFTER_DECISION_COMMIT_BEFORE_BLOB_DELETE
RETENTION_AFTER_BLOB_DELETE_BEFORE_DELETION_PROOF / RETENTION_AFTER_DELETION_PROOF
RETENTION_AFTER_OWNER_HWM_PIN_BEFORE_NEW_REF / RETENTION_AFTER_LOCATION_EVENT
BACKUP_AFTER_OWNER_SCENARIO / BACKUP_AFTER_OWNER_EFFECT / BACKUP_AFTER_OWNER_DECISION / BACKUP_AFTER_OWNER_LEARNING
BACKUP_AFTER_LEVELS_SNAPSHOT / BACKUP_AFTER_MANIFEST_SEAL / BACKUP_AFTER_READY_PUBLISH
RESTORE_AFTER_INTEGRITY / RESTORE_AFTER_RECONCILE / RESTORE_BEFORE_READY
```

label set/version/digest는 case catalog에 선봉하고 missing/unreached/duplicate ack는 `INVALID`다. pre-COMMIT fault는 durable mutation 0,
post-COMMIT fault는 response/receipt만 없고 committed state는 존재해야 한다.

### 98.2 서로 대체할 수 없는 3개 fault class

| class | mechanism | 증명 범위 | 금지 서술 |
|---|---|---|---|
| semantic exception | test-only connection proxy/trigger가 named step에 exception | rollback/state/oracle/error mapping | process crash, fsync, power loss |
| real SQLite engine | BUSY=`BEGIN IMMEDIATE` holder, FULL=bounded `max_page_count`, logical/physical corruption fixture, approved faulting VFS IOERR | SQLite result code+reopen+typed disposition | mock만으로 engine fault PASS |
| abrupt child death | `multiprocessing spawn` child + parent Barrier, child `os._exit(86)` 또는 parent SIGKILL, fresh child reopen | process-death/WAL recovery/reconcile/idempotency | 실제 전원손실·storage-hardware durability |

real IOERR는 stdlib exception 조작으로 PASS하지 않는다. 프로젝트 하한 Python 3.9에서 `sqlite3` exception의
`sqlite_errorcode/sqlite_errorname` 존재를 전제하지 않는다. runner 시작 시 이 두 attribute를 실제 유발한 BUSY/FULL exception으로
capability probe하고 없으면 message parsing이나 이름 추정 없이
`INCONCLUSIVE(reason_code=BLOCKED_SQLITE_RESULT_CODE_RUNTIME)`다. 지원 runtime 상향, APSW/ctypes bridge, repository-owned
fault VFS 어느 것도 D02-09에서 자동 승인하지 않는다. controllable real IOERR VFS의 source/version/hash/vetting이 별도 승인되지
않으면 IOERR case는 `INCONCLUSIVE(reason_code=BLOCKED_UNAPPROVED_FAULT_VFS)`이고 acceptance 37/whole campaign은 PASS할 수 없다.
D02-09 설계 승인은 runtime/dependency/VFS 설치 승인이 아니다.

abrupt child fault는 `REACHED(label, statement_ordinal)` 기록 후 child가 정지하고, parent가 ledger fsync와 exact ordinal을 확인해
`ACK`, 그 뒤에만 kill/release한다. `REACHED → ACK` 사이 또는 ACK 뒤 release 전 추가 DB statement가 1개라도 관측되면 `INVALID`다.

## 99. deterministic oracle set

모든 case의 공통 필수 oracle은 O0(case identity, parameter cardinality, trace completeness)이다. 나머지는 §97.3의 requirement별
mandatory subset으로만 적용하며 verifier가 임의 생략하거나 무관 case에 억지 적용하지 않는다.

1. table/schema version을 결박하고 PK 정렬 canonical row bytes를 hash한 `LogicalStoreRoot`.
2. publication/head/pending/candidate/outbox/receipt/location/retention 각 count + canonical set digest.
3. public reader/query/outbox의 PREPARED/VISIBLE cardinality 0와 COMMITTED exact ref cardinality.
4. `PRAGMA integrity_check`, `foreign_key_check`, store/journal/epoch, sequence/head/ref/dependency closure. integrity PASS는 semantic
   tamper PASS를 의미하지 않으며 digest/ref oracle를 별도 적용한다.
5. fake calibrated clock으로 recovery availability가 recovery observation time이고 backdate 0임을 비교.
6. fresh process reopen+reconciler 2회 후 ref/digest/state/root parity.
7. subprocess PID/start/exit/signal, `REACHED→parent ACK→death release` statement ordinal, COMMIT 후에만 존재하는 receipt JSON.
8. `CapabilityEffectLedger`의 declared allowed/forbidden/total, observed total, unclassified와 public request,
   credential/sign/private/order/account call, production write, raw/latest/UI fallback, duplicate claim/fill counters.
9. replay/restore 전후 production DB logical roots, file inventory, namespace write counter equality.
10. owner BackupSet member/high-watermark/ref sequence closure와 retention direct-owner scan result.

SQLite 파일 전체 byte equality는 WAL/page/freelist layout에 좌우되므로 canonical truth oracle로 사용하지 않는다.

## 100. S0 capability·fallback·continuation hostile proof

### 100.1 capability-zero

- sealed `capability_manifest.json`은 exact `file+symbol+capability_class` 행마다 `declared_allowed`, `declared_forbidden`,
  `declared_total`을 가진다. **candidate-composition ledger**에서 verifier는
  `observed_total == observed_allowed + observed_forbidden + unclassified`, `observed_total == declared_total`,
  `observed_allowed == declared_allowed`, `observed_forbidden=0`, `unclassified=0`을 모두 요구한다. 미등록 파일/심볼/effect 또는
  ledger gap 1건은 `INVALID`, candidate의 금지 attempt 1건은 성공 여부와 무관하게 `FAIL`이다.
- negative fixture는 candidate와 분리된 **mutation-subject ledger namespace**를 사용한다. 각 sealed mutation source digest마다
  injected forbidden attempt=1, enforcement denial/guard nonzero=1, downstream effect=0, candidate-ledger contamination=0이 exact해야
  ACC36 negative case가 PASS다. mutation 미도달/누락은 INVALID, attempt escape/downstream effect/candidate contamination은 FAIL이다.
  두 ledger와 mutation source/code digest를 raw root에 결박한다.
- exact target file/symbol set을 먼저 assert한다. `levels/contracts.py|codec.py|assembly.py|query.py`와 semantic
  `levels/publication.py` port는 runtime DB/file/env/network/subprocess/account/order/signing/credential capability 0이다.
  `infra/level_publications.py`에서는 sealed `SqliteLevelStoreConnectionFactory.open`과 connection의 execute/transaction/backup에
  승인된 DB path I/O만 허용한다. arbitrary `Path.open|os.open`, env read, socket/DNS/http, subprocess, credential/order는 0이다.
  `app/level_pipeline.py|level_pipeline_bootstrap.py`는 typed ports/config만 허용하고 direct file/env/network/order 0이다. general
  `app/bootstrap.py`는 D02 adapter-rooted symbol graph만 계산하고 05→06→07 승인 handoff 밖 effect edge 0이다.
- direct/relative/aliased/re-export/dynamic `importlib|__import__`, string-built module, `getattr`/callable handle,
  credential/sign/header/private/order endpoint, socket/http/DNS/subprocess/file/env access를 검사한다.
- isolated D02 modules은 whole-file transitive graph, general bootstrap은 D02 adapter symbol-rooted transitive graph로 분리한다.
- static scan과 runtime tripwire에 더해 D01 F0의 child+모든 descendant OS-level default-deny egress와 append-only
  DNS/socket/connect/exec attempt ledger를 mandatory 상속한다. allowlisted hermetic fake public endpoint 외 attempt는 FAIL이다.
- negative fixture는 각 forbidden class를 주입했을 때 가드가 반드시 fail함을 증명한다. good-tree scan만은 proof가 아니다.

### 100.2 raw/latest/UI fallback zero

`LevelBook`, `snapshot_registry.latest`, observation `levels_json`을 attribute access뿐 아니라 `__iter__`, `__getitem__`, `__bool__`,
`__hash__`, `__repr__`, pickle/reduction/serialization hook에서 모두 raise하는 poison object로 바꾸고 target 03/04/08/09 path를
실행한다. 각 producer/consumer/persistence port의 boundary spy는 exact argument/return/persisted type universe와 raw object identity
ingress/egress/persistence count 0을 O11에 기록한다. raw object를 읽지 않고 단순 forward/store하는 mutation도 fail해야 한다.
D02 store/query failure에서 poison이 닿으면 FAIL이다. AST census는
`DetectionContext.level_book`, `materialize_scenario(level_book)`, direct helper alias/re-export/reflection 재삽입을 모두 검출한다.
store-scoped sequence는 숫자 변환/순서 비교 protocol을 제공하지 않고 `(store_id, epoch, value)` exact equality만 허용한다.
cross-store comparison 또는 implicit latest accessor를 mutation fixture로 삽입했을 때 static/type guard와 runtime poison이 모두 fail해야 한다.

### 100.3 failure continuation exact action semantics

BUSY/FULL/IOERR/CORRUPT/UNAVAILABLE 각각에서 effect store를 levels보다 먼저 복구한다. 허용은 effect-store 사실에
기반한 committed protection/fill handling, manual/full flatten, quantity-only reduce, risk-increasing resting-order cancel뿐이다.
ENTRY/ADD/quantity increase, new/replace/rearm geometry, old protection retirement, compound cancel+new, stale birth ref는 action 0이다.
manage-journal failure는 `ATTRIBUTION_GAP`이며 allowlist를 넓히지 않는다. effect store 자체가 corrupt하면 이 allowlist를 적용하지 않는다.

### 100.4 D05/D06 semantic non-interpretation

ACC22/23은 known/unknown version, unknown field, arbitrary opaque payload를 `{opaque_bytes, digest, type/version envelope}` 그대로
왕복한다. D05/D06 decoder/type import는 AST dependency guard가 fail하고 semantic accessor/decoder는 호출 즉시 raise하도록 poison한다.
access trace에 허용된 envelope/bytes/digest 밖 field access가 1건이면 FAIL이다. 같은 bytes로 재직렬화됐더라도 decode/access trace가
있으면 PASS할 수 없다. 이는 byte transport만 증명하며 D05/D06 meaning/admission 승인을 대신하지 않는다.

## 101. migration·retention·backup hostile proof

1. golden DB는 test runtime의 current codec/migration으로 생성하지 않고 committed fixture bytes+manifest digest를 읽는다.
2. cohort manifest와 registered migration function set을 양방향 exact-equal로 비교한다. `<cohort>_<step_id>`는 각 migration의
   sealed ordered statement ID이며 `MIGRATION_BEFORE|AFTER_<cohort>_<step_id>`를 전부 도달시킨다. each DDL step 전/후 fault, rerun 2회,
   unknown/missing/extra cohort, historical IDs/bytes/ref 불변을 증명한다.
3. owner Declare commit/coordinator unapplied, pinned HWM 후 새 active ref, terminal proof 없는 Release, delayed Release, orphan/
   unknown owner, open scenario/order/position/effect/decision/learning/replay/incident ref는 모두 `HOLD_UNKNOWN`이다.
4. archive copy/readback byte+digest+rowcount+first/last/schema/restore probe 후 RetentionDecision이 COMMITTED일 때만 hot blob를
   삭제한다. immutable identity/location history는 항상 남는다. `BEFORE_DECISION_COMMIT`, `AFTER_DECISION_COMMIT_BEFORE_BLOB_DELETE`,
   `AFTER_BLOB_DELETE_BEFORE_DELETION_PROOF`, `AFTER_DELETION_PROOF`에서 각각 죽이고 fresh-process replay를 두 번 수행한다.
   매 재시작에서 blob이 남아 있거나 verified archive resolver가 exact bytes를 반환해야 하며 둘 다 아니면 S0 data-loss FAIL이다.
5. BackupSet negative는 owner ref=N/levels cut=N-1, same integer/wrong store·epoch, missing member/checksum/schema/codec,
   retention HWM gap을 모두 reject한다. newer levels tail은 owner refs가 resolve될 때만 허용한다.
6. empty-path restore는 original bytes/IDs/store+journal+sequence epoch을 보존하고 새 append만 linked RecoveryEpoch을 사용한다.

## 102. execution DAG and commands

```text
P0 produces sealed requirement/case/oracle/capability specs + codec goldens; enables 1~4
P1 produces semantic store port + complete infra DB seam + schema/migrations; enables 5~13,31~33,37
P2 produces P1 schema 기반 static cohort DB의 별도 검토·봉인; enables 33
P3 produces typed query/binding/owner ref codecs + D05/D06/07 exact-ref persistence subset; enables 14~25
P4 produces candidate-only hermetic composition + generated inventory/capability manifests; enables 18,26~30,36,39
P5 produces retention/backup/restore + fresh-process crash/continuation/replay harness; enables 29,31,34~35,37~40
P6 is sole terminal proof owner: sealed runner raw root → independent verifier attestation root → exact 1~40 closure
P7 separately activates runtime; proved candidate composition digest와 exact-equal일 때만 CUTOVER_ACTIVE
```

D05/D06 승인은 22/23의 opaque-byte non-interpretation test를 막지 않지만 semantic admission/runtime activation의 hard predecessor다.
ACC18B는 future owner schema/API 승인·구현 전 INCONCLUSIVE이며 later optional case가 아니다. ACC24/25 proof closure는 D05/D06의
broader semantics 전체 승인을 뜻하지 않지만 그 case가 실제 사용하는 D05/D06/07 exact-ref persistence subset 구현은 필수 predecessor다.

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q \
  tests/auto_trade/levels/test_publication_codec.py \
  tests/auto_trade/infra/test_level_publication_store.py

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q \
  tests/auto_trade/infra/test_level_publication_faults.py \
  tests/auto_trade/infra/test_level_corruption_policy.py \
  tests/auto_trade/infra/test_level_schema_cohorts.py \
  tests/auto_trade/infra/test_level_retention_backup.py \
  tests/auto_trade/infra/test_level_sqlite_fault_policy.py

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q tests/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/levels \
  00_auto_trade/src/auto_trade/infra/level_publications.py 00_auto_trade/src/auto_trade/app/level_pipeline.py \
  00_auto_trade/src/auto_trade/app/level_pipeline_bootstrap.py --skip-env-keys --json
python3 scripts/diagnostics/run_levels_d02_acceptance.py \
  --catalog tests/auto_trade/fixtures/levels/acceptance_case_catalog.json \
  --run-id d02_09_candidate_001 \
  --output pipeline/results/artifacts/d02_09_candidate_001
python3 scripts/diagnostics/verify_levels_d02_evidence.py \
  pipeline/results/artifacts/d02_09_candidate_001
```

harness 설치 단계가 `pipeline/results/artifacts/` parent를 만들고 repository-owned mode/owner/path-escape 검사를 통과시킨다.
run 시 output parent는 존재해야 하고 leaf는 존재하면 안 된다. runner가 leaf를 atomic mkdir하고
재개/재개방/overwrite/delete하지 않는다.
verifier exit 0, exact `D02-ACC-01~40` PASS, 두 digest domain closure, proof-oracle에서 기계 도출한 unresolved S0 0이 모두 필요하다.

## 103. evidence placement and status truth

raw bundle의 **제안 landing zone**은 `pipeline/results/artifacts/d02_09_<proof_run_id>/`이며 대표님 승인 전 approved로 서술하지 않는다.

```text
d02_09_<proof_run_id>/raw_bundle/
  proof_run_started.json
  proof_run_manifest.json
  acceptance_requirement_manifest.json
  case_catalog.json
  case_results.jsonl
  fault_acks.jsonl
  capability_effects.jsonl
  raw/
  raw_checksums.sha256
  raw_root.json
d02_09_<proof_run_id>/verifier_attestation/
  verifier_manifest.json
  oracle_results.jsonl
  requirement_coverage_index.json
  proof_findings.jsonl
  proof_supersessions.jsonl
  proof_finding_index.json
  verifier_result.json
  attestation_checksums.sha256
  attestation_root.json
```

runner는 `raw_bundle`만 봉인하고 이후 어느 바이트도 바꾸지 않는다. `raw_checksums.sha256`은 자기 자신과 `raw_root.json`을
제외한 raw bundle만 hash하고 `raw_root.json`이 그 checksum file digest를 결박한다. verifier는 sibling attestation만 atomic 생성한다.
verifier는 sealed case/spec이 요구하는 exact raw inventory를 독립 생성하고 missing/extra/symlink/special file/path escape/hardlink
alias를 reject한 뒤 모든 regular file hash, checksum manifest digest, raw root를 독자 재계산한다. claimed root와 불일치는 INVALID다.
attestation checksum은 자기 자신과 `attestation_root.json`을 제외하고, attestation root는 exact attestation inventory,
`recomputed_raw_root`, verifier code digest, oracle/case/spec digest, attestation checksum digest를 결박한다. 따라서
self-hash/circular/subset mutation이 없다. proof finding은 verifier가 raw facts/oracles에서만 생성해 attestation에 쓴다. runner는
finding/verdict/supersession을 작성하지 않는다. supersession은 후속 verifier만 prior finding ID+fix commit+new reproof raw root를
모두 결박해 생성할 수 있다. `ProofFindingIndex`는 verifier-owned append-only findings/supersessions에서 unresolved S0를 기계
재계산한다. 여기서 closure의 S0는 proof oracle/안전 finding만 뜻하며 사람이 읽은 임의 메모가 아니다.

사람용 요약은 기존 규칙대로 `pipeline/results/session_<timestamp>_levels_d02_09.md`에 만들고 root artifact digest를 가리킨다.
`pytest green`, CI badge, log tail, row count, process alive, DB open, integrity_check 단독은 PASS 근거가 아니다.

status는 다음을 분리한다.

- `DESIGN_DECIDED`: D02-01~09 계약 승인.
- `IMPLEMENTED_NOT_PROVEN`: target code/tests는 있지만 sealed 40/40 evidence 미완.
- `PROOF_BLOCKED`: required case가 FAIL/INVALID/INCONCLUSIVE 또는 S0 unresolved.
- `PROOF_CLOSED`: exact 40/40 independent-verifier PASS + artifact closure + S0 0.
- `CANDIDATE_COMPOSED`: foundation unreachable을 유지한 hermetic/offline target-only candidate wiring; ACC29/30 proof 대상.
- `CUTOVER_ACTIVE`: D05/D06/07 predecessor·proof closure 후 별도 runtime activation 상태. candidate code wiring이나 design/proof 완료와
  동의어가 아니며 activation composition digest는 proved candidate와 exact-equal이어야 한다.

## 104. false-green 금지표

| false-green | disposition |
|---|---|
| current target symbol/store가 없는데 existing tests를 D02 PASS로 계산 | `INVALID` |
| in-process object B를 real process crash/power loss로 서술 | `INVALID` |
| sequential CAS를 concurrent writer proof로 서술 | `INVALID` |
| current codec로 runtime에 golden fixture 생성 | `INVALID` |
| row count만 비교하여 ref 치환 누락 | `FAIL|INVALID` 근본에 따라 분류 |
| `INSERT OR IGNORE`를 payload-equal idempotency로 서술 | `FAIL` |
| public API만 검사하고 hidden PREPARED/VISIBLE row/state 미검사 | `INVALID` |
| integrity_check PASS를 semantic digest/ref closure PASS로 승격 | `INVALID` |
| mocked IOERR/FULL만으로 SQLite engine fault PASS | `INCONCLUSIVE` 또는 허위 PASS면 `INVALID` |
| empty glob/census, case 누락, injection 미도달 | `INVALID` |
| future embed/D05/D06 semantics를 승인 전 테스트가 가정 | `INVALID` |
| retry한 green run으로 이전 FAIL artifact 삭제 | 모든 run 보존, superseding link 없이 closure 0 |

## 105. D02-09 결정 제안표

| ID | 제안 | 상태 |
|---|---|---|
| D02-09A1 | D01 proof artifact/verdict contract를 상속하고 D02 평행 proof type 신설 금지 | DECIDED |
| D02-09A2 | runner는 raw fact만 생성; verifier는 auto_trade/runner/target helper import 0이고 sealed spec으로 root를 독자 계산 | DECIDED |
| D02-09A3 | exact D02-ACC-01~40 requirement/case/oracle 양방향 closure | DECIDED |
| D02-09A4 | 닫힌 verdict는 PASS/FAIL/INVALID/INCONCLUSIVE만; mandatory non-PASS 하나라도 proof closure 0 | DECIDED |
| D02-09A5 | existing green tests는 reference pattern일 뿐 D02 proof로 자동 승격 금지 | DECIDED |
| D02-09A6 | owner/helper/fixture/script cardinality는 sealed catalog↔filesystem 양방향 exact equality로 생성·검증; prose 숫자는 권위 아님 | DECIDED |
| D02-09A7 | static committed codec golden/cohort DB; test-time self-generation 금지 | DECIDED |
| D02-09A8 | Hypothesis property + static golden + mutation negative를 codec proof에 함께 사용 | DECIDED |
| D02-09A9 | production fault env/CLI/toggle 0; test helper는 tests tree만 소유 | DECIDED |
| D02-09A10 | complete infra DB protocol(result/txn/migration/backup/error/open/close)+clock+operation label만 testability seam으로 허용 | DECIDED |
| D02-09A11 | production composition은 concrete SQLite factory exact digest만 결박 | DECIDED |
| D02-09A12 | named fault label set/version/digest를 case catalog에 선봉 | DECIDED |
| D02-09A13 | pre/post COMMIT 분리; REACHED→parent ACK→death release ordinal과 missing/duplicate FaultAck를 검증 | DECIDED |
| D02-09A14 | semantic exception·real SQLite engine·abrupt child death를 별개 proof class로 보존 | DECIDED |
| D02-09A15 | object reconstruction/Python exception을 process crash/power loss로 서술 금지 | DECIDED |
| D02-09A16 | concurrency는 multiprocessing spawn+Barrier로 target interleaving을 실제 도달 | DECIDED |
| D02-09A17 | abrupt crash는 child os._exit/SIGKILL+fresh child reopen/reconcile 2회 | DECIDED |
| D02-09A18 | BUSY는 real lock holder, FULL은 bounded max_page_count로 engine result code 증명 | DECIDED |
| D02-09A19 | logical corruption과 physical page/header/WAL corruption fixture/oracle 분리 | DECIDED |
| D02-09A20 | approved real faulting VFS 없으면 IOERR engine·A37·whole proof는 reason-coded INCONCLUSIVE | DECIDED |
| D02-09A21 | faulting VFS dependency/코드 추가는 별도 대표님 명시 승인 gate | DECIDED |
| D02-09A22 | Python 3.9 runtime capability probe에서 code/name 없으면 message parsing 없이 INCONCLUSIVE; 승인된 adapter/runtime만 허용 | DECIDED |
| D02-09A23 | SQLite file byte equality 금지; canonical logical row/set root+container integrity 분리 | DECIDED |
| D02-09A24 | count와 canonical set digest를 항상 함께 비교 | DECIDED |
| D02-09A25 | internal SQL state·public reader/query/outbox authority를 함께 검사 | DECIDED |
| D02-09A26 | recovery availability fake calibrated clock/backdate 0, fresh-process reconcile parity | DECIDED |
| D02-09A27 | candidate zero-ledger와 namespaced mutation reached-and-denied ledger를 분리하고 AST/runtime/OS descendant deny와 raw-root 결박 | DECIDED |
| D02-09A28 | direct/alias/re-export/dynamic/reflection/credential/network/order negative fixture 필수 | DECIDED |
| D02-09A29 | raw poison 전 magic/serialization hook+boundary type/identity spy+forward/store mutation과 AST census 동시 필수 | DECIDED |
| D02-09A30 | levels failure에 ENTRY/ADD/structure action 0과 exact 4-class continuation만 허용 | DECIDED |
| D02-09A31 | new/replace/rearm geometry·old protection retire·compound·quantity increase counterfixture 필수 | DECIDED |
| D02-09A32 | effect-store corruption은 levels continuation allowlist로 덮지 않음 | DECIDED |
| D02-09A33 | cohort manifest↔registered migration exact equality·DDL seam·rerun2·old identity 보존 | DECIDED |
| D02-09A34 | retention owner outbox/HWM/new-ref interleaving/direct recheck/HOLD_UNKNOWN hostile matrix 필수 | DECIDED |
| D02-09A35 | 4 retention crash seam마다 fresh replay 2회; blob 또는 verified archive exact bytes와 immutable history 필수 | DECIDED |
| D02-09A36 | BackupSet owner-first/levels-covering cut, skew/wrong epoch/missing member reject | DECIDED |
| D02-09A37 | empty restore historical ref 보존+새 append RecoveryEpoch만 허용 | DECIDED |
| D02-09A38 | ACC18A current zero/reject와 ACC18B future owner both-or-neither 모두 mandatory; ACC18B 전 whole proof INCONCLUSIVE | DECIDED |
| D02-09A39 | 22/23은 opaque bytes/digest/envelope access trace+decoder poison으로 non-interpretation 증명; semantics 승인은 별도 | DECIDED |
| D02-09A40 | replay grade별 production namespace pre/post root·forbidden write counter 필수 | DECIDED |
| D02-09A41 | 제안 artifact root는 `pipeline/results/artifacts/d02_09_<proof_run_id>/`; raw bundle과 verifier attestation을 별도 봉인 | DECIDED |
| D02-09A42 | human session result는 raw root digest를 가리키며 log/CI badge로 대체 금지 | DECIDED |
| D02-09A43 | output parent existing+leaf nonexistent; runner atomic mkdir 후 reopen/overwrite/delete 금지 | DECIDED |
| D02-09A44 | flaky retry로 FAIL 삭제 금지, superseding run link만 허용 | DECIDED |
| D02-09A45 | verifier의 exact raw inventory/root 독립 재계산 후 40/40 PASS+two-root closure+FindingIndex S0 0만 PROOF_CLOSED | DECIDED |
| D02-09A46 | DESIGN_DECIDED/IMPLEMENTED_NOT_PROVEN/CANDIDATE_COMPOSED/PROOF_BLOCKED/PROOF_CLOSED/CUTOVER_ACTIVE 분리 | DECIDED |
| D02-09A47 | proof는 ACC24/25 exact-ref persistence subset과 hermetic candidate composition을 요구하되 broader semantics/runtime activation은 자동 의미하지 않음 | DECIDED |
| D02-09A48 | D02-09 승인은 테스트/증거 설계만 확정하며 구현·dependency install·proof 실행은 별도 | DECIDED |

D02-09은 대표님이 2026-07-30 승인했다. 이 승인으로 D02-01~09 ground-up design이 `DESIGN_DECIDED`로 닫혔다. 그러나 현 target code/store가 없으므로
`IMPLEMENTED_NOT_PROVEN`에도 도달하지 않았다. 구현·40/40 proof·D05/D06/07 predecessor·target-only cutover·Phase 완료를 각각
별도 증거로 판정한다.
