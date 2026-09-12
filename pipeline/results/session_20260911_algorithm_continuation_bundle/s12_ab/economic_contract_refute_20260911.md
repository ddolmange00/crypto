# S12 quant/PIT REFUTE — 경제 비교 계약 (2026-09-11)

대표님, **신규 S1 1건을 재현했습니다.** 측정 생성이 실패한 후보가 cohort 분모에서 사라져, 비교가 미측정이어야 할 조건에서 기존 성공 표본만 소비됩니다. 기본 실험 보고서의 통계 입력 반올림은 별도 S3 보완입니다. 이 검수는 historical 경제 성과나 S12 완료를 증명하지 않습니다.

역할: inherited Astra, 읽기 전용 quant/PIT REFUTE. 추가 에이전트·네트워크·운영 DB·collector·봇 실행 없음. 소스/테스트/계획 수정 없음. 승인된 이 접두의 증거 파일만 작성했습니다. `safe-probe`를 읽고 기존 테스트의 TEMP 경로와 fake book/portfolio/bracket를 확인했습니다. 실제 운영 아티팩트 불변을 별도 조회한 검수는 아니며, 운영 저장소 자체를 열지 않았습니다.

`P/` = `00_auto_trade/src/auto_trade/`, `T/` = `tests/auto_trade/`입니다. 원문 확인 범위는 아래 코드·테스트·계획·기존 S12 보고서입니다. 새 raw dataset 검색 및 lead의 `run_captured_pair.py` 내부 재검토는 하지 않았습니다.

## 1. Accepted S1 — 측정 생성 실패가 성숙 후보의 존재를 지운다

**원인·실행 경로.**

1. `P/app/bootstrap.py:860,967`은 주문 원장 `runtime.sqlite3`와 `passive_measurements.sqlite3`를 별도 저장소로 조립합니다. 동일한 exchange clock을 주입하지만 한 DB 트랜잭션은 아닙니다.
2. `P/app/entry_service.py:301`에서 승인 예정 수량으로 비용을 비교하고 전체 risk를 재검사하며, `:318`에서 최종 승인 수량 동일성을 확인합니다. `:419`의 cost basis를 포함한 주문은 `:434`의 `effect_store.prepare`로 확정됩니다. `P/infra/effect_store.py:4261`은 기존 승인·예약·order facts·outbox 트랜잭션을 소유합니다.
3. `P/app/entry_execution.py:1183`은 결과가 PREPARED일 때만 `_open_passive_measurement`를 호출합니다. 이 호출은 주문 원장 확정 **이후**, claim/route 실행 **이전**입니다. 측정 정체는 `:2663`의 `order.client_order_id`이고, 최초 book·승인 q·limit·고정 horizon을 spec에 담습니다.
4. `P/infra/passive_measurement_store.py:376`의 `open`은 측정 root와 revision 0을 자기 DB에 원자적으로 쓰지만, **이 트랜잭션 이전 실패 또는 전체 rollback**이면 root 자체가 없습니다. `P/app/entry_execution.py:2675`의 broad catch는 경고를 남기고 기존 주문 실행을 계속합니다. 이는 기존 체결·보호를 막지 않는 의도된 설계입니다.
5. `P/infra/passive_measurement_store.py:536`의 cohort 조회는 측정 root에서 출발합니다. 알려진 pending/failed/unmeasured root는 기한 이후 결측으로 포함하지만, 처음부터 저장되지 않은 root는 발견하지 못합니다. `P/app/entry_execution.py:2594`는 이 결과만으로 결측 여부를 판단하고, 결측 ID가 없으면 `passive_fill_statistics`를 호출합니다.

**실행된 반례.** [probe.py](economic_contract_refute_20260911_probe.py)와 [원 출력·해시 JSON](economic_contract_refute_20260911_probe.json)의 `enrollment`에 보존했습니다.

| TEMP 조건 | accepted passive | 새 measurement root | 기존 성숙 root | 성숙 이후 missing IDs | 실제 비용 소비 |
|---|---:|---:|---:|---:|---|
| 정상 birth, 아직 horizon 증거 미완료 | 1 | 1 | 7 | 1 | statistics=None, `passive_measurement_cohort_incomplete=1` |
| 동일 경로, birth만 OSError로 실패 | 1 | 0 | 7 | 0 | sample_count=7, 이유 없음 |

둘 다 실제 기존 EntryExecutionPipeline→Risk→effect prepare→claim→accept 경로입니다. 측정 DB는 실제 SqlitePassiveMeasurementStore이고, 실패 조건에서 **open 직전**만 예외를 주입했습니다. 조회 시각은 원래 120초 지평 이후인 +121초입니다. 7개 선행 표본은 각 조건별 합성 입력이며 **2조건×7개=14개 합성 root**입니다. historical 14개 관측이나 독립 성과 표본으로 세지 않습니다. 현재 8번째 선택은 실패 전 이미 내려졌으므로, 이 반례는 그 선택의 사후 조작이 아니라 **이후 비용 조회의 분모 소실**을 증명합니다.

**Severity/disposition: accepted S1 (비용 추정의 선택편향·경제 비교 적격성).** 실패한 대상이 빠진 사실을 소비자가 알 수 없어 이후 신규 선택에 영향을 줄 수 있습니다. 실제 historical run에서 이 장애가 일어났다는 주장은 하지 않습니다. 실거래 누수, accepted maker 대사 손실, lookahead S0를 재현한 결과도 아닙니다.

**기존 한계와 중복 아님.** `01_flow_V3/07_execute/research.md:315–320`의 all-history 영구 결측은 **알려진 root가 계속 분모에 남아 추정을 거절**하는 정책입니다. 이번 건은 **실패한 root의 존재 자체가 없어 추정을 허용**하는 반대 방향입니다. 기존 `T/app/test_entry_execution.py:3647`은 birth 실패에도 fill/STOP이 계속되는 것을 검증하고, `:4074`는 이미 저장된 결측 root의 배제를 막습니다. 두 계약 사이 enrollment 누락이 이번 추가 반례입니다.

### 복구·독립 DB 원자성 경계 의견 (lead 구현 입력)

- 불변식은 **durable하게 승인된 측정 대상의 존재가 부속 측정 DB의 성공 여부에 따라 사라지지 않는 것**입니다. 대상 선정은 route와 독립이며 AGGRESSIVE_REQUIRED/TTL 등 원래 hard refusal은 대상이 아닙니다. 익명 실패 횟수나 모든 주문 수를 분모로 더하면 이 조건을 위반합니다.
- 주문 확정과 같은 원자성 경계에 대상 정체·conditioning·원래 측정 조건의 증거가 있어야 합니다. 측정 DB는 그 사실의 후속 충족 상태를 소유할 수 있습니다. 기존 order facts/capture completeness 계약을 먼저 검토하되, 현재 risk-decision completeness가 이 MODEL 대상을 이미 보장한다고 가정하지 않습니다. `entry_service.py:493`도 주 원장 확정과 별도 evidence 기록 사이 crash 방향을 명시합니다.
- 두 DB 각각의 BEGIN/COMMIT, 동일 clock, 같은 ID만으로 **두 DB 원자성**을 주장할 수 없습니다. 측정 root 쓰기 성공→ACK 이전 crash, 원장 확정→측정 open 이전 crash, open rollback, seal 실패, 재시작·중복 복구를 구분해야 합니다. 재전달은 동일 immutable spec으로 idempotent여야 하며, 충돌을 새 root로 회피하면 안 됩니다.
- 현재 재개 경로 `entry_execution.py:850` 이후는 원래 승인 시각을 재현하지 않고 기존 projection을 재사용합니다. READY이면 defer, CLAIMED이면 kind에 맞게 복구합니다. `_open_passive_measurement`를 다시 호출하지 않으므로 현재 경로가 missing birth를 자동 복원한다는 주장은 틀립니다. 이 **신규 측정 복구 의견은 아직 구현·crash probe로 검증한 수정안이 아닙니다.**
- 원본 book/limit/q/시각을 이미 보존했다면 그 원문으로 늦게 전달할 수 있습니다. 보존하지 않았다면 현재 book으로 원래 성공 표본을 재구성하거나 시각을 소급해서는 안 됩니다. 누락 대상은 명시적으로 미측정이어야 합니다. 최초 deadline을 재시작 시각으로 늘리면 성숙 분모를 다시 숨기므로 금지합니다. 이후 가시성은 실제 수신/commit/seal 시각을 따라야 합니다.
- 이 보완은 **미래 신규 선택이 읽을 비용 증거 계약**입니다. 이미 accepted된 maker의 tape 대사, 부분체결 STOP, 수수료, cancel cutoff·잔여 정산은 semantic R2 경로대로 계속해야 합니다. measurement 복구 실패를 accepted 경제 의무 차단으로 연결하면 안 됩니다.
- 수정 후 회귀의 핵심: 현재 두 조건 반례, prepare→birth crash, birth COMMIT→ACK crash, seal 지연, 재개방·중복0, hard-ineligible 미등록, A/B 양쪽 공통 대상, 모든 완료/실패/미측정 대상 대사. 기존 7성공+7저장결측 테스트도 유지합니다. known all-history 정책 변경이나 운영 OFF 토글은 이 원인 해결의 조건이 아닙니다.

## 2. 보고서 정밀도 — accepted S3, 더 넓은 주장은 rejected

`P/replay/report.py:1279`의 DailyEquityPoint는 log_return을 소수 10자리로 반올림하고, `P/replay/experiment.py:225`의 child JSON→`:342` `_arm_result`→`:726` paired 계산은 그 값을 사용합니다. `ArmResult.as_document(:150)`도 반올림합니다.

- 직접 ArmResult에 30일의 B 로그수익 `{1,2,3,4}×10^-11`, A=0을 넣으면 원값 paired 하한 `2.1e-11`, PASS입니다. 저장된 JSON은 모두 0이 되어 재계산하면 INCONCLUSIVE입니다. 첫 probe가 이를 재현합니다.
- **실제 native producer→consumer를 추가 확인했습니다.** DailyEquityPoint→JSON→`_arm_result`→paired→ExperimentResult→JSON을 실행하면 처음부터 INCONCLUSIVE이고 저장 결과로 다시 계산해도 동일합니다. [consumer probe](economic_contract_refute_20260911_consumer_probe.py), [원 출력](economic_contract_refute_20260911_consumer_probe.json).
- 따라서 **“기본 러너가 PASS를 냈는데 자기 저장 입력으로 재현되지 않는다”는 일반화는 기각**합니다. accepted 범위는 원값 정밀도 손실과 직접 ArmResult 직렬화 계약입니다. 이번 tiny 수치 반례는 실질 수익 우위도 기존 tail 판정 오류도 증명하지 않습니다. 표시용 반올림을 유지하더라도 통계 입력/재현 원값은 별도로 보존하는 보완이 적절합니다.
- 최초 probe의 period=3은 기본 block length=3과 일치해 표본 자체가 퇴화했습니다. 실패 assertion을 인정하고 period=4로 fixture를 고쳤습니다. 이 수정 이력은 JSON에 기록했고 제품 코드를 바꾸지 않았습니다.

## 3. S12 평가에 필요한 노출·chronological cohort 계약

현행 정본 `01_flow_V3/DESIGN_V2_REBUILD.md:104,159,271,358`, `07_execute/plan.md:253–277,316–362`와 대조했습니다.

1. **현재 universe는 5개입니다.** `P/infra/config.py:14` = BTCUSDT/ETHUSDT/SOLUSDT/XRPUSDT/BNBUSDT, DOGE 제외. 과거 일부 주석의 six symbols는 현재 설정 권위가 아닙니다. 새 dataset 탐색이나 실행범위 확장은 하지 않았습니다.
2. **A=최종 passive 선택만 taker로, B=현행 adaptive**라는 단일 treatment를 유지해야 합니다. comparison/passive_candidate·측정 생산·Risk·동일 초기 공유자본·외생 grid·소스/비용/모델 조건은 공통입니다. 계좌는 arm별 독립 인스턴스이고 각 arm 안에서는 모든 심볼이 하나의 capital/reservation을 공유합니다. 동적 deadline, 실제 q/거래/최종 비용, 정책이 바꾼 이후 cohort는 결과이므로 같아야 한다고 assert하지 않습니다.
3. **Cold start는 빈 cohort에서 시작합니다.** 동일 conditioning 안의 root들이 각자의 원 지평·coverage·지식/commit/visible 시각을 지나야 다음 판단에 들어갑니다. 7개는 `learn/effective_n.py:133`의 건수 하한이고 신뢰구간이나 독립성 보증이 아닙니다. 5심볼/다른 trigger/다른 horizon의 7개를 한 묶음으로 합쳐서는 안 됩니다. 7개 이후에도 비교 부등식이 maker를 지지하지 않으면 자연 taker가 맞습니다. 성공 표본 이식·복제, threshold 완화로 maker 노출을 만들지 않습니다.
4. `entry_execution.py:2626`의 conditioning은 model version, symbol, side, trigger event/confirmation/timeframe, beyond-band, horizon, taker/maker fee, latency, cancellation credit, spread floor입니다. 전략명은 제외하는 것이 기존 명시 정책입니다(`T/app/test_entry_execution.py:3624`). q는 sample의 분모와 현재 depth impact에 반영되며, 임의 전략별 cohort 분할은 이번 요청 범위가 아닙니다.
5. `passive_measurement.py:313,330,422`는 최초 전량 taker VWAP를 고정하고, 전량 maker 모의체결 뒤에도 원 deadline까지 markout을 수집하며, 잔량은 최초 postdeadline 실제/모델 book 계약으로 평가합니다. 종료 직후 성공 표본만 선공개하면 안 됩니다. as_of/coverage와 evaluation/receipt, available/write/visible의 역할을 구분해야 합니다(`passive_measurement_store.py:420,516`). archive event time은 당시 수신 증거가 아닙니다.
6. **분모 대사:** 신규 측정 대상→measurement root→각 시점 성숙 집합→completed 및 explicit missing을 연결해야 합니다. 이번 S1 때문에 root 테이블만 세면 enrollment 완전성을 증명하지 못합니다. `passive_cost_samples=0`은 통계 미생성 표시일 수도 있으므로 완료 root 0으로 읽지 않습니다. revision은 root 상태 갱신이며 29revision=1root입니다. A와 B의 동일 원기회를 독립 표본 둘로 합치지 않습니다.
7. 추정은 `Σfilled/Σrequested`, 체결 q 가중 adverse selection, 잔량 q 가중 wait입니다(`effective_n.py:133`). MODEL 비용은 최초 mid 단위, 초기 taker 대비 추가 wait이며 legacy와 섞으면 미측정입니다. 실제 총계좌 수익은 별도입니다. 정책이 쓰는 worst-adverse/clipped wait 점추정 자체를 unbiased 실현손익 추정이라고 부르지 않습니다. cohort 누락 방지는 선택편향 한 종류를 막으며 레짐 비정상성·주문 종속성까지 없애지는 않습니다.
8. **Treatment census를 단계별로 구분합니다.** 비용 비교 가능 횟수→B passive 선택→accepted passive→maker 체결 q/금액→부분/전량·취소·expiry/fallback→STOP·잔여 정산·cash/funding/fee·자본 점유/지연. B accepted passive가 없어 양쪽 taker만 실행되면 실제 차등 노출이 없으므로 maker 정책 경제 효과는 미측정입니다. 반대로 accepted passive가 기다리다 무체결 종료된 경우에도 대기·기회비용이라는 정책 노출은 있습니다. maker fill 0을 모든 정책 노출 0과 혼동하지 않습니다. maker 수수료·체결 우위를 말하려면 실제 maker fill 증거가 필요합니다.
9. **성과 단위는 전체 KST 달력일 계좌 Δℓ입니다.** `replay/report.py:1233`은 cash+funding+unrealized 자산과 자정 mark 결측·파산을 구분합니다. `learn/paired_block.py:212`는 무거래일을 포함한 일별 paired block, 결측/파산, 단측 가설을 처리합니다. 기본 α=.0125의 7일 하한은 위 7개 비용 root와 전혀 다른 계약이며, 7일 자체가 강한 통계 검증을 보장하지 않습니다. maker가 나온 구간/승리 거래만 남기거나 cold-start 손익을 사후 제거하지 않습니다. 평가 창·burn-in·비용/체결 스트레스·반복시험은 사전 고정하고 미확인 일은 0으로 채우지 않습니다.
10. MODEL book/queue·nq 미제공·ARCHIVE_EVENT_TIME_ASSUMED·SNAPSHOT_AT_DOWNLOAD 조건은 보고서의 source/identity와 함께 남겨야 합니다. 동일 모델에서 관측한 정책 차이를 실체결 성과로 승격하지 않습니다. 초기·종료 포지션과 미실현, 수수료·funding의 계좌 대사도 필요합니다. 과거 7창 synthetic 기능검증은 fresh portfolio를 사용했으므로 historical 공유자본 비교의 대체물이 아닙니다.

## 4. 기존 방어·보고서 판정 및 실행 증거

- **이미 구현:** route와 독립적인 passive candidate (`entry/execution_policy.py:226`, 테스트 `:189`), strict TTL/geometry/hard preference, 정확한 승인 q와 최종 risk 재검, 단위·가중치, fixed horizon 및 poll 분할·nq 보존, root idempotency/재시작/CAS, PIT chain 전 revision 시각 검사, 알려진 미측정 후보 포함. 부재로 제안하지 않습니다.
- **기존 한계로 유지:** all-history 영구 결측(`07_execute/research.md:319`), 7건의 비독립성, MODEL grade, legacy 시각 복구 불가. 과거 성공 표본만 남기는 기간 삭제로 해결하지 않습니다. revision의 code_digest는 저장 증거(`passive_measurement_store.py:201,615`)이며 버전 동결/모델 identity를 생략해도 된다는 허가는 아닙니다.
- `replay/experiment.py:698–733`은 동일 window/grid·config 및 scan 오류를 검사하고 paired 결과를 계산합니다. **S12 maker 노출 assertion을 대신하지 않습니다.** 기존 `s12_ab/summarize_tail.py:328–359`는 B passive projection과 maker fill을 별도로 세고, projection이 있더라도 DESCRIPTIVE로만 표시합니다. 이 제한된 라벨은 적절합니다. 기존 tail의 1root/29revision, maker0, full KST0, `INCONCLUSIVE_NO_PASSIVE_SELECTION`/`no_paired_days`는 그대로입니다. 이번 검수는 그 종료 DB를 다시 열지 않았고 기존 JSON/검수 문서를 읽었습니다.
- 실행 명령: `.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/economic_contract_refute_20260911_probe.py` → **254 passed**, exit0, engine/test Python **653파일 해시 전후 동일**. JSON에 실제 pytest 인자·출력·각 해시를 보존했습니다. 해당 실행은 pure/store/effective_n/resolver/experiment 및 chronological collector, birth failure, known incomplete cohort 검증을 포함합니다. 전체 엔진7830/소비자347을 이 검수에서 재실행했다고 주장하지 않습니다.
- 추가 실행: 같은 경로의 `economic_contract_refute_20260911_consumer_probe.py` → exit0, 실제 DailyEquityPoint→arm→문서 consumer 검증. 모든 추가 프로브는 합성 반례이며 historical 경제 승격 검증은 0건입니다.

**최종 disposition:** S1 enrollment 분모 소실을 lead 수정 입력으로 채택. S3 원값 정밀도 보존은 별도 보완. 기본 runner 판정 불일치의 일반화·all-history 신규 갭·7합성창/14입력의 역사적 성과 주장은 기각합니다. 소스 수정은 lead가 소유하며 이 sidecar는 수정하지 않았습니다.
