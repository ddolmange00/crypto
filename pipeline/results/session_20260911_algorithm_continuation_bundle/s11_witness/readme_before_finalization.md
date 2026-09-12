# 알고리즘 후속 구현 재현 자료

상위 결과: [session_20260911_algorithm_continuation.md](../session_20260911_algorithm_continuation.md). 진입·현금·재생 통합은 엔진7669 passed/1 skipped 및 소비자177 passed다. 이후 S11 변경과 S12 정책 노출 검증은 별도 artifact 결과로 확인한다.

S06은 Hurst 로그수익률 캐시를 채택했다. 관련1,267검사·독립9체크, 같은 실제36좌표의3교대 CPU 감소와
전체 결과 동일을 확인했다. [원 검증·명령](s06_profile/hurst_cache/lead_verification.json)·
[CPU·메모리·독립 계약](s06_profile/hurst_cache/sol_validation.json). 전체 리플레이 가속률은 미측정이다.
ADX 전체 봉 캐시는 일관된 CPU 이득이 없어 [기각·원복](s06_profile/adx_cache/lead_rejection.json)했으며,
당시 소스·반례·통과한 검증도 보존했다. Hurst와 기각 ADX의 테스트 수를 합산하지 않는다.
[Sol 최종 검수](s06_profile/hurst_cache/sol_results.md)에 정확한 실행·원 함수 대조·한계를 기록했다.

후속 최종 소스는 [delta 원본](followup_source_delta.zip)·[해시/부모 소스 연결](followup_source_delta.json)로
보존한다. 앞선 `verified_source_snapshot.zip`에 이6개 파일을 적용하면 S11/Hurst 관련 최종 검증 소스와
테스트를 재구성할 수 있다. [보존 자료 내용 해시](followup_artifact_index.json)는 실패·기각 원 출력도 포함한다.

S12 후속 [tail_retry1 결과](s12_ab/results.md#tail_retry1-추가--완료된-model-tail-비교-판정은-inconclusive)는 MODEL A/B 모두 exit 0으로 완료됐다(A 538.61초, B 608.39초, 전체 1,149.828초). 각 arm에서 외생 3,036틱+deadline 1개, risk/진입/종결 포지션 각 1개, 부분축소 포함 closing fills 5개·전체 taker fills 6개를 기록했다. 수수료 3.47484, realized PnL 6.93276, 최종 cash 10003.45792는 MODEL shadow 수치다. 비용 측정은 root 1개·revision 29개·최종 completed 1개이며 passive projection/maker 체결은 0이다. 완전한 KST paired day 0으로 `INCONCLUSIVE / no_paired_days`; 정책 효과·안전 승인·실거래 수익으로 승격하지 않는다. Terra의 [독립 원장 대사](s12_ab/tail_retry1_review.md)는 완료됐고 신규 accepted 결함0건이다.

| 자료 | 의미 |
|---|---|
| `verify_continuation.py`, `source_before.json`, `source_after.json`, `verification.json`, `engine_regression.xml/log` | 실제 전체 회귀 명령·출력·검증 전후 소스 정체 |
| `verified_source_snapshot.zip/json` | 통합 검증 당시 소스·테스트659개 원 바이트. 압축 후 전체 해시 재대조; 이후 변경과 분리 |
| `superseded_*`, `review_superseded_*` | 실행 중 source 변경 또는 신규 결함 보완을 위해 종료한 두 검사; 완료 증거로 사용하지 않음 |
| `cash_consumers.xml`, `nq_and_collector.xml` | 소비자 177개·nq/collector 291개 표적 검증 |
| `review_boyle.md`, `review_euler_entry.md`, `review_heisenberg.md` | 작성자와 분리한 역할별 반증 검수; C1/C2/R1/H1 채택·교정 근거 |
| `crypto-cash-c1c2-frozen-20260911.xml`, `crypto-r1-frozen-20260911.xml`, `r1_retained_reduce_probe.py/xml` | 작성자의 cash 754·R1 508·실제 부분축소 1개 검사 원 출력; 각각 당시 소스에 대한 증거이며 합산하지 않음 |
| `nq_conservation_fix.xml` | nq 극소 잔량 반례 교정 후 관련 137개 검증 |
| `indie_cash_excerpt.txt`, `indie_cash_review.txt` | 로컬 DeepSeek 입력·원 출력; 근거 없는 S0 승인/차단 판단으로 사용하지 않음 |
| `passive_measurements_snapshot.sqlite3/json` | 원 측정 원장을 ro backup한 별도 사본·export metadata |
| `fetch_aggregate_archive.py`, `public_archive/*aggTrades*.zip`, `.CHECKSUM`, `aggregate_archive.json` | 실제 공개 ZIP·공식 checksum·취득 출력 |
| `inspect_aggregate_archive.py`, `public_archive/aggregate_loader_probe.json` | 108만 행 생산 로더·parser·메모리/시간 검사 |
| `fetch_funding_history.py`, `public_archive/ETHUSDT-funding-history.json` | 기존 익명 public GET 응답·원 receipt·body SHA·typed facts |
| `build_replay_evidence.py`, `replay_evidence_manifest.json`, `datasets/` | 원 파일 보존·sha 검증한 입력 병합; archive와 captured evidence 별도 기술 |
| `probe_captured_replay.py`, `captured_replay_probe.json` | 실제 tape 1,100행과 호가 2개의 수신시각·분할 재생 검증 |
| `run_captured_driver.py`, `captured_driver.log/report.json`, `captured_driver_runs/` | 기존 production replay driver의 제한된 로컬 실행; 생성 여부·결과는 로그 기준 |
| `s12_ab_mapping.md`, [s12_ab/results.md](s12_ab/results.md) | 기존 A/B 하니스 조사·결과. 초기 CAPTURED/MODEL × A/B 네 36틱 실행과 후속 tail을 별도 이력으로 보존 |
| [tail_retry1_metrics.json](s12_ab/tail_retry1_metrics.json), [pair execution](s12_ab/tail_retry1_pair_execution.json), [experiment](s12_ab/tail_retry1_experiment.json) | 완료된 tail의 원 출력·실제 argv·동결 소스 전후 증거·지표·KST 판정. 첫 보호주문 basis null과 실제 entry의 passive_terms_unmeasured/samples 0을 구별 |
| [원 tail 실패](s12_ab/tail_pair_execution.json), [retry 시작 기록](s12_ab/tail_retry1_pair_started.json), [child 기록](s12_ab/tail_retry1_child_processes.json) | 최초 전체 14.593초·A exit 1073807364 조기 종료(900초 timeout 아님)를 보존. 잔존 프로세스 없음 재확인 후 동일 조건 1회 retry; 원 tail_runs/와 완료 tail_retry1_runs/ 분리 |
| [runner](s12_ab/run_captured_pair.py), [summarize_tail.py](s12_ab/summarize_tail.py), `s12_ab/tail_retry1_runs/`, `s12_ab/tail_retry1_trials.sqlite3` | 실행 runner 옵션은 --input-kind model --case tail --retry-interrupted-tail. 완료 run report·stdout/stderr·DB·요약 SHA/lineage 보존; 실행 명령은 results.md 참조 |
| `s11_contract_mapping.md`, `s11_disconnect/` | S11 기존 구현·보완 범위 조사와 후속 연결 종료 반례·수정 검증. 위 전체 회귀 이후 변경 |

S12 arm은 S11 이전 package 329개를 동결해 사용했다. tail 실행 전후 당시 production 659개 대조의 drift는 S11 binance_ws.py/test_cascade.py 2개였으며 arm에 재복사하지 않았다. 이후 S06 편집도 이 A/B 결과의 소스가 아니다. 초기 36틱 네 실행의 0체결·0측정 기록은 해당 창의 역사적 결과로 유지한다.

실행 기준은 프로젝트 `.venv-win/Scripts/python.exe`와 기존 `00_auto_trade/src`다. 일부 최초 취득 스크립트는 프로젝트의 기존 PYTHONPATH 환경을 사용했다. 설치나 운영 재시작을 재현 절차에 포함하지 않는다. `run_captured_driver.py`는 결과 저장소의 재사용을 거절하므로 반복 시 별도 비어 있는 runs_root를 지정한다.

증거 수준: archive의 nq는 미제공이고 이벤트 시각에 서버가 제공할 수 있었다는 가정을 사용한다. 캡처는 원 HTTP bytes가 아닌 당시 원장의 decoded depth levels이며 venue event clock은 없다. 최초·완료 receipt 사이 시장 호가와 실제 queue 우선순위는 미확인이다. captured funding의 원 receipt는 늦은 실제 취득시각이고 역사적 수신시각으로 소급하지 않는다. 이 묶음은 수익률 또는 maker 우위의 증명이 아니다.
