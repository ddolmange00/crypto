# S06 bounded implementation evidence — 2026-09-12

Transport의 중복 좌표 배열 복사를 제거하고 batch에 최대 2개 spawn worker 실행을 연결했습니다. **순수 fixture 동일성·오류 검증은 통과했으며, 실제 spawn 실행·비어 있지 않은 거래 생애의 새 oracle·전체 replay 가속률은 미확인입니다.** OS RAM 사용률이 첫 확인 86.52%, 후속 확인 약90.04%여서 두 추가 실행 검사를 보류했습니다. S06 전체 완료 판정은 하지 않습니다. 작성자의 자체 검증이며 독립 검수 통과를 주장하지 않습니다.

이번 인수의 startup 회귀는 **309 passed in 26.21s**로 마무리했습니다. `tests/auto_trade/infra/test_observation_snapshots.py:511`은 빈 startup clock 호출0회, `:513`은 원본 write/nonempty seal 호출2회를 검사하고, 기존 SQLite write-lock/PIT assertion을 유지합니다. `tests/auto_trade/infra/test_causal_clock_regression.py:200`은 lead의 새 campaign 비용 계약에 맞는 fixture 입력만 추가했습니다. effect 소스는 수정하지 않았습니다. [최종 출력](../cash_causality_evidence/observation_scenario_c1_fix/cost-contract-final.txt), [실패 원문](../cash_causality_evidence/observation_scenario_c1_fix/startup-contract-final.txt), [C1/C2 보고서](../cash_causality_review.md).

S06 자체 변경 범위는 아래 3개 파일입니다. 기존 dirty baseline은 [before.zip](before.zip)에 보존했고, **Git HEAD의 다른 작성자 변경을 포함하지 않는 자체 변경분**은 [source.delta.patch](source.delta.patch), 최종 바이트·함수 줄 번호는 [manifest.json](manifest.json)과 [after.zip](after.zip)입니다.

| 실제 파일:줄 | 변경 및 계약 |
|---|---|
| `00_auto_trade/src/auto_trade/replay/transport.py:1223` | `_closed_bars`가 기존 provider `close_times()` 배열을 빌립니다. 정수 ms에서 `closeTime+1 <= now`와 동치인 `closeTime < now`를 `bisect_left`로 적용합니다. 기존 `_bars_cache`를 사용하며 새 cache를 만들지 않았습니다. 순서 비보장 provider는 기존 안정 정렬·전 행 validation을 유지합니다. |
| `00_auto_trade/src/auto_trade/replay/transport.py:841` | anchor의 동점 첫 행 선택은 같은 closeTime 좌표로 유지합니다. `_closed_bars`의 private 반환 좌표 의미 변경에 맞춘 소비자 수정입니다. 다른 소비자는 좌표값을 사용하지 않고 확정 개수/행을 사용함을 검색·읽기로 확인했습니다. |
| `00_auto_trade/src/auto_trade/replay/batch.py:308` | `_replay_document`로 기존 run→typed store refusal→동일 schema/runtime digest report 재사용을 그대로 옮겼습니다. |
| `00_auto_trade/src/auto_trade/replay/batch.py:304` | `_BatchReplayFailure`가 원래 오류 종류·문구를 pickle 가능한 문자열로 운반합니다. `ReplayStoreExists`의 생성자는 Path를 받지만 args는 메시지라, 원 예외를 그대로 pickle 왕복하면 메시지가 변하는 실제 반례를 고쳤습니다. 부모는 추가 prefix 없이 원문을 error 행에 기록합니다. |
| `00_auto_trade/src/auto_trade/replay/batch.py:333` | worker는 spawn, 계보는 기존 durable `SqliteTrialLedger`, 각 run의 store/VirtualClock은 별도입니다. 입력 순서대로 결과를 소비하고, snapshot/history/quant/batch 파일 쓰기는 기존 부모 루프가 소유합니다. 중복 strategy id는 순차 실행하여 같은 store 생성 경합을 막습니다. |
| `00_auto_trade/src/auto_trade/replay/batch.py:360` | `run_batch(..., workers=1)` 및 CLI `--workers {1,2}` 연결. 기본1은 기존 자원 할당을 유지합니다. 0·3·음수·bool·float·문자열 등을 데이터 접근 전에 거부합니다. workers2는 durable ledger를 요구합니다. 이 인자는 **배치의 슬롯 수**이며 다른 실행/RAM을 자동 감시하는 전역 admission controller는 아닙니다. 호출자가 기존 전역 제한 내에서 슬롯을 할당해야 합니다. |
| `tests/auto_trade/replay/test_s06_acceleration.py:48` | indexed/비정렬 provider, 같은 closeTime, 빈 자료, 경계 직전/정각/직후, 역방향 조회, start/end/limit, 실제 public JSON·mark/funding 응답을 이전 +1ms oracle과 대조합니다. 미래의 malformed 행도 여전히 실패하고 실패 cache를 남기지 않습니다. |
| `tests/auto_trade/replay/test_s06_acceleration.py:124` | 실제 `ReplayStoreExists`의 pickle 메시지 변형 반례 및 교정된 오류의 왕복 동일성. |
| `tests/auto_trade/replay/test_s06_acceleration.py:138` | 순수 stand-in을 ThreadPool에 넣어 부모/worker 프로토콜·행 순서·오류·실제 SQLite trial/holdout·중복 retry를 대조합니다. replay 엔진 또는 native spawn을 시험했다고 해석하지 않습니다. |

조사한 기존 구현: 중앙 `01_flow_V3/PLAN.md:124`, `01_flow_V3/11_replay/plan.md:189`, `:269`, [carryover inventory](../carryover_inventory.md), [S12 inventory/result](../s12/results.md). Loader의 `_PartitionedSeries._ensure_index`(`replay/loader.py:276`)·`close_times`(`:343`)·파티션 LRU/재해시, transport의 metrics/funding/ratio/latest/bars cache와 모든 `_closed_bars` 소비자, `driver.run_replay`의 trial 선행 등록·run_id별 runtime 경로를 읽었습니다. loader/Hurst/지표 cache 및 app/risk/effect/source_availability/공유 계획 파일은 이번 S06에서 수정하지 않았습니다. 신규 dependency·추가 에이전트·network/Ollama 호출은 없습니다.

측정은 기존 데이터셋을 읽지 않는 [benchmark_fixture.py](benchmark_fixture.py)로 실행했습니다. 최초 원본 실측 [initial_index_before.json](initial_index_before.json) 이후 5회 교대로 보존된 원본 `_closed_bars` AST와 새 함수를 비교했습니다. 아래 시간은 **100만 개의 이미 색인된 순수 fixture 좌표에서 transport 추가 색인을 만드는 비용**입니다.

| 측정 | 원본 | 변경 후 |
|---|---:|---:|
| cold 추가 색인 wall 중앙값 | 0.0959632초 | 0.0000095초 |
| cold CPU 중앙값 | 0.09375초 | 0초(타이머 해상도 이하) |
| 추가 tracemalloc peak | 8,184,364바이트 | 256바이트 |
| warmed 2,000회 조회 wall 중앙값 | 0.0008421초 | 0.0010319초 |

Warmed 조회는 이 미세 측정에서 약0.00019초 느렸으며 warmed 가속을 주장하지 않습니다. 기존 loader의 임시 ZIP 10,000행 파싱/색인은 별도로 **0.04155/0.01408/0.01479초**, materialization1회·resident partition0회였습니다. 그 비용은 남아 있습니다. transport 복사 제거를 loader 전체 병목 해결 또는 전체 replay 배속으로 환산하지 않습니다. [교대 원 수치](benchmark.json), [실행 출력](benchmark-output.txt).

실행한 검증과 범위:

| 명령 핵심 (`.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider`) | 실제 결과 |
|---|---|
| `tests/auto_trade/replay/test_batch.py test_transport.py test_loader.py` (각 경로는 replay 폴더 아래) | 초기 변경에서 **107 passed in17.02s**. 당시 기존 짧은 fixture도 포함. [원문](existing-tests.txt) |
| `tests/auto_trade/replay/test_s06_acceleration.py tests/auto_trade/replay/test_transport.py tests/auto_trade/replay/test_loader.py -k 'not spawn_fixture and not nonempty_traded_run' --basetemp .tmp/dx-cash-audit/s06-serialization-final --tb=short` | 최종 자체 수정 **127 passed, 2 deselected in4.71s**. [원문](serialization-final.txt) |
| `tests/auto_trade/replay/test_batch.py -k 'existing_report_reuse or old_schema or cli_does or history_ledger or manual_for_an_unscored or sweep_records' --basetemp .tmp/dx-cash-audit/s06-batch-pure-final --tb=short` | 최종 **6 passed, 4 deselected in5.64s**. [원문](batch-pure-final.txt) |
| `.venv/Scripts/python.exe -B pipeline/results/session_20260911_desk_exposure_execution_bundle/s06_acceleration/benchmark_fixture.py` | exit0, 5교대 cut 동일성, 별도 loader fixture 측정. |

중복 실행한 테스트 수는 합산하지 않습니다. 첫 새 테스트의 7개 실패는 기대했던 `HistoricalDatasetGap` catch 누락6개와 fixture SQL table 이름 오기1개였습니다. 실제 `holdout_access`와 동일 오류 type/message oracle로 고쳤고 [원 실패 출력](pure-fixture-first.txt)은 유지했습니다.

판정:

- **accepted / 자체 구현·검증:** 기존 배열의 중복 복사 비용 제거, public wire/PIT와 순수 batch 결과·원장 동일성. 예외의 pickle 왕복 문제는 실제 원 예외로 반증 후 수정했습니다. lead의 별도 코드 검수는 아직입니다.
- **rejected:** 새 범용 dataset/cache 계층이 필요하다는 가정. 조사한 loader/provider/transport에는 이미 좌표·partition·서빙 cache가 있으므로 추가하지 않았습니다. 국소 cold 수치를 전체 재생 배속으로 해석하는 주장도 기각합니다.
- **uncertain / 남음:** native spawn 프로토콜 실행(`test_s06_acceleration.py:210`), 비어 있지 않은 거래 생애의 run_id/report/fills/manage/review/excursion 동일성(`:223`), 실제 여러 전략 parallel replay의 결과·전체 wall/CPU/RAM·가속률. 앞의 두 테스트는 작성했으나 이번에 실행하지 않았습니다. RAM≤50%와 실행 슬롯 여유가 확인된 뒤 해당 두 테스트를 먼저 실행해야 합니다. 현재 결과로 실제 병렬 replay를 자체 승인하지 않습니다.

자원 경계: [resource_limit.txt](resource_limit.txt). `Get-CimInstance Win32_OperatingSystem`의 TotalVisibleMemorySize=32,811,500KiB, FreePhysicalMemory 최초4,422,516KiB→후속3,268,276KiB였습니다. 지정 PID **33404/44228**에는 조회 외 조작을 하지 않았습니다. `historical_full_pair_20260911/` 및 동결 arm 원본은 이번 작업에서 열어 수정·재시작하지 않았고, 새 heavy replay/실제 동시 replay도 시작하지 않았습니다. 다른 작성자의 진행 소스/전체 엔진 통과 여부까지 보증하지 않습니다.

## 2026-09-13 동결 bounded oracle 증거 인수

위 초기 인수의 미실행 두 사례는 이후 lead가 별도 동결 로컬 복사본에서 실행했습니다. **2 passed, 30 deselected in141.32s**이며, [실제 출력](oracle_20260911T161222Z/result.txt)과 [실행 요약](frozen_oracle_result.json)을 확인했습니다. 동결 소스·테스트 **695파일**을 manifest와 다시 대조한 결과 09-13 읽기 전용 감사에서도 변경0입니다. 이 감사가 해당 두 테스트를 재실행한 것은 아닙니다.

- `test_spawn_fixture_results_and_errors_equal_sequential`: native spawn에서 순차/2-worker 결과와 실제 예외 type/message가 같습니다. replay 본체는 fixture 함수이므로 역사 데이터의 다중 전략 병렬 생애 검증으로 확대하지 않습니다.
- `test_s06_index_preserves_nonempty_traded_run`: 기존 색인과 새 색인을 같은 scripted dataset으로 실행해 진입·청산이 실제 발생함을 확인하고, `run_id`, 전체 report JSON, fills 및 비어 있지 않은 manage decisions/exit reviews/position excursions가 전부 같습니다.

진행 소스가 중간에 바뀌어 run_id가 달랐던 [초기 lead 실행](lead_runtime_oracles.txt)은 보존합니다. 동결 복사본 실행은 oracle을 약화하지 않고 그 두 사례의 환경 혼입을 해소했습니다. 기존 loader 색인 materialization 비용, 여러 전략의 실제 병렬 historical replay 전체 wall/CPU/RAM 및 **전체 역사 재생 가속률은 여전히 미측정**입니다. 국소 cold 색인 수치나 fixture141.32초를 전체 배속으로 환산하지 않습니다. 새로운 replay/운영 작업·S12 재시작은 이 증거 인수에서 수행하지 않았습니다.
