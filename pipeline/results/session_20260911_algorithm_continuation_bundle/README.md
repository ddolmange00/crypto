# 알고리즘 후속 구현 재현 자료

상위 결과: [session_20260911_algorithm_continuation.md](../session_20260911_algorithm_continuation.md). 최신 S12 측정 등록·통계 원값 보완은 **엔진7865 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. [구현·독립 검수·재현 자료](s12_ab/enrollment_results.md). 실행 선언 철회7830/1skip·347 및 이전 단계 결과는 각 당시 증거로 보존한다.

S06은 Hurst 로그수익률 캐시를 채택했다. 관련1,267검사·독립9체크, 같은 실제36좌표의3교대 CPU 감소와
전체 결과 동일을 확인했다. [원 검증·명령](s06_profile/hurst_cache/lead_verification.json)·
[CPU·메모리·독립 계약](s06_profile/hurst_cache/sol_validation.json). 전체 리플레이 가속률은 미측정이다.
ADX 전체 봉 캐시는 일관된 CPU 이득이 없어 [기각·원복](s06_profile/adx_cache/lead_rejection.json)했으며,
당시 소스·반례·통과한 검증도 보존했다. Hurst와 기각 ADX의 테스트 수를 합산하지 않는다.
[Sol 최종 검수](s06_profile/hurst_cache/sol_results.md)에 정확한 실행·원 함수 대조·한계를 기록했다.

이전 S11 연결 종료/Hurst 단계 소스는 [delta 원본](followup_source_delta.zip)·[해시/부모 소스 연결](followup_source_delta.json)로
보존한다. 앞선 `verified_source_snapshot.zip`에 이6개 파일을 적용하면 당시 S11/Hurst 검증 소스와
테스트를 재구성할 수 있다. [당시 자료 내용 해시](followup_artifact_index.json)는 과거 seal이며
이후 문서 개정·S11/S12 및 semantic R2 자료를 인증하지 않는다. S11 문서 정리 직전 README 원 바이트는
[s11_witness/readme_before_finalization.md](s11_witness/readme_before_finalization.md)에 보존했다.
기존 index/seal은 덮지 않는다. semantic R2의 [최종 검증](semantic_execution/final_verification.json),
[문서 보존 ZIP](semantic_execution/verified_docs.zip), [증거 인덱스](semantic_execution/artifact_index_final.json)는
이번 문서와 소스·실행 결과를 별도로 결속한다.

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
| `s11_contract_mapping.md`, `s11_disconnect/` | S11 기존 구현·보완 범위 조사와 당시 연결 종료 반례·수정 검증 |
| [S11 관측 계약](s11_witness/results.md), `s11_witness/{full_engine,consumers}/` | 당시7740/1skip·347 결과, 실제 argv·XML·로그·663개 파일별 전후 해시·소스 ZIP. 당시 실행 간 파일 내용 동일 |
| [S12 기능 계약](s12_exposure/results.md), [검수](s12_exposure/review.md) | 실제 collector→7개 측정→maker 부분/전체체결 보호의 합성 기능 증거. 관련427개는 최신 전체 회귀와 중첩 |
| [의미 개정 지도](semantic_execution_mapping.md), [설계 반증](semantic_execution_design_refute.md) | 기존 방어 코드 대조와 초기 제안. 새 토큰·카운터 안은 원 episode 최초 철회·기존 identity 계약으로 대체 |
| [실행 선언 철회](semantic_execution/results.md), `semantic_execution/{full_engine_r2,consumers_r2}/` | 최종7830/1skip·347, 663파일 각 실행 전후·실행 간 동일. 최초 철회→CAS/prepare/claim/accept/taker-fill 및 accepted maker 복구·부분대사·보호·cutoff 잔여 |
| [R2 안전 종결](semantic_execution/safety_review_r2_report.md), [QA2](semantic_execution/passive_r2_report.md) | 두 S1 반례→보완→재검증. 독립 첫13통과+fixture 교정1재검증·별도23검사; 전체 회귀와 합산하지 않음 |
| [로컬 검수 처분](semantic_execution/indie_disposition.md), `semantic_execution/indie_r2/` | DeepSeek R2도48.875초/4713토큰으로 재검수 완료. 채택0·uncertain1, 실제 발췌 범위와 주장별 대조 보존 |
| `semantic_execution/full_engine/interrupted.json` | S1 발견으로 중단한 첫 전체 실행의 이력. 통과 증거로 사용하지 않음 |

S12 arm은 S11 이전 package 329개를 동결해 사용했다. tail 실행 전후 당시 production 659개 대조의 drift는 S11 binance_ws.py/test_cascade.py 2개였으며 arm에 재복사하지 않았다. 이후 S06 편집도 이 A/B 결과의 소스가 아니다. 초기 36틱 네 실행의 0체결·0측정 기록은 해당 창의 역사적 결과로 유지한다.

이전 취득·재생 실행 기준은 프로젝트 `.venv-win/Scripts/python.exe`와 기존 `00_auto_trade/src`다. S11/S12 및 최신 semantic R2 전체·소비자 검증은 `.venv/Scripts/python.exe`를 사용했다. 일부 최초 취득 스크립트는 프로젝트의 기존 PYTHONPATH 환경을 사용했다. 설치나 운영 재시작을 재현 절차에 포함하지 않는다. `run_captured_driver.py`는 결과 저장소의 재사용을 거절하므로 반복 시 별도 비어 있는 runs_root를 지정한다.

증거 수준: archive의 nq는 미제공이고 이벤트 시각에 서버가 제공할 수 있었다는 가정을 사용한다. 캡처는 원 HTTP bytes가 아닌 당시 원장의 decoded depth levels이며 venue event clock은 없다. 최초·완료 receipt 사이 시장 호가와 실제 queue 우선순위는 미확인이다. captured funding의 원 receipt는 늦은 실제 취득시각이고 역사적 수신시각으로 소급하지 않는다. 이 묶음은 수익률 또는 maker 우위의 증명이 아니다.

S11 당시 전체 소스는 [s11_witness/full_engine/source.zip](s11_witness/full_engine/source.zip)에663파일을 보존했다.
SHA-256: `1a7d05e47132fdf76ccacc2c59b0a859e51fb317fe15696fec520f8d02195687`.
소비자 ZIP은 별도 archive이며 동일성 주장은 ZIP 바이트가 아닌 파일별 내용 해시 기준이다.

최신 R2 전체 소스는 [semantic_execution/full_engine_r2/source.zip](semantic_execution/full_engine_r2/source.zip)에
663파일을 보존했다. SHA-256: `28fa42129b2cedab1f00f3f376f6a66279ab6bbcff720d8006a1a006f4bdf77f`.
[verification](semantic_execution/full_engine_r2/verification.json)·[JUnit](semantic_execution/full_engine_r2/junit.xml)은
7830통과/1skip을 확인한다(콘솔669.25초, XML668.708초; Windows symlink WinError1314).
이 권한 검증은 S11 패밀리·S12 historical 경제 비교·지속 FVG·S06/S10·S13~S18 전체 완료가 아니다.


S12 후속 봉인: [최종 검증](s12_ab/enrollment_final_verification.json) · [파일별 해시](s12_ab/enrollment_artifact_index_final.json) · [변경 소스](s12_ab/enrollment_source_delta.patch) · [A/B 준비](s12_ab/enrollment_arms/preparation.json). 첫 소비자 실패와 재검사, independent probe의 초안/최종 결과를 함께 보존한다.


최신 역사 입력·자정 수정: [결과](s12_ab/historical_results.md) · [검증 봉인](s12_ab/historical_final_verification_20260911.json) · [정규화 소스 diff](s12_ab/historical_source_delta_20260911.patch). 전체 A/B 실행 산출은 `s12_ab/historical_full_pair_20260911/`에 있으며 실행 중인 파일은 이 준비 봉인의 대상이 아니다.


S11 대표 snapshot 집계 의미: **엔진7991 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. [결과](s11_snapshot_semantics/results.md) · [소스/검증 봉인](s11_snapshot_semantics/final_verification.json) · [6파일 정규화 diff](s11_snapshot_semantics/source_delta.patch) · [최종 QA](s11_snapshot_semantics/qa_v4_final_results.md) · [고정 산술 검수](s11_snapshot_semantics/quant_v4_review_20260911.md). 후속 [펀딩 시점 원 재현](s11_funding_causality/initial_probe.json)은 별도 미해결 S0이며 이 봉인의 완료 범위가 아니다. 동결 S12 장기 A/B에는 이 소스를 재복사하지 않았다.


세션 종료 인수인계: [브리핑](../session_20260911_algorithm_continuation.md#09-11-세션-종료-인수인계). 마지막 펀딩 시점 교정은 **엔진8011 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**로 확인했다. [최종 결과](s11_funding_causality/results.md) · [소스·문서·검증 봉인](s11_funding_causality/final_verification.json). S12 경제 결과와 나머지 계획은 열린 상태다.
