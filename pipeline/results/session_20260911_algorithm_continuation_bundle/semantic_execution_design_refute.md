# 실행 선언 철회 설계 — safety/quant 반증 검수

2026-09-11 · **제안 검수이며 미구현** · 읽기 전용 source 검수. 후속 지도의 전체 매핑을 복제하지 않고, lead의 최종 대안인 **원 episode별 최초 철회 1건**을 판정합니다. 설계 채택·구현 소유자는 lead입니다. 이번 작업에서는 이 문서만 작성했으며 코드·테스트·계획·운영 DB를 변경하지 않았고 테스트·봇·collector·네트워크를 실행하지 않았습니다.

**권고: 최초 철회 1건 방식에 동의합니다.** lead는 후속 지시에서 이 최소 계약을 04 plan에 채택하고 ScenarioStore 구현을 위임했다고 전달했습니다. 이 문서는 그 구현의 완료를 확인한 보고가 아닙니다. 전제는 “철회된 `scenario_id` 아래에는 이후 새로운 ENTRY 권한을 발행하지 않는다”입니다. 이 계약에는 새로운 `EntryPremiseBinding`, intent codec 버전, 승인별 revision counter가 필요하지 않습니다. 아래의 생산자 범위·원본 보존·집행/과거조회 시계 분리·accepted maker 예외를 함께 구현해야 충분합니다. 일반적인 가변 선언 승인이나 모든 지속 전제의 유효성 검증까지 해결하는 설계는 아닙니다.

이하 `P/` = `00_auto_trade/src/auto_trade/`, `T/` = `tests/auto_trade/`. 인용은 검수 시점 실제 파일의 행 번호입니다. 근거 지도는 [semantic_execution_mapping.md](semantic_execution_mapping.md)입니다.

## 1. 새 토큰과 단일 철회 기록의 비교

| 설계 | 이번 계약에 대한 판정 | 이유 |
| --- | --- | --- |
| 원 episode의 최초 철회 1건, 이후 영구 stale | **accepted** | 허용 상태는 철회 전→철회 후 한 방향뿐입니다. 모든 기존·향후 ENTRY가 같은 episode ID에 결속되므로 counter 없이 A→B→A의 옛 권한 복구를 막습니다. |
| intent/approval에 새 monotonic semantic revision 토큰 추가 | **이번 범위에서는 reject** | 같은 episode 안에서 B/C의 새 권한을 재발행할 때 필요한 구분입니다. 이번에는 그것을 금지하므로 codec·원본 재생성·legacy 분기를 늘릴 이유가 없습니다. |
| 현재 digest와 intent의 digest가 다시 같아지면 허용 | **reject** | ABA에서 A의 옛 intent가 살아납니다. 최초 철회 기록은 현재 후보 내용과 무관하게 남아야 합니다. |
| setup 분류키(symbol×strategy×side)에 영구 철회 | **reject** | 정상 종료 뒤 같은 geometry의 새 episode를 허용하는 현행 계약을 깨뜨립니다. `T/infra/test_scenario_store.py:1571`은 다른 ID의 동일 geometry 후보가 새 대기창을 얻는 assertion을 가집니다. |

**기존 ID가 충분한 이유와 한계:** `P/entry/idempotency.py:55`의 payload에는 scenario/leg/decision ID가 있고, `P/execute/models.py:711`은 그것과 intent digest를 승인으로 운반합니다. `P/infra/effect_store.py:10313`은 예약의 intent digest를 검증하며, `:11081`, `:11102`, `:11134`, `:11226`은 client facts의 scenario/leg와 provenance를 저장·대조합니다. 따라서 승인에 새로운 동일성 축을 추가하지 않고 기존 ID로 철회 권위를 조회할 수 있습니다.

그러나 **“scenario_id나 intent digest가 원본 선언 전체의 암호학적 해시다”는 전제는 reject**입니다. `P/scenario/materializer.py:94`의 ID 입력은 blueprint 입력·구조 정책·bound geometry이며, `P/entry/idempotency.py:55`의 intent payload도 eligibility/disqualifier 전체를 직접 포함하지 않습니다. 실제 원본 보존은 `P/infra/scenario_store.py:812`, `:1015`, `:1698`의 candidate+intent 증거와 저장 경로가 담당합니다. 최초 철회에는 현재 후보를 다시 조립한 값이 아니라 **보호 중인 원 candidate_json 원문**을 넣어야 합니다. legacy에서는 entry_evidence 자체가 없을 수 있으므로 이를 필수 INNER JOIN으로 만들어 철회를 놓치면 안 됩니다.

## 2. 반드시 고정할 설계 제약

**D1 — 같은 geometry의 정확한 뜻: accepted, 범위 확대는 reject.** 기존 `geometry_digest_from_payload`를 그대로 재사용합니다(`P/infra/scenario_store.py:440`). 가격 외에 leg 역할/배분, trigger event/confirmation/timeframe, execution preference, invalidation rule, target, runner/선언 exit 성격을 포함합니다. band만 비교하거나 전체 candidate JSON을 비교하면 각각 다른 트레이드 철회 또는 매 프레임 오철회가 됩니다. 의미 비교는 기존 `semantic_digest_from_payload(:511)`의 schema 1 선언 집합을 사용합니다. label 순서·중복은 무시하지만 문구·frame·clock·ATR·birth 파생 charter를 새 지문 입력으로 넣지 않습니다. 선언 변경은 시장 술어의 FIRED 판정이 아니므로 `INVALIDATED`를 위조하지 않습니다.

**D2 — 실제 철회 생산자를 보호된 각 원본에 결속: accepted.** `write_candidate`의 setup sibling 조회는 `:1242`, READY 보호는 `:1289`, 기타 progressed 보호는 `:1368`, 최종 SKIPPED 반환은 `:1385`입니다. 특히 READY는 현재 semantic parsing 전에 `continue`합니다. 마지막 `progressed=True` boolean만 보고 임의 sibling 하나를 철회하는 구현은 불충분합니다. 같은 transaction 안에서 **보호된 각 sibling의 원문·기존 geometry·새 geometry·선언 차이**를 확인해야 합니다. 다른 geometry, 다른 strategy/side/symbol, pristine 교체만으로 다른 진행 episode를 철회하지 않습니다. 손상 sibling은 기존 보존/격리 동작을 유지하며 “선언이 다르다”는 거짓 사실을 만들지 않습니다.

**D2-a — 지연된 과거 후보의 오철회 방지: accepted refinement.** lead가 지정한 최소 생산 조건을 추가합니다. 도착 후보의 `created_at`(생산자의 capture 좌표)이 원 episode의 `created_at`보다 과거이면 철회를 만들지 않습니다. 같은 `blueprint_id`에서 도착 `blueprint_version`이 원본보다 낮아도 만들지 않습니다. 같거나 높은 버전이라는 것만으로 철회하지는 않으며 D1/D2의 선언 차이까지 필요합니다. 원본과 도착의 aware UTC 시각으로 비교하고 recorded/seal의 현재 시각을 이 순서 비교에 대신 쓰지 않습니다. 같은 capture의 실제 선언 정정은 단순 `<`와 `<=`를 혼동해 모두 버리지 않습니다. 기존 same-ID conflict는 그대로입니다.

서로 **다른** blueprint ID의 버전 숫자에는 비교 가능한 순서가 없으므로 낮은 숫자라는 이유로 제외하지 않습니다. 반대로 서로 다른 ID의 늦은 옛 구현이 새 capture를 붙인 경우까지 이 두 필터가 배제한다는 주장은 하지 않습니다. 현재는 `registry.require_exact`를 거친 materialize 생산자가 권위입니다(`P/scenario/materializer.py:395`, `P/app/scan.py:1336`). 미래 mixed-version/mixed-registry writer 문제를 신규 registry 설계로 확장하지 않습니다. 이 최소 필터는 과거 도착의 false withdrawal을 막기 위한 **새로 채택한 생산 계약**이며, 기존 semantic digest가 버전 단조성을 이미 강제한다는 뜻은 아닙니다.

**D3 — 최초 철회 자료와 수명: accepted.** 최소 자료는 원 `scenario_id`, 원본/도착 후보 ID 및 JSON 원문, 양쪽 semantic digest, 비교한 geometry digest와 그 계약 버전, schema, 최초 `recorded_us`, 최초 `visible_us`입니다. 원본/도착 JSON의 별도 내용 해시를 보존하면 부분적인 semantic hash와 원문 무결성을 구분할 수 있습니다. 첫 원인만 저장하는 것은 이번 범위에 충분하며, B의 새 frame 또는 C/A가 반복 도착해도 기존 철회·최초 시각을 갱신하지 않습니다. runtime revision/cursor 전진을 철회 counter로 쓰지 않습니다.

원본·철회 정체성의 UPDATE/REPLACE/DELETE를 금지하고, 허용 UPDATE는 `visible_us: NULL→최초 seal`뿐이어야 합니다. 시나리오 reaper와 독립 보존하며 cascade delete를 만들지 않습니다. 현재 원본 증거가 같은 원칙을 갖습니다(`P/infra/scenario_store.py:1015–1048`). 시나리오 행 자체는 삭제될 수 있습니다(`:1376`, `:2475`). 따라서 “ID는 영원히 DB에 남으므로 철회도 같이 지워도 된다”는 전제는 reject입니다. 이미 철회된 ID의 재삽입/재생도 신규 ENTRY 권한을 되살리지 않아야 합니다. 새 정상 episode는 반드시 자기 ID를 가지며 기존 후보 재생성·동일 ID 충돌 계약(`:1233–1240`)을 우회하지 않습니다.

**D4 — 원본 보존은 포지션 생존 조건: accepted.** 철회를 기록하더라도 원 candidate/intent/entry_evidence/approval/client facts/체결 JSON을 새 선언으로 덮어쓰지 않습니다. `P/infra/scenario_store.py:812–832`는 원 candidate로 intent를 재생성해 원문을 대조하고, `:1710`은 동일 ID 증거 변경을 거부합니다. 새 binding을 넣어 이 재생성 규칙을 변경하는 것은 대안에서 제외합니다. `P/app/manage_execution.py:1894`, `:4280`은 position.scenario_id의 원 disqualifiers를 읽으므로 원본 삭제·교체는 기존 포지션 관리 의미를 바꿉니다. 관리용 원본과 stop/TP/exit charter를 유지하고 자동 FULL_EXIT를 추가하지 않습니다.

**D5 — 철회 후 정상 재스캔의 수렴: accepted, 단 구현 검증 필요.** zero-fill에서는 단순 `mark_consumed`만 호출하지 말고 기존 `resolve_intent`의 READY+owning leg 원자 종결을 이용해야 합니다(`P/infra/scenario_store.py:1932`). 그렇지 않으면 `INTENT_EMITTED`가 남아 다음 후보를 계속 SKIPPED시킵니다. APPROACHING/ARMED 등 아직 intent 없는 철회 episode도 새 intent를 반복 발행했다가 거절하는 루프가 되지 않도록 기존 watch/event 경계에서 ENTRY 발행을 종결/억제해야 합니다. 철회만으로 전체 scenario를 terminal 처리하는 구현은 reject입니다. 부분체결은 `mark_consumed`와 잔여 정산을 유지하고 포지션 생존 상태를 보존합니다(`P/app/entry_execution.py:729`, `:2374`). 한 episode의 다른 ENTRY leg까지 철회된다는 것이 이번 정책의 명시적 비용이며, 새 revision 토큰은 이 비용을 제거하지 않습니다. 재승인을 같은 episode에 허용하려면 다른 설계가 필요합니다.

## 3. blueprint ID 변경을 제외할 것인가

**현재 구현 기준 권고: 제외하지 않습니다. “동일 strategy의 다른 blueprint는 현재 정상적인 병렬 기회다”라는 가정은 반증됩니다.**

| 실제 근거 | 확인한 계약 |
| --- | --- |
| `P/scenario/registry.py:15–21` | 같은 owner_strategy_id의 두 blueprint를 등록하면 `strategy has multiple blueprint owners`로 거부합니다. |
| 같은 파일 `:39` 및 `P/scenario/materializer.py:395` | opinion의 strategy/blueprint 쌍을 exact lookup하며 불일치는 materialization REJECT입니다. |
| `P/strategy/manifest.py:35` 및 `P/app/composition.py:443–449` | manifest는 단일 blueprint를 소유하고 실제 조립은 그 blueprint들을 registry에 넣습니다. |
| `T/scenario/test_registry.py:41` | 같은 owner의 V1/V2 동시 등록 거절을 직접 assertion합니다. |
| `P/infra/scenario_store.py:530`, `T/infra/test_scenario_store.py:1350` | 기존 semantic 계약은 blueprint ID/version 변경을 같은 geometry의 선언 변경으로 이미 분류합니다. |

따라서 새 배포/재조립 뒤 같은 strategy·side·geometry에서 다른 blueprint ID가 materialize되면, **그 도착을 옛 ENTRY 선언 철회로 해석하는 이번 정책과 일치**합니다. blueprint ID가 다르다는 이유만으로 예외를 두면 버전 대신 ID를 바꾼 배포에서 옛 미체결 권한이 남습니다. 다른 strategy의 blueprint는 애초 sibling scope 밖입니다.

이것은 레지스트리 계약에 근거한 설계 판단입니다. 배포 간 ID 변경의 실제 운영 빈도·제작자의 의도·수익 영향은 미확인입니다. registry 제약을 벗어난 임의 `write_candidate` 직접 입력이 정상 의견 생산자의 권위라고 일반화하지 않습니다. 같은 strategy 아래 복수 blueprint를 병렬 기회로 지원하려면 registry·ownership 계약을 먼저 바꿔야 하며 이번 슬라이스에서 그 미래 가정을 위한 예외를 신설하지 않습니다.

## 4. 시계 계약 — 과거 조회와 지금의 집행은 구분

**D6 — 물리 지식 시각: accepted.** `candidate.created_at`은 최초 철회 시각이 아닙니다. 예를 들어 공통 primitive는 `snapshot.captured_at`을 candidate.created_at으로 씁니다(`P/scenario/geometry_primitives/single_leg.py:60`); 실제 저장은 materialize 뒤 `P/app/scan.py:1343`에서 이루어집니다. 원/도착 candidate 시각은 출처에 보존하되 `recorded_us`는 write fence를 얻은 뒤 주입된 지식 clock으로 읽습니다. source COMMIT 뒤 별도의 `BEGIN IMMEDIATE` fence를 얻고 최초 seal clock을 읽습니다. 기존 구현 접점은 `P/infra/scenario_store.py:1796`, `P/infra/effect_store.py:5919`입니다. rollback된 source에는 철회가 없어야 하고, source가 commit되었으면 seal 실패를 “철회 저장 실패”로 돌려 재작성하지 않습니다.

**중요한 실제 배선 차이:** 현재 `P/app/bootstrap.py:961–964`는 EffectStore에 `exchange_clock.now`를 주입하지만 `:974`의 `SqliteScenarioStore(main_db)`에는 주입하지 않습니다. ScenarioStore 기본값은 UTC wall clock입니다(`P/infra/scenario_store.py:959–962`). “두 store는 이미 같은 시계다”는 전제는 reject입니다. 철회 집행을 넣는다면 같은 실행/virtual clock domain으로 명시적으로 결속해야 합니다. 같은 DB인 것은 실제 확인됐지만 같은 clock인 것은 아닙니다. 운영 시계 skew의 실제 발생은 이번 검수에서 측정하지 않았습니다.

| 읽기 목적/상태 | 요구 결과 |
| --- | --- |
| 순수 PIT 조회, `recorded_us > as_of` 또는 `visible_us > as_of` 또는 미봉인 | 그 과거에 확인된 철회로 반환하지 않습니다. 조회가 seal을 쓰지 않습니다. |
| 현재 신규 ENTRY 집행, committed 철회가 있고 seal이 NULL | `entry_declaration_unsealed`. 원래 허가로 통과하지 않습니다. |
| 현재 신규 ENTRY 집행, 철회가 있으나 decision clock이 recorded/visible보다 과거 | `entry_declaration_clock_stale`. 미래 시장 사실을 과거에 선언하지 않되 옛 시계로 신규 노출을 commit하지 않습니다. |
| 현재 신규 ENTRY 집행, 철회를 알 수 있는 시각 | `intent_semantic_stale` 등 철회 사유. 같은 ID로 시계만 갱신해 재허용하지 않습니다. |
| 철회 없음 | 이 guard는 거절 사유를 추가하지 않습니다. 기존 TTL·authority·terminal·risk 판정은 그대로 수행합니다. |

lead가 지정한 구현 인터페이스는 `entry_declaration_denial(connection, scenario_id, *, decision_as_of)`이며 반환은 `None` / `intent_semantic_stale` / `entry_declaration_unsealed` / `entry_declaration_clock_stale`입니다. 이 함수는 current execution guard입니다. pure PIT 조회에 재사용하여 철회 이전을 stale로 표시하지 않으며, 반대로 PIT 조회를 이 함수 대신 사용하지 않습니다. guard가 clock-stale/unsealed를 반환해도 앱이 같은 낡은 시각으로 cancel latch를 남기거나 곧바로 zero-fill 예약을 release해서는 안 됩니다. accepted maker는 현재 지식 clock을 다시 얻어 **실제 취소 요청 시각**을 기존 경로에 전달하고, 그 cutoff까지 대사한 뒤 정산합니다.

현재 집행 guard가 `WHERE visible_us <= caller_now`만 쓴 PIT helper를 호출하고 0행을 허가로 해석하면, **stale execution clock이 철회를 우회**합니다. 현재 writer transaction에서는 해당 episode의 committed 철회 존재를 먼저 확인하고 위 상태를 나눕니다. 임의 SQL/codec 오류를 “철회 없음”으로 삼키지 않습니다. 반대로 clock을 읽는 순간마다 전체 intent.created_at을 현재 wall time과 비교해 거절하면 정상적인 대기·재시작이 모두 막힙니다. 새 시간 임계는 필요하지 않습니다.

재시작 seal은 재시작 시점의 지식 clock으로만 수행합니다. source 시각으로 소급하지 않고 원본 recorded 시각도 바꾸지 않습니다. source 후보가 검증 clock보다 미래인 잘못된 입력은 유효한 철회 사실로 조용히 받아들이지 않습니다. 역사 replay의 쓰기 실행은 가상 시간 순서대로 철회를 적재해야 합니다. 미래 철회를 미리 넣은 현재 DB에 과거 주문을 실행하면서 이 current guard를 우회하는 방법을 추가하지 않습니다. 과거 설명용 읽기는 위 PIT 조회가 소유합니다.

## 5. 집행·부분체결·legacy의 비회귀 조건

**D7 — 공통 원자 guard는 신규 효과 경계에 둡니다.** 같은 main_db의 신규 prepare(`P/infra/effect_store.py:4295`), READY→claim(`:4746`, `:4804`), 최초 passive accept(`:2348`, `:2371`), 신규 taker fill transaction(`:6158`, `:6195`)에서 철회를 재확인합니다. 앱 precheck는 빠른 종결용이며 이 원자 판정의 대체물이 아닙니다. accept/prepare/claim/event의 기존 멱등 재생 early return은 과거 효과의 확인입니다(`:2353`, `:4306`, `:4784`, `:6163`). 이미 성립한 replay를 신규 효과로 거절·재작성하지 말고, 그 이후 새 노출을 guard합니다. 승인 객체를 매 tick 재구성하는 변경도 금지합니다(`P/app/entry_execution.py:828`).

**D8 — accepted maker 예외를 좁게 유지합니다.** 실제 예외는 “passive row가 존재 **하고** 해당 fill의 `liquidity_role == 'maker'`”입니다(`P/infra/effect_store.py:9348`). 같은 client의 taker fallback은 예외가 아닙니다. passive row 존재만으로 전부 허용하면 새 taker 노출이 뚫립니다. `_drive_passive_entry`의 tape delta 기록→partial STOP 보호→사유 확인 순서를 유지합니다(`P/app/entry_execution.py:2067`, `:2080`, `:2224`). `reverify_working_entry(:5167)`의 계약은 **read-only 사유 반환**이며 예약 방면/포지션 변경을 직접 추가하지 않습니다.

철회가 알려진 시각에 maker 주문이 이미 수락되어 있었다면, 철회 이후라도 실제 cancel request cutoff 이전에 성립한 tape fill은 원장 사실입니다. 철회 시각을 cancel 시각으로 소급하여 이를 지우지 않습니다. 기존 `cancel_passive_order(:3976)`의 최초 request latch, collector coverage 도달, version CAS를 사용합니다. coverage 전에는 working/cap을 유지하고 먼저 `RELEASED`로 만들지 않습니다(`:8895`는 released cap의 fill을 거부). 기존 cutoff 검증(`:9192`), delta fee/role(`P/app/entry_execution.py:2247`), 부분 잔여 정산(`:2374`)을 보존합니다. UNKNOWN tape를 철회만으로 정상 coverage라고 만들거나, kill/cutoff 검증까지 통째로 면제하지 않습니다.

**D9 — 재시작과 legacy는 새 codec 없이 처리: accepted.** known 철회는 legacy intent라도 같은 scenario_id의 기존 사실로 조회할 수 있습니다. 반면 철회가 없는 legacy payload를 “새 토큰 없음”만으로 일괄 거절할 이유가 이 대안에는 없습니다. 기존 validation/legacy 계약을 유지하며 선언의 과거 유효성을 새로 입증했다고도 하지 않습니다. evidence/provenance 결측을 현재 candidate로 채워 넣지 않습니다(`P/infra/scenario_store.py:1744`; `P/infra/effect_store.py:11251`). 이미 accepted maker의 NEW 복원·delta·보호는 그대로 진행하고, acceptance가 유실된 CLAIMED LIMIT는 기존 `passive_accept_lost` 경로를 유지합니다(`P/app/entry_execution.py:1993`).

새 schema가 정상적으로 설치된 production shared DB에서 철회 0행인 경우와 schema/identity가 손상된 경우를 구분해야 합니다. legacy/standalone 지원을 위해 broad `except: return None`을 추가하지 않습니다. 기존 terminal helper의 standalone 허용(`P/infra/effect_store.py:9287`)은 새로운 production 계약이 누락되어도 괜찮다는 증거가 아닙니다.

**D10 — action 범위는 ENTRY와 그 residual입니다.** `prepare`와 working reverify는 ENTRY/ADD 공용입니다(`P/infra/effect_store.py:4269`, `:5199`). 새 guard를 모든 risk-increase에 무조건 적용하면 원 position의 관리 ADD도 바뀝니다. 이번에는 ENTRY에 명시적으로 한정하고 PROTECT/REDUCE와 관리 ADD의 기존 계약을 회귀검증합니다. 이는 “모든 옛 전제의 추가 위험이 차단된다”는 주장이 아니며 ENTRY 선언 철회만 완성하는 범위입니다.

## 6. 최소 통합 검증 벡터 — 구현 후 실행할 제안, 이번에는 미실행

각 벡터는 TEMP SQLite·주입 clock·fake book/tape를 사용합니다. guard를 mock으로 교체하지 말고 **실제 `write_candidate`가 철회를 생산하고 실제 EffectStore가 소비**해야 합니다. 현재 terminal CAS 테스트를 통과했다고 semantic 철회 경로까지 입증한 것으로 세지 않습니다.

| 벡터 | 최소 도달 경로와 assertion |
| --- | --- |
| V1. 생산 범위·blueprint·지연 후보 | 기존 `T/infra/test_scenario_store.py:1350`, `:1434`, `:1448`에 대응. progressed/READY-pristine A에 동일 geometry의 B가 도착하면 최초 철회 1건, 원본/outbox 불변. label 집합·on_fail·blueprint ID/version·배분 선언 변화는 공통 벡터. 다른 geometry/strategy/side 및 단순 frame/문구/clock/label 순서·중복/cursor 변화는 0건. 여러 sibling 중 정확한 원본만 철회. 원본보다 과거 capture 및 같은 blueprint의 낮은 버전은 0건; 동일 capture 정정과 다른 blueprint ID의 버전 1은 숫자만으로 누락하지 않음. registry의 단일 blueprint assertion도 유지. |
| V2. ABA·재수신·원본 수명 | A→B→B의 새 frame→A→C, 재시작 및 정상 reaper 후에도 최초 철회 원문/시각 1건 불변. 옛 ID/새 decision ID로 ENTRY를 만들어도 stale. 정상 종료 후 새로운 ID B는 기존 gate로 진입 가능. 같은 원본 ID의 payload 충돌은 기존 오류를 보존. |
| V3. 물리 clock/commit 경합 | source write-lock 대기, source COMMIT 직후 seal 실패/재시작, seal fence 대기 창을 실제 두 connection으로 만들기. 순수 old-cut PIT는 미래/미봉인 0건; current execute는 과거 decision clock→stale, NULL seal→unsealed. fresh clock에서도 철회된 ID는 semantic stale. rollback된 철회는 0건. production/bootstrap와 replay가 같은 clock domain을 주입하는 assertion. |
| V4. 네 원자 창 | intent→prepare, prepare→claim, claim→accept, claim→taker fill 사이에 실제 B write를 주입. stale app read로 우회 시도. 신규 fill/accept 0, 신규 prepare이면 예약 insert 0, 기존 예약은 정상 zero-exposure 종결 후 RELEASED. 원 intent/approval digest·JSON 불변. V3의 stale/unsealed 사유도 적어도 fill 창에 도달. |
| V5. accepted maker 대사 | NEW/partial에서 철회, 실제 cancel 요청 전 tape delta가 늦게 도착하도록 collector 경로 구동. delta/fee 한 번, active STOP의 종류·가격·수량=체결 누적, coverage 전 cap 유지, cutoff 후 추가 fill 0, 최종 잔여만 정산. `T/app/test_passive_entry_lifecycle.py:661`의 기존 terminal 대신 semantic 생산자를 사용. |
| V6. fallback 경합 | 동일 passive client로 partial/zero maker 후 expiry. fallback의 마지막 precheck 뒤 B를 write. taker fill transaction 거절, 이미 기록된 maker quantity/fee/STOP 보존, 미체결 잔여 방면. passive row가 있다는 이유로 taker가 면제되지 않음. 기존 접점 `T/app/test_passive_entry_lifecycle.py:882`. |
| V7. 복구·legacy·재생 | prepare/claim/accept-before-NEW/partial/cancel-latch 창에서 새 store/pipeline 조립. 같은 client·cutoff·원문·경제 이벤트 멱등. token/evidence 없는 정상 legacy는 기존 동작, 철회가 알려진 legacy 신규 ENTRY는 거절, 이미 accepted legacy maker는 cutoff 대사/보호. 동일 effect/event replay는 원 사실을 반환. acceptance 유실은 기존 abandon. |
| V8. 재스캔·포지션 비회귀 | intent 없는 APPROACHING/ARMED 철회와 zero-fill 거절 뒤 반복 scan/watch가 옛 READY를 무한 발행/보존하지 않음. 다른 ID의 새 episode가 영구 차단되지 않음. partial/full 원 candidate는 보존되어 Manage disqualifier/charter 복구·STOP/REDUCE 정상, 철회만으로 FULL_EXIT 없음. 기존 관리 ADD 정책·TTL·wait window·risk thresholds 불변. |

예상 검증 소유 파일은 기존 `test_scenario_store.py`, `test_watch.py`, `test_entry_execution.py`, `test_passive_entry_lifecycle.py`, `test_passive_conflict_resolution.py`, `test_bootstrap_runtime.py`, `test_manage_execution.py`입니다. 새 독립 validation harness나 전면 매핑 문서는 필요하지 않습니다. 테스트를 실제 실행하기 전에는 이 설계의 안전성·시점 계약이 검증됐다고 보고하지 않습니다.

## 7. 검수 근거와 한계

사용 스킬은 `investigate`의 코드베이스 모드입니다. 실제 source·호출부·테스트 assertion을 `rg`, 행 범위 읽기, AST로 대조했습니다. source를 import/인스턴스화하지 않았습니다. 초기 파일 추정에서 존재하지 않은 `weapons/registry.py`, `weapons/models.py`는 부재 근거로 사용하지 않았으며, 실제 `scenario/registry.py`, `strategy/manifest.py`, composition까지 추적해 blueprint 결론을 냈습니다. 테스트 이름 검색만 된 항목을 실행 통과로 세지 않았습니다.

검수 source snapshot SHA-256:

| 파일 (`P/`) | SHA-256 |
| --- | --- |
| infra/scenario_store.py | `316b8ee0b39832243c573a3e0e0a33434b69ad668092d999948e74b3aefc7388` |
| infra/effect_store.py | `bba69578ffa409084a9a15f58389cf279ef785bed7522178c296967013af36ff` |
| app/entry_execution.py | `ebbf35d1eb074e86d0c8fa210057af008250ab1198ae6a726ff6347e2126dcf5` |
| entry/idempotency.py | `d52d88538b4cdbe924c2dd995722789c10db2b94b5f4688069c6d69286569194` |
| execute/models.py | `494d7c26e4e9057bf4a917fba5ce506e14c4bed8c756b3a0b00b03acc55bb3f7` |
| app/bootstrap.py | `468cde9a142d2c942c5e80b802bf3f52e79ff1474028a3b0207b3508ffe167b4` |

**처분:** 최초 철회 1건 설계는 위 제약을 포함하여 accepted design recommendation. blueprint ID 예외·토큰/counter 필수론·legacy 일괄 차단·PIT helper의 집행 허가 재사용은 rejected. 운영 발생률·수익 영향·미래 복수 blueprint 기회 정책은 uncertain/out of scope. 운영 결함 S0을 실증한 문서가 아니며, 구현·테스트 통과 또는 전체 지속 전제 완성을 선언하지 않습니다.
