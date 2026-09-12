대표님, completed MODEL tail pair의 원장과 보고서를 대조했습니다. **RECONCILED_WITH_SCOPE_LIMITS**이며 수집기의 `INCONCLUSIVE_NO_PASSIVE_SELECTION` 판정을 지지합니다. 검토한 pair에서 accepted bug finding은 0건입니다. A/B 성과 동등성이나 adaptive 우위를 검증한 결과는 아닙니다.

근거 원문·SHA-256·재현 SELECT·arm별 상세값·finding disposition은 [tail_retry1_review.json](tail_retry1_review.json)에 기록했습니다. 이 리뷰는 collector를 재실행하지 않고 기존 [metrics](tail_retry1_metrics.json), [execution](tail_retry1_pair_execution.json), [experiment](tail_retry1_experiment.json)와 종료된 DB 24개를 직접 읽었습니다.

| 확인 항목 | A: replay-5d2548677b41b119 | B: replay-8ca5cf8bc48f4551 |
|---|---:|---:|
| child returncode / durable report 일치 | 0 / 일치 | 0 / 일치 |
| 실제 ticks / 예정 grid / deadline | 3037 / 3036 / 1 | 3037 / 3036 / 1 |
| entry / reduce / protect 체결 | 1 / 4 / 1 | 1 / 4 / 1 |
| 체결 이벤트 / 종료 포지션 / 잔여 포지션 | 6 / 1 / 0 | 6 / 1 / 0 |
| 총 실현손익 / 총 수수료 (quote) | 6.932762427350187 / 3.474841891668475 | 6.932762427350187 / 3.474841891668475 |
| funding / 순현금 증가 (quote) | 0 / 3.457920535681712 | 0 / 3.457920535681712 |
| 종료 현금 | 10003.45792053568 | 10003.45792053568 |
| 포지션 단위 net-R | 0.19218324496253802 | 0.19218324496253802 |
| 주문 facts: market / stop_market | 5 / 10 | 5 / 10 |
| passive projection / maker 체결 | 0 / 0 | 0 / 0 |
| 의사결정 당시 기록된 prior 수 | 0 | 0 |
| measurement roots / revisions | 1 / 29 | 1 / 29 |
| 최종 root 상태 | completed / horizon_complete | completed / horizon_complete |
| full KST days / paired days | 0 / 0 | 0 / 0 |

표는 각 arm의 관측값을 병기한 것입니다. 서로 다른 treatment 결과를 같아야 한다고 assertion하지 않았습니다. A [child](tail_retry1_child_03.stdout.txt)·[report](tail_retry1_runs/arm-a/replay-5d2548677b41b119/report.json), B [child](tail_retry1_child_04.stdout.txt)·[report](tail_retry1_runs/arm-b/replay-8ca5cf8bc48f4551/report.json)를 각자 대조했고, 저장된 collector의 보고서 필드와 선택한 DB 필드도 각각 일치했습니다.

수집기 변경 검수:

- **C1 accepted — 외생 입력만 정렬:** [summarize_tail.py:115](summarize_tail.py)는 config/dataset, 예정 bar·funding·midnight·passive·total/grid를 비교합니다. actual ticks, dynamic deadline, request count, funnel/economics는 결과로 남깁니다. 현재 MODEL pair 범위에서 적절합니다.
- **C2 accepted — passive 미선택은 inconclusive:** [summarize_tail.py:328](summarize_tail.py)의 B passive projection 기반 판정을 실제 order_kind와 liquidity_role로 교차 확인했습니다. 경제 체결이 존재하는 것만으로 treatment 효과를 선언하지 않습니다.
- **C3 accepted — WAL 잔존으로 writer를 추론하지 않음:** [summarize_tail.py:150](summarize_tail.py)는 sidecar를 기록하고 committed bytes를 확인합니다. 24 DB 모두 main DB·WAL SHA/크기/mtime 불변, WAL은 0 bytes였습니다. SHM SHA/크기도 같지만 조회 과정에서 24개 SHM의 mtime이 갱신됐습니다. 전체 디렉터리 metadata 불변을 주장하지 않습니다. 프로세스 census는 수행하지 않았습니다.
- **C4 accepted — cost basis 원문 보존:** [summarize_tail.py:188](summarize_tail.py)의 두 필드는 SQLite TEXT와 정확히 일치합니다. comma-delimited 원문을 JSON으로 해석하지 않습니다.

수수료와 표본 단위의 오해는 기각했습니다. 각 arm의 현금 항등식은 `10000 + 6.932762427350187 - 3.474841891668475 + 0 = 10003.45792053568`입니다. entry fee 1.7391541364410752는 다섯 exit slice에 한 번 배분되므로 다시 공제하지 않습니다. 다섯 exit의 위험금액 합 17.992830417426653으로 순손익 합을 나누면 report net-R과 일치합니다. fill별 net-R 합 1.0703369969914291을 포지션 성적으로 쓰면 잘못입니다. report의 `closes=5`는 체결 수이며 `positions_closed=1`입니다. 근거: [driver.py:1606](arms/B/00_auto_trade/src/auto_trade/replay/driver.py), 두 arm의 `runtime.sqlite3#shadow_account_fills/shadow_account_state`, JSON의 `arms.*.economics`와 `query_catalog.risk_slices`.

의사결정 경로는 각 arm에서 watch `intent_emitted=1` → `entry-e6d848ceb4cf5ac7ce8d3904` → allowed decision `decision-scenario-0b4398d7bbb1fe170069-leg1-3` → market order `v3e-adb504aede9bbfe8d6f31909`입니다. 현재 `intents=0`은 과거 intent 부재가 아닙니다. watch 합계는 waiting_for_approach 36, leg_approached 1, leg_armed 1, intent_emitted 1, leg_not_triggerable 2998입니다. risk decision은 allowed 1, reasons `[]`; binding telemetry의 `allocation_cap`은 승인 시 binding 사유이며 deny로 해석하지 않습니다.

order 비용 근거에는 `passive_terms_unmeasured`, `passive_cost_model=MODEL:paper_queue_model_v2`, `passive_cost_samples=0`과 fill_probability/adverse_selection_bps/wait_loss_bps의 미측정 사유가 보존됩니다. 숫자로 표시된 maker filled-cost saving은 기대비용 우위가 아닙니다. [B execution_policy.py:246](arms/B/00_auto_trade/src/auto_trade/entry/execution_policy.py)의 미측정 taker 반환이 적용됐고, [A execution_policy.py:260](arms/A/00_auto_trade/src/auto_trade/entry/execution_policy.py)의 treatment 차이 분기까지 도달한 근거는 없습니다. model/context/sample-count 기록 생산자는 [entry_execution.py:2516](arms/B/00_auto_trade/src/auto_trade/app/entry_execution.py)입니다. 원문 전체와 결정 ID 연결은 JSON에 있습니다.

각 arm의 root `v3e-adb504aede9bbfe8d6f31909`는 19:50:10Z에 시작해 19:52:10Z에 종료됐습니다. version 0..27은 pending 28건, version 28은 completed/horizon_complete 1건입니다. 최종 root는 1개이며 pending/failed/unavailable 최종 root는 각각 0개입니다. 전체 cohort를 셌고 실패 상태를 제외한 표본 추출은 하지 않았습니다. 완결된 MODEL 측정의 filled_quantity는 0이며 이는 실제 maker 체결이 아닙니다. 두 arm에 동일한 기회가 반복 기록됐으므로 29개 또는 58개 독립 표본으로 합산할 수 없습니다.

**R5 accepted limitation:** collector의 `physical_visibility`는 이 replay에서 기록된 seal입니다. 최종 available/written/visible_at은 모두 1788983530000000이고, [bootstrap.py:961](arms/B/00_auto_trade/src/auto_trade/app/bootstrap.py)와 [passive_measurement_store.py:275](arms/B/00_auto_trade/src/auto_trade/infra/passive_measurement_store.py)는 exchange knowledge clock을 씁니다. 이를 replay 이전에 물리적으로 캡처됐다는 근거로 읽지 않습니다. entry_evidence의 별도 wall-write 시각은 JSON에 보존했습니다.

**R6 accepted limitation:** 모든 book/execution은 MODELED, root provenance는 MODEL, aggregate tape는 ARCHIVE_EVENT_TIME_ASSUMED입니다. funding capture의 received_at은 2026-09-10T19:43:24.586341Z이며 eventtime_assumed replay availability입니다. completed horizon coverage를 전체 tape 완전성으로 확대하지 않으며 page-fetch 직접 카운터는 null입니다. 창은 UTC 2026-09-09 19:47:00–23:59:55, KST 2026-09-10 04:47:00–08:59:55입니다. [experiment](tail_retry1_experiment.json)의 `INCONCLUSIVE/no_paired_days`, n_days=0을 그대로 인정합니다. 7일/표본 승격 assertion이나 창 밖 성능 추정은 하지 않았습니다.

동결 provenance도 별도로 검증했습니다. archive SHA `d8c7d1efa441901dc6841cbc4c34c7a81a386057710e29fb03298cb57b658e5b` 및 659 archived files가 baseline과 맞고, arm별 329 files가 retained map과 일치했습니다. 유일한 A/B 차이는 `entry/execution_policy.py`입니다. 전후 frozen proof는 true이며 runtime digest는 [review_ready](review_ready.json)의 arm별 digest와 맞습니다. 이는 **S11 이전 동결 baseline**입니다. execution에 기록된 main의 binance_ws/test_cascade 변경과 이후 S06 main 변경을 tail identity 실패로 취급하지 않습니다. 현재 main 성능을 입증하는 결과도 아닙니다.

검증 방식은 Python `-B`의 표준 라이브러리 SELECT 및 산술 대조입니다. 실제 수행한 SQL은 JSON의 `query_catalog`, 해시는 `raw_sources/database_evidence`에 있습니다. collector·product import/run·network·checkpoint·replay 재실행은 없었습니다. 이번 작업의 작성 파일은 이 Markdown과 JSON 두 개입니다.
