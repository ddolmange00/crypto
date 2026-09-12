# S12 bounded A/B evidence — 2026-09-11 KST

후속 `tail_retry1` MODEL pair는 완료됐으며 각 arm에서 진입·부분축소·종결을 관측했습니다. passive 선택과 maker 체결은 0으로, 결과는 `INCONCLUSIVE_NO_PASSIVE_SELECTION`입니다. 아래 초기 36틱 이력은 그대로 보존하고, 별도 tail 결과를 문서 끝에 추가했습니다. Terra의 tail 독립 검수는 pending입니다.

## 초기 36틱 네 실행의 보존 이력

이 절부터 tail 추가 절 직전까지의 수치·소스 일치·미실행 표현은 **당시 CAPTURED/MODEL × A/B 네 실행**에만 적용합니다. 특히 `no longer window`와 measurement 0은 후속 tail 이전 기록입니다.

**Both authorized 36-tick pairs completed; INCONCLUSIVE, with no policy treatment exposure.** This verifies isolated assembly, shared inputs/clock/configuration and evidence output. It does not compare maker/taker returns or establish tape execution coverage. No longer window, sample seeding, sample duplication, network request or operational DB access was performed.

| Input / arm | Elapsed child seconds | Ticks / candidates | Risk evaluations / fills | Measurement births | Final cash |
|---|---:|---:|---:|---:|---:|
| CAPTURED_BOOK_LEVELS / A | 15.593 | 36 / 36 | 0 / 0 | 0 | 10,000 |
| CAPTURED_BOOK_LEVELS / B | 15.641 | 36 / 36 | 0 / 0 | 0 | 10,000 |
| MODELED depth / A | 17.563 | 36 / 36 | 0 / 0 | 0 | 10,000 |
| MODELED depth / B | 17.375 | 36 / 36 | 0 / 0 | 0 | 10,000 |

Total harness times: captured **36.328 s**, MODEL **41.735 s**. Timeout limit was **180 s per arm**; all children returned 0. Each assembled the default **19-weapon roster**, with one shared portfolio seeded at 10,000 per arm. Arm A and B have separate capital/stores; neither borrows balances from the other. No bundle or runtime-config override was supplied.

Both pairs used the same predetermined window, **2026-09-09 19:47:00–19:49:55 UTC**, `step=1m`, `warmup_ticks=55906`, `max_ticks=36`: 36 common five-second passive coordinates, three bar coordinates, no dynamic deadlines or midnight/settlement coordinates. Complete KST days = **0**; both existing experiment results say `INCONCLUSIVE / no_paired_days`. Fees, realized PnL, funding PnL and open positions are zero because no orders occurred. These zeros are not favorable cost or profitability evidence.

## Freeze and one-axis policy proof

[`source_hashes.json`](source_hashes.json) records all **329 package Python files**, copied from the current frozen source; no old commit was used. Only package files were copied, excluding caches. No required non-cache package resource was found. All 659 files in the lead's retained source/test hash map matched before and after both pairs.

- B runtime digest: `992b8e3245e2740b2a57722bfa8534079c816c0f1208c7fb0a0e6d9203e5958e`.
- A runtime digest: `430e53ff4ac3444a308a53ff2765f65f9ef4fae602cc2c6798e5feea5951ef59`.
- Exact change: [`A_vs_B.patch`](A_vs_B.patch), only `entry/execution_policy.py` final passive return becomes existing `_taker("ab_common_measurement_taker", comparison=comparison, passive_candidate=candidate)`.
- All other package bytes are identical. Initial sizing, full final risk reevaluation, quantity/capacity checks, cost comparison, common measurement births, v2 context selection and the seven-sample floor remain unchanged.
- [`policy_vectors.json`](policy_vectors.json): **12 pure cases per arm passed** across LONG/SHORT and cheap/expensive/unmeasured/aggressive/short-TTL/no-input cases. Cheap cases change only the final route while retaining comparison and passive candidate. These are analytic resolver inputs, not observed cohorts; they create no tape, observation row or replay seed. Actual measurement births are zero.

Euler review handoff was announced when sources froze; [`review_ready.json`](review_ready.json) records that preparation-time snapshot. Its MODEL `PREPARED_NOT_RUN` state describes that earlier point; the subsequently authorized MODEL36 execution is recorded in [`model_pair_execution.json`](model_pair_execution.json).

## Zero exposure: observed path, not a 404 attribution

All four isolated DBs have **one unique RF3 short scenario** despite 36 candidate/materialization counters. Its band is `[2470.42, 2481.52]`. Persisted mark snapshots are:

| UTC capture time | Mark | Distance below band low |
|---|---:|---:|
| 19:47:00 | 2469.93 | 0.49 |
| 19:48:00 | 2470.38335605 | 0.03664395 |
| 19:49:00 | 2470.30985271 | 0.11014729 |

The RF3 registry binds its trigger to `mark_inside_band_evaluator` (`weapons/RF3_crowd_fade_scalp/evaluators.py:7`). Its inclusive band test (`entry/trigger.py:116`) is false. `entry/watcher.py:330–332` consequently returns `waiting_for_approach`; `app/watch.py:362` records the NOOP and continues before emitting an intent. The execution consumer reads only ready intents (`app/entry_execution.py:612`). These references apply to both frozen trees and the hash-matched main source.

DB evidence per arm/input: `watch_dispositions` sums to **36 waiting_for_approach**; `scenario_legs` remains **waiting, revision 0**; `intents`, risk reservations/approvals, effect outbox, execution facts/fills, post-risk dispositions and passive order projections are all empty. No risk denial/rejection or measurement failure is being hidden as a successful sample. The watch band condition prevents reaching risk and execution in this window. This is an observed lack of entry eligibility, not a demonstrated engine defect.

The captured logs contain eight depth-fetch failure headers before the first receipt; MODEL logs contain none. Both inputs still have the same 36 approach NOOPs. Each arm/input logs 36 missing `indexPrice` field drops. Record these source limitations separately from the established approach path; do not claim they caused all zero risk evaluations.

The driver schedules tape before entry (`replay/driver.py:1124`), but the collector has no working orders (`app/passive_tape.py:177`) or pending measurements (`:160`, `:277`). Both passive measurement tables are empty and no tape-conflict header appears. **No request-level tape-page counter was persisted**; empty target branches imply no consumer tape requests here. Merely attaching a real archive does not prove queue progression, ID continuity or sample completion was exercised.

## Input grades and preservation

[`input_hashes.json`](input_hashes.json) hashes every copied original input file and its separate MODEL destination. The original captured manifest remains unchanged. The MODEL manifest omits `captured_depth`; its original manifest and captured document are retained only under `provenance/`, outside active attachments. Archive entries (including September funding MISSING), captured REST funding bytes/receipt, snapshot and tape are otherwise preserved. Funding guard remains the frozen coverage-check path.

Captured report grades: depth **CAPTURED_BOOK_LEVELS**, top-of-book **ABSENT**, execution **MODELED**. Both original receipts (`19:47:39.151502`, `19:49:49.416926` UTC) are within the window; venue event-time count is zero and continuous coverage is false. MODEL pair explicitly grades depth and execution **MODELED**. Neither projection hash nor modeled fill is an original-wire/exchange-fill proof.

Both inputs retain `ARCHIVE_EVENT_TIME_ASSUMED` aggregate tape (missing nq uses legacy total q) and `MIXED_ARCHIVE_CAPTURE_EVENT_TIME_ASSUMED` funding. Funding original receipt remains later than replay availability; event-time availability is explicitly an assumption. The new reports correctly say the exchangeInfo snapshot was **3 days before** the replay window end.

## Commands and durable outputs

From repository root, using the existing interpreter; these commands were actually executed:

```powershell
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/prepare_evidence.py
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/run_captured_pair.py
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/run_captured_pair.py --input-kind model
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/summarize_evidence.py
```

The runner uses the frozen existing `replay.experiment.main`; the only wrapper instrumentation retains unchanged subprocess commands/stdout/stderr. Exclusive start markers prevent accidental reruns. Each input has independent runs/trials/experiment output; captured raw reports and logs were preserved when the runner was generalized.

[`arm_metrics.json`](arm_metrics.json) contains full report sections, read-only DB table counts, account state, scenario/leg progress, watch reasons, mark observations and log census for all four runs. The summarizer uses SQLite `mode=ro`, `query_only=ON`, and a read transaction solely on completed bundle DBs. [`captured_experiment.json`](captured_experiment.json), [`model_experiment.json`](model_experiment.json), child process records and raw stdout/stderr preserve lineage and actual execution results.

**Next scheduling evidence:** the same-window MODEL diagnostic did not reach risk either. The concrete reason above must inform any later window decision. No winning-window search, longer replay or cohort fabrication was performed. This result does not validate the maker/taker performance hypothesis.

Applied skills: `executing-plans`, `safe-probe`, `root-cause-trace`. Verification: 24 pure arm vectors, four actual bounded replay children, read-only run-DB reconciliation, artifact-script AST checks and final 659-file main hash comparison. Scope excludes full regression, live verification and unrelated engine-wide changes.

## tail_retry1 추가 — 완료된 MODEL tail, 비교 판정은 INCONCLUSIVE

[실행 기록](tail_retry1_pair_execution.json)은 `HARNESS_COMPLETED`, exit 0, 전체 **1,149.828초**입니다. [child 기록](tail_retry1_child_processes.json)의 실제 replay A/B도 각각 exit 0, **538.61초 / 608.39초**입니다. 두 roster 확인 child 역시 exit 0입니다.

사전 고정 창은 **2026-09-09 19:47:00–23:59:55 UTC**(09-10 04:47:00–08:59:55 KST), `step=1m`, `warmup_ticks=55906`, `max_ticks=3036`, arm당 timeout 900초입니다. 공통 외생 격자는 5초 간격 3,036개이며 253개 bar 좌표를 포함합니다. 각 arm의 실제 tick은 동적 deadline 1개를 더한 **3,037개**입니다. planned funding/midnight는 각각 0입니다. 입력·config·외생 격자의 일치를 확인했으며, 실행 결과나 동적 deadline의 동일성을 강제하지 않았습니다.

[tail_retry1_metrics.json](tail_retry1_metrics.json)의 `arms.*.current_child_report`, `runtime`, `passive_measurements`에서 필요한 값만 발췌했습니다. 금액은 quote 단위이며 아래 표에서는 소수점 5자리로 반올림했습니다.

| 관측값 | A | B |
|---|---:|---:|
| risk 평가 / 허용 / 거부 | 1 / 1 / 0 | 1 / 1 / 0 |
| entry fill / 생성 포지션 / 종결 포지션 | 1 / 1 / 1 | 1 / 1 / 1 |
| closing fills / 종료 시 열린 포지션 | 5 / 0 | 5 / 0 |
| 전체 fills / taker / maker | 6 / 6 / 0 | 6 / 6 / 0 |
| passive order projections | 0 | 0 |
| 비용 측정 roots / revision 행 / 최종 completed roots | 1 / 29 / 1 | 1 / 29 / 1 |
| 수수료 / realized PnL / funding PnL | 3.47484 / 6.93276 / 0 | 3.47484 / 6.93276 / 0 |
| 최종 cash | 10003.45792 | 10003.45792 |

`positions_opened=1`은 누적 출생 수입니다. `closing_fills=5`에는 부분축소 4회(`manage:signal_decay` 3회, `manage:profit_barrier_rejection` 1회)와 마지막 `protective_stop` 1회가 포함되며, 종결 포지션 수는 1개입니다. 각 arm의 15개 `execution_order_facts`에는 보호·관리 주문도 포함됩니다. 체결 수는 6개입니다. 원 정밀도로 `10000 + realized_pnl 6.9327624273501876 − fees 3.4748418916684756 + funding 0 = cash 10003.45792053568`이며 이는 MODEL shadow 원장 수치입니다.

실제 진입은 두 arm 모두 **19:50:10 UTC**, RF3 short, `client_order_id=v3e-adb504aede9bbfe8d6f31909`, `order_kind=market`입니다. 해당 entry fact의 `execution_cost_basis`는 `passive_terms_unmeasured`, `passive_cost_samples=0`, `MODEL:paper_queue_model_v2`를 기록합니다. `taker_cost_bps=6.4992`, `maker_filled_cost_bps=1.5001`, `saving_bps=4.9991` 비교값은 있지만 기대 maker 비용·대기 손실·체결확률·역선택 항은 unmeasured입니다. 정렬상 첫 fact는 `protect:v3e-…` 보호주문이며 그 basis `null`을 진입 비용 근거 부재로 해석하지 않습니다.

비용 측정은 root당 pending revision 28개와 completed revision 1개(`version=28`, `reason=horizon_complete`, `coverage_complete=1`)입니다. **29개 독립 표본이 아니며**, 나중 완료된 root로 진입 당시 samples 0을 소급 변경하지 않습니다. 측정 완료와 passive 주문 선택도 구별합니다. 현재 `policy_treatment_exposure=false`, maker fills A/B=0입니다. tape의 직접 pages-fetched counter는 미기록이므로 완전한 tape/queue 검증으로 확대하지 않습니다.

[experiment 원 판정](tail_retry1_experiment.json)은 완전한 KST paired day **0개**, `INCONCLUSIVE / no_paired_days`입니다. 이 결과는 비용 기반 maker 정책의 효과·안전성 승인·실거래 수익 또는 S12 전체 완료의 증거가 아닙니다. depth/top-of-book/execution은 `MODELED`, aggregate tape는 `ARCHIVE_EVENT_TIME_ASSUMED`, funding은 `MIXED_ARCHIVE_CAPTURE_EVENT_TIME_ASSUMED` 등급을 유지합니다.

최초 tail의 [실행 실패 기록](tail_pair_execution.json)은 전체 **14.593초** 후 harness exit 1, arm A exit **1073807364**를 보존합니다. [최초 child 기록](tail_child_processes.json)에서 A replay 자체는 8.797초였고 B replay는 시작되지 않았습니다. **900초 timeout이 아닌 조기 종료**이며 종료 원인은 이 기록만으로 미확인입니다. [retry 시작 기록](tail_retry1_pair_started.json)은 남은 실행 프로세스가 없음을 재확인한 뒤 동일 창·입력·동결 소스·timeout으로 한 번 재시도했다고 기록합니다. 원 `tail_*`와 `tail_runs/`를 보존하고 별도 `tail_retry1_*` 및 `tail_retry1_runs/`에 결과를 남겼습니다. 원 실패 JSON의 SHA-256은 retry가 참조한 `4371c48a4d55c0702c5fd62def1c84e9aaeb40c42d179d46e54a8c6418a178ce`와 일치합니다.

소스는 **S11 이전 동결 package 329개/arm**이며, 실행 전후 B의 baseline/검증 snapshot 일치와 A의 기존 단일 policy hunk 일치가 기록돼 있습니다. 동시점 production 659개 대조에서 baseline 차이는 S11의 `observe/sources/binance_ws.py`와 `tests/auto_trade/observe/test_cascade.py` 2개뿐이었습니다. 이는 그 실행 시점의 대조 결과이며, 이후 S06 편집도 이 A/B 동결 arm에 포함되지 않습니다. 현재 production에서 arm을 다시 복사하지 않았습니다.

실행된 후속 runner와 요약 스크립트는 다음과 같습니다(이번 문서 작업에서는 재실행하지 않았습니다).

```powershell
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/run_captured_pair.py --input-kind model --case tail --retry-interrupted-tail
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/summarize_tail.py
```

runner의 실제 experiment argv와 child command/stdout/stderr 경로는 위 실행 JSON에 있습니다. [summarize_tail.py](summarize_tail.py)는 완료·소스 증거 확인 후 완료된 bundle DB만 읽어 metrics를 생성했습니다. 보존 자료는 [A report](tail_retry1_runs/arm-a/replay-5d2548677b41b119/report.json), [B report](tail_retry1_runs/arm-b/replay-8ca5cf8bc48f4551/report.json), [A stdout](tail_retry1_child_03.stdout.txt), [B stdout](tail_retry1_child_04.stdout.txt), [A stderr](tail_retry1_child_03.stderr.txt), [B stderr](tail_retry1_child_04.stderr.txt), 각 run의 원 DB와 `tail_retry1_trials.sqlite3`입니다. metrics는 원 자료 경로·SHA-256·revision을 보존합니다.

Terra가 완료된 DB24개와 child/report·원 측정·수수료·현금을 독립 대조했고, 신규 accepted 결함은0건입니다.
판정은 `RECONCILED_WITH_SCOPE_LIMITS`이며 위 정책 효과 미측정 결론을 유지합니다.
조회 중 main DB·committed WAL은 불변이었고 SHM mtime은 갱신됐으므로 디렉터리 metadata 전체 불변으로
표현하지 않습니다. [독립 검수](tail_retry1_review.md)·[SQL·원 수치·해시](tail_retry1_review.json).
