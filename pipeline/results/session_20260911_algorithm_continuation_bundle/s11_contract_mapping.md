# S11 family④ 계약 지도 — 동결 중 읽기 전용 준비

2026-09-11 · Boyle 작성 · Ampere는 family 등록·소비·테스트 범위를 읽기 전용 조사했으며 Boyle이 주요 근거를 재대조함. 작업 지침: `investigate` 코드베이스 모드. 이 파일은 구현 계획의 새 권위가 아니라 lead가 다음 쓰기 범위를 정하기 위한 증거임.

**결론:** family④의 네 전략과 forceOrder→cascade→overlay 경로는 이미 구현·배선되어 있음. 최초 연결·분별 수신 시점·late event·보관 밖 사건의 방어도 존재함. 미완인 공통 계약은 **관측 범위와 자료 의미가 판정·저장·재시작을 지나도 같은 증거로 남는 것**임. 가장 작은 다음 보완 후보는 **알려진 연결 종료를 backoff의 첫 await 전에 반영하는 것**이며, 정적 제어 흐름으로 확인했지만 이번에는 실행 재현하지 않았음. 영속 coverage 복구와 대표 snapshot의 typed 의미 보존은 별도 연관 경계로 남음.

소스·테스트 수정, 제품 모듈 import/인스턴스 생성, pytest, runtime·collector 시작/중단, DB 접근, 네트워크, env·설치는 모두 하지 않았음. 실행한 것은 텍스트 읽기·`rg`·표준 라이브러리 AST/해시 계산뿐임. 현재 fullengine 회귀의 결과를 이 문서가 선행 선언하지 않음.

아래 `P`는 `00_auto_trade/src/auto_trade/`, `T`는 `tests/auto_trade/`임. 행 번호는 이번 읽기 시점 기준임.

**현재 권위와 원문 대조**

| 근거 | 현재 해석 |
| --- | --- |
| `PHASE.md:14` 현재 커서, `01_flow_V3/PLAN.md:21` 실행 큐 | V2 rebuild 실행 중. S02·S08 완료 기록과 S11 잔여를 구분함. S12·기타 후속 순서를 새로 바꾸지 않음. |
| `01_flow_V3/DESIGN_V2_REBUILD.md:270` S11 | observe·weapons, 소스 coverage·사건별 반증. 의존성 S02·S05·S08. 관측 불능의 0 채움과 청산 전수 가정 금지. |
| 같은 설계 `:145`, `:148` | ④는 RF3·RF4·RF6·R. A6는 ① 단독이며 funding은 기록용. F1 청산 캐스케이드 반전·F2 funding/basis 회귀는 후보이지 현행 구현 완료 선언이 아님. |
| `pipeline/results/session_20260911_algorithm_research.md:307`, `:407` | forceOrder는 손실성 대표 snapshot; 연결 coverage와 사건 완전성을 구분. 최초 연결·재연결·late event·재시작 watermark 회귀를 요청함. |
| `01_flow_V3/01_observe/plan.md:570`, `pipeline/results/session_20260909_s12_total_cost_execution.md:510` | 09-10에 cold-start, receipt cutoff, partial dominance, eviction/late insertion을 이미 보완. 보고된 61/1103 통과는 당시 결과이며 이번 독립 실행 수가 아님. |

09-08 S02 결과의 “부분합이 5M 이상이면 ACTIVE” 설명은 현행 계약이 아님. 09-10 후속과 현재 `P/observe/cascade.py:150`은 누락된 반대 방향을 알 수 없으므로 부분 관측은 금액과 무관하게 abstain함. 외부 거래소 문서는 이번에 조회하지 않았으며, latest/largest 문구 충돌은 위 연구 원문이 보존한 근거로만 인용함.

**생산자→판정→저장→소비 지도**

| 자료/경로 | 확인한 실제 계약 | 상태와 한계 |
| --- | --- | --- |
| Funding 현재값 | `P/observe/sources/binance_rest.py:691` premiumIndex→`funding_rate`; `P/observe/capture.py:273`→snapshot.fields→RF4/RF6 선언 요건 | already implemented + wired. 현재 필드와 정확한 정산 사건은 별개임. |
| 정확한 funding 정산·cadence | REST `:702`→`FundingSettlementFact(settlement_at, rate, mark, available_at)`; `:756` schedule은 실제 history+fundingInfo; `P/observe/capture.py:285`; `P/app/manage_execution.py:1488`, `:1500` 소비 | already implemented + wired. 실패는 빈 batch/None로 남기며 과거 정산을 현재 funding 값으로 채우지 않음. 기존 회계 경로를 S11에서 복제할 이유 없음. |
| Crowd/top positioning | REST `:940`의 global-account/top-position 두 GET→공통 timestamp 정렬·log divergence·과거 baseline robust z(`:1006`); freshness는 earlier receipt, availability는 later receipt(`:1035`) | already implemented + wired. TOP_ACCOUNT live leg는 S02에서 제거됨. 별칭 상수·역사 archive 열이 남아 있다는 이유로 live 생산 중이라고 판정하지 않음. |
| OI/taker/funding 시계열·관리 지표 | `P/app/scan.py:1816`→`infra/flow_observations.py:264` 단일 read transaction→`app/flow_reader.py:384`→`manage/flow_facts.py:183`→`manage/journal.py:1148` | already implemented + wired. source-time·availability cutoff, sample 수·digest·missing reason이 있음. 모든 polling 사이 사건을 복원하거나 physical postcommit visibility까지 증명하는 계약이라고 확대하지 않음. |
| Basis 원자료 | 같은 premiumIndex의 `index_price`→`P/app/scan.py:1929`→`infra/observation_snapshots.py:126` | already implemented + wired as observation. 이 저장 자체는 F2 회귀 전략·증분 가치 입증이 아님. |
| ForceOrder lifecycle | `P/app/bootstrap.py:1231` 생성→`worker_group.py:328` 실제 start 소유→`app/scan.py:1188` read 주입→`observe/capture.py:449` | already implemented + wired. Bootstrap 객체 생성은 연결 시작과 다름. 이번에는 어느 객체도 생성하지 않음. |
| ForceOrder 판정 | `P/observe/sources/binance_ws.py:368`→`observe/cascade.py:121`→`observe/conditions.py:818`→`MarketConditionSet.overlays/evidence` | already implemented + wired. 실제 minutely transport 관측을 판단하며 전수 청산 집계가 아님. |
| 저장·화면 | `P/app/scan.py:1905`→`infra/observation_snapshots.py:306` condition_evidence JSON→`scripts/ops/desk_data.py:5856`; `dashboard/crypto_reader.py:3006` | 판정 문자열은 durable + wired. coverage 시작/끝·분별 receipt·collector 폐기 watermark·원문 hash/epoch는 이 저장 경로에서 소실됨. |
| Capability census | `P/observe/source_fields.py:145` force_order static capability 존재. 별도 market-stream census는 `binance_streams.py:126`, `:830`의 mark/book/depth/kline 집합 | force_order 등록을 공통 market-stream census에 포함됐다는 증거로 쓰지 않음. forceOrder의 현재 진단은 read→cascade reason 경로임. |
| Historical metrics coverage | `P/replay/dataset.py:912`, `:946` metrics 각 PRESENT partition의 실제 CSV header를 필드별 검사 | already implemented + wired. partition/header coverage이며 행의 시간 연속성이나 forceOrder 사건 coverage가 아님. 검색한 replay dataset/loader/transport에는 forceOrder 원문/epoch 재생 경로를 찾지 못함. |

`FieldMeta`는 이미 source/event_time/received_time/available_at/reception/coverage/calculation_version을 가짐(`P/observe/quality.py:46`). `FlowMetricEvidence`도 sample/digest/missing reason을 영속 관리 문맥에 전달함. 따라서 모든 자료에 새로운 평행 schema를 만들기보다 이 계약들의 **자료별 의미와 판단 증거의 전달**을 보완하는 것이 공통 경계임.

**family④의 실제 실행 조건**

| 전략 | manifest 상태·입력 | entry evaluator 등록 | 청산 입력 |
| --- | --- | --- | --- |
| RF3 crowd fade | ACTIVE; `weapons/RF3_crowd_fade_scalp/manifest.py:80`, `:90`, `:95`. Crowd/top divergence 값과 z, BAR_FLOW 반전 | 같은 디렉터리 `evaluators.py:7` mark-inside-band; `:13` closed-boundary invalidation | detector `:95`, `:197` LIQUIDATION_CASCADE 차단 |
| RF4 funding fade | PASSIVE_OBSERVE; `RF4_funding_fade_scalp/manifest.py:50`, `:62`, `:67`. Funding 극단과 H1 추세 조건 | `evaluators.py:7`, `:13` 공통 band trigger·closed-boundary | detector `:87` 차단 집합 |
| RF6 LSR/flat funding | PASSIVE_OBSERVE; `RF6_lsr_flat_funding_scalp/manifest.py:43`, `:55`, `:60`. LSR 극단×funding 평탄 | `evaluators.py:7`, `:13` 공통 band trigger·closed-boundary | detector `:69`, `:120` 차단 |
| R_gex | PASSIVE_OBSERVE; `R_gex_reversal_scalp/manifest.py:73`, `:93`. 옵션 max-pain/만기/반전 조건; signed dealer gamma의 전체 구현과 다름 | `evaluators.py:12` 새 닫힌 15m reclaim; `:18` closed-boundary | detector `:118` 차단 집합 |

정확한 네 전략 집합은 `T/strategy/test_registry.py:150`이 단언함. 공통 `strategy/evaluator.py:45`는 PASSIVE도 의견·분모를 생산하고, `app/scan.py:1323`이 실제 상태를 전달해 `scenario/materializer.py:362`에서 materialization을 제한함. OPERATIONAL은 등록 증거 상태이며 ACTIVE와 동의어가 아님. 임계·로스터·차단 정책 변경은 이번 준비 범위 밖임.

공통 field 요건은 None/quality/reception/source/availability/freshness를 검사하며(`P/strategy/requirements.py:128`), 실패 시 detector를 실행하지 않음(`strategy/evaluator.py:51`, `:72`). `NO_EVENT` 허용 테스트(`T/strategy/test_requirements.py:326`)는 합성 mark의 reception 규칙만 확인하므로 forceOrder coverage의 진실성 증거로 세지 않음. `gating_overlays`에서 관측 전용으로 제외한 것은 VOL_SHOCK·EVENT_WINDOW이며 LIQUIDATION_CASCADE는 제외하지 않음(`P/observe/models.py:131`, `:153`). 네 전략이 청산 overlay를 소비한다는 사실은 F1 반전/가속 의견 producer가 완성됐다는 뜻이 아님.

**ForceOrder의 현재 시점·coverage 계약**

| 경계 | 실제 의미와 근거 | 기존 검증 범위 |
| --- | --- | --- |
| 최초 연결 | `_covered_since_wall`은 연결 성공 시 host wall clock; 닫힌 분과 `[connect, current]`의 교집합만 coverage. 이미 끝난 분으로 소급하지 않음. `binance_ws.py:279`, `:405`, `:422` | `test_cascade.py:381`, `:402`의 경계값 assertion 존재 |
| 연결 epoch보다 과거 조회 | 현재 epoch가 as_of 뒤이면 MISSING. 과거 epoch를 복원하지 않음. `:378`, `:393` | cold-start/future-epoch assertion 존재 |
| 정상 full minute·사건 0 | 해당 분 시작 전부터 계속 연결됐고 저장 bucket이 없으면 NO_EVENT. classifier는 usable quiet. `:405`, `:412`; `cascade.py:154` | `test_cascade.py:259` 생산자→classifier. **피드에서 관측한 무사건**이며 전체 시장 청산 0이라는 뜻 아님 |
| 재연결 | 성공 시 bucket·분별 receipt·last receipt·unavailable-through를 모두 clear하고 새 epoch. `:278` | 수동 epoch 변경 테스트는 있음. 실제 `_loop`의 disconnect→backoff→reconnect 상태 전이를 끝까지 검사한 테스트는 검색 범위에서 찾지 못함 |
| 연결 종료 | `read.connected`는 현재 epoch 존재 여부에 의존. 정상 finally에서 None. 예외 처리 중 backoff await가 먼저 실행되는 지연은 아래 G1 | `test_cascade.py:577`은 `_loop`를 stub으로 교체한 thread restart 검사이며 이 순서를 검증하지 않음 |
| 사건 집계 | `_ingest`는 symbol/side/T 또는 E로 분 귀속, `(l 또는 q)×(ap 또는 p)`를 합산. 양측 합산 50M cap. `:320`, `:334`; fold `:180` | `test_cascade.py:52` 합계·방향·cap assertion. delivery 중복 제거·원문 receipt 재생은 별도 미검증 |
| 보존 내부 첫 late print | 같은 과거 bucket에 추가하거나, 보존 범위 내부 빈 분에 시간순 삽입. 현재 분에 합치지 않음. `:165`, `:172` | `test_cascade.py:494`의 late_missing_bucket 분기 |
| 보존 밖/퇴출 | 오래된 새 분은 fold하지 않음. `_unavailable_through_minute`로 그 이하 조회를 MISSING 처리. `:170`, `:356`, `:393` | `test_cascade.py:494` evicted 분기. 30은 **최대 bucket 수**로 구현되어 있으며 연속 30분의 완전 보존 보장이 아님 |
| 실제 receipt가 cutoff 뒤 | 분별 마지막 fold receipt가 as_of 뒤면 그 분 전체 MISSING. 같은 분의 과거 revision을 재구성하지 않음. `:348`, `:361`, `:398` | `test_cascade.py:425`의 전/경계 후 조회 |
| 다른 open minute의 늦은 receipt | 직전 닫힌 분의 per-bucket receipt를 사용해 이미 알려진 분을 불필요하게 숨기지 않음. `:403` | `test_cascade.py:476` |
| partial coverage·큰 관측량 | 원본 합은 read에 남을 수 있으나 CONNECTED/부분 coverage면 cascade abstain. `cascade.py:146` | `test_cascade.py:453`, `:529`; 부분량으로 우세 방향을 증명하지 않음 |
| 캔들·판정 cutoff | reader는 captured_at, M1/M15는 watermark와 각 캔들 receipt 상한으로 절단. 마지막 M1과 bucket의 정확한 minute identity 필요. `capture.py:449`, `:453`, `:465`; `cascade.py:177` | `test_cascade.py` clock mismatch·미래 read와 `test_capture.py:78` cold reader 회귀. 서로 다른 시계를 하나의 watermark라고 쓰지 않음 |
| process restart·persisted watermark | constructor는 빈 메모리 dict, start/stop은 thread lifecycle. 저장소 주입/load/save 없음. persisted snapshot의 observed_at은 collector replay cursor가 아님 | 영속 cursor·unavailable-through 복구는 **not found in inspected scope**. 현재 cold-start 보수성은 남아 있으므로 곧바로 과거 값을 정상 0으로 복원한다는 결함 주장도 하지 않음 |

`ForceOrderRead.available_at`은 기본적으로 read의 as_of이며(`binance_ws.py:103`), `last_received_at`은 원문 fold 시각, `coverage_start/end`는 연결 교집합임. 물리적 commit 시각이나 durable decision-visible seal이 아님. 코드의 host `time.time()/datetime.now(UTC)`를 ExchangeClock 주입값이라고 서술하지 않음.

**확인된 공백·가설과 처분**

| ID | 판정 | 근거·함의 |
| --- | --- | --- |
| G1 알려진 disconnect의 늦은 상태 반영 | 제어 흐름 확인; 실행 반례 미실행. 다음 최소 패치 후보 | `_loop` except `binance_ws.py:301`→await `:311`→finally `:315` 순서. AST로 handler 안에 epoch 무효화 대입이 없음을 확인. 그 동안 read는 이전 연결이 계속됐다고 계산할 수 있음. |
| G2 영속 read 증거·재시작 경계 | partially implemented: 판정 문자열 durable, typed witness/cursor 복구 not found | `LiquidationCascadeFact`의 메타는 `conditions.py:818`에서 문자열로 축약되고 `MarketConditionSet`에는 해당 typed fact가 없음(`models.py:157`). 저장 키는 `(symbol, observed_at)` INSERT OR IGNORE(`observation_snapshots.py:289`). 같은 watermark의 늦은 read revision까지 보존한다고 주장할 수 없음. |
| G3 대표 snapshot의 의미 | 문서·주석은 존재, typed exhaustive/representative 계약은 inspected scope에서 not found | static capability는 `authority=authoritative`, `coverage=closed_minute`; read/fact에는 exhaustive=false·sampling rule·raw ref가 없음. 연결 완전성과 사건 전수성을 분리해 저장·소비할 수 있어야 함. |
| G4 “notional lower bound”의 강한 표현 | 범위 제한/추가 검증 필요; 새 실행 결함으로 채택하지 않음 | 원문은 기술적 관측 합계를 요구함. 현 구현은 각 delivery를 합산하고 cap하며 l/q·ap/p fallback을 사용함. 원문 중복·snapshot 대표 선택·누적/부분체결 의미까지 증명한 전수 하한으로 사용할 수 없음. 숫자와 전략을 조용히 바꾸는 대신 의미·계산 버전·raw 근거부터 구분해야 함. |
| G5 funding 지표의 정산 의미 | implemented + tested as fixed-grid representation; 실제 정산 계약과 명세 분리 필요 | `infra/flow_observations.py:50`, `:321`은 premiumIndex 현재율을 고정 28800초 grid의 최신 대표로 축약. `test_flow_observations.py:112`도 이를 단언함. `funding_settlements`/`funding_percentile` 이름이 있어도 정확한 venue 정산 사건이나 변경 cadence가 반영된 표본은 아님. 회계의 exact settlement 경로와 구분해야 함. |

G1의 정적 반례: 연결이 12:00:00 이전부터 유지되다가 12:00:59.8에 예외로 종료되고, 첫 1초 backoff await 중 12:01:00.2에 읽는 경우를 가정함. epoch가 남아 있어 마지막 닫힌 12:00분을 fully_observed로 계산할 수 있고, bucket이 없다면 NO_EVENT가 됨. 성공 연결 뒤 backoff는 1초로 reset되므로 “모든 reconnect 대기 60초 동안 연결 상태가 남는다”는 주장은 하지 않음. 운영 발생 빈도·영향은 미확인임.

**다음 쓰기 범위를 정할 최소 공통 계약**

첫 후보는 `P/observe/sources/binance_ws.py`와 기존 `T/observe/test_cascade.py` 경계임. 실제 소켓 종료가 알려진 뒤에는 읽기 가능한 연결 epoch를 즉시 닫고, backoff는 다음 연결 시도만 지연해야 함. 기존 locked read·partial abstain·cold-start·cap·전략 임계·overlay 정책은 그대로 사용할 수 있음. 다음 author는 실제 `_loop`를 fake async transport/clock으로 실행해 G1 red→green을 먼저 확인할 수 있음. 새 collector·env·관찰 gate나 funding/positioning 전략 변경이 필요하지 않음. **이번에는 이 보완을 구현하지 않았음.**

그 다음 coverage 증거 경계는 다음 조건을 함께 만족해야 함. 이는 후보 계약이며 파일 독점 author 위임 전 설계 결속이 필요함.

- 기존 read의 `symbol`, judged minute, source/calculation version, 두 방향 관측 합, reception, coverage 교집합, receipt/availability를 같은 immutable 증거로 전달함. 자료 의미는 representative snapshot/비전수로 명시하고 missing과 measured no-event를 분리함. Null 과거 행은 unavailable이며 기존 문자열을 정상 coverage로 역변환하지 않음.
- `capture→MarketConditionSet/SymbolSnapshot→scan→기존 observation store`에서 판정과 그 witness를 결속함. 단순 JSON 열 추가만으로는 같은 watermark의 late revision 유실을 해결하지 못하므로 원래 summary를 보존하면서 revision identity·중복 의미를 먼저 확정해야 함. 기존 store의 add-only·raw evidence 패턴을 재사용하고, 실패가 진입/보호 실행을 차단하는 새 gate가 되지 않게 함.
- 재시작 복원은 현재 연결을 과거 epoch에서 되살리는 작업이 아님. 마지막 영속 지식 cutoff·폐기 경계·read revision을 복원하고 새 연결은 새 epoch로 시작함. downtime을 0으로 채우지 않으며, 원문/분별 receipt revision 없이 과거 cutoff의 bucket을 재구성하지 않음. 저장 commit/가시 cutoff도 실제 시각으로 결속해야 함.
- 범위 후보는 기존 `observe/sources/binance_ws.py`, `observe/{cascade,conditions,models,capture}.py`, `app/scan.py`, `infra/observation_snapshots.py`와 해당 기존 테스트임. 실제 lifecycle 주입이 필요하면 `app/bootstrap.py`·`worker_group.py`도 lead가 소유권을 직렬 지정해야 함. 이 문서는 그 파일들의 쓰기 권한 확대가 아님.
- Funding/positioning은 같은 “값+자료 의미+시점+표본 근거” 원칙을 쓰되 exact settlements, 현재율의 8h 대표 표본, account/position ratio를 하나의 경제 단위로 합치지 않음. F1/F2의 반전/추세가속 선택이나 임계 변경은 별도 가설 검증 경계로 유지함.

**다음 검증에서 메워야 할 경계 — 이번 실행 수 0**

1. Fake `_loop`에서 정상 연결 후 예외·분 경계·backoff 중 read·재연결을 실제로 통과시킴. 첫 await 전에 DISCONNECTED/미관측이 되고 새 epoch 이전 분은 NO_EVENT가 아님을 단언함. 기존 `_loop` stub thread restart 테스트와 구분함.
2. 수신 0의 full minute, partial minute, 큰 partial sum, future receipt, 같은 분 late revision, open-minute receipt, 내부 빈 분 삽입, 보관 밖 사건을 공통 read→capture→소비로 연결함.
3. 영속 범위를 맡을 때만 TEMP DB에서 동일 watermark의 서로 다른 read revision, commit 전후 장애, process restart, unavailable-through 보존, legacy NULL, 과거 as_of 조회를 검사함. 이전 epoch는 새 연결 coverage로 사용하지 않음.
4. 대표 snapshot 중복/부분체결/legacy fallback/cap 방향 순서의 산술 의미를 raw receipt와 함께 단언함. 전체 청산액·사건 수·시장 우세 방향의 정답으로 바꾸지 않음.
5. family 등록·field requirement의 기존 assertion과 actual overlay 소비를 구분함. F1/F2가 없는 상태를 성능 비교로 메우지 않으며, 고정 8h 표본과 정확 정산/cadence 변화의 차이를 명시함.

Author 위임 후 후보 표적 명령은 `python -B -m pytest -o addopts= -q -p no:cacheprovider --basetemp <OS_TEMP> tests/auto_trade/observe/test_cascade.py tests/auto_trade/observe/test_capture.py`임. 영속/가족 계약을 실제로 변경하는 경우에만 해당 store·scan·strategy 테스트로 넓힘. 현재 fullengine 실행 중에는 이 명령도 실행하지 않았음.

**검색 범위와 해시 증거**

`rg`로 `forceOrder|force_order|ForceOrderRead|LiquidationCascadeFact|liquidation_cascade|unavailable_through`, `SOURCE_CAPABILITIES|source_capability`, `POSITIONING_FUNDING_IMBALANCE`, `funding_settlements|funding_schedule|funding_pct_rank`, `exhaustive|representative_snapshot|raw_hash|raw_ref`를 생산자와 소비자 양쪽에서 검색함. 범위는 `00_auto_trade/src/auto_trade/{observe,infra,app,replay,weapons,strategy,scenario,manage,learn}`, `tests/auto_trade`, `scripts/ops/desk_data.py`, `scripts/analysis`, `dashboard/crypto_reader.py`, 위 계획·결과 문서임. 파일명 단독 검색 실패를 부재 근거로 사용하지 않았음. 읽은 테스트의 assertion 존재와 과거 세션 통과 기록을 이번 실검증으로 합산하지 않음.

다음 해시는 조사 후 AST 확인 시 계산한 스냅샷임. 전체 fullengine의 전후 동결 manifest를 대체하지 않음.

| 파일(`P`/`T` 기준) | SHA256 |
| --- | --- |
| `P/observe/sources/binance_ws.py` | `a47cea177fba798cc8badf07e73d9f39472bbe3d157c03d948399485f36ba90f` |
| `P/observe/cascade.py` | `1813adf0f67c3bd777d4f7a3e03c7f60ac2a4ab6157ea14a6c831f247e733448` |
| `P/observe/capture.py` | `85bdab2b9ec47b3037aa7607b85c0c72076389c0365ad826ed75329e28cd6e14` |
| `P/observe/conditions.py` | `beaec5d6793798c8c8c6b9008ff25e9c2e6d1d040ba8c7106dfd1fe6534fd642` |
| `P/observe/source_fields.py` | `0e7a8108f59eb50a5c0d388b4c31fb04cde9e913bc44cea928d61fc3e3d1587c` |
| `P/infra/observation_snapshots.py` | `2038488215967fcf3993eb45565b1320e82e8239dbdb5969fda85cc7c6406c84` |
| `P/infra/flow_observations.py` | `1d1ab25028edc1446f0e04d89ff2d66c6297fe08fc2cfe271b2e7ef9a404b54b` |
| `P/app/flow_reader.py` | `68f2b959b301f34877dddb9bc5e5ada3abceee1d68c955ffe9ed91f0bb88b310` |
| `T/observe/test_cascade.py` | `299a977af412168c57acebcc034749ec1c2ec0fe3f702cb684cef2a536b06f74` |

이번 작업의 파일 변경은 이 `s11_contract_mapping.md` 하나임. 다음 소스 작성은 lead 위임 후 진행하며 현재 동결은 유지함.
