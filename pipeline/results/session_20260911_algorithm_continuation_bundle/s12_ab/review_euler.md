# S12 A/B 동결 사본 — Euler 독립 REFUTE

2026-09-11 KST. 작성자 Heisenberg와 분리한 quant/QA 검수입니다. 근거는 `07_execute/plan.md` 마지막 채택 절, [사전 매핑](../s12_ab_mapping.md), 실제 A/B 전체 파일, runner·manifest·완료된 출력입니다. `investigate` 코드베이스 절차와 `safe-probe`의 정적/임시 저장소 격리를 적용했습니다. 엔진·기존 테스트·작성자 증거 파일 수정 0; 이 검수 문서와 lead가 요청한 독립 증거 사본 8개만 추가했습니다. 실험을 재실행하지 않았습니다.

**판정: 검수한 변경에서 신규 accepted S0/S1/S2 결함을 확인하지 못했습니다. A/B의 단일 선택 축과 공통 측정·최종 위험 재검 경로는 보존됩니다. 실제 captured/model 36틱 pair는 모두 선택 지점에 도달하지 않았으므로 정책 노출·우위·동등성 또는 S12 성과 검증 완료의 증거가 아닙니다.**

**정체성과 입력을 독립 재계산했습니다.**

| 대조 | 직접 확인한 결과 |
| --- | --- |
| 전체 파일 | 각 arm 329개 파일, 모두 Python. 경로 집합 동일. 생성 캐시/pyc를 제외한 전체 파일을 해시했고 차이는 `entry/execution_policy.py` 1개뿐입니다. B는 A/B 기준 production과 `source_hashes.json`에 일치합니다. 후속 S11 production 변경은 아래에서 분리합니다. |
| 변경 의미 | A의 `resolve_entry_execution` 마지막 Return만 B의 Return으로 되돌린 메모리 AST가 **모듈 전체**에서 동일합니다. 원 파일에는 쓰지 않았습니다. [실제 diff](A_vs_B.patch)는 `_taker("ab_common_measurement_taker", comparison=comparison, passive_candidate=candidate)`로의 교체뿐입니다. |
| 공통 입력 | `input_hashes.json`의 514개 입력을 원본, captured 사본, MODEL 보존 위치에서 각각 다시 해시해 모두 일치했습니다. 성공 표본 DB를 arm에 이식하는 코드나 모델 통계 주입은 준비/실행 스크립트에 없습니다. |
| MODEL 분리 | `prepare_evidence.py:147`은 dataset ID와 활성 `captured_depth`만 바꿉니다. 원 manifest와 호가는 `provenance/`에 보존하며 funding·봉·tape·exchangeInfo는 유지합니다. 모델북을 캡처 호가로 표시하지 않습니다. |
| 동결 재확인 | 표적 테스트 후 최초 재대조에서 A/B 각 329개 및 `production_source_before.json`의 소스·테스트 **659개** 불일치 0을 확인했습니다. 이후 lead가 승인한 S11 변경으로 production 2개가 달라졌지만 A/B 각 329개는 계속 동일합니다. |

직접 재계산한 runtime content digest:

- A: `430e53ff4ac3444a308a53ff2765f65f9ef4fae602cc2c6798e5feea5951ef59`
- B: `992b8e3245e2740b2a57722bfa8534079c816c0f1208c7fb0a0e6d9203e5958e`
- 정책 파일 SHA256 A: `b306590f988888550813b85690ca8fe4ce0c6535035e0b285362dadc0b2f7aa6`
- 정책 파일 SHA256 B: `728f4d796fd0d59d63d3d0cadc4b8b8da39ca6b83037064c52a88b2a37e1aed8`

**반증 시도와 적용 범위** — 아래 코드 위치는 동결된 `arms/B/00_auto_trade/src/auto_trade/` 기준입니다. A는 위 마지막 반환 외에 같습니다.

| 가설 | 판정 | 근거와 한계 |
| --- | --- | --- |
| A가 선언·비용 하한까지 바꾸는 다축 비교다 | rejected / S2 가설 | `entry/execution_policy.py:198–266`의 앞선 거절·비교는 그대로입니다. LONG/SHORT 12쌍의 독립 순수 재실행에서 cheap만 A=taker/B=passive이고 comparison/candidate는 동일했습니다. 나머지 10쌍의 반환 전체도 같습니다. 최소 표본 7은 유지됩니다. |
| taker 대조군이 공통 MODEL 측정을 제거한다 | rejected / S2 가설 | candidate 보존 및 `app/entry_execution.py:2516`, `:2605`의 공통 context/생산 경로가 동일합니다. `:1166–1169`는 PREPARED 후보를 route 집행 분기 전에 측정합니다. 두 arm 모두 실제 임시 store에서 미측정 taker의 승인 수량·원 book·deadline·MODEL 표본 생성/중복 방지가 통과했습니다. 실제 36틱 런의 측정 발생을 뜻하지 않습니다. |
| A의 route 변경이 최종 06 재검·예약을 우회한다 | rejected / S0 가설 | `app/entry_service.py:286` sizing → `:304` resolver → `:311` 같은 입력으로 전체 risk 재검 → `:318` 수량 동일성 → `:399` 주문 조립 → `:432` prepare 순서입니다. 양 arm 테스트에서 잘못된 passive limit의 최종 거절과 preview/final 실패 시 승인·effect·reservation 미생성이 확인됐습니다. |
| 두 subprocess가 같은 production 또는 상대 arm을 import한다 | rejected / S2 가설 | `child_processes.json`의 arm별 PYTHONPATH/실제 명령과 보고된 digest가 일치합니다. 독립 테스트에서도 arm package를 먼저 import한 뒤 모든 로드된 `auto_trade.*.__file__`가 해당 사본 아래인지 검사했습니다. |
| 유리한 입력·샘플/체결을 넣어 A/B 노출을 만들었다 | rejected / S0 가설 | 514개 입력 재해시, runner의 기존 experiment 호출, 별도 초기 run 경로를 확인했습니다. 순수 vectors의 가상 비용값은 그 스크립트의 메모리 계산뿐이고 experiment가 읽지 않습니다. 실제 두 입력 pair의 양 arm 원장에서도 measurement/승인/체결 모두 0건입니다. |
| 양쪽 0손익은 정책 동등성의 증거다 | rejected / 해석 가설 | 위험 평가 이전에 멈춘 실험이며 paired KST day=0입니다. 실제 선택 이후의 비용·체결·보호 비교는 미검증입니다. |

**실행한 독립 검증**

- `policy_vectors.py A/B`를 별도 `python -B` 프로세스로 재실행하고 저장 JSON과 대조했습니다. **12 paired analytic cases 통과**이며, 12개 실제 거래/역사 표본이 아닙니다.
- 각 frozen arm으로 `tests/auto_trade/app/test_entry_service.py` 전체와 `test_entry_execution.py`의 공통 측정 4개 테스트를 실행했습니다: `test_unmeasured_taker_still_opens_same_approved_maker_measurement`, `test_hard_aggressive_requirement_does_not_open_passive_measurement`, `test_measurement_birth_failure_does_not_interrupt_fill_or_protection`, `test_real_incomplete_measurement_cohort_reaches_taker_order_reason`.
- **A 16 passed / 3.514초, B 16 passed / 3.266초**, 실패·오류·skip 0입니다. 원문 stdout의 `VERIFIED_ARM_IMPORT`와 XML은 `C:/Users/ddolm/AppData/Local/Temp/crypto-s12-euler-tests-final-kdk1lpf7/{A,B}.stdout.txt`, `{A,B}.xml`에 있습니다. `pytest.main`은 `-c pyproject.toml -q -p no:cacheprovider --basetemp <각 arm의 TEMP/work>`로 호출했습니다. 각 테스트의 DB는 해당 임시 경로만 사용했습니다.
- 최초 보조 테스트 호출은 TEMP 부모 디렉터리를 만들지 않아 A의 tmp_path setup 9개가 실패했습니다(`crypto-s12-euler-tests-t732qro4/A.xml`). 임시 경로 생성만 바로잡아 위 최종 검증을 실행했습니다. 제품 실패나 소스 보완으로 집계하지 않습니다.

독립 해시/원장 검사 원문은 OS TEMP의 `crypto-s12-euler-identity-20260911.json`, `crypto-s12-euler-vectors-20260911.json`, `crypto-s12-euler-pair-census-20260911.json`, `crypto-s12-euler-model-census-20260911.json`에 있습니다. 완료된 bundle run DB만 `mode=ro` + `query_only=ON`으로 읽었고, 각 DB의 mtime·크기·SHA256 전후 불변을 확인했습니다. 운영 DB는 열지 않았습니다.

**실제 pair가 입증한 범위**

| 항목 | captured A / B | MODEL A / B |
| --- | --- | --- |
| 창/계획 좌표 | 양쪽 19:47:00–19:49:55 UTC, 36틱 | 같은 창, 양쪽 36틱 |
| config/자본 | 같은 config digest, 각 arm 독립 초기 10,000 공유계좌 | pair 내부 동일 |
| 후보/materialization | 각각 36 / 36 | 각각 36 / 36 |
| 위험 평가·승인·order facts | 전부 0 / 0 | 전부 0 / 0 |
| MODEL 측정 및 revision·passive order·fills | 전부 0 / 0 | 전부 0 / 0 |
| scan errors | 0 / 0 | 0 / 0 |
| 완전한 KST 평가일 | 0 / 0, `no_paired_days/INCONCLUSIVE` | 동일 |

위 숫자는 `child_03/04.stdout.txt`, `model_child_03/04.stdout.txt`, 각 experiment JSON 및 실제 `runtime.sqlite3`, `passive_measurements.sqlite3`, `risk_decisions.sqlite3`를 대조한 값입니다. 첫 캡처 receipt 전 depth 404와 `indexPrice` 결측은 stderr에 남아 있습니다. scan_errors=0을 모든 관측이 정상이라는 뜻으로 확대하지 않습니다. 그 경고만으로 위험 평가 0의 유일 원인을 추정하지도 않습니다.

동일 외생 grid/window와 planned_total은 확인됐습니다. 정책이 활성화된 뒤 발생할 동적 deadline 전체의 동일성, 동일 timestamp 안의 원시 선후, 연속 호가/숨은 유동성/실제 queue 우선순위는 입증하지 않습니다. captured 호가는 receipt 2개·venue event time 0개이며 연속 coverage가 아닙니다. archive tape의 event-time availability 가정·nq 미제공 total-q 가정·funding의 역사 availability 가정은 그대로입니다. 두 입력 모두 실행 등급은 MODELED입니다. 공통 **측정 규칙** 보존을 향후 두 arm의 후보/측정 집합까지 같다는 주장으로 넓히지 않습니다.

**runner와 증거 시점**

초기 검수 시 `run_captured_pair.py` SHA256은 `bab6f8571b11a5a6ed399f78a9ee3943ee804b79a8c1e817e3826db93fec0f8a`였습니다. captured 실행 후 `--input-kind model` 및 독립 MODEL 경로 지원이 추가됐고, 이 확장도 원문을 읽었습니다. 여기서 검수한 확장의 SHA256은 `502c2a37dbc9988aad0e93ad9fe154e9798b7e7467c7d033d66f6534cbbb32ce`입니다. 따라서 runner까지 검수 전후 불변이었다고 주장하지 않습니다. 엔진 A/B는 불변이며, captured 원 child 명령·stdout/stderr·experiment/실행 JSON도 보존돼 있습니다. runner의 `subprocess.run` wrapper는 원 args/kwargs를 그대로 전달하고 결과를 그대로 반환하며 finally에서 복구합니다. 입력별 exclusive marker는 반복 실행을 막고 출력 경로를 분리합니다. 이후 사전 선언된 MODEL chronological-tail 실행을 위한 runner 변경은 이 36틱 pair 검수의 완료 범위에 포함하지 않습니다.

`review_ready.json`의 `MODEL PREPARED_NOT_RUN`은 준비 당시 상태입니다. 후속 완료는 `model_pair_execution.json`과 `model_experiment.json`으로 판정했습니다. 본 검수는 기존 captured wrapper **원본 파일의 영속 사본까지** 확인한 것은 아니며, 당시 관측 해시와 남은 호출/출력을 구분해 보존합니다. 이 경계를 엔진 정책 결함이나 새 성과 증거로 바꾸지 않습니다.

Lead의 후속 S11 실행 지시 이후 마지막 production 재대조에서는 `observe/sources/binance_ws.py`와 `tests/auto_trade/observe/test_cascade.py` 두 파일만 A/B 기준 baseline과 달랐습니다. 이는 별도 author 작업이며 본 검수자의 편집이 아닙니다. 동결된 A/B 사본에는 반영되지 않았고 각 329개 해시는 계속 기존 값입니다. 따라서 여기 보존한 A/B 결과를 S11 보완 후 production 전체의 재검증으로 해석하지 않습니다.

**독립 증거 bundle 인계**

다음 8개를 OS TEMP에서 `euler_evidence/`로 복사했습니다. 원래 파일명·내용 바이트를 유지했고 복사 전후 SHA256이 각각 일치합니다. 앞의 임시 경로도 원본 위치로 보존합니다.

| 사본 | SHA256 |
| --- | --- |
| [A.xml](euler_evidence/A.xml) | `5a6657ed0827b55019eba7095870d3b76f8dd21217182f486896b4f283b8b610` |
| [B.xml](euler_evidence/B.xml) | `5571ac4a2380b2082ba4c04c5de862e667d20c80ed3de36b516d5d10dadd786e` |
| [A.stdout.txt](euler_evidence/A.stdout.txt) | `92f9d3bc21a3c863f1339c11dd1d23f0bfa95f885894aacd88c23af7721daecd` |
| [B.stdout.txt](euler_evidence/B.stdout.txt) | `ed73cbde233bee71d37de058ac4c7368e79da8413b22749ce60130df8e7fa301` |
| [identity JSON](euler_evidence/crypto-s12-euler-identity-20260911.json) | `4239ea5d13761ee1ffd627e1944763117a0f8e608eafe035926e25867324ba9e` |
| [vectors JSON](euler_evidence/crypto-s12-euler-vectors-20260911.json) | `b5f704b6feda63f0296808a8d3afb3f101c7e0984093e615bff5eb64e7465c43` |
| [captured census JSON](euler_evidence/crypto-s12-euler-pair-census-20260911.json) | `c834025a9bf54352c95e96a11895480a68f550fe1956631f58f826ffaf08ec5e` |
| [MODEL census JSON](euler_evidence/crypto-s12-euler-model-census-20260911.json) | `d88f322f2e0bf934b6d110b107278d13e1488cc7d1a74afac681fad847a33c32` |

**R1 부분 REDUCE 증거 인계**

이미 bundle에 있는 [probe 사본](../r1_retained_reduce_probe.py)과 [XML 사본](../r1_retained_reduce.xml)을 원본과 다시 해시해 일치함을 확인했습니다.

- 원본: `C:/Users/ddolm/AppData/Local/Temp/crypto-r1-reduce-refute-byh0qwb0/test_retained_reduce.py`
- XML: `C:/Users/ddolm/AppData/Local/Temp/crypto-r1-reduce-refute-byh0qwb0/result.xml`
- 원본 SHA256: `2fd057a2d89c01c3b82899d7df6fe5c6b7b64555bae5eed3e90b30a348e40ae8`
- XML SHA256: `279c38e2db20f3083ce75de68207cd616e090eb8465e9fce8d829361b9e0379a`

해당 XML은 작성자 실행 **1 passed / 3.071초**입니다. 실제 `run_once`의 partial REDUCE·rearm 후 recorder에 이전 source를 넘겨 `book_cross_vintage`, 잔여 수량, 원 receipt, GET 수 불변을 확인한 임시 시계 제어 probe입니다. S12 실험 표본 또는 이번 32개 표적 테스트와 합산하지 않습니다.
